"""Tests for Milestone 2 Vision-Vector Dual-Track Layout Fusion (PP-DocLayoutV3 + vector lines)."""

from __future__ import annotations

from pathlib import Path

from fidelpdf.ir.schema import CharMap
from fidelpdf.passes.pass3_layout import rebuild_page_blocks
from fidelpdf.vision.layout_detector import VisualRegion, detect_page_layout, vision_layout_available


def _mk_line_chars(text: str, x0: float, y0: float, fs: float = 10.0, adv: float = 5.5) -> list[CharMap]:
    chars: list[CharMap] = []
    cx = x0
    for idx, ch in enumerate(text):
        chars.append(
            CharMap(
                char=ch,
                src_bbox=(cx, y0, cx + adv * 0.9, y0 + fs),
                stream_id="main",
                op_index=1,
                elem_index=0,
                code=ord(ch),
                code_index=idx,
                baseline_y=y0 + fs * 0.8,
                font_size=fs,
                font_name="Helvetica",
                font_family="sans",
                advance_pt=adv,
            )
        )
        cx += adv
    return chars


def test_vision_fusion_locks_formula_chart_and_separates_columns() -> None:
    chars: list[CharMap] = []
    # Paragraph title + left column + right column + display_formula + chart label
    chars.extend(_mk_line_chars("1. Overview", 50.0, 60.0, fs=12.0))
    chars.extend(_mk_line_chars("Left column body line one.", 50.0, 95.0, fs=10.0))
    chars.extend(_mk_line_chars("Left column body line two.", 50.0, 110.0, fs=10.0))
    chars.extend(_mk_line_chars("Right column body line one.", 310.0, 95.0, fs=10.0))
    chars.extend(_mk_line_chars("Right column body line two.", 310.0, 110.0, fs=10.0))
    chars.extend(_mk_line_chars("E = mc^2 + alpha", 180.0, 200.0, fs=11.0))
    chars.extend(_mk_line_chars("Axis 50% growth", 120.0, 320.0, fs=9.0))

    vrs = [
        VisualRegion(label="paragraph_title", score=0.90, bbox=(45.0, 55.0, 180.0, 78.0), order=0),
        VisualRegion(label="text", score=0.95, bbox=(45.0, 88.0, 285.0, 130.0), order=1),
        VisualRegion(label="text", score=0.95, bbox=(305.0, 88.0, 545.0, 130.0), order=2),
        VisualRegion(label="display_formula", score=0.92, bbox=(160.0, 192.0, 350.0, 222.0), order=3),
        VisualRegion(label="chart", score=0.88, bbox=(100.0, 280.0, 400.0, 380.0), order=4),
    ]
    _, blocks = rebuild_page_blocks(0, chars, [], visual_regions=vrs, page_size=(595.0, 842.0))

    by_txt = {b.src_text: b for b in blocks}
    assert by_txt["1. Overview"].block_type == "title"
    assert not by_txt["1. Overview"].locked

    math_blk = by_txt["E = mc^2 + alpha"]
    chart_blk = by_txt["Axis 50% growth"]
    assert math_blk.locked is True and math_blk.block_type == "display_math"
    assert chart_blk.locked is True

    left_blk = next(b for b in blocks if "Left column" in b.src_text)
    right_blk = next(b for b in blocks if "Right column" in b.src_text)
    assert left_blk.id != right_blk.id
    assert left_blk.layout_bbox[2] <= right_blk.layout_bbox[0]


def test_vision_fusion_borderless_table_columns() -> None:
    chars: list[CharMap] = []
    chars.extend(_mk_line_chars("Physical state", 60.0, 150.0, fs=9.0))
    chars.extend(_mk_line_chars("Solid powder", 240.0, 150.0, fs=9.0))
    chars.extend(_mk_line_chars("Odour threshold", 60.0, 175.0, fs=9.0))
    chars.extend(_mk_line_chars("Not available", 240.0, 175.0, fs=9.0))

    vrs = [VisualRegion(label="table", score=0.93, bbox=(50.0, 140.0, 420.0, 200.0), order=0)]
    _, blocks = rebuild_page_blocks(0, chars, [], visual_regions=vrs, page_size=(595.0, 842.0))

    assert len(blocks) == 4
    assert all(b.block_type == "table_cell" for b in blocks)
    left_cells = [b for b in blocks if "Physical" in b.src_text or "Odour" in b.src_text]
    right_cells = [b for b in blocks if "Solid" in b.src_text or "Not available" in b.src_text]
    assert len(left_cells) == 2 and len(right_cells) == 2
    for lc in left_cells:
        for rc in right_cells:
            assert lc.layout_bbox[2] <= rc.layout_bbox[0]


def test_real_pp_doc_layoutv3_detect_page_layout(make_sample_pdf) -> None:
    assert vision_layout_available() is True
    pdf_path: Path = make_sample_pdf()
    regions = detect_page_layout(pdf_path, 0, 595.0, 842.0)
    assert isinstance(regions, list)
    assert len(regions) >= 1
    for r in regions:
        assert 0.0 <= r.bbox[0] < r.bbox[2] <= 595.0
        assert 0.0 <= r.bbox[1] < r.bbox[3] <= 842.0


def test_fragment_absorption_merges_nested_inline_fragments() -> None:
    chars: list[CharMap] = []
    # Multi-line parent paragraph spanning x=50..290, y=100..138
    chars.extend(_mk_line_chars("First parent paragraph line wide enough here", 50.0, 100.0, fs=10.0))
    chars.extend(_mk_line_chars("Second line of parent paragraph span", 50.0, 114.0, fs=10.0))
    # Tiny fragment on same row separated slightly -> captured by overlapping small VR before absorption
    chars.extend(_mk_line_chars("bit", 262.0, 114.0, fs=10.0))
    chars.extend(_mk_line_chars("Third closing line of paragraph here", 50.0, 128.0, fs=10.0))

    vrs = [
        VisualRegion(label="text", score=0.95, bbox=(45.0, 95.0, 295.0, 145.0), order=0),
        VisualRegion(label="text", score=0.90, bbox=(258.0, 112.0, 285.0, 126.0), order=1),
    ]
    _, blocks = rebuild_page_blocks(0, chars, [], visual_regions=vrs, page_size=(595.0, 842.0))
    assert len(blocks) == 1
    assert "bit" in blocks[0].src_text
    assert "Third closing" in blocks[0].src_text
