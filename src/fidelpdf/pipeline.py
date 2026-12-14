"""FidelPDFEngine: 9-pass compiler pipeline orchestrator & incremental edit API."""

from __future__ import annotations

import asyncio
import gc
import os
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

import pikepdf
import pypdfium2 as pdfium

from fidelpdf.config import LLMConfig, LayoutConfig
from fidelpdf.errors import (
    ERR_BLOCK_NOT_FOUND,
    WARN_OVERFLOW,
    WARN_PAGE_TRANSLATE_FAILED,
    WARN_TRANSLATE_FALLBACK,
    FidelPDFError,
)
from fidelpdf.geometry import visual_dimensions
from fidelpdf.ir.schema import DocMeta, IRDocument, ImageBlock, PageIR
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
from fidelpdf.vision.layout_detector import detect_layout_pil, vision_layout_available
from fidelpdf.vision.ocr_inpaint import (
    extract_embedded_image_prose_blocks,
    extract_ocr_blocks_from_pil,
    extract_red_seal_overlay,
    preprocess_photo_image,
    vision_ocr_available,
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


class FidelPDFEngine:
    """High-level orchestrator for Pass 0..9, incremental patch_ir, and multi-language export."""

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

        pages_ir: list[PageIR] = []
        batch_size = 20 if doc_preflight.chunked_execution else page_count
        src_str = str(ws.source_ref_path)

        for start in range(0, page_count, max(1, batch_size)):
            end = min(page_count, start + max(1, batch_size))
            with PDFIUM_LOCK:
                with pikepdf.open(src_str) as pike_pdf:
                    pdfium_doc = pdfium.PdfDocument(src_str)
                    try:
                        for idx in range(start, end):
                            in_range = target_pages is None or idx in target_pages
                            p_page = pdfium_doc[idx]
                            pil_img = None
                            vis_regions = None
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
                                    embed_ocr_on = (
                                        ocr_on
                                        and (os.getenv("FIDELPDF_EMBEDDED_IMAGE_OCR", "1") != "0")
                                        and has_prose_img
                                    )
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
                                        ocr_extra = extract_embedded_image_prose_blocks(
                                            pil_img,
                                            idx,
                                            vw,
                                            vh,
                                            image_blocks,
                                            blocks,
                                            start_block_idx=len(blocks) + 1,
                                        )
                                        blocks.extend(ocr_extra)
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
                                        and not is_inline_underline_rect((v.x0, v.y0, v.x1, v.y1), p_ir, use_base_locked=True)
                                    ]
                                elif preflight.route_channel == "bypass_visual" and ocr_on:
                                    bmp = p_page.render(scale=2.0)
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
                                pages_ir.append(p_ir)
                            finally:
                                # Release per-page raster references eagerly: a 500+ page scan job
                                # otherwise keeps every full-page PIL image alive until the batch ends.
                                pil_img = None
                                vis_regions = None
                                p_page.close()
                    finally:
                        pdfium_doc.close()
            if doc_preflight.chunked_execution:
                gc.collect()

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
    ) -> IRDocument:
        ws = JobWorkspace(workspace_dir)
        base_ir = ws.load_base_ir()
        ir = base_ir.derive_for_language(target_lang, user_glossary)
        if on_ir_init:
            on_ir_init(ir)
        ws.save_lang_ir(target_lang, ir)
        if on_event:
            on_event("stage_changed", {"stage": "pass6_translate", "lang": target_lang})

        def _on_page(p_idx: int) -> None:
            typeset_page_with_layout(ir.pages[p_idx])
            typeset_done_pages.add(p_idx)
            if on_event:
                on_event(
                    "page_ready",
                    {"page_index": p_idx, "lang": target_lang, "page": serialize_page_for_ui(ir.pages[p_idx])},
                )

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
        )
        for p_idx, page in enumerate(ir.pages):
            if p_idx not in typeset_done_pages:
                typeset_page_with_layout(page)

        run_shorten = (
            enable_tier4_shorten
            if enable_tier4_shorten is not None
            else getattr(provider, "model_name", "") != "mock-deterministic"
        )
        layout_cfg = LayoutConfig.from_env()
        global_layout = layout_cfg.engine == "global" and layout_cfg.font_scale_sync != "off"
        if run_shorten:
            cands: list[tuple[float, Any, Any, float, float]] = []
            for p in ir.pages:
                if p.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
                    continue
                for b in p.blocks:
                    if b.locked or not b.dst_text:
                        continue
                    cjk_cnt = sum(1 for ch in b.dst_text if "\u4e00" <= ch <= "\u9fff")
                    if (cjk_cnt > 0 and len(b.dst_text) < 8) or (cjk_cnt == 0 and len(b.dst_text) < 18):
                        continue
                    tr = b.typeset_result
                    if tr is None:
                        continue
                    if global_layout:
                        # The global solver already decided which blocks need compression;
                        # do not second-guess it with the legacy overflow heuristic.
                        if tr.escape not in ("compress", "overflow"):
                            continue
                    elif tr.warning != WARN_OVERFLOW:
                        continue
                    bh = max((b.intent_bbox or b.layout_bbox)[3] - (b.intent_bbox or b.layout_bbox)[1], 8.0)
                    needed_h = len(tr.lines) * tr.fitted_font_size * tr.fitted_line_height
                    if global_layout or needed_h > bh * 1.20 or tr.fitted_font_size < b.style.font_size * 0.65:
                        cands.append((needed_h / bh, p, b, bh, needed_h))
            if cands:
                cands.sort(key=lambda x: x[0], reverse=True)
                sem = asyncio.Semaphore(max(1, max_conc))
                touched_pages: set[int] = set()

                def _fits_now(b_obj: Any, text: str, bh_v: float, fs_v: float, lh_v: float) -> bool:
                    from fidelpdf.fonts.resolver import resolve_font
                    from fidelpdf.passes.pass7_typesetter import (
                        _needed_height,
                        expand_display_tokens,
                        wrap_block_lines,
                    )

                    plain = "".join(v for k, v in expand_display_tokens(b_obj, text) if k == "text")
                    spec = resolve_font(
                        b_obj.style.font_family,
                        b_obj.style.is_bold,
                        b_obj.style.is_italic,
                        plain or text,
                    )
                    bw = max((b_obj.intent_bbox or b_obj.layout_bbox)[2] - (b_obj.intent_bbox or b_obj.layout_bbox)[0], 10.0)
                    lines, _ = wrap_block_lines(b_obj, spec, text, fs_v, 0.0, bw)
                    return _needed_height(len(lines), fs_v, lh_v) <= bh_v * 1.05

                async def _shorten_one(p_obj: Any, b_obj: Any, bh_v: float, nh_v: float) -> None:
                    current = b_obj.dst_text or ""
                    original = current
                    tr0 = b_obj.typeset_result
                    # Escape blocks keep their own (smaller) fitted size; the group target is
                    # what compression has to satisfy, otherwise one round looks "fits" while
                    # the solver still escapes.
                    if tr0 is not None and tr0.group_scale:
                        fit_fs = max(tr0.group_scale * float(b_obj.style.font_size), 4.0)
                    else:
                        fit_fs = tr0.fitted_font_size if tr0 else b_obj.style.font_size
                    fit_lh = tr0.fitted_line_height if tr0 else max(b_obj.style.line_height, 1.05)
                    box_w = max((b_obj.intent_bbox or b_obj.layout_bbox)[2] - (b_obj.intent_bbox or b_obj.layout_bbox)[0], 10.0)
                    # Compress against the group target's height, not the escape block's
                    # already-shrunk fitted height.
                    target_needed = len(tr0.lines) * fit_fs * fit_lh if tr0 else nh_v
                    max_chars = max(10, int(len(current) * min(0.75, bh_v / max(target_needed, 1.0))))
                    # D9: compress -> re-measure -> compress again (at most two rounds).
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
                            )
                        if not shortened or shortened == current or len(shortened) >= len(current):
                            break
                        current = shortened
                        if _fits_now(b_obj, current, bh_v, fit_fs, fit_lh):
                            break
                        max_chars = max(8, int(len(current) * 0.85))
                    if current and current != original:
                        if b_obj.dst_text_origin is None:
                            b_obj.dst_text_origin = original
                        b_obj.llm_compressed = True
                        b_obj.dst_text = current
                        # Rewriting the text invalidates the old span offsets; clearing them
                        # makes Pass 7 fall back to the block's default style instead of
                        # slicing the new text at stale positions.
                        for span in b_obj.spans or []:
                            span["dst_start"] = None
                            span["dst_end"] = None
                        b_obj.warnings = [w for w in b_obj.warnings if w != WARN_OVERFLOW]
                        touched_pages.add(p_obj.page_index)

                await asyncio.gather(*(_shorten_one(p, b, bh, nh) for _, p, b, bh, nh in cands[:20]))
                for p_idx in sorted(touched_pages):
                    typeset_page_with_layout(ir.pages[p_idx])

        ws.save_lang_ir(target_lang, ir)
        return ir

    def translate_lang(
        self,
        workspace_dir: Path | str,
        target_lang: str,
        provider: TranslatorProvider,
        user_glossary: Optional[dict[str, str]] = None,
        on_event: EventCallback = None,
    ) -> IRDocument:
        return asyncio.run(
            self.translate_lang_async(workspace_dir, target_lang, provider, user_glossary, on_event)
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
        block_map = {blk.id: (page, blk) for page in ir.pages for blk in page.blocks}
        touched_pages: set[int] = set()
        lock_changed_pages: set[int] = set()

        for patch in block_patches:
            bid = str(patch.get("id", ""))
            if bid not in block_map:
                raise FidelPDFError(ERR_BLOCK_NOT_FOUND, f"Block {bid} not found", 404)
            page, blk = block_map[bid]
            touched_pages.add(page.page_index)
            if "layout_bbox" in patch and isinstance(patch["layout_bbox"], list) and len(patch["layout_bbox"]) == 4:
                blk.layout_bbox = [float(v) for v in patch["layout_bbox"]]
                # A manual drag is the new intent; the solver must not re-measure against
                # the box the auto-fitter expanded earlier.
                blk.intent_bbox = [float(v) for v in blk.layout_bbox]
                blk.user_edited = True
            if "dst_text" in patch and patch["dst_text"] is not None:
                blk.dst_text = str(patch["dst_text"])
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
            if patch.get("reset_auto_fit"):
                blk.custom_font_size = False
                blk.user_edited = False
            if "locked" in patch and patch["locked"] is not None:
                new_lock = bool(patch["locked"])
                if new_lock != blk.locked:
                    blk.locked = new_lock
                    lock_changed_pages.add(page.page_index)

        base_pdf_updated = False
        if lock_changed_pages:
            for p_idx in sorted(lock_changed_pages):
                p_ir = ir.pages[p_idx]
                p_ir.has_custom_lock_override = any(b.locked != b.base_locked for b in p_ir.blocks)
            if any(p.has_custom_lock_override for p in ir.pages):
                target_base = ws.ensure_lang_clean_base(target_lang, ir)
                for p_idx in sorted(lock_changed_pages):
                    rebuild_single_page_base(ws.source_ref_path, target_base, ir.pages[p_idx])
            else:
                ws.revert_lang_clean_base_if_clean(target_lang, ir)
                if ws.lang_clean_base_path(target_lang).exists():
                    for p_idx in sorted(lock_changed_pages):
                        rebuild_single_page_base(ws.source_ref_path, ws.lang_clean_base_path(target_lang), ir.pages[p_idx])
            base_pdf_updated = True

        for p_idx in touched_pages:
            typeset_page_with_layout(ir.pages[p_idx])

        ws.save_lang_ir(target_lang, ir, expected_revision=expected_revision)
        return {
            "ir_revision": ir.ir_revision,
            "base_pdf_updated": base_pdf_updated,
            "clean_base_pdf": ir.doc_meta.clean_base_pdf,
            "updated_pages": [serialize_page_for_ui(ir.pages[i]) for i in sorted(touched_pages)],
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
        for page in ir.pages:
            for blk in page.blocks:
                if blk.id == block_id:
                    new_dst = await retranslate_block_text(provider, ir, blk.src_text, instruction=instruction)
                    blk.dst_text = new_dst
                    blk.user_edited = True
                    typeset_page_with_layout(page)
                    ir.ir_revision += 1
                    ws.save_lang_ir(target_lang, ir)
                    return {"ir_revision": ir.ir_revision, "block": blk.model_dump(exclude=_UI_BLOCK_EXCLUDE)}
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

        page.runtime_warnings = [w for w in page.runtime_warnings if w != WARN_PAGE_TRANSLATE_FAILED]
        for blk in page.blocks:
            blk.warnings = [w for w in blk.warnings if w != WARN_TRANSLATE_FALLBACK]

        max_conc = getattr(getattr(provider, "config", None), "max_concurrency", 8)
        await retranslate_page_blocks(ir, page, provider, instruction=instruction, max_concurrency=max_conc)

        typeset_page_with_layout(page)
        ir.ir_revision += 1
        ws.save_lang_ir(target_lang, ir)
        return {"ir_revision": ir.ir_revision, "page": serialize_page_for_ui(page)}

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
