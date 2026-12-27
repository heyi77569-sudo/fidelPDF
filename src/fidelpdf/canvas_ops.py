"""Canvas rescue operations: Undo/Redo history, CoW base sync, sample-bg, merge, split, page bypass."""

from __future__ import annotations

import io
import json
import re
from pathlib import Path
from typing import Any, Optional

import numpy as np
import pikepdf
import pypdfium2 as pdfium
from PIL import Image

from fidelpdf.config import TranslationConfig
from fidelpdf.errors import ERR_BLOCK_LOCKED, ERR_BLOCK_NOT_FOUND, FidelPDFError
from fidelpdf.ir.schema import BlockIR, IRDocument, PageIR, ProtectedToken, StreamOpRef
from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.passes.pass2_parser import parse_page_stream_and_layout
from fidelpdf.passes.pass3_layout import _chars_to_op_refs
from fidelpdf.passes.pass5_clean_base import rebuild_single_page_base
from fidelpdf.passes.pass6_translator import TranslatorProvider, retranslate_block_text
from fidelpdf.passes.pass7_typesetter import typeset_page_with_layout
from fidelpdf.pdfium_guard import PDFIUM_LOCK, render_page_png
from fidelpdf.tm_cache import TranslationMemoryStore
from fidelpdf.vision.ocr_inpaint import ocr_render_scale, preprocess_photo_image

MAX_HISTORY_STEPS = 30
_BLOCK_ID_SUFFIX_RE = re.compile(r"_b(\d+)$")
_KEEP_TOKEN_RE = re.compile(r"\{\{KEEP_(\d+)\}\}")
_CJK_CHAR_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")


def next_block_id(page: PageIR) -> str:
    """Allocate a strictly unique block ID on `page` (enforces FIX-039 duplicate_block_ids == 0)."""
    max_idx = len(page.blocks)
    for blk in page.blocks:
        m = _BLOCK_ID_SUFFIX_RE.search(getattr(blk, "id", "") or "")
        if m:
            max_idx = max(max_idx, int(m.group(1)))
    return f"p{page.page_index}_b{max_idx + 1}"


def page_base_signature(page: PageIR) -> tuple[Any, ...]:
    """Deterministic fingerprint of everything on `page` that affects clean_base.pdf rendering."""
    return (
        bool(getattr(page, "page_bypass_original", False)),
        tuple(
            (
                b.id,
                bool(b.locked),
                bool(b.base_locked),
                bool(getattr(b, "erased", False)),
                bool(getattr(b, "user_created", False)),
                tuple(round(float(v), 1) for v in (b.src_bbox or [])[:4]),
            )
            for b in page.blocks
        ),
    )


def page_needs_custom_base(page: PageIR) -> bool:
    """True when a page deviates from shared clean_base.pdf and requires language-private CoW base."""
    return bool(
        getattr(page, "page_bypass_original", False)
        or any(
            (b.locked != b.base_locked)
            or bool(getattr(b, "user_created", False))
            or bool(getattr(b, "erased", False))
            for b in page.blocks
        )
    )


def sync_pages_clean_base(
    ws: JobWorkspace,
    target_lang: str,
    ir: IRDocument,
    changed_pages: set[int],
) -> bool:
    """Rebuild language-private CoW clean_base for `changed_pages` whenever base-affecting flags change."""
    if not changed_pages:
        return False
    for p_idx in sorted(changed_pages):
        p_ir = ir.pages[p_idx]
        p_ir.has_custom_lock_override = page_needs_custom_base(p_ir)
    if any(p.has_custom_lock_override for p in ir.pages):
        target_base = ws.ensure_lang_clean_base(target_lang, ir)
        for p_idx in sorted(changed_pages):
            rebuild_single_page_base(ws.source_ref_path, target_base, ir.pages[p_idx])
    else:
        ws.revert_lang_clean_base_if_clean(target_lang, ir)
        if ws.lang_clean_base_path(target_lang).exists():
            for p_idx in sorted(changed_pages):
                rebuild_single_page_base(ws.source_ref_path, ws.lang_clean_base_path(target_lang), ir.pages[p_idx])
    return True


