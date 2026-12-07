"""Commercial-safe RapidOCR + OpenCV background inpainting for bypass_visual pages (Apache-2.0 / MIT)."""

from __future__ import annotations

import io
import os
import statistics
import threading
from typing import Any, Optional

import cv2
import numpy as np
import pikepdf
from PIL import Image

from fidelpdf.geometry import bbox_ioa
from fidelpdf.ir.schema import BlockIR, BlockStyle, PageIR
from fidelpdf.passes.pass3_vision_fusion import (
    LABEL_TO_BLOCK_TYPE,
    _HARD_LOCK_LABELS,
    sort_blocks_xy_order,
)

_OCR_INIT_LOCK = threading.Lock()
_OCR_INFER_LOCK = threading.Lock()
_OCR_ENGINE: Any = None
_OCR_INIT_FAILED = False


def _get_ocr_engine() -> Any:
    global _OCR_ENGINE, _OCR_INIT_FAILED
    if os.getenv("FIDELPDF_VISION_OCR", "1") == "0":
        return None
    if _OCR_ENGINE is not None:
        return _OCR_ENGINE
    if _OCR_INIT_FAILED:
        return None
    with _OCR_INIT_LOCK:
        if _OCR_ENGINE is not None:
            return _OCR_ENGINE
        if _OCR_INIT_FAILED:
            return None
        try:
            from rapidocr import RapidOCR

            _OCR_ENGINE = RapidOCR()
        except Exception:
            _OCR_INIT_FAILED = True
            return None
    return _OCR_ENGINE


def vision_ocr_available() -> bool:
    """Return True when RapidOCR ONNX runtime is available and enabled."""
    return _get_ocr_engine() is not None


