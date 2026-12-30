"""Commercial-safe RapidOCR + OpenCV background inpainting for bypass_visual pages (Apache-2.0 / MIT)."""

from __future__ import annotations

import io
import math
import os
import re
import statistics
import threading
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np
import pikepdf
from PIL import Image

from fidelpdf.geometry import bbox_ioa
from fidelpdf.ir.schema import BlockIR, BlockStyle, PageIR
from fidelpdf.passes.pass3_vision_fusion import sort_blocks_xy_order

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

            _OCR_ENGINE = RapidOCR(
                params={
                    "Global.use_cls": False,
                    "Det.box_thresh": 0.30,
                    "Det.thresh": 0.20,
                }
            )
        except Exception:
            _OCR_INIT_FAILED = True
            return None
    return _OCR_ENGINE


def vision_ocr_available() -> bool:
    """Return True when RapidOCR ONNX runtime is available and enabled."""
    return _get_ocr_engine() is not None


# ---------------------------------------------------------------------------
# Wave 3 W3-1: red seal / company chop top-level foreground overlay
# ---------------------------------------------------------------------------

_SEAL_MIN_BLOB_PX = 120
_SEAL_MIN_SIDE_PX = 20
_SEAL_MAX_SIDE_RATIO = 0.45
_SEAL_MAX_ASPECT = 6.0
_SEAL_MAX_BBOX_AREA_RATIO = 0.35
_SEAL_MIN_FILL = 0.04
_SEAL_MAX_FILL = 0.75
_SEAL_MIN_RING_CIRCULARITY = 0.60
_SEAL_RING_SQUARENESS = 1.60
_SEAL_MIN_INNER_BLOBS = 2

# Wave 5 W5-1: half-circle seam seals (骑缝章) pressed across a page edge.
_SEAL_EDGE_PX = 12
_SEAL_HALF_MIN_SIDE_PX = 24
_SEAL_HALF_MAX_HEIGHT_RATIO = 0.45
_SEAL_HALF_MAX_ASPECT = 3.2
_SEAL_HALF_MIN_INNER_BLOBS = 2
_SEAL_HALF_CENTER_EDGE_TOL = 0.55
_SEAL_HALF_MIN_RADIUS_RATIO = 0.42


def _edge_of_box(x: int, w: int, img_w: int) -> int:
    """0 = not page-edge touching, 1 = left edge, 2 = right edge."""
    if x <= _SEAL_EDGE_PX:
        return 1
    if x + w >= img_w - _SEAL_EDGE_PX:
        return 2
    return 0


def _half_seal_keep(
    raw: np.ndarray,
    merged: np.ndarray,
    labels: np.ndarray,
    stats: np.ndarray,
    n_lbl: int,
    img_w: int,
    img_h: int,
) -> np.ndarray:
    """Mask out page-edge semicircle chops and the strokes they enclose.

    A seam seal (骑缝章) is stamped across the stitch, so each page only carries one half. The
    visible arc is a semi-annulus sitting flush against the left or right page edge, with a star
    and/or character strokes inside it. Discriminators against the red artwork that must NOT be
    lifted (thin vertical rules, full-height red frames, long horizontal red banners):

    * must touch within 12px of the left or right edge,
    * both bbox sides >= 24px, height <= 45% of the page (kills full-height frame lines),
    * aspect <= 3.2 (kills thin rules in either orientation),
    * pixel fill 0.04..0.75 (a solid line fills its bbox completely),
    * the min-enclosing circle centre must sit on the touched edge (a true page-edge semicircle),
    * at least 2 independent red marks must live inside the semicircle projection.
    """
    keep = np.zeros_like(merged)
    if n_lbl <= 1:
        return keep

    boxes: list[tuple[int, int, int, int, int]] = [
        (int(stats[i][0]), int(stats[i][1]), int(stats[i][2]), int(stats[i][3]), int(stats[i][4]))
        for i in range(1, n_lbl)
    ]
    img_area = float(img_w * img_h)

    for lbl in range(1, n_lbl):
        x, y, w, h, area = boxes[lbl - 1]
        edge = _edge_of_box(x, w, img_w)
        if edge == 0:
            continue
        if w < _SEAL_HALF_MIN_SIDE_PX or h < _SEAL_HALF_MIN_SIDE_PX:
            continue
        if h > _SEAL_HALF_MAX_HEIGHT_RATIO * img_h:
            continue
        if max(w, h) / float(max(min(w, h), 1)) > _SEAL_HALF_MAX_ASPECT:
            continue
        if float(w * h) > _SEAL_MAX_BBOX_AREA_RATIO * img_area:
            continue
        fill = float(area) / float(max(w * h, 1))
        if not (_SEAL_MIN_FILL <= fill <= _SEAL_MAX_FILL):
            continue

        comp = (labels[y : y + h, x : x + w] == lbl).astype(np.uint8) * 255
        ys_i, xs_i = np.nonzero(comp)
        if xs_i.size < _SEAL_MIN_BLOB_PX:
            continue
        pts = np.column_stack([xs_i, ys_i]).astype(np.float32)
        (ccx, ccy), radius = cv2.minEnclosingCircle(pts)
        if radius < _SEAL_HALF_MIN_RADIUS_RATIO * h:
            continue
        # A page-edge semicircle has its circumscribing centre sitting on the stitched edge.
        edge_dist = float(ccx) if edge == 1 else float(w - ccx)
        if edge_dist > _SEAL_HALF_CENTER_EDGE_TOL * radius:
            continue

        # The arc must be hollow (ring band), not a filled wedge.
        cnts, _hier = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not cnts:
            continue
        boundary = max(cnts, key=cv2.contourArea)
        hull = cv2.convexHull(boundary)
        hull_area = float(cv2.contourArea(hull))
        band_area = float(cv2.contourArea(boundary))
        if hull_area <= 0.0 or band_area / hull_area > 0.92:
            continue

        # Independent red marks (star corners / arc characters / inner ring) inside the projection.
        pad_x, pad_y = w * 0.12, h * 0.08
        inner: list[int] = []
        for other in range(1, n_lbl):
            if other == lbl:
                continue
            bx, by, bw, bh, barea = boxes[other - 1]
            if barea < _SEAL_MIN_BLOB_PX:
                continue
            if bw > w * 0.95 or bh > h * 0.95:
                continue
            gx = float(stats[other][0] + stats[other][2] * 0.5)
            gy = float(stats[other][1] + stats[other][3] * 0.5)
            if not (x - pad_x <= gx <= x + w + pad_x and y - pad_y <= gy <= y + h + pad_y):
                continue
            inner.append(other)
        if len(inner) < _SEAL_HALF_MIN_INNER_BLOBS:
            continue

        region = (slice(y, y + h), slice(x, x + w))
        keep[region] = np.maximum(keep[region], np.where(labels[region] == lbl, 255, 0).astype(np.uint8))
        for other in inner:
            bx, by, bw, bh, _ba = boxes[other - 1]
            pad = max(4, int(round(max(bw, bh) * 0.25)))
            sx0, sy0 = max(0, bx - pad), max(0, by - pad)
            sx1, sy1 = min(img_w, bx + bw + pad), min(img_h, by + bh + pad)
            sub = (slice(sy0, sy1), slice(sx0, sx1))
            keep[sub] = np.maximum(keep[sub], np.where(labels[sub] == other, 255, 0).astype(np.uint8))

    return cv2.bitwise_and(keep, raw)


