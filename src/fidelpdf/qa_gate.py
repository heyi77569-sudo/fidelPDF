"""Automated CI QA Gate evaluating clean_base ghosts, layout overlaps, and real rendered PDFium charboxes."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal, Optional

import pikepdf
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
from pydantic import BaseModel, Field

from fidelpdf.errors import WARN_OVERFLOW, WARN_TERM_MISS, WARN_TRANSLATE_FALLBACK
from fidelpdf.fonts.resolver import resolve_font
from fidelpdf.geometry import pdf_to_visual_bbox
from fidelpdf.ir.schema import IRDocument, PageIR
from fidelpdf.langs import is_cjk_target
from fidelpdf.passes.outlined_ink import ink_erase_gate_pages
from fidelpdf.passes.pass7_typesetter import _wrap_and_measure, expand_display_tokens
from fidelpdf.pdfium_guard import PDFIUM_LOCK


class PageQAMetrics(BaseModel):
    page_index: int
    route_channel: str
    blocks_total: int = 0
    blocks_unlocked: int = 0
    ghost_chars: int = 0
    layout_box_overlaps: int = 0
    rendered_glyph_collisions: int = 0
    width_oob_blocks: int = 0
    overflow_blocks: int = 0
    fallback_blocks: int = 0
    min_font_scale: float = 1.0
    # Pixel-level ghost gate: blocks whose ink did not move between source and clean base.
    ink_stalled_blocks: int = 0
    ink_blocks_checked: int = 0
    # Missing-glyph (.notdef / <0000>) count emitted by /FidelF* overlay runs.
    tofu_glyphs: int = 0
    # Extended fidelity detectors (FIX-028, FIX-037).
    inverted_layout_boxes: int = 0
    wrong_script_blocks: int = 0
    ghost_underscore_blocks: int = 0
    locked_translatable_blocks: int = 0
    duplicate_block_ids: int = 0
    term_miss_blocks: int = 0
    compressed_blocks: int = 0
    erased_rule_ratio: float = 0.0
    scan_luma_drift: float = 0.0


class DocQAReport(BaseModel):
    pdf_name: str
    lang: str
    pages_evaluated: int = 0
    total_ghost_chars: int = 0
    ghost_pages: int = 0
    total_layout_overlaps: int = 0
    total_rendered_collisions: int = 0
    total_width_oob: int = 0
    total_overflow_blocks: int = 0
    total_fallback_blocks: int = 0
    # Outlined-copy (vector glyph) residual blocks found by the pixel gate; independent of the
    # text-layer ghost count above, which is blind to non-painting text layers.
    total_ink_stalled_blocks: int = 0
    ink_stalled_pages: int = 0
    total_tofu_glyphs: int = 0
    total_inverted_boxes: int = 0
    total_wrong_script_blocks: int = 0
    total_ghost_underscore_blocks: int = 0
    total_locked_translatable_blocks: int = 0
    total_duplicate_block_ids: int = 0
    total_term_miss_blocks: int = 0
    total_compressed_blocks: int = 0
    max_erased_rule_ratio: float = 0.0
    max_scan_luma_drift: float = 0.0
    # 源稿**自身**就有的缺陷。真实语料里有排版本就重叠的原件
    # （`sgs_sds_cr_target_en_de_dual_side.pdf` 源稿自身 1,634 处碰撞，翻译后反而只有
    # 703 处）。把它们算成翻译缺陷会让门禁对「原稿坏」的文档永远报警，也会让 A/B 报告
    # 里那些 +8 / +3 的微小差异看起来像退化。
    source_rendered_collisions: int = 0
    source_width_oob: int = 0
    min_font_scale: float = 1.0
    # Global type-scale solver telemetry (docs/TYPE_SCALE_SOLVER.md). Zero when the legacy
    # engine is active, so old reports stay comparable.
    scale_groups: int = 0
    group_scale_variance: float = 0.0
    escape_compress_blocks: int = 0
    escape_overflow_blocks: int = 0
    # Wave 3 G4: size/time budget telemetry (backward compatible defaults).
    source_size_bytes: int = 0
    output_size_bytes: int = 0
    size_ratio: float = 0.0
    parse_seconds: float = 0.0
    parse_sec_per_page: float = 0.0
    passed: bool = True
    verdict: Literal["deliverable", "needs_review", "failed"] = "deliverable"
    review_blocks: list[str] = Field(default_factory=list)
    pages: list[PageQAMetrics] = Field(default_factory=list)


def _file_size_bytes(path: Path | str) -> int:
    """Return file size in bytes, or 0 when the path is missing/unreadable."""
    try:
        return int(Path(path).stat().st_size)
    except OSError:
        return 0


def _extract_charboxes(
    pdf_path: Path,
    page_crop_rot: dict[int, tuple[tuple[float, float, float, float], int]],
) -> dict[int, list[tuple[float, float, float, float, str, int]]]:
    out: dict[int, list[tuple[float, float, float, float, str, int]]] = {}
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            for p_idx, (cbox, rot) in page_crop_rot.items():
                if p_idx < 0 or p_idx >= len(doc):
                    out[p_idx] = []
                    continue
                page = doc[p_idx]
                try:
                    tp = page.get_textpage()
                    try:
                        chars: list[tuple[float, float, float, float, str, int]] = []
                        n_chars = tp.count_chars()
                        for i in range(n_chars):
                            uni = pdfium_raw.FPDFText_GetUnicode(tp.raw, i)
                            ch = chr(uni) if uni > 0 else ""
                            if not ch or ch.isspace():
                                continue
                            vb = pdf_to_visual_bbox(tp.get_charbox(i), cbox, rot)
                            chars.append((vb[0], vb[1], vb[2], vb[3], ch, i))
                        out[p_idx] = chars
                    finally:
                        tp.close()
                finally:
                    page.close()
        finally:
            doc.close()
    return out


def _point_in_box(cx: float, cy: float, box: list[float], pad: float) -> bool:
    return (box[0] - pad) <= cx <= (box[2] + pad) and (box[1] - pad) <= cy <= (box[3] + pad)


def _count_ghost_chars(chars: list[tuple[float, float, float, float, str, int]], page: PageIR) -> int:
    unlocked_boxes = [b.src_bbox for b in page.blocks if not b.locked]
    locked_boxes = [b.src_bbox for b in page.blocks if b.locked]
    if not unlocked_boxes:
        return 0
    ghosts = 0
    for x0, y0, x1, y1, ch, _ in chars:
        if not ch.isalnum():
            continue
        cx, cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
        if any(_point_in_box(cx, cy, lb, 2.0) for lb in locked_boxes):
            continue
        if any(_point_in_box(cx, cy, ub, 1.0) for ub in unlocked_boxes):
            ghosts += 1
    return ghosts


def _count_layout_overlaps(page: PageIR) -> int:
    boxes = [b.layout_bbox for b in page.blocks if not b.locked]
    cnt = 0
    for i in range(len(boxes)):
        ax0, ay0, ax1, ay1 = boxes[i]
        for j in range(i + 1, len(boxes)):
            bx0, by0, bx1, by1 = boxes[j]
            if min(ax1, bx1) - max(ax0, bx0) > 2.0 and min(ay1, by1) - max(ay0, by0) > 2.0:
                cnt += 1
    return cnt


def _count_rendered_collisions(chars: list[tuple[float, float, float, float, str, int]], page: PageIR) -> int:
    locked_boxes = [b.src_bbox for b in page.blocks if b.locked]
    filt = [(x0, y0, x1, y1, idx) for x0, y0, x1, y1, _, idx in chars if (x1 - x0) >= 1.5 and (y1 - y0) >= 2.0]
    filt.sort(key=lambda c: c[1])
    cnt = 0
    n = len(filt)
    for i in range(n):
        ax0, ay0, ax1, ay1, ia = filt[i]
        acx, acy = (ax0 + ax1) * 0.5, (ay0 + ay1) * 0.5
        a_area = max((ax1 - ax0) * (ay1 - ay0), 1e-3)
        for j in range(i + 1, n):
            bx0, by0, bx1, by1, ib = filt[j]
            if by0 >= ay1:
                break
            if abs(ia - ib) <= 4:
                continue
            ov_w = min(ax1, bx1) - max(ax0, bx0)
            ov_h = min(ay1, by1) - max(ay0, by0)
            if ov_w < 1.5 or ov_h < 2.0:
                continue
            b_area = max((bx1 - bx0) * (by1 - by0), 1e-3)
            if (ov_w * ov_h) / min(a_area, b_area) < 0.30:
                continue
            bcx, bcy = (bx0 + bx1) * 0.5, (by0 + by1) * 0.5
            if any(_point_in_box(acx, acy, lb, 2.0) and _point_in_box(bcx, bcy, lb, 2.0) for lb in locked_boxes):
                continue
            cnt += 1
    return cnt


def _count_width_oob(page: PageIR) -> int:
    oob = 0
    for blk in page.blocks:
        if blk.locked or blk.typeset_result is None:
            continue
        txt = blk.dst_text if blk.dst_text is not None else blk.src_text
        if not txt or not txt.strip():
            continue
        plain = "".join(v for k, v in expand_display_tokens(blk, txt) if k == "text")
        tr = blk.typeset_result
        spec = resolve_font(
            blk.style.font_family,
            blk.style.is_bold,
            blk.style.is_italic,
            plain or txt,
            condensed=bool(getattr(tr, "use_condensed", False)),
        )
        box_w = max(blk.layout_bbox[2] - blk.layout_bbox[0], 10.0)
        _, _, max_lw = _wrap_and_measure(
            blk,
            spec,
            txt,
            tr.fitted_font_size,
            tr.letter_spacing,
            box_w,
            allow_word_break=True,
        )
        eff_lw = max_lw * (float(getattr(tr, "horiz_scale", 100.0) or 100.0) / 100.0)
        if eff_lw > box_w * 1.03 + 2.0:
            oob += 1
    return oob


_FIDEL_TOFU_RUN_RE = re.compile(rb"/FidelF\d+\s+1\s+Tf\b.*?\[(.*?)\]\s*TJ", re.S)
_KEEP_RE = re.compile(r"\{\{KEEP_\d+\}\}")
_CJK_KANA_HANGUL_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_KANA_HANGUL_RE = re.compile(r"[\u3040-\u30ff\uac00-\ud7af]")
_GHOST_UNDERSCORE_RE = re.compile(r"_{6,}")


def _count_inverted_layout_boxes(page: PageIR) -> int:
    """Count unlocked blocks with collapsed or inverted layout_bbox (x1 <= x0 or y1 <= y0)."""
    cnt = 0
    for blk in page.blocks:
        if blk.locked or len(blk.layout_bbox) < 4:
            continue
        if blk.layout_bbox[2] <= blk.layout_bbox[0] or blk.layout_bbox[3] <= blk.layout_bbox[1]:
            cnt += 1
    return cnt


def _count_wrong_script_blocks(page: PageIR, target_lang: Optional[str]) -> int:
    """Count unlocked translated blocks containing source-script contamination."""
    if not target_lang:
        return 0
    tgt = target_lang.lower()
    non_cjk = not is_cjk_target(tgt)
    is_zh = tgt.startswith("zh")
    if not non_cjk and not is_zh:
        return 0
    cnt = 0
    for blk in page.blocks:
        if blk.locked:
            continue
        dst = (blk.dst_text or "").strip()
        if not dst or dst.startswith("[") or WARN_TRANSLATE_FALLBACK in blk.warnings or dst == (blk.src_text or "").strip():
            continue
        cleaned = _KEEP_RE.sub(" ", dst)
        if non_cjk and _CJK_KANA_HANGUL_RE.search(cleaned):
            cnt += 1
        elif is_zh and _KANA_HANGUL_RE.search(cleaned):
            cnt += 1
    return cnt


def _count_ghost_underscore_blocks(page: PageIR) -> int:
    """Count unlocked OCR blocks containing synthetic fill-blank underscores (`______`)."""
    cnt = 0
    for blk in page.blocks:
        if blk.locked or blk.source_layer not in ("ocr_image", "ocr_outlined"):
            continue
        raw = blk.raw_src_text or ""
        dst = blk.dst_text or ""
        if _GHOST_UNDERSCORE_RE.search(raw) or _GHOST_UNDERSCORE_RE.search(dst):
            cnt += 1
    return cnt


_LATIN_WORD_QA_RE = re.compile(r"[A-Za-zÀ-ÿ]{2,}")
_PAGE_NUM_ONLY_QA_RE = re.compile(r"^\s*[-–—]?\s*\d{1,5}\s*[-–—]?\s*$")


def _count_locked_translatable_blocks(page: PageIR) -> int:
    """Count OCR blocks mistakenly locked while carrying translatable CJK or multi-word Latin text."""
    if page.preflight.route_channel != "ocr_inpainted":
        return 0
    cnt = 0
    for blk in page.blocks:
        if not blk.locked or blk.block_type in ("display_math", "header", "footer"):
            continue
        txt = (blk.src_text or "").strip()
        if not txt or _PAGE_NUM_ONLY_QA_RE.match(txt):
            continue
        rgb = blk.style.color_rgb or [0, 0, 0]
        if blk.base_locked and len(txt) <= 8 and len(rgb) >= 3 and rgb[0] >= 145 and (rgb[0] - max(rgb[1], rgb[2])) >= 45:
            continue
        cjk_hits = len(_CJK_KANA_HANGUL_RE.findall(txt))
        latin_words = _LATIN_WORD_QA_RE.findall(txt)
        ascii_letters = sum(1 for ch in txt if ch.isascii() and ch.isalpha())
        if cjk_hits >= 2 or (len(latin_words) >= 2 and ascii_letters >= 8):
            cnt += 1
    return cnt


def _count_duplicate_block_ids(page: PageIR) -> int:
    """Count duplicate block IDs within a single page (must always be 0)."""
    return len(page.blocks) - len({b.id for b in page.blocks})


def _evaluate_ocr_pixel_fidelity(
    source_pdf: Path | str,
    clean_base_pdf: Path | str,
    pages: list[PageIR],
    scale: Optional[float] = None,
) -> dict[int, tuple[float, float]]:
    """Measure `(erased_rule_ratio, scan_luma_drift)` between source and clean_base on OCR pages."""
    ocr_pages = [p for p in pages if p.preflight.route_channel == "ocr_inpainted"]
    if not ocr_pages:
        return {}
    import cv2
    import numpy as np

    from fidelpdf.vision.ocr_inpaint import _build_external_rule_preserve_mask, ocr_render_scale

    out: dict[int, tuple[float, float]] = {}
    with PDFIUM_LOCK:
        src_doc = pdfium.PdfDocument(str(source_pdf))
        cln_doc = pdfium.PdfDocument(str(clean_base_pdf))
        try:
            for p in ocr_pages:
                if p.page_index < 0 or p.page_index >= len(src_doc) or p.page_index >= len(cln_doc):
                    continue
                p_scale = scale if scale is not None else ocr_render_scale(p.width, p.height)
                sb = src_doc[p.page_index].render(scale=p_scale)
                cb = cln_doc[p.page_index].render(scale=p_scale)
                try:
                    src_rgb = np.asarray(sb.to_pil().convert("RGB"))
                    cln_rgb = np.asarray(cb.to_pil().convert("RGB"))
                finally:
                    sb.close()
                    cb.close()
                if cln_rgb.shape[:2] != src_rgb.shape[:2]:
                    cln_rgb = cv2.resize(cln_rgb, (src_rgb.shape[1], src_rgb.shape[0]), interpolation=cv2.INTER_LINEAR)
                ih, iw = src_rgb.shape[:2]
                sx = float(iw) / max(float(p.width), 1.0)
                sy = float(ih) / max(float(p.height), 1.0)
                boxes_px: list[tuple[int, int, int, int, bool]] = []
                for blk in p.blocks:
                    if blk.locked:
                        continue
                    is_tbl = blk.block_type == "table_cell"
                    for lb in blk.ocr_line_bboxes or [blk.src_bbox]:
                        if len(lb) < 4:
                            continue
                        x0 = max(0, int(lb[0] * sx))
                        y0 = max(0, int(lb[1] * sy))
                        x1 = min(iw, int(round(lb[2] * sx)))
                        y1 = min(ih, int(round(lb[3] * sy)))
                        if x1 > x0 and y1 > y0:
                            boxes_px.append((x0, y0, x1, y1, is_tbl))
                src_bgr = cv2.cvtColor(src_rgb, cv2.COLOR_RGB2BGR)
                ext_rule_mask = _build_external_rule_preserve_mask(src_bgr, boxes_px, sx, sy)
                total_rule_px = int(np.sum(ext_rule_mask > 0))
                if total_rule_px >= 80:
                    diff = np.max(np.abs(cln_rgb.astype(np.int16) - src_rgb.astype(np.int16)), axis=2)
                    erased_ratio = round(int(np.sum((ext_rule_mask > 0) & (diff > 45))) / total_rule_px, 4)
                else:
                    erased_ratio = 0.0
                bg_mask = np.ones((ih, iw), dtype=bool)
                for blk in p.blocks:
                    if blk.locked or len(blk.src_bbox) < 4:
                        continue
                    x0 = max(0, int(blk.src_bbox[0] * sx) - 4)
                    y0 = max(0, int(blk.src_bbox[1] * sy) - 4)
                    x1 = min(iw, int(round(blk.src_bbox[2] * sx)) + 4)
                    y1 = min(ih, int(round(blk.src_bbox[3] * sy)) + 4)
                    bg_mask[y0:y1, x0:x1] = False
                if int(np.sum(bg_mask)) >= 200:
                    src_luma = cv2.cvtColor(src_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
                    cln_luma = cv2.cvtColor(cln_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
                    drift = round(abs(float(np.mean(cln_luma[bg_mask])) - float(np.mean(src_luma[bg_mask]))), 2)
                else:
                    drift = 0.0
                out[p.page_index] = (erased_ratio, drift)
        finally:
            src_doc.close()
            cln_doc.close()
    return out


def _count_tofu_glyphs_per_page(output_pdf: Path | str, page_indices: list[int]) -> dict[int, int]:
    """Count <0000> (.notdef) glyph IDs emitted by FidelPDF's /FidelF* overlay fonts."""
    out: dict[int, int] = {p: 0 for p in page_indices}
    try:
        pdf = pikepdf.open(str(output_pdf))
    except Exception:
        return out

    def _scan_stream(raw: bytes) -> int:
        if b"/FidelF" not in raw or b"<0000>" not in raw:
            return 0
        cnt = 0
        for m in _FIDEL_TOFU_RUN_RE.finditer(raw):
            cnt += m.group(1).count(b"<0000>")
        return cnt

    try:
        for p_idx in page_indices:
            if p_idx < 0 or p_idx >= len(pdf.pages):
                continue
            page = pdf.pages[p_idx]
            cnt = 0
            contents = page.get("/Contents")
            streams = list(contents) if isinstance(contents, pikepdf.Array) else ([contents] if contents else [])
            for st in streams:
                try:
                    cnt += _scan_stream(st.read_bytes())
                except Exception:
                    pass
            res = page.get("/Resources")
            xobjs = res.get("/XObject") if isinstance(res, pikepdf.Dictionary) else None
            if isinstance(xobjs, pikepdf.Dictionary):
                for xv in xobjs.values():
                    try:
                        if isinstance(xv, pikepdf.Stream) and xv.get("/Subtype") == pikepdf.Name("/Form"):
                            cnt += _scan_stream(xv.read_bytes())
                    except Exception:
                        pass
            out[p_idx] = cnt
    finally:
        pdf.close()
    return out


