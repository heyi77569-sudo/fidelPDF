"""Commercial-safe PP-DocLayoutV3 ONNX layout detector (Apache-2.0 rapid-layout + MIT onnxruntime)."""

from __future__ import annotations

import io
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from PIL import Image

from fidelpdf.geometry import bbox_iou
from fidelpdf.pdfium_guard import render_page_png


@dataclass(frozen=True)
class VisualRegion:
    """Semantic layout box detected by vision model in visual top-left PDF points."""

    label: str
    score: float
    bbox: tuple[float, float, float, float]
    order: int = 0


_INIT_LOCK = threading.Lock()
_INFER_LOCK = threading.Lock()
_LAYOUT_ENGINE: Any = None
_LAYOUT_INIT_FAILED = False


def _get_layout_engine() -> Any:
    global _LAYOUT_ENGINE, _LAYOUT_INIT_FAILED
    if os.getenv("FIDELPDF_VISION_LAYOUT", "1") == "0":
        return None
    if _LAYOUT_ENGINE is not None:
        return _LAYOUT_ENGINE
    if _LAYOUT_INIT_FAILED:
        return None
    with _INIT_LOCK:
        if _LAYOUT_ENGINE is not None:
            return _LAYOUT_ENGINE
        if _LAYOUT_INIT_FAILED:
            return None
        try:
            from rapid_layout import ModelType, RapidLayout, RapidLayoutInput

            _LAYOUT_ENGINE = RapidLayout(
                cfg=RapidLayoutInput(model_type=ModelType.PP_DOC_LAYOUTV3, conf_thresh=0.35)
            )
        except Exception:
            _LAYOUT_INIT_FAILED = True
            return None
    return _LAYOUT_ENGINE


def vision_layout_available() -> bool:
    """Return True when PP-DocLayoutV3 ONNX runtime is available and enabled."""
    return _get_layout_engine() is not None


def detect_layout_pil(pil_img: Image.Image, page_w: float, page_h: float) -> list[VisualRegion]:
    """Run PP-DocLayoutV3 on a page RGB PIL image and map detections to visual PDF points."""
    eng = _get_layout_engine()
    if eng is None or page_w <= 0 or page_h <= 0:
        return []
    rgb = pil_img.convert("RGB")
    sx = page_w / max(float(rgb.width), 1.0)
    sy = page_h / max(float(rgb.height), 1.0)
    with _INFER_LOCK:
        res = eng(rgb)
    if res is None or getattr(res, "boxes", None) is None or getattr(res, "class_names", None) is None:
        return []
    scores = getattr(res, "scores", None)
    raw_regions: list[VisualRegion] = []
    for idx, (box, cls) in enumerate(zip(res.boxes, res.class_names)):
        sc = float(scores[idx]) if scores is not None and idx < len(scores) else 1.0
        x0 = max(0.0, min(page_w, float(box[0]) * sx))
        y0 = max(0.0, min(page_h, float(box[1]) * sy))
        x1 = max(0.0, min(page_w, float(box[2]) * sx))
        y1 = max(0.0, min(page_h, float(box[3]) * sy))
        if (x1 - x0) < 4.0 or (y1 - y0) < 4.0:
            continue
        raw_regions.append(
            VisualRegion(
                label=str(cls),
                score=sc,
                bbox=(round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)),
                order=idx,
            )
        )

    # Deduplicate overlapping boxes of identical label keeping higher score
    kept: list[VisualRegion] = []
    for reg in sorted(raw_regions, key=lambda r: -r.score):
        if any(k.label == reg.label and bbox_iou(k.bbox, reg.bbox) > 0.75 for k in kept):
            continue
        kept.append(reg)
    kept.sort(key=lambda r: r.order)
    return kept


def detect_page_layout(
    pdf_path: Path | str,
    page_index: int,
    page_w: float,
    page_h: float,
    scale: float = 1.5,
) -> list[VisualRegion]:
    """Render one PDF page under lock and run PP-DocLayoutV3 layout detection."""
    png_bytes = render_page_png(pdf_path, page_index, scale=scale)
    with Image.open(io.BytesIO(png_bytes)) as img:
        return detect_layout_pil(img, page_w, page_h)
