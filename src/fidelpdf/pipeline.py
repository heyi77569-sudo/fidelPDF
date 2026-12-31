"""FidelPDFEngine: 9-pass compiler pipeline orchestrator & incremental edit API."""

from __future__ import annotations

import asyncio
import gc
import os
import re
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

import pikepdf
import pypdfium2 as pdfium

from fidelpdf.canvas_ops import (
    PageHistoryStore,
    merge_blocks_on_page,
    page_base_signature,
    sample_block_bg_rgb,
    split_block_on_page,
    sync_pages_clean_base,
)
from fidelpdf.config import LLMConfig, LayoutConfig, TranslationConfig
from fidelpdf.errors import (
    ERR_BLOCK_LOCKED,
    ERR_BLOCK_NOT_FOUND,
    ERR_IR_CONFLICT,
    WARN_OVERFLOW,
    WARN_PAGE_TRANSLATE_FAILED,
    WARN_TRANSLATE_FALLBACK,
    FidelPDFError,
)
from fidelpdf.geometry import bbox_ioa, visual_dimensions
from fidelpdf.ir.schema import BlockStyle, DocMeta, IRDocument, ImageBlock, PageIR
from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.langs import resolve_source_lang
from fidelpdf.pdfium_guard import PDFIUM_LOCK
from fidelpdf.passes.pass0_gatekeeper import run_pass0_gatekeeper
from fidelpdf.passes.pass1_preflight import preflight_page
from fidelpdf.passes.pass2_parser import (
    FilledRect,
    annotate_block_backgrounds,
    parse_page_stream_and_layout,
)
from fidelpdf.passes.pass3_layout import finalize_cross_page_layout, rebuild_page_blocks
from fidelpdf.passes.pass4_guard import apply_pass4_guard
from fidelpdf.passes.pass5_clean_base import is_inline_underline_rect, rebuild_single_page_base, run_pass5_clean_base
from fidelpdf.passes.pass6_translator import (
    MockTranslatorProvider,
    OpenAICompatibleProvider,
    TranslatorProvider,
    retranslate_block_text,
    retranslate_page_blocks,
    run_pass6_translate,
    shorten_text_with_llm,
)
from fidelpdf.passes.pass7_typesetter import run_pass7_typeset, typeset_page_with_layout
from fidelpdf.passes.pass9_writer import run_pass9_write
from fidelpdf.tm_cache import CacheStats, TranslationMemoryStore
from fidelpdf.vision.layout_detector import detect_layout_pil, vision_layout_available
from fidelpdf.vision.ocr_inpaint import (
    extract_embedded_image_prose_blocks,
    extract_ocr_blocks_from_pil,
    extract_red_seal_overlay,
    ocr_render_scale,
    preprocess_photo_image,
    vision_ocr_available,
)


_PARTIAL_OCR_NON_LATIN_RE = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af"
    r"\u0400-\u04ff\u0600-\u06ff\u0590-\u05ff\u0e00-\u0e7f\u0900-\u097f\u0370-\u03ff]"
)
_PARTIAL_OCR_WORD_RE = re.compile(r"[A-Za-z]{3,}")
_BLOCK_ID_SUFFIX_RE = re.compile(r"_b(\d+)$")


def _next_block_idx(blocks: list[Any]) -> int:
    max_idx = len(blocks)
    for blk in blocks:
        m = _BLOCK_ID_SUFFIX_RE.search(getattr(blk, "id", "") or "")
        if m:
            max_idx = max(max_idx, int(m.group(1)))
    return max_idx + 1


def _should_upgrade_partial_ocr_page(
    ocr_blocks: list[Any],
    vector_blocks: list[Any],
    visible_non_ws_chars: int,
) -> bool:
    """True when a full-bleed page has sparse vector text but substantial uncovered image text."""
    uncovered_cnt = 0
    uncovered_chars = 0
    uncovered_non_latin = 0
    for ob in ocr_blocks:
        if getattr(ob, "locked", False):
            continue
        ob_box = getattr(ob, "src_bbox", None)
        if not ob_box or any(bbox_ioa(ob_box, vb.src_bbox) >= 0.25 for vb in vector_blocks):
            continue
        txt = re.sub(r"\s+", "", str(getattr(ob, "src_text", "") or ""))
        if len(txt) < 2:
            continue
        nl_cnt = len(_PARTIAL_OCR_NON_LATIN_RE.findall(txt))
        has_word = bool(_PARTIAL_OCR_WORD_RE.search(str(getattr(ob, "src_text", "") or "")))
        if nl_cnt == 0 and not has_word:
            continue
        uncovered_cnt += 1
        uncovered_chars += len(txt)
        uncovered_non_latin += nl_cnt
    return uncovered_cnt >= 3 and (
        uncovered_non_latin >= 12
        or (uncovered_chars >= 40 and uncovered_chars >= visible_non_ws_chars * 0.40)
    )


def parse_page_range(spec: Optional[str], page_count: int) -> Optional[set[int]]:
    """Parse 1-based range string like '1-3,5' into 0-based page indices."""
    if not spec or not spec.strip():
        return None
    pages: set[int] = set()
    for part in spec.split(","):
        p = part.strip()
        if not p:
            continue
        if "-" in p:
            a_s, b_s = p.split("-", 1)
            a = max(1, int(a_s))
            b = min(page_count, int(b_s))
            for k in range(a, b + 1):
                pages.add(k - 1)
        else:
            k = int(p)
            if 1 <= k <= page_count:
                pages.add(k - 1)
    return pages


def build_provider(
    provider_name: str = "openai",
    target_lang: str = "zh",
    model: Optional[str] = None,
    llm_config: Optional[LLMConfig] = None,
) -> TranslatorProvider:
    if provider_name == "mock":
        return MockTranslatorProvider(target_lang=target_lang)
    cfg = llm_config or LLMConfig.from_env()
    if model:
        cfg.model = model
    if not cfg.api_key:
        raise ValueError("Missing FIDELPDF_API_KEY / OPENAI_API_KEY for OpenAI-compatible provider")
    return OpenAICompatibleProvider(cfg)


EventCallback = Optional[Callable[[str, dict[str, Any]], Any]]

_UI_BLOCK_EXCLUDE = {
    "stream_op_refs": True,
    "protected_tokens": {"__all__": {"src_op_refs": True}},
}


def serialize_page_for_ui(page: PageIR) -> dict[str, Any]:
    return page.model_dump(exclude={"blocks": {"__all__": _UI_BLOCK_EXCLUDE}})


def serialize_ir_for_ui(ir: IRDocument) -> dict[str, Any]:
    return ir.model_dump(exclude={"pages": {"__all__": {"blocks": {"__all__": _UI_BLOCK_EXCLUDE}}}})


def _extract_pdf_info(source_ref_path: Path | str) -> dict[str, str]:
    pdf_info: dict[str, str] = {}
    try:
        with pikepdf.open(source_ref_path) as info_pdf:
            di = info_pdf.docinfo
            if di:
                for key in ("Title", "Subject", "Keywords", "Author"):
                    val = di.get(f"/{key}")
                    if val is not None:
                        s = str(val).strip()
                        if s:
                            pdf_info[key] = s
    except Exception:
        pass
    return pdf_info


