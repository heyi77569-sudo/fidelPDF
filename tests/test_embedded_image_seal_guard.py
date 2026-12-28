"""Regression tests for FIX-081: official seal protection in embedded image OCR."""

from types import SimpleNamespace
from PIL import Image, ImageDraw

from fidelpdf.ir.schema import BlockIR
from fidelpdf.vision import ocr_inpaint


def _make_stamp_and_footer_page() -> Image.Image:
    # 596x842 pt rendered at 1x -> 596x842 px for crisp deterministic coordinates
    img = Image.new("RGB", (596, 842), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    # Left oval crimson official seal at (44, 736, 168, 821)
    draw.ellipse((50, 742, 162, 815), outline=(210, 20, 20), width=5)
    draw.rectangle((78, 770, 134, 788), fill=(210, 20, 20))
    # Right legal disclaimer footer with dark text + orange alert at (185, 733, 552, 824)
    draw.rectangle((195, 744, 520, 756), fill=(40, 40, 40))
    draw.rectangle((195, 766, 520, 778), fill=(230, 130, 20))
    draw.rectangle((195, 788, 500, 800), fill=(35, 35, 35))
    return img


def test_is_embedded_red_seal_crop_distinguishes_stamp_from_footer():
    page_img = _make_stamp_and_footer_page()
    stamp_crop = page_img.crop((44, 736, 168, 821))
    footer_crop = page_img.crop((185, 733, 552, 824))

    assert ocr_inpaint._is_embedded_red_seal_crop(stamp_crop, 124.0, 85.0) is True
    assert ocr_inpaint._is_embedded_red_seal_crop(footer_crop, 367.0, 91.0) is False


def test_extract_embedded_image_prose_blocks_skips_seal_regions_and_red_stamp_crops(monkeypatch):
    page_img = _make_stamp_and_footer_page()
    stamp_ib = SimpleNamespace(bbox=[44.0, 736.0, 168.0, 821.0])
    footer_ib = SimpleNamespace(bbox=[185.0, 733.0, 552.0, 824.0])
    called_sizes: list[tuple[int, int]] = []

    def fake_ocr(crop, page_index, cw, ch, **kwargs):
        called_sizes.append(crop.size)
        return [
            BlockIR(
                id="tmp",
                page_index=page_index,
                block_type="paragraph",
                source_layer="ocr_image",
                src_bbox=[4.0, 6.0, max(cw - 4.0, 20.0), min(ch - 6.0, 30.0)],
                layout_bbox=[4.0, 6.0, max(cw - 4.0, 20.0), min(ch - 6.0, 30.0)],
                src_text="The report would be invalid without authorized signature.",
            )
        ]

    monkeypatch.setattr(ocr_inpaint, "_get_ocr_engine", lambda: object())
    monkeypatch.setattr(ocr_inpaint, "extract_ocr_blocks_from_pil", fake_ocr)

    # 1) With layout seal region: stamp image is skipped before OCR, footer image is extracted
    seal_reg = SimpleNamespace(label="seal", bbox=[43.0, 737.0, 168.5, 819.0])
    out_with_vis = ocr_inpaint.extract_embedded_image_prose_blocks(
        page_img,
        0,
        596.0,
        842.0,
        [stamp_ib, footer_ib],
        [],
        allow_short_titles=True,
        visual_regions=[seal_reg],
    )
    assert len(out_with_vis) == 1
    assert out_with_vis[0].src_bbox[0] >= 185.0
    assert called_sizes == [(367, 91)]

    # 2) Even without visual_regions: standalone crimson stamp crop is still skipped
    called_sizes.clear()
    out_no_vis = ocr_inpaint.extract_embedded_image_prose_blocks(
        page_img,
        0,
        596.0,
        842.0,
        [stamp_ib, footer_ib],
        [],
        allow_short_titles=True,
        visual_regions=None,
    )
    assert len(out_no_vis) == 1
    assert out_no_vis[0].src_bbox[0] >= 185.0
    assert called_sizes == [(367, 91)]
