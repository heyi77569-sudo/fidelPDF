"""Optional pluggable LaMa ONNX background inpainter (Apache-2.0 model, CPU-only, fully lazy).

This module is deliberately a *soft* dependency: nothing here is imported at package load time
and no weight file is ever downloaded. When ``FIDELPDF_LAMA_ONNX_PATH`` is unset, empty, or points
at a missing/corrupt model, :func:`lama_available` simply returns ``False`` and callers fall back to
``cv2.INPAINT_TELEA`` -- which is also what happens if inference raises for any reason.

Set ``FIDELPDF_LAMA_ONNX_PATH=/abs/path/to/lama.onnx`` to enable it (expects the standard
3-channel ``image`` + single-channel ``mask`` signature, ``512x512`` NCHW float32, 0..1 range).
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Optional

import cv2
import numpy as np

_LAMA_LOCK = threading.Lock()
_LAMA_SESSION: Any = None
_LAMA_INIT_FAILED = False
_LAMA_INPUT_NAME: Optional[str] = None
_LAMA_MASK_NAME: Optional[str] = None
_LAMA_SIZE = 512
_LAMA_ROI_PAD_RATIO = 0.06
_LAMA_ROI_MIN_PAD = 8

ENV_LAMA_PATH = "FIDELPDF_LAMA_ONNX_PATH"


def _resolve_model_path() -> Optional[Path]:
    raw = (os.getenv(ENV_LAMA_PATH) or "").strip()
    if not raw:
        return None
    try:
        p = Path(raw).expanduser()
    except Exception:
        return None
    return p if p.is_file() else None


def _build_session(model_path: Path) -> Any:
    """Create a CPU-only onnxruntime session bound to the supplied model file."""
    import onnxruntime as ort  # imported lazily: never required unless the feature is enabled

    session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
    inputs = session.get_inputs()
    if not inputs:
        raise ValueError("LaMa ONNX has no inputs")
    global _LAMA_INPUT_NAME, _LAMA_MASK_NAME
    _LAMA_INPUT_NAME = inputs[0].name
    _LAMA_MASK_NAME = inputs[1].name if len(inputs) > 1 else inputs[0].name
    return session


def lama_available() -> bool:
    """True only when a usable LaMa ONNX session is (or can be lazily) available."""
    global _LAMA_SESSION, _LAMA_INIT_FAILED
    if os.getenv("FIDELPDF_LAMA_INPAINT", "1") == "0":
        return False
    if _LAMA_SESSION is not None:
        return True
    if _LAMA_INIT_FAILED:
        return False
    model_path = _resolve_model_path()
    if model_path is None:
        return False
    with _LAMA_LOCK:
        if _LAMA_SESSION is not None:
            return True
        if _LAMA_INIT_FAILED:
            return False
        try:
            _LAMA_SESSION = _build_session(model_path)
        except Exception:
            _LAMA_INIT_FAILED = True
            _LAMA_SESSION = None
            return False
    return True


def reset_lama_session() -> None:
    """Drop the cached session so a changed env path (or a test monkeypatch) takes effect."""
    global _LAMA_SESSION, _LAMA_INIT_FAILED, _LAMA_INPUT_NAME, _LAMA_MASK_NAME
    with _LAMA_LOCK:
        _LAMA_SESSION = None
        _LAMA_INIT_FAILED = False
        _LAMA_INPUT_NAME = None
        _LAMA_MASK_NAME = None


def _roi_from_mask(mask: np.ndarray) -> Optional[tuple[int, int, int, int]]:
    """Tight bounding box of masked pixels, padded a little and clamped to the image."""
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        return None
    h, w = mask.shape[:2]
    pad = max(_LAMA_ROI_MIN_PAD, int(round(max(w, h) * _LAMA_ROI_PAD_RATIO)))
    x0, x1 = max(0, int(xs.min()) - pad), min(w, int(xs.max()) + pad + 1)
    y0, y1 = max(0, int(ys.min()) - pad), min(h, int(ys.max()) + pad + 1)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    return (x0, y0, x1, y1)


def lama_inpaint_bgr(bgr: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Inpaint the `mask > 0` region of a BGR image with LaMa, returning a new BGR array.

    Only the masked pixels are replaced, so untouched areas stay bit-identical. Raises on any
    tensor-shape or inference problem; callers are expected to catch and fall back to TELEA.
    """
    if bgr is None or bgr.ndim != 3 or mask is None:
        raise ValueError("lama_inpaint_bgr expects HxWx3 image and HxW mask")
    if not lama_available():
        raise RuntimeError("LaMa ONNX model is not configured")

    roi = _roi_from_mask(mask)
    if roi is None:
        return bgr.copy()
    x0, y0, x1, y1 = roi

    crop = bgr[y0:y1, x0:x1]
    crop_mask = (mask[y0:y1, x0:x1] > 0).astype(np.uint8)
    if not crop_mask.any():
        return bgr.copy()

    crop_h, crop_w = crop.shape[:2]
    size = _LAMA_SIZE
    # Pad to a square before resizing so the model never sees a distorted aspect ratio.
    side = max(crop_h, crop_w)
    padded = np.zeros((side, side, 3), dtype=np.uint8)
    padded_mask = np.zeros((side, side), dtype=np.uint8)
    oy, ox = (side - crop_h) // 2, (side - crop_w) // 2
    padded[oy : oy + crop_h, ox : ox + crop_w] = crop
    padded_mask[oy : oy + crop_h, ox : ox + crop_w] = crop_mask

    rgb = cv2.cvtColor(padded, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    img_t = cv2.resize(rgb, (size, size), interpolation=cv2.INTER_LINEAR)
    mask_t = cv2.resize(padded_mask.astype(np.float32), (size, size), interpolation=cv2.INTER_NEAREST)

    img_input = np.transpose(img_t, (2, 0, 1))[None, ...].astype(np.float32)
    mask_input = (mask_t > 0.5).astype(np.float32)[None, None, ...]
    # Some LaMa exports concatenate the mask as a 4th channel of the image input instead.
    if _LAMA_MASK_NAME == _LAMA_INPUT_NAME:
        img_input = np.concatenate([img_input, mask_input], axis=1)

    session = _LAMA_SESSION
    out = session.run(None, {_LAMA_INPUT_NAME: img_input, _LAMA_MASK_NAME: mask_input})[0]
    out = np.asarray(out, dtype=np.float32)
    out = np.squeeze(out)
    if out.ndim == 3 and out.shape[0] == 3:
        out = np.transpose(out, (1, 2, 0))
    if out.ndim != 3 or out.shape[2] != 3:
        raise ValueError(f"unexpected LaMa output shape {out.shape!r}")

    out_rgb = np.clip(out, 0.0, 1.0) * 255.0
    out_bgr_full = cv2.cvtColor(cv2.resize(out_rgb, (side, side), interpolation=cv2.INTER_LINEAR).astype(np.uint8), cv2.COLOR_RGB2BGR)
    restored = out_bgr_full[oy : oy + crop_h, ox : ox + crop_w]

    result = bgr.copy()
    keep = crop_mask.astype(bool)
    region = result[y0:y1, x0:x1]
    region[keep] = restored[keep]
    result[y0:y1, x0:x1] = region
    return result