class FidelPDFEngine:
    """High-level orchestrator for Pass 0..9, incremental patch_ir, and multi-language export."""

    def parse_pages_subset(
        self,
        ws: JobWorkspace,
        page_indices: list[int],
        target_pages: Optional[set[int]],
        *,
        vision_on: bool,
        ocr_on: bool,
        translate_images: Optional[bool] = None,
        custom_guard_patterns: Optional[list[str]] = None,
        chunked_execution: bool = False,
        on_page_parsed: Optional[Callable[[int, bool], Any]] = None,
    ) -> tuple[list[PageIR], int]:
        """Parse a specific list of 0-based page indices (Pass 1..4) with per-page progress."""
        pages_ir: list[PageIR] = []
        ocr_count = 0
        if not page_indices:
            return pages_ir, 0
        # Yield PDFIUM_LOCK every page when streaming progress so preview image renders never stall.
        batch_size = 1 if on_page_parsed is not None else (20 if chunked_execution else len(page_indices))
        src_str = str(ws.source_ref_path)

        for start in range(0, len(page_indices), max(1, batch_size)):
            chunk = page_indices[start : start + max(1, batch_size)]
            with PDFIUM_LOCK:
                with pikepdf.open(src_str) as pike_pdf:
                    pdfium_doc = pdfium.PdfDocument(src_str)
                    try:
                        for idx in chunk:
                            in_range = target_pages is None or idx in target_pages
                            p_page = pdfium_doc[idx]
                            pil_img = None
                            vis_regions = None
                            did_ocr = False
                            try:
                                preflight, image_blocks, mbox, cbox, rot = preflight_page(
                                    idx, pike_pdf.pages[idx], p_page, in_page_range=in_range
                                )
                                cbox_t = (cbox[0], cbox[1], cbox[2], cbox[3])
                                vw, vh = visual_dimensions(cbox_t, rot)
                                grids = []
                                blocks = []
                                if preflight.route_channel == "native_vector":
                                    filled_rects: list[FilledRect] = []
                                    chars, vectors = parse_page_stream_and_layout(
                                        pike_pdf.pages[idx],
                                        p_page,
                                        cbox_t,
                                        rot,
                                        filled_rects_out=filled_rects,
                                    )
                                    vis_regions = None
                                    pil_img = None
                                    has_prose_img = any(
                                        (ib.bbox[2] - ib.bbox[0]) >= 110.0 and (ib.bbox[3] - ib.bbox[1]) >= 55.0
                                        for ib in image_blocks
                                    )
                                    embed_flag = (
                                        bool(translate_images)
                                        if translate_images is not None
                                        else (os.getenv("FIDELPDF_EMBEDDED_IMAGE_OCR", "1") != "0")
                                    )
                                    embed_ocr_on = ocr_on and embed_flag and has_prose_img
                                    if vision_on or embed_ocr_on:
                                        r_scale = 2.0 if embed_ocr_on else 1.5
                                        bmp = p_page.render(scale=r_scale)
                                        try:
                                            pil_img = bmp.to_pil().convert("RGB")
                                        finally:
                                            bmp.close()
                                        if vision_on:
                                            vis_regions = detect_layout_pil(pil_img, vw, vh)
                                    grids, blocks = rebuild_page_blocks(
                                        idx,
                                        chars,
                                        vectors,
                                        visual_regions=vis_regions,
                                        page_size=(vw, vh),
                                    )
                                    annotate_block_backgrounds(blocks, filled_rects)
                                    # Clamp Pass 3 layout_bbox expansion so adjacent text never encroaches onto
                                    # inline raster icons or side avatars whose bbox sits outside src_bbox.
                                    page_area = max(vw * vh, 1.0)
                                    for ib in image_blocks:
                                        ix0, iy0, ix1, iy1 = ib.bbox
                                        if ((ix1 - ix0) * (iy1 - iy0)) >= 0.55 * page_area:
                                            continue
                                        for blk in blocks:
                                            if blk.locked or blk.source_layer != "vector_text":
                                                continue
                                            if min(blk.layout_bbox[3], iy1) - max(blk.layout_bbox[1], iy0) <= 1.0:
                                                continue
                                            if blk.src_bbox[2] <= ix0 + 1.5 and blk.layout_bbox[2] > ix0 - 2.0:
                                                blk.layout_bbox[2] = round(max(blk.src_bbox[2], ix0 - 2.0), 2)
                                            elif blk.src_bbox[0] >= ix1 - 1.5 and blk.layout_bbox[0] < ix1 + 2.0:
                                                blk.layout_bbox[0] = round(min(blk.src_bbox[0], ix1 + 2.0), 2)
                                    if embed_ocr_on and pil_img is not None:
                                        did_ocr = True
                                        ocr_extra = extract_embedded_image_prose_blocks(
                                            pil_img,
                                            idx,
                                            vw,
                                            vh,
                                            image_blocks,
                                            blocks,
                                            start_block_idx=_next_block_idx(blocks),
                                            allow_short_titles=bool(translate_images),
                                            visual_regions=vis_regions,
                                        )
                                        blocks.extend(ocr_extra)
                                    upgraded_to_ocr = False
                                    if (
                                        ocr_on
                                        and preflight.metrics.max_image_coverage >= 0.85
                                        and preflight.metrics.visible_non_ws_chars < 220
                                    ):
                                        bmp_p = p_page.render(scale=ocr_render_scale(vw, vh))
                                        try:
                                            raw_p = bmp_p.to_pil().convert("RGB")
                                        finally:
                                            bmp_p.close()
                                        photo_img, _skew_p = preprocess_photo_image(raw_p)
                                        vis_probe = detect_layout_pil(photo_img, vw, vh) if vision_on else None
                                        ocr_probe = extract_ocr_blocks_from_pil(
                                            photo_img,
                                            idx,
                                            vw,
                                            vh,
                                            visual_regions=vis_probe,
                                            source_layer="ocr_image",
                                            include_bg=True,
                                        )
                                        if _should_upgrade_partial_ocr_page(
                                            ocr_probe, blocks, preflight.metrics.visible_non_ws_chars
                                        ):
                                            upgraded_to_ocr = True
                                            preflight.page_type = "scan_or_image"
                                            preflight.route_channel = "ocr_inpainted"
                                            norm_box = [0.0, 0.0, round(vw, 2), round(vh, 2)]
                                            p_ir = PageIR(
                                                page_index=idx,
                                                width=round(vw, 2),
                                                height=round(vh, 2),
                                                media_box=list(norm_box),
                                                crop_box=list(norm_box),
                                                page_rotation=0,
                                                preflight=preflight,
                                                image_blocks=image_blocks,
                                                blocks=ocr_probe,
                                            )
                                            apply_pass4_guard(p_ir, [], custom_patterns=custom_guard_patterns)
                                            seal_rel = f"overlays/p{idx}_seal.png"
                                            if extract_red_seal_overlay(
                                                photo_img,
                                                vw,
                                                vh,
                                                ws.root / "overlays" / f"p{idx}_seal.png",
                                            ):
                                                p_ir.foreground_overlays.append(seal_rel)
                                        raw_p = None
                                        photo_img = None
                                        vis_probe = None
                                    if not upgraded_to_ocr:
                                        p_ir = PageIR(
                                            page_index=idx,
                                            width=round(vw, 2),
                                            height=round(vh, 2),
                                            media_box=mbox,
                                            crop_box=cbox,
                                            page_rotation=rot,
                                            preflight=preflight,
                                            image_blocks=image_blocks,
                                            table_grids=grids,
                                            blocks=blocks,
                                        )
                                        apply_pass4_guard(p_ir, chars, custom_patterns=custom_guard_patterns)
                                        p_ir.h_dividers = [
                                            [round(v.x0, 2), round((v.y0 + v.y1) * 0.5, 2), round(v.x1, 2)]
                                            for v in vectors
                                            if v.orientation == "H"
                                            and (v.x1 - v.x0) >= vw * 0.18
                                            and not is_inline_underline_rect(
                                                (v.x0, v.y0, v.x1, v.y1), p_ir, use_base_locked=True
                                            )
                                        ]
                                elif preflight.route_channel == "bypass_visual" and ocr_on:
                                    bmp = p_page.render(scale=ocr_render_scale(vw, vh))
                                    try:
                                        pil_img = bmp.to_pil().convert("RGB")
                                    finally:
                                        bmp.close()
                                    # Deterministic photo deskew/deshadow: the *same* function runs in
                                    # Pass 5 before inpainting, so OCR boxes and the erased raster stay
                                    # 100% pixel aligned.
                                    pil_img, _skew_deg = preprocess_photo_image(pil_img)
                                    vis_regions = detect_layout_pil(pil_img, vw, vh) if vision_on else None
                                    src_layer = "ocr_outlined" if preflight.page_type == "outlined_curves" else "ocr_image"
                                    ocr_blocks = extract_ocr_blocks_from_pil(
                                        pil_img,
                                        idx,
                                        vw,
                                        vh,
                                        source_layer=src_layer,
                                        visual_regions=vis_regions,
                                    )
                                    if any(not b.locked for b in ocr_blocks):
                                        preflight.route_channel = "ocr_inpainted"
                                        norm_box = [0.0, 0.0, round(vw, 2), round(vh, 2)]
                                        page_imgs = list(image_blocks)
                                        if vis_regions:
                                            page_area = max(vw * vh, 1.0)
                                            for vr in vis_regions:
                                                if (
                                                    getattr(vr, "label", "") in {"image", "chart", "seal", "header_image", "footer_image"}
                                                    and float(getattr(vr, "score", 0.0)) >= 0.45
                                                ):
                                                    area = max(0.0, (vr.bbox[2] - vr.bbox[0]) * (vr.bbox[3] - vr.bbox[1]))
                                                    if 64.0 <= area < 0.55 * page_area:
                                                        page_imgs.append(
                                                            ImageBlock(
                                                                id=f"p{idx}_vis_img{len(page_imgs) + 1}",
                                                                bbox=[round(float(v), 2) for v in vr.bbox],
                                                                z_index=1,
                                                                needs_ocr=False,
                                                            )
                                                        )
                                        p_ir = PageIR(
                                            page_index=idx,
                                            width=round(vw, 2),
                                            height=round(vh, 2),
                                            media_box=list(norm_box),
                                            crop_box=list(norm_box),
                                            page_rotation=0,
                                            preflight=preflight,
                                            image_blocks=page_imgs,
                                            blocks=ocr_blocks,
                                        )
                                        apply_pass4_guard(p_ir, [], custom_patterns=custom_guard_patterns)
                                        # Cut the red chop out of the inpainted raster so it can be
                                        # re-stamped above the translated glyphs at export time.
                                        seal_rel = f"overlays/p{idx}_seal.png"
                                        if extract_red_seal_overlay(
                                            pil_img,
                                            vw,
                                            vh,
                                            ws.root / "overlays" / f"p{idx}_seal.png",
                                        ):
                                            p_ir.foreground_overlays.append(seal_rel)
                                    else:
                                        p_ir = PageIR(
                                            page_index=idx,
                                            width=round(vw, 2),
                                            height=round(vh, 2),
                                            media_box=mbox,
                                            crop_box=cbox,
                                            page_rotation=rot,
                                            preflight=preflight,
                                            image_blocks=image_blocks,
                                        )
                                else:
                                    p_ir = PageIR(
                                        page_index=idx,
                                        width=round(vw, 2),
                                        height=round(vh, 2),
                                        media_box=mbox,
                                        crop_box=cbox,
                                        page_rotation=rot,
                                        preflight=preflight,
                                        image_blocks=image_blocks,
                                    )
                                if p_ir.preflight.route_channel == "ocr_inpainted":
                                    did_ocr = True
                                if did_ocr:
                                    ocr_count += 1
                                pages_ir.append(p_ir)
                            finally:
                                # Release per-page raster references eagerly: a 500+ page scan job
                                # otherwise keeps every full-page PIL image alive until the batch ends.
                                pil_img = None
                                vis_regions = None
                                p_page.close()
                    finally:
                        pdfium_doc.close()
            if on_page_parsed is not None:
                for p_done in pages_ir[-len(chunk) :]:
                    p_ocr = (
                        p_done.preflight.route_channel == "ocr_inpainted"
                        or any(b.source_layer in ("ocr_image", "ocr_outlined") for b in p_done.blocks)
                    )
                    on_page_parsed(p_done.page_index, p_ocr)
            if chunked_execution:
                gc.collect()
        return pages_ir, ocr_count

    def parse(
        self,
        input_pdf: Path | str,
        workspace_dir: Path | str,
        job_id: Optional[str] = None,
        src_lang: str = "auto",
        preset: str = "general",
        pages_spec: Optional[str] = None,
        custom_guard_patterns: Optional[list[str]] = None,
        on_event: EventCallback = None,
        use_vision_layout: Optional[bool] = None,
        use_vision_ocr: Optional[bool] = None,
        translate_images: Optional[bool] = None,
    ) -> IRDocument:
        jid = job_id or f"job_{uuid.uuid4().hex[:10]}"
        ws = JobWorkspace(workspace_dir)
        vision_on = (
            use_vision_layout
            if use_vision_layout is not None
            else (os.getenv("FIDELPDF_VISION_LAYOUT", "1") != "0")
        ) and vision_layout_available()
        ocr_on = (
            use_vision_ocr
            if use_vision_ocr is not None
            else (os.getenv("FIDELPDF_VISION_OCR", "1") != "0")
        ) and vision_ocr_available()
        if on_event:
            on_event("stage_changed", {"stage": "pass0_gatekeeper"})
        doc_preflight, outlines, page_count = run_pass0_gatekeeper(input_pdf, ws)
        target_pages = parse_page_range(pages_spec, page_count)

        if on_event:
            on_event("stage_changed", {"stage": "pass1_to_4_parse"})

        pages_ir, _ocr_cnt = self.parse_pages_subset(
            ws,
            list(range(page_count)),
            target_pages,
            vision_on=vision_on,
            ocr_on=ocr_on,
            translate_images=translate_images,
            custom_guard_patterns=custom_guard_patterns,
            chunked_execution=doc_preflight.chunked_execution,
        )

        finalize_cross_page_layout(pages_ir)
        # Resolve the source language once, here, so it never reaches a prompt as "auto".
        # The prompts no longer mention the source language at all, but the code is still
        # needed for the UI, the glossary direction and the same-language short circuit.
        resolved_src = resolve_source_lang(
            src_lang,
            [b.src_text for p in pages_ir for b in p.blocks if b.src_text],
        )
        if on_event:
            on_event("stage_changed", {"stage": "pass5_clean_base"})
        run_pass5_clean_base(ws.source_ref_path, ws.shared_clean_base_path, pages_ir)

        pdf_info = _extract_pdf_info(ws.source_ref_path)

        base_ir = IRDocument(
            schema_version="1.2",
            ir_kind="base_template",
            ir_revision=1,
            job_id=jid,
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
        return base_ir


    async def translate_lang_async(
        self,
        workspace_dir: Path | str,
        target_lang: str,
        provider: TranslatorProvider,
        user_glossary: Optional[dict[str, str]] = None,
        on_event: EventCallback = None,
        on_ir_init: Optional[Callable[[IRDocument], Any]] = None,
        enable_tier4_shorten: Optional[bool] = None,
        tm_path: Optional[Path | str] = None,
        cache_mode: Optional[str] = None,
        *,
        ir_in: Optional[IRDocument] = None,
        page_indices: Optional[set[int]] = None,
        skip_prescan: bool = False,
        run_post_finalize: bool = True,
        save_ir: bool = True,
        stats_in: Optional[CacheStats] = None,
    ) -> IRDocument:
        ws = JobWorkspace(workspace_dir)
        if ir_in is not None:
            ir = ir_in
        else:
            base_ir = ws.load_base_ir()
            ir = base_ir.derive_for_language(target_lang, user_glossary)
            if on_ir_init:
                on_ir_init(ir)
            ws.save_lang_ir(target_lang, ir)
        if on_event:
            on_event("stage_changed", {"stage": "pass6_translate", "lang": target_lang})

        tx_cfg = TranslationConfig.from_env()
        eff_tm_path = Path(tm_path) if tm_path is not None else tx_cfg.tm_path
        eff_cache_mode = (cache_mode if cache_mode is not None else tx_cfg.cache_mode) or "reuse"
        eff_cache_mode = eff_cache_mode.strip().lower()
        if eff_cache_mode not in ("reuse", "replay", "strict"):
            eff_cache_mode = "reuse"
        tm_store = TranslationMemoryStore(eff_tm_path) if eff_tm_path is not None else None
        stats = stats_in if stats_in is not None else CacheStats()

        def _on_page(p_idx: int) -> None:
            typeset_page_with_layout(ir.pages[p_idx])
            typeset_done_pages.add(p_idx)
            if on_event:
                ws.save_lang_ir(target_lang, ir)
                on_event(
                    "page_ready",
                    {"page_index": p_idx, "lang": target_lang, "page": serialize_page_for_ui(ir.pages[p_idx])},
                )

        try:
            typeset_done_pages: set[int] = set()
            max_conc = getattr(getattr(provider, "config", None), "max_concurrency", 8)
            await run_pass6_translate(
                ir,
                provider,
                user_glossary=user_glossary,
                cache_path=ws.root / "tx_cache.json",
                max_concurrency=max_conc,
                on_page_done=_on_page,
                on_stage=on_event,
                tm_store=tm_store,
                cache_mode=eff_cache_mode,
                stats=stats,
                page_indices=page_indices,
                skip_prescan=skip_prescan,
                run_post_finalize=run_post_finalize,
            )
            active_set = page_indices if page_indices is not None else {p.page_index for p in ir.pages}
            for p_idx, page in enumerate(ir.pages):
                if p_idx in active_set and p_idx not in typeset_done_pages:
                    typeset_page_with_layout(page)

            run_shorten = (
                enable_tier4_shorten
                if enable_tier4_shorten is not None
                else getattr(provider, "model_name", "") != "mock-deterministic"
            )
            layout_cfg = LayoutConfig.from_env()
            global_layout = layout_cfg.engine == "global" and layout_cfg.font_scale_sync != "off"
            if run_shorten:
                cands: list[tuple[tuple[int, float], Any, Any, float, float, bool]] = []
                for p in ir.pages:
                    if p.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
                        continue
                    for b in p.blocks:
                        if b.locked or not b.dst_text:
                            continue
                        tr = b.typeset_result
                        if tr is None:
                            continue
                        txt_s = b.dst_text.strip()
                        cjk_cnt = sum(1 for ch in txt_s if "\u4e00" <= ch <= "\u9fff")
                        bh = max((b.intent_bbox or b.layout_bbox)[3] - (b.intent_bbox or b.layout_bbox)[1], 8.0)
                        needed_h = len(tr.lines) * tr.fitted_font_size * tr.fitted_line_height
                        is_overflow = (
                            tr.escape in ("compress", "overflow")
                            if global_layout
                            else tr.warning == WARN_OVERFLOW
                        )
                        hz_val = float(getattr(tr, "horiz_scale", 100.0) or 100.0)
                        is_multi_latin = cjk_cnt == 0 and len(txt_s.split()) >= 2 and len(txt_s) >= 10
                        is_long_cjk = cjk_cnt > 0 and len(txt_s) >= 8
                        readability_squeeze = (
                            not is_overflow
                            and b.table_cell_ref is not None
                            and (is_multi_latin or is_long_cjk)
                            and (tr.fitted_font_size < b.style.font_size * 0.78 or hz_val < 85.0)
                        )
                        if is_overflow:
                            short_latin_cell = b.table_cell_ref is not None and cjk_cnt == 0 and len(txt_s) >= 7
                            if not short_latin_cell and ((cjk_cnt > 0 and len(b.dst_text) < 8) or (cjk_cnt == 0 and len(b.dst_text) < 18)):
                                continue
                            if global_layout or needed_h > bh * 1.20 or tr.fitted_font_size < b.style.font_size * 0.65:
                                cands.append(((1, needed_h / bh), p, b, bh, needed_h, False))
                        elif readability_squeeze:
                            prio = b.style.font_size / max(tr.fitted_font_size, 1.0)
                            cands.append(((0, prio), p, b, bh, needed_h, True))
                if cands:
                    cands.sort(key=lambda x: x[0], reverse=True)
                    dedup_groups: dict[tuple[str, str, int, int], list[tuple[Any, Any, float, float, bool]]] = {}
                    for _prio, p, b, bh, nh, is_sq in cands:
                        bw = max((b.intent_bbox or b.layout_bbox)[2] - (b.intent_bbox or b.layout_bbox)[0], 10.0)
                        gkey = (b.src_text, b.dst_text or "", round(bw / 6.0), round(bh / 4.0))
                        dedup_groups.setdefault(gkey, []).append((p, b, bh, nh, is_sq))
                    unique_groups = list(dedup_groups.values())[:20]
                    sem = asyncio.Semaphore(max(1, max_conc))
                    touched_pages: set[int] = set()

                    def _fits_now(b_obj: Any, text: str, bh_v: float, fs_v: float, lh_v: float) -> bool:
                        from fidelpdf.fonts.resolver import resolve_font
                        from fidelpdf.passes.pass7_typesetter import (
                            _needed_height,
                            _wrap_and_measure,
                            expand_display_tokens,
                        )

                        plain = "".join(v for k, v in expand_display_tokens(b_obj, text) if k == "text")
                        use_cond = bool(getattr(b_obj.typeset_result, "use_condensed", False))
                        spec = resolve_font(
                            b_obj.style.font_family,
                            b_obj.style.is_bold,
                            b_obj.style.is_italic,
                            plain or text,
                            condensed=use_cond,
                        )
                        bw = max((b_obj.intent_bbox or b_obj.layout_bbox)[2] - (b_obj.intent_bbox or b_obj.layout_bbox)[0], 10.0)
                        lines, _, max_lw = _wrap_and_measure(b_obj, spec, text, fs_v, 0.0, bw, allow_word_break=False)
                        w_lim = bw / 0.85 if (b_obj.table_cell_ref is not None and use_cond) else bw * 1.02
                        return _needed_height(len(lines), fs_v, lh_v) <= bh_v * 1.05 and max_lw <= w_lim

                    async def _shorten_group(members: list[tuple[Any, Any, float, float, bool]]) -> None:
                        _p0, b_obj, bh_v, nh_v, is_sq = members[0]
                        current = b_obj.dst_text or ""
                        original = current
                        tr0 = b_obj.typeset_result
                        if is_sq and not global_layout and tr0 is not None:
                            fit_fs = max(tr0.fitted_font_size, min(b_obj.style.font_size * 0.82, max(7.0, b_obj.style.font_size * 0.78)))
                            hz_r = float(getattr(tr0, "horiz_scale", 100.0) or 100.0) / 100.0
                            scale_need = min(0.75, tr0.fitted_font_size / max(fit_fs, 1.0), hz_r)
                            max_chars = max(6, int(len(current) * scale_need))
                        elif tr0 is not None and tr0.group_scale:
                            fit_fs = max(tr0.group_scale * float(b_obj.style.font_size), 4.0)
                            target_needed = len(tr0.lines) * fit_fs * (tr0.fitted_line_height if tr0 else max(b_obj.style.line_height, 1.05))
                            max_chars = max(10, int(len(current) * min(0.75, bh_v / max(target_needed, 1.0))))
                        else:
                            fit_fs = tr0.fitted_font_size if tr0 else b_obj.style.font_size
                            target_needed = len(tr0.lines) * fit_fs * (tr0.fitted_line_height if tr0 else max(b_obj.style.line_height, 1.05))
                            max_chars = max(10, int(len(current) * min(0.75, bh_v / max(target_needed, 1.0))))
                        fit_lh = tr0.fitted_line_height if tr0 else max(b_obj.style.line_height, 1.05)
                        box_w = max((b_obj.intent_bbox or b_obj.layout_bbox)[2] - (b_obj.intent_bbox or b_obj.layout_bbox)[0], 10.0)
                        for _round in range(2):
                            async with sem:
                                shortened = await shorten_text_with_llm(
                                    provider,
                                    b_obj.src_text,
                                    current,
                                    target_lang,
                                    max_chars,
                                    protected_tokens=b_obj.protected_tokens,
                                    box_w=box_w,
                                    box_h=bh_v,
                                    font_size=fit_fs,
                                    glossary=ir.doc_meta.glossary,
                                    do_not_translate=ir.doc_meta.do_not_translate,
                                    tm_store=tm_store,
                                    cache_mode=eff_cache_mode,
                                    stats=stats,
                                )
                            if not shortened or shortened == current or len(shortened) >= len(current):
                                break
                            current = shortened
                            if _fits_now(b_obj, current, bh_v, fit_fs, fit_lh):
                                break
                            max_chars = max(6 if is_sq else 8, int(len(current) * 0.85))
                        if current and current != original:
                            for p_m, b_m, _bh_m, _nh_m, _sq_m in members:
                                if b_m.dst_text_origin is None:
                                    b_m.dst_text_origin = original
                                b_m.llm_compressed = True
                                b_m.dst_text = current
                                for span in b_m.spans or []:
                                    span["dst_start"] = None
                                    span["dst_end"] = None
                                b_m.warnings = [w for w in b_m.warnings if w != WARN_OVERFLOW]
                                touched_pages.add(p_m.page_index)

                    await asyncio.gather(*(_shorten_group(grp) for grp in unique_groups))
                    sorted_touched = sorted(touched_pages)
                    for p_idx in sorted_touched:
                        typeset_page_with_layout(ir.pages[p_idx])
                    if sorted_touched and on_event:
                        ws.save_lang_ir(target_lang, ir)
                        for p_idx in sorted_touched:
                            on_event(
                                "page_ready",
                                {"page_index": p_idx, "lang": target_lang, "page": serialize_page_for_ui(ir.pages[p_idx])},
                            )

            get_usage = getattr(provider, "get_usage_summary", None)
            if callable(get_usage):
                stats.merge_usage(get_usage())
            ir.doc_meta.translation_stats = stats.to_dict()
        finally:
            if tm_store is not None:
                tm_store.close()

        if save_ir:
            ws.save_lang_ir(target_lang, ir)
        return ir

    def translate_lang(
        self,
        workspace_dir: Path | str,
        target_lang: str,
        provider: TranslatorProvider,
        user_glossary: Optional[dict[str, str]] = None,
        on_event: EventCallback = None,
        tm_path: Optional[Path | str] = None,
        cache_mode: Optional[str] = None,
    ) -> IRDocument:
        return asyncio.run(
            self.translate_lang_async(
                workspace_dir,
                target_lang,
                provider,
                user_glossary,
                on_event,
                tm_path=tm_path,
                cache_mode=cache_mode,
            )
        )

    def render(
        self,
        workspace_dir: Path | str,
        target_lang: str,
        output_path: Path | str,
        mode: str = "mono",
        slice_only: bool = False,
        encryption: Optional[dict[str, Any]] = None,
        on_event: EventCallback = None,
    ) -> Path:
        ws = JobWorkspace(workspace_dir)
        ir = ws.load_lang_ir(target_lang)
        if on_event:
            on_event("stage_changed", {"stage": "pass7_typeset"})
        run_pass7_typeset(ir)
        ws.save_lang_ir(target_lang, ir)

        if on_event:
            on_event("stage_changed", {"stage": "pass8_9_write"})
        base_path = ws.active_clean_base_path(ir)
        out = run_pass9_write(
            base_path,
            ws.source_ref_path,
            ir,
            output_path,
            mode=mode,
            slice_only=slice_only,
            encryption=encryption,
        )
        if on_event:
            on_event("job_completed", {"output_pdf": str(out), "lang": target_lang})
        return out

    def patch_ir(
        self,
        workspace_dir: Path | str,
        target_lang: str,
        expected_revision: Optional[int],
        block_patches: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Apply incremental UI edits with optimistic locking & <30ms CoW single-page lock-restore."""
        ws = JobWorkspace(workspace_dir)
        ir = ws.load_lang_ir(target_lang)
        if expected_revision is not None and ir.ir_revision != expected_revision:
            raise FidelPDFError(
                ERR_IR_CONFLICT,
                f"IR revision conflict: expected {expected_revision}, got {ir.ir_revision}",
                409,
            )
        if not block_patches:
            return {
                "ir_revision": ir.ir_revision,
                "base_pdf_updated": False,
                "clean_base_pdf": ir.doc_meta.clean_base_pdf,
                "updated_pages": [],
                "history": PageHistoryStore(ws, target_lang).meta(),
            }
        block_map = {blk.id: (page, blk) for page in ir.pages for blk in page.blocks}
        touched_pages: set[int] = set()
        lock_changed_pages: set[int] = set()
        before_snaps: dict[int, dict[str, Any]] = {}
        patch_labels: list[str] = []

        for patch in block_patches:
            bid = str(patch.get("id", ""))
            if bid not in block_map:
                raise FidelPDFError(ERR_BLOCK_NOT_FOUND, f"Block {bid} not found", 404)
            page, blk = block_map[bid]
            if page.page_index not in before_snaps:
                before_snaps[page.page_index] = page.model_dump()
            touched_pages.add(page.page_index)
            if patch.get("restore_initial"):
                snap = blk.initial_snapshot
                old_lock = blk.locked
                old_erased = bool(getattr(blk, "erased", False))
                if isinstance(snap, dict):
                    if "dst_text" in snap:
                        blk.dst_text = snap["dst_text"]
                    if isinstance(snap.get("layout_bbox"), list) and len(snap["layout_bbox"]) == 4:
                        blk.layout_bbox = [float(v) for v in snap["layout_bbox"]]
                    if "intent_bbox" in snap:
                        ib = snap["intent_bbox"]
                        blk.intent_bbox = [float(v) for v in ib] if isinstance(ib, list) and len(ib) == 4 else None
                    if isinstance(snap.get("style"), dict):
                        blk.style = BlockStyle.model_validate(snap["style"])
                    if isinstance(snap.get("spans"), list):
                        blk.spans = [dict(sp) for sp in snap["spans"]]
                    if "locked" in snap:
                        blk.locked = bool(snap["locked"])
                    blk.erased = bool(snap.get("erased", False))
                else:
                    blk.layout_bbox = list(blk.src_bbox)
                    blk.intent_bbox = None
                    blk.locked = bool(blk.base_locked)
                    blk.erased = False
                    blk.style.is_underline = False
                blk.custom_font_size = False
                blk.user_edited = False
                if blk.locked != old_lock or bool(blk.erased) != old_erased:
                    lock_changed_pages.add(page.page_index)
                patch_labels.append("还原最初")
                continue
            if blk.initial_snapshot is None:
                blk.initial_snapshot = {
                    "dst_text": blk.dst_text,
                    "layout_bbox": list(blk.layout_bbox),
                    "intent_bbox": list(blk.intent_bbox) if blk.intent_bbox else None,
                    "style": blk.style.model_dump(),
                    "spans": [dict(sp) for sp in (blk.spans or [])],
                    "locked": bool(blk.locked),
                    "erased": bool(getattr(blk, "erased", False)),
                }
            if "layout_bbox" in patch and isinstance(patch["layout_bbox"], list) and len(patch["layout_bbox"]) == 4:
                blk.layout_bbox = [float(v) for v in patch["layout_bbox"]]
                # A manual drag is the new intent; the solver must not re-measure against
                # the box the auto-fitter expanded earlier.
                blk.intent_bbox = [float(v) for v in blk.layout_bbox]
                blk.user_edited = True
            if "dst_text" in patch and patch["dst_text"] is not None:
                blk.dst_text = str(patch["dst_text"])
                blk.user_edited = True
            if "spans" in patch and isinstance(patch["spans"], list):
                txt_len = len(blk.dst_text if blk.dst_text is not None else blk.src_text)
                clean_spans: list[dict[str, Any]] = []
                for sp in patch["spans"]:
                    if not isinstance(sp, dict):
                        continue
                    try:
                        ds = max(0, min(txt_len, int(sp.get("dst_start", 0))))
                        de = max(0, min(txt_len, int(sp.get("dst_end", 0))))
                    except (TypeError, ValueError):
                        continue
                    if de <= ds:
                        continue
                    item: dict[str, Any] = {
                        "dst_start": ds,
                        "dst_end": de,
                        "is_bold": bool(sp.get("is_bold", blk.style.is_bold)),
                        "is_italic": bool(sp.get("is_italic", blk.style.is_italic)),
                    }
                    rgb_sp = sp.get("color_rgb")
                    if isinstance(rgb_sp, list) and len(rgb_sp) >= 3:
                        item["color_rgb"] = [max(0, min(255, int(v))) for v in rgb_sp[:3]]
                    else:
                        item["color_rgb"] = list(blk.style.color_rgb[:3])
                    if sp.get("font_size") is not None:
                        try:
                            item["font_size"] = max(4.0, min(120.0, round(float(sp["font_size"]), 2)))
                        except (TypeError, ValueError):
                            pass
                    clean_spans.append(item)
                clean_spans.sort(key=lambda s: s["dst_start"])
                blk.spans = clean_spans
                blk.user_edited = True
            if "font_size" in patch and patch["font_size"] is not None:
                blk.style.font_size = max(4.0, float(patch["font_size"]))
                blk.custom_font_size = True
                blk.user_edited = True
            if "line_height" in patch and patch["line_height"] is not None:
                blk.style.line_height = max(1.0, float(patch["line_height"]))
                blk.user_edited = True
            if "align" in patch and patch["align"] in ("left", "center", "right", "justify"):
                blk.style.align = patch["align"]
                blk.user_edited = True
            if "valign" in patch and patch["valign"] in ("top", "middle", "bottom"):
                blk.style.valign = patch["valign"]
                blk.user_edited = True
            if "rotation" in patch and patch["rotation"] is not None:
                try:
                    blk.rotation = round(float(patch["rotation"]), 2)
                    blk.user_edited = True
                except (TypeError, ValueError):
                    pass
            if "font_family" in patch and patch["font_family"] in ("sans", "serif", "mono"):
                blk.style.font_family = patch["font_family"]
                blk.user_edited = True
            if "is_bold" in patch and patch["is_bold"] is not None:
                blk.style.is_bold = bool(patch["is_bold"])
                for sp in blk.spans or []:
                    sp["is_bold"] = blk.style.is_bold
                blk.user_edited = True
            if "is_italic" in patch and patch["is_italic"] is not None:
                blk.style.is_italic = bool(patch["is_italic"])
                for sp in blk.spans or []:
                    sp["is_italic"] = blk.style.is_italic
                blk.user_edited = True
            if "is_underline" in patch and patch["is_underline"] is not None:
                blk.style.is_underline = bool(patch["is_underline"])
                blk.user_edited = True
            if "color_rgb" in patch and isinstance(patch["color_rgb"], list) and len(patch["color_rgb"]) >= 3:
                rgb = [max(0, min(255, int(v))) for v in patch["color_rgb"][:3]]
                blk.style.color_rgb = rgb
                blk.style.color_cmyk = None
                for sp in blk.spans or []:
                    sp["color_rgb"] = list(rgb)
                blk.user_edited = True
            if "bg_color_rgb" in patch:
                bg = patch["bg_color_rgb"]
                if bg is None:
                    blk.style.bg_color_rgb = None
                elif isinstance(bg, list) and len(bg) >= 3:
                    blk.style.bg_color_rgb = [max(0, min(255, int(v))) for v in bg[:3]]
                blk.user_edited = True
            if patch.get("reset_auto_fit"):
                blk.custom_font_size = False
                blk.user_edited = False
            if "locked" in patch and patch["locked"] is not None:
                new_lock = bool(patch["locked"])
                if new_lock != blk.locked:
                    blk.locked = new_lock
                    lock_changed_pages.add(page.page_index)
                if new_lock and getattr(blk, "erased", False):
                    blk.erased = False
                    lock_changed_pages.add(page.page_index)
                patch_labels.append("还原原图" if new_lock else "解锁编辑")
            if "erased" in patch and patch["erased"] is not None:
                new_erased = bool(patch["erased"])
                old_erased = bool(getattr(blk, "erased", False))
                if new_erased != old_erased:
                    blk.erased = new_erased
                    blk.user_edited = True
                    if new_erased and blk.locked:
                        blk.locked = False
                    lock_changed_pages.add(page.page_index)
                patch_labels.append("彻底擦除" if new_erased else "恢复译文")
            if not patch_labels:
                if "dst_text" in patch:
                    patch_labels.append("编辑译文")
                elif "layout_bbox" in patch:
                    patch_labels.append("调整位置")
                else:
                    patch_labels.append("修改样式")

        base_pdf_updated = sync_pages_clean_base(ws, target_lang, ir, lock_changed_pages)

        for p_idx in touched_pages:
            typeset_page_with_layout(ir.pages[p_idx])

        ws.save_lang_ir(target_lang, ir, expected_revision=expected_revision)
        hist_meta = PageHistoryStore(ws, target_lang).push(
            patch_labels[0] if len(block_patches) == 1 else f"批量{patch_labels[0]} ({len(block_patches)} 块)",
            before_snaps,
            {p_idx: ir.pages[p_idx].model_dump() for p_idx in touched_pages},
            affects_base=base_pdf_updated,
        )
        return {
            "ir_revision": ir.ir_revision,
            "base_pdf_updated": base_pdf_updated,
            "clean_base_pdf": ir.doc_meta.clean_base_pdf,
            "updated_pages": [serialize_page_for_ui(ir.pages[i]) for i in sorted(touched_pages)],
            "history": hist_meta,
        }

    async def retranslate_block_async(
        self,
        workspace_dir: Path | str,
        target_lang: str,
        block_id: str,
        instruction: str,
        provider: TranslatorProvider,
    ) -> dict[str, Any]:
        ws = JobWorkspace(workspace_dir)
        ir = ws.load_lang_ir(target_lang)
        tx_cfg = TranslationConfig.from_env()
        tm_store = TranslationMemoryStore(tx_cfg.tm_path) if tx_cfg.tm_path is not None else None
        try:
            for page in ir.pages:
                for blk in page.blocks:
                    if blk.id == block_id:
                        if blk.locked:
                            raise FidelPDFError(
                                ERR_BLOCK_LOCKED,
                                f"Block {block_id} is locked; unlock before retranslating",
                                400,
                            )
                        before_snap = {page.page_index: page.model_dump()}
                        if blk.initial_snapshot is None:
                            blk.initial_snapshot = {
                                "dst_text": blk.dst_text,
                                "layout_bbox": list(blk.layout_bbox),
                                "intent_bbox": list(blk.intent_bbox) if blk.intent_bbox else None,
                                "style": blk.style.model_dump(),
                                "spans": [dict(sp) for sp in (blk.spans or [])],
                                "locked": bool(blk.locked),
                                "erased": bool(getattr(blk, "erased", False)),
                            }
                        new_dst = await retranslate_block_text(
                            provider,
                            ir,
                            blk.src_text,
                            instruction=instruction,
                            protected_tokens=blk.protected_tokens,
                            tm_store=tm_store,
                            block_id=blk.id,
                            block_role=blk.block_type,
                        )
                        blk.dst_text = new_dst
                        blk.user_edited = True
                        if new_dst and new_dst.strip() != (blk.src_text or "").strip():
                            blk.warnings = [w for w in blk.warnings if w != WARN_TRANSLATE_FALLBACK]
                        typeset_page_with_layout(page)
                        ir.ir_revision += 1
                        ws.save_lang_ir(target_lang, ir)
                        hist_meta = PageHistoryStore(ws, target_lang).push(
                            "AI 重译",
                            before_snap,
                            {page.page_index: page.model_dump()},
                            affects_base=False,
                        )
                        return {
                            "ir_revision": ir.ir_revision,
                            "block": blk.model_dump(exclude=_UI_BLOCK_EXCLUDE),
                            "history": hist_meta,
                        }
        finally:
            if tm_store is not None:
                tm_store.close()
        raise FidelPDFError(ERR_BLOCK_NOT_FOUND, f"Block {block_id} not found", 404)

    async def retranslate_page_async(
        self,
        workspace_dir: Path | str,
        target_lang: str,
        page_index: int,
        provider: TranslatorProvider,
        instruction: str = "",
    ) -> dict[str, Any]:
        """Re-run translation for a single page, bypassing the stale failure disk cache."""
        ws = JobWorkspace(workspace_dir)
        ir = ws.load_lang_ir(target_lang)
        page = next((p for p in ir.pages if p.page_index == page_index), None)
        if page is None:
            raise FidelPDFError(
                ERR_BLOCK_NOT_FOUND,
                f"Page {page_index} out of range (0..{max(len(ir.pages) - 1, 0)})",
                404,
            )

        before_snap = {page.page_index: page.model_dump()}
        was_bypassed = bool(getattr(page, "page_bypass_original", False))
        if was_bypassed:
            page.page_bypass_original = False
        page.runtime_warnings = [w for w in page.runtime_warnings if w != WARN_PAGE_TRANSLATE_FAILED]
        for blk in page.blocks:
            blk.warnings = [w for w in blk.warnings if w != WARN_TRANSLATE_FALLBACK]

        tx_cfg = TranslationConfig.from_env()
        tm_store = TranslationMemoryStore(tx_cfg.tm_path) if tx_cfg.tm_path is not None else None
        try:
            max_conc = getattr(getattr(provider, "config", None), "max_concurrency", 8)
            await retranslate_page_blocks(
                ir, page, provider, instruction=instruction, max_concurrency=max_conc, tm_store=tm_store
            )
        finally:
            if tm_store is not None:
                tm_store.close()

        typeset_page_with_layout(page)
        base_updated = sync_pages_clean_base(ws, target_lang, ir, {page.page_index}) if was_bypassed else False
        ir.ir_revision += 1
        ws.save_lang_ir(target_lang, ir)
        hist_meta = PageHistoryStore(ws, target_lang).push(
            f"重译第 {page.page_index + 1} 页",
            before_snap,
            {page.page_index: page.model_dump()},
            affects_base=base_updated,
        )
        return {
            "ir_revision": ir.ir_revision,
            "base_pdf_updated": base_updated,
            "page": serialize_page_for_ui(page),
            "history": hist_meta,
        }

    def history_step(self, workspace_dir: Path | str, target_lang: str, direction: str) -> dict[str, Any]:
        """Apply one Undo or Redo step and rebuild affected CoW clean_base pages if needed."""
        ws = JobWorkspace(workspace_dir)
        ir = ws.load_lang_ir(target_lang)
        prev_sigs = {p.page_index: page_base_signature(p) for p in ir.pages}
        label, affected_pages, affects_base, hist_meta = PageHistoryStore(ws, target_lang).apply_step(ir, direction)
        base_changed = {
            p_idx for p_idx in affected_pages if prev_sigs.get(p_idx) != page_base_signature(ir.pages[p_idx])
        }
        if affects_base:
            base_changed.update(affected_pages)
        base_updated = sync_pages_clean_base(ws, target_lang, ir, base_changed) if base_changed else False
        for p_idx in affected_pages:
            if not getattr(ir.pages[p_idx], "page_bypass_original", False):
                typeset_page_with_layout(ir.pages[p_idx])
        ir.ir_revision += 1
        ws.save_lang_ir(target_lang, ir)
        return {
            "ir_revision": ir.ir_revision,
            "action_label": label,
            "base_pdf_updated": base_updated,
            "clean_base_pdf": ir.doc_meta.clean_base_pdf,
            "updated_pages": [serialize_page_for_ui(ir.pages[i]) for i in affected_pages],
            "history": hist_meta,
        }

    def sample_block_bg(
        self, workspace_dir: Path | str, target_lang: str, block_id: str, apply: bool = True
    ) -> dict[str, Any]:
        """Sample outer 3px background color around a block from source_ref and optionally apply as bg_color_rgb."""
        ws = JobWorkspace(workspace_dir)
        ir = ws.load_lang_ir(target_lang)
        for page in ir.pages:
            for blk in page.blocks:
                if blk.id == block_id:
                    rgb = sample_block_bg_rgb(ws, page, blk)
                    if not apply:
                        return {
                            "ir_revision": ir.ir_revision,
                            "sampled_rgb": rgb,
                            "history": PageHistoryStore(ws, target_lang).meta(),
                        }
                    before_snap = {page.page_index: page.model_dump()}
                    if blk.initial_snapshot is None:
                        blk.initial_snapshot = {
                            "dst_text": blk.dst_text,
                            "layout_bbox": list(blk.layout_bbox),
                            "intent_bbox": list(blk.intent_bbox) if blk.intent_bbox else None,
                            "style": blk.style.model_dump(),
                            "spans": [dict(sp) for sp in (blk.spans or [])],
                            "locked": bool(blk.locked),
                            "erased": bool(getattr(blk, "erased", False)),
                        }
                    blk.style.bg_color_rgb = rgb
                    blk.user_edited = True
                    typeset_page_with_layout(page)
                    ir.ir_revision += 1
                    ws.save_lang_ir(target_lang, ir)
                    hist_meta = PageHistoryStore(ws, target_lang).push(
                        "吸色遮底", before_snap, {page.page_index: page.model_dump()}, affects_base=False
                    )
                    return {
                        "ir_revision": ir.ir_revision,
                        "sampled_rgb": rgb,
                        "base_pdf_updated": False,
                        "updated_pages": [serialize_page_for_ui(page)],
                        "history": hist_meta,
                    }
        raise FidelPDFError(ERR_BLOCK_NOT_FOUND, f"Block {block_id} not found", 404)

    def set_page_mode(
        self, workspace_dir: Path | str, target_lang: str, page_index: int, bypass_original: bool
    ) -> dict[str, Any]:
        """Toggle whole-page original passthrough (no erasure, no translated overlay)."""
        ws = JobWorkspace(workspace_dir)
        ir = ws.load_lang_ir(target_lang)
        if page_index < 0 or page_index >= len(ir.pages):
            raise FidelPDFError(ERR_BLOCK_NOT_FOUND, f"Page {page_index} out of range", 404)
        page = ir.pages[page_index]
        before_snap = {page_index: page.model_dump()}
        page.page_bypass_original = bool(bypass_original)
        base_updated = sync_pages_clean_base(ws, target_lang, ir, {page_index})
        if not page.page_bypass_original:
            typeset_page_with_layout(page)
        ir.ir_revision += 1
        ws.save_lang_ir(target_lang, ir)
        hist_meta = PageHistoryStore(ws, target_lang).push(
            f"第 {page_index + 1} 页保留原稿" if page.page_bypass_original else f"第 {page_index + 1} 页恢复译文",
            before_snap,
            {page_index: page.model_dump()},
            affects_base=True,
        )
        return {
            "ir_revision": ir.ir_revision,
            "base_pdf_updated": base_updated,
            "clean_base_pdf": ir.doc_meta.clean_base_pdf,
            "updated_pages": [serialize_page_for_ui(page)],
            "history": hist_meta,
        }

    async def merge_blocks_async(
        self,
        workspace_dir: Path | str,
        target_lang: str,
        page_index: int,
        block_ids: list[str],
        retranslate: bool = True,
        instruction: str = "",
        provider: Optional[TranslatorProvider] = None,
    ) -> dict[str, Any]:
        ws = JobWorkspace(workspace_dir)
        ir, merged, base_updated, hist_meta = await merge_blocks_on_page(
            ws, target_lang, page_index, block_ids, retranslate=retranslate, instruction=instruction, provider=provider
        )
        return {
            "ir_revision": ir.ir_revision,
            "merged_block_id": merged.id,
            "base_pdf_updated": base_updated,
            "clean_base_pdf": ir.doc_meta.clean_base_pdf,
            "updated_pages": [serialize_page_for_ui(ir.pages[page_index])],
            "history": hist_meta,
        }

    async def split_block_async(
        self,
        workspace_dir: Path | str,
        target_lang: str,
        block_id: str,
        axis: str = "horizontal",
        split_pos_pt: Optional[float] = None,
        cursor_index: Optional[int] = None,
        retranslate: bool = False,
        instruction: str = "",
        provider: Optional[TranslatorProvider] = None,
    ) -> dict[str, Any]:
        ws = JobWorkspace(workspace_dir)
        ir, page_index, parts, base_updated, hist_meta = await split_block_on_page(
            ws,
            target_lang,
            block_id,
            axis=axis,
            split_pos_pt=split_pos_pt,
            cursor_index=cursor_index,
            retranslate=retranslate,
            instruction=instruction,
            provider=provider,
        )
        return {
            "ir_revision": ir.ir_revision,
            "block_ids": [b.id for b in parts],
            "base_pdf_updated": base_updated,
            "clean_base_pdf": ir.doc_meta.clean_base_pdf,
            "updated_pages": [serialize_page_for_ui(ir.pages[page_index])],
            "history": hist_meta,
        }

    def update_glossary(
        self,
        workspace_dir: Path | str,
        target_lang: str,
        glossary: dict[str, str],
    ) -> dict[str, Any]:
        """Sanitize and overwrite the document glossary, bumping ir_revision."""
        ws = JobWorkspace(workspace_dir)
        if ws.lang_ir_path(target_lang).is_file():
            ir = ws.load_lang_ir(target_lang)
        else:
            ir = ws.load_base_ir().derive_for_language(target_lang)
            ws.save_lang_ir(target_lang, ir)
        cleaned: dict[str, str] = {}
        for raw_k, raw_v in (glossary or {}).items():
            k = str(raw_k).strip()
            if not k:
                continue
            cleaned[k] = str(raw_v).strip()
        ir.doc_meta.glossary = cleaned
        ir.ir_revision += 1
        ws.save_lang_ir(target_lang, ir)
        return {"ir_revision": ir.ir_revision, "glossary": ir.doc_meta.glossary}

    def translate_pdf(
        self,
        input_pdf: Path | str,
        output_pdf: Path | str,
        workspace_dir: Path | str,
        src_lang: str = "auto",
        dst_lang: str = "zh",
        preset: str = "general",
        mode: str = "mono",
        pages_spec: Optional[str] = None,
        slice_only: bool = False,
        user_glossary: Optional[dict[str, str]] = None,
        provider_name: str = "openai",
        model: Optional[str] = None,
        encryption: Optional[dict[str, Any]] = None,
        on_event: EventCallback = None,
    ) -> Path:
        self.parse(input_pdf, workspace_dir, src_lang=src_lang, preset=preset, pages_spec=pages_spec, on_event=on_event)
        provider = build_provider(provider_name=provider_name, target_lang=dst_lang, model=model)
        self.translate_lang(workspace_dir, dst_lang, provider, user_glossary=user_glossary, on_event=on_event)
        return self.render(
            workspace_dir,
            dst_lang,
            output_pdf,
            mode=mode,
            slice_only=slice_only,
            encryption=encryption,
            on_event=on_event,
        )
