"""Thread-safe guard and PNG rendering cache around non-thread-safe pypdfium2."""

from __future__ import annotations

import io
import os
import threading
import uuid
from pathlib import Path
from typing import Optional

import pypdfium2 as pdfium

PDFIUM_LOCK = threading.RLock()


def _cache_file_path(
    cache_dir: Path,
    pdf_path: Path,
    page_index: int,
    scale: float,
) -> Path:
    st = pdf_path.stat()
    scale_pct = int(round(scale * 100))
    name = f"{pdf_path.stem}_p{page_index}_s{scale_pct}_{st.st_mtime_ns}_{st.st_size}.png"
    return cache_dir / name


def render_page_png(
    pdf_path: Path | str,
    page_index: int,
    scale: float = 1.5,
    cache_dir: Optional[Path] = None,
) -> bytes:
    """Render one PDF page to PNG bytes under a process-global PDFium lock with optional disk cache."""
    src = Path(pdf_path)
    cache_path: Optional[Path] = None
    if cache_dir is not None:
        cache_path = _cache_file_path(cache_dir, src, page_index, scale)
        if cache_path.is_file():
            return cache_path.read_bytes()

    with PDFIUM_LOCK:
        if cache_path is not None and cache_path.is_file():
            return cache_path.read_bytes()

        doc = pdfium.PdfDocument(str(src))
        try:
            if page_index < 0 or page_index >= len(doc):
                raise IndexError(f"Page index {page_index} out of range")
            page = doc[page_index]
            try:
                bmp = page.render(scale=scale)
                try:
                    pil_img = bmp.to_pil()
                    buf = io.BytesIO()
                    pil_img.save(buf, format="PNG")
                    png_bytes = buf.getvalue()
                finally:
                    bmp.close()
            finally:
                page.close()
        finally:
            doc.close()

    if cache_path is not None and cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = cache_dir / f".{cache_path.name}.{uuid.uuid4().hex}.tmp"
        tmp_path.write_bytes(png_bytes)
        try:
            os.replace(tmp_path, cache_path)
        except PermissionError:
            tmp_path.unlink(missing_ok=True)

    return png_bytes
