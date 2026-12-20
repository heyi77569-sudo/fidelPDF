"""Tests for FIX-033: Pass 3 vision-first table authority and archetype layout profiles."""

from __future__ import annotations

from dataclasses import dataclass

from fidelpdf.ir.schema import CharMap
from fidelpdf.passes.pass2_parser import VectorSegment
from fidelpdf.passes.pass3_layout import _TextLine, _should_merge_lines, rebuild_page_blocks
from fidelpdf.passes.pass3_vision_fusion import classify_page_archetype


@dataclass
class _VR:
    label: str
    bbox: tuple[float, float, float, float]
    score: float = 0.90


def _char(ch: str, x0: float, y0: float, x1: float, y1: float, fs: float = 10.0) -> CharMap:
    return CharMap(
        char=ch,
        src_bbox=(x0, y0, x1, y1),
        stream_id="main",
        op_index=0,
        elem_index=0,
        code=ord(ch),
        advance_pt=x1 - x0,
        font_key="/F1",
        font_name="Arial",
        font_family="sans",
        font_size=fs,
        baseline_y=y1 - 1.0,
    )


def _line(text: str, x0: float, y0: float, x1: float, y1: float, fs: float = 10.0) -> _TextLine:
    step = max((x1 - x0) / max(len(text), 1), 1.0)
    chars = [_char(c, x0 + i * step, y0, x0 + (i + 1) * step, y1, fs=fs) for i, c in enumerate(text)]
    return _TextLine(
        chars=chars,
        text=text,
        bbox=(x0, y0, x1, y1),
        baseline_y=y1 - 1.0,
        font_size=fs,
        font_name="Arial",
        font_family="sans",
        is_bold=False,
        is_italic=False,
        fill_rgb=(0, 0, 0),
        fill_cmyk=None,
    )


def test_classify_page_archetype_routes_four_profiles() -> None:
    assert classify_page_archetype(None, [], (595.0, 842.0)).strict_table_authority is False

    cad = classify_page_archetype(
        [_VR("image", (100, 100, 500, 500)), _VR("image", (550, 100, 900, 500)), _VR("image", (100, 550, 500, 700)), _VR("table", (627, 695, 1158, 834))],
        [],
        (1191.0, 842.0),
    )
    assert cad.archetype == "cad_drawing" and cad.strict_table_authority is True

    tbl = classify_page_archetype([_VR("table", (10, 80, 585, 760), 0.98)], [], (595.0, 842.0))
    assert tbl.archetype == "table_form"

    acad = classify_page_archetype(
        [
            _VR("header", (40, 20, 550, 40)),
            _VR("footer", (40, 750, 550, 770)),
            _VR("text", (40, 60, 280, 300)),
            _VR("text", (310, 60, 550, 300)),
            _VR("text", (40, 320, 280, 600)),
            _VR("text", (310, 320, 550, 600)),
            _VR("display_formula", (60, 620, 260, 660)),
        ],
        [],
        (595.0, 780.0),
    )
    assert acad.archetype == "academic_prose" and acad.prose_row_gap_mult == 2.4

    bro = classify_page_archetype(
        [_VR("image", (40, 40, 500, 400)), _VR("paragraph_title", (550, 60, 900, 100)), _VR("text", (550, 120, 900, 280))],
        [],
        (1120.0, 640.0),
    )
    assert bro.archetype == "brochure_poster"