def _red_seal_mask(rgb_arr: np.ndarray) -> np.ndarray:
    """Return a 0/255 mask holding only chop-like annular red blobs plus the strokes they enclose.

    A company chop is a *ring* (outer circle, often a second inner circle) wrapping a star, arc text
    and character strokes. Detecting the ring alone is not enough -- circled numerals, the letter "O"
    and red bullet glyphs also score high on circularity. So a ring is only promoted to a seal when
    it also encloses several independent red marks spread across its interior, which is what a
    stamped chop always has and a typographic ring never does.
    """
    img_h, img_w = rgb_arr.shape[:2]
    empty = np.zeros((img_h, img_w), dtype=np.uint8)
    if img_h < 40 or img_w < 40:
        return empty

    hsv = cv2.cvtColor(rgb_arr, cv2.COLOR_RGB2HSV)
    h_ch, s_ch, v_ch = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    raw = (((h_ch <= 12) | (h_ch >= 168)) & (s_ch >= 90) & (v_ch >= 80)).astype(np.uint8) * 255
    if not raw.any():
        return empty

    # Bridge neighbouring seal strokes (ring + inner star/chop characters) into one blob.
    k = int(round(min(img_w, img_h) * 0.010))
    k = max(3, min(k, 15))
    if k % 2 == 0:
        k += 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    merged = cv2.morphologyEx(raw, cv2.MORPH_CLOSE, kernel, iterations=1)

    n_lbl, labels, stats, centroids = cv2.connectedComponentsWithStats(merged, connectivity=8)
    if n_lbl <= 1:
        return empty
    img_area = float(img_w * img_h)
    max_side = _SEAL_MAX_SIDE_RATIO * float(min(img_w, img_h))

    boxes: list[tuple[int, int, int, int, int]] = []
    rings: list[int] = []
    for lbl in range(1, n_lbl):
        x, y, w, h, area = (int(v) for v in stats[lbl])
        boxes.append((x, y, w, h, area))
        if area < _SEAL_MIN_BLOB_PX:
            continue
        if w < _SEAL_MIN_SIDE_PX or h < _SEAL_MIN_SIDE_PX:
            continue
        if max(w, h) > max_side:
            continue
        if max(w, h) / float(max(min(w, h), 1)) > _SEAL_RING_SQUARENESS:
            continue
        if float(w * h) > _SEAL_MAX_BBOX_AREA_RATIO * img_area:
            continue
        fill = float(area) / float(max(w * h, 1))
        if not (_SEAL_MIN_FILL <= fill <= _SEAL_MAX_FILL):
            continue

        comp = (labels[y : y + h, x : x + w] == lbl).astype(np.uint8) * 255
        cnts, hier = cv2.findContours(comp, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
        if not cnts or hier is None:
            continue
        outer = [c for i, c in enumerate(cnts) if hier[0][i][3] == -1]
        if not outer:
            continue
        boundary = max(outer, key=cv2.contourArea)
        b_area = float(cv2.contourArea(boundary))
        b_per = float(cv2.arcLength(boundary, True))
        if b_area <= 0.0 or b_per <= 0.0:
            continue
        if 4.0 * math.pi * b_area / (b_per * b_per) < _SEAL_MIN_RING_CIRCULARITY:
            continue
        rings.append(lbl)

    if not rings:
        # No full circle chop, but a page-edge semicircle seam seal may still be present.
        return _half_seal_keep(raw, merged, labels, stats, n_lbl, img_w, img_h)

    keep = np.zeros_like(merged)
    for ring_lbl in rings:
        rx, ry, rw, rh, _ra = boxes[ring_lbl - 1]
        cx, cy = float(centroids[ring_lbl][0]), float(centroids[ring_lbl][1])
        pad_x, pad_y = rw * 0.18, rh * 0.18
        enclosed: list[int] = []
        for lbl in range(1, n_lbl):
            if lbl == ring_lbl:
                continue
            bx, by, bw, bh, barea = boxes[lbl - 1]
            if barea < _SEAL_MIN_BLOB_PX:
                continue
            bcx, bcy = float(centroids[lbl][0]), float(centroids[lbl][1])
            if not (rx - pad_x <= bcx <= rx + rw + pad_x and ry - pad_y <= bcy <= ry + rh + pad_y):
                continue
            # Reject anything wider than the ring itself (a rule or neighbouring text bleeding in).
            if bw > rw * 0.95 or bh > rh * 0.95:
                continue
            enclosed.append(lbl)

        if len(enclosed) < _SEAL_MIN_INNER_BLOBS:
            continue
        if not (rx <= cx <= rx + rw and ry <= cy <= ry + rh):
            continue

        region = (slice(ry, ry + rh), slice(rx, rx + rw))
        keep[region] = np.maximum(keep[region], np.where(labels[region] == ring_lbl, 255, 0).astype(np.uint8))
        for lbl in enclosed:
            bx, by, bw, bh, _barea = boxes[lbl - 1]
            pad = max(4, int(round(max(bw, bh) * 0.25)))
            x0, y0 = max(0, bx - pad), max(0, by - pad)
            x1, y1 = min(img_w, bx + bw + pad), min(img_h, by + bh + pad)
            sub = (slice(y0, y1), slice(x0, x1))
            keep[sub] = np.maximum(keep[sub], np.where(labels[sub] == lbl, 255, 0).astype(np.uint8))

    # Restrict back to genuinely red pixels so anti-aliased halo pixels are not stamped as opaque.
    full = cv2.bitwise_and(keep, raw)
    # W5-1: page-edge semicircle seam seals (骑缝章) are found by a separate detector and merged in.
    half = _half_seal_keep(raw, merged, labels, stats, n_lbl, img_w, img_h)
    if half.any():
        full = np.maximum(full, half)
    return full

def extract_red_seal_overlay(
    pil_img: Image.Image,
    page_w: float,
    page_h: float,
    out_png_path: Path | str,
) -> Optional[str]:
    """Extract a transparent-background red seal PNG so it can be re-stamped above translated text."""
    if os.getenv("FIDELPDF_RED_SEAL_OVERLAY", "1") == "0":
        return None
    if page_w <= 0 or page_h <= 0:
        return None
    try:
        rgb_arr = np.asarray(pil_img.convert("RGB"))
        mask = _red_seal_mask(rgb_arr)
    except Exception:
        return None
    if not mask.any():
        return None

    rgba = np.zeros((rgb_arr.shape[0], rgb_arr.shape[1], 4), dtype=np.uint8)
    rgba[:, :, :3] = rgb_arr
    rgba[:, :, 3] = np.where(mask > 0, 255, 0).astype(np.uint8)
    target = Path(out_png_path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(rgba, mode="RGBA").save(target)
    except Exception:
        return None
    return str(target)


# ---------------------------------------------------------------------------
# Wave 3 W3-2: phone-photo deskew + shadow flattening (pure CPU OpenCV)
# ---------------------------------------------------------------------------

_PHOTO_CLEAN_P75 = 235.0
_PHOTO_UNIFORM_MIN_P75 = 145.0
_PHOTO_CLEAN_SPREAD = 22.0
_PHOTO_CLEAN_BLOCK_STD = 12.0
_PHOTO_CLEAN_ANGLE = 0.7
_PHOTO_DESHADOW_P75 = 215.0
_PHOTO_MAX_SKEW_DEG = 12.0
_PHOTO_MIN_SKEW_SUPPORT = 5
_PHOTO_TARGET_LUMA = 250.0


def _normalized_luma(gray: np.ndarray, target: float = _PHOTO_TARGET_LUMA) -> tuple[np.ndarray, np.ndarray]:
    """Flatten a smooth illumination gradient and return (normalized luma, per-pixel gain map)."""
    h, w = gray.shape[:2]
    step = max(1.0, float(max(h, w)) / 640.0)
    sw, sh = max(8, int(round(w / step))), max(8, int(round(h / step)))
    small = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_AREA)
    k = int(max(9, (min(sh, sw) // 10) | 1))
    field = cv2.GaussianBlur(small.astype(np.float32), (k, k), 0)
    field = np.maximum(field, 6.0)
    gain = np.clip(target / field, 1.0, 2.4)
    if (sw, sh) != (w, h):
        gain = cv2.resize(gain.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR)
    out = np.clip(gray.astype(np.float32) * gain, 0.0, 255.0)
    return out.astype(np.uint8), gain.astype(np.float32)


def _block_luma_stats(gray: np.ndarray, grid: int = 4) -> tuple[float, float, float]:
    """Return (p25, p75, std) over a `grid`x`grid` lattice of block median luminances."""
    h, w = gray.shape[:2]
    meds: list[float] = []
    for gy in range(grid):
        y0, y1 = int(gy * h / grid), int((gy + 1) * h / grid)
        for gx in range(grid):
            x0, x1 = int(gx * w / grid), int((gx + 1) * w / grid)
            blk = gray[y0:y1, x0:x1]
            if blk.size:
                meds.append(float(np.median(blk)))
    if not meds:
        return 255.0, 255.0, 0.0
    arr = np.asarray(meds, dtype=np.float32)
    return float(np.percentile(arr, 25)), float(np.percentile(arr, 75)), float(np.std(arr))


def estimate_skew_angle(gray: np.ndarray) -> Optional[float]:
    """Estimate page skew in degrees (+down-right slope); None when no significant tilt is proven."""
    h, w = gray.shape[:2]
    if h < 32 or w < 32:
        return None
    step = max(1.0, float(w) / 640.0)
    if step > 1.0:
        small = cv2.resize(gray, (640, max(16, int(round(h / step)))), interpolation=cv2.INTER_AREA)
    else:
        small = gray
    flat, _ = _normalized_luma(small)
    edges = cv2.Canny(flat, 60, 180)
    sh, sw = small.shape[:2]
    min_len = max(40, int(round(sw * 0.30)))
    try:
        lines = cv2.HoughLinesP(
            edges,
            1,
            math.pi / 360.0,
            threshold=60,
            minLineLength=min_len,
            maxLineGap=8,
        )
    except Exception:
        return None
    if lines is None or len(lines) == 0:
        return None

    bins: dict[int, list[float]] = {}
    for seg in np.asarray(lines).reshape(-1, 4):
        dx = float(seg[2] - seg[0])
        dy = float(seg[3] - seg[1])
        if abs(dx) < 1e-6:
            continue
        ang = math.degrees(math.atan2(dy, dx))
        if ang > 45.0 or ang < -45.0:
            continue
        bins.setdefault(int(round(ang)), []).append(ang)
    if not bins:
        return None

    best = max(bins, key=lambda k: (len(bins[k]), -abs(k)))
    support = [a for k, vals in bins.items() if abs(k - best) <= 1 for a in vals]
    if len(support) < _PHOTO_MIN_SKEW_SUPPORT:
        return None
    angle = float(np.median(support))
    if abs(angle) < _PHOTO_CLEAN_ANGLE or abs(angle) > _PHOTO_MAX_SKEW_DEG:
        return None
    return angle


def _order_quad_clockwise(pts: np.ndarray) -> np.ndarray:
    """Sort four points as top-left, top-right, bottom-right, bottom-left."""
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).reshape(-1)
    tl = pts[int(np.argmin(s))]
    br = pts[int(np.argmax(s))]
    tr = pts[int(np.argmin(d))]
    bl = pts[int(np.argmax(d))]
    return np.array([tl, tr, br, bl], dtype=np.float32)


def _quad_is_trapezoid(quad: np.ndarray) -> bool:
    """Return True when the quad shows real perspective distortion, not just a slight jitter."""
    (tl, tr, br, bl) = [np.asarray(p, dtype=np.float64) for p in quad]

    def _dist(a: np.ndarray, b: np.ndarray) -> float:
        return float(np.hypot(a[0] - b[0], a[1] - b[1]))

    top, bottom = _dist(tl, tr), _dist(bl, br)
    left, right = _dist(tl, bl), _dist(tr, br)
    for a, b in ((top, bottom), (left, right)):
        if min(a, b) <= 1.0:
            return False
        if abs(a - b) / min(a, b) >= 0.03:
            return True

    def _angle(p0: np.ndarray, p1: np.ndarray, p2: np.ndarray) -> float:
        v1 = p0 - p1
        v2 = p2 - p1
        n1, n2 = np.linalg.norm(v1), np.linalg.norm(v2)
        if n1 <= 1e-6 or n2 <= 1e-6:
            return 90.0
        cos_t = float(np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0))
        return math.degrees(math.acos(cos_t))

    corners = [(tl, tr, bl), (tr, br, tl), (br, bl, tr), (bl, tl, br)]
    return any(abs(_angle(p, v, q) - 90.0) >= 3.0 for p, v, q in corners)


_PHOTO_DEWARP_MIN_AREA = 0.45
_PHOTO_DEWARP_MAX_AREA = 0.95
_PHOTO_DEWARP_BG_DARKER = 12.0
_PHOTO_DEWARP_MIN_SIDE = 0.28


def dewarp_photo_quad(pil_img: Image.Image) -> tuple[Image.Image, bool]:
    """Perspective-correct a photo whose bright paper sheet sits on a darker background.

    Returns `(dewarped, True)` only when a large bright sheet is found whose corner quad is a
    genuine trapezoid (opposite sides differ by >= 3% or a corner deviates >= 3 degrees from 90).
    Everything else -- clean scans, flat captures, borderline noise -- returns `(pil_img, False)`
    untouched, so the existing fast paths stay byte-identical.
    """
    if os.getenv("FIDELPDF_PHOTO_DEWARP", "1") == "0":
        return pil_img, False

    rgb = pil_img.convert("RGB")
    arr = np.asarray(rgb)
    h, w = arr.shape[:2]
    if h < 96 or w < 96:
        return pil_img, False

    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    step = max(1.0, float(max(h, w)) / 512.0)
    sw, sh = max(32, int(round(w / step))), max(32, int(round(h / step)))
    thumb = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_AREA) if (sw, sh) != (w, h) else gray

    # Paper must be markedly brighter than the surrounding background to be a real photo sheet.
    p_high = float(np.percentile(thumb, 88))
    p_low = float(np.percentile(thumb, 12))
    if p_high - p_low < _PHOTO_DEWARP_BG_DARKER * 2.0:
        return pil_img, False
    thresh = int(round((p_high + p_low) * 0.5))
    blurred = cv2.GaussianBlur(thumb, (5, 5), 0)
    _, binary = cv2.threshold(blurred, thresh, 255, cv2.THRESH_BINARY)
    binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8), iterations=2)

    cnts, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return pil_img, False
    biggest = max(cnts, key=cv2.contourArea)
    thumb_area = float(sw * sh)
    area_ratio = float(cv2.contourArea(biggest)) / max(thumb_area, 1.0)
    if not (_PHOTO_DEWARP_MIN_AREA <= area_ratio <= _PHOTO_DEWARP_MAX_AREA):
        return pil_img, False

    peri = float(cv2.arcLength(biggest, True))
    approx = cv2.approxPolyDP(biggest, 0.02 * peri, True)
    if len(approx) != 4:
        return pil_img, False
    if not cv2.isContourConvex(approx):
        return pil_img, False

    quad_small = _order_quad_clockwise(approx.reshape(4, 2).astype(np.float32))
    if not _quad_is_trapezoid(quad_small):
        return pil_img, False

    # A real photographed sheet sits inside a darker surrounding background rather than being a
    # full-bleed book photo touching the image border on multiple sides (FIX-018: P22 portrait).
    interior_corners = sum(
        1 for cx, cy in quad_small if 3.0 <= float(cx) <= sw - 4.0 and 3.0 <= float(cy) <= sh - 4.0
    )
    if interior_corners < 2:
        return pil_img, False
    m_px = max(4, int(min(sh, sw) * 0.03))
    margins_dark = [
        float(np.mean(binary[:m_px, :] == 0)),
        float(np.mean(binary[-m_px:, :] == 0)),
        float(np.mean(binary[:, :m_px] == 0)),
        float(np.mean(binary[:, -m_px:] == 0)),
    ]
    if sum(1 for frac in margins_dark if frac >= 0.25) < 3:
        return pil_img, False

    scale_x, scale_y = w / float(sw), h / float(sh)
    quad = np.column_stack([quad_small[:, 0] * scale_x, quad_small[:, 1] * scale_y]).astype(np.float32)

    (tl, tr, br, bl) = quad
    width_top = float(np.hypot(*(tr - tl)))
    width_bottom = float(np.hypot(*(br - bl)))
    height_left = float(np.hypot(*(bl - tl)))
    height_right = float(np.hypot(*(br - tr)))
    out_w = int(round(max(width_top, width_bottom)))
    out_h = int(round(max(height_left, height_right)))
    if out_w < int(w * _PHOTO_DEWARP_MIN_SIDE) or out_h < int(h * _PHOTO_DEWARP_MIN_SIDE):
        return pil_img, False
    out_w, out_h = min(out_w, w * 2), min(out_h, h * 2)
    if out_w <= 8 or out_h <= 8:
        return pil_img, False

    dst = np.array(
        [[0.0, 0.0], [float(out_w - 1), 0.0], [float(out_w - 1), float(out_h - 1)], [0.0, float(out_h - 1)]],
        dtype=np.float32,
    )
    try:
        mat = cv2.getPerspectiveTransform(quad.astype(np.float32), dst)
        warped = cv2.warpPerspective(arr, mat, (out_w, out_h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    except Exception:
        return pil_img, False
    if warped.size == 0:
        return pil_img, False
    return Image.fromarray(warped), True


def _border_luma_stats(gray: np.ndarray) -> tuple[float, float, float]:
    """Sample 12 segments along the 4 outer 4% margins (p80 each) to detect real illumination gradients."""
    h, w = gray.shape[:2]
    m = max(6, int(round(min(h, w) * 0.04)))
    vals: list[float] = []
    for i in range(3):
        x0, x1 = int(i * w / 3), int((i + 1) * w / 3)
        y0, y1 = int(i * h / 3), int((i + 1) * h / 3)
        vals.append(float(np.percentile(gray[:m, x0:x1], 80)))
        vals.append(float(np.percentile(gray[h - m :, x0:x1], 80)))
        vals.append(float(np.percentile(gray[y0:y1, :m], 80)))
        vals.append(float(np.percentile(gray[y0:y1, w - m :], 80)))
    arr = np.asarray(vals, dtype=np.float32)
    return float(np.std(arr)), float(np.percentile(arr, 85) - np.percentile(arr, 15)), float(np.median(arr))


def ocr_render_scale(page_w: float, page_h: float) -> float:
    """Choose a raster render scale that keeps A4/A3 crisp (2.0) without bloating 300-DPI-as-pt scans."""
    longest = max(float(page_w), float(page_h), 1.0)
    if longest <= 1200.0:
        return 2.0
    return round(max(0.75, min(2.0, 2400.0 / longest)), 4)


def preprocess_photo_image(pil_img: Image.Image) -> tuple[Image.Image, float]:
    """Dewarp, deskew, and deshadow a phone photo; clean scans pass straight through."""
    if os.getenv("FIDELPDF_PHOTO_PREPROCESS", "1") == "0":
        return pil_img, 0.0

    # W5-1: four-point perspective correction runs before any linear deskew.
    pil_img, did_dewarp = dewarp_photo_quad(pil_img)

    rgb = pil_img.convert("RGB")
    arr = np.asarray(rgb)
    h, w = arr.shape[:2]
    if h < 64 or w < 64:
        return pil_img, 0.0

    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    step = max(1.0, float(max(h, w)) / 640.0)
    tw, th = max(8, int(round(w / step))), max(8, int(round(h / step)))
    thumb = cv2.resize(gray, (tw, th)) if step > 1.0 else gray
    rgb_thumb = cv2.resize(arr, (tw, th), interpolation=cv2.INTER_AREA) if step > 1.0 else arr
    hsv_thumb = cv2.cvtColor(rgb_thumb, cv2.COLOR_RGB2HSV)
    sat_frac = float(np.mean(hsv_thumb[:, :, 1] > 45))
    p25, p75, block_std = _block_luma_stats(thumb)
    border_std, border_spr, border_med = _border_luma_stats(thumb)
    angle = estimate_skew_angle(thumb)

    is_flat_unskewed = not did_dewarp and (angle is None or abs(angle) < _PHOTO_CLEAN_ANGLE)
    flat_border_ok = border_std <= 22.0 and border_spr <= 35.0 and border_med >= _PHOTO_UNIFORM_MIN_P75
    clean_scan = is_flat_unskewed and (
        (
            p75 >= _PHOTO_UNIFORM_MIN_P75
            and (p75 - p25) <= _PHOTO_CLEAN_SPREAD
            and block_std <= _PHOTO_CLEAN_BLOCK_STD
        )
        or flat_border_ok
        or sat_frac >= 0.12
    )
    if clean_scan:
        return pil_img, 0.0

    out = arr
    applied = 0.0
    if angle is not None and _PHOTO_CLEAN_ANGLE <= abs(angle) <= _PHOTO_MAX_SKEW_DEG:
        center = (float(w) * 0.5, float(h) * 0.5)
        mat = cv2.getRotationMatrix2D(center, float(angle), 1.0)
        out = cv2.warpAffine(
            out,
            mat,
            (w, h),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        applied = float(angle)

    skip_deshadow_color = is_flat_unskewed and (sat_frac >= 0.12 or flat_border_ok)
    if not skip_deshadow_color and (
        border_std > 22.0
        or border_spr > 35.0
        or block_std > _PHOTO_CLEAN_BLOCK_STD
        or (p75 - p25) > _PHOTO_CLEAN_SPREAD
        or p75 < _PHOTO_UNIFORM_MIN_P75
    ):
        lab = cv2.cvtColor(out, cv2.COLOR_RGB2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        l_norm, _gain = _normalized_luma(l_ch)
        out = cv2.cvtColor(cv2.merge([l_norm, a_ch, b_ch]), cv2.COLOR_LAB2RGB)

    if applied == 0.0 and np.array_equal(out, arr):
        return pil_img, 0.0
    return Image.fromarray(out), applied


def _dominant_bg_color(pixels_f32: np.ndarray) -> tuple[np.ndarray, float]:
    """Return modal quantized-RGB cluster median and fraction (immune to dense strokes or JPEG ringing)."""
    if pixels_f32.size == 0:
        return np.array([255.0, 255.0, 255.0], dtype=np.float32), 1.0
    bins = np.clip((pixels_f32 // 16.0).astype(np.int32), 0, 15)
    keys = bins[:, 0] * 256 + bins[:, 1] * 16 + bins[:, 2]
    uniq, counts = np.unique(keys, return_counts=True)
    modal_key = uniq[int(np.argmax(counts))]
    seed = np.median(pixels_f32[keys == modal_key], axis=0)
    dist = np.sqrt(np.sum((pixels_f32 - seed) ** 2, axis=1))
    in_cluster = dist <= 32.0
    bg_med = np.median(pixels_f32[in_cluster], axis=0) if np.any(in_cluster) else seed
    bg_frac = float(np.mean(in_cluster))
    return bg_med.astype(np.float32), bg_frac


def _red_seal_pixel_mask(px_rgb: np.ndarray) -> np.ndarray:
    """Identify saturated red/magenta company-seal pixels in an Nx3 float32 RGB array."""
    r, g, b = px_rgb[:, 0], px_rgb[:, 1], px_rgb[:, 2]
    max_gb = np.maximum(g, b)
    return (r >= 135.0) & ((r - max_gb) >= 35.0)


def _estimate_fg_bg_rgb(
    rgb_arr: np.ndarray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Sample interior modal background RGB and 85th+ percentile outlier strokes for foreground RGB."""
    h, w = rgb_arr.shape[:2]
    ix0, iy0 = max(0, x0), max(0, y0)
    ix1, iy1 = min(w, x1), min(h, y1)
    if ix1 <= ix0 or iy1 <= iy0:
        return (0, 0, 0), (255, 255, 255)

    ph, pw = iy1 - iy0, ix1 - ix0
    py = 2 if ph >= 12 else (1 if ph >= 6 else 0)
    px = 2 if pw >= 12 else (1 if pw >= 6 else 0)
    core = rgb_arr[iy0 + py : iy1 - py, ix0 + px : ix1 - px].reshape(-1, 3).astype(np.float32)
    if core.size == 0:
        core = rgb_arr[iy0:iy1, ix0:ix1].reshape(-1, 3).astype(np.float32)
    if core.size == 0:
        return (0, 0, 0), (255, 255, 255)

    bg_med, _ = _dominant_bg_color(core)
    # When tight bold white/light text sits on a solid colored bar (e.g. white "SEGURIDAD" on
    # a blue banner), interior text pixels can outnumber background pixels and invert fg/bg.
    # If the 3px outer ring is strongly uniform, trust the outer ring as the true background.
    oy0, oy1 = max(0, iy0 - 3), min(h, iy1 + 3)
    ox0, ox1 = max(0, ix0 - 3), min(w, ix1 + 3)
    ring_parts: list[np.ndarray] = []
    if oy0 < iy0:
        ring_parts.append(rgb_arr[oy0:iy0, ox0:ox1].reshape(-1, 3))
    if iy1 < oy1:
        ring_parts.append(rgb_arr[iy1:oy1, ox0:ox1].reshape(-1, 3))
    if ox0 < ix0:
        ring_parts.append(rgb_arr[iy0:iy1, ox0:ix0].reshape(-1, 3))
    if ix1 < ox1:
        ring_parts.append(rgb_arr[iy0:iy1, ix1:ox1].reshape(-1, 3))
    if ring_parts:
        ring_px = np.concatenate(ring_parts, axis=0).astype(np.float32)
        ring_med, ring_frac = _dominant_bg_color(ring_px)
        if ring_frac >= 0.70 and float(np.linalg.norm(ring_med - bg_med)) > 35.0:
            bg_med = ring_med
    bg_rgb = (int(round(bg_med[0])), int(round(bg_med[1])), int(round(bg_med[2])))

    dist2 = np.sum((core - bg_med) ** 2, axis=1)
    min_ink_hi = max(6, int(len(core) * 0.01))
    min_ink_lo = max(6, int(len(core) * 0.008))
    ink_mask = dist2 >= 400.0
    if int(np.sum(ink_mask)) < min_ink_hi:
        ink_mask = dist2 >= 225.0
    if int(np.sum(ink_mask)) < min_ink_lo:
        # Flat patch without distinct strokes: pick contrasting fallback
        lum = (bg_rgb[0] + bg_rgb[1] + bg_rgb[2]) / 3.0
        fg_rgb = (255, 255, 255) if lum < 128.0 else (0, 0, 0)
        return fg_rgb, bg_rgb
    # If true dark/neutral text strokes coexist with saturated red seal strokes, drop the red seal
    # pixels so a company chop overlapping black text never tints the translated text red.
    # Require genuine dark neutral strokes (not pink anti-alias edges of pure red titles like 【見本】).
    seal_mask = _red_seal_pixel_mask(core)
    dark_neutral_ink = (
        ink_mask
        & (~seal_mask)
        & (np.max(core, axis=1) < 150.0)
        & ((core[:, 0] - np.maximum(core[:, 1], core[:, 2])) < 20.0)
    )
    n_seal = int(np.sum(seal_mask & ink_mask))
    n_dark = int(np.sum(dark_neutral_ink))
    if n_seal >= 4 and n_dark >= max(6, min_ink_lo // 2) and n_dark >= int((n_seal + n_dark) * 0.15):
        ink_mask = dark_neutral_ink
    ink_px = core[ink_mask]
    ink_d2 = dist2[ink_mask]
    core_cut = float(np.percentile(ink_d2, 50))
    core_strokes = ink_px[ink_d2 >= core_cut]
    fg_med = np.median(core_strokes if core_strokes.size else ink_px, axis=0)
    fg_rgb = (int(round(fg_med[0])), int(round(fg_med[1])), int(round(fg_med[2])))
    return fg_rgb, bg_rgb


def _estimate_ink_height_pt(
    rgb_arr: np.ndarray,
    px0: int,
    py0: int,
    px1: int,
    py1: int,
    sy: float,
    fallback_h: float,
) -> float:
    """Measure ink-stroke span inside an OCR box to eliminate detection-box padding inflation."""
    if (py1 - py0) < 6 or (px1 - px0) < 4:
        return fallback_h
    patch = rgb_arr[py0:py1, px0:px1].astype(np.float32)
    bg_med, _ = _dominant_bg_color(patch.reshape(-1, 3))
    d = np.sqrt(np.sum((patch - bg_med) ** 2, axis=2))
    # Exclude red seal pixels only when true dark/neutral text strokes coexist so pure red titles
    # (whose pink anti-aliased edges have R-max(G,B) < 35) are never stripped down to thin fringes.
    r_ch, g_ch, b_ch = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    seal_2d = (r_ch >= 135.0) & ((r_ch - np.maximum(g_ch, b_ch)) >= 35.0)
    dark_neutral_2d = (
        (~seal_2d)
        & (d > 45.0)
        & (np.max(patch, axis=2) < 150.0)
        & ((r_ch - np.maximum(g_ch, b_ch)) < 20.0)
    )
    n_seal_2d = int(np.sum(seal_2d & (d > 35.0)))
    n_dark_2d = int(np.sum(dark_neutral_2d))
    stripped_seal = n_seal_2d >= 8 and n_dark_2d >= 12 and n_dark_2d >= int((n_seal_2d + n_dark_2d) * 0.15)
    if stripped_seal:
        d = np.where(seal_2d, 0.0, d)
    r0, r1 = 0, patch.shape[0]
    for _ in range(2):
        if (r1 - r0) > 6 and float(np.mean(d[r0, :] > 45.0)) >= 0.65:
            r0 += 1
        else:
            break
    for _ in range(2):
        if (r1 - r0) > 6 and float(np.mean(d[r1 - 1, :] > 45.0)) >= 0.65:
            r1 -= 1
        else:
            break
    d_inner = d[r0:r1, :]
    ink_rows = np.where(np.mean(d_inner > 35.0, axis=1) >= 0.04)[0]
    if ink_rows.size == 0:
        return fallback_h
    ink_px = float(int(ink_rows[-1]) - int(ink_rows[0]) + 1)
    ink_pt = ink_px * sy
    min_ratio = 0.30 if stripped_seal else 0.60
    return max(fallback_h * min_ratio, min(fallback_h, ink_pt * 1.15))


_RED_SEAL_KW_RE = re.compile(r"(?:专用章|公章|印章|管理章|财务章|合同章|发票章|检验章|合格章|SEAL|STAMP)$", re.I)


def _is_red_seal_box(
    rgb_arr: np.ndarray,
    px0: int,
    py0: int,
    px1: int,
    py1: int,
    fg_rgb: tuple[int, int, int],
    clean: str,
) -> bool:
    """Detect red text enclosed inside a red square/round official stamp missed by layout detection."""
    s = (clean or "").strip()
    if not s or len(s) > 14:
        return False
    r, g, b = fg_rgb
    if r < 140 or (r - max(g, b)) < 40:
        return False
    img_h, img_w = rgb_arr.shape[:2]

    def _has_red(arr: np.ndarray, min_px: int = 6) -> bool:
        if arr.size == 0:
            return False
        af = arr.astype(np.float32)
        rm = (af[:, :, 0] >= 140.0) & ((af[:, :, 0] - np.maximum(af[:, :, 1], af[:, :, 2])) >= 35.0)
        return int(np.sum(rm)) >= min_px

    # 1. Official circular/oval red seal text ending with seal keywords (e.g. '婚姻证件管理专用章')
    # surrounded by red ring/arc pixels above and below.
    if _RED_SEAL_KW_RE.search(s):
        vpad = max(24, min(140, int((py1 - py0) * 1.8)))
        hpad = max(12, min(80, int((px1 - px0) * 0.35)))
        rx0, rx1 = max(0, px0 - hpad), min(img_w, px1 + hpad)
        ry0, ry1 = max(0, py0 - vpad), min(img_h, py1 + vpad)
        if py0 > ry0 and ry1 > py1 and _has_red(rgb_arr[ry0:py0, rx0:rx1], 20) and _has_red(rgb_arr[py1:ry1, rx0:rx1], 20):
            return True

    if len(s) > 8:
        return False
    pad = max(10, min(28, int(max(py1 - py0, px1 - px0) * 0.55)))
    ox0, oy0 = max(0, px0 - pad), max(0, py0 - pad)
    ox1, oy1 = min(img_w, px1 + pad), min(img_h, py1 + pad)
    if ox1 <= ox0 or oy1 <= oy0:
        return False

    sides = 0
    if py0 > oy0 and _has_red(rgb_arr[oy0:py0, ox0:ox1]):
        sides += 1
    if oy1 > py1 and _has_red(rgb_arr[py1:oy1, ox0:ox1]):
        sides += 1
    if px0 > ox0 and _has_red(rgb_arr[oy0:oy1, ox0:px0]):
        sides += 1
    if ox1 > px1 and _has_red(rgb_arr[oy0:oy1, px1:ox1]):
        sides += 1
    return sides == 4


def _is_giant_decorative_emblem(clean: str, bbox: tuple[float, float, float, float]) -> bool:
    """Detect giant single/double-character ornamental emblems (e.g. decorative '囍' on marriage certs)."""
    s = re.sub(r"\s+", "", clean or "")
    if not s or len(s) > 2:
        return False
    bw = max(bbox[2] - bbox[0], 1.0)
    bh = max(bbox[3] - bbox[1], 1.0)
    return bh >= 90.0 and 0.50 <= (bw / bh) <= 1.85


def _estimate_ink_density(
    rgb_arr: np.ndarray,
    px0: int,
    py0: int,
    px1: int,
    py1: int,
    *,
    fg_rgb: Optional[tuple[int, int, int]] = None,
    bg_rgb: Optional[tuple[int, int, int]] = None,
) -> float:
    """Estimate stroke ink fill density within the tight glyph ink box (for bold detection).

    Uses a foreground-adaptive mid-contrast threshold (floored at 55.0) so faint background
    watermarks and soft scan anti-aliasing halos do not inflate the tight box or regular text
    density, and caps oversized blank column runs so justified/tracked headings stay accurate.
    """
    if (py1 - py0) < 6 or (px1 - px0) < 8:
        return 0.0
    patch = rgb_arr[py0:py1, px0:px1].astype(np.float32)
    if bg_rgb is not None:
        bg_med = np.array(bg_rgb, dtype=np.float32)
    else:
        bg_med, _ = _dominant_bg_color(patch.reshape(-1, 3))
    d = np.sqrt(np.sum((patch - bg_med) ** 2, axis=2))
    if fg_rgb is not None:
        contr = float(np.linalg.norm(np.array(fg_rgb, dtype=np.float32) - bg_med))
    else:
        contr = float(np.percentile(d, 96))
    thr = max(55.0, contr * 0.50)
    mask = d >= thr
    ink_rows = np.where(np.mean(mask, axis=1) >= 0.03)[0]
    ink_cols = np.where(np.mean(mask, axis=0) >= 0.03)[0]
    if ink_rows.size < 4 or ink_cols.size < 4:
        return 0.0
    tight = mask[int(ink_rows[0]) : int(ink_rows[-1]) + 1, int(ink_cols[0]) : int(ink_cols[-1]) + 1]
    th = int(tight.shape[0])
    col_has = np.any(tight, axis=0)
    max_gap = max(3, int(round(th * 0.25)))
    n_cols = int(tight.shape[1])
    keep = np.ones(n_cols, dtype=bool)
    i = 0
    while i < n_cols:
        if not col_has[i]:
            j = i
            while j < n_cols and not col_has[j]:
                j += 1
            if (j - i) > max_gap:
                keep[i + max_gap : j] = False
            i = j
        else:
            i += 1
    return float(np.mean(tight[:, keep]))


def _is_faint_watermark_line(
    fg_rgb: tuple[int, int, int],
    bg_rgb: tuple[int, int, int],
    page_med_contr: float,
    dens: float,
) -> bool:
    """True for faint low-contrast security microtext or pale paper watermarks on high-contrast pages."""
    c_contr = float(math.sqrt(sum((float(a) - float(b)) ** 2 for a, b in zip(fg_rgb, bg_rgb))))
    if page_med_contr >= 120.0 and c_contr < 55.0 and dens <= 0.12:
        return True
    fg_luma = sum(fg_rgb) / 3.0
    bg_luma = sum(bg_rgb) / 3.0
    if (
        page_med_contr >= 180.0
        and bg_luma >= 225.0
        and fg_luma >= 185.0
        and (bg_luma - fg_luma) <= 60.0
        and c_contr < page_med_contr * 0.35
    ):
        return True
    return False


def _compute_ocr_bold_threshold(non_sig_cands: list[dict[str, Any]]) -> float:
    """Compute a page-adaptive ink-density threshold separating bold from regular OCR lines.

    Compact cards (<30 lines, e.g. IDs/licenses where 40-50% of fields are bold) anchor on the
    25th-percentile regular-label baseline; full-page prose/tabular documents anchor on the page
    median so dense scans can never invert the threshold below regular body weight.
    """
    if len(non_sig_cands) < 10:
        return 1.0
    dens_vals = sorted(
        float(c.get("dens", 0.0))
        for c in non_sig_cands
        if float(c.get("dens", 0.0)) > 0.05
        and (
            (sum(c["fg"]) / 3.0) < 140.0
            or ((sum(c["fg"]) / 3.0) > 200.0 and (sum(c["bg"]) / 3.0) < 150.0)
        )
    )
    if len(dens_vals) < 6:
        return 1.0
    p25 = dens_vals[int(len(dens_vals) * 0.25)]
    med = statistics.median(dens_vals)
    if len(dens_vals) < 30:
        return max(0.26, min(max(p25 * 1.24, 0.35), med * 1.22))
    cjk_lines = sum(
        1
        for c in non_sig_cands
        if any(
            ("\u3040" <= ch <= "\u30ff") or ("\u3400" <= ch <= "\u9fff") or ("\uac00" <= ch <= "\ud7af")
            for ch in str(c.get("clean", ""))
        )
    )
    cjk_frac = cjk_lines / max(len(non_sig_cands), 1)
    mult = 1.24 if cjk_frac >= 0.45 else 1.16
    return max(0.26, med * mult)


def _harmonize_ocr_font_sizes(ocr_lines: list[Any]) -> None:
    """Snap body-band OCR lines to their median size to eliminate detection-box jitter."""
    if len(ocr_lines) < 4:
        return
    med_fs = statistics.median(ln.font_size for ln in ocr_lines)
    body = [ln for ln in ocr_lines if med_fs * 0.84 <= ln.font_size <= med_fs * 1.18]
    if len(body) >= 4:
        body_med = round(statistics.median(ln.font_size for ln in body), 2)
        for ln in body:
            ln.font_size = body_med
        # Long prose lines (e.g. >=10 CJK/Kana/Hangul or >=18 chars) inflated by slight scan tilt or seal overlap
        # should also snap to body_med instead of triggering false title/center classification.
        body_boxes = [getattr(b, "bbox", None) for b in body if getattr(b, "bbox", None)]
        body_rgbs = [getattr(b, "fill_rgb", None) for b in body if getattr(b, "fill_rgb", None)]
        body_med_rgb = (
            tuple(statistics.median(c[i] for c in body_rgbs) for i in range(3))
            if body_rgbs
            else None
        )
        for ln in ocr_lines:
            txt = (getattr(ln, "text", "") or "").strip()
            cjk_n = sum(
                1 for ch in txt
                if ("\u4e00" <= ch <= "\u9fff") or ("\u3040" <= ch <= "\u30ff") or ("\uac00" <= ch <= "\ud7af")
            )
            is_prose_len = cjk_n >= 10 or len(txt) >= 18
            if not is_prose_len:
                continue
            # Never crush a distinct-color display title (e.g. bold blue card header 'Licencia Nacional de Conducir')
            # down to dark body text size.
            ln_rgb = getattr(ln, "fill_rgb", None)
            if (
                ln.font_size >= body_med * 1.15
                and ln_rgb is not None
                and body_med_rgb is not None
                and math.sqrt(sum((float(ln_rgb[i]) - float(body_med_rgb[i])) ** 2 for i in range(3))) >= 55.0
                and (max(ln_rgb) - min(ln_rgb)) >= 45
            ):
                continue
            max_ratio = 1.55
            lb = getattr(ln, "bbox", None)
            if lb is not None:
                # Tightly stacked/overlapping neighbor of a body_med line (e.g. bank name above address touching a seal)
                for bb in body_boxes:
                    if bb is lb:
                        continue
                    ov_x = min(lb[2], bb[2]) - max(lb[0], bb[0])
                    min_w = max(min(lb[2] - lb[0], bb[2] - bb[0]), 1.0)
                    v_gap = max(bb[1] - lb[3], lb[1] - bb[3])
                    if ov_x / min_w >= 0.45 and v_gap <= 4.0:
                        max_ratio = 1.70
                        break
            if body_med * 0.80 <= ln.font_size <= body_med * max_ratio:
                ln.font_size = body_med

    # Harmonize same-row multi-column OCR lines (e.g. table header rows like Date / Details / Amount / Balance)
    # when 3+ horizontally separated cells share a baseline band and differ only by OCR box jitter (<=1.35x).
    if not all(hasattr(l, "bbox") for l in ocr_lines):
        return
    rows: list[list[Any]] = []
    for ln in sorted(ocr_lines, key=lambda l: (l.bbox[1] + l.bbox[3]) * 0.5):
        yc = (ln.bbox[1] + ln.bbox[3]) * 0.5
        lh_pt = max(ln.bbox[3] - ln.bbox[1], 4.0)
        placed = False
        for grp in rows:
            gyc = sum((g.bbox[1] + g.bbox[3]) * 0.5 for g in grp) / len(grp)
            gh = max(max(g.bbox[3] - g.bbox[1] for g in grp), lh_pt)
            if abs(yc - gyc) <= gh * 0.45:
                grp.append(ln)
                placed = True
                break
        if not placed:
            rows.append([ln])
    for grp in rows:
        if len(grp) < 3:
            continue
        grp_sorted = sorted(grp, key=lambda l: l.bbox[0])
        if any(grp_sorted[i + 1].bbox[0] < grp_sorted[i].bbox[2] - 4.0 for i in range(len(grp_sorted) - 1)):
            continue
        fss = [l.font_size for l in grp_sorted]
        if min(fss) > 0 and (max(fss) / min(fss)) <= 1.35:
            row_med = round(statistics.median(fss), 2)
            for l in grp_sorted:
                l.font_size = row_med


def _has_signature_rule_below(rgb_arr: np.ndarray, px0: int, py0: int, px1: int, py1: int) -> bool:
    """Detect a horizontal printed signature rule directly beneath a handwritten signature."""
    img_h, img_w = rgb_arr.shape[:2]
    y_top = max(0, py1 - 2)
    y_bot = min(img_h, py1 + max(8, int((py1 - py0) * 0.45)))
    x_right = min(img_w, px1 + 40)
    if y_bot <= y_top or (x_right - px0) < 12:
        return False
    band = rgb_arr[y_top:y_bot, px0:x_right].astype(np.float32)
    bg_med, _ = _dominant_bg_color(band.reshape(-1, 3))
    d = np.sqrt(np.sum((band - bg_med) ** 2, axis=2))
    return bool(np.any(np.mean(d > 45.0, axis=1) >= 0.55))


def _is_handwritten_signature_line(
    text: str,
    score: float,
    h_true: float,
    page_med_sc: float,
    page_med_h: float,
    has_rule_below: bool,
    fg_rgb: tuple[int, int, int] = (0, 0, 0),
    dens: float = 0.0,
    page_med_dens: float = 0.0,
) -> bool:
    """Identify low-confidence cursive signatures, wispy tall signatures, or blue-ink marginal initials."""
    s = text.strip()
    if not s or len(s) > 32 or len(s.split()) > 5:
        return False
    # Blue-ink marginal handwritten initial/squiggle (e.g. "my" at 4-5x body height on a legal contract).
    r, g, b = fg_rgb
    is_blue_ink = (b - r >= 25) and (b >= 110) and (b - g >= 10)
    if is_blue_ink and len(s) <= 3 and s.isascii() and s.isalpha() and h_true >= page_med_h * 2.5:
        return True
    # Tall, wispy non-all-caps cursive signature (e.g. "Nordmann" / "Jane A Sample" on ID cards):
    # printed headings of similar height have dense thick strokes (dens >= 0.45), whereas
    # handwritten pen strokes are noticeably sparser than the page's printed text median.
    if (
        page_med_h > 0.0
        and page_med_dens > 0.0
        and s.isascii()
        and any(ch.islower() for ch in s)
        and len(s) <= 20
        and len(s.split()) <= 3
        and h_true >= page_med_h * 1.85
        and 0.0 < dens <= 0.30
        and dens <= page_med_dens * 0.75
    ):
        return True
    if page_med_sc < 0.85:
        return False
    if has_rule_below and score < 0.90 and (page_med_sc - score) >= 0.08 and h_true >= page_med_h * 1.35:
        return True
    if score >= 0.86 or (page_med_sc - score) < 0.14:
        return False
    return bool(h_true >= page_med_h * 1.30 or has_rule_below or (score < 0.76 and (page_med_sc - score) >= 0.18))


def _quad_line_height(quad: Any, sx: float, sy: float, fallback_vh: float) -> float:
    """Estimate true line height from rotated OCR quad edges (avoids tilted full-width AABB inflation)."""
    try:
        pts = [(float(pt[0]) * sx, float(pt[1]) * sy) for pt in quad]
        if len(pts) != 4:
            return fallback_vh
        e01 = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        e12 = math.hypot(pts[2][0] - pts[1][0], pts[2][1] - pts[1][1])
        e23 = math.hypot(pts[3][0] - pts[2][0], pts[3][1] - pts[2][1])
        e30 = math.hypot(pts[0][0] - pts[3][0], pts[0][1] - pts[3][1])
        h_est = 0.5 * (e12 + e30) if (e01 + e23) >= (e12 + e30) else 0.5 * (e01 + e23)
        if 2.0 < h_est < fallback_vh:
            return h_est
    except Exception:
        pass
    return fallback_vh


def _quad_rotation_deg(quad: Any, sx: float, sy: float) -> float:
    """Estimate clockwise visual rotation angle (degrees) for a tilted single-line OCR quad."""
    try:
        pts = [(float(pt[0]) * sx, float(pt[1]) * sy) for pt in quad]
        if len(pts) != 4:
            return 0.0
        dx = 0.5 * ((pts[1][0] - pts[0][0]) + (pts[2][0] - pts[3][0]))
        dy = 0.5 * ((pts[1][1] - pts[0][1]) + (pts[2][1] - pts[3][1]))
        if dx <= 2.0:
            return 0.0
        ang = math.degrees(math.atan2(dy, dx))
        return round(ang, 1) if 4.0 <= abs(ang) <= 45.0 else 0.0
    except Exception:
        return 0.0


def _detect_margin_vertical_ocr_blocks(
    rgb_arr: np.ndarray,
    eng: Any,
    existing_blocks: list[BlockIR],
    page_index: int,
    page_w: float,
    page_h: float,
    sx: float,
    sy: float,
    source_layer: str,
    include_bg: bool,
) -> list[BlockIR]:
    """Detect ±90° rotated margin labels along the narrow left/right page edges (e.g. form footers)."""
    img_h, img_w = rgb_arr.shape[:2]
    if page_w < 300.0 or img_w < 200 or img_h < 200:
        return []
    strip_w = max(24, int(img_w * 0.08))
    strips = [
        (0, strip_w, -90.0),          # left margin: typically bottom-to-top (-90° visual)
        (img_w - strip_w, img_w, 90.0),  # right margin: typically top-to-bottom (+90° visual)
    ]
    found: list[BlockIR] = []
    for sx0, sx1, rot_deg in strips:
        strip = rgb_arr[:, sx0:sx1]
        bg_med, _ = _dominant_bg_color(strip.reshape(-1, 3))
        d = np.sqrt(np.sum((strip.astype(np.float32) - bg_med) ** 2, axis=2))
        ink = (d > 42.0).astype(np.uint8)
        if int(np.sum(ink)) < 25:
            continue
        # Dilate vertically to connect characters of a rotated margin label into one vertical run.
        kern = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 15))
        merged = cv2.dilate(ink, kern, iterations=1)
        n_lbl, _, stats, _ = cv2.connectedComponentsWithStats(merged, connectivity=8)
        for lbl in range(1, n_lbl):
            cx, cy, cw, ch, _area = [int(v) for v in stats[lbl]]
            if ch < max(28, int(cw * 2.4)) or cw < 4 or cw > int(strip_w * 0.75) or ch > int(img_h * 0.45):
                continue
            gx0, gy0, gx1, gy1 = sx0 + cx, cy, sx0 + cx + cw, cy + ch
            cand_v = (gx0 * sx, gy0 * sy, gx1 * sx, gy1 * sy)
            overlapping_upright = [
                b for b in existing_blocks if _iou(cand_v, b.src_bbox) >= 0.15
            ]
            # Skip only if covered by a normal horizontal block; if covered by a tall narrow
            # strip (h >= w * 2.2), 0-deg OCR misread a 90-deg margin label — allow replacing it.
            if any(
                (b.src_bbox[3] - b.src_bbox[1]) < max(b.src_bbox[2] - b.src_bbox[0], 1.0) * 2.2
                for b in overlapping_upright
            ):
                continue
            pad = 20
            px0, py0 = max(0, gx0 - pad), max(0, gy0 - pad)
            px1, py1 = min(img_w, gx1 + pad), min(img_h, gy1 + pad)
            crop = rgb_arr[py0:py1, px0:px1]
            if crop.size == 0:
                continue
            rot_code = cv2.ROTATE_90_CLOCKWISE if rot_deg < 0 else cv2.ROTATE_90_COUNTERCLOCKWISE
            rot_crop = cv2.rotate(crop, rot_code)
            with _OCR_INFER_LOCK:
                res = eng(rot_crop)
            txts = list(getattr(res, "txts", None) or [])
            scores = list(getattr(res, "scores", None) or [])
            if not txts:
                continue
            best_i = max(range(len(txts)), key=lambda i: float(scores[i]) if i < len(scores) else 0.0)
            txt = _normalize_ocr_line_text(str(txts[best_i] or "").strip())
            sc = float(scores[best_i]) if best_i < len(scores) else 0.0
            if sc < 0.75 or len(txt) < 4 or not any(ch.isalpha() for ch in txt):
                continue
            # Refine tight vertical ink box inside the crop for crisp erase & placement.
            bx = [round(gx0 * sx, 2), round(gy0 * sy, 2), round(gx1 * sx, 2), round(gy1 * sy, 2)]
            fg_rgb, bg_rgb = _estimate_fg_bg_rgb(rgb_arr, gx0, gy0, gx1, gy1)
            thick_pt = max(5.0, (gx1 - gx0) * sx)
            fs = round(max(5.5, min(thick_pt * 0.90, 14.0)), 2)
            found.append(
                BlockIR(
                    id=f"p{page_index}_mrot{len(found) + 1}",
                    source_layer=source_layer,  # type: ignore[arg-type]
                    block_type="footer",
                    src_bbox=bx,
                    layout_bbox=list(bx),
                    ocr_line_bboxes=[list(bx)],
                    rotation=rot_deg,
                    raw_src_text=txt,
                    src_text=txt,
                    style=BlockStyle(
                        font_family="sans",
                        font_size=fs,
                        color_rgb=list(fg_rgb),
                        bg_color_rgb=list(bg_rgb) if include_bg else None,
                        align="left",
                        line_height=1.15,
                    ),
                )
            )
    return found


def _is_valid_ocr_line(
    text: str,
    score: float,
    bbox: tuple[float, float, float, float],
    page_w: float,
    page_h: float,
    is_full_page: bool = True,
) -> bool:
    """Reject low-confidence handwriting/noise, page-edge bleed artifacts, and shredded OCR hallucinations."""
    s = text.strip()
    if score < 0.62 or not s:
        return False
    if len(s) == 1 and score < 0.85 and (not s.isascii() or not s.isalnum()):
        return False
    x0, y0, x1, _ = bbox
    if is_full_page and page_w > 0 and page_h > 0:
        at_left_edge = x0 < page_w * 0.025 and x1 < page_w * 0.055
        at_right_edge = x1 > page_w * 0.975 and x0 > page_w * 0.945
        in_mid_band = page_h * 0.08 < y0 < page_h * 0.92
        compact = re.sub(r"\s+", "", s)
        if (at_left_edge or at_right_edge) and in_mid_band and len(compact) <= 4:
            return False

    cjk_cnt = sum(1 for c in s if "\u4e00" <= c <= "\u9fff")
    if cjk_cnt == 0:
        toks = s.split()
        if len(toks) >= 4:
            short_toks = sum(1 for t in toks if len(re.sub(r"[^A-Za-z0-9]", "", t)) <= 2)
            ratio = short_toks / len(toks)
            gaps = len(re.findall(r" {2,}", s))
            if score < 0.85 and (ratio >= 0.60 or (gaps >= 2 and ratio >= 0.45)):
                return False
            if gaps >= 2 and len(toks) >= 5 and ratio >= 0.60:
                return False
    return True


def _normalize_ocr_line_text(text: str) -> str:
    """Normalize dotted blank leaders and unmistakable English OCR '1'/'l' -> 'I' pronoun confusions."""
    s = re.sub(r"\s{2,}", " ", text.strip())
    s = re.sub(r"(?:(?<=^)|(?<=[\s(\[\"'“‘]))[1l]\s*/\s*We\b", "I/We", s)
    s = re.sub(r"(?:(?<=^)|(?<=[\s(\[\"'“‘]))1We\b", "I/We", s)
    s = re.sub(r"(?:(?<=^)|(?<=[\s(\[\"'“‘]))[1l](?=\s+(?:am|hereby|confirm|declare|understand|undertake)\b)", "I", s)
    s = re.sub(r",\s+,", ", ......,", s)
    s = re.sub(r"\b(in|is)%", r"\1 ______ %", s)
    return s


def _find_baseline_rule_run(
    gray: np.ndarray,
    px0: int,
    py0: int,
    px1: int,
    py1: int,
    from_right: bool = False,
) -> Optional[tuple[int, int, int]]:
    """Detect a horizontal fill-in-the-blank underline near a text line baseline without crossing prose/borders."""
    img_h, img_w = gray.shape[:2]
    px0 = max(0, px0)
    py0 = max(0, py0)
    px1 = min(img_w, px1)
    py1 = min(img_h, py1)
    pw, ph = px1 - px0, py1 - py0
    if pw < 14 or ph < 8:
        return None

    local_bg = float(np.percentile(gray[py0:py1, px0:px1], 80))
    upper_thresh = min(175.0, local_bg - 35.0)
    rule_thresh = min(185.0, local_bg - 38.0)

    py_split = py0 + max(1, int(ph * 0.52))
    if not from_right:
        upper = gray[py0:py_split, px0:px1] < upper_thresh
        if float(np.mean(upper)) >= 0.08 or float(np.max(np.mean(upper, axis=0))) >= 0.55:
            return None

    best: Optional[tuple[int, int, int, int]] = None  # (len, rs, re, ry)
    y_lo = py_split
    y_hi = min(img_h, py1 + 3)
    for ry in range(y_lo, y_hi):
        strip = np.min(gray[max(0, ry - 1) : min(img_h, ry + 2), px0:px1], axis=0) < rule_thresh
        runs: list[tuple[int, int]] = []
        cur_s: Optional[int] = None
        last_on = -10
        for idx, val in enumerate(strip):
            if val:
                if cur_s is None:
                    cur_s = idx
                last_on = idx
            elif cur_s is not None and (idx - last_on) > 2:
                runs.append((cur_s, last_on + 1))
                cur_s = None
        if cur_s is not None:
            runs.append((cur_s, last_on + 1))
        for rs, re_idx in runs:
            rlen = re_idx - rs
            if from_right:
                if re_idx < pw - 20 or rlen < 28:
                    continue
                upper_lo = min(py_split - 1, py0 + min(4, max(1, int(ph * 0.24))))
                upper_sub = gray[upper_lo:py_split, px0 + rs : px0 + re_idx] < upper_thresh
                if upper_sub.size > 0 and (float(np.mean(upper_sub)) >= 0.12 or float(np.max(np.mean(upper_sub, axis=0))) >= 0.60):
                    continue
            else:
                if rlen < max(14, int(pw * 0.60)):
                    continue
            lower_sub = gray[py_split : min(img_h, py1 + 2), px0 + rs : px0 + re_idx] < upper_thresh
            if lower_sub.size > 0 and float(np.mean(lower_sub)) >= 0.48:
                continue
            if best is None or rlen > best[0]:
                best = (rlen, rs, re_idx, ry)

    if best is None:
        return None
    return (px0 + best[1], px0 + best[2], best[3])


def _rule_continues_under_box(gray: np.ndarray, ry: int, bx0: int, bx1: int) -> bool:
    """True when a continuous horizontal rule runs directly beneath `[bx0, bx1]` (table border)."""
    bx0 = max(0, bx0)
    bx1 = min(gray.shape[1], bx1)
    if bx1 - bx0 < 6:
        return False
    strip = np.min(gray[max(0, ry - 1) : min(gray.shape[0], ry + 2), bx0:bx1], axis=0) < 185.0
    return float(np.mean(strip)) >= 0.65


def _build_external_rule_preserve_mask(
    orig_bgr: np.ndarray,
    boxes_px: list[tuple[int, int, int, int, bool]],
    sx: float,
    sy: float,
) -> np.ndarray:
    """Mask thin horizontal/vertical table rules that extend outside intersecting OCR boxes."""
    img_h, img_w = orig_bgr.shape[:2]
    preserve = np.zeros((img_h, img_w), dtype=np.uint8)
    if not boxes_px:
        return preserve
    gray = cv2.cvtColor(orig_bgr, cv2.COLOR_BGR2GRAY)
    lh = max(45, int(round(36.0 * sx)))
    lv = max(45, int(round(36.0 * sy)))

    bh_h = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 9)))
    th_h = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 9)))
    h_mask = cv2.bitwise_or(
        cv2.morphologyEx((bh_h >= 14).astype(np.uint8) * 255, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (lh, 1))),
        cv2.morphologyEx((th_h >= 14).astype(np.uint8) * 255, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (lh, 1))),
    )
    # Bridge 1..7px blackhat dropouts at '+' / 'T' table-grid intersections so narrow columns keep their rules.
    if np.any(h_mask):
        h_mask = cv2.morphologyEx(h_mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 1)))

    bh_v = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 1)))
    th_v = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 1)))
    v_mask = cv2.bitwise_or(
        cv2.morphologyEx((bh_v >= 14).astype(np.uint8) * 255, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, lv))),
        cv2.morphologyEx((th_v >= 14).astype(np.uint8) * 255, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, lv))),
    )
    if np.any(v_mask):
        v_mask = cv2.morphologyEx(v_mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 9)))

    if np.any(h_mask):
        num_h, labels_h, stats_h, _ = cv2.connectedComponentsWithStats(h_mask, connectivity=8)
        for cid in range(1, num_h):
            lx0 = int(stats_h[cid, cv2.CC_STAT_LEFT])
            lx1 = lx0 + int(stats_h[cid, cv2.CC_STAT_WIDTH])
            ly0 = int(stats_h[cid, cv2.CC_STAT_TOP])
            ly1 = ly0 + int(stats_h[cid, cv2.CC_STAT_HEIGHT])
            for x0, y0, x1, y1, _is_tbl in boxes_px:
                if not (lx0 < x0 - 6 or lx1 > x1 + 6):
                    continue
                ix0, iy0 = max(lx0, x0), max(ly0, y0)
                ix1, iy1 = min(lx1, x1), min(ly1, y1)
                if ix1 > ix0 and iy1 > iy0:
                    preserve[iy0:iy1, ix0:ix1][labels_h[iy0:iy1, ix0:ix1] == cid] = 255

    if np.any(v_mask):
        num_v, labels_v, stats_v, _ = cv2.connectedComponentsWithStats(v_mask, connectivity=8)
        for cid in range(1, num_v):
            lx0 = int(stats_v[cid, cv2.CC_STAT_LEFT])
            lx1 = lx0 + int(stats_v[cid, cv2.CC_STAT_WIDTH])
            ly0 = int(stats_v[cid, cv2.CC_STAT_TOP])
            ly1 = ly0 + int(stats_v[cid, cv2.CC_STAT_HEIGHT])
            for x0, y0, x1, y1, _is_tbl in boxes_px:
                if not (ly0 < y0 - 4 or ly1 > y1 + 4):
                    continue
                ix0, iy0 = max(lx0, x0), max(ly0, y0)
                ix1, iy1 = min(lx1, x1), min(ly1, y1)
                if ix1 > ix0 and iy1 > iy0:
                    preserve[iy0:iy1, ix0:ix1][labels_v[iy0:iy1, ix0:ix1] == cid] = 255

    return preserve


def _visual_char_weight(ch: str) -> float:
    if ch.isspace():
        return 0.55
    if ord(ch) > 0x2E7F:
        return 2.0
    return 1.0


def _split_text_at_ratios(text: str, ratios: list[float]) -> Optional[list[str]]:
    """Split an OCR line at horizontal visual-width ratios, snapping to natural word/date/script boundaries."""
    s = (text or "").strip()
    if not s or not ratios:
        return None
    weights = [_visual_char_weight(ch) for ch in s]
    total_w = sum(weights)
    if total_w <= 0:
        return None
    cum: list[float] = [0.0]
    for w in weights:
        cum.append(cum[-1] + w)

    cut_indices: list[int] = [0]
    prev_idx = 0
    for r in ratios:
        target_w = total_w * r
        best_i = min(range(prev_idx + 1, len(s)), key=lambda i: abs(cum[i] - target_w), default=-1)
        if best_i <= prev_idx or best_i >= len(s):
            return None
        # Snap within ±2 chars to a natural boundary: whitespace, date suffix ('日'), or script transition.
        lo = max(prev_idx + 1, best_i - 2)
        hi = min(len(s) - 1, best_i + 2)
        snapped = best_i
        best_score = -1.0
        for cand_i in range(lo, hi + 1):
            left_ch, right_ch = s[cand_i - 1], s[cand_i]
            bonus = 0.0
            if left_ch.isspace() or right_ch.isspace():
                bonus = 3.0
            elif left_ch == "日" and cand_i >= 6 and s[cand_i - 2].isdigit():
                bonus = 2.8
            elif (left_ch.isascii() != right_ch.isascii()) and not (left_ch.isdigit() and right_ch in "年月日"):
                bonus = 2.2
            elif left_ch in ".,:;)]】）" and not right_ch.isdigit():
                bonus = 1.6
            score = bonus - abs(cand_i - best_i) * 0.45
            if bonus > 0 and score > best_score:
                best_score = score
                snapped = cand_i
        cut_indices.append(snapped)
        prev_idx = snapped
    cut_indices.append(len(s))
    parts = [s[cut_indices[i] : cut_indices[i + 1]].strip() for i in range(len(cut_indices) - 1)]
    if any(not p for p in parts):
        return None
    return parts


def _split_ocr_cands_by_vertical_rules(
    cands: list[dict[str, Any]],
    rgb_arr: np.ndarray,
    eng: Any,
    sx: float,
    sy: float,
    page_w: float,
    page_h: float,
    max_fs: float,
) -> list[dict[str, Any]]:
    """Split OCR boxes that span across a long vertical table divider line (e.g. Date | Description)."""
    if not cands:
        return cands
    img_h, img_w = rgb_arr.shape[:2]
    min_rule_h = max(60, int(img_h * 0.12))
    gray = cv2.cvtColor(rgb_arr, cv2.COLOR_RGB2GRAY)
    rule_dark_thresh = min(150, int(float(np.percentile(gray, 80)) - 35.0))
    v_mask = cv2.morphologyEx(
        (gray < rule_dark_thresh).astype(np.uint8) * 255,
        cv2.MORPH_OPEN,
        cv2.getStructuringElement(cv2.MORPH_RECT, (1, min_rule_h)),
    )
    if not np.any(v_mask):
        return cands
    # Compute horizontal blackhat to confirm each candidate vertical run is a thin dark divider
    # flanked by lighter background (not a solid colored/dark banner such as an ID-card footer).
    bh_v = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 1)))
    n_v, _, stats_v, _ = cv2.connectedComponentsWithStats(v_mask, connectivity=8)
    v_rules: list[tuple[int, int, int]] = []  # (x_center, y0, y1)
    for cid in range(1, n_v):
        rx = int(stats_v[cid, cv2.CC_STAT_LEFT])
        rw = int(stats_v[cid, cv2.CC_STAT_WIDTH])
        ry = int(stats_v[cid, cv2.CC_STAT_TOP])
        rh = int(stats_v[cid, cv2.CC_STAT_HEIGHT])
        if rh >= min_rule_h and rw <= max(8, int(img_w * 0.015)):
            if float(np.mean(np.max(bh_v[ry : ry + rh, rx : rx + rw], axis=1) >= 24)) >= 0.45:
                v_rules.append((rx + rw // 2, ry, ry + rh))
    if not v_rules:
        return cands
    v_rules.sort()

    out: list[dict[str, Any]] = []
    for c in cands:
        px0, py0, px1, py1 = c["px"]
        cuts = [
            vx
            for vx, ry0, ry1 in v_rules
            if (px0 + 18) < vx < (px1 - 18) and ry0 <= py0 - 6 and ry1 >= py1 + 6
        ]
        if not cuts:
            out.append(c)
            continue
        uniq_cuts: list[int] = []
        for vx in cuts:
            if not uniq_cuts or vx - uniq_cuts[-1] >= 8:
                uniq_cuts.append(vx)
        span_px = max(float(px1 - px0), 1.0)
        ratios = [(vx - px0) / span_px for vx in uniq_cuts]
        parts = _split_text_at_ratios(c["clean"], ratios)
        if not parts or len(parts) != len(uniq_cuts) + 1:
            out.append(c)
            continue
        edges = [px0] + uniq_cuts + [px1]
        for seg_i, seg_txt in enumerate(parts):
            sx0 = edges[seg_i] + (2 if seg_i > 0 else 0)
            sx1 = edges[seg_i + 1] - (2 if seg_i + 1 < len(edges) - 1 else 0)
            if sx1 <= sx0 + 4:
                continue
            vx0, vy0, vx1, vy1 = sx0 * sx, py0 * sy, sx1 * sx, py1 * sy
            fg_rgb, bg_rgb = _estimate_fg_bg_rgb(rgb_arr, sx0, py0, sx1, py1)
            out.append(
                {
                    "clean": seg_txt,
                    "sc": c["sc"],
                    "px": (sx0, py0, sx1, py1),
                    "bbox": (vx0, vy0, vx1, vy1),
                    "h_true": c["h_true"],
                    "fs": c["fs"],
                    "fg": fg_rgb,
                    "bg": bg_rgb,
                    "dens": c.get("dens", 0.0),
                    "rot": 0.0,
                }
            )
    return out


def _merge_fill_blank_ocr_lines(
    cands: list[dict[str, Any]],
    rgb_arr: np.ndarray,
    sx: float,
    sy: float,
    page_w: float,
) -> list[dict[str, Any]]:
    """Bridge same-row OCR fragments separated by underline blanks and attach leading left-margin blanks."""
    if not cands:
        return cands
    gray = rgb_arr.mean(axis=2)
    img_h, img_w = gray.shape[:2]
    items = [dict(c) for c in cands]

    # Pass 0: Merge same-row wide-spaced single-CJK-char form label pairs (e.g. '国   籍' -> '国籍').
    def _is_single_cjk(s: str) -> bool:
        st = (s or "").strip()
        return len(st) == 1 and ("\u4e00" <= st <= "\u9fff")

    changed_lbl = True
    while changed_lbl:
        changed_lbl = False
        items.sort(key=lambda c: (round(c["bbox"][1], 1), c["bbox"][0]))
        for i in range(len(items)):
            a = items[i]
            if not _is_single_cjk(a["clean"]):
                continue
            ax0, ay0, ax1, ay1 = a["bbox"]
            ah = max(ay1 - ay0, 4.0)
            ayc = (ay0 + ay1) * 0.5
            best_j: Optional[int] = None
            best_gap = 1e9
            for j in range(len(items)):
                if j == i or not _is_single_cjk(items[j]["clean"]):
                    continue
                b = items[j]
                bx0, by0, bx1, by1 = b["bbox"]
                bh = max(by1 - by0, 4.0)
                if abs(ayc - (by0 + by1) * 0.5) > min(ah, bh) * 0.35:
                    continue
                if max(ah, bh) / max(min(ah, bh), 1.0) > 1.45:
                    continue
                fg_dist = math.sqrt(sum((float(x) - float(y)) ** 2 for x, y in zip(a["fg"], b["fg"])))
                if fg_dist > 60.0:
                    continue
                gap = bx0 - ax1
                if not (0.3 * min(ah, bh) <= gap <= 3.5 * max(ah, bh)):
                    continue
                if gap < best_gap:
                    best_gap = gap
                    best_j = j
            if best_j is None:
                continue
            b = items[best_j]
            bx0, by0, bx1, by1 = b["bbox"]
            has_mid = any(
                k not in (i, best_j)
                and min(ay1, items[k]["bbox"][3]) - max(ay0, items[k]["bbox"][1]) >= 0.35 * min(ah, items[k]["bbox"][3] - items[k]["bbox"][1])
                and items[k]["bbox"][0] >= ax1 - 2.0
                and items[k]["bbox"][2] <= bx0 + 2.0
                for k in range(len(items))
            )
            if has_mid:
                continue
            apx, bpx = a["px"], b["px"]
            a["clean"] = f"{a['clean'].strip()}{b['clean'].strip()}"
            a["bbox"] = (min(ax0, bx0), min(ay0, by0), max(ax1, bx1), max(ay1, by1))
            a["px"] = (min(apx[0], bpx[0]), min(apx[1], bpx[1]), max(apx[2], bpx[2]), max(apx[3], bpx[3]))
            a["sc"] = min(a["sc"], b["sc"])
            a["h_true"] = max(a["h_true"], b["h_true"])
            items.pop(best_j)
            changed_lbl = True
            break

    # Pass 1: Bridge same-row fragments separated by a baseline underline rule
    changed = True
    while changed:
        changed = False
        items.sort(key=lambda c: (round(c["bbox"][1], 1), c["bbox"][0]))
        for i in range(len(items)):
            a = items[i]
            ax0, ay0, ax1, ay1 = a["bbox"]
            ah = max(ay1 - ay0, 4.0)
            best_j: Optional[int] = None
            best_gap = 1e9
            for j in range(len(items)):
                if j == i:
                    continue
                b = items[j]
                bx0, by0, bx1, by1 = b["bbox"]
                bh = max(by1 - by0, 4.0)
                y_ov = min(ay1, by1) - max(ay0, by0)
                if y_ov < 0.55 * min(ah, bh):
                    continue
                if abs(a["fs"] - b["fs"]) > max(2.2, 0.24 * max(a["fs"], b["fs"])):
                    continue
                fg_dist = math.sqrt(sum((float(x) - float(y)) ** 2 for x, y in zip(a["fg"], b["fg"])))
                if fg_dist > 75.0:
                    continue
                if re.match(r"^\d+[a-z]?\.\s", (b["clean"] or "").strip()):
                    continue
                gap = bx0 - ax1
                if not (-4.0 <= gap <= page_w * 0.35):
                    continue
                if gap < best_gap:
                    best_gap = gap
                    best_j = j
            if best_j is None:
                continue
            b = items[best_j]
            bx0, by0, bx1, by1 = b["bbox"]
            # Ensure no third box sits horizontally between a and b on the same row
            has_between = any(
                k not in (i, best_j)
                and min(ay1, items[k]["bbox"][3]) - max(ay0, items[k]["bbox"][1]) >= 0.4 * min(ah, items[k]["bbox"][3] - items[k]["bbox"][1])
                and items[k]["bbox"][0] >= ax1 - 2.0
                and items[k]["bbox"][2] <= bx0 + 2.0
                for k in range(len(items))
            )
            if has_between:
                continue
            if best_gap >= 8.0:
                gx0, gx1 = int((ax1 + 0.5) / sx), int((bx0 - 0.5) / sx)
            elif b["clean"].lstrip().startswith("%"):
                gx0, gx1 = int(max(ax0 + 4.0, ax1 - 16.0) / sx), int(min(bx1 - 2.0, bx0 + 8.0) / sx)
            else:
                continue
            py0, py1 = int(min(ay0, by0) / sy), int(max(ay1, by1) / sy)
            hit = _find_baseline_rule_run(gray, gx0, py0, gx1, py1, from_right=False)
            if hit is None:
                continue
            _rx0, _rx1, ry = hit
            if _rule_continues_under_box(gray, ry, a["px"][0], a["px"][2]) or _rule_continues_under_box(
                gray, ry, b["px"][0], b["px"][2]
            ):
                continue
            ny1 = max(ay1, by1, (ry + 3) * sy)
            apx, bpx = a["px"], b["px"]
            a["clean"] = f"{a['clean']} ______ {b['clean']}"
            a["bbox"] = (min(ax0, bx0), min(ay0, by0), max(ax1, bx1), ny1)
            a["px"] = (min(apx[0], bpx[0]), min(apx[1], bpx[1]), max(apx[2], bpx[2]), max(apx[3], bpx[3], min(img_h, ry + 3)))
            a["sc"] = min(a["sc"], b["sc"])
            a["h_true"] = max(a["h_true"], b["h_true"])
            items.pop(best_j)
            changed = True
            break

    # Pass 2: Attach leading left-margin fill-in blank to indented wrapped lines
    for i, c in enumerate(items):
        cx0, cy0, cx1, cy1 = c["bbox"]
        ch = max(cy1 - cy0, 4.0)
        left_peers = [
            n for k, n in enumerate(items)
            if k != i
            and abs(n["bbox"][1] - cy0) <= 2.4 * max(ch, n["bbox"][3] - n["bbox"][1])
            and n["bbox"][0] < cx0 - 18.0
            and n["bbox"][2] > cx0
        ]
        if not left_peers:
            continue
        search_x0 = max(0.0, min(n["bbox"][0] for n in left_peers) - 2.0)
        has_left_same_row = any(
            k != i
            and min(cy1, o["bbox"][3]) - max(cy0, o["bbox"][1]) >= 0.4 * min(ch, o["bbox"][3] - o["bbox"][1])
            and o["bbox"][0] < cx0 - 2.0
            and o["bbox"][2] > search_x0 + 4.0
            for k, o in enumerate(items)
        )
        if has_left_same_row:
            continue
        hit = _find_baseline_rule_run(gray, int(search_x0 / sx), int(cy0 / sy), int((cx0 + 2.0) / sx), int(cy1 / sy), from_right=True)
        if hit is None:
            continue
        rx0, _rx1, ry = hit
        if _rule_continues_under_box(gray, ry, c["px"][0], c["px"][2]):
            continue
        vx0_new = max(search_x0, (rx0 - 2) * sx)
        vy1_new = max(cy1, (ry + 3) * sy)
        c["bbox"] = (min(cx0, vx0_new), cy0, cx1, vy1_new)
        c["px"] = (min(c["px"][0], max(0, rx0 - 2)), c["px"][1], c["px"][2], max(c["px"][3], min(img_h, ry + 3)))
        if not c["clean"].lstrip().startswith("___"):
            c["clean"] = f"______ {c['clean']}"
    return items


def extract_ocr_blocks_from_pil(
    pil_img: Image.Image,
    page_index: int,
    page_w: float,
    page_h: float,
    source_layer: str = "ocr_image",
    visual_regions: Optional[list[Any]] = None,
    include_bg: bool = False,
    is_full_page: bool = True,
) -> list[BlockIR]:
    """Run RapidOCR on page RGB image and cluster lines via Pass 3 XY-Cut layout engine."""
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

    from fidelpdf.passes.pass3_layout import _TextLine, cluster_lines_into_blocks

    cands: list[dict[str, Any]] = []
    max_fs = round(max(72.0, float(page_h) * 0.16), 2)
    for i, (quad, txt) in enumerate(zip(boxes, txts)):
        sc = float(scores[i]) if scores is not None and i < len(scores) else 1.0
        clean = str(txt or "").strip()
        if not clean:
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
        if not _is_valid_ocr_line(clean, sc, (vx0, vy0, vx1, vy1), page_w, page_h, is_full_page=is_full_page):
            continue
        h_true = _quad_line_height(quad, sx, sy, vh)
        h_cal = _estimate_ink_height_pt(rgb_arr, px0, py0, px1, py1, sy, h_true)
        has_cjk_or_kana = any(
            ("\u3040" <= ch <= "\u30ff") or ("\u3400" <= ch <= "\u9fff") or ("\uac00" <= ch <= "\ud7af")
            for ch in clean
        )
        fs_raw = h_cal * 0.76 if has_cjk_or_kana else min(h_true * 0.80, h_cal * 0.92)
        fs = round(max(6.0, min(fs_raw, max_fs)), 2)
        fg_rgb, bg_rgb = _estimate_fg_bg_rgb(rgb_arr, px0, py0, px1, py1)
        dens = _estimate_ink_density(rgb_arr, px0, py0, px1, py1, fg_rgb=fg_rgb, bg_rgb=bg_rgb) if is_full_page else 0.0
        rot_deg = _quad_rotation_deg(quad, sx, sy) if is_full_page else 0.0
        cands.append(
            {
                "clean": _normalize_ocr_line_text(clean),
                "sc": sc,
                "px": (px0, py0, px1, py1),
                "bbox": (vx0, vy0, vx1, vy1),
                "h_true": h_true,
                "fs": fs,
                "fg": fg_rgb,
                "bg": bg_rgb,
                "dens": dens,
                "rot": rot_deg,
            }
        )

    if not cands:
        return []

    if is_full_page:
        cands = _split_ocr_cands_by_vertical_rules(cands, rgb_arr, eng, sx, sy, page_w, page_h, max_fs)

    page_med_sc = statistics.median(c["sc"] for c in cands)
    page_med_h = statistics.median(c["h_true"] for c in cands)
    page_med_dens = statistics.median(float(c.get("dens", 0.0)) for c in cands)
    page_med_contr = statistics.median(
        float(math.sqrt(sum((float(a) - float(b)) ** 2 for a, b in zip(c["fg"], c["bg"]))))
        for c in cands
    )
    ocr_lines: list[_TextLine] = []
    bg_map: dict[int, tuple[int, int, int]] = {}
    locked_sigs: list[dict[str, Any]] = []
    non_sig_cands: list[dict[str, Any]] = []
    for c in cands:
        if is_full_page and (
            _is_red_seal_box(rgb_arr, *c["px"], c["fg"], c["clean"])
            or _is_giant_decorative_emblem(c["clean"], c["bbox"])
        ):
            locked_sigs.append(c)
            continue
        # Faint low-contrast decorative security microtext (e.g. EU driver's license 24-language
        # pink background strip) and pale paper watermarks (e.g. beige "PODERJU"/"SUPREMA" on
        # white paper) on a high-contrast page must stay locked untouched.
        if is_full_page and len(cands) >= 6 and _is_faint_watermark_line(
            c["fg"], c["bg"], page_med_contr, float(c.get("dens", 0.0))
        ):
            locked_sigs.append(c)
            continue
        if is_full_page and len(cands) >= 6:
            has_rule = _has_signature_rule_below(rgb_arr, *c["px"])
            if _is_handwritten_signature_line(
                c["clean"],
                c["sc"],
                c["h_true"],
                page_med_sc,
                page_med_h,
                has_rule,
                fg_rgb=c["fg"],
                dens=float(c.get("dens", 0.0)),
                page_med_dens=page_med_dens,
            ):
                locked_sigs.append(c)
                continue
        non_sig_cands.append(c)

    non_sig_cands = _merge_fill_blank_ocr_lines(non_sig_cands, rgb_arr, sx, sy, page_w)
    bold_dens_thresh = _compute_ocr_bold_threshold(non_sig_cands) if is_full_page else 1.0
    for c in non_sig_cands:
        fg_luma = sum(c["fg"]) / 3.0
        bg_luma = sum(c["bg"]) / 3.0
        is_light_on_dark = fg_luma > 200.0 and bg_luma < 150.0
        is_bold_line = bool(
            is_full_page
            and float(c.get("dens", 0.0)) >= bold_dens_thresh
            and (fg_luma < 100.0 or is_light_on_dark)
            and len(c["clean"]) >= 3
        )
        ln = _TextLine(
            chars=[],
            text=c["clean"],
            bbox=c["bbox"],
            baseline_y=c["bbox"][1] + c["h_true"] * 0.80,
            font_size=c["fs"],
            font_name="",
            font_family="sans",
            is_bold=is_bold_line,
            is_italic=False,
            fill_rgb=c["fg"],
            fill_cmyk=None,
            rotation=float(c.get("rot", 0.0)),
        )
        bg_map[id(ln)] = c["bg"]
        ocr_lines.append(ln)

    blocks: list[BlockIR] = []
    median_fs = round(max(6.0, min(page_med_h * 0.76, max_fs)), 2)
    if ocr_lines:
        _harmonize_ocr_font_sizes(ocr_lines)
        median_fs = statistics.median(ln.font_size for ln in ocr_lines)
        blocks = cluster_lines_into_blocks(
            ocr_lines,
            page_index,
            page_w,
            page_h,
            visual_regions=visual_regions,
            source_layer=source_layer,
            include_bg=include_bg,
            bg_map=bg_map,
            fs_tol=max(median_fs * 0.25, 2.5),
            color_tol=70.0,
        )

    if locked_sigs:
        for c in locked_sigs:
            bx = [round(v, 2) for v in c["bbox"]]
            blocks.append(
                BlockIR(
                    id=f"p{page_index}_sig{len(blocks) + 1}",
                    source_layer=source_layer,  # type: ignore[arg-type]
                    block_type="caption",
                    src_bbox=bx,
                    layout_bbox=list(bx),
                    ocr_line_bboxes=[list(bx)],
                    raw_src_text=c["clean"],
                    src_text=c["clean"],
                    style=BlockStyle(
                        font_family="sans",
                        font_size=c["fs"],
                        color_rgb=list(c["fg"]),
                        align="left",
                        line_height=1.2,
                    ),
                    base_locked=True,
                    locked=True,
                )
            )
        # 整页 OCR 内部也可能因重叠图片框重复识别同一片文字，这里按「同位置 + 同文本」自去重。
        blocks = _drop_ocr_blocks_already_covered(blocks, [])
        blocks = sort_blocks_xy_order(blocks, median_fs)
        for idx, b in enumerate(blocks):
            b.id = f"p{page_index}_b{idx + 1}"
            b.reading_order = idx + 1
    if is_full_page:
        margin_blocks = _detect_margin_vertical_ocr_blocks(
            rgb_arr, eng, blocks, page_index, page_w, page_h, sx, sy, source_layer, include_bg
        )
        if margin_blocks:
            # Drop any tall narrow 0-deg OCR garble replaced by a true ±90° margin label.
            blocks = [
                b
                for b in blocks
                if not any(_iou(mb.src_bbox, b.src_bbox) >= 0.15 for mb in margin_blocks)
            ]
            blocks.extend(margin_blocks)
            for idx, b in enumerate(blocks):
                b.id = f"p{page_index}_b{idx + 1}"
                b.reading_order = idx + 1
    return blocks


def _iou(a: list[float] | tuple[float, ...], b: list[float] | tuple[float, ...]) -> float:
    ix0, iy0 = max(float(a[0]), float(b[0])), max(float(a[1]), float(b[1]))
    ix1, iy1 = min(float(a[2]), float(b[2])), min(float(a[3]), float(b[3]))
    iw, ih = ix1 - ix0, iy1 - iy0
    if iw <= 0.0 or ih <= 0.0:
        return 0.0
    inter = iw * ih
    area_a = max((float(a[2]) - float(a[0])) * (float(a[3]) - float(a[1])), 1e-6)
    area_b = max((float(b[2]) - float(b[0])) * (float(b[3]) - float(b[1])), 1e-6)
    return inter / min(area_a, area_b)


def _drop_ocr_blocks_already_covered(
    ocr_blocks: list[BlockIR], existing_blocks: list[BlockIR], *, iou_threshold: float = 0.6
) -> list[BlockIR]:
    """Drop OCR blocks that already exist as readable vector text.

    `native_mixed` pages routinely carry a raster (stamp / scan strip) whose text is *also*
    present in the vector layer. OCR then produces a second block on top of the first, the
    overlay paints the same glyphs twice, and every such region shows up as rendered-glyph
    collisions (observed: 4 duplicated blocks per page on
    `sgs_sds_cr_target_en_de_dual_side.pdf`, 12,103 collisions corpus-wide).

    A vector block that already has text and covers the same area wins: OCR is only a
    fallback for text the vector layer cannot provide.
    """
    if not ocr_blocks:
        return ocr_blocks
    # 同一张图被 OCR 两次、或两个重叠图片框覆盖同一片文字时，OCR 自己就会产出重复块
    # （实测 4 对/页），所以 kept 也要参与比较。
    reference = [ex for ex in existing_blocks if not ex.locked and (ex.src_text or "").strip()]
    keep: list[BlockIR] = []
    for blk in ocr_blocks:
        duplicate = any(
            _iou(blk.src_bbox, ex.src_bbox) >= iou_threshold for ex in reference
        )
        if duplicate:
            continue
        keep.append(blk)
        reference.append(blk)
    return keep


def erase_red_seal_from_raster(pil_img: Image.Image, overlay_png_path: Path | str) -> Image.Image:
    """Erase the extracted chop pixels from the inpainted base so the re-stamped seal is the only copy."""
    target = Path(overlay_png_path)
    if not target.is_file():
        return pil_img
    try:
        with Image.open(target) as overlay:
            alpha = overlay.convert("RGBA").getchannel("A")
            rgb_img = pil_img.convert("RGB")
            if alpha.size != rgb_img.size:
                alpha = alpha.resize(rgb_img.size, Image.LANCZOS)
            mask = np.where(np.asarray(alpha) > 32, 255, 0).astype(np.uint8)
    except Exception:
        return pil_img
    if not mask.any():
        return pil_img
    mask = cv2.dilate(mask, np.ones((5, 5), np.uint8), iterations=1)
    arr = np.asarray(rgb_img)
    bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
    restored = cv2.inpaint(bgr, mask, 4, cv2.INPAINT_TELEA)
    return Image.fromarray(cv2.cvtColor(restored, cv2.COLOR_BGR2RGB))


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

    boxes_px: list[tuple[int, int, int, int, bool]] = []
    non_red_boxes_px: list[tuple[int, int, int, int]] = []
    locked_boxes_px: list[tuple[int, int, int, int]] = []
    for blk in blocks:
        is_locked = blk.base_locked if use_base_locked else blk.locked
        if is_locked:
            for lb in blk.ocr_line_bboxes or [blk.src_bbox]:
                lx0 = max(0, int(lb[0] * sx))
                ly0 = max(0, int(lb[1] * sy))
                lx1 = min(img_w, int(round(lb[2] * sx)))
                ly1 = min(img_h, int(round(lb[3] * sy)))
                if lx1 > lx0 and ly1 > ly0:
                    locked_boxes_px.append((lx0, ly0, lx1, ly1))
            continue
        is_tbl = blk.block_type == "table_cell"
        rgb_b = blk.style.color_rgb or [0, 0, 0]
        is_red_blk = len(rgb_b) >= 3 and rgb_b[0] >= 145 and (rgb_b[0] - max(rgb_b[1], rgb_b[2])) >= 45
        for lb in blk.ocr_line_bboxes or [blk.src_bbox]:
            x0 = max(0, int(lb[0] * sx))
            y0 = max(0, int(lb[1] * sy))
            x1 = min(img_w, int(round(lb[2] * sx)))
            y1 = min(img_h, int(round(lb[3] * sy)))
            if x1 > x0 and y1 > y0:
                boxes_px.append((x0, y0, x1, y1, is_tbl))
                if not is_red_blk:
                    non_red_boxes_px.append((x0, y0, x1, y1))

    if not boxes_px:
        return rgb_img

    bgr = cv2.cvtColor(rgb_arr, cv2.COLOR_RGB2BGR)
    orig_bgr = bgr.copy()
    rule_preserve = _build_external_rule_preserve_mask(orig_bgr, boxes_px, sx, sy)
    tex_mask = np.zeros((img_h, img_w), dtype=np.uint8)
    for x0, y0, x1, y1, is_tbl in boxes_px:
        patch = orig_bgr[y0:y1, x0:x1].astype(np.float32)
        ph, pw = patch.shape[:2]
        py = 2 if ph >= 12 else (1 if ph >= 6 else 0)
        px = 2 if pw >= 12 else (1 if pw >= 6 else 0)
        core = patch[py : ph - py, px : pw - px].reshape(-1, 3)
        if core.size == 0:
            core = patch.reshape(-1, 3)
        bg_med, bg_frac = _dominant_bg_color(core)
        d = np.sqrt(np.sum((patch - bg_med) ** 2, axis=2))

        ty0, ty1, tx0, tx1 = 0, ph, 0, pw
        for _ in range(3):
            if (ty1 - ty0) > 6 and float(np.mean(d[ty0, tx0:tx1] > 45.0)) >= 0.65:
                ty0 += 1
            else:
                break
        has_vert_frame = (
            (ph >= 12 and float(np.mean(d[:, 0:3] > 45.0)) >= 0.65)
            or (ph >= 12 and float(np.mean(d[:, max(0, pw - 3) : pw] > 45.0)) >= 0.65)
        )
        for _ in range(3):
            if (ty1 - ty0) <= 6 or float(np.mean(d[ty1 - 1, tx0:tx1] > 45.0)) < 0.65:
                break
            y_abs = y0 + ty1 - 1
            ext_left = (
                x0 >= 6
                and float(np.mean(np.sqrt(np.sum((orig_bgr[y_abs, x0 - 6 : x0].astype(np.float32) - bg_med) ** 2, axis=1)) > 45.0)) > 0.50
            )
            ext_right = (
                x1 + 6 <= img_w
                and float(np.mean(np.sqrt(np.sum((orig_bgr[y_abs, x1 : x1 + 6].astype(np.float32) - bg_med) ** 2, axis=1)) > 45.0)) > 0.50
            )
            if is_tbl or ty0 > 0 or has_vert_frame or ext_left or ext_right:
                ty1 -= 1
            else:
                break
        for _ in range(3):
            if (tx1 - tx0) > 6 and float(np.mean(d[ty0:ty1, tx0] > 45.0)) >= 0.65:
                tx0 += 1
            else:
                break
        for _ in range(3):
            if (tx1 - tx0) > 6 and float(np.mean(d[ty0:ty1, tx1 - 1] > 45.0)) >= 0.65:
                tx1 -= 1
            else:
                break

        sub = patch[ty0:ty1, tx0:tx1]
        if sub.size > 0:
            bg_med, bg_frac = _dominant_bg_color(sub.reshape(-1, 3))
        sub_d = np.sqrt(np.sum((sub - bg_med) ** 2, axis=2)) if sub.size > 0 else d[ty0:ty1, tx0:tx1]
        ry0, ry1, rx0, rx1 = y0 + ty0, y0 + ty1, x0 + tx0, x0 + tx1
        # Sample a 3px outer border ring around the box before branching so thick bold text on a
        # solid colored banner (e.g. white 'SEGURIDAD' on blue with bg_frac<0.30, ring_frac≈1.0)
        # still resolves the true solid banner background cleanly.
        ring_med, ring_frac = bg_med, 0.0
        ring_px: Optional[np.ndarray] = None
        if sub.size > 0:
            oy0, oy1 = max(0, ry0 - 3), min(img_h, ry1 + 3)
            ox0, ox1 = max(0, rx0 - 3), min(img_w, rx1 + 3)
            ring_parts: list[np.ndarray] = []
            if oy0 < ry0:
                ring_parts.append(orig_bgr[oy0:ry0, ox0:ox1].reshape(-1, 3))
            if ry1 < oy1:
                ring_parts.append(orig_bgr[ry1:oy1, ox0:ox1].reshape(-1, 3))
            if ox0 < rx0:
                ring_parts.append(orig_bgr[ry0:ry1, ox0:rx0].reshape(-1, 3))
            if rx1 < ox1:
                ring_parts.append(orig_bgr[ry0:ry1, rx1:ox1].reshape(-1, 3))
            if ring_parts:
                ring_px = np.concatenate(ring_parts, axis=0).astype(np.float32)
                ring_med, ring_frac = _dominant_bg_color(ring_px)
        if (bg_frac >= 0.30 or ring_frac >= 0.70) and sub.size > 0:
            bg_ref = bg_med
            bg_is_flat = False
            ring_pat = 0.0
            if ring_px is not None:
                if (ring_frac >= 0.55 and float(np.linalg.norm(ring_med - bg_med)) <= 26.0) or ring_frac >= 0.70:
                    bg_ref = ring_med
                ring_d = np.sqrt(np.sum((ring_px - bg_ref) ** 2, axis=1))
                # Measure background security-pattern variance excluding neighboring dark text ink (>110)
                # so tightly stacked fields on guilloché cards still detect the cyan/pink pattern.
                non_ink_ring = ring_d[ring_d <= 110.0]
                if non_ink_ring.size >= 16:
                    ring_pat = float(np.percentile(non_ink_ring, 85))
            sub_d = np.sqrt(np.sum((sub - bg_ref) ** 2, axis=2))
            sub_rule = rule_preserve[ry0:ry1, rx0:rx1] > 0
            bg_sel = (sub_d <= 16.0) & (~sub_rule)
            bg_px = sub[bg_sel]
            has_guilloche = 14.0 < ring_pat <= 100.0
            if not has_guilloche and bg_px.size >= 12:
                bg_std = float(np.mean(np.std(bg_px, axis=0)))
                if bg_std <= 1.5:
                    bg_is_flat = True
                elif is_tbl and float(np.mean(bg_ref)) >= 235.0:
                    bg_mad = float(np.mean(np.median(np.abs(bg_px - np.median(bg_px, axis=0)), axis=0)))
                    bg_p90_p10 = float(np.mean(np.percentile(bg_px, 90, axis=0) - np.percentile(bg_px, 10, axis=0)))
                    if bg_mad <= 2.0 and bg_p90_p10 <= 6.0:
                        bg_is_flat = True
                elif ring_frac >= 0.90 and ring_pat <= 12.0 and (float(np.max(bg_ref)) - float(np.min(bg_ref))) >= 40.0:
                    # Saturated solid-color banner (e.g. blue ID-card footer) with JPEG compression noise:
                    # flat-fill with the verified outer ring color so thick bold white text leaves zero ghosting.
                    bg_is_flat = True
            sub_h, sub_w = sub.shape[:2]
            p95_d = float(np.percentile(sub_d, 95)) if sub_d.size else 0.0
            stroke_thresh = (
                max(16.0, min(ring_pat + 16.0, p95_d * 0.45))
                if (has_guilloche and p95_d > ring_pat + 25.0)
                else 16.0
            )
            stroke = ((sub_d > stroke_thresh) & (~sub_rule)).astype(np.uint8) * 255
            k = 3 if has_guilloche else max(3, min(7, (int(round(min(sub_h, sub_w) * 0.06)) | 1)))
            stroke = cv2.dilate(stroke, np.ones((k, k), np.uint8), iterations=1)
            stroke_cov = float(np.mean(stroke > 0))
            if has_guilloche and stroke_cov >= 0.78:
                hi_thresh = max(stroke_thresh, float(np.percentile(sub_d, 72)))
                stroke = ((sub_d > hi_thresh) & (~sub_rule)).astype(np.uint8) * 255
                stroke = cv2.dilate(stroke, np.ones((3, 3), np.uint8), iterations=1)
                stroke_cov = float(np.mean(stroke > 0))
            if not bg_is_flat and (stroke_cov < 0.78 or has_guilloche):
                if np.any(stroke):
                    pad = 6
                    cy0, cy1 = max(0, ry0 - pad), min(img_h, ry1 + pad)
                    cx0, cx1 = max(0, rx0 - pad), min(img_w, rx1 + pad)
                    crop_mask = np.zeros((cy1 - cy0, cx1 - cx0), dtype=np.uint8)
                    crop_mask[ry0 - cy0 : ry1 - cy0, rx0 - cx0 : rx1 - cx0] = stroke
                    crop_in = bgr[cy0:cy1, cx0:cx1].copy()
                    # Neutralize dark table rules before TELEA so rule ink cannot bleed into cell interiors.
                    crop_rule = rule_preserve[cy0:cy1, cx0:cx1] > 0
                    if np.any(crop_rule):
                        crop_in[crop_rule] = np.clip(np.round(bg_ref), 0, 255).astype(np.uint8)
                    crop_out = cv2.inpaint(crop_in, crop_mask, 3, cv2.INPAINT_TELEA)
                    sel = stroke > 0
                    bgr[ry0:ry1, rx0:rx1][sel] = crop_out[ry0 - cy0 : ry1 - cy0, rx0 - cx0 : rx1 - cx0][sel]
            else:
                bgr[ry0:ry1, rx0:rx1] = np.clip(np.round(bg_ref), 0, 255).astype(np.uint8)
        else:
            d_flat = sub_d.reshape(-1)
            stroke = (sub_d > max(28.0, float(np.percentile(d_flat, 72)))).astype(np.uint8) * 255
            stroke = cv2.dilate(stroke, np.ones((3, 3), np.uint8), iterations=1)
            tex_mask[ry0:ry1, rx0:rx1] = np.maximum(
                tex_mask[ry0:ry1, rx0:rx1],
                stroke,
            )

    if np.any(tex_mask):
        # W5-2: complex-texture blocks prefer the optional LaMa ONNX model when one is configured;
        # any missing model or inference failure silently degrades to the classic TELEA path.
        used_lama = False
        try:
            from fidelpdf.vision.lama_inpainter import lama_available, lama_inpaint_bgr

            if lama_available():
                bgr = lama_inpaint_bgr(bgr, tex_mask)
                used_lama = True
        except Exception:
            used_lama = False
        if not used_lama:
            bgr = cv2.inpaint(bgr, tex_mask, 3, cv2.INPAINT_TELEA)

    if np.any(rule_preserve):
        bgr[rule_preserve > 0] = orig_bgr[rule_preserve > 0]

    # Protect saturated red stamp/seal strokes overlapping non-red text blocks from being erased.
    for rx0, ry0, rx1, ry1 in non_red_boxes_px:
        op = orig_bgr[ry0:ry1, rx0:rx1].astype(np.float32)
        if op.size == 0:
            continue
        # BGR channel order: index 2 is R, 1 is G, 0 is B
        r_c, g_c, b_c = op[:, :, 2], op[:, :, 1], op[:, :, 0]
        red_m = (r_c >= 135.0) & ((r_c - np.maximum(g_c, b_c)) >= 35.0)
        if int(np.sum(red_m)) >= 6:
            rm_dil = cv2.dilate(red_m.astype(np.uint8) * 255, np.ones((3, 3), np.uint8), iterations=1) > 0
            bgr[ry0:ry1, rx0:rx1][rm_dil] = orig_bgr[ry0:ry1, rx0:rx1][rm_dil]

    # Protect locked (preserved-original) text strokes from overlapping unlocked erase boxes.
    for lx0, ly0, lx1, ly1 in locked_boxes_px:
        if not any(min(lx1, x1) > max(lx0, x0) and min(ly1, y1) > max(ly0, y0) for x0, y0, x1, y1, _ in boxes_px):
            continue
        lpatch = orig_bgr[ly0:ly1, lx0:lx1].astype(np.float32)
        if lpatch.size == 0:
            continue
        lbg, _ = _dominant_bg_color(lpatch.reshape(-1, 3))
        ld = np.sqrt(np.sum((lpatch - lbg) ** 2, axis=2))
        lmask = cv2.dilate((ld > 22.0).astype(np.uint8) * 255, np.ones((3, 3), np.uint8), iterations=1)
        sel = lmask > 0
        bgr[ly0:ly1, lx0:lx1][sel] = orig_bgr[ly0:ly1, lx0:lx1][sel]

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


_NON_LATIN_EMBED_RE = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af"
    r"\u0400-\u04ff\u0600-\u06ff\u0590-\u05ff\u0e00-\u0e7f\u0900-\u097f]"
)


def _filter_embedded_ocr_cands(cands: list[BlockIR], allow_short_titles: bool) -> list[BlockIR]:
    kept: list[BlockIR] = []
    for blk in cands:
        if blk.locked:
            continue
        txt = blk.src_text.strip()
        cjk_cnt = sum(1 for c in txt if "\u4e00" <= c <= "\u9fff")
        if allow_short_titles:
            alpha_cnt = sum(1 for c in txt if c.isalpha())
            is_prose = (
                (len(txt) >= 32 and len(txt.split()) >= 5)
                or len(_NON_LATIN_EMBED_RE.findall(txt)) >= 2
                or (len(txt) >= 8 and len(txt.split()) >= 2)
                or (alpha_cnt >= 4 and len(txt) >= 4)
            )
        else:
            is_prose = (len(txt) >= 32 and len(txt.split()) >= 5) or cjk_cnt >= 14
        if is_prose:
            kept.append(blk)
    return kept


def _orient_horiz_char_score(blks: list[BlockIR]) -> int:
    score = 0
    for b in blks:
        bw = b.src_bbox[2] - b.src_bbox[0]
        bh = b.src_bbox[3] - b.src_bbox[1]
        if bw >= bh * 0.9:
            score += sum(1 for c in b.src_text if c.isalnum() or ("\u4e00" <= c <= "\u9fff"))
    return score


def _map_rotated_crop_bbox(
    bbox: list[float],
    rot_deg: float,
    cw: float,
    ch: float,
    ox: float,
    oy: float,
    ix0: float,
    iy0: float,
    ix1: float,
    iy1: float,
) -> list[float]:
    rx0, ry0, rx1, ry1 = bbox[0], bbox[1], bbox[2], bbox[3]
    if abs(rot_deg + 90.0) <= 1.0:
        px0, py0, px1, py1 = ox + ry0, oy + (ch - rx1), ox + ry1, oy + (ch - rx0)
    elif abs(rot_deg - 90.0) <= 1.0:
        px0, py0, px1, py1 = ox + (cw - ry1), oy + rx0, ox + (cw - ry0), oy + rx1
    else:
        px0, py0, px1, py1 = ox + rx0, oy + ry0, ox + rx1, oy + ry1
    return [
        round(max(ix0, min(ix1, min(px0, px1))), 2),
        round(max(iy0, min(iy1, min(py0, py1))), 2),
        round(max(ix0, min(ix1, max(px0, px1))), 2),
        round(max(iy0, min(iy1, max(py0, py1))), 2),
    ]


def _is_embedded_red_seal_crop(crop: Image.Image, iw_pt: float, ih_pt: float) -> bool:
    """Detect standalone circular/oval/square red official stamps inside compact embedded images."""
    if max(iw_pt, ih_pt) > 220.0 or min(iw_pt, ih_pt) < 20.0:
        return False
    if max(iw_pt, ih_pt) / max(min(iw_pt, ih_pt), 1.0) > 2.2:
        return False
    arr = np.asarray(crop.convert("RGB"), dtype=np.float32)
    if arr.size == 0:
        return False
    min_ch = np.min(arr, axis=2)
    ink = min_ch < 215.0
    n_ink = int(np.sum(ink))
    if n_ink < 150:
        return False
    bg_frac = float(np.sum(min_ch >= 225.0)) / float(arr.shape[0] * arr.shape[1])
    if bg_frac < 0.30:
        return False
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    crimson = (r >= 135.0) & ((r - np.maximum(g, b)) >= 45.0) & ((r - g) >= 60.0)
    red_ratio = float(np.sum(crimson & ink)) / float(n_ink)
    return red_ratio >= 0.85


def _overlaps_seal_region(bbox: list[float] | tuple[float, float, float, float], seal_boxes: list[list[float]]) -> bool:
    if not seal_boxes:
        return False
    b = [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])]
    for sb in seal_boxes:
        if bbox_ioa(b, sb) >= 0.40 or bbox_ioa(sb, b) >= 0.40:
            return True
    return False


def extract_embedded_image_prose_blocks(
    pil_img: Image.Image,
    page_index: int,
    page_w: float,
    page_h: float,
    image_blocks: list[Any],
    existing_blocks: list[BlockIR],
    start_block_idx: int = 1,
    allow_short_titles: bool = False,
    visual_regions: Optional[list[Any]] = None,
) -> list[BlockIR]:
    """Extract translatable prose/callout paragraphs inside embedded raster boxes on native_vector pages."""
    if not image_blocks or _get_ocr_engine() is None or page_w <= 0 or page_h <= 0:
        return []
    img_w, img_h = pil_img.size
    sx, sy = float(img_w) / page_w, float(img_h) / page_h
    page_area = max(page_w * page_h, 1.0)
    seal_boxes = [
        [float(r.bbox[0]), float(r.bbox[1]), float(r.bbox[2]), float(r.bbox[3])]
        for r in (visual_regions or [])
        if getattr(r, "label", "") == "seal"
    ]
    out: list[BlockIR] = []
    cur_idx = start_block_idx

    for img_blk in image_blocks:
        ix0, iy0, ix1, iy1 = img_blk.bbox
        iw, ih = ix1 - ix0, iy1 - iy0
        img_area = iw * ih
        if iw < 110.0 or ih < 55.0 or img_area >= 0.55 * page_area:
            continue
        if _overlaps_seal_region(img_blk.bbox, seal_boxes):
            continue

        covered = 0.0
        for eb in existing_blocks:
            ex0, ey0, ex1, ey1 = eb.src_bbox
            ov_w = min(ix1, ex1) - max(ix0, ex0)
            ov_h = min(iy1, ey1) - max(iy0, ey0)
            if ov_w > 0.0 and ov_h > 0.0:
                covered += ov_w * ov_h
        if covered / max(img_area, 1.0) >= 0.15:
            continue

        px0 = max(0, int(ix0 * sx))
        py0 = max(0, int(iy0 * sy))
        px1 = min(img_w, int(round(ix1 * sx)))
        py1 = min(img_h, int(round(iy1 * sy)))
        if (px1 - px0) < 20 or (py1 - py0) < 20:
            continue

        ox, oy = px0 / sx, py0 / sy
        cw, ch = (px1 - px0) / sx, (py1 - py0) / sy
        crop = pil_img.crop((px0, py0, px1, py1))
        if _is_embedded_red_seal_crop(crop, iw, ih):
            continue
        cands = extract_ocr_blocks_from_pil(
            crop,
            page_index,
            cw,
            ch,
            source_layer="ocr_image",
            include_bg=True,
            is_full_page=False,
        )
        best_rot = 0.0
        best_kept = _filter_embedded_ocr_cands(cands, allow_short_titles)
        upright_score = _orient_horiz_char_score(best_kept)
        tall_non_cjk = sum(
            1
            for b in best_kept
            if (b.src_bbox[3] - b.src_bbox[1]) > (b.src_bbox[2] - b.src_bbox[0]) * 1.4
            and not any("\u4e00" <= c <= "\u9fff" for c in b.src_text)
        )
        should_probe_rot = upright_score < 40 or (bool(best_kept) and tall_non_cjk * 2 > len(best_kept))
        if should_probe_rot:
            best_rot_score = 0
            best_rot_cand: Optional[tuple[float, list[BlockIR]]] = None
            for rot_deg in (-90.0, 90.0):
                r_crop = crop.rotate(int(rot_deg), expand=True)
                r_cands = extract_ocr_blocks_from_pil(
                    r_crop,
                    page_index,
                    ch,
                    cw,
                    source_layer="ocr_image",
                    include_bg=True,
                    is_full_page=False,
                )
                r_kept = _filter_embedded_ocr_cands(r_cands, allow_short_titles)
                r_score = _orient_horiz_char_score(r_kept)
                if r_score > best_rot_score:
                    best_rot_score = r_score
                    best_rot_cand = (rot_deg, r_kept)
            if best_rot_cand is not None and best_rot_score >= max(30, upright_score * 2):
                best_rot, best_kept = best_rot_cand

        from fidelpdf.passes.pass3_layout import _resolve_block_overlaps

        if best_kept:
            _resolve_block_overlaps(best_kept)

        kept: list[BlockIR] = []
        for blk in best_kept:
            bx = _map_rotated_crop_bbox(blk.src_bbox, best_rot, cw, ch, ox, oy, ix0, iy0, ix1, iy1)
            if any(bbox_ioa(bx, eb.src_bbox) >= 0.30 for eb in existing_blocks):
                continue
            if _overlaps_seal_region(bx, seal_boxes):
                continue
            blk.src_bbox = bx
            blk.layout_bbox = list(bx)
            blk.rotation = best_rot
            if blk.ocr_line_bboxes:
                blk.ocr_line_bboxes = [
                    _map_rotated_crop_bbox(lb, best_rot, cw, ch, ox, oy, ix0, iy0, ix1, iy1)
                    for lb in blk.ocr_line_bboxes
                ]
            kept.append(blk)

        min_total = 4 if allow_short_titles else 40
        if sum(len(b.src_text.strip()) for b in kept) < min_total:
            continue
        # 多个图片框覆盖同一片文字时，OCR 会对同一块内容产出重复块（实测 4 对/页）。
        # 先按「同一位置 + 同一文本」合并，再做重叠消解。
        kept = _drop_ocr_blocks_already_covered(kept, out) if out else kept
        if abs(best_rot) <= 1.0:
            _resolve_block_overlaps(kept)
        for blk in kept:
            blk.id = f"p{page_index}_b{cur_idx}"
            blk.reading_order = cur_idx
            cur_idx += 1
            out.append(blk)
    return _drop_ocr_blocks_already_covered(out, []) if out else out
