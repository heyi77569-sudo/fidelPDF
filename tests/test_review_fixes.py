"""Regression tests for the external review findings (P0/P1/P2)."""

from __future__ import annotations

import re

import pikepdf

from fidelpdf.fonts.embedder import subset_and_embed_font
from fidelpdf.fonts.resolver import resolve_font
from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    DocMeta,
    IRDocument,
    PageIR,
    PagePreflight,
    ProtectedToken,
    TableCell,
    TableGrid,
    TypesetResult,
)
from fidelpdf.layout.engine import normalize_page
from fidelpdf.passes.pass4_guard import _superscript_runs
from fidelpdf.passes.pass6_translator import validate_translation_detail
from fidelpdf.passes.pass7_typesetter import _CJK_NO_LINE_START, typeset_page
from fidelpdf.passes.pass9_writer import _build_page_overlay_bytes


def _page(blocks: list[BlockIR], *, tables: list[TableGrid] | None = None, rotation: int = 0) -> PageIR:
    return PageIR(
        page_index=0,
        width=400.0,
        height=500.0,
        media_box=[0.0, 0.0, 400.0, 500.0],
        crop_box=[0.0, 0.0, 400.0, 500.0],
        page_rotation=rotation,
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        table_grids=tables or [],
        blocks=blocks,
    )


def _block(bid: str, text: str, *, fs: float = 10.0, bbox=(50.0, 100.0, 350.0, 160.0), **kw) -> BlockIR:
    return BlockIR(
        id=bid,
        src_bbox=list(bbox),
        layout_bbox=list(bbox),
        intent_bbox=list(bbox),
        raw_src_text=text,
        src_text=text,
        dst_text=text,
        style=BlockStyle(font_family="sans", font_size=fs, line_height=1.2),
        **kw,
    )


def _cm(ch: str, x: float, baseline_y: float, fs: float):
    from fidelpdf.ir.schema import CharMap

    return CharMap(
        char=ch,
        src_bbox=(x, baseline_y - fs * 0.8, x + fs * 0.6, baseline_y + fs * 0.2),
        stream_id="main",
        op_index=0,
        elem_index=0,
        code=ord(ch),
        advance_pt=fs * 0.5,
        width_raw=500,
        em_scale=1000,
        font_name="Arial",
        font_size=fs,
        baseline_y=baseline_y,
    )


# ---------------------------------------------------------------------------
# Q3: multi-line paragraphs must not be flagged wholesale; rise stays plausible
# ---------------------------------------------------------------------------


def test_superscript_detection_is_per_line() -> None:
    chars = [
        _cm("A", 40.0, 100.0, 10.0),
        _cm("b", 46.0, 100.0, 10.0),
        _cm("C", 52.0, 100.0, 10.0),
        # Second line, same size: no superscript.
        _cm("D", 40.0, 130.0, 10.0),
        _cm("e", 46.0, 130.0, 10.0),
        _cm("F", 52.0, 130.0, 10.0),
    ]
    assert _superscript_runs(chars) == []


def test_superscript_rise_is_clamped_to_its_own_line() -> None:
    chars = [
        _cm("A", 40.0, 100.0, 10.0),
        _cm("B", 46.0, 100.0, 10.0),
        _cm("1", 52.0, 96.0, 7.0),  # true superscript on the same line
        _cm("C", 58.0, 100.0, 10.0),
        _cm("D", 40.0, 130.0, 10.0),
        _cm("E", 46.0, 130.0, 10.0),
    ]
    runs = _superscript_runs(chars)
    assert len(runs) == 1
    _run, size_ratio, rise_ratio = runs[0]
    assert 0.15 <= rise_ratio <= 0.70
    assert size_ratio < 0.95


# ---------------------------------------------------------------------------
# Q1: ASCII percent is not a CJK line-start prohibition
# ---------------------------------------------------------------------------


def test_cjk_line_start_set_does_not_contain_ascii_percent() -> None:
    assert "%" not in _CJK_NO_LINE_START
    assert "％" in _CJK_NO_LINE_START


# ---------------------------------------------------------------------------
# Q2: glossary matching uses word boundaries for Latin terms
# ---------------------------------------------------------------------------