class PageHistoryStore:
    """Compact 30-step per-language Undo/Redo stack storing only touched PageIR snapshots."""

    def __init__(self, ws: JobWorkspace, lang: str) -> None:
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", lang or "zh")
        self.dir = ws.root / "_history"
        self.path = self.dir / f"{safe}.json"

    def _load(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"cursor": -1, "entries": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("entries"), list):
                return data
        except Exception:
            pass
        return {"cursor": -1, "entries": []}

    def _save(self, state: dict[str, Any]) -> None:
        JobWorkspace._atomic_write_text(self.path, json.dumps(state, ensure_ascii=False, separators=(",", ":")))

    def meta(self) -> dict[str, Any]:
        st = self._load()
        entries = st["entries"]
        cur = int(st.get("cursor", -1))
        can_undo = 0 <= cur < len(entries)
        can_redo = 0 <= cur + 1 < len(entries)
        return {
            "can_undo": can_undo,
            "can_redo": can_redo,
            "undo_label": entries[cur].get("label") if can_undo else None,
            "redo_label": entries[cur + 1].get("label") if can_redo else None,
            "undo_count": cur + 1 if can_undo else 0,
            "redo_count": (len(entries) - 1 - cur) if can_redo else 0,
        }

    def push(
        self,
        label: str,
        before_pages: dict[int, dict[str, Any]],
        after_pages: dict[int, dict[str, Any]],
        affects_base: bool = False,
    ) -> dict[str, Any]:
        st = self._load()
        cur = int(st.get("cursor", -1))
        entries = list(st.get("entries") or [])[: cur + 1]
        entries.append(
            {
                "label": label,
                "pages": sorted(before_pages.keys()),
                "before": {str(k): v for k, v in before_pages.items()},
                "after": {str(k): v for k, v in after_pages.items()},
                "affects_base": bool(affects_base),
            }
        )
        if len(entries) > MAX_HISTORY_STEPS:
            entries = entries[-MAX_HISTORY_STEPS:]
        st = {"cursor": len(entries) - 1, "entries": entries}
        self._save(st)
        return self.meta()

    def apply_step(self, ir: IRDocument, direction: str) -> tuple[str, list[int], bool, dict[str, Any]]:
        st = self._load()
        entries = list(st.get("entries") or [])
        cur = int(st.get("cursor", -1))
        if direction == "undo":
            if not (0 <= cur < len(entries)):
                raise FidelPDFError("ERR_HISTORY_EMPTY", "Nothing to undo", 400)
            entry = entries[cur]
            snap_map = entry.get("before") or {}
            next_cur = cur - 1
        elif direction == "redo":
            if not (0 <= cur + 1 < len(entries)):
                raise FidelPDFError("ERR_HISTORY_EMPTY", "Nothing to redo", 400)
            entry = entries[cur + 1]
            snap_map = entry.get("after") or {}
            next_cur = cur + 1
        else:
            raise ValueError(f"Unsupported history direction: {direction}")

        affected: list[int] = []
        for k_str, page_data in snap_map.items():
            p_idx = int(k_str)
            if 0 <= p_idx < len(ir.pages):
                ir.pages[p_idx] = PageIR.model_validate(page_data)
                affected.append(p_idx)
        affected.sort()
        st["cursor"] = next_cur
        self._save(st)
        return str(entry.get("label") or ""), affected, bool(entry.get("affects_base", False)), self.meta()


