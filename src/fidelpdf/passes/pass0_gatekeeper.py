"""Pass 0: Document Gatekeeper (validation, decryption, outline extraction)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pikepdf
import pypdfium2 as pdfium

from fidelpdf.errors import (
    ERR_INVALID_PDF,
    ERR_PDF_ENCRYPTED,
    WARN_OUTLINE_EXTRACT_FAILED,
    WARN_PERMISSION_STRIPPED,
    WARN_XFA_UNSUPPORTED,
    FidelPDFError,
)
from fidelpdf.ir.schema import DocPreflight, OutlineNode
from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.pdfium_guard import PDFIUM_LOCK


def _resolve_dest_page(pdf: pikepdf.Pdf, dest: Any) -> tuple[int, Any]:
    """Resolve an outline destination to a 0-based page index and serializable dest_raw."""
    try:
        if isinstance(dest, pikepdf.Array) and len(dest) > 0:
            target = dest[0]
            for idx, page in enumerate(pdf.pages):
                if page.obj == target or page.objgen == getattr(target, "objgen", None):
                    return idx, None
        elif isinstance(dest, (pikepdf.String, pikepdf.Name)):
            key = str(dest)
            # Named destinations under /Root/Dests or /Root/Names/Dests
            root = pdf.Root
            if "/Dests" in root and key in root["/Dests"]:
                return _resolve_dest_page(pdf, root["/Dests"][key])
    except Exception:
        pass
    return 0, None


def _extract_outlines(pdf: pikepdf.Pdf) -> tuple[list[OutlineNode], bool]:
    """Extract nested outlines; the flag reports whether extraction failed abnormally."""
    counter = [0]

    def walk(items: list[Any]) -> list[OutlineNode]:
        nodes: list[OutlineNode] = []
        for item in items:
            idx = counter[0]
            counter[0] += 1
            title = getattr(item, "title", None) or ""
            dest = getattr(item, "destination", None)
            if dest is None and getattr(item, "action", None) is not None:
                act = item.action
                if isinstance(act, pikepdf.Dictionary) and "/D" in act:
                    dest = act["/D"]
            target_page, dest_raw = _resolve_dest_page(pdf, dest)
            children = walk(getattr(item, "children", []) or [])
            nodes.append(
                OutlineNode(
                    id=f"bm_{idx}",
                    src_title=str(title),
                    target_page=target_page,
                    dest_raw=dest_raw,
                    children=children,
                )
            )
        return nodes

    try:
        with pdf.open_outline() as outline:
            return walk(list(outline.root)), False
    except Exception:
        return [], True


def run_pass0_gatekeeper(
    input_pdf: Path | str,
    workspace: JobWorkspace,
) -> tuple[DocPreflight, list[OutlineNode], int]:
    """Validate input PDF, strip owner-only permission locks into source_ref.pdf, extract outlines."""
    src_path = Path(input_pdf)
    if not src_path.exists() or not src_path.is_file():
        raise FidelPDFError(ERR_INVALID_PDF, f"File not found: {src_path}", 400)

    try:
        pdf = pikepdf.open(src_path, password="")
    except pikepdf.PasswordError as exc:
        raise FidelPDFError(ERR_PDF_ENCRYPTED, "PDF requires an open password; please decrypt first.", 422) from exc
    except Exception as exc:
        raise FidelPDFError(ERR_INVALID_PDF, f"Invalid or corrupted PDF: {exc}", 400) from exc

    with pdf:
        warnings: list[str] = []
        enc_status = "unencrypted"
        if pdf.is_encrypted:
            enc_status = "owner_locked_only"
            warnings.append(WARN_PERMISSION_STRIPPED)

        root = pdf.Root
        acro = root.get("/AcroForm")
        has_acroform = acro is not None
        has_xfa = bool(isinstance(acro, pikepdf.Dictionary) and "/XFA" in acro)
        if has_xfa:
            warnings.append(WARN_XFA_UNSUPPORTED)

        page_count = len(pdf.pages)
        if page_count == 0:
            raise FidelPDFError(ERR_INVALID_PDF, "PDF contains zero pages.", 400)

        outlines, outline_failed = _extract_outlines(pdf)
        if outline_failed:
            warnings.append(WARN_OUTLINE_EXTRACT_FAILED)
        pdf.save(workspace.source_ref_path)

    # Cross-verify readability with PDFium
    try:
        with PDFIUM_LOCK:
            doc = pdfium.PdfDocument(str(workspace.source_ref_path))
            try:
                _ = len(doc)
            finally:
                doc.close()
    except Exception as exc:
        raise FidelPDFError(ERR_INVALID_PDF, f"PDFium failed to open PDF: {exc}", 400) from exc

    doc_preflight = DocPreflight(
        encryption_status=enc_status,  # type: ignore[arg-type]
        has_acroform=has_acroform,
        has_xfa=has_xfa,
        chunked_execution=page_count > 500,
        doc_warnings=warnings,
    )
    return doc_preflight, outlines, page_count