def test_glossary_latin_term_uses_word_boundary() -> None:
    # "ion" occurs inside "action" but must not trigger the glossary.
    ok, _norm, _reason = validate_translation_detail(
        "action item", "行动项", glossary={"ion": "离子"}
    )
    assert ok


def test_glossary_latin_term_matches_whole_word() -> None:
    ok, _norm, reason = validate_translation_detail(
        "the ion is positive", "正电荷", glossary={"ion": "离子"}
    )
    assert not ok
    assert reason.startswith("missing glossary term")


# ---------------------------------------------------------------------------
# S4: table cells measure against the row height, not the tight source bbox
# ---------------------------------------------------------------------------


def test_table_cell_uses_row_height_and_does_not_fake_escape() -> None:
    cell = TableCell(cell_id="t1_r0_c0", row=0, col=0, bbox=[50.0, 100.0, 250.0, 140.0])
    grid = TableGrid(id="t1", bbox=[50.0, 100.0, 250.0, 140.0], row_count=1, col_count=1, cells=[cell])
    # Intent box is only one text line tall; the row is 40pt tall.
    blk = _block(
        "cell",
        "A table cell sentence that wraps onto two lines",
        fs=10.0,
        bbox=(50.0, 100.0, 250.0, 112.0),
        table_cell_ref="t1_r0_c0",
        block_type="table_cell",
    )
    page = _page([blk], tables=[grid])
    typeset_page(page)
    normalize_page(page)
    tr = blk.typeset_result
    assert tr is not None
    assert tr.escape is None, "row height was ignored, producing a fake escape"


def test_same_rank_different_roles_keep_independent_scales() -> None:
    title = _block("t", "Title", fs=10.0, bbox=(50.0, 60.0, 350.0, 90.0), block_type="title")
    body = _block("b", "Body " * 40, fs=10.0, bbox=(50.0, 100.0, 120.0, 150.0))
    page = _page([title, body])
    typeset_page(page)
    report = normalize_page(page)
    scales = {p.role: p.scale for p in report.groups}
    assert scales["title"] != scales["body"], scales


def test_pava_never_breaches_readability_floor() -> None:
    tight = _block("tight", "Long tight text " * 30, fs=10.0, bbox=(50.0, 60.0, 120.0, 90.0), block_type="title")
    roomy = _block("roomy", "Short.", fs=10.0, bbox=(50.0, 100.0, 350.0, 130.0))
    page = _page([tight, roomy])
    typeset_page(page)
    report = normalize_page(page)
    for plan in report.groups:
        assert plan.scale >= plan.floor_scale - 1e-6, (plan.role, plan.scale, plan.floor_scale)


# ---------------------------------------------------------------------------
# Q3: rotated superscript lifts along the rotated text "up" basis
# ---------------------------------------------------------------------------


def test_rotated_superscript_rises_perpendicular_to_baseline() -> None:
    pdf = pikepdf.new()
    spec = resolve_font("sans", False, False, "A1")
    handle = subset_and_embed_font(pdf, spec, ["A1"], "/F0")
    blk = _block("rot", "A{{KEEP_0}}", fs=20.0, bbox=(50.0, 50.0, 300.0, 90.0))
    blk.rotation = 90.0
    blk.protected_tokens = {
        "{{KEEP_0}}": ProtectedToken(text="1", kind="superscript", size_ratio=0.6, rise_ratio=0.4)
    }
    blk.typeset_result = TypesetResult(
        fitted_font_size=20.0, fitted_line_height=1.2, lines=["A{{KEEP_0}}"], line_tokens=[["A", "{{KEEP_0}}"]]
    )
    page = _page([blk], rotation=0)
    data = _build_page_overlay_bytes(page, {(handle.spec.path, handle.spec.font_number): handle}).decode("ascii")
    mats = re.findall(r"([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+) Tm", data)
    assert len(mats) >= 2, data
    base_x = float(mats[0][4])
    super_x = float(mats[1][4])
    # rotation=90 -> visual up maps to +X, so the superscript origin shifts right.
    assert super_x > base_x + 4.0, (base_x, super_x)


# ---------------------------------------------------------------------------
# Second review round: regressions introduced by the first fix batch
# ---------------------------------------------------------------------------