def sample_block_bg_rgb(ws: JobWorkspace, page_ir: PageIR, blk: BlockIR) -> list[int]:
    """Sample outer 3px ring median background RGB around `blk` from source_ref.pdf."""
    if not ws.source_ref_path.is_file():
        return [255, 255, 255]
    is_ocr = page_ir.preflight.route_channel == "ocr_inpainted"
    scale = ocr_render_scale(page_ir.width, page_ir.height) if is_ocr else 2.0
    png_bytes = render_page_png(ws.source_ref_path, page_ir.page_index, scale=scale, cache_dir=ws.root / "_render_cache")
    with Image.open(io.BytesIO(png_bytes)) as src_img:
        img = preprocess_photo_image(src_img)[0] if is_ocr else src_img.convert("RGB")
        arr = np.asarray(img.convert("RGB"), dtype=np.float32)

    img_h, img_w = arr.shape[:2]
    if img_w <= 2 or img_h <= 2 or page_ir.width <= 0 or page_ir.height <= 0:
        return [255, 255, 255]
    sx = img_w / float(page_ir.width)
    sy = img_h / float(page_ir.height)
    box = blk.src_bbox if len(blk.src_bbox) >= 4 else blk.layout_bbox
    x0 = max(0, min(img_w - 1, int(round(box[0] * sx))))
    y0 = max(0, min(img_h - 1, int(round(box[1] * sy))))
    x1 = max(x0 + 1, min(img_w, int(round(box[2] * sx))))
    y1 = max(y0 + 1, min(img_h, int(round(box[3] * sy))))

    pad = 4
    ox0, oy0 = max(0, x0 - pad), max(0, y0 - pad)
    ox1, oy1 = min(img_w, x1 + pad), min(img_h, y1 + pad)
    strips: list[np.ndarray] = []
    if y0 > oy0:
        strips.append(arr[oy0:y0, ox0:ox1].reshape(-1, 3))
    if oy1 > y1:
        strips.append(arr[y1:oy1, ox0:ox1].reshape(-1, 3))
    if x0 > ox0:
        strips.append(arr[y0:y1, ox0:x0].reshape(-1, 3))
    if ox1 > x1:
        strips.append(arr[y0:y1, x1:ox1].reshape(-1, 3))

    if not strips:
        return [255, 255, 255]
    ring = np.concatenate(strips, axis=0)
    if ring.shape[0] == 0:
        return [255, 255, 255]
    # Filter away dark text-stroke pixels from neighbors: pick upper-brightness cluster when bimodal.
    luma = 0.299 * ring[:, 0] + 0.587 * ring[:, 1] + 0.114 * ring[:, 2]
    med_luma = float(np.median(luma))
    keep = np.abs(luma - med_luma) <= 28.0
    sample = ring[keep] if int(np.sum(keep)) >= max(8, ring.shape[0] // 4) else ring
    med = np.median(sample, axis=0)
    return [max(0, min(255, int(round(float(c))))) for c in med[:3]]


def _join_text_pair(prev: str, nxt: str, same_row: bool) -> str:
    if not prev:
        return nxt
    if not nxt:
        return prev
    if not same_row:
        if prev.endswith("-") and not prev.endswith(" -"):
            return prev[:-1] + nxt
        if _CJK_CHAR_RE.search(prev[-1]) and _CJK_CHAR_RE.search(nxt[0]):
            return prev + "\n" + nxt
        return prev.rstrip() + "\n" + nxt.lstrip()
    if _CJK_CHAR_RE.search(prev[-1]) and _CJK_CHAR_RE.search(nxt[0]):
        return prev + nxt
    return prev.rstrip() + " " + nxt.lstrip()


def _sort_blocks_reading_order(blocks: list[BlockIR]) -> list[BlockIR]:
    ordered = sorted(blocks, key=lambda b: (round(float(b.layout_bbox[1]), 1), round(float(b.layout_bbox[0]), 1)))
    rows: list[list[BlockIR]] = []
    for blk in ordered:
        by0, by1 = float(blk.layout_bbox[1]), float(blk.layout_bbox[3])
        bh = max(by1 - by0, 4.0)
        placed = False
        if rows:
            rep = rows[-1][0]
            ry0, ry1 = float(rep.layout_bbox[1]), float(rep.layout_bbox[3])
            rh = max(ry1 - ry0, 4.0)
            ov_y = min(by1, ry1) - max(by0, ry0)
            if ov_y >= min(bh, rh) * 0.45 or abs(by0 - ry0) <= min(bh, rh) * 0.40:
                rows[-1].append(blk)
                placed = True
        if not placed:
            rows.append([blk])
    out: list[BlockIR] = []
    for row in rows:
        row.sort(key=lambda b: float(b.layout_bbox[0]))
        out.extend(row)
    return out


def _blocks_same_row(a: BlockIR, b: BlockIR) -> bool:
    ay0, ay1 = float(a.layout_bbox[1]), float(a.layout_bbox[3])
    by0, by1 = float(b.layout_bbox[1]), float(b.layout_bbox[3])
    ah, bh = max(ay1 - ay0, 4.0), max(by1 - by0, 4.0)
    ov_y = min(ay1, by1) - max(ay0, by0)
    return ov_y >= min(ah, bh) * 0.45 and float(b.layout_bbox[0]) >= float(a.layout_bbox[0]) - 2.0


def _merge_stream_op_refs(members: list[BlockIR]) -> list[StreamOpRef]:
    by_op: dict[tuple[str, int], list[Any]] = {}
    seen_slice: set[tuple[str, int, int, int]] = set()
    for m in members:
        for ref in m.stream_op_refs or []:
            if not ref.op_indices or not ref.tj_slice:
                continue
            for op_idx in ref.op_indices:
                bucket = by_op.setdefault((ref.stream_id, op_idx), [])
                for sl in ref.tj_slice:
                    k = (ref.stream_id, op_idx, sl.elem_index, sl.code_index)
                    if k not in seen_slice:
                        seen_slice.add(k)
                        bucket.append(sl.model_copy(deep=True))
    return [
        StreamOpRef(stream_id=sid, op_indices=[op_idx], tj_slice=slices)
        for (sid, op_idx), slices in by_op.items()
    ]


async def merge_blocks_on_page(
    ws: JobWorkspace,
    target_lang: str,
    page_index: int,
    block_ids: list[str],
    retranslate: bool = True,
    instruction: str = "",
    provider: Optional[TranslatorProvider] = None,
) -> tuple[IRDocument, BlockIR, bool, dict[str, Any]]:
    """Merge 2+ blocks on the same page into one unified block with safe op_refs & token remapping."""
    ir = ws.load_lang_ir(target_lang)
    if page_index < 0 or page_index >= len(ir.pages):
        raise FidelPDFError(ERR_BLOCK_NOT_FOUND, f"Page {page_index} out of range", 404)
    page = ir.pages[page_index]
    uniq_ids = list(dict.fromkeys(str(bid) for bid in block_ids if bid))
    if len(uniq_ids) < 2:
        raise FidelPDFError("ERR_INVALID_MERGE", "Select at least 2 blocks on the same page to merge", 400)

    by_id = {b.id: b for b in page.blocks}
    members: list[BlockIR] = []
    for bid in uniq_ids:
        blk = by_id.get(bid)
        if blk is None:
            raise FidelPDFError(ERR_BLOCK_NOT_FOUND, f"Block {bid} not found on page {page_index}", 404)
        if getattr(blk, "erased", False):
            raise FidelPDFError("ERR_INVALID_MERGE", f"Cannot merge erased block {bid}", 400)
        members.append(blk)

    rots = [float(m.rotation or 0.0) for m in members]
    if max(rots) - min(rots) > 5.0:
        raise FidelPDFError("ERR_INVALID_MERGE", "Cannot merge blocks with different rotation angles", 400)

    before_snap = {page_index: page.model_dump()}
    ordered = _sort_blocks_reading_order(members)
    primary = ordered[0]
    absorbed_ids = {m.id for m in ordered[1:]}
    any_locked = any(m.locked for m in ordered)
    any_base_locked = any(m.base_locked for m in ordered)

    if primary.initial_snapshot is None:
        primary.initial_snapshot = {
            "dst_text": primary.dst_text,
            "layout_bbox": list(primary.layout_bbox),
            "intent_bbox": list(primary.intent_bbox) if primary.intent_bbox else None,
            "style": primary.style.model_dump(),
            "spans": [dict(sp) for sp in (primary.spans or [])],
            "locked": bool(primary.locked),
            "erased": bool(getattr(primary, "erased", False)),
        }

    # Collision-free protected_tokens renumbering across all merged members.
    merged_tokens: dict[str, ProtectedToken] = {}
    tok_idx = 0
    raw_src_acc, src_acc, dst_acc = "", "", ""
    merged_spans: list[dict[str, Any]] = []
    prev_blk: Optional[BlockIR] = None

    for m in ordered:
        same_row = prev_blk is not None and _blocks_same_row(prev_blk, m)
        m_src = m.src_text or ""
        m_dst = m.dst_text if m.dst_text is not None else m_src
        m_raw = m.raw_src_text or m_src
        remap: dict[str, str] = {}
        for old_k, ptok in (m.protected_tokens or {}).items():
            new_k = f"{{{{KEEP_{tok_idx}}}}}"
            tok_idx += 1
            remap[old_k] = new_k
            merged_tokens[new_k] = ptok.model_copy(deep=True)
        if remap:
            # Two-pass temp substitution prevents {{KEEP_0}}->{{KEEP_1}} clobbering existing {{KEEP_1}}.
            for old_k, new_k in remap.items():
                tmp_k = f"__FPMRG_{new_k}__"
                m_src = m_src.replace(old_k, tmp_k)
                m_dst = m_dst.replace(old_k, tmp_k)
            for new_k in remap.values():
                tmp_k = f"__FPMRG_{new_k}__"
                m_src = m_src.replace(tmp_k, new_k)
                m_dst = m_dst.replace(tmp_k, new_k)

        prev_dst_len = len(dst_acc)
        raw_src_acc = _join_text_pair(raw_src_acc, m_raw, same_row)
        src_acc = _join_text_pair(src_acc, m_src, same_row)
        dst_acc = _join_text_pair(dst_acc, m_dst, same_row)
        sep_len = len(dst_acc) - prev_dst_len - len(m_dst) if prev_dst_len > 0 else 0
        offset = prev_dst_len + max(0, sep_len)
        for sp in m.spans or []:
            try:
                ds, de = int(sp.get("dst_start", 0)), int(sp.get("dst_end", 0))
            except (TypeError, ValueError):
                continue
            if de > ds:
                nsp = dict(sp)
                nsp["dst_start"] = ds + offset
                nsp["dst_end"] = de + offset
                merged_spans.append(nsp)
        prev_blk = m

    sx0 = min(float(m.src_bbox[0]) for m in ordered)
    sy0 = min(float(m.src_bbox[1]) for m in ordered)
    sx1 = max(float(m.src_bbox[2]) for m in ordered)
    sy1 = max(float(m.src_bbox[3]) for m in ordered)
    lx0 = min(float(m.layout_bbox[0]) for m in ordered)
    ly0 = min(float(m.layout_bbox[1]) for m in ordered)
    lx1 = max(float(m.layout_bbox[2]) for m in ordered)
    ly1 = max(float(m.layout_bbox[3]) for m in ordered)

    primary.src_bbox = [round(sx0, 2), round(sy0, 2), round(sx1, 2), round(sy1, 2)]
    primary.layout_bbox = [round(lx0, 2), round(ly0, 2), round(lx1, 2), round(ly1, 2)]
    primary.intent_bbox = list(primary.layout_bbox)
    primary.stream_op_refs = _merge_stream_op_refs(ordered)
    ocr_lines: list[list[float]] = []
    for m in ordered:
        ocr_lines.extend([list(bx) for bx in (m.ocr_line_bboxes or [m.src_bbox])])
    primary.ocr_line_bboxes = ocr_lines
    primary.protected_tokens = merged_tokens
    primary.raw_src_text = raw_src_acc
    primary.src_text = src_acc
    primary.dst_text = dst_acc
    primary.spans = merged_spans
    cell_refs = {m.table_cell_ref for m in ordered}
    if len(cell_refs) > 1:
        primary.table_cell_ref = None
    # Detach any broken flow_link group touching merged members.
    touched_groups = {m.flow_link.group_id for m in ordered if m.flow_link is not None}
    primary.flow_link = None
    if touched_groups:
        for b in page.blocks:
            if b.flow_link is not None and b.flow_link.group_id in touched_groups:
                b.flow_link = None

    if any_base_locked:
        # Preserve base_locked=True on the merged block so page_needs_custom_base() stays True
        # (prevents reverting to shared clean_base.pdf where an absorbed base_locked block wasn't stripped).
        primary.base_locked = True
    primary.locked = False
    primary.erased = False
    primary.user_edited = True
    primary.warnings = []
    page.blocks = [b for b in page.blocks if b.id not in absorbed_ids]
    for idx_b, b in enumerate(page.blocks):
        b.reading_order = idx_b

    if retranslate and provider is not None and primary.src_text.strip():
        tx_cfg = TranslationConfig.from_env()
        tm_store = TranslationMemoryStore(tx_cfg.tm_path) if tx_cfg.tm_path is not None else None
        try:
            new_dst = await retranslate_block_text(
                provider,
                ir,
                primary.src_text,
                instruction=instruction,
                protected_tokens=primary.protected_tokens,
                tm_store=tm_store,
                block_id=primary.id,
                block_role=primary.block_type,
            )
            if new_dst:
                primary.dst_text = new_dst
                primary.spans = []
        finally:
            if tm_store is not None:
                tm_store.close()

    typeset_page_with_layout(page)
    base_updated = False
    if any_locked or any_base_locked:
        base_updated = sync_pages_clean_base(ws, target_lang, ir, {page_index})
    ir.ir_revision += 1
    ws.save_lang_ir(target_lang, ir)
    hist_meta = PageHistoryStore(ws, target_lang).push(
        f"合并 {len(ordered)} 个块",
        before_snap,
        {page_index: page.model_dump()},
        affects_base=base_updated,
    )
    return ir, primary, base_updated, hist_meta


def _split_text_at_ratio(text: str, ratio: float) -> tuple[str, str]:
    """Split text cleanly near `ratio` (0..1), preferring newline/space/colon/punctuation boundaries."""
    s = text or ""
    if len(s) <= 1:
        return s, ""
    target = max(1, min(len(s) - 1, int(round(len(s) * ratio))))
    best = target
    best_dist = len(s) + 1
    window = max(4, int(len(s) * 0.25))
    lo = max(1, target - window)
    hi = min(len(s) - 1, target + window)
    for i in range(lo, hi + 1):
        ch = s[i]
        prev = s[i - 1]
        if ch in ("\n", "\t", " ") or prev in ("：", ":", "；", ";", "，", ",", "。", "."):
            d = abs(i - target)
            if d < best_dist:
                best_dist = d
                best = i
    left = s[:best].rstrip(" \t\n")
    right = s[best:].lstrip(" \t\n")
    if not left:
        left, right = s[:target], s[target:]
    return left, right


def _partition_spans(spans: list[dict[str, Any]], split_idx: int, second_shift: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    s1: list[dict[str, Any]] = []
    s2: list[dict[str, Any]] = []
    for sp in spans or []:
        try:
            ds, de = int(sp.get("dst_start", 0)), int(sp.get("dst_end", 0))
        except (TypeError, ValueError):
            continue
        if de <= ds:
            continue
        if ds < split_idx:
            a = dict(sp)
            a["dst_start"] = ds
            a["dst_end"] = min(de, split_idx)
            if a["dst_end"] > a["dst_start"]:
                s1.append(a)
        if de > split_idx:
            b = dict(sp)
            b["dst_start"] = max(0, max(ds, split_idx) - second_shift)
            b["dst_end"] = max(0, de - second_shift)
            if b["dst_end"] > b["dst_start"]:
                s2.append(b)
    return s1, s2


def _partition_vector_op_refs(
    ws: JobWorkspace,
    page: PageIR,
    blk: BlockIR,
    axis: str,
    split_pos: float,
) -> Optional[tuple[list[StreamOpRef], list[StreamOpRef], str, str]]:
    """Partition original vector chars of `blk` by split line so each half can restore original independently."""
    if page.preflight.route_channel != "native_vector" or blk.source_layer != "vector_text" or not blk.stream_op_refs:
        return None
    if not ws.source_ref_path.is_file():
        return None
    try:
        cbox_t = (
            float(page.crop_box[0]),
            float(page.crop_box[1]),
            float(page.crop_box[2]),
            float(page.crop_box[3]),
        )
        with PDFIUM_LOCK, pikepdf.open(ws.source_ref_path) as pdf:
            p_doc = pdfium.PdfDocument(str(ws.source_ref_path))
            try:
                p_page = p_doc[page.page_index]
                try:
                    chars, _vectors = parse_page_stream_and_layout(
                        pdf.pages[page.page_index],
                        p_page,
                        cbox_t,
                        int(page.page_rotation or 0),
                    )
                finally:
                    p_page.close()
            finally:
                p_doc.close()
    except Exception:
        return None
    bx0, by0, bx1, by1 = [float(v) for v in blk.src_bbox[:4]]
    tol = 2.0
    in_blk: list[Any] = []
    for ch in chars:
        cx = (ch.src_bbox[0] + ch.src_bbox[2]) * 0.5
        cy = (ch.src_bbox[1] + ch.src_bbox[3]) * 0.5
        if bx0 - tol <= cx <= bx1 + tol and by0 - tol <= cy <= by1 + tol:
            in_blk.append(ch)
    if len(in_blk) < 2:
        return None

    # Cluster chars into physical text lines so horizontal splits NEVER slice low-sitting
    # punctuation (e.g. CJK '，；。') off a single physical line.
    in_blk.sort(key=lambda c: (float(c.baseline_y or c.src_bbox[3]), float(c.src_bbox[0])))
    phys_lines: list[list[Any]] = []
    for ch in in_blk:
        base_y = float(ch.baseline_y or ch.src_bbox[3])
        fs = max(float(ch.font_size or 8.0), 4.0)
        if phys_lines:
            rep = phys_lines[-1][0]
            rep_y = float(rep.baseline_y or rep.src_bbox[3])
            rep_fs = max(float(rep.font_size or 8.0), 4.0)
            if abs(base_y - rep_y) <= max(fs, rep_fs) * 0.55:
                phys_lines[-1].append(ch)
                continue
        phys_lines.append([ch])
    for ln in phys_lines:
        ln.sort(key=lambda c: float(c.src_bbox[0]))

    c_first: list[Any] = []
    c_second: list[Any] = []
    if axis == "vertical":
        for ln in phys_lines:
            for ch in ln:
                cx = (ch.src_bbox[0] + ch.src_bbox[2]) * 0.5
                (c_first if cx < split_pos else c_second).append(ch)
    else:
        if len(phys_lines) < 2:
            # Single physical source line cannot be horizontally sliced into two vector halves.
            return None
        for ln in phys_lines:
            line_cy = sum((c.src_bbox[1] + c.src_bbox[3]) * 0.5 for c in ln) / len(ln)
            (c_first if line_cy < split_pos else c_second).extend(ln)
    if not c_first or not c_second:
        return None
    txt1 = "".join(c.char for c in c_first).strip()
    txt2 = "".join(c.char for c in c_second).strip()
    return _chars_to_op_refs(c_first), _chars_to_op_refs(c_second), txt1, txt2


async def split_block_on_page(
    ws: JobWorkspace,
    target_lang: str,
    block_id: str,
    axis: str = "horizontal",
    split_pos_pt: Optional[float] = None,
    cursor_index: Optional[int] = None,
    retranslate: bool = False,
    instruction: str = "",
    provider: Optional[TranslatorProvider] = None,
) -> tuple[IRDocument, int, list[BlockIR], bool, dict[str, Any]]:
    """Split a block horizontally, vertically, or at a text cursor into two independent blocks."""
    ir = ws.load_lang_ir(target_lang)
    target_page: Optional[PageIR] = None
    blk_pos = -1
    for p in ir.pages:
        for i, b in enumerate(p.blocks):
            if b.id == block_id:
                target_page = p
                blk_pos = i
                break
        if target_page is not None:
            break
    if target_page is None or blk_pos < 0:
        raise FidelPDFError(ERR_BLOCK_NOT_FOUND, f"Block {block_id} not found", 404)

    blk = target_page.blocks[blk_pos]
    if blk.locked:
        raise FidelPDFError(ERR_BLOCK_LOCKED, f"Block {block_id} is locked; unlock before splitting", 400)
    if getattr(blk, "erased", False):
        raise FidelPDFError("ERR_INVALID_SPLIT", f"Cannot split erased block {block_id}", 400)

    before_snap = {target_page.page_index: target_page.model_dump()}
    lx0, ly0, lx1, ly1 = [float(v) for v in blk.layout_bbox[:4]]
    sx0, sy0, sx1, sy1 = [float(v) for v in blk.src_bbox[:4]]
    lw, lh = max(lx1 - lx0, 12.0), max(ly1 - ly0, 8.0)
    sw, sh = max(sx1 - sx0, 12.0), max(sy1 - sy0, 8.0)
    full_dst = blk.dst_text if blk.dst_text is not None else blk.src_text
    full_src = blk.src_text or ""

    if axis == "cursor":
        if cursor_index is None or not (1 <= int(cursor_index) < len(full_dst)):
            raise FidelPDFError("ERR_INVALID_SPLIT", "Cursor must be strictly inside text to split", 400)
        ci = int(cursor_index)
        dst1 = full_dst[:ci].rstrip(" \t\n")
        raw_right = full_dst[ci:]
        lead_trim = len(raw_right) - len(raw_right.lstrip(" \t\n"))
        dst2 = raw_right.lstrip(" \t\n")
        ratio = max(0.20, min(0.80, len(dst1) / max(len(full_dst), 1)))
        split_y = round(ly0 + lh * ratio, 2)
        src_split_y = round(sy0 + sh * ratio, 2)
        src1, src2 = _split_text_at_ratio(full_src, ratio)
        spans1, spans2 = _partition_spans(blk.spans or [], ci, ci + lead_trim)
        lbox1, lbox2 = [lx0, ly0, lx1, split_y], [lx0, split_y, lx1, ly1]
        sbox1, sbox2 = [sx0, sy0, sx1, src_split_y], [sx0, src_split_y, sx1, sy1]
        vec_axis, vec_pos = "horizontal", src_split_y
    elif axis == "vertical":
        if lw < 24.0:
            raise FidelPDFError("ERR_INVALID_SPLIT", "该块宽度过窄，无法继续竖切分列", 400)
        sx_cut = float(split_pos_pt) if split_pos_pt is not None else (lx0 + lw * 0.5)
        sx_cut = round(max(lx0 + 12.0, min(lx1 - 12.0, sx_cut)), 2)
        ratio = max(0.15, min(0.85, (sx_cut - lx0) / lw))
        src_cut = round(sx0 + sw * ratio, 2)
        if "\n" in full_dst:
            p1_lines, p2_lines = [], []
            for ln in full_dst.split("\n"):
                a, b_s = _split_text_at_ratio(ln, ratio)
                if a:
                    p1_lines.append(a)
                if b_s:
                    p2_lines.append(b_s)
            dst1, dst2 = "\n".join(p1_lines), "\n".join(p2_lines)
        else:
            dst1, dst2 = _split_text_at_ratio(full_dst, ratio)
        src1, src2 = _split_text_at_ratio(full_src, ratio)
        spans1, spans2 = [], []
        lbox1, lbox2 = [lx0, ly0, sx_cut, ly1], [sx_cut, ly0, lx1, ly1]
        sbox1, sbox2 = [sx0, sy0, src_cut, sy1], [src_cut, sy0, sx1, sy1]
        vec_axis, vec_pos = "vertical", src_cut
    else:
        if lh < 12.0:
            raise FidelPDFError("ERR_INVALID_SPLIT", "该块高度过窄，无法继续横切（按住 Shift 可竖切分列）", 400)
        sy_cut = float(split_pos_pt) if split_pos_pt is not None else (ly0 + lh * 0.5)
        sy_cut = round(max(ly0 + 6.0, min(ly1 - 6.0, sy_cut)), 2)
        ratio = max(0.15, min(0.85, (sy_cut - ly0) / lh))
        src_cut = round(sy0 + sh * ratio, 2)
        ts_lines = (blk.typeset_result.lines if blk.typeset_result and blk.typeset_result.lines else [])
        raw_lines = full_dst.split("\n") if "\n" in full_dst else ts_lines
        if len(raw_lines) >= 2:
            cut_idx = max(1, min(len(raw_lines) - 1, int(round(len(raw_lines) * ratio))))
            joiner = "\n" if "\n" in full_dst else " "
            dst1 = joiner.join(raw_lines[:cut_idx]).strip()
            dst2 = joiner.join(raw_lines[cut_idx:]).strip()
        else:
            dst1, dst2 = _split_text_at_ratio(full_dst, ratio)
        src1, src2 = _split_text_at_ratio(full_src, ratio)
        spans1, spans2 = [], []
        lbox1, lbox2 = [lx0, ly0, lx1, sy_cut], [lx0, sy_cut, lx1, ly1]
        sbox1, sbox2 = [sx0, sy0, sx1, src_cut], [sx0, src_cut, sx1, sy1]
        vec_axis, vec_pos = "horizontal", src_cut

    second = blk.model_copy(deep=True)
    second.id = next_block_id(target_page)
    second.initial_snapshot = None
    second.flow_link = None
    blk.flow_link = None

    vec_part = _partition_vector_op_refs(ws, target_page, blk, vec_axis, vec_pos)
    orig_ocr_lines = list(blk.ocr_line_bboxes or [])

    blk.layout_bbox = [round(v, 2) for v in lbox1]
    blk.intent_bbox = list(blk.layout_bbox)
    blk.src_bbox = [round(v, 2) for v in sbox1]
    second.layout_bbox = [round(v, 2) for v in lbox2]
    second.intent_bbox = list(second.layout_bbox)
    second.src_bbox = [round(v, 2) for v in sbox2]

    if vec_part is not None:
        refs1, refs2, vsrc1, vsrc2 = vec_part
        blk.stream_op_refs = refs1
        second.stream_op_refs = refs2
        if vsrc1:
            src1 = vsrc1
        if vsrc2:
            src2 = vsrc2
    else:
        # Keep original ops on first block so clean_base stays erased; OCR pages use src_bbox/ocr_line_bboxes.
        second.stream_op_refs = []

    if orig_ocr_lines:
        ol1, ol2 = [], []
        for ob in orig_ocr_lines:
            cx = (ob[0] + ob[2]) * 0.5
            cy = (ob[1] + ob[3]) * 0.5
            (ol1 if (cx < vec_pos if vec_axis == "vertical" else cy < vec_pos) else ol2).append(list(ob))
        blk.ocr_line_bboxes = ol1 or [list(blk.src_bbox)]
        second.ocr_line_bboxes = ol2 or [list(second.src_bbox)]

    blk.src_text = src1 or full_src
    blk.raw_src_text = blk.src_text
    blk.dst_text = dst1
    blk.spans = spans1
    blk.protected_tokens = {k: v for k, v in (blk.protected_tokens or {}).items() if k in blk.src_text or k in (blk.dst_text or "")}
    blk.user_edited = True
    blk.warnings = []

    second.src_text = src2 or full_src
    second.raw_src_text = second.src_text
    second.dst_text = dst2
    second.spans = spans2
    second.protected_tokens = {k: v for k, v in (second.protected_tokens or {}).items() if k in second.src_text or k in (second.dst_text or "")}
    second.user_edited = True
    second.warnings = []

    target_page.blocks.insert(blk_pos + 1, second)
    for idx_b, b in enumerate(target_page.blocks):
        b.reading_order = idx_b

    if retranslate and provider is not None:
        tx_cfg = TranslationConfig.from_env()
        tm_store = TranslationMemoryStore(tx_cfg.tm_path) if tx_cfg.tm_path is not None else None
        try:
            for part in (blk, second):
                if part.src_text.strip():
                    new_dst = await retranslate_block_text(
                        provider,
                        ir,
                        part.src_text,
                        instruction=instruction,
                        protected_tokens=part.protected_tokens,
                        tm_store=tm_store,
                        block_id=part.id,
                        block_role=part.block_type,
                    )
                    if new_dst:
                        part.dst_text = new_dst
                        part.spans = []
        finally:
            if tm_store is not None:
                tm_store.close()

    typeset_page_with_layout(target_page)
    ir.ir_revision += 1
    ws.save_lang_ir(target_lang, ir)
    hist_meta = PageHistoryStore(ws, target_lang).push(
        "拆分块",
        before_snap,
        {target_page.page_index: target_page.model_dump()},
        affects_base=False,
    )
    return ir, target_page.page_index, [blk, second], False, hist_meta