def test_vision_table_authority_clips_cad_border_and_rejects_packaging_frame() -> None:
    # A3 outer frame shares bottom & right edges with Title Block [627..1158, 695..834].
    cad_vecs = [
        VectorSegment(27, 27, 1158, 27, "H"),
        VectorSegment(27, 695, 1158, 695, "H"),
        VectorSegment(27, 765, 1158, 765, "H"),
        VectorSegment(27, 834, 1158, 834, "H"),
        VectorSegment(27, 27, 27, 834, "V"),
        VectorSegment(627, 695, 627, 834, "V"),
        VectorSegment(900, 695, 900, 834, "V"),
        VectorSegment(1158, 27, 1158, 834, "V"),
    ]
    chars = [_char(c, 60 + i * 7, 710, 66 + i * 7, 720) for i, c in enumerate("1.NOTES")]
    chars += [_char(c, 650 + i * 7, 715, 656 + i * 7, 725) for i, c in enumerate("TITLE")]
    vrs = [
        _VR("image", (50, 50, 550, 650), 0.90),
        _VR("table", (627, 695, 1158, 834), 0.85),
    ]
    grids, blocks = rebuild_page_blocks(0, chars, cad_vecs, visual_regions=vrs, page_size=(1191.0, 842.0))
    assert len(grids) == 1
    assert grids[0].bbox[0] >= 610.0 and grids[0].bbox[1] >= 680.0
    notes_blk = next(b for b in blocks if "NOTES" in b.src_text)
    assert notes_blk.table_cell_ref is None
    title_blk = next(b for b in blocks if "TITLE" in b.src_text)
    assert title_blk.table_cell_ref is not None

    # Packaging 2x2 frame without visual `table` -> rejected to frame_boxes.
    pkg_vecs = [
        VectorSegment(50, 50, 950, 50, "H"),
        VectorSegment(50, 300, 950, 300, "H"),
        VectorSegment(50, 550, 950, 550, "H"),
        VectorSegment(50, 50, 50, 550, "V"),
        VectorSegment(500, 50, 500, 550, "V"),
        VectorSegment(950, 50, 950, 550, "V"),
    ]
    p_chars = [_char(c, 100 + i * 8, 120, 107 + i * 8, 134, fs=14.0) for i, c in enumerate("BAG")]
    p_vrs = [_VR("text", (80, 100, 300, 180), 0.92), _VR("image", (520, 80, 900, 500), 0.90)]
    p_grids, p_blocks = rebuild_page_blocks(0, p_chars, pkg_vecs, visual_regions=p_vrs, page_size=(1120.0, 640.0))
    assert p_grids == []
    assert all(b.table_cell_ref is None for b in p_blocks)


def test_vision_table_authority_fallback_keeps_dense_unlabeled_data_table() -> None:
    vecs: list[VectorSegment] = []
    for r in range(5):
        y = 100.0 + r * 24.0
        vecs.append(VectorSegment(60.0, y, 420.0, y, "H"))
    for c in range(5):
        x = 60.0 + c * 90.0
        vecs.append(VectorSegment(x, 100.0, x, 196.0, "V"))
    chars = [_char(c, 70 + i * 7, 108, 76 + i * 7, 118) for i, c in enumerate("ITEM")]
    vrs = [_VR("text", (60.0, 20.0, 400.0, 60.0), 0.90)]
    grids, _blocks = rebuild_page_blocks(0, chars, vecs, visual_regions=vrs, page_size=(595.0, 842.0))
    assert len(grids) == 1
    assert grids[0].row_count == 4 and grids[0].col_count == 4


def test_vision_prose_cohesion_merges_mid_sentence_short_line_before_long_token() -> None:
    from fidelpdf.passes.pass3_vision_fusion import PageLayoutProfile

    acad = PageLayoutProfile(
        archetype="academic_prose",
        prose_row_gap_mult=2.4,
        prose_baseline_mult=1.68,
        prose_dy_mult=0.92,
        prose_short_line_ratio=0.72,
    )
    prev = _line("Results are available at", 50.0, 100.0, 165.0, 110.0, fs=10.0)
    cont = _line("https://example.org/superlongpath", 50.0, 113.0, 260.0, 123.0, fs=10.0)
    assert _should_merge_lines(prev, cont, col_width=240.0, vr_label="text", profile=acad) is True

    # Sentence-ended short line followed by a heading / list still splits.
    end_prev = _line("This concludes section one.", 50.0, 100.0, 175.0, 110.0, fs=10.0)
    nxt_item = _line("1. Next section heading", 50.0, 113.0, 210.0, 123.0, fs=10.0)
    assert _should_merge_lines(end_prev, nxt_item, col_width=240.0, vr_label="text", profile=acad) is False
