"""Standard error and warning codes for FidelPDF."""

from __future__ import annotations

ERR_INVALID_PDF = "ERR_INVALID_PDF"
ERR_PDF_ENCRYPTED = "ERR_PDF_ENCRYPTED"
ERR_JOB_NOT_FOUND = "ERR_JOB_NOT_FOUND"
ERR_IR_CONFLICT = "ERR_IR_CONFLICT"
ERR_BLOCK_NOT_FOUND = "ERR_BLOCK_NOT_FOUND"

WARN_PERMISSION_STRIPPED = "WARN_PERMISSION_STRIPPED"
WARN_XFA_UNSUPPORTED = "WARN_XFA_UNSUPPORTED"
WARN_INVISIBLE_OCR_SKIPPED = "WARN_INVISIBLE_OCR_SKIPPED"
WARN_SCAN_PAGE_SKIPPED = "WARN_SCAN_PAGE_SKIPPED"
WARN_OUTLINED_TEXT_SKIPPED = "WARN_OUTLINED_TEXT_SKIPPED"
WARN_CMAP_GARBLED_BYPASSED = "WARN_CMAP_GARBLED_BYPASSED"
WARN_FONT_GARBLED_LOCKED = "WARN_FONT_GARBLED_LOCKED"
WARN_TRANSLATE_FALLBACK = "WARN_TRANSLATE_FALLBACK"
WARN_PAGE_TRANSLATE_FAILED = "WARN_PAGE_TRANSLATE_FAILED"
WARN_OVERFLOW = "WARN_OVERFLOW"
WARN_HEAVY_SHRINK = "WARN_HEAVY_SHRINK"


class FidelPDFError(Exception):
    """Domain error with standardized code and HTTP status."""

    def __init__(self, code: str, message: str, http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status

    def to_dict(self) -> dict[str, object]:
        return {"code": self.code, "message": self.message}
