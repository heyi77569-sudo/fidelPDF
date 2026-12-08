"""Tests for Milestone 3 Stage C: RapidOCR + OpenCV background inpainting for bypass_visual pages."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pikepdf
import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFont

from fidelpdf.fonts.resolver import resolve_font
from fidelpdf.ir.schema import BlockIR, BlockStyle
from fidelpdf.passes.pass3_layout import _TextLine, cluster_lines_into_blocks
from fidelpdf.passes.pass6_translator import MockTranslatorProvider
from fidelpdf.pipeline import FidelPDFEngine
from fidelpdf.qa_gate import evaluate_rendered_pdf
from fidelpdf.vision.ocr_inpaint import (
    _estimate_fg_bg_rgb,
    _is_valid_ocr_line,
    _quad_line_height,
    inpaint_page_image,
    vision_ocr_available,
)


def test_ocr_fg_bg_color_and_inpaint() -> None:
    img = Image.new("RGB", (400, 200), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, 390, 90], fill=(15, 35, 80))
    spec = resolve_font("sans", False, False, "Banner Title")
    font = ImageFont.truetype(spec.path, 28)
    draw.text((30, 32), "DARK BANNER", fill=(255, 255, 255), font=font)
    draw.text((30, 120), "Light body text", fill=(20, 20, 20), font=font)

    arr = np.asarray(img)
    fg_dark, bg_dark = _estimate_fg_bg_rgb(arr, 25, 28, 260, 72)
    assert min(fg_dark) >= 200 and bg_dark[2] > bg_dark[0] + 30

    fg_light, bg_light = _estimate_fg_bg_rgb(arr, 25, 115, 260, 160)
    assert max(fg_light) <= 80 and min(bg_light) >= 240

    blks = [
        BlockIR(id="b1", src_bbox=[25.0, 28.0, 260.0, 72.0], layout_bbox=[25.0, 28.0, 260.0, 72.0], style=BlockStyle()),
        BlockIR(id="b2", src_bbox=[25.0, 115.0, 260.0, 160.0], layout_bbox=[25.0, 115.0, 260.0, 160.0], style=BlockStyle()),
    ]
    cleaned = inpaint_page_image(img, 400.0, 200.0, blks, use_base_locked=True)
    c_arr = np.asarray(cleaned)
    # White text on dark banner should be erased cleanly back to dark navy background
    banner_patch = c_arr[32:68, 30:220]
    assert int(banner_patch.max()) < 140
    # Dark text on white paper should be erased cleanly back to white
    body_patch = c_arr[120:155, 30:220]
    assert int(body_patch.min()) > 220


def test_scanned_pdf_e2e_ocr_inpaint_translate_render(tmp_path: Path) -> None:
    assert vision_ocr_available() is True
    # Synthesize full-page raster scanned PDF (classify as scan_or_image -> bypass_visual -> ocr_inpainted)
    img_w, img_h = 1190, 1684
    img = Image.new("RGB", (img_w, img_h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    spec = resolve_font("sans", False, False, "Safety Datasheet Overview")
    font_h = ImageFont.truetype(spec.path, 48)
    font_p = ImageFont.truetype(spec.path, 34)
    draw.text((100, 140), "Safety Datasheet Overview", fill=(0, 0, 0), font=font_h)
    draw.text((100, 260), "Operating temperature range is stable at ambient conditions.", fill=(20, 20, 20), font=font_p)

    pdf_path = tmp_path / "scanned.pdf"
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    xobj = pdf.make_stream(img.tobytes())
    xobj["/Type"] = pikepdf.Name("/XObject")
    xobj["/Subtype"] = pikepdf.Name("/Image")
    xobj["/Width"] = img_w
    xobj["/Height"] = img_h
    xobj["/ColorSpace"] = pikepdf.Name("/DeviceRGB")
    xobj["/BitsPerComponent"] = 8
    page["/Resources"] = pikepdf.Dictionary({"/XObject": pikepdf.Dictionary({"/Im0": xobj})})
    page.Contents = pdf.make_stream(b"q 595 0 0 842 0 0 cm /Im0 Do Q\n")
    pdf.save(pdf_path)

    ws_dir = tmp_path / "ws_scan"
    engine = FidelPDFEngine()
    base_ir = engine.parse(pdf_path, ws_dir, src_lang="en")
    p0 = base_ir.pages[0]
    assert p0.preflight.page_type == "scan_or_image"
    assert p0.preflight.route_channel == "ocr_inpainted"
    unlocked = [b for b in p0.blocks if not b.locked]
    assert len(unlocked) >= 2
    assert all(b.source_layer == "ocr_image" for b in unlocked)

    ir_zh = engine.translate_lang(ws_dir, "zh", MockTranslatorProvider("zh"))
    out_pdf = tmp_path / "scanned_zh.pdf"
    engine.render(ws_dir, "zh", out_pdf, mode="mono")

    rep = evaluate_rendered_pdf(pdf_path, ws_dir / "clean_base.pdf", out_pdf, ir_zh)
    assert rep.pages_evaluated == 1
    assert rep.total_width_oob == 0
    assert rep.total_fallback_blocks == 0

    doc = pdfium.PdfDocument(str(out_pdf))
    try:
        tp = doc[0].get_textpage()
        extracted = tp.get_text_range()
        tp.close()
    finally:
        doc.close()
    assert "[译]" in extracted


def _mk_ocr_line(x0: float, y0: float, x1: float, y1: float, text: str, fs: float = 10.5) -> _TextLine:
    return _TextLine(
        chars=[],
        text=text,
        bbox=(x0, y0, x1, y1),
        baseline_y=y0 + (y1 - y0) * 0.80,
        font_size=fs,
        font_name="",
        font_family="sans",
        is_bold=False,
        is_italic=False,
        fill_rgb=(0, 0, 0),
        fill_cmyk=None,
    )


def test_ocr_layout_no_comb_interleaving_and_form_alignment() -> None:
    lines = [
        _mk_ocr_line(50.0, 296.0, 544.0, 310.5, "2. Notwithstanding note 1., the permit is issued on the basis that salary is"),
        _mk_ocr_line(51.0, 308.0, 546.0, 322.0, "national minimum hourly rate of pay or an hourly rate fixed under any enactment"),
        _mk_ocr_line(51.0, 319.5, 506.0, 333.5, "concerned as provided for in section 2 of the"),
        _mk_ocr_line(51.0, 331.0, 228.0, 345.0, "Employment Permits Act 2024 as appropriate."),
        _mk_ocr_line(50.5, 342.5, 534.0, 357.0, "3. In accordance with section 43 of the Employment Permits Act 2024 should the person"),
        _mk_ocr_line(51.0, 354.5, 547.0, 369.0, "cease to be employed by the employer specified during the period of validity."),
        _mk_ocr_line(50.0, 377.5, 534.0, 391.5, "4. Section 55 of the Employment Permits Act 2024 prohibits an employer deduction."),
        _mk_ocr_line(168.0, 477.0, 207.0, 489.5, "Address:"),
        _mk_ocr_line(274.0, 477.5, 537.0, 491.0, "1 Floor 61 Dublin Street, Monaghan, Monaghan, H18Y891, Ireland."),
        _mk_ocr_line(168.0, 486.5, 225.0, 501.0, "Date of Birth:"),
        _mk_ocr_line(274.0, 488.0, 322.5, 501.5, "06/10/1971"),
        _mk_ocr_line(168.0, 499.0, 218.5, 511.0, "National of:"),
        _mk_ocr_line(274.5, 499.5, 303.0, 512.0, "China"),
        _mk_ocr_line(167.5, 508.5, 222.0, 523.0, "Passport No:"),
        _mk_ocr_line(274.0, 510.0, 323.5, 522.0, "EL6125497"),
        _mk_ocr_line(167.5, 530.5, 388.0, 545.5, "Employment Permit Type: General Employment Permit"),
        _mk_ocr_line(168.0, 542.5, 267.0, 555.5, "Employment Permit No:"),
        _mk_ocr_line(274.5, 543.0, 324.5, 555.0, "VRC274G2"),
    ]
    blocks = cluster_lines_into_blocks(lines, 0, 595.28, 841.89)
    # Zero layout_bbox overlaps across all emitted blocks
    for i in range(len(blocks)):
        for j in range(i + 1, len(blocks)):
            a, b = blocks[i].layout_bbox, blocks[j].layout_bbox
            ovx = min(a[2], b[2]) - max(a[0], b[0])
            ovy = min(a[3], b[3]) - max(a[1], b[1])
            assert not (ovx > 2.0 and ovy > 2.0), f"Overlap between {blocks[i].src_text} and {blocks[j].src_text}"

    texts = [b.src_text for b in blocks]
    note2 = [t for t in texts if t.startswith("2. Notwithstanding")]
    assert len(note2) == 1 and "Employment Permits Act 2024 as appropriate." in note2[0]
    assert any(t.startswith("3. In accordance") and "4. Section 55" not in t for t in texts)
    assert "06/10/1971" in texts
    assert "China" in texts
    assert "EL6125497" in texts
    assert "Date of Birth:" in texts
    assert "National of:" in texts


def test_ocr_noise_filter_and_rotated_quad_height() -> None:
    assert _is_valid_ocr_line("Joos gp hos", 0.546, (50.0, 215.0, 160.0, 237.0), 595.0, 842.0) is False
    assert _is_valid_ocr_line("Sd et oap      o     a   a  e amed", 0.533, (48.0, 434.0, 546.0, 450.0), 595.0, 842.0) is False
    assert _is_valid_ocr_line("inve  o s  ng  g  o n t  ent", 0.74, (42.0, 540.0, 542.0, 555.0), 595.0, 842.0) is False
    assert _is_valid_ocr_line("A1", 0.92, (0.0, 104.0, 12.0, 118.0), 595.0, 842.0, is_full_page=True) is False
    assert _is_valid_ocr_line("A1", 0.92, (0.0, 104.0, 12.0, 118.0), 595.0, 842.0, is_full_page=False) is True
    assert _is_valid_ocr_line("For Minister", 0.999, (51.0, 240.0, 93.0, 251.0), 595.0, 842.0) is True

    # 3-degree tilted 500pt wide line with 14pt true height -> AABB height ~40pt, quad height ~14pt
    quad = [(0.0, 26.0), (500.0, 0.0), (500.0, 14.0), (0.0, 40.0)]
    h_est = _quad_line_height(quad, 1.0, 1.0, 40.0)
    assert 13.5 <= h_est <= 14.5


def test_inpaint_uses_ocr_line_bboxes() -> None:
    img = Image.new("RGB", (200, 100), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    # Painted signature mark at top-right (inside union bbox, outside staggered line boxes)
    draw.rectangle([120, 12, 180, 28], fill=(10, 10, 10))
    # Text line on bottom row
    spec = resolve_font("sans", False, False, "Sample OCR Line")
    font = ImageFont.truetype(spec.path, 15)
    draw.text((24, 46), "Sample OCR Line", fill=(10, 10, 10), font=font)
    blk = BlockIR(
        id="b1",
        source_layer="ocr_image",
        src_bbox=[20.0, 10.0, 180.0, 65.0],
        layout_bbox=[20.0, 10.0, 180.0, 65.0],
        ocr_line_bboxes=[[20.0, 44.0, 180.0, 65.0]],
        style=BlockStyle(),
    )
    cleaned = inpaint_page_image(img, 200.0, 100.0, [blk], use_base_locked=True)
    arr = np.asarray(cleaned)
    # Line box erased to white
    assert int(arr[46:63, 24:175].min()) > 220
    # Uncovered signature corner preserved intact
    assert int(arr[15:25, 130:170].max()) < 40


def test_borderless_table_column_keeps_left_bound_out_of_photo_margin() -> None:
    from fidelpdf.passes.pass3_vision_fusion import cluster_borderless_table_columns

    lines = [
        _mk_ocr_line(167.5, 530.5, 388.0, 545.5, "Employment Permit Type: General Employment Permit"),
        _mk_ocr_line(274.4, 641.9, 318.4, 653.9, "H18KR79"),
    ]
    cols = cluster_borderless_table_columns(lines, (50.0, 460.0, 545.0, 700.0))
    assert len(cols) == 1
    (span_x0, _), _ = cols[0]
    assert span_x0 >= 165.0


def test_bordered_table_cell_fg_color_and_smear_free_inpaint() -> None:
    img = Image.new("RGB", (240, 60), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    # 2px solid black grid border tightly framing text box [10, 10, 220, 44]
    draw.rectangle([10, 10, 220, 44], outline=(0, 0, 0), width=2)
    spec = resolve_font("sans", False, False, "06/10/1971")
    font = ImageFont.truetype(spec.path, 20)
    draw.text((22, 16), "06/10/1971", fill=(15, 15, 15), font=font)

    arr = np.asarray(img)
    fg, bg = _estimate_fg_bg_rgb(arr, 10, 10, 220, 44)
    assert max(fg) <= 90 and min(bg) >= 235

    blk = BlockIR(
        id="cell_1",
        source_layer="ocr_image",
        src_bbox=[10.0, 10.0, 220.0, 44.0],
        layout_bbox=[10.0, 10.0, 220.0, 44.0],
        ocr_line_bboxes=[[10.0, 10.0, 220.0, 44.0]],
        style=BlockStyle(),
    )
    cleaned = inpaint_page_image(img, 240.0, 60.0, [blk], use_base_locked=True)
    c_arr = np.asarray(cleaned)
    # Cell interior erased to spotless uniform white (zero TELEA smears)
    assert int(c_arr[14:40, 14:216].min()) >= 235
    # Top and bottom black table borders remain intact dark lines
    assert float(c_arr[10:12, 14:216].mean()) <= 80.0
    assert float(c_arr[43:45, 14:216].mean()) <= 80.0


def test_ocr_inpainted_photo_obstacle_blocks_horizontal_expansion() -> None:
    from fidelpdf.ir.schema import ImageBlock, PageIR, PagePreflight
    from fidelpdf.passes.pass7_typesetter import typeset_page

    page = PageIR(
        page_index=0,
        width=560.0,
        height=792.0,
        media_box=[0.0, 0.0, 560.0, 792.0],
        crop_box=[0.0, 0.0, 560.0, 792.0],
        preflight=PagePreflight(page_type="scan_or_image", route_channel="ocr_inpainted"),
        image_blocks=[
            ImageBlock(id="bg", bbox=[0.0, 0.0, 560.0, 792.0], z_index=0),
            ImageBlock(id="photo", bbox=[444.0, 24.0, 520.0, 124.0], z_index=1),
        ],
        blocks=[
            BlockIR(
                id="b_info",
                source_layer="ocr_image",
                src_bbox=[45.0, 71.5, 320.5, 95.0],
                layout_bbox=[45.0, 71.5, 320.5, 95.0],
                src_text="Info",
                dst_text="Female|23 years old|Fresh Graduate|Master's Degree|Native Place: Guangzhou, Guangdong|Han Ethnicity|13503027630|13503027630@163.com",
                style=BlockStyle(font_family="sans", font_size=8.74, line_height=1.2),
            ),
        ],
    )
    typeset_page(page)
    assert page.blocks[0].layout_bbox[2] <= 440.5


def test_right_edge_role_borrows_leftward_and_respects_heading_gap() -> None:
    from fidelpdf.ir.schema import PageIR, PagePreflight
    from fidelpdf.passes.pass7_typesetter import typeset_page

    page = PageIR(
        page_index=1,
        width=560.0,
        height=792.0,
        media_box=[0.0, 0.0, 560.0, 792.0],
        crop_box=[0.0, 0.0, 560.0, 792.0],
        preflight=PagePreflight(page_type="scan_or_image", route_channel="ocr_inpainted"),
        blocks=[
            BlockIR(
                id="comp",
                source_layer="ocr_image",
                src_bbox=[222.0, 44.0, 358.0, 56.5],
                layout_bbox=[222.0, 44.0, 358.0, 56.5],
                src_text="Co",
                dst_text="Shanghai Paishan Brand Management Co., Ltd.",
                style=BlockStyle(font_family="sans", font_size=9.0, line_height=1.2),
            ),
            BlockIR(
                id="role",
                source_layer="ocr_image",
                src_bbox=[489.0, 43.5, 541.5, 57.5],
                layout_bbox=[489.0, 43.5, 541.5, 57.5],
                src_text="新媒体运营",
                dst_text="New Media Operations",
                style=BlockStyle(font_family="sans", font_size=9.5, line_height=1.2),
            ),
            BlockIR(
                id="bullet",
                source_layer="ocr_image",
                src_bbox=[47.5, 110.0, 537.0, 121.0],
                layout_bbox=[47.5, 110.0, 537.0, 121.0],
                src_text="工作",
                dst_text="•Account Operations: Managed daily maintenance of Xiaohongshu account, including publishing, interactive management, replies, and brand persona building.",
                style=BlockStyle(font_family="sans", font_size=8.74, line_height=1.2),
            ),
            BlockIR(
                id="heading",
                source_layer="ocr_image",
                block_type="title",
                src_bbox=[56.0, 140.0, 140.0, 157.0],
                layout_bbox=[56.0, 140.0, 140.0, 157.0],
                src_text="获奖经历",
                dst_text="Awards and Honors",
                style=BlockStyle(font_family="sans", font_size=13.3, line_height=1.2),
            ),
        ],
    )
    typeset_page(page)
    role_blk = page.blocks[1]
    assert role_blk.layout_bbox[0] < 485.0
    assert role_blk.style.align == "right"
    assert role_blk.typeset_result is not None and len(role_blk.typeset_result.lines) <= 2

    bullet_blk = page.blocks[2]
    assert bullet_blk.layout_bbox[3] <= 140.0 - 7.0


def test_ocr_font_size_harmonization() -> None:
    from fidelpdf.vision.ocr_inpaint import _harmonize_ocr_font_sizes

    lines = [
        _mk_ocr_line(37.0, 64.0, 170.0, 76.0, "Brands", fs=9.5),
        _mk_ocr_line(37.0, 75.5, 83.5, 89.0, "Resp:", fs=10.26),
        _mk_ocr_line(38.0, 88.0, 533.0, 112.0, "Content", fs=9.31),
        _mk_ocr_line(47.5, 113.0, 537.0, 124.0, "Account", fs=8.36),
        _mk_ocr_line(37.5, 166.0, 218.0, 178.0, "Award", fs=9.0),
        _mk_ocr_line(56.0, 136.5, 112.0, 154.0, "Title", fs=13.3),
    ]
    _harmonize_ocr_font_sizes(lines)
    body_sizes = {ln.font_size for ln in lines[:-1]}
    assert len(body_sizes) == 1
    assert lines[-1].font_size == 13.3


def test_handwritten_signature_detection_and_preservation() -> None:
    from fidelpdf.vision.ocr_inpaint import _has_signature_rule_below, _is_handwritten_signature_line

    assert _is_handwritten_signature_line("twily de quee", 0.7853, 22.0, 0.997, 13.5, True) is True
    assert _is_handwritten_signature_line("twily de quee", 0.7853, 22.0, 0.997, 13.5, False) is True
    assert _is_handwritten_signature_line("钟彦", 0.9956, 23.9, 0.999, 12.8, False) is False
    assert _is_handwritten_signature_line("利兹大学(硕士)", 0.8963, 12.2, 0.999, 12.8, False) is False
    assert _is_handwritten_signature_line("Degraded Fax Line", 0.75, 13.0, 0.78, 13.0, False) is False

    img = Image.new("RGB", (240, 80), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.line([(20, 52), (180, 52)], fill=(15, 15, 15), width=2)
    arr = np.asarray(img)
    assert _has_signature_rule_below(arr, 20, 12, 130, 44) is True
    blank = np.full((80, 240, 3), 255, dtype=np.uint8)
    assert _has_signature_rule_below(blank, 20, 12, 130, 44) is False


def test_normalize_ocr_pronoun_and_single_glyph_noise() -> None:
    from fidelpdf.vision.ocr_inpaint import _is_valid_ocr_line, _normalize_ocr_line_text

    assert _normalize_ocr_line_text("3) 1 am/We are *not a Director") == "3) I am/We are *not a Director"
    assert _normalize_ocr_line_text("1We, , hereby declare that:") == "I/We, ......, hereby declare that:"
    assert _normalize_ocr_line_text("Chapter 1: 1 item left") == "Chapter 1: 1 item left"

    assert _is_valid_ocr_line("画", 0.72, (100.0, 100.0, 112.0, 112.0), 595.0, 842.0) is False
    assert _is_valid_ocr_line("名", 0.95, (100.0, 100.0, 112.0, 112.0), 595.0, 842.0) is True


def test_ocr_fill_blank_bridging_and_leading_underline_erasure() -> None:
    from fidelpdf.ir.schema import BlockIR
    from fidelpdf.vision.ocr_inpaint import _merge_fill_blank_ocr_lines, inpaint_page_image

    img = Image.new("RGB", (600, 300), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    # Line 1 prose (x=80..480, y=60..84); Line 2 left blank (x=100..200, y=108), mid blank (x=284..330, y=108)
    draw.text((80, 62), "Our immediate holding company and ultimate holding are", fill=(0, 0, 0))
    draw.line([(100, 108), (200, 108)], fill=(10, 10, 10), width=2)
    draw.text((204, 92), "(holding", fill=(0, 0, 0))
    draw.line([(284, 108), (330, 108)], fill=(10, 10, 10), width=2)
    draw.text((334, 92), "% of shares) and", fill=(0, 0, 0))
    # Bordered 2-column table below (y=180..240)
    draw.rectangle([80, 180, 500, 240], outline=(15, 15, 15), width=2)
    draw.line([(290, 180), (290, 240)], fill=(15, 15, 15), width=2)
    draw.text((95, 200), "Col A", fill=(0, 0, 0))
    draw.text((305, 200), "Col B", fill=(0, 0, 0))

    arr = np.asarray(img)
    cands = [
        {"clean": "Our immediate holding company and ultimate holding are", "sc": 0.99, "px": (80, 60, 480, 84), "bbox": (80.0, 60.0, 480.0, 84.0), "h_true": 16.0, "fs": 12.0, "fg": (0, 0, 0), "bg": (255, 255, 255)},
        {"clean": "(holding", "sc": 0.99, "px": (204, 90, 280, 110), "bbox": (204.0, 90.0, 280.0, 110.0), "h_true": 16.0, "fs": 12.0, "fg": (0, 0, 0), "bg": (255, 255, 255)},
        {"clean": "% of shares) and", "sc": 0.99, "px": (334, 90, 480, 110), "bbox": (334.0, 90.0, 480.0, 110.0), "h_true": 16.0, "fs": 12.0, "fg": (0, 0, 0), "bg": (255, 255, 255)},
        {"clean": "Col A", "sc": 0.99, "px": (92, 196, 150, 220), "bbox": (92.0, 196.0, 150.0, 220.0), "h_true": 16.0, "fs": 12.0, "fg": (0, 0, 0), "bg": (255, 255, 255)},
        {"clean": "Col B", "sc": 0.99, "px": (302, 196, 360, 220), "bbox": (302.0, 196.0, 360.0, 220.0), "h_true": 16.0, "fs": 12.0, "fg": (0, 0, 0), "bg": (255, 255, 255)},
    ]
    merged = _merge_fill_blank_ocr_lines(cands, arr, 1.0, 1.0, 600.0)
    line2 = [c for c in merged if "(holding" in c["clean"]]
    assert len(line2) == 1
    assert line2[0]["clean"] == "______ (holding ______ % of shares) and"
    assert line2[0]["bbox"][0] <= 102.0
    assert any(c["clean"] == "Col A" for c in merged) and any(c["clean"] == "Col B" for c in merged)

    blks = [
        BlockIR(id="p0_b1", block_type="paragraph", src_bbox=list(line2[0]["bbox"]), layout_bbox=list(line2[0]["bbox"]), ocr_line_bboxes=[list(line2[0]["bbox"])], src_text=line2[0]["clean"]),
        BlockIR(id="p0_b2", block_type="table_cell", src_bbox=[80.0, 180.0, 290.0, 240.0], layout_bbox=[80.0, 180.0, 290.0, 240.0], ocr_line_bboxes=[[80.0, 180.0, 290.0, 240.0]], src_text="Col A"),
    ]
    cleaned = np.asarray(inpaint_page_image(img, 600.0, 300.0, blks, use_base_locked=True))
    assert int(cleaned[106:111, 102:198].min()) >= 245
    assert int(cleaned[106:111, 286:328].min()) >= 245
    assert int(cleaned[238:241, 100:260].min()) < 80
