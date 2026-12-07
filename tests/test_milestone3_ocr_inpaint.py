"""Tests for Milestone 3 Stage C: RapidOCR + OpenCV background inpainting for bypass_visual pages."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pikepdf
import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageFont

from fidelpdf.fonts.resolver import resolve_font
from fidelpdf.ir.schema import BlockIR, BlockStyle
from fidelpdf.passes.pass6_translator import MockTranslatorProvider
from fidelpdf.pipeline import FidelPDFEngine
from fidelpdf.qa_gate import evaluate_rendered_pdf
from fidelpdf.vision.ocr_inpaint import _estimate_fg_bg_rgb, inpaint_page_image, vision_ocr_available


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
