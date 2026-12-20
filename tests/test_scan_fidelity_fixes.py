"""Regression tests for scan fidelity, OCR color/sizing, seamless inpainting, and centering."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw

from fidelpdf.ir.schema import BlockIR, BlockStyle
from fidelpdf.passes.pass3_layout import _detect_centered_titles, _infer_align, _TextLine
from fidelpdf.vision.ocr_inpaint import (
    _estimate_fg_bg_rgb,
    extract_ocr_blocks_from_pil,
    inpaint_page_image,
    ocr_render_scale,
    preprocess_photo_image,
)


def test_preprocess_photo_preserves_flat_illustrated_scan() -> None:
    # White paper border with bright colorful photos inside (triggers old 4x4 block_std > 12).
    arr = np.full((800, 640, 3), [240, 240, 242], dtype=np.uint8)
    arr[120:420, 60:310] = [180, 60, 100]
    arr[120:420, 330:580] = [40, 130, 200]
    arr[460:720, 60:580] = [210, 150, 175]
    img = Image.fromarray(arr, mode="RGB")
    out, angle = preprocess_photo_image(img)
    assert angle == 0.0
    assert np.array_equal(np.asarray(out), arr)

    # Full-bleed pastel/colorful cover (no bright white border).
    arr2 = np.full((800, 640, 3), [200, 140, 165], dtype=np.uint8)
    arr2[200:600, 100:540] = [120, 50, 80]
    img2 = Image.fromarray(arr2, mode="RGB")
    out2, angle2 = preprocess_photo_image(img2)
    assert angle2 == 0.0
    assert np.array_equal(np.asarray(out2), arr2)


def test_estimate_fg_bg_preserves_thin_pink_and_gray_text() -> None:
    # Hot pink strokes covering ~10% of a light gray box (previously fell back to black (0,0,0)).
    arr = np.full((120, 400, 3), [237, 241, 244], dtype=np.uint8)
    arr[45:57, 30:360] = [226, 105, 155]
    fg, bg = _estimate_fg_bg_rgb(arr, 0, 0, 400, 120)
    assert fg[0] > 190 and fg[0] - fg[1] > 80, f"Expected pink fg, got {fg}"
    assert bg[0] > 225

    # Medium gray thin text covering ~8% of box.
    arr_g = np.full((120, 400, 3), [240, 240, 242], dtype=np.uint8)
    arr_g[50:60, 40:360] = [136, 137, 141]
    fg_g, _ = _estimate_fg_bg_rgb(arr_g, 0, 0, 400, 120)
    assert 115 <= fg_g[0] <= 160, f"Expected gray fg, got {fg_g}"


def test_ocr_render_scale_caps_huge_scans() -> None:
    assert ocr_render_scale(595.0, 842.0) == 2.0
    assert ocr_render_scale(842.0, 1191.0) == 2.0
    huge = ocr_render_scale(2637.75, 3240.75)
    assert 0.7 <= huge < 1.0


def test_inpaint_preserves_subtle_gradient_without_flat_seam() -> None:
    h, w = 240, 480
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    base = np.stack([230.0 + xx * 0.03, 224.0 + yy * 0.04, 228.0 + xx * 0.02], axis=2)
    img = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), mode="RGB")
    draw = ImageDraw.Draw(img)
    draw.rectangle([100, 95, 380, 115], fill=(40, 35, 38))
    blk = BlockIR(
        id="p0_b1",
        source_layer="ocr_image",
        block_type="paragraph",
        src_bbox=[80.0, 70.0, 400.0, 160.0],
        layout_bbox=[80.0, 70.0, 400.0, 160.0],
        ocr_line_bboxes=[[80.0, 70.0, 400.0, 160.0]],
        src_text="test",
    )
    out = np.asarray(inpaint_page_image(img, float(w), float(h), [blk]), dtype=np.float32)
    # Untouched paper area inside the box must remain pixel-identical to original gradient.
    orig_patch = base[130:155, 100:380]
    out_patch = out[130:155, 100:380]
    assert float(np.abs(orig_patch - out_patch).mean()) < 1.5
    # Border seam around the box must stay invisible.
    assert float(np.abs(out[70, 80:400] - out[67, 80:400]).mean()) < 3.0


def test_extract_ocr_blocks_allows_large_cover_title_fs() -> None:
    arr = np.full((640, 520, 3), [200, 150, 170], dtype=np.uint8)
    arr[40:106, 60:460] = [240, 240, 240]
    img = Image.fromarray(arr, mode="RGB")
    fake_res = SimpleNamespace(
        boxes=[[[60, 40], [460, 40], [460, 106], [60, 106]]],
        txts=["HELLO"],
        scores=[0.99],
    )
    with patch("fidelpdf.vision.ocr_inpaint._get_ocr_engine", return_value=lambda _a: fake_res):
        blocks = extract_ocr_blocks_from_pil(img, 0, page_w=2600.0, page_h=3240.0)
    assert len(blocks) == 1
    assert blocks[0].style.font_size > 150.0, f"Title fs was capped: {blocks[0].style.font_size}"


def test_multiline_center_and_header_overlap_centering() -> None:
    def _ln(x0: float, y0: float, x1: float, y1: float, text: str) -> _TextLine:
        return _TextLine(
            chars=[], text=text, bbox=(x0, y0, x1, y1), baseline_y=y1 - 4.0,
            font_size=35.0, font_name="", font_family="sans", is_bold=False, is_italic=False,
            fill_rgb=(90, 90, 90), fill_cmyk=None,
        )

    lines = [
        _ln(510.0, 500.0, 1150.0, 550.0, "キティを編むのが楽しくて……"),
        _ln(700.0, 570.0, 960.0, 620.0, "自分で作った"),
        _ln(510.0, 640.0, 1150.0, 690.0, "キティグッズがうれしくて……"),
    ]
    assert _infer_align(lines, 510.0, 1150.0) == "center"

    hdr = BlockIR(
        id="p0_b1", block_type="header",
        src_bbox=[940.0, 95.0, 1600.0, 195.0], layout_bbox=[940.0, 95.0, 1600.0, 195.0],
        raw_src_text="HELLO KITTY", src_text="HELLO KITTY",
        style=BlockStyle(font_size=42.8, align="left", valign="top"),
    )
    sub = BlockIR(
        id="p0_b2", block_type="header",
        src_bbox=[810.0, 190.0, 1730.0, 275.0], layout_bbox=[810.0, 190.0, 1730.0, 275.0],
        raw_src_text="かぎ針で編む", src_text="かぎ針で編む",
        style=BlockStyle(font_size=42.8, align="left", valign="top"),
    )
    _detect_centered_titles([hdr, sub], page_w=2528.0)
    assert hdr.style.align == "center" and hdr.style.valign == "middle"
    assert sub.style.align == "center"


def test_dewarp_skips_full_bleed_portrait_with_one_dark_edge() -> None:
    """Full-bleed portrait with one slightly darker gutter edge must neither dewarp nor bleach (FIX-018)."""
    from fidelpdf.vision.ocr_inpaint import dewarp_photo_quad

    arr = np.full((800, 640, 3), [240, 238, 235], dtype=np.uint8)
    # Dark gutter/spine strip along the right edge only (matches P22 margins_dark=[0.11, 0.11, 0.0, 1.0]).
    arr[:, 560:] = [145, 138, 132]
    # Add low-saturation studio portrait tones so sat_frac stays below 0.12.
    arr[120:420, 180:460] = [215, 195, 185]
    img = Image.fromarray(arr, mode="RGB")

    dw, did = dewarp_photo_quad(img)
    assert did is False
    assert dw is img

    # Realistic P22-like soft right gutter edge must pass through preprocess_photo_image untouched.
    arr_soft = np.full((800, 640, 3), [240, 238, 235], dtype=np.uint8)
    arr_soft[:, 560:] = [212, 206, 202]
    arr_soft[120:420, 180:460] = [215, 195, 185]
    img_soft = Image.fromarray(arr_soft, mode="RGB")

    out, angle = preprocess_photo_image(img_soft)
    assert angle == 0.0
    assert out.size == img_soft.size
    assert float(np.abs(np.asarray(out, dtype=np.float32) - arr_soft.astype(np.float32)).mean()) == 0.0