def evaluate_rendered_pdf(
    source_pdf: Path | str,
    clean_base_pdf: Path | str,
    output_pdf: Path | str,
    ir: IRDocument,
    page_indices: Optional[list[int]] = None,
) -> DocQAReport:
    """Evaluate rendered PDFium charboxes, clean-base ghost residuals, and IR invariants."""
    idx_set = set(page_indices) if page_indices is not None else None
    eval_pages = [
        p for p in ir.pages if (idx_set is None or p.page_index in idx_set) and p.preflight.route_channel in ("native_vector", "ocr_inpainted")
    ]
    crop_rot = {
        p.page_index: ((float(p.crop_box[0]), float(p.crop_box[1]), float(p.crop_box[2]), float(p.crop_box[3])), int(p.page_rotation))
        for p in eval_pages
    }
    vec_crop_rot = {p.page_index: crop_rot[p.page_index] for p in eval_pages if p.preflight.route_channel == "native_vector"}
    clean_chars = _extract_charboxes(Path(clean_base_pdf), vec_crop_rot) if vec_crop_rot else {}
    out_chars = _extract_charboxes(Path(output_pdf), crop_rot) if eval_pages else {}
    # 源稿基线：同一套碰撞判据跑在原始 PDF 上，得到「原件本来就坏多少」。
    src_chars = _extract_charboxes(Path(source_pdf), crop_rot) if eval_pages else {}

    # Pixel gate: runs on source vs clean_base before any translation overlay, for native pages
    # that Pass 5 marked as artwork-encoded copy (outlined_ink report present). Pages without the
    # report were never candidates, so there is nothing to prove for them here.
    vec_pages = [p for p in eval_pages if p.preflight.route_channel == "native_vector" and p.outlined_ink is not None]
    ink_gates = ink_erase_gate_pages(source_pdf, clean_base_pdf, vec_pages) if vec_pages else {}
    tofu_counts = _count_tofu_glyphs_per_page(output_pdf, [p.page_index for p in eval_pages]) if eval_pages else {}
    ocr_fidelity = _evaluate_ocr_pixel_fidelity(source_pdf, clean_base_pdf, eval_pages) if eval_pages else {}

    metrics: list[PageQAMetrics] = []
    min_scale_all = 1.0
    for p in eval_pages:
        ghosts = _count_ghost_chars(clean_chars.get(p.page_index, []), p) if p.preflight.route_channel == "native_vector" else 0
        gate_effect = ink_gates.get(p.page_index)
        ink_stalled = len(gate_effect["stalled_blocks"]) if gate_effect else 0
        ink_checked = int(gate_effect["blocks_evaluated"]) if gate_effect else 0
        box_ov = _count_layout_overlaps(p)
        ren_col = _count_rendered_collisions(out_chars.get(p.page_index, []), p)
        w_oob = _count_width_oob(p)
        unlocked = [b for b in p.blocks if not b.locked]
        ov_blks = sum(1 for b in unlocked if WARN_OVERFLOW in b.warnings or (b.typeset_result and b.typeset_result.warning == WARN_OVERFLOW))
        fb_blks = sum(1 for b in unlocked if WARN_TRANSLATE_FALLBACK in b.warnings)
        scales = [
            b.typeset_result.fitted_font_size / max(b.style.font_size, 1.0)
            for b in unlocked
            if b.typeset_result is not None
        ]
        p_min_scale = round(min(scales), 3) if scales else 1.0
        min_scale_all = min(min_scale_all, p_min_scale)
        inv_cnt = _count_inverted_layout_boxes(p)
        ws_cnt = _count_wrong_script_blocks(p, ir.doc_meta.target_lang)
        gu_cnt = _count_ghost_underscore_blocks(p)
        lt_cnt = _count_locked_translatable_blocks(p)
        dup_cnt = _count_duplicate_block_ids(p)
        tm_cnt = sum(1 for b in unlocked if WARN_TERM_MISS in (b.warnings or []))
        comp_cnt = sum(1 for b in unlocked if bool(getattr(b, "llm_compressed", False)))
        er_ratio, l_drift = ocr_fidelity.get(p.page_index, (0.0, 0.0))
        metrics.append(
            PageQAMetrics(
                page_index=p.page_index,
                route_channel=p.preflight.route_channel,
                blocks_total=len(p.blocks),
                blocks_unlocked=len(unlocked),
                ghost_chars=ghosts,
                layout_box_overlaps=box_ov,
                rendered_glyph_collisions=ren_col,
                width_oob_blocks=w_oob,
                overflow_blocks=ov_blks,
                fallback_blocks=fb_blks,
                min_font_scale=p_min_scale,
                ink_stalled_blocks=ink_stalled,
                ink_blocks_checked=ink_checked,
                tofu_glyphs=tofu_counts.get(p.page_index, 0),
                inverted_layout_boxes=inv_cnt,
                wrong_script_blocks=ws_cnt,
                ghost_underscore_blocks=gu_cnt,
                locked_translatable_blocks=lt_cnt,
                duplicate_block_ids=dup_cnt,
                term_miss_blocks=tm_cnt,
                compressed_blocks=comp_cnt,
                erased_rule_ratio=er_ratio,
                scan_luma_drift=l_drift,
            )
        )

    src_collisions = sum(
        _count_rendered_collisions(src_chars.get(p.page_index, []), p) for p in eval_pages
    )
    # 源稿的「溢出」用同一套宽度判据：原件里文字跑出栏宽的地方，翻译后不该算我们头上。
    src_oob = sum(_count_width_oob(p) for p in eval_pages)
    tot_ghosts = sum(m.ghost_chars for m in metrics)
    tot_fb = sum(m.fallback_blocks for m in metrics)
    tot_oob = sum(m.width_oob_blocks for m in metrics)
    tot_ren = sum(m.rendered_glyph_collisions for m in metrics)
    tot_tofu = sum(m.tofu_glyphs for m in metrics)
    tot_inv = sum(m.inverted_layout_boxes for m in metrics)
    tot_ws = sum(m.wrong_script_blocks for m in metrics)
    tot_gu = sum(m.ghost_underscore_blocks for m in metrics)
    tot_lt = sum(m.locked_translatable_blocks for m in metrics)
    tot_dup = sum(m.duplicate_block_ids for m in metrics)
    tot_ov = sum(m.overflow_blocks for m in metrics)
    tot_tm = sum(m.term_miss_blocks for m in metrics)
    tot_comp = sum(m.compressed_blocks for m in metrics)
    max_er = max((m.erased_rule_ratio for m in metrics), default=0.0)
    max_ld = max((m.scan_luma_drift for m in metrics), default=0.0)

    review_blocks: list[str] = []
    seen_rb: set[str] = set()
    for p in eval_pages:
        for b in p.blocks:
            if b.locked:
                continue
            tr = b.typeset_result
            warns = b.warnings or []
            needs_rb = (
                WARN_OVERFLOW in warns
                or WARN_TERM_MISS in warns
                or bool(getattr(b, "llm_compressed", False))
                or (tr is not None and tr.warning == WARN_OVERFLOW)
                or (tr is not None and b.style.font_size > 0 and tr.fitted_font_size < b.style.font_size * 0.60)
            )
            if needs_rb and b.id not in seen_rb:
                seen_rb.add(b.id)
                review_blocks.append(b.id)

    # Global type-scale telemetry: within-group size variance must be 0 by construction.
    group_sizes: dict[str, list[float]] = {}
    for p in eval_pages:
        for b in p.blocks:
            tr = b.typeset_result
            if tr is None or b.locked or not tr.group_id or tr.escape:
                # Escape blocks are documented exceptions (compression targets); counting
                # them would make a healthy group look inconsistent.
                continue
            # Compare *scales*, not absolute pt: blocks in one group can have different
            # source sizes, and their fitted pt legitimately differs.
            scale = tr.target_scale
            if scale is None:
                scale = tr.fitted_font_size / max(float(b.style.font_size), 1.0)
            group_sizes.setdefault(tr.group_id, []).append(float(scale))
    group_var = 0.0
    for sizes in group_sizes.values():
        mean = sum(sizes) / len(sizes)
        group_var = max(group_var, sum((v - mean) ** 2 for v in sizes) / len(sizes))
    escape_compress = 0
    escape_overflow = 0
    for p in eval_pages:
        for b in p.blocks:
            tr = b.typeset_result
            if tr is None or b.locked:
                continue
            if tr.escape == "compress":
                escape_compress += 1
            elif tr.escape == "overflow":
                escape_overflow += 1

    hard_passed = (
        tot_ghosts == 0
        and tot_fb == 0
        and tot_oob == 0
        and tot_ren == 0
        and tot_tofu == 0
        and tot_inv == 0
        and tot_dup == 0
        and tot_ws == 0
        and all(m.ink_stalled_blocks == 0 for m in metrics)
    )
    verdict: Literal["deliverable", "needs_review", "failed"] = (
        "failed"
        if not hard_passed
        else ("needs_review" if (tot_ov > 0 or min_scale_all < 0.60 or tot_tm > 0 or tot_comp > 0) else "deliverable")
    )

    src_bytes = _file_size_bytes(source_pdf)
    out_bytes = _file_size_bytes(output_pdf)
    return DocQAReport(
        pdf_name=Path(output_pdf).name,
        lang=ir.doc_meta.target_lang or "unknown",
        pages_evaluated=len(metrics),
        total_ghost_chars=tot_ghosts,
        ghost_pages=sum(1 for m in metrics if m.ghost_chars > 0),
        total_layout_overlaps=sum(m.layout_box_overlaps for m in metrics),
        total_rendered_collisions=tot_ren,
        total_width_oob=tot_oob,
        total_overflow_blocks=tot_ov,
        total_fallback_blocks=tot_fb,
        total_ink_stalled_blocks=sum(m.ink_stalled_blocks for m in metrics),
        ink_stalled_pages=sum(1 for m in metrics if m.ink_stalled_blocks > 0),
        total_tofu_glyphs=tot_tofu,
        total_inverted_boxes=tot_inv,
        total_wrong_script_blocks=tot_ws,
        total_ghost_underscore_blocks=tot_gu,
        total_locked_translatable_blocks=tot_lt,
        total_duplicate_block_ids=tot_dup,
        total_term_miss_blocks=tot_tm,
        total_compressed_blocks=tot_comp,
        max_erased_rule_ratio=round(max_er, 4),
        max_scan_luma_drift=round(max_ld, 2),
        source_rendered_collisions=src_collisions,
        source_width_oob=src_oob,
        min_font_scale=round(min_scale_all, 3),
        scale_groups=len(group_sizes),
        group_scale_variance=round(group_var, 6),
        escape_compress_blocks=escape_compress,
        escape_overflow_blocks=escape_overflow,
        source_size_bytes=src_bytes,
        output_size_bytes=out_bytes,
        size_ratio=round(out_bytes / max(src_bytes, 1), 3),
        passed=hard_passed,
        verdict=verdict,
        review_blocks=review_blocks,
        pages=metrics,
    )
