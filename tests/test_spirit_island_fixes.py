"""Regression tests for FIX-029~031 (Spirit Island PDF overlap, /SMask shadows, 90-deg chart OCR)."""

from __future__ import annotations

import io
import re
from pathlib import Path

import pikepdf
from PIL import Image

from fidelpdf.fonts.embedder import shape_text, subset_and_embed_font
from fidelpdf.fonts.resolver import resolve_font
from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    ImageBlock,
    PageIR,
    PagePreflight,
)
from fidelpdf.passes.pass5_clean_base import strip_page_in_pdf
from fidelpdf.passes.pass7_typesetter import (
    _SPAN_STYLE_CACHE,
    _wrap_spans,
    typeset_page,
)
from fidelpdf.passes.pass9_writer import _build_page_overlay_bytes
from fidelpdf.vision import ocr_inpaint


def _make_smask_image_xobj(pdf: pikepdf.Pdf, w: int, h: int, color: tuple[int, int, int]) -> pikepdf.Stream:
    img = Image.new("RGB", (w, h), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    # Store raw uncompressed RGB bytes for simplicity
    xobj = pdf.make_stream(img.tobytes())
    xobj["/Type"] = pikepdf.Name("/XObject")
    xobj["/Subtype"] = pikepdf.Name("/Image")
    xobj["/Width"] = w
    xobj["/Height"] = h
    xobj["/ColorSpace"] = pikepdf.Name("/DeviceRGB")
    xobj["/BitsPerComponent"] = 8

    mask = Image.new("L", (w, h), 180)
    smask = pdf.make_stream(mask.tobytes())
    smask["/Type"] = pikepdf.Name("/XObject")
    smask["/Subtype"] = pikepdf.Name("/Image")
    smask["/Width"] = w
    smask["/Height"] = h
    smask["/ColorSpace"] = pikepdf.Name("/DeviceGray")
    smask["/BitsPerComponent"] = 8
    xobj["/SMask"] = smask
    return xobj


def test_span_style_cache_does_not_poison_cjk_width_after_ascii_space() -> None:
    _SPAN_STYLE_CACHE.clear()
    text = " [p8] 这是一段包含内联加粗样式的中文规则说明文字用于测试换行宽度计算是否准确"
    blk = BlockIR(
        id="p0_b1",
        src_bbox=[20.0, 20.0, 190.0, 100.0],
        layout_bbox=[20.0, 20.0, 190.0, 100.0],
        src_text=text,
        dst_text=text,
        style=BlockStyle(font_family="sans", font_size=10.0),
        spans=[
            {"dst_start": 6, "dst_end": 18, "is_bold": True, "is_italic": False, "color_rgb": [0, 0, 0]},
        ],
    )
    box_w = 170.0
    lines, _tok_lines, max_lw = _wrap_spans(blk, text, 10.0, 0.0, box_w)
    assert len(lines) >= 2
    assert max_lw <= box_w * 1.02

    cjk_spec = resolve_font("sans", False, False, "中文")
    cjk_bold_spec = resolve_font("sans", True, False, "中文")
    # Every wrapped line measured with real CJK font must fit within box_w (no ~36% underestimate).
    for ln in lines:
        w_reg = (shape_text(cjk_spec, ln).total_advance_em / 1000.0) * 10.0
        w_bold = (shape_text(cjk_bold_spec, ln).total_advance_em / 1000.0) * 10.0
        assert min(w_reg, w_bold) <= box_w * 1.03, (ln, w_reg, w_bold, box_w)
    # Cache key must be 4-tuple including script.
    assert any(len(k) == 4 and k[3] == "cjk" for k in _SPAN_STYLE_CACHE.keys())


def test_strip_page_drops_monochrome_smask_drop_shadow_under_vector_text() -> None:
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(400, 300))
    shadow_xobj = _make_smask_image_xobj(pdf, 80, 16, (0, 0, 0))
    color_icon = _make_smask_image_xobj(pdf, 24, 24, (200, 40, 20))
    # Give color icon some RGB variance so it is not monochrome.
    arr_img = Image.new("RGB", (24, 24), (200, 40, 20))
    for px in range(12):
        arr_img.putpixel((px, px), (20, 180, 240))
    color_icon.write(arr_img.tobytes())

    page["/Resources"] = pikepdf.Dictionary({
        "/XObject": pikepdf.Dictionary({
            "/Sh1": shadow_xobj,
            "/Ic1": color_icon,
        })
    })
    # In PDF coords (origin bottom-left, h=300):
    # Text visual bbox [20, 50, 100, 62] -> PDF y in [238, 250].
    # Shadow draws at PDF [18, 236, 104, 252] (visual [18, 48, 104, 64]).
    # Color icon draws at PDF [22, 236, 46, 260] (visual [22, 40, 46, 64]).
    stream = (
        b"q 86 0 0 16 18 236 cm /Sh1 Do Q\n"
        b"q 24 0 0 24 22 236 cm /Ic1 Do Q\n"
    )
    page.Contents = pdf.make_stream(stream)
    page_ir = PageIR(
        page_index=0,
        width=400.0,
        height=300.0,
        media_box=[0.0, 0.0, 400.0, 300.0],
        crop_box=[0.0, 0.0, 400.0, 300.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[
            BlockIR(
                id="p0_b1",
                src_bbox=[20.0, 50.0, 100.0, 62.0],
                layout_bbox=[20.0, 50.0, 100.0, 62.0],
                src_text="SEQUENCE OF PLAY",
                dst_text="游戏流程",
                source_layer="vector_text",
                style=BlockStyle(font_size=10.0),
            )
        ],
    )
    strip_page_in_pdf(pdf, 0, page_ir, {}, use_base_locked=True)
    remaining = [str(op.operands[0]) for op in pikepdf.parse_content_stream(page) if str(op.operator) == "Do"]
    assert "/Sh1" not in remaining
    assert "/Ic1" in remaining


def test_rotated_90_typeset_and_pass9_writeback() -> None:
    blk = BlockIR(
        id="p0_r1",
        src_bbox=[600.0, 150.0, 620.0, 300.0],
        layout_bbox=[600.0, 150.0, 620.0, 300.0],
        src_text="ADVERSARY & SCENARIO",
        dst_text="对手与剧本难度表",
        rotation=-90.0,
        source_layer="ocr_image",
        style=BlockStyle(font_family="sans", font_size=12.0, align="left"),
    )
    page = PageIR(
        page_index=0,
        width=792.0,
        height=612.0,
        media_box=[0.0, 0.0, 792.0, 612.0],
        crop_box=[0.0, 0.0, 792.0, 612.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[blk],
    )
    typeset_page(page)
    # Box width (20pt) and height (150pt) must NOT be mutated by rotated fitter.
    assert blk.layout_bbox == [600.0, 150.0, 620.0, 300.0]
    assert blk.typeset_result is not None
    # Wraps along 150pt height, so Chinese text stays on one line!
    assert len(blk.typeset_result.lines) == 1

    pdf = pikepdf.new()
    spec = resolve_font("sans", False, False, blk.dst_text)
    handle = subset_and_embed_font(pdf, spec, [blk.dst_text], "/F0")
    data = _build_page_overlay_bytes(page, {(handle.spec.path, handle.spec.font_number): handle}).decode("ascii")
    mats = re.findall(r"([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+) Tm", data)
    assert len(mats) >= 1, data
    a, b, c, d, e, f = [float(x) for x in mats[0]]
    # -90 deg visual rotation -> text advances upward in PDF space (+Y: b > 0)
    assert b > 0.9 and abs(a) < 1e-3
    # Origin sits inside x=[600..620], PDF y=[312..462] (visual y=[150..300]), anchored near bottom (ly1=300 -> pdf y=312).
    assert 600.0 <= e <= 622.0, (e, f)
    assert abs(f - (612.0 - 300.0)) <= 1.0, (e, f)


def test_extract_embedded_image_prose_blocks_detects_rotated_90_chart(monkeypatch) -> None:
    # Build a synthetic 792x612 page with a portrait image [594, 135, 774, 499] (180x364).
    pil_page = Image.new("RGB", (792, 612), (240, 235, 210))
    img_blk = ImageBlock(id="p3_img6", bbox=[594.0, 135.0, 774.0, 499.0])

    monkeypatch.setattr(ocr_inpaint, "_get_ocr_engine", lambda: object())

    def fake_extract(img, page_index, cw, ch, source_layer="ocr_image", include_bg=True, is_full_page=False):
        if cw < ch:
            # Upright portrait crop produces weak vertical garbage.
            return [
                BlockIR(
                    id="u0",
                    src_bbox=[10.0, 40.0, 20.0, 90.0],
                    layout_bbox=[10.0, 40.0, 20.0, 90.0],
                    src_text="THENG",
                    source_layer=source_layer,
                    style=BlockStyle(font_size=8.0),
                )
            ]
        # Rotated landscape crop (cw=364, ch=180) yields strong horizontal chart labels.
        return [
            BlockIR(
                id="r0",
                src_bbox=[20.0, 10.0, 220.0, 24.0],
                layout_bbox=[20.0, 10.0, 220.0, 24.0],
                src_text="ADVERSARY & SCENARIO DIFFICULTY CHART",
                ocr_line_bboxes=[[20.0, 10.0, 220.0, 24.0]],
                source_layer=source_layer,
                style=BlockStyle(font_size=10.0),
            ),
            BlockIR(
                id="r1",
                src_bbox=[40.0, 50.0, 110.0, 62.0],
                layout_bbox=[40.0, 50.0, 110.0, 62.0],
                src_text="OF ENGLAND",
                ocr_line_bboxes=[[40.0, 50.0, 110.0, 62.0]],
                source_layer=source_layer,
                style=BlockStyle(font_size=9.0),
            ),
        ]

    monkeypatch.setattr(ocr_inpaint, "extract_ocr_blocks_from_pil", fake_extract)
    out = ocr_inpaint.extract_embedded_image_prose_blocks(
        pil_page, 3, 792.0, 612.0, [img_blk], [], start_block_idx=1, allow_short_titles=True
    )
    assert len(out) == 2
    assert all(b.rotation == -90.0 for b in out)
    # All inverse-mapped boxes must stay strictly inside [594, 135, 774, 499].
    for b in out:
        assert 594.0 <= b.src_bbox[0] < b.src_bbox[2] <= 774.0
        assert 135.0 <= b.src_bbox[1] < b.src_bbox[3] <= 499.0

    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert "rotate(-90deg)" in html
    assert "rotate(90deg)" in html
