"""Regression tests for the table-cell translation and row-font fixes.

Production defects motivated this file:

* the batch prompt used to offer the model a way out ("if a value needs no translation,
  omit it from the response"). Replayed against the live gateway on one real page of 310
  table cells it dropped 209 keys, which then fell back to the source text. Every key must
  be answered now, and an omission gets a *specific* retry prompt.
* table row font sync used the row *minimum*, so one narrow cell shrank its whole row
  (a 27pt "Serial Number" header pulled 8 cells from 10pt to 4.96pt) while the next row
  stayed at 10pt. One table showed six sizes down its length.
* the grid detector assumed every column rule runs through every row. A merged label cell
  (`检验结论`, `备注`) was split into per-column fragments, one single character per block,
  and the note list at the bottom was squeezed into one column instead of the full width.
* CJK letter-spacing arrived as real space characters, so titles printed as `检 验 报 告`.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    DocMeta,
    IRDocument,
    PageIR,
    PagePreflight,
    TableCell,
    TableGrid,
)
from fidelpdf.passes.pass6_translator import (
    looks_like_untranslated_echo,
    validate_translation_detail,
)


# ---------------------------------------------------------------------------
# Echo detection
# ---------------------------------------------------------------------------


def test_exact_echo_is_rejected_for_translatable_text() -> None:
    """A model that returns the source unchanged must not be accepted as a translation.

    This is the defect that let 124 cells stay Chinese in a zh->en job with no warning:
    the validator only checked placeholders and numbers, and an echo satisfies both.
    """
    for src in ("未检出", "符合", "This document describes the test method for tea."):
        ok, norm, reason = validate_translation_detail(src, src)
        assert ok is False, f"echo accepted for {src!r}"
        assert reason.startswith("untranslated echo"), reason
        assert norm == src


def test_near_copy_of_source_is_rejected() -> None:
    """Dropping a trailing word still leaves a copy, not a translation."""
    src = "The quick brown fox jumps over the lazy dog near the river bank today."
    ok, _, reason = validate_translation_detail(src, src[:-6])
    assert ok is False
    assert reason.startswith("untranslated echo")


def test_real_translation_passes() -> None:
    ok, norm, reason = validate_translation_detail(
        "The quick brown fox jumps over the lazy dog near the river bank today.",
        "敏捷的棕色狐狸今天在河岸边跳过了那只懒狗。",
    )
    assert ok is True, reason
    assert norm == "敏捷的棕色狐狸今天在河岸边跳过了那只懒狗。"


def test_symbol_and_code_cells_are_exempt_from_echo_check() -> None:
    """Table cells made of units, codes, numbers or a single symbol legitimately match.

    Without the exemption every `-`, `mg/kg` and `SN 0523-1996` cell would burn two retries
    and then raise WARN_TRANSLATE_FALLBACK, which fails the QA gate.
    """
    for src in ("-", "8", "mg/kg", "SN 0523-1996", "GB 23200.113-2018", "{{KEEP_0}}0.05"):
        ok, norm, reason = validate_translation_detail(src, src)
        assert ok is True, f"{src!r} wrongly rejected: {reason}"
        assert reason == ""


def test_echo_helper_ignores_prefix_decorated_output() -> None:
    """A longer output that contains the source is the "copy then translate" habit.

    It is a different defect (the mock provider prefixes a tag), so the copy ratio must not
    fire here; otherwise every test fixture that decorates the source would be rejected.
    """
    src = "The quick brown fox jumps over the lazy dog near the river bank today."
    assert looks_like_untranslated_echo(src, src) != ""
    assert looks_like_untranslated_echo(src, f"[译] {src}") == ""


# ---------------------------------------------------------------------------
# Omission retry + cache revalidation
# ---------------------------------------------------------------------------


class _OmitThenAnswerProvider:
    """Drops one key from the first batch response, then answers it on retry.

    Mirrors the real failure: the model silently omits short table cells, so the retry
    prompt has to say the key is mandatory instead of re-sending the same wording.
    """

    model_name = "omit-then-answer"

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.batch_calls = 0

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.prompts.append(system_prompt)
        if "terminology extractor" in system_prompt.lower():
            return json.dumps({"doc_summary": "Doc", "glossary": {}})
        if "bookmark" in system_prompt.lower():
            return "{}"
        req = json.loads(user_prompt)
        self.batch_calls += 1
        if self.batch_calls == 1:
            # First attempt: omit the first key entirely.
            skip = next(iter(req))
            return json.dumps(
                {k: f"translated {k}" for k in req if k != skip}, ensure_ascii=False
            )
        return json.dumps({k: f"translated {k}" for k in req}, ensure_ascii=False)


def _table_page(rows: list[list[str]], *, cell_w: list[float], page_h: float = 200.0) -> PageIR:
    """Build a page whose blocks are table cells laid out on a real TableGrid."""
    blocks: list[BlockIR] = []
    cells: list[TableCell] = []
    grid_id = "p0_tbl1"
    y = 20.0
    for r, row in enumerate(rows):
        x = 20.0
        row_h = 16.0
        for c, (text, w) in enumerate(zip(row, cell_w)):
            cid = f"{grid_id}_r{r}_c{c}"
            cells.append(
                TableCell(cell_id=cid, row=r, col=c, bbox=[x, y, x + w, y + row_h])
            )
            blocks.append(
                BlockIR(
                    id=f"p0_b{len(blocks) + 1}",
                    src_bbox=[x, y, x + w, y + row_h],
                    layout_bbox=[x, y, x + w, y + row_h],
                    src_text=text,
                    dst_text=text,
                    block_type="table_cell",
                    table_cell_ref=cid,
                    style=BlockStyle(font_size=10.0, line_height=1.2),
                )
            )
            x += w
        y += row_h
    return PageIR(
        page_index=0,
        width=595.0,
        height=max(page_h, y + 40.0),
        media_box=[0.0, 0.0, 595.0, max(page_h, y + 40.0)],
        crop_box=[0.0, 0.0, 595.0, max(page_h, y + 40.0)],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        table_grids=[
            TableGrid(
                id=grid_id,
                bbox=[20.0, 20.0, 20.0 + sum(cell_w), y],
                row_count=len(rows),
                col_count=len(cell_w),
                cells=cells,
            )
        ],
        blocks=blocks,
    )


def test_omitted_block_id_gets_a_mandatory_key_retry() -> None:
    """A dropped key is retried with a prompt that names the missing key."""
    from fidelpdf.passes.pass6_translator import run_pass6_translate

    provider = _OmitThenAnswerProvider()
    page = _table_page([["未检出", "符合"]], cell_w=[60.0, 60.0])
    ir = IRDocument(
        job_id="omit_retry",
        doc_meta=DocMeta(source_lang="zh", target_lang="en"),
        pages=[page],
    )
    asyncio.run(run_pass6_translate(ir, provider, max_concurrency=1))

    retried = [p for p in provider.prompts if "omitted" in p]
    assert retried, "no omission-specific retry prompt was issued"
    assert "must contain that exact key" in retried[0]
    # Both cells end up translated rather than falling back to the source.
    assert all(
        (b.dst_text or "") != (b.src_text or "") for b in ir.pages[0].blocks
    ), [(b.id, b.src_text, b.dst_text) for b in ir.pages[0].blocks]


def test_batch_prompt_never_offers_omission() -> None:
    """Guard the exact wording regression: no clause may invite the model to skip a key."""
    from fidelpdf.passes.pass6_translator import run_pass6_translate

    class _Recorder:
        model_name = "recorder"

        def __init__(self) -> None:
            self.prompts: list[str] = []

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            self.prompts.append(system_prompt)
            if "terminology extractor" in system_prompt.lower():
                return json.dumps({"doc_summary": "Doc", "glossary": {}})
            if "bookmark" in system_prompt.lower():
                return "{}"
            return json.dumps(
                {k: "translated text" for k in json.loads(user_prompt)}, ensure_ascii=False
            )

    provider = _Recorder()
    ir = IRDocument(
        job_id="prompt_guard",
        doc_meta=DocMeta(source_lang="zh", target_lang="en"),
        pages=[_table_page([["未检出", "符合"]], cell_w=[60.0, 60.0])],
    )
    asyncio.run(run_pass6_translate(ir, provider, max_concurrency=1))

    batch_prompts = [p for p in provider.prompts if "Translate every value" in p]
    assert batch_prompts
    for prompt in batch_prompts:
        lowered = prompt.lower()
        assert "omit it from the response" not in lowered
        assert "answer every block id" in lowered


def test_cached_echo_is_revalidated_and_retranslated() -> None:
    """A cache entry that echoes the source must be re-translated, not replayed."""
    import tempfile
    from pathlib import Path

    from fidelpdf.passes.pass6_translator import _DiskCache, run_pass6_translate

    class _Recorder:
        model_name = "cache-probe"

        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            if "terminology extractor" in system_prompt.lower():
                return json.dumps({"doc_summary": "Doc", "glossary": {}})
            if "bookmark" in system_prompt.lower():
                return "{}"
            self.calls += 1
            return json.dumps(
                {k: "Not detected" for k in json.loads(user_prompt)}, ensure_ascii=False
            )

    with tempfile.TemporaryDirectory() as tmp:
        cache_path = Path(tmp) / "tx_cache.json"

        def build() -> IRDocument:
            return IRDocument(
                job_id="cache_echo",
                doc_meta=DocMeta(source_lang="zh", target_lang="en"),
                pages=[_table_page([["未检出", "符合"]], cell_w=[60.0, 60.0])],
            )

        # Prime the cache with a run, then poison every entry with the source text —
        # exactly what an older prompt left on disk.
        first = build()
        asyncio.run(run_pass6_translate(first, _Recorder(), cache_path=cache_path, max_concurrency=1))
        poisoned = _DiskCache(cache_path)
        poisoned.data = {k: "未检出" for k in poisoned.data}
        poisoned.flush()

        provider = _Recorder()
        second = build()
        asyncio.run(run_pass6_translate(second, provider, cache_path=cache_path, max_concurrency=1))

        assert provider.calls > 0, "poisoned cache entry was replayed instead of re-translated"
        assert all(
            (b.dst_text or "") != (b.src_text or "") for b in second.pages[0].blocks
        )


# ---------------------------------------------------------------------------
# Table row font sync
# ---------------------------------------------------------------------------


def test_row_font_sync_never_pushes_text_into_the_next_row() -> None:
    """A narrow cell may keep a smaller size, but its text must stay inside its cell.

    Row sync prefers one size per row. When a cell cannot reach that size — here the 27pt
    "Serial Number" column needs two 10.5pt lines in a 16pt row — it keeps the size it
    actually fitted at instead of overflowing into the row below. Overlapping rows are a
    worse defect than an uneven column.
    """
    from fidelpdf.passes.pass7_typesetter import _needed_height, typeset_page

    # Column 0 is 27pt wide (a "Serial Number" style index column); the rest are roomy.
    page = _table_page(
        [
            ["Serial Number", "Inspection Item", "Unit", "Inspection Result"],
            ["1", "Dinocap", "mg/kg", "Not detected"],
            ["2", "Chlorfenvinphos", "mg/kg", "Compliant"],
        ],
        cell_w=[27.3, 95.1, 50.4, 95.1],
    )
    typeset_page(page)

    by_row: dict[int, list[float]] = {}
    for blk in page.blocks:
        assert blk.typeset_result is not None
        row = int(blk.table_cell_ref.split("_r")[1].split("_")[0])
        by_row.setdefault(row, []).append(blk.typeset_result.fitted_font_size)
        # The text must fit the box it was committed into.
        t = blk.typeset_result
        box_h = blk.layout_bbox[3] - blk.layout_bbox[1]
        need = _needed_height(len(t.lines), t.fitted_font_size, t.fitted_line_height)
        assert need <= box_h + 2.5, f"{blk.id} spills into the next row by {need - box_h:.1f}pt"

    # The tight index column is not dragged to the floor...
    assert min(by_row[0]) >= 6.0, f"row 0 dragged below the readable floor: {by_row[0]}"
    # ...and the roomy rows keep one size across all four cells.
    for row in (1, 2):
        assert max(by_row[row]) - min(by_row[row]) <= 0.05, f"row {row} not uniform: {by_row[row]}"
        assert min(by_row[row]) >= 6.0, f"row {row} dragged below the readable floor: {by_row[row]}"


def test_no_table_cell_ends_below_readability_floor() -> None:
    """The anti-overlap fallback must respect the same floor as every other stage."""
    from fidelpdf.passes.pass7_typesetter import typeset_page

    page = _table_page(
        [["Wrapping text that is long", "x"], ["Another fairly long label", "y"]],
        cell_w=[40.0, 20.0],
    )
    typeset_page(page)
    for blk in page.blocks:
        assert blk.typeset_result is not None
        assert blk.typeset_result.fitted_font_size >= 6.0 - 1e-6, (
            blk.id,
            blk.typeset_result.fitted_font_size,
        )


# ---------------------------------------------------------------------------
# Merged cells (a merged label must not be split into one block per column)
# ---------------------------------------------------------------------------


def _merged_cell_vectors(column_x: list[float], row_y: list[float], skip_bottom: set[int]):
    """Vector segments for a table whose bottom row omits the internal rules in `skip_bottom`.

    A missing rule is exactly how a merged cell appears in a real PDF: the column boundary
    simply does not exist for those rows.
    """
    from fidelpdf.passes.pass2_parser import VectorSegment

    segs: list[VectorSegment] = []
    for x in (column_x[0], column_x[-1]):
        segs.append(VectorSegment(x, row_y[0], x, row_y[-1], "V"))
    for y in row_y:
        segs.append(VectorSegment(column_x[0], y, column_x[-1], y, "H"))
    for r in range(len(row_y) - 1):
        for ci in range(1, len(column_x) - 1):
            if r == 0 and ci in skip_bottom:
                continue
            x = column_x[ci]
            segs.append(VectorSegment(x, row_y[r], x, row_y[r + 1], "V"))
    return segs


def test_merged_cell_spans_columns() -> None:
    """A rule that stops short of a row means those columns are merged *for that row*.

    The real report writes `检验结论` in a cell spanning two columns. The grid builder used
    to assume every column rule runs through every row, so it cut the label at the absent
    rule and produced four single-character blocks (`检`|`验`|`结`|`论`).
    """
    from fidelpdf.passes.pass3_layout import _detect_table_grids

    column_x = [50.0, 150.0, 250.0, 350.0]
    row_y = [600.0, 650.0, 700.0]  # bottom -> top
    # Bottom row omits the rule at x=150, so its first two columns are merged.
    segs = _merged_cell_vectors(column_x, row_y, skip_bottom={1})

    grids, _frames = _detect_table_grids(0, segs)
    assert grids, "table grid not detected"
    grid = grids[0]
    bottom = [c for c in grid.cells if c.row == 0]
    top = [c for c in grid.cells if c.row == 1]
    assert len(bottom) == 2, f"bottom row should be 2 merged cells, got {len(bottom)}"
    assert len(top) == 3, f"top row should keep 3 columns, got {len(top)}"
    merged = next(c for c in bottom if c.colspan >= 2)
    assert merged.bbox[2] - merged.bbox[0] > (column_x[1] - column_x[0]) * 1.8


def test_full_grid_has_no_merged_cells() -> None:
    """Guard against over-merging: a complete rule set must yield colspan == 1 everywhere."""
    from fidelpdf.passes.pass3_layout import _detect_table_grids

    column_x = [50.0, 150.0, 250.0, 350.0]
    row_y = [600.0, 650.0, 700.0]
    segs = _merged_cell_vectors(column_x, row_y, skip_bottom=set())

    grids, _frames = _detect_table_grids(0, segs)
    assert grids
    assert all(c.colspan == 1 for c in grids[0].cells), [c.colspan for c in grids[0].cells]


def test_cjk_spacing_normalization() -> None:
    """Spaces between ideographs are letter-spacing artifacts, never word separation."""
    from fidelpdf.passes.pass3_layout import _normalize_cjk_spacing

    # Real defects from the report.
    assert _normalize_cjk_spacing("检 验 报 告") == "检验报告"
    assert _normalize_cjk_spacing("检验项 目") == "检验项目"
    assert _normalize_cjk_spacing("之 日起") == "之日起"
    assert _normalize_cjk_spacing("《绿茶 第 1 部分：基本要求》") == "《绿茶第 1 部分：基本要求》"

    # Latin text, numbers and CJK/Latin boundaries keep their spaces.
    for keep in ("GB/T 14456.1-2017", "Report Number", "SN 0523-1996", "第 1 页/共 6 页", "号之 9"):
        assert _normalize_cjk_spacing(keep) == keep, keep


def test_row_sync_keeps_multi_paragraph_cell_even() -> None:
    """A cell holding several paragraphs gets one size, not one size per paragraph.

    The notes block of a report is eight numbered lines sharing one merged cell. Syncing
    them to the row median re-wrapped the long ones into two lines and pushed them over the
    next item; each paragraph must instead share the cell's tightest size.
    """
    from fidelpdf.passes.pass7_typesetter import _needed_height, typeset_page

    long_en = (
        "1. The report is invalid without a perforation seal and the company's special "
        "seal for inspection reports or the official seal of the inspection unit."
    )
    page = _table_page(
        [
            ["注意事项"],
            [long_en],
            ["2. No copying without approval."],
            ["3. The report is invalid without the signatures of the preparer, reviewer, and approver."],
        ],
        cell_w=[480.0],
    )
    # Turn the whole page into one merged cell so all four blocks share it.
    grid = page.table_grids[0]
    grid.cells = [
        TableCell(cell_id="p0_tbl1_r0_c0", row=0, col=0, colspan=1, bbox=[20.0, 20.0, 500.0, 200.0])
    ]
    for blk in page.blocks:
        blk.table_cell_ref = "p0_tbl1_r0_c0"

    typeset_page(page)

    sizes = {round(b.typeset_result.fitted_font_size, 2) for b in page.blocks if b.typeset_result}
    assert len(sizes) == 1, f"paragraphs in one cell do not share a size: {sorted(sizes)}"

    fs = next(iter(sizes))
    for blk in page.blocks:
        t = blk.typeset_result
        assert t is not None
        box_h = blk.layout_bbox[3] - blk.layout_bbox[1]
        needed = _needed_height(len(t.lines), t.fitted_font_size, t.fitted_line_height)
        assert needed <= box_h + 2.5, (
            f"{blk.id} overflows its box by {needed - box_h:.1f}pt at {fs}pt"
        )


def test_merged_cell_does_not_glue_distant_or_mixed_font_lines() -> None:
    """Merged cells stitch split CJK words (`检|验`) without gluing distant callouts or dims."""
    from fidelpdf.ir.schema import CharMap
    from fidelpdf.passes.pass2_parser import VectorSegment
    from fidelpdf.passes.pass3_layout import rebuild_page_blocks

    def _chars(text: str, x0: float, y0: float, fs: float, adv: float) -> list[CharMap]:
        return [
            CharMap(
                char=ch,
                src_bbox=(x0 + i * adv, y0, x0 + (i + 1) * adv * 0.9, y0 + fs),
                stream_id="main",
                op_index=1,
                elem_index=0,
                code=ord(ch),
                code_index=i,
                baseline_y=y0 + fs * 0.8,
                font_size=fs,
                font_name="Helvetica",
                font_family="sans",
                advance_pt=adv,
            )
            for i, ch in enumerate(text)
        ]

    # Build a 3-column grid whose middle row is merged across all 3 columns (x=30..750, y=50..180).
    segs = [
        VectorSegment(x0=30.0, y0=20.0, x1=750.0, y1=20.0, orientation="H"),
        VectorSegment(x0=30.0, y0=50.0, x1=750.0, y1=50.0, orientation="H"),
        VectorSegment(x0=30.0, y0=180.0, x1=750.0, y1=180.0, orientation="H"),
        VectorSegment(x0=30.0, y0=20.0, x1=30.0, y1=180.0, orientation="V"),
        VectorSegment(x0=250.0, y0=20.0, x1=250.0, y1=50.0, orientation="V"),
        VectorSegment(x0=500.0, y0=20.0, x1=500.0, y1=50.0, orientation="V"),
        VectorSegment(x0=750.0, y0=20.0, x1=750.0, y1=180.0, orientation="V"),
    ]
    chars: list[CharMap] = []
    # (a) Genuine split word inside merged cell (small 4pt gap, same 10pt font)
    chars.extend(_chars("检", 80.0, 62.0, fs=10.0, adv=10.0))
    chars.extend(_chars("验", 94.0, 62.0, fs=10.0, adv=10.0))
    # (b) Left note (7.65pt) + distant right callout (10.63pt) sharing a close baseline
    chars.extend(_chars("1. ASSEMBLY MUST BE STAMPED.", 44.0, 92.0, fs=7.65, adv=4.5))
    chars.extend(_chars("MARK FOR", 637.0, 90.0, fs=10.63, adv=5.2))
    # (c) Three distant CAD dimensions on the exact same baseline (14.88pt)
    chars.extend(_chars("305", 135.0, 130.0, fs=14.88, adv=7.0))
    chars.extend(_chars("305", 305.0, 130.0, fs=14.88, adv=7.0))
    chars.extend(_chars("305", 476.0, 130.0, fs=14.88, adv=7.0))

    grids, blocks = rebuild_page_blocks(0, chars, segs, page_size=(1190.55, 841.89))
    assert grids
    txts = [b.raw_src_text for b in blocks]
    assert "检验" in txts, txts
    note = next(b for b in blocks if b.raw_src_text.startswith("1. ASSEMBLY"))
    callout = next(b for b in blocks if b.raw_src_text == "MARK FOR")
    assert round(note.style.font_size, 2) == 7.65
    assert round(callout.style.font_size, 2) == 10.63
    dims = [b for b in blocks if b.raw_src_text == "305"]
    assert len(dims) == 3, txts


def test_giant_cad_canvas_cell_releases_lines_to_free_layout() -> None:
    """A full-sheet CAD drawing canvas cell (`colspan >= 3`, >=50% W x >=18% H) releases lines."""
    from fidelpdf.ir.schema import CharMap
    from fidelpdf.passes.pass2_parser import VectorSegment
    from fidelpdf.passes.pass3_layout import rebuild_page_blocks

    def _chars(text: str, x0: float, y0: float, fs: float, adv: float) -> list[CharMap]:
        return [
            CharMap(
                char=ch,
                src_bbox=(x0 + i * adv, y0, x0 + (i + 1) * adv * 0.9, y0 + fs),
                stream_id="main",
                op_index=1,
                elem_index=0,
                code=ord(ch),
                code_index=i,
                baseline_y=y0 + fs * 0.8,
                font_size=fs,
                font_name="Helvetica",
                font_family="sans",
                advance_pt=adv,
            )
            for i, ch in enumerate(text)
        ]

    # Full-A3 border with 4 columns, a giant open canvas row (y=30..700, 1128x670), and a title-block row (y=700..820).
    segs = [
        VectorSegment(x0=30.0, y0=30.0, x1=1158.0, y1=30.0, orientation="H"),
        VectorSegment(x0=30.0, y0=700.0, x1=1158.0, y1=700.0, orientation="H"),
        VectorSegment(x0=30.0, y0=820.0, x1=1158.0, y1=820.0, orientation="H"),
        VectorSegment(x0=30.0, y0=30.0, x1=30.0, y1=820.0, orientation="V"),
        VectorSegment(x0=300.0, y0=700.0, x1=300.0, y1=820.0, orientation="V"),
        VectorSegment(x0=600.0, y0=700.0, x1=600.0, y1=820.0, orientation="V"),
        VectorSegment(x0=900.0, y0=700.0, x1=900.0, y1=820.0, orientation="V"),
        VectorSegment(x0=1158.0, y0=30.0, x1=1158.0, y1=820.0, orientation="V"),
    ]
    chars = (
        _chars("1. ASSEMBLY MUST BE STAMPED.", 44.0, 500.0, fs=7.65, adv=4.5)
        + _chars("MARK FOR", 637.0, 498.0, fs=10.63, adv=5.2)
        + _chars("ALL-WOOD", 637.0, 512.0, fs=10.63, adv=5.2)
        + _chars("PALLETS", 637.0, 526.0, fs=10.63, adv=5.2)
        + _chars("TITLE", 950.0, 740.0, fs=9.0, adv=5.0)
    )
    _, blocks = rebuild_page_blocks(0, chars, segs, page_size=(1190.55, 841.89))
    note = next(b for b in blocks if b.raw_src_text.startswith("1. ASSEMBLY"))
    title = next(b for b in blocks if b.raw_src_text == "TITLE")
    assert note.block_type != "table_cell"
    assert title.block_type == "table_cell"
    # No overlap between note and right callout blocks.
    for other in blocks:
        if other.id == note.id or other.id == title.id:
            continue
        ov_x = min(note.src_bbox[2], other.src_bbox[2]) - max(note.src_bbox[0], other.src_bbox[0])
        ov_y = min(note.src_bbox[3], other.src_bbox[3]) - max(note.src_bbox[1], other.src_bbox[1])
        assert not (ov_x > 2.0 and ov_y > 1.5), (note.src_bbox, other.src_bbox, other.raw_src_text)


def test_released_canvas_line_not_sucked_into_adjacent_cell_and_no_inverted_bbox() -> None:
    """Lines inside a released canvas cell must not leak into adjacent row via +-2pt tolerance."""
    from fidelpdf.ir.schema import CharMap
    from fidelpdf.passes.pass2_parser import VectorSegment
    from fidelpdf.passes.pass3_layout import _make_block, _TextLine, rebuild_page_blocks

    def _chars(text: str, x0: float, y0: float, fs: float, adv: float) -> list[CharMap]:
        return [
            CharMap(
                char=ch,
                src_bbox=(x0 + i * adv, y0, x0 + (i + 1) * adv * 0.9, y0 + fs),
                stream_id="main",
                op_index=1,
                elem_index=0,
                code=ord(ch),
                code_index=i,
                baseline_y=y0 + fs * 0.8,
                font_size=fs,
                font_name="Helvetica",
                font_family="sans",
                advance_pt=adv,
            )
            for i, ch in enumerate(text)
        ]

    # Giant canvas row y=30..698.8 directly above table row y=698.8..735.6 (A3 sheet).
    segs = [
        VectorSegment(x0=30.0, y0=30.0, x1=1158.0, y1=30.0, orientation="H"),
        VectorSegment(x0=30.0, y0=698.8, x1=1158.0, y1=698.8, orientation="H"),
        VectorSegment(x0=30.0, y0=735.6, x1=1158.0, y1=735.6, orientation="H"),
        VectorSegment(x0=30.0, y0=30.0, x1=30.0, y1=735.6, orientation="V"),
        VectorSegment(x0=300.0, y0=698.8, x1=300.0, y1=735.6, orientation="V"),
        VectorSegment(x0=600.0, y0=698.8, x1=600.0, y1=735.6, orientation="V"),
        VectorSegment(x0=900.0, y0=698.8, x1=900.0, y1=735.6, orientation="V"),
        VectorSegment(x0=1158.0, y0=30.0, x1=1158.0, y1=735.6, orientation="V"),
    ]
    chars = (
        _chars("C. DO NOT USE FORMALDEHYDE", 52.6, 694.4, fs=6.0, adv=4.0)
        + _chars("2. MOISTURE CONTENT LIMIT", 43.8, 702.9, fs=6.0, adv=4.0)
        + _chars("3. DECAY NOT PERMITTED", 43.8, 711.5, fs=6.0, adv=4.0)
    )
    _, blocks = rebuild_page_blocks(0, chars, segs, page_size=(1190.55, 841.89))
    blk_c = next(b for b in blocks if b.raw_src_text.startswith("C."))
    blk_2 = next(b for b in blocks if b.raw_src_text.startswith("2."))
    assert blk_c.block_type != "table_cell"
    assert blk_c.layout_bbox[1] < blk_c.layout_bbox[3]
    assert blk_c.layout_bbox[3] <= blk_2.layout_bbox[1] + 0.5

    # Also verify a multi-block cell whose first line sits inside top padding never inverts.
    cell = TableCell(
        cell_id="c_pad", row=0, col=0, colspan=1, bbox=[40.0, 698.8, 400.0, 735.6], padding=[6.5, 2.0, 2.0, 2.0]
    )
    c_top = _chars("Top line inside padding", 45.0, 699.5, fs=7.0, adv=4.0)
    ln = _TextLine(
        chars=c_top,
        text="Top line inside padding",
        bbox=(45.0, 699.5, 137.0, 704.8),
        baseline_y=704.0,
        font_size=7.0,
        font_name="Helvetica",
        font_family="sans",
        is_bold=False,
        is_italic=False,
        fill_rgb=(0, 0, 0),
        fill_cmyk=None,
        table_cell_ref="c_pad",
    )
    mb = _make_block(0, 1, [ln], 42.0, 398.0, cell, 7.0, cell_multi=True, next_y0=706.5)
    assert mb.layout_bbox[1] <= mb.src_bbox[1]
    assert mb.layout_bbox[1] < mb.layout_bbox[3]


def test_alpha_dot_list_items_split_after_sentence_end_without_splitting_initials() -> None:
    """`A. ...` / `B. ...` split after a sentence end, while `J. Smith` stays merged."""
    from fidelpdf.passes.pass3_layout import _should_merge_lines, _TextLine

    def _ln(text: str, y0: float) -> _TextLine:
        return _TextLine(
            chars=[],
            text=text,
            bbox=(50.0, y0, 320.0, y0 + 8.0),
            baseline_y=y0 + 6.5,
            font_size=7.65,
            font_name="Helvetica",
            font_family="sans",
            is_bold=False,
            is_italic=False,
            fill_rgb=(0, 0, 0),
            fill_cmyk=None,
        )

    assert _should_merge_lines(_ln("A. USE ONLY RECYCLED SOURCES.", 100.0), _ln("B. COMPLY WITH ISPM-15.", 110.0), 300.0) is False
    assert _should_merge_lines(_ln("The study conducted by", 100.0), _ln("J. Smith showed clear gain.", 110.0), 300.0) is True
