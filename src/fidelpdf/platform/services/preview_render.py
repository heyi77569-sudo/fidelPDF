"""Helpers bridging commercial platform jobs to the untouched minimal core PDF renderer."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Optional

from fidelpdf.fast_start import build_placeholder_ir, inspect_source_pages_meta
from fidelpdf.ir.schema import PageIR
from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.passes.pass0_gatekeeper import run_pass0_gatekeeper
from fidelpdf.passes.pass9_writer import render_single_page_pdf
from fidelpdf.pdfium_guard import render_page_png
from fidelpdf.pipeline import _extract_pdf_info


def preinspect_local_pdf(
    ws_dir: Path, *, dst_lang: str, src_lang: str = "auto", preset: str = "general"
) -> list[dict[str, Any]]:
    """Fast ~40ms gatekeeper + page dimension inspection + placeholder base_ir.json."""
    upload = ws_dir / "upload.pdf"
    if not upload.is_file():
        return []
    ws = JobWorkspace(ws_dir)
    try:
        if not ws.source_ref_path.is_file():
            doc_preflight, outlines, _ = run_pass0_gatekeeper(upload, ws)
        else:
            base_existing = ws.load_base_ir() if ws.base_ir_path.is_file() else None
            if base_existing is not None:
                return [
                    {"page_index": p.page_index, "width": p.width, "height": p.height, "page_type": p.preflight.page_type}
                    for p in base_existing.pages
                ]
            doc_preflight, outlines, _ = run_pass0_gatekeeper(upload, ws)
        metas, skeleton_pages = inspect_source_pages_meta(ws.source_ref_path)
        if metas and not ws.base_ir_path.is_file():
            placeholder = build_placeholder_ir(
                ws.root.name,
                src_lang,
                dst_lang,
                preset,
                doc_preflight,
                outlines,
                skeleton_pages,
                _extract_pdf_info(ws.source_ref_path),
            )
            ws.save_base_ir(placeholder)
        return metas
    except Exception:
        return []


def _page_sig(page_ir: PageIR, clean_base_path: Path) -> str:
    try:
        mtime = int(clean_base_path.stat().st_mtime_ns)
    except OSError:
        mtime = 0
    payload = {
        "m": mtime,
        "by": bool(getattr(page_ir, "page_bypass_original", False)),
        "fg": list(page_ir.foreground_overlays or []),
        "b": [
            [
                b.id,
                bool(b.locked),
                bool(getattr(b, "erased", False)),
                bool(getattr(b, "user_edited", False)),
                list(b.layout_bbox),
                b.dst_text,
                b.style.font_family,
                b.style.font_size,
                bool(b.style.is_bold),
                bool(b.style.is_italic),
                bool(getattr(b.style, "is_underline", False)),
                list(b.style.color_rgb),
                list(b.style.bg_color_rgb) if getattr(b.style, "bg_color_rgb", None) else None,
                b.spans or None,
                b.typeset_result.fitted_font_size if b.typeset_result else None,
                list(b.typeset_result.lines) if b.typeset_result else None,
            ]
            for b in page_ir.blocks
        ],
    }
    return hashlib.sha1(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]


def render_live_page_png(
    ws_dir: Path, *, page_index: int, variant: str, lang: Optional[str], scale: float = 1.5
) -> Optional[bytes]:
    """Render live source/base/translated PNG directly from JobWorkspace."""
    ws = JobWorkspace(ws_dir)
    cache_dir = ws.root / "_render_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    if variant == "source":
        pdf_path = ws.source_ref_path if ws.source_ref_path.is_file() else (ws.root / "upload.pdf")
        return render_page_png(pdf_path, page_index, scale, cache_dir) if pdf_path.is_file() else None

    if variant == "base":
        pdf_path = ws.shared_clean_base_path if ws.shared_clean_base_path.is_file() else ws.source_ref_path
        return render_page_png(pdf_path, page_index, scale, cache_dir) if pdf_path.is_file() else None

    active_lang = lang or "zh"
    if not ws.lang_ir_path(active_lang).is_file():
        # Never masquerade untranslated source PDF as variant="translated" before translation exists.
        return None

    ir = ws.load_lang_ir(active_lang)
    page_ir = next((p for p in ir.pages if p.page_index == page_index), None)
    if page_ir is None:
        return None

    if "pending_parse" in (page_ir.preflight.warnings or []):
        return None

    if getattr(page_ir, "page_bypass_original", False) and ws.source_ref_path.is_file():
        return render_page_png(ws.source_ref_path, page_index, scale, cache_dir)

    has_untranslated_blocks = any(
        (not b.locked and not getattr(b, "erased", False) and b.typeset_result is None)
        for b in page_ir.blocks
    )
    if has_untranslated_blocks:
        # Page still has translatable blocks awaiting Pass 6/7; never flash English source as translated.
        return None

    clean_base = ws.active_clean_base_path(ir)
    if not clean_base.is_file():
        clean_base = ws.shared_clean_base_path
    has_content = any(
        (not b.locked and not getattr(b, "erased", False) and b.typeset_result is not None)
        for b in page_ir.blocks
    ) or bool(page_ir.foreground_overlays)
    if clean_base.is_file() and has_content and page_ir.preflight.route_channel in ("native_vector", "ocr_inpainted"):
        sig = _page_sig(page_ir, clean_base)
        safe_lang = re.sub(r"[^A-Za-z0-9_-]+", "_", active_lang)
        preview_pdf = cache_dir / f"tr_{safe_lang}_p{page_index}_{sig}.pdf"
        if not preview_pdf.is_file():
            render_single_page_pdf(clean_base, page_ir.model_copy(deep=True), preview_pdf)
        return render_page_png(preview_pdf, 0, scale, cache_dir)

    if clean_base.is_file() and any(getattr(b, "erased", False) for b in page_ir.blocks):
        return render_page_png(clean_base, page_index, scale, cache_dir)

    # Genuinely zero translatable blocks on this parsed page (blank / pure photo / all-locked / out-of-range).
    return render_page_png(ws.source_ref_path, page_index, scale, cache_dir) if ws.source_ref_path.is_file() else None


def slice_pdf_to_unlocked_pages(pdf_path: Path, unlocked_pages: list[int], mode: str = "mono") -> int:
    """Strictly trim an exported PDF so ONLY unlocked 0-based page indices are included."""
    import pikepdf

    unlocked_sorted = sorted({int(p) for p in unlocked_pages if int(p) >= 0})
    if not unlocked_sorted or not pdf_path.is_file():
        return 0
    tmp_out = pdf_path.with_suffix(".sliced.pdf")
    with pikepdf.open(pdf_path) as src:
        total = len(src.pages)
        keep_indices: list[int] = []
        if mode == "dual_alt":
            for p in unlocked_sorted:
                if 2 * p < total:
                    keep_indices.append(2 * p)
                if 2 * p + 1 < total:
                    keep_indices.append(2 * p + 1)
        else:
            keep_indices = [p for p in unlocked_sorted if p < total]
        if len(keep_indices) == total:
            return total
        dst = pikepdf.Pdf.new()
        for idx in keep_indices:
            dst.pages.append(src.pages[idx])
        dst.save(tmp_out)
        kept = len(dst.pages)
    tmp_out.replace(pdf_path)
    return kept
