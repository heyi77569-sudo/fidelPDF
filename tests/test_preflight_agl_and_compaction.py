"""Regression tests for FIX-050: full Adobe Glyph List (AGL2UV) in Pass 1 font audit."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pikepdf
import pytest

from fidelpdf.errors import WARN_FONT_GARBLED_LOCKED
from fidelpdf.ir.schema import BlockIR, BlockStyle, CharMap, PageIR, PagePreflight
from fidelpdf.passes.pass1_preflight import audit_page_fonts
from fidelpdf.passes.pass4_guard import apply_pass4_guard
from fidelpdf.passes.pass7_typesetter import typeset_page
from fidelpdf.pipeline import FidelPDFEngine

_CORPUS_DIR = Path("corpus/02_academic_twocol")
_HYDROLOGY_PDF = _CORPUS_DIR / "flow_duration_curves_afforestation_jhydrol_en.pdf"
_IEEE_STEREO_PDF = _CORPUS_DIR / "realtime_temporal_stereo_matching_ieee_en.pdf"


def _make_page_with_differences(glyph_names: list[str]) -> tuple[pikepdf.Pdf, pikepdf.Page]:
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(612, 792))
    diffs = pikepdf.Array([160] + [pikepdf.Name(g) for g in glyph_names])
    enc = pikepdf.Dictionary(Type=pikepdf.Name("/Encoding"), Differences=diffs)
    font = pikepdf.Dictionary(
        Type=pikepdf.Name("/Font"),
        Subtype=pikepdf.Name("/Type1"),
        BaseFont=pikepdf.Name("/ABCDEF+TestFont"),
        Encoding=enc,
    )
    page[pikepdf.Name("/Resources")] = pikepdf.Dictionary(
        Font=pikepdf.Dictionary(F1=font)
    )
    return pdf, page


def test_audit_page_fonts_accepts_standard_agl_and_rejects_custom_garbled_glyphs() -> None:
    _pdf1, agl_page = _make_page_with_differences([
        "/fraction", "/breve", "/caron", "/ogonek", "/Aring", "/Ccedilla",
        "/infinity", "/summation", "/fi", "/fl", "/apple",
    ])
    assert audit_page_fonts(agl_page) == {}

    _pdf2, garbled_page = _make_page_with_differences(["/g1", "/g2", "/g3", "/g4", "/g5"])
    suspects = audit_page_fonts(garbled_page)
    assert "/F1" in suspects
    assert suspects["/F1"].reason == "custom_differences_unmapped"


@pytest.mark.skipif(
    not (_HYDROLOGY_PDF.exists() and _IEEE_STEREO_PDF.exists()),
    reason="Archived corpus PDFs not present locally",
)
def test_hydrology_affiliations_unlocked_and_ieee_stereo_native_vector_compacted() -> None:
    eng = FidelPDFEngine()
    with tempfile.TemporaryDirectory() as td:
        ir_h = eng.parse(_HYDROLOGY_PDF, Path(td) / "h", pages_spec="1")
        pg_h = ir_h.pages[0]
        assert pg_h.preflight.route_channel == "native_vector"
        assert pg_h.preflight.metrics.suspect_fonts == []
        assert all(WARN_FONT_GARBLED_LOCKED not in b.warnings for b in pg_h.blocks)
        affil_blocks = [
            b for b in pg_h.blocks
            if "University of Melbourne" in (b.src_text or "") or "CSIRO" in (b.src_text or "")
        ]
        assert len(affil_blocks) >= 1
        assert all(not b.locked for b in affil_blocks)

        ir_i = eng.parse(_IEEE_STEREO_PDF, Path(td) / "i", pages_spec="1")
        pg_i = ir_i.pages[0]
        assert pg_i.preflight.route_channel == "native_vector"
        assert pg_i.preflight.metrics.suspect_fonts == []
        for b in pg_i.blocks:
            if not b.locked and b.src_text:
                n_zh = max(2, int(len(b.src_text) * 0.30))
                b.dst_text = ("立体匹配算法" * (n_zh // 6 + 1))[:n_zh]
        typeset_page(pg_i)

        # Left-column blocks (including section titles) should compact dead voids upward cleanly.
        left_col = sorted(
            [
                b for b in pg_i.blocks
                if b.block_type in ("paragraph", "title")
                and not b.locked
                and b.src_bbox[0] < 160.0
                and b.src_bbox[2] < 320.0
            ],
            key=lambda b: b.src_bbox[1],
        )
        assert len(left_col) >= 4
        compacted_any = any(b.layout_bbox[1] < b.src_bbox[1] - 5.0 for b in left_col[1:])
        assert compacted_any
        for prev_b, curr_b in zip(left_col, left_col[1:]):
            ptr = prev_b.typeset_result
            if ptr is not None:
                prev_bot = prev_b.layout_bbox[1] + len(ptr.lines) * ptr.fitted_font_size * ptr.fitted_line_height + 1.5
                assert (curr_b.layout_bbox[1] - prev_bot) <= 18.0


def test_inline_math_masking_uses_exact_positions_and_never_carves_prose_words() -> None:
    raw = "where ∆g(p, q) is the geometric distance, and s and n regulate grouping."
    chars: list[CharMap] = []
    math_idxs = {6, 9, 12, 46, 52}  # ∆, p, q, standalone 's', standalone 'n'
    for idx, ch in enumerate(raw):
        x0 = 50.0 + idx * 5.0
        chars.append(
            CharMap(
                char=ch,
                font_name="FLGMHU+CMMI10" if idx in math_idxs else "BWWEYN+NimbusRomNo9L-Regu",
                font_size=10.0,
                baseline_y=120.0,
                src_bbox=[x0, 110.0, x0 + 4.5, 120.0],
                op_index=idx,
                stream_id="page",
                elem_index=0,
                code=ord(ch),
                advance_pt=4.5,
            )
        )
    blk = BlockIR(
        id="p1_b12",
        block_type="paragraph",
        src_bbox=[48.0, 108.0, 450.0, 125.0],
        layout_bbox=[48.0, 108.0, 450.0, 125.0],
        raw_src_text=raw,
        src_text=raw,
        style=BlockStyle(font_size=10.0),
    )
    pg = PageIR(
        page_index=1,
        width=612.0,
        height=792.0,
        media_box=[0.0, 0.0, 612.0, 792.0],
        crop_box=[0.0, 0.0, 612.0, 792.0],
        preflight=PagePreflight(route_channel="native_vector"),
        blocks=[blk],
    )
    apply_pass4_guard(pg, chars)
    # "is" and "distance" MUST remain completely intact — never "i{{KEEP}}" or "di{{KEEP}}ta{{KEEP}}ce".
    assert " is the geometric distance, " in blk.src_text
    assert not any(tok.text.endswith(",") for tok in blk.protected_tokens.values())
    assert "{{KEEP_0}}" in blk.src_text