def _estimate_fg_bg_rgb(
    rgb_arr: np.ndarray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Sample 2px border ring for background RGB and 82nd+ percentile outlier pixels for text foreground RGB."""
    h, w = rgb_arr.shape[:2]
    bx0, by0 = max(0, x0 - 2), max(0, y0 - 2)
    bx1, by1 = min(w, x1 + 2), min(h, y1 + 2)
    ix0, iy0 = max(0, x0), max(0, y0)
    ix1, iy1 = min(w, x1), min(h, y1)
    if ix1 <= ix0 or iy1 <= iy0:
        return (0, 0, 0), (255, 255, 255)

    rings: list[np.ndarray] = []
    if by0 < iy0:
        rings.append(rgb_arr[by0:iy0, bx0:bx1].reshape(-1, 3))
    if iy1 < by1:
        rings.append(rgb_arr[iy1:by1, bx0:bx1].reshape(-1, 3))
    if bx0 < ix0:
        rings.append(rgb_arr[iy0:iy1, bx0:ix0].reshape(-1, 3))
    if ix1 < bx1:
        rings.append(rgb_arr[iy0:iy1, ix1:bx1].reshape(-1, 3))
    border = np.concatenate(rings, axis=0) if rings else rgb_arr[iy0:iy1, ix0:ix1].reshape(-1, 3)
    bg_med = np.median(border.astype(np.float32), axis=0)
    bg_rgb = (int(round(bg_med[0])), int(round(bg_med[1])), int(round(bg_med[2])))

    patch = rgb_arr[iy0:iy1, ix0:ix1].reshape(-1, 3).astype(np.float32)
    if patch.size == 0:
        return (0, 0, 0), bg_rgb
    dist2 = np.sum((patch - bg_med) ** 2, axis=1)
    thresh = float(np.percentile(dist2, 82))
    if thresh < 400.0:
        # Flat patch without distinct strokes: pick contrasting fallback
        lum = (bg_rgb[0] + bg_rgb[1] + bg_rgb[2]) / 3.0
        fg_rgb = (255, 255, 255) if lum < 128.0 else (0, 0, 0)
        return fg_rgb, bg_rgb
    fg_px = patch[dist2 >= thresh]
    fg_med = np.median(fg_px, axis=0)
    fg_rgb = (int(round(fg_med[0])), int(round(fg_med[1])), int(round(fg_med[2])))
    return fg_rgb, bg_rgb


def extract_ocr_blocks_from_pil(
    pil_img: Image.Image,
    page_index: int,
    page_w: float,
    page_h: float,
    source_layer: str = "ocr_image",
    visual_regions: Optional[list[Any]] = None,
) -> list[BlockIR]:
    """Run RapidOCR on page RGB image and return layout-ordered BlockIR entries."""
    eng = _get_ocr_engine()
    if eng is None or page_w <= 0 or page_h <= 0:
        return []
    rgb_img = pil_img.convert("RGB")
    rgb_arr = np.asarray(rgb_img)
    img_h, img_w = rgb_arr.shape[:2]
    sx, sy = page_w / max(float(img_w), 1.0), page_h / max(float(img_h), 1.0)

    with _OCR_INFER_LOCK:
        res = eng(rgb_arr)
    boxes = getattr(res, "boxes", None)
    txts = getattr(res, "txts", None)
    scores = getattr(res, "scores", None)
    if boxes is None or txts is None:
        return []

    raw_items: list[dict[str, Any]] = []
    for i, (quad, txt) in enumerate(zip(boxes, txts)):
        sc = float(scores[i]) if scores is not None and i < len(scores) else 1.0
        clean = str(txt or "").strip()
        if sc < 0.50 or not clean:
            continue
        xs = [float(pt[0]) for pt in quad]
        ys = [float(pt[1]) for pt in quad]
        px0, py0 = max(0, int(min(xs))), max(0, int(min(ys)))
        px1, py1 = min(img_w, int(round(max(xs)))), min(img_h, int(round(max(ys))))
        vx0, vy0 = max(0.0, min(xs) * sx), max(0.0, min(ys) * sy)
        vx1, vy1 = min(page_w, max(xs) * sx), min(page_h, max(ys) * sy)
        vw, vh = vx1 - vx0, vy1 - vy0
        if vw < 4.0 or vh < 4.0:
            continue
        fs = round(max(6.0, min(vh * 0.78, 48.0)), 2)
        fg_rgb, _ = _estimate_fg_bg_rgb(rgb_arr, px0, py0, px1, py1)
        raw_items.append(
            {"bbox": (vx0, vy0, vx1, vy1), "text": clean, "fs": fs, "fg": fg_rgb, "reg_idx": -1, "btype": "paragraph", "locked": False}
        )
    if not raw_items:
        return []

    allow_hard_lock = len(raw_items) > 5
    if visual_regions:
        for it in raw_items:
            best: tuple[float, int, Any] | None = None
            for r_idx, vr in enumerate(visual_regions):
                if bbox_ioa(it["bbox"], vr.bbox) >= 0.55:
                    area = max(0.0, (vr.bbox[2] - vr.bbox[0]) * (vr.bbox[3] - vr.bbox[1]))
                    if best is None or area < best[0]:
                        best = (area, r_idx, vr)
            if best is not None:
                _, r_idx, vr = best
                it["reg_idx"] = r_idx
                it["btype"] = LABEL_TO_BLOCK_TYPE.get(vr.label, "paragraph")
                if vr.label in _HARD_LOCK_LABELS and float(vr.score) >= 0.50 and allow_hard_lock:
                    it["locked"] = True

    raw_items.sort(key=lambda d: (d["bbox"][1], d["bbox"][0]))
    groups: list[list[dict[str, Any]]] = []
    for it in raw_items:
        ix0, iy0, ix1, iy1 = it["bbox"]
        placed = False
        if not it["locked"]:
            for grp in reversed(groups):
                last = grp[-1]
                if last["locked"] or last["reg_idx"] != it["reg_idx"] or last["btype"] != it["btype"]:
                    continue
                lx0, _, lx1, ly1 = last["bbox"]
                fs_m = min(last["fs"], it["fs"])
                vgap = iy0 - ly1
                if (
                    0.0 <= vgap <= max(fs_m * 0.95, 6.0)
                    and abs(ix0 - lx0) <= max(fs_m * 2.2, 16.0)
                    and abs(it["fs"] - last["fs"]) <= max(last["fs"] * 0.28, 2.5)
                    and ix0 <= lx1 and lx0 <= ix1
                ):
                    grp.append(it)
                    placed = True
                    break
        if not placed:
            groups.append([it])

    blocks: list[BlockIR] = []
    for grp in groups:
        bx = [round(min(d["bbox"][0] for d in grp), 2), round(min(d["bbox"][1] for d in grp), 2), round(max(d["bbox"][2] for d in grp), 2), round(max(d["bbox"][3] for d in grp), 2)]
        fs = round(statistics.median(d["fs"] for d in grp), 2)
        txt = " ".join(d["text"] for d in grp)
        is_locked = grp[0]["locked"]
        blocks.append(
            BlockIR(
                id=f"p{page_index}_b{len(blocks) + 1}",
                source_layer=source_layer,  # type: ignore[arg-type]
                block_type=grp[0]["btype"],  # type: ignore[arg-type]
                src_bbox=bx,
                layout_bbox=list(bx),
                raw_src_text=txt,
                src_text=txt,
                style=BlockStyle(font_family="sans", font_size=fs, color_rgb=list(grp[0]["fg"]), align="left", line_height=1.2),
                base_locked=is_locked,
                locked=is_locked,
            )
        )
    median_fs = statistics.median(d["fs"] for d in raw_items)
    blocks = sort_blocks_xy_order(blocks, median_fs)
    from fidelpdf.passes.pass3_layout import _resolve_block_overlaps

    _resolve_block_overlaps(blocks)
    for idx, b in enumerate(blocks):
        b.id = f"p{page_index}_b{idx + 1}"
    return blocks


def inpaint_page_image(
    pil_img: Image.Image,
    page_w: float,
    page_h: float,
    blocks: list[BlockIR],
    use_base_locked: bool = True,
) -> Image.Image:
    """Erase unlocked OCR text blocks from raster page image using solid fill or TELEA inpainting."""
    rgb_img = pil_img.convert("RGB")
    rgb_arr = np.asarray(rgb_img)
    img_h, img_w = rgb_arr.shape[:2]
    sx = float(img_w) / max(page_w, 1.0)
    sy = float(img_h) / max(page_h, 1.0)

    boxes_px: list[tuple[int, int, int, int]] = []
    for blk in blocks:
        is_locked = blk.base_locked if use_base_locked else blk.locked
        if is_locked:
            continue
        x0 = max(0, int(blk.src_bbox[0] * sx) - 2)
        y0 = max(0, int(blk.src_bbox[1] * sy) - 2)
        x1 = min(img_w, int(round(blk.src_bbox[2] * sx)) + 2)
        y1 = min(img_h, int(round(blk.src_bbox[3] * sy)) + 2)
        if x1 > x0 and y1 > y0:
            boxes_px.append((x0, y0, x1, y1))

    if not boxes_px:
        return rgb_img

    bgr = cv2.cvtColor(rgb_arr, cv2.COLOR_RGB2BGR)
    orig_bgr = bgr.copy()
    tex_mask = np.zeros((img_h, img_w), dtype=np.uint8)
    for x0, y0, x1, y1 in boxes_px:
        bx0, by0 = max(0, x0 - 2), max(0, y0 - 2)
        bx1, by1 = min(img_w, x1 + 2), min(img_h, y1 + 2)
        rings: list[np.ndarray] = []
        if by0 < y0:
            rings.append(orig_bgr[by0:y0, bx0:bx1].reshape(-1, 3))
        if y1 < by1:
            rings.append(orig_bgr[y1:by1, bx0:bx1].reshape(-1, 3))
        if bx0 < x0:
            rings.append(orig_bgr[y0:y1, bx0:x0].reshape(-1, 3))
        if x1 < bx1:
            rings.append(orig_bgr[y0:y1, x1:bx1].reshape(-1, 3))
        border = np.concatenate(rings, axis=0) if rings else orig_bgr[y0:y1, x0:x1].reshape(-1, 3)
        if float(np.std(border.astype(np.float32))) < 12.0:
            med = np.median(border.astype(np.float32), axis=0).astype(np.uint8)
            bgr[y0:y1, x0:x1] = med
        else:
            tex_mask[y0:y1, x0:x1] = 255

    if np.any(tex_mask):
        bgr = cv2.inpaint(bgr, tex_mask, 3, cv2.INPAINT_TELEA)

    out_rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    return Image.fromarray(out_rgb)


def replace_page_with_raster_image(
    pdf: pikepdf.Pdf,
    page_idx: int,
    clean_img: Image.Image,
    page_ir: PageIR,
) -> None:
    """Replace one page's content & resources with a single inpainted RGB raster background."""
    rgb = clean_img.convert("RGB")
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=92)
    img_xobj = pdf.make_stream(buf.getvalue())
    img_xobj["/Type"] = pikepdf.Name("/XObject")
    img_xobj["/Subtype"] = pikepdf.Name("/Image")
    img_xobj["/Width"] = rgb.width
    img_xobj["/Height"] = rgb.height
    img_xobj["/ColorSpace"] = pikepdf.Name("/DeviceRGB")
    img_xobj["/BitsPerComponent"] = 8
    img_xobj["/Filter"] = pikepdf.Name("/DCTDecode")

    page = pdf.pages[page_idx]
    box = pikepdf.Array([0.0, 0.0, float(page_ir.width), float(page_ir.height)])
    page["/MediaBox"] = box
    page["/CropBox"] = box
    if "/Rotate" in page:
        del page["/Rotate"]
    page["/Resources"] = pikepdf.Dictionary({"/XObject": pikepdf.Dictionary({"/FidelBg0": img_xobj})})
    cmd = f"q {page_ir.width:.3f} 0 0 {page_ir.height:.3f} 0 0 cm /FidelBg0 Do Q\n".encode("ascii")
    page.Contents = pdf.make_stream(cmd)