def test_kinsoku_hangs_last_single_punctuation() -> None:
    from fidelpdf.passes.pass7_typesetter import _apply_kinsoku

    blk = _block("k", "中文。")
    tokens: list[list[tuple[str, str]]] = [[("text", "中")], [("text", "。")]]
    assert _apply_kinsoku(blk, tokens) is True
    assert tokens[0][-1] == ("text", "。")
    assert len(tokens) == 1, "the emptied line must be removed"


def test_soft_hyphen_offset_does_not_shift_next_token() -> None:
    from fidelpdf.passes.pass9_writer import _align_token_offsets

    blk = _block("h", "compu ter")
    offsets = _align_token_offsets(blk, [["compu-", "ter"]])
    assert offsets == [[0, 6]], offsets


def test_soft_hyphen_does_not_jump_to_a_later_real_hyphen() -> None:
    from fidelpdf.passes.pass9_writer import _align_token_offsets

    blk = _block("h2", "tempera ture self-check")
    offsets = _align_token_offsets(blk, [["tempera-", "ture", "self-check"]])
    assert offsets == [[0, 8, 13]], offsets


def test_merged_cell_multiple_blocks_do_not_claim_full_row_height() -> None:
    from fidelpdf.layout.engine import _boxes

    cell = TableCell(cell_id="m_r0_c0", row=0, col=0, bbox=[50.0, 100.0, 300.0, 220.0])
    grid = TableGrid(id="m", bbox=[50.0, 100.0, 300.0, 220.0], row_count=1, col_count=1, cells=[cell])
    a = _block("a", "First paragraph", fs=10.0, bbox=(50.0, 100.0, 300.0, 112.0), table_cell_ref="m_r0_c0", block_type="table_cell")
    b = _block("b", "Second paragraph", fs=10.0, bbox=(50.0, 112.0, 300.0, 124.0), table_cell_ref="m_r0_c0", block_type="table_cell")
    boxes = _boxes([_page([a, b], tables=[grid])])
    assert boxes["a"][1] < 100.0, boxes
    assert boxes["b"][1] < 100.0, boxes


def test_retranslate_page_soft_accepts_missing_glossary() -> None:
    import asyncio
    import json

    from fidelpdf.errors import WARN_TERM_MISS
    from fidelpdf.passes.pass6_translator import retranslate_page_blocks

    class _Provider:
        model_name = "review"

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            return json.dumps({"b0": "设备"}, ensure_ascii=False)

    blk = _block("b0", "The Device must be grounded.", fs=10.0)
    page = _page([blk])
    ir = IRDocument(
        job_id="review",
        doc_meta=DocMeta(source_lang="en", target_lang="zh", glossary={"Device": "装置"}),
        pages=[page],
    )
    asyncio.run(retranslate_page_blocks(ir, page, _Provider()))
    assert blk.dst_text == "设备", blk.dst_text
    assert WARN_TERM_MISS in blk.warnings, blk.warnings


def test_curve_cache_key_includes_token_payload() -> None:
    from fidelpdf.layout.measure import clear_curve_cache, feasible_curve

    clear_curve_cache()
    a = _block("c", "A{{KEEP_0}}")
    a.protected_tokens = {"{{KEEP_0}}": ProtectedToken(text="1", kind="superscript", size_ratio=0.6, rise_ratio=0.4)}
    b = _block("c", "A{{KEEP_0}}")
    b.protected_tokens = {"{{KEEP_0}}": ProtectedToken(text="WW", kind="superscript", size_ratio=0.6, rise_ratio=0.4)}
    spec = resolve_font("sans", False, False, "A1")
    ca = feasible_curve(a, 400.0, 200.0, 0.85, 9.0)
    cb = feasible_curve(b, 400.0, 200.0, 0.85, 9.0)
    # Same id/text but different token payload must not be served from the cache.
    assert ca.max_scale != cb.max_scale or ca.max_lw != cb.max_lw


def test_ab_benchmark_stem_is_collision_free() -> None:
    from scripts.ab_benchmark import _safe_stem

    a = _safe_stem("01_tables_reports/成绩证明")
    b = _safe_stem("01_tables_reports/绿茶")
    assert a != b
    assert a.startswith("01_tables_reports__") and b.startswith("01_tables_reports__")
