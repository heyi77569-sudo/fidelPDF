"""Tests for Milestone 2 Vision-Vector Dual-Track Layout Fusion (PP-DocLayoutV3 + vector lines)."""

from __future__ import annotations

from pathlib import Path

from fidelpdf.ir.schema import CharMap
from fidelpdf.passes.pass3_layout import rebuild_page_blocks
from fidelpdf.vision.layout_detector import VisualRegion, detect_page_layout, vision_layout_available


def _mk_line_chars(
    text: str,
    x0: float,
    y0: float,
    fs: float = 10.0,
    adv: float = 5.5,
    rgb: tuple[int, int, int] = (0, 0, 0),
    font_name: str = "Helvetica",
) -> list[CharMap]:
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
                font_name=font_name,
                font_family="sans",
                advance_pt=adv,
                fill_rgb=rgb,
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


def test_vision_prose_stitches_justified_same_row_fragments() -> None:
    chars: list[CharMap] = []
    fs = 9.5
    chars.extend(_mk_line_chars("First normal justified line covering the full column width here", 306.0, 100.0, fs=fs, adv=3.9))
    # Justified row with ~11.5pt gaps and slight y0 jitter (mirrors Frontiers P3)
    chars.extend(_mk_line_chars("0.22 μm", 306.5, 113.0, fs=fs, adv=4.2))
    chars.extend(_mk_line_chars("membrane", 347.5, 112.2, fs=fs, adv=4.5))
    chars.extend(_mk_line_chars("filter", 399.5, 112.2, fs=fs, adv=3.4))
    chars.extend(_mk_line_chars("at", 428.5, 113.4, fs=fs, adv=3.3))
    chars.extend(_mk_line_chars("different", 446.6, 112.2, fs=fs, adv=3.5))
    chars.extend(_mk_line_chars("time", 489.8, 112.8, fs=fs, adv=4.1))
    chars.extend(_mk_line_chars("intervals", 518.1, 112.2, fs=fs, adv=3.5))
    chars.extend(_mk_line_chars("Third closing justified line continuing the same paragraph cleanly.", 306.0, 125.0, fs=fs, adv=3.6))

    vrs = [VisualRegion(label="text", score=0.96, bbox=(302.0, 96.0, 554.0, 140.0), order=0)]
    _, blocks = rebuild_page_blocks(0, chars, [], visual_regions=vrs, page_size=(595.0, 842.0))
    assert len(blocks) == 1
    assert "0.22 μm membrane filter at different time intervals" in blocks[0].src_text


def test_vision_prose_merges_pure_colored_citation_and_indented_first_line() -> None:
    gray = (109, 111, 113)
    black = (0, 0, 0)
    chars: list[CharMap] = []
    chars.extend(_mk_line_chars("Indented opening line of a paragraph with prose", 58.0, 100.0, fs=9.5, adv=4.6, rgb=black))
    chars.extend(_mk_line_chars("(Saravanakumar et al., 2020; Zhang et al., 2020)", 45.0, 112.0, fs=9.5, adv=4.6, rgb=gray))
    chars.extend(_mk_line_chars("continues smoothly into the next black line here.", 45.0, 124.0, fs=9.5, adv=4.6, rgb=black))

    vrs = [VisualRegion(label="text", score=0.97, bbox=(41.0, 96.0, 290.0, 140.0), order=0)]
    _, blocks = rebuild_page_blocks(0, chars, [], visual_regions=vrs, page_size=(595.0, 842.0))
    assert len(blocks) == 1
    assert "Saravanakumar" in blocks[0].src_text
    assert "continues smoothly" in blocks[0].src_text


def test_vision_prose_still_splits_subheading_list_and_paragraph_break() -> None:
    black = (0, 0, 0)
    blue = (0, 110, 190)
    chars: list[CharMap] = []
    chars.extend(_mk_line_chars("First paragraph ends short here.", 45.0, 100.0, fs=9.5, adv=4.5, rgb=black))
    chars.extend(_mk_line_chars("Second paragraph starts cleanly on a new line here.", 45.0, 112.0, fs=9.5, adv=4.5, rgb=black))
    chars.extend(_mk_line_chars("Methods Summary", 45.0, 124.0, fs=9.5, adv=4.5, rgb=blue, font_name="Helvetica-Bold"))
    chars.extend(_mk_line_chars("Body text right under the bold blue subheading line.", 45.0, 136.0, fs=9.5, adv=4.5, rgb=black))
    chars.extend(_mk_line_chars("1. First numbered list item inside text box.", 45.0, 148.0, fs=9.5, adv=4.5, rgb=black))
    chars.extend(_mk_line_chars("2. Second numbered list item inside text box.", 45.0, 160.0, fs=9.5, adv=4.5, rgb=black))

    vrs = [VisualRegion(label="text", score=0.95, bbox=(41.0, 96.0, 310.0, 178.0), order=0)]
    _, blocks = rebuild_page_blocks(0, chars, [], visual_regions=vrs, page_size=(595.0, 842.0))
    txts = [b.src_text for b in blocks]
    assert len(blocks) == 6
    assert txts[0].startswith("First paragraph")
    assert txts[1].startswith("Second paragraph")
    assert txts[2] == "Methods Summary"
    assert txts[3].startswith("Body text")
    assert txts[4].startswith("1. First")
    assert txts[5].startswith("2. Second")


def test_vision_prose_merges_two_line_indented_paragraph_with_short_tail() -> None:
    chars: list[CharMap] = []
    chars.extend(_mk_line_chars("Indented opening line filling nearly the entire column width", 60.0, 100.0, fs=9.5, adv=3.8))
    chars.extend(_mk_line_chars("respectively.", 45.0, 112.0, fs=9.5, adv=4.3))

    vrs = [VisualRegion(label="text", score=0.96, bbox=(41.0, 96.0, 295.0, 128.0), order=0)]
    _, blocks = rebuild_page_blocks(0, chars, [], visual_regions=vrs, page_size=(595.0, 842.0))
    assert len(blocks) == 1
    assert blocks[0].src_text.endswith("respectively.")
