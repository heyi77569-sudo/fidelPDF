"""Fast-Start 2-Phase Async Orchestrator & 8-Step Pipeline Progress Events."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Callable, Optional

import pikepdf

from fidelpdf.geometry import visual_dimensions
from fidelpdf.ir.schema import (
    DocMeta,
    DocPreflight,
    IRDocument,
    OutlineNode,
    PageIR,
    PagePreflight,
)
from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.langs import resolve_source_lang
from fidelpdf.passes.pass3_layout import _link_cross_page_tables, finalize_cross_page_layout
from fidelpdf.passes.pass5_clean_base import run_pass5_clean_base
from fidelpdf.passes.pass6_translator import TranslatorProvider
from fidelpdf.pipeline import (
    EventCallback,
    FidelPDFEngine,
    _extract_pdf_info,
    parse_page_range,
)
from fidelpdf.tm_cache import CacheStats
from fidelpdf.vision.layout_detector import vision_layout_available
from fidelpdf.vision.ocr_inpaint import vision_ocr_available

PIPELINE_STEPS: tuple[str, ...] = (
    "parse_layout",
    "ocr_images",
    "pre_analyze",
    "parse_rest",
    "ocr_rest",
    "ai_translate",
    "redraw_images",
    "build_pdf",
)


def inspect_source_pages_meta(source_ref_path: Path | str) -> tuple[list[dict[str, Any]], list[PageIR]]:
    """Fast (<5ms) pikepdf-only geometry scan for immediate job response & skeleton IR."""
    pages_meta: list[dict[str, Any]] = []
    skeleton_pages: list[PageIR] = []
    with pikepdf.open(source_ref_path) as pdf:
        for idx, pg in enumerate(pdf.pages):
            mbox = [round(float(v), 2) for v in pg.mediabox]
            cbox_raw = pg.get("/CropBox", pg.mediabox)
            cbox = [round(float(v), 2) for v in cbox_raw]
            rot = int(pg.get("/Rotate", 0) or 0) % 360
            vw, vh = visual_dimensions((cbox[0], cbox[1], cbox[2], cbox[3]), rot)
            rw, rh = round(vw, 2), round(vh, 2)
            pages_meta.append(
                {"page_index": idx, "width": rw, "height": rh, "page_type": "pending"}
            )
            skeleton_pages.append(
                PageIR(
                    page_index=idx,
                    width=rw,
                    height=rh,
                    media_box=mbox,
                    crop_box=cbox,
                    page_rotation=rot,
                    preflight=PagePreflight(
                        page_type="native", route_channel="bypass_clean", warnings=["pending_parse"]
                    ),
                    blocks=[],
                )
            )
    return pages_meta, skeleton_pages


def build_placeholder_ir(
    job_id: str,
    src_lang: str,
    dst_lang: str,
    preset: str,
    doc_preflight: DocPreflight,
    outlines: list[OutlineNode],
    skeleton_pages: list[PageIR],
    pdf_info: dict[str, str],
    user_glossary: Optional[dict[str, str]] = None,
) -> IRDocument:
    return IRDocument(
        schema_version="1.2",
        ir_kind="derived_translation",
        ir_revision=1,
        job_id=job_id,
        doc_meta=DocMeta(
            source_pdf="source_ref.pdf",
            clean_base_pdf="clean_base.pdf",
            source_lang=src_lang or "auto",
            target_lang=dst_lang,
            preset=preset,
            page_count=len(skeleton_pages),
            glossary=dict(user_glossary or {}),
            pdf_info=pdf_info,
            preflight=doc_preflight,
        ),
        outlines=outlines,
        pages=skeleton_pages,
    )


def _emit_step(
    emit_fn: Optional[Callable[[str, dict[str, Any]], Any]],
    step: str,
    status: str,
    *,
    lang: str,
    fast_start: bool,
    done: Optional[int] = None,
    total: Optional[int] = None,
    detail: str = "",
) -> None:
    if emit_fn is None:
        return
    payload: dict[str, Any] = {
        "stage": step,
        "step": step,
        "status": status,
        "lang": lang,
        "fast_start": fast_start,
    }
    if done is not None:
        payload["done"] = int(done)
    if total is not None:
        payload["total"] = int(total)
    if detail:
        payload["detail"] = detail
    emit_fn("stage_changed", payload)


def _save_parse_meta(
    job_dir: Path,
    parse_key: Optional[str],
    original_filename: str,
    translate_images: bool,
) -> None:
    if not parse_key:
        return
    meta_payload = {
        "parse_key": parse_key,
        "original_filename": original_filename or "upload.pdf",
        "translate_images": bool(translate_images),
    }
    (job_dir / "parse_meta.json").write_text(
        json.dumps(meta_payload, ensure_ascii=False), encoding="utf-8"
    )


def _propagate_boundary_table_headers(first_pages: list[PageIR], rest_pages: list[PageIR]) -> None:
    """Propagate continuation table headers across the Phase A -> Phase B page boundary."""
    if not first_pages or not rest_pages:
        return
    by_idx_a = {p.page_index: p for p in first_pages}
    first_b = min(rest_pages, key=lambda p: p.page_index)
    prev_a = by_idx_a.get(first_b.page_index - 1)
    if prev_a is None:
        return
    # Use a deep copy of prev_a so Phase A's already-translated blocks are never mutated,
    # and strip any cross-boundary split-cell FlowLink since Phase A is already translated.
    prev_copy = prev_a.model_copy(deep=True)
    existing_links = {b.id: b.flow_link for b in first_b.blocks}
    _link_cross_page_tables([prev_copy, first_b], 90000)
    for b in first_b.blocks:
        if b.flow_link is not None and b.flow_link.group_id.startswith("flow_9"):
            b.flow_link = existing_links.get(b.id)


def _make_translate_bridge(
    emit_fn: Optional[Callable[[str, dict[str, Any]], Any]],
    *,
    lang: str,
    fast_start: bool,
    total_pages: int,
    done_pages: set[int],
    emit_pre_analyze: bool,
) -> Callable[[str, dict[str, Any]], None]:
    def _bridge(ev: str, data: dict[str, Any]) -> None:
        if ev == "stage_changed":
            st = data.get("stage")
            if st == "prescan_glossary" and emit_pre_analyze:
                _emit_step(emit_fn, "pre_analyze", "active", lang=lang, fast_start=fast_start)
            elif st == "translating_pages":
                if emit_pre_analyze:
                    _emit_step(emit_fn, "pre_analyze", "done", lang=lang, fast_start=fast_start)
                _emit_step(
                    emit_fn,
                    "ai_translate",
                    "active",
                    lang=lang,
                    fast_start=fast_start,
                    done=len(done_pages),
                    total=total_pages,
                )
            elif st == "pass6_translate":
                if not emit_pre_analyze:
                    _emit_step(
                        emit_fn,
                        "ai_translate",
                        "active",
                        lang=lang,
                        fast_start=fast_start,
                        done=len(done_pages),
                        total=total_pages,
                    )
            return
        if ev == "page_ready":
            p_idx = data.get("page_index")
            if isinstance(p_idx, int):
                done_pages.add(p_idx)
            if emit_fn is not None:
                emit_fn("page_ready", data)
            _emit_step(
                emit_fn,
                "ai_translate",
                "active",
                lang=lang,
                fast_start=fast_start,
                done=len(done_pages),
                total=total_pages,
            )
            return
        if emit_fn is not None:
            emit_fn(ev, data)

    return _bridge


async def run_fast_start_job_async(
    engine: FidelPDFEngine,
    ws: JobWorkspace,
    *,
    job_id: str,
    src_lang: str,
    dst_lang: str,
    preset: str,
    pages_spec: Optional[str],
    provider: TranslatorProvider,
    doc_preflight: DocPreflight,
    outlines: list[OutlineNode],
    skeleton_pages: list[PageIR],
    user_glossary: Optional[dict[str, str]] = None,
    translate_images: bool = False,
    reused_base: bool = False,
    fast_first_pages: int = 3,
    parse_key: Optional[str] = None,
    original_filename: str = "upload.pdf",
    on_event: EventCallback = None,
    on_ir_init: Optional[Callable[[IRDocument], Any]] = None,
) -> IRDocument:
    """Run Pass 1..7 asynchronously with 8-step progress and 2-phase fast-start on long PDFs."""
    loop = asyncio.get_running_loop()
    page_count = len(skeleton_pages)
    target_pages = parse_page_range(pages_spec, page_count)
    active_indices = [i for i in range(page_count) if target_pages is None or i in target_pages]
    fast_start = (not reused_base) and fast_first_pages > 0 and len(active_indices) > fast_first_pages
    total_active = max(len(active_indices), page_count)

    def thread_emit(ev: str, data: dict[str, Any]) -> None:
        if on_event is not None:
            loop.call_soon_threadsafe(on_event, ev, data)

    def _emit_parse_progress(step_layout: str, step_ocr: str, total_n: int) -> Callable[[int, bool], None]:
        state = {"done": 0, "ocr": 0}

        def _cb(_pidx: int, did_ocr: bool) -> None:
            state["done"] += 1
            _emit_step(
                thread_emit,
                step_layout,
                "active",
                lang=dst_lang,
                fast_start=fast_start,
                done=state["done"],
                total=total_n,
            )
            if did_ocr:
                state["ocr"] += 1
                _emit_step(
                    thread_emit,
                    step_ocr,
                    "active",
                    lang=dst_lang,
                    fast_start=fast_start,
                    done=state["ocr"],
                    total=total_n,
                )

        return _cb

    done_pages: set[int] = set()
    if reused_base:
        for st in ("parse_layout", "ocr_images", "parse_rest", "ocr_rest", "redraw_images"):
            _emit_step(on_event, st, "skipped", lang=dst_lang, fast_start=False)
        bridge = _make_translate_bridge(
            on_event,
            lang=dst_lang,
            fast_start=False,
            total_pages=total_active,
            done_pages=done_pages,
            emit_pre_analyze=True,
        )
        ir = await engine.translate_lang_async(
            ws.root,
            dst_lang,
            provider,
            user_glossary=user_glossary,
            on_event=bridge,
            on_ir_init=on_ir_init,
        )
        _emit_step(on_event, "ai_translate", "done", lang=dst_lang, fast_start=False, done=len(done_pages), total=total_active)
        _emit_step(on_event, "build_pdf", "done", lang=dst_lang, fast_start=False)
        return ir

    vision_on = (os.getenv("FIDELPDF_VISION_LAYOUT", "1") != "0") and vision_layout_available()
    ocr_on = (os.getenv("FIDELPDF_VISION_OCR", "1") != "0") and vision_ocr_available()
    pdf_info = _extract_pdf_info(ws.source_ref_path)

    if not fast_start:
        _emit_step(on_event, "parse_rest", "skipped", lang=dst_lang, fast_start=False)
        _emit_step(on_event, "ocr_rest", "skipped", lang=dst_lang, fast_start=False)
        _emit_step(on_event, "parse_layout", "active", lang=dst_lang, fast_start=False, done=0, total=page_count)
        pages_ir, ocr_cnt = await asyncio.to_thread(
            engine.parse_pages_subset,
            ws,
            list(range(page_count)),
            target_pages,
            vision_on=vision_on,
            ocr_on=ocr_on,
            translate_images=translate_images,
            chunked_execution=doc_preflight.chunked_execution,
            on_page_parsed=_emit_parse_progress("parse_layout", "ocr_images", page_count),
        )
        _emit_step(on_event, "parse_layout", "done", lang=dst_lang, fast_start=False, done=page_count, total=page_count)
        _emit_step(
            on_event,
            "ocr_images",
            "done" if ocr_cnt > 0 else "skipped",
            lang=dst_lang,
            fast_start=False,
            done=ocr_cnt,
            total=ocr_cnt,
        )
        finalize_cross_page_layout(pages_ir)
        resolved_src = resolve_source_lang(src_lang, [b.src_text for p in pages_ir for b in p.blocks if b.src_text])
        _emit_step(on_event, "redraw_images", "active", lang=dst_lang, fast_start=False, done=0, total=page_count)
        await asyncio.to_thread(
            run_pass5_clean_base,
            ws.source_ref_path,
            ws.shared_clean_base_path,
            pages_ir,
            on_progress=lambda d, t: _emit_step(
                thread_emit, "redraw_images", "active", lang=dst_lang, fast_start=False, done=d, total=t
            ),
        )
        _emit_step(on_event, "redraw_images", "done", lang=dst_lang, fast_start=False, done=page_count, total=page_count)
        base_ir = IRDocument(
            schema_version="1.2",
            ir_kind="base_template",
            ir_revision=1,
            job_id=job_id,
            doc_meta=DocMeta(
                source_pdf="source_ref.pdf",
                clean_base_pdf="clean_base.pdf",
                source_lang=resolved_src,
                target_lang=None,
                preset=preset,
                page_count=page_count,
                pdf_info=pdf_info,
                preflight=doc_preflight,
            ),
            outlines=outlines,
            pages=pages_ir,
        )
        ws.save_base_ir(base_ir)
        _save_parse_meta(ws.root, parse_key, original_filename, translate_images)
        bridge = _make_translate_bridge(
            on_event,
            lang=dst_lang,
            fast_start=False,
            total_pages=total_active,
            done_pages=done_pages,
            emit_pre_analyze=True,
        )
        ir = await engine.translate_lang_async(
            ws.root,
            dst_lang,
            provider,
            user_glossary=user_glossary,
            on_event=bridge,
            on_ir_init=on_ir_init,
        )
        _emit_step(on_event, "ai_translate", "done", lang=dst_lang, fast_start=False, done=len(done_pages), total=total_active)
        _emit_step(on_event, "build_pdf", "done", lang=dst_lang, fast_start=False)
        return ir

    # --- Long document 2-phase Fast-Start: first N pages immediately, rest in parallel ---
    first_indices = active_indices[:fast_first_pages]
    first_set = set(first_indices)
    rest_all = [i for i in range(page_count) if i not in first_set]
    shared_stats = CacheStats()

    _emit_step(on_event, "parse_layout", "active", lang=dst_lang, fast_start=True, done=0, total=len(first_indices))
    first_pages, first_ocr = await asyncio.to_thread(
        engine.parse_pages_subset,
        ws,
        first_indices,
        target_pages,
        vision_on=vision_on,
        ocr_on=ocr_on,
        translate_images=translate_images,
        chunked_execution=doc_preflight.chunked_execution,
        on_page_parsed=_emit_parse_progress("parse_layout", "ocr_images", len(first_indices)),
    )
    _emit_step(on_event, "parse_layout", "done", lang=dst_lang, fast_start=True, done=len(first_indices), total=len(first_indices))
    _emit_step(
        on_event,
        "ocr_images",
        "done" if first_ocr > 0 else "skipped",
        lang=dst_lang,
        fast_start=True,
        done=first_ocr,
        total=first_ocr,
    )
    finalize_cross_page_layout(first_pages)
    resolved_src = resolve_source_lang(src_lang, [b.src_text for p in first_pages for b in p.blocks if b.src_text])
    await asyncio.to_thread(run_pass5_clean_base, ws.source_ref_path, ws.shared_clean_base_path, first_pages)
    first_base_copies = [p.model_copy(deep=True) for p in first_pages]

    live_pages = [p.model_copy(deep=True) for p in skeleton_pages]
    for p in first_pages:
        live_pages[p.page_index] = p.model_copy(deep=True)
    ir = build_placeholder_ir(
        job_id, resolved_src, dst_lang, preset, doc_preflight, outlines, live_pages, pdf_info, user_glossary
    )
    if on_ir_init:
        on_ir_init(ir)

    # Overlap CPU parsing of remaining pages with network LLM translation of first N pages.
    _emit_step(on_event, "parse_rest", "active", lang=dst_lang, fast_start=True, done=0, total=len(rest_all))
    phase_b_parse = asyncio.create_task(
        asyncio.to_thread(
            engine.parse_pages_subset,
            ws,
            rest_all,
            target_pages,
            vision_on=vision_on,
            ocr_on=ocr_on,
            translate_images=translate_images,
            chunked_execution=doc_preflight.chunked_execution,
            on_page_parsed=_emit_parse_progress("parse_rest", "ocr_rest", len(rest_all)),
        )
    )
    try:
        bridge_a = _make_translate_bridge(
            on_event,
            lang=dst_lang,
            fast_start=True,
            total_pages=total_active,
            done_pages=done_pages,
            emit_pre_analyze=True,
        )
        await engine.translate_lang_async(
            ws.root,
            dst_lang,
            provider,
            user_glossary=user_glossary,
            on_event=bridge_a,
            enable_tier4_shorten=False,
            ir_in=ir,
            page_indices=first_set,
            skip_prescan=False,
            run_post_finalize=False,
            save_ir=False,
            stats_in=shared_stats,
        )
        rest_pages, rest_ocr = await phase_b_parse
    except Exception:
        if not phase_b_parse.done():
            phase_b_parse.cancel()
        raise

    _emit_step(on_event, "parse_rest", "done", lang=dst_lang, fast_start=True, done=len(rest_all), total=len(rest_all))
    _emit_step(
        on_event,
        "ocr_rest",
        "done" if rest_ocr > 0 else "skipped",
        lang=dst_lang,
        fast_start=True,
        done=rest_ocr,
        total=rest_ocr,
    )
    finalize_cross_page_layout(rest_pages)
    for p in rest_pages:
        for blk in p.blocks:
            if blk.flow_link is not None:
                blk.flow_link.group_id = f"p2_{blk.flow_link.group_id}"
    _propagate_boundary_table_headers(first_base_copies, rest_pages)

    _emit_step(on_event, "redraw_images", "active", lang=dst_lang, fast_start=True, done=0, total=len(rest_pages))
    await asyncio.to_thread(
        run_pass5_clean_base,
        ws.source_ref_path,
        ws.shared_clean_base_path,
        rest_pages,
        base_pdf_path=ws.shared_clean_base_path,
        on_progress=lambda d, t: _emit_step(
            thread_emit, "redraw_images", "active", lang=dst_lang, fast_start=True, done=d, total=t
        ),
    )
    _emit_step(on_event, "redraw_images", "done", lang=dst_lang, fast_start=True, done=len(rest_pages), total=len(rest_pages))

    all_base_pages = sorted(first_base_copies + [p.model_copy(deep=True) for p in rest_pages], key=lambda p: p.page_index)
    if resolved_src == "auto":
        resolved_src = resolve_source_lang(src_lang, [b.src_text for p in all_base_pages for b in p.blocks if b.src_text])
        ir.doc_meta.source_lang = resolved_src
    base_ir = IRDocument(
        schema_version="1.2",
        ir_kind="base_template",
        ir_revision=1,
        job_id=job_id,
        doc_meta=DocMeta(
            source_pdf="source_ref.pdf",
            clean_base_pdf="clean_base.pdf",
            source_lang=resolved_src,
            target_lang=None,
            preset=preset,
            page_count=page_count,
            pdf_info=pdf_info,
            preflight=doc_preflight,
        ),
        outlines=outlines,
        pages=all_base_pages,
    )
    ws.save_base_ir(base_ir)
    _save_parse_meta(ws.root, parse_key, original_filename, translate_images)

    for p in rest_pages:
        ir.pages[p.page_index] = p.model_copy(deep=True)
    bridge_b = _make_translate_bridge(
        on_event,
        lang=dst_lang,
        fast_start=True,
        total_pages=total_active,
        done_pages=done_pages,
        emit_pre_analyze=False,
    )
    await engine.translate_lang_async(
        ws.root,
        dst_lang,
        provider,
        user_glossary=user_glossary,
        on_event=bridge_b,
        enable_tier4_shorten=None,
        ir_in=ir,
        page_indices=set(rest_all),
        skip_prescan=True,
        run_post_finalize=True,
        save_ir=True,
        stats_in=shared_stats,
    )
    _emit_step(on_event, "ai_translate", "done", lang=dst_lang, fast_start=True, done=len(done_pages), total=total_active)
    _emit_step(on_event, "build_pdf", "done", lang=dst_lang, fast_start=True)
    return ir
