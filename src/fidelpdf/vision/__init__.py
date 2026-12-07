"""Commercial-safe ONNX vision modules (Apache-2.0 / MIT only)."""

from fidelpdf.vision.layout_detector import (
    VisualRegion,
    detect_layout_pil,
    detect_page_layout,
    vision_layout_available,
)
from fidelpdf.vision.ocr_inpaint import (
    extract_ocr_blocks_from_pil,
    inpaint_page_image,
    replace_page_with_raster_image,
    vision_ocr_available,
)

__all__ = [
    "VisualRegion",
    "detect_layout_pil",
    "detect_page_layout",
    "extract_ocr_blocks_from_pil",
    "inpaint_page_image",
    "replace_page_with_raster_image",
    "vision_layout_available",
    "vision_ocr_available",
]
