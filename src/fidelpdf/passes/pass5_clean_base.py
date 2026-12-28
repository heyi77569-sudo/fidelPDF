"""Pass 5: CleanBaseExtractor (per-glyph -Width TJ surgery, CoW XObjects, inline math XObjects)."""

from __future__ import annotations

import decimal
import gc
import io
import logging
import os
import re
import time
import uuid
import warnings
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
import pikepdf
from PIL import Image

from fidelpdf.errors import WARN_OUTLINED_INK_RESIDUAL
from fidelpdf.geometry import Matrix, bbox_ioa, pdf_to_visual_bbox, visual_to_pdf_point
from fidelpdf.ir.schema import BlockIR, OutlinedInkReport, PageIR, StreamOpRef, TJSliceItem
from fidelpdf.passes.outlined_ink import (
    InkEraseStats,
    erase_page_ink,
    ink_erase_gate_pages,
    inspect_page_ink,
)
from fidelpdf.passes.pass2_parser import is_pdf_number
from fidelpdf.pdfium_guard import PDFIUM_LOCK, render_page_png
from fidelpdf.vision.ocr_inpaint import (
    erase_red_seal_from_raster,
    inpaint_page_image,
    ocr_render_scale,
    preprocess_photo_image,
    replace_page_with_raster_image,
)

log = logging.getLogger(__name__)

ENV_OUTLINED_ERASE = "FIDELPDF_OUTLINED_ERASE"
ENV_OUTLINED_GATE = "FIDELPDF_OUTLINED_GATE"


def _outlined_ink_enabled() -> bool:
    """Kill switch for vector-outline erasure; `FIDELPDF_OUTLINED_ERASE=0` restores v1.3 behaviour."""
    return os.getenv(ENV_OUTLINED_ERASE, "1").strip().lower() not in ("0", "false", "off", "no")


def _outlined_ink_gate_enabled() -> bool:
    return os.getenv(ENV_OUTLINED_GATE, "1").strip().lower() not in ("0", "false", "off", "no")


def _split_string_element(
    raw_bytes: bytes,
    deleted_items: list[TJSliceItem],
    *,
    font_size: float = 0.0,
    char_space: float = 0.0,
    word_space: float = 0.0,
) -> list[Any]:
    """Split a pikepdf.String into kept byte chunks and -Width Decimal offsets.

    Per PDF 1.7 §9.4.4, each deleted character also contributed ``Tc`` (and ``Tw`` for
    single-byte space 0x20) to horizontal advance; when ``abs(font_size) > 1e-6`` we
    fold ``(Tc + Tw) / Tfs * 1000`` into the TJ displacement so subsequent locked tokens
    in the same TJ array (e.g. tabular numbers under large ``Tw``) stay anchored.
    """
    if not deleted_items:
        return [pikepdf.String(raw_bytes)]
    bpc = 2 if any(it.bytes_per_char == 2 for it in deleted_items) and len(raw_bytes) % 2 == 0 else 1
    total_codes = len(raw_bytes) // bpc
    if total_codes == 0:
        return [pikepdf.String(raw_bytes)]

    tc_comp = (char_space / font_size) * 1000.0 if abs(font_size) > 1e-6 and abs(char_space) > 1e-9 else 0.0
    tw_comp = (word_space / font_size) * 1000.0 if abs(font_size) > 1e-6 and abs(word_space) > 1e-9 else 0.0

    def _item_comp(it: TJSliceItem) -> float:
        comp = it.width_raw * 1000.0 / max(it.em_scale, 1e-6) + tc_comp
        if bpc == 1 and it.code == 32:
            comp += tw_comp
        return comp

    del_by_idx = {it.code_index: it for it in deleted_items}
    # If all codes deleted, emit empty string + single negative width compensation
    if len(del_by_idx) >= total_codes:
        total_comp = sum(_item_comp(it) for it in del_by_idx.values())
        return [pikepdf.String(b""), decimal.Decimal(str(round(-total_comp, 3)))]

    out: list[Any] = []
    kept_buf = bytearray()
    del_comp = 0.0

    def flush_kept() -> None:
        if kept_buf:
            out.append(pikepdf.String(bytes(kept_buf)))
            kept_buf.clear()

    def flush_del() -> None:
        nonlocal del_comp
        if abs(del_comp) > 1e-6:
            out.append(decimal.Decimal(str(round(-del_comp, 3))))
            del_comp = 0.0

    for c_idx in range(total_codes):
        chunk = raw_bytes[c_idx * bpc : (c_idx + 1) * bpc]
        if c_idx in del_by_idx:
            flush_kept()
            del_comp += _item_comp(del_by_idx[c_idx])
        else:
            flush_del()
            kept_buf.extend(chunk)
    flush_kept()
    flush_del()
    return out


def _apply_deletions_to_stream(
    stream_source: Any,
    op_deletions: dict[int, list[TJSliceItem]],
    neutralize_paint_ops: set[int] | None = None,
    parsed_ops: list[Any] | None = None,
    drop_ops: set[int] | None = None,
) -> bytes | None:
    """Apply glyph-level deletions + -Width compensation (and faux-bold path neutralization)."""
    if not op_deletions and not neutralize_paint_ops and not drop_ops:
        return None
    ops = parsed_ops if parsed_ops is not None else pikepdf.parse_content_stream(stream_source)
    new_ops: list[tuple[list[Any], pikepdf.Operator]] = []
    modified = False
    neutralize = neutralize_paint_ops or set()
    drop = drop_ops or set()
    cur_fs = 0.0
    cur_tc = 0.0
    cur_tw = 0.0
    ts_stack: list[tuple[float, float, float]] = []

    for op_idx, inst in enumerate(ops):
        op_name = str(inst.operator)
        args = list(inst.operands)
        if op_name == "q":
            ts_stack.append((cur_fs, cur_tc, cur_tw))
        elif op_name == "Q":
            if ts_stack:
                cur_fs, cur_tc, cur_tw = ts_stack.pop()
        elif op_name == "Tf" and len(args) >= 2 and is_pdf_number(args[1]):
            cur_fs = float(args[1])
        elif op_name == "Tc" and len(args) >= 1 and is_pdf_number(args[0]):
            cur_tc = float(args[0])
        elif op_name == "Tw" and len(args) >= 1 and is_pdf_number(args[0]):
            cur_tw = float(args[0])
        elif op_name == '"' and len(args) >= 2 and is_pdf_number(args[0]) and is_pdf_number(args[1]):
            cur_tw = float(args[0])
            cur_tc = float(args[1])

        if op_idx in drop:
            modified = True
            continue
        if op_idx in neutralize and not op_deletions.get(op_idx):
            new_ops.append(([], pikepdf.Operator("n")))
            modified = True
            continue
        items = op_deletions.get(op_idx)
        if not items:
            new_ops.append((args, inst.operator))
            continue

        if op_name == "TJ" and len(args) >= 1 and isinstance(args[0], pikepdf.Array):
            arr = list(args[0])
            by_elem: dict[int, list[TJSliceItem]] = {}
            for it in items:
                if it.elem_index >= 0:
                    by_elem.setdefault(it.elem_index, []).append(it)
            for elem_idx in sorted(by_elem.keys(), reverse=True):
                if 0 <= elem_idx < len(arr) and isinstance(arr[elem_idx], pikepdf.String):
                    replacement = _split_string_element(
                        bytes(arr[elem_idx]),
                        by_elem[elem_idx],
                        font_size=cur_fs,
                        char_space=cur_tc,
                        word_space=cur_tw,
                    )
                    arr[elem_idx : elem_idx + 1] = replacement
                    modified = True
            # Merge consecutive numbers in TJ array for cleaner stream
            merged_arr: list[Any] = []
            for el in arr:
                if is_pdf_number(el) and merged_arr and is_pdf_number(merged_arr[-1]):
                    merged_arr[-1] = decimal.Decimal(str(round(float(merged_arr[-1]) + float(el), 3)))
                else:
                    merged_arr.append(el)
            new_ops.append(([pikepdf.Array(merged_arr)], inst.operator))
        elif op_name in ("Tj", "'", '"'):
            str_idx = 2 if op_name == '"' else 0
            if len(args) > str_idx and isinstance(args[str_idx], pikepdf.String):
                if op_name == "'":
                    new_ops.append(([], pikepdf.Operator("T*")))
                elif op_name == '"':
                    new_ops.append(([args[0]], pikepdf.Operator("Tw")))
                    new_ops.append(([args[1]], pikepdf.Operator("Tc")))
                    new_ops.append(([], pikepdf.Operator("T*")))
                tj_parts = _split_string_element(
                    bytes(args[str_idx]),
                    items,
                    font_size=cur_fs,
                    char_space=cur_tc,
                    word_space=cur_tw,
                )
                new_ops.append(([pikepdf.Array(tj_parts)], pikepdf.Operator("TJ")))
                modified = True
            else:
                new_ops.append((args, inst.operator))
        else:
            new_ops.append((args, inst.operator))

    if not modified:
        return None
    return pikepdf.unparse_content_stream(new_ops)


def _count_form_refs(pdf: pikepdf.Pdf) -> dict[tuple[int, int], int]:
    counts: dict[tuple[int, int], int] = {}

    def walk_res(res: Any, page_seen: set[tuple[int, int]]) -> None:
        if not isinstance(res, pikepdf.Dictionary):
            return
        xobjs = res.get("/XObject")
        if not isinstance(xobjs, pikepdf.Dictionary):
            return
        for _, xobj in xobjs.items():
            if isinstance(xobj, pikepdf.Stream) and str(xobj.get("/Subtype", "")) == "/Form":
                og = xobj.objgen
                if og != (0, 0) and og not in page_seen:
                    page_seen.add(og)
                    counts[og] = counts.get(og, 0) + 1
                    walk_res(xobj.get("/Resources"), page_seen)

    for page in pdf.pages:
        walk_res(page.get("/Resources"), set())
    return counts


def _clone_form_stream(pdf: pikepdf.Pdf, src: pikepdf.Stream) -> pikepdf.Stream:
    cloned = pdf.make_stream(src.read_bytes())
    for k, v in src.items():
        if str(k) not in ("/Length", "/Filter", "/DecodeParms"):
            cloned[k] = pdf.copy_foreign(v) if getattr(v, "is_indirect", False) else v
    return cloned


def _resolve_writable_form(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    stream_id: str,
    ref_counts: dict[tuple[int, int], int],
    already_cloned: set[tuple[int, str]],
) -> pikepdf.Stream | None:
    """Walk stream_id like 'main/Fm0/Fm1', performing Copy-on-Write if shared >1 page."""
    parts = stream_id.split("/")[1:]
    curr: Any = page
    for depth, name in enumerate(parts):
        res = curr.get("/Resources")
        if not isinstance(res, pikepdf.Dictionary):
            return None
        xobjs = res.get("/XObject")
        if not isinstance(xobjs, pikepdf.Dictionary):
            return None
        key = pikepdf.Name("/" + name.lstrip("/"))
        if key not in xobjs:
            return None
        target = xobjs[key]
        if not isinstance(target, pikepdf.Stream):
            return None
        og = target.objgen
        if ref_counts.get(og, 1) > 1 and (og, stream_id) not in already_cloned:
            cloned = _clone_form_stream(pdf, target)
            xobjs[key] = cloned
            ref_counts[og] = ref_counts.get(og, 1) - 1
            already_cloned.add((cloned.objgen, stream_id))
            target = cloned
        curr = target
    return curr if isinstance(curr, pikepdf.Stream) else None


def _mount_inline_math_xobjects(pdf: pikepdf.Pdf, page: pikepdf.Page, page_ir: PageIR) -> None:
    """Create private Form XObjects /Fm_{block_id}_keep{n} for inline_formula tokens."""
    res = page.get("/Resources")
    if not isinstance(res, pikepdf.Dictionary):
        res = pikepdf.Dictionary()
        page["/Resources"] = res
    if "/XObject" not in res or not isinstance(res["/XObject"], pikepdf.Dictionary):
        res["/XObject"] = pikepdf.Dictionary()
    xobjs = res["/XObject"]

    # Cache parsed ops for main stream to copy exact font & glyph bytes
    try:
        main_ops = pikepdf.parse_content_stream(page)
    except Exception:
        main_ops = []

    for blk in page_ir.blocks:
        if blk.locked:
            continue
        for tok in blk.protected_tokens.values():
            if tok.kind != "inline_formula" or not tok.xobj_id or not tok.src_op_refs:
                continue
            xname = pikepdf.Name("/" + tok.xobj_id.lstrip("/"))
            if xname in xobjs:
                continue
            w = tok.bbox_size[0] if tok.bbox_size and len(tok.bbox_size) >= 2 else 12.0
            h = tok.bbox_size[1] if tok.bbox_size and len(tok.bbox_size) >= 2 else blk.style.font_size
            # Find active Tf before the first inline math op_index
            first_ref = tok.src_op_refs[0]
            first_op = first_ref.op_indices[0] if first_ref.op_indices else 0
            font_key = None
            font_sz = blk.style.font_size
            if first_ref.stream_id == "main":
                for oi in range(min(first_op, len(main_ops) - 1), -1, -1):
                    if str(main_ops[oi].operator) == "Tf" and len(main_ops[oi].operands) >= 2:
                        font_key = str(main_ops[oi].operands[0])
                        font_sz = abs(float(main_ops[oi].operands[1])) or font_sz
                        break
            # Build compact mini Form XObject drawing the kept formula bytes at (0, 0)
            glyph_bytes = bytearray()
            for ref in tok.src_op_refs:
                if ref.stream_id == "main" and ref.op_indices and ref.tj_slice:
                    oi = ref.op_indices[0]
                    if 0 <= oi < len(main_ops):
                        op_args = main_ops[oi].operands
                        if str(main_ops[oi].operator) == "TJ" and isinstance(op_args[0], pikepdf.Array):
                            for sl in ref.tj_slice:
                                if 0 <= sl.elem_index < len(op_args[0]) and isinstance(op_args[0][sl.elem_index], pikepdf.String):
                                    rb = bytes(op_args[0][sl.elem_index])
                                    bpc = sl.bytes_per_char
                                    glyph_bytes.extend(rb[sl.code_index * bpc : (sl.code_index + 1) * bpc])
                        elif str(main_ops[oi].operator) == "Tj" and isinstance(op_args[0], pikepdf.String):
                            rb = bytes(op_args[0])
                            for sl in ref.tj_slice:
                                bpc = sl.bytes_per_char
                                glyph_bytes.extend(rb[sl.code_index * bpc : (sl.code_index + 1) * bpc])
            if not glyph_bytes or not font_key:
                continue
            xstream_ops = [
                ([], pikepdf.Operator("BT")),
                ([pikepdf.Name(font_key), decimal.Decimal(str(round(font_sz, 2)))], pikepdf.Operator("Tf")),
                ([pikepdf.String(bytes(glyph_bytes))], pikepdf.Operator("Tj")),
                ([], pikepdf.Operator("ET")),
            ]
            form = pdf.make_stream(pikepdf.unparse_content_stream(xstream_ops))
            form["/Type"] = pikepdf.Name("/XObject")
            form["/Subtype"] = pikepdf.Name("/Form")
            form["/BBox"] = pikepdf.Array([0, -h * 0.25, w, h * 0.85])
            if "/Font" in res:
                form["/Resources"] = pikepdf.Dictionary({"/Font": res["/Font"]})
            xobjs[xname] = form


def _has_hollow_type3_font(page: pikepdf.Page) -> bool:
    """Detect Figma/Canva-style hollow Type3 fonts whose CharProcs contain only d0/d1 metrics."""
    res = page.get("/Resources")
    if not isinstance(res, pikepdf.Dictionary):
        return False
    fonts = res.get("/Font")
    if not isinstance(fonts, pikepdf.Dictionary):
        return False
    paint_tokens = {b"f", b"F", b"f*", b"S", b"s", b"B", b"B*", b"b", b"b*", b"Do", b"sh"}
    for fobj in fonts.values():
        if not isinstance(fobj, pikepdf.Dictionary) or str(fobj.get("/Subtype", "")) != "/Type3":
            continue
        cprocs = fobj.get("/CharProcs")
        if not isinstance(cprocs, pikepdf.Dictionary) or len(cprocs) < 3:
            continue
        sampled = 0
        painted = False
        for stream in cprocs.values():
            if not isinstance(stream, pikepdf.Stream):
                continue
            sampled += 1
            tokens = set(stream.read_bytes().split())
            if tokens & paint_tokens:
                painted = True
                break
            if sampled >= 8:
                break
        if sampled >= 3 and not painted:
            return True
    return False


def _color_from_ops(op_name: str, args: list[Any], cur: tuple[int, int, int]) -> tuple[int, int, int]:
    try:
        op_l = op_name.lower()
        nums = [float(a) for a in args if is_pdf_number(a)]
        if op_l == "rg" and len(nums) >= 3:
            return tuple(int(round(max(0.0, min(1.0, v)) * 255)) for v in nums[:3])  # type: ignore[return-value]
        if op_l == "g" and len(nums) >= 1:
            g = int(round(max(0.0, min(1.0, nums[0])) * 255))
            return (g, g, g)
        if op_l == "k" and len(nums) >= 4:
            c, m, y, k = [max(0.0, min(1.0, v)) for v in nums[:4]]
            return (
                int(round(255 * (1.0 - c) * (1.0 - k))),
                int(round(255 * (1.0 - m) * (1.0 - k))),
                int(round(255 * (1.0 - y) * (1.0 - k))),
            )
        if op_l in ("sc", "scn"):
            if len(nums) == 3:
                return tuple(int(round(max(0.0, min(1.0, v)) * 255)) for v in nums)  # type: ignore[return-value]
            if len(nums) == 1:
                g = int(round(max(0.0, min(1.0, nums[0])) * 255))
                return (g, g, g)
            if len(nums) == 4:
                c, m, y, k = [max(0.0, min(1.0, v)) for v in nums]
                return (
                    int(round(255 * (1.0 - c) * (1.0 - k))),
                    int(round(255 * (1.0 - m) * (1.0 - k))),
                    int(round(255 * (1.0 - y) * (1.0 - k))),
                )
    except Exception:
        pass
    return cur


def is_inline_underline_rect(
    vb: tuple[float, float, float, float],
    page_ir: PageIR,
    use_base_locked: bool,
    eff_height: float | None = None,
) -> bool:
    """Return True if a thin horizontal vector path is an inline text/link underline inside an unlocked block."""
    ux0, uy0, ux1, uy1 = vb
    uw = ux1 - ux0
    uh = eff_height if eff_height is not None else (uy1 - uy0)
    if uw < 5.0 or uh > 3.5 or uw < max(uh, 0.2) * 3.0:
        return False

    uy_mid = 0.5 * (uy0 + uy1)
    for grid in page_ir.table_grids:
        if ux0 < grid.bbox[2] + 3.0 and ux1 > grid.bbox[0] - 3.0:
            for cell in grid.cells:
                if abs(uy_mid - cell.bbox[1]) <= 2.5 or abs(uy_mid - cell.bbox[3]) <= 2.5:
                    return False

    for blk in page_ir.blocks:
        is_locked = blk.base_locked if use_base_locked else blk.locked
        if is_locked or blk.source_layer != "vector_text" or blk.block_type == "display_math" or len(blk.src_bbox) < 4:
            continue
        bx0, by0, bx1, by1 = blk.src_bbox[:4]
        fs = max(blk.style.font_size, 6.0)
        if uh > max(2.8, fs * 0.28) or uw < max(5.0, fs * 0.45):
            continue
        if ux0 < bx0 - 2.5 or ux1 > bx1 + 2.5:
            continue
        y_min = by0 + fs * 0.45
        y_max = by1 + (1.5 if blk.block_type == "table_cell" else min(3.0, fs * 0.28))
        if not (y_min <= uy_mid <= y_max):
            continue
        if blk.block_type in ("header", "footer") and uw >= page_ir.width * 0.65 and uy0 >= by1 - 0.2:
            continue
        if uw <= max(16.0, fs * 1.5) and any(
            tok and tok.kind == "inline_formula" for tok in blk.protected_tokens.values()
        ):
            continue
        return True
    return False


_TEXT_BULLET_PREFIX_CHARS = "•●◦▪■□◆◇▸▹►▻⁃‣–—-"
_NUMBERED_PREFIX_RE = re.compile(r"^(?:\(?\d{1,3}[\.\)\:]|[a-zA-Z][\.\)])\s")


def _lum(rgb: tuple[int, int, int]) -> float:
    return (rgb[0] + rgb[1] + rgb[2]) / 765.0


def _match_vector_list_markers(
    painted_paths: list[
        tuple[int, str, tuple[float, float, float, float], int, bool, tuple[int, int, int], float, bool, tuple[int, int, int], float]
    ],
    page_ir: PageIR,
    use_base_locked: bool,
) -> set[int]:
    """Detect standalone left-margin vector bullets, promote them to blk.list_marker, and return op indices to erase."""
    for blk in page_ir.blocks:
        blk.list_marker = None
        blk.fixed_left_marker = False
    if not painted_paths or not page_ir.blocks:
        return set()

    page_area = max(page_ir.width * page_ir.height, 1.0)
    non_bg_imgs = [
        img.bbox
        for img in page_ir.image_blocks
        if len(img.bbox) >= 4 and (img.bbox[2] - img.bbox[0]) * (img.bbox[3] - img.bbox[1]) < 0.70 * page_area
    ]
    small_paths = [
        p for p in painted_paths
        if 1.2 <= (p[2][2] - p[2][0]) <= 10.0 and 1.2 <= (p[2][3] - p[2][1]) <= 10.0
    ]
    if not small_paths:
        return set()

    promotable: list[tuple[Any, int, str, float, float, float, float, tuple[int, int, int], bool, float, float]] = []
    for blk in page_ir.blocks:
        is_locked = blk.base_locked if use_base_locked else blk.locked
        if (
            is_locked
            or blk.source_layer != "vector_text"
            or blk.block_type not in ("paragraph", "list_item")
            or blk.table_cell_ref is not None
            or blk.writing_mode != "horizontal"
            or abs(float(blk.rotation or 0.0)) > 1.0
            or len(blk.src_bbox) < 4
        ):
            continue
        stripped = (blk.src_text or "").lstrip()
        if not stripped or stripped[0] in _TEXT_BULLET_PREFIX_CHARS or _NUMBERED_PREFIX_RE.match(stripped):
            continue
        bx0, by0, bx1, _by1 = blk.src_bbox[:4]
        fs = max(blk.style.font_size, 6.0)
        max_sz = min(max(fs * 0.85, 6.5), 8.5)
        max_gap = max(fs * 2.8, 28.0)
        max_reach = max(fs * 3.6, 36.0)
        y_lo, y_hi = by0 - fs * 0.15, by0 + fs * 1.15
        if any(
            g.bbox[0] - 2.0 <= bx0 <= g.bbox[2] + 2.0 and g.bbox[1] - 2.0 <= by0 <= g.bbox[3] + 2.0
            for g in page_ir.table_grids
            if len(g.bbox) >= 4
        ):
            continue

        matched: list[Any] = []
        for p in small_paths:
            op_idx, op_name, (vx0, vy0, vx1, vy1), seg_count, has_re, fill_rgb, _eff_h, has_curve, stroke_rgb, eff_lw = p
            vw, vh = vx1 - vx0, vy1 - vy0
            if not (1.5 <= vw <= max_sz and 1.5 <= vh <= max_sz and 0.60 <= vw / max(vh, 1e-6) <= 1.65):
                continue
            gap = bx0 - vx1
            if vx1 > bx0 + 0.5 or not (1.5 <= gap <= max_gap) or (bx0 - vx0) > max_reach:
                continue
            vy_mid = 0.5 * (vy0 + vy1)
            if not (y_lo <= vy_mid <= y_hi):
                continue
            stroked = op_name in ("S", "s")
            if stroked:
                if eff_lw <= 0.05 or _lum(stroke_rgb) > 0.90:
                    continue
            elif _lum(fill_rgb) > 0.90:
                continue
            if any(vx0 < ib[2] and vx1 > ib[0] and vy0 < ib[3] and vy1 > ib[1] for ib in non_bg_imgs):
                continue
            if any(
                o.id != blk.id
                and len(o.src_bbox) >= 4
                and o.src_bbox[2] > vx0 - 2.0
                and o.src_bbox[0] < bx0 - 0.5
                and o.src_bbox[3] > by0 - 2.0
                and o.src_bbox[1] < by0 + fs * 1.2
                for o in page_ir.blocks
            ):
                continue
            # Scatter-plot / CAD cluster guard: skip when many off-column small paths surround this dot.
            off_col = sum(
                1
                for q in small_paths
                if q[0] != op_idx
                and abs(q[2][0] - vx0) > 2.5
                and abs(0.5 * (q[2][0] + q[2][2]) - 0.5 * (vx0 + vx1)) <= 60.0
                and abs(0.5 * (q[2][1] + q[2][3]) - vy_mid) <= 60.0
            )
            if off_col >= 6:
                continue
            matched.append(p)
        if not matched:
            continue
        matched.sort(key=lambda q: bx0 - q[2][2])
        best = matched[0]
        op_idx, op_name, (vx0, vy0, vx1, vy1), seg_count, has_re, fill_rgb, _eff_h, has_curve, stroke_rgb, eff_lw = best
        near_slot = sum(
            1
            for q in painted_paths
            if q[2][0] < vx1 + 3.5 and q[2][2] > vx0 - 3.5 and q[2][1] < vy1 + 3.5 and q[2][3] > vy0 - 3.5
            and (q[2][2] - q[2][0]) <= 14.0 and (q[2][3] - q[2][1]) <= 14.0
        )
        is_simple = has_re or (has_curve and 2 <= seg_count <= 8) or (not has_curve and 3 <= seg_count <= 5)
        if near_slot > 1 or not is_simple:
            blk.fixed_left_marker = True
            continue
        stroked = op_name in ("S", "s")
        color_rgb = stroke_rgb if stroked else fill_rgb
        shape = "circle" if has_curve else "rect"
        promotable.append((blk, op_idx, shape, vx0, vy0, vx1, vy1, color_rgb, stroked, eff_lw, bx0 - vx1))

    confirmed_by_op: dict[int, tuple[Any, str, float, float, float, float, tuple[int, int, int], bool, float, float]] = {}
    for i, cand in enumerate(promotable):
        blk, op_idx, shape, vx0, vy0, vx1, vy1, color_rgb, stroked, eff_lw, gap = cand
        vw, vh = vx1 - vx0, vy1 - vy0
        bx0, _by0, bx1, _by1 = blk.src_bbox[:4]
        col_peers = sum(
            1
            for j, oth in enumerate(promotable)
            if i != j
            and oth[2] == shape
            and abs(oth[3] - vx0) <= 2.0
            and abs((oth[5] - oth[3]) - vw) <= 1.2
            and abs(oth[0].src_bbox[0] - bx0) <= 4.0
        )
        isolated_single = False
        if col_peers == 0 and (bx1 - bx0) >= 120.0 and len((blk.src_text or "").strip()) >= 25:
            cx, cy = 0.5 * (vx0 + vx1), 0.5 * (vy0 + vy1)
            neighbors = sum(
                1
                for q in small_paths
                if q[0] != op_idx
                and abs(0.5 * (q[2][0] + q[2][2]) - cx) <= 30.0
                and abs(0.5 * (q[2][1] + q[2][3]) - cy) <= 30.0
            )
            isolated_single = neighbors == 0
        if col_peers == 0 and not isolated_single:
            continue
        prev = confirmed_by_op.get(op_idx)
        if prev is None or gap < prev[9]:
            confirmed_by_op[op_idx] = (blk, shape, vx0, vy0, vx1, vy1, color_rgb, stroked, eff_lw, gap)

    erase_ops: set[int] = set()
    for op_idx, (blk, shape, vx0, vy0, vx1, vy1, color_rgb, stroked, eff_lw, _gap) in confirmed_by_op.items():
        by0 = blk.src_bbox[1]
        bx0 = blk.src_bbox[0]
        fs = max(blk.style.font_size, 6.0)
        vy_mid = 0.5 * (vy0 + vy1)
        blk.list_marker = {
            "shape": shape,
            "dx": round(0.5 * (vx0 + vx1) - bx0, 2),
            "dy_ratio": round(max(0.15, min(0.85, (vy_mid - by0) / fs)), 3),
            "w": round(vx1 - vx0, 2),
            "h": round(vy1 - vy0, 2),
            "fill_rgb": list(color_rgb),
            "stroked": stroked,
            "line_width": round(eff_lw, 2),
        }
        erase_ops.add(op_idx)
    return erase_ops


def _find_faux_bold_paint_ops(
    ops: list[Any],
    page_ir: PageIR,
    use_base_locked: bool,
    has_hollow_type3: bool = False,
    ext_gs: Any = None,
) -> set[int]:
    """Identify faux-bold outlines, hollow-Type3/overlay glyph paths, and inline text/link underlines."""
    cbox = (
        page_ir.crop_box[0],
        page_ir.crop_box[1],
        page_ir.crop_box[2],
        page_ir.crop_box[3],
    )
    rot = page_ir.page_rotation
    ctm = Matrix.identity()
    fill_rgb: tuple[int, int, int] = (0, 0, 0)
    stroke_rgb: tuple[int, int, int] = (0, 0, 0)
    fill_alpha: float = 1.0
    text_rmode: int = 0
    line_width: float = 1.0
    stack: list[tuple[Matrix, tuple[int, int, int], tuple[int, int, int], float, int, float]] = []
    pts: list[tuple[float, float]] = []
    seg_count = 0
    has_re = False
    has_curve = False
    painted_paths: list[
        tuple[int, str, tuple[float, float, float, float], int, bool, tuple[int, int, int], float, bool, tuple[int, int, int], float]
    ] = []
    invisible_text_ops: set[int] = set()

    for op_idx, inst in enumerate(ops):
        op_name = str(inst.operator)
        args = inst.operands
        if op_name == "q":
            stack.append((ctm, fill_rgb, stroke_rgb, fill_alpha, text_rmode, line_width))
        elif op_name == "Q":
            if stack:
                ctm, fill_rgb, stroke_rgb, fill_alpha, text_rmode, line_width = stack.pop()
        elif op_name == "w" and len(args) >= 1:
            line_width = abs(float(args[0]))
        elif op_name == "gs" and len(args) >= 1 and isinstance(ext_gs, pikepdf.Dictionary):
            gso = ext_gs.get(str(args[0]))
            if isinstance(gso, pikepdf.Dictionary) and "/ca" in gso:
                fill_alpha = float(gso["/ca"])
        elif op_name == "Tr" and len(args) >= 1:
            text_rmode = int(float(args[0]))
        elif op_name in ("Tj", "TJ", "'", '"'):
            if fill_alpha <= 0.01 or text_rmode == 3:
                invisible_text_ops.add(op_idx)
        elif op_name in ("rg", "g", "k", "sc", "scn"):
            fill_rgb = _color_from_ops(op_name, list(args), fill_rgb)
        elif op_name in ("RG", "G", "K", "SC", "SCN"):
            stroke_rgb = _color_from_ops(op_name, list(args), stroke_rgb)
        elif op_name == "cm" and len(args) == 6:
            m = Matrix(*(float(x) for x in args))
            ctm = m.matmul(ctm)
        elif op_name in ("m", "l") and len(args) == 2:
            pts.append(ctm.transform_point(float(args[0]), float(args[1])))
            if op_name == "l":
                seg_count += 1
        elif op_name == "c" and len(args) == 6:
            for k in (0, 2, 4):
                pts.append(ctm.transform_point(float(args[k]), float(args[k + 1])))
            seg_count += 1
            has_curve = True
        elif op_name in ("v", "y") and len(args) == 4:
            for k in (0, 2):
                pts.append(ctm.transform_point(float(args[k]), float(args[k + 1])))
            seg_count += 1
            has_curve = True
        elif op_name == "re" and len(args) == 4:
            rx, ry, rw, rh = [float(v) for v in args]
            for px, py in ((rx, ry), (rx + rw, ry), (rx, ry + rh), (rx + rw, ry + rh)):
                pts.append(ctm.transform_point(px, py))
            has_re = True
        elif op_name in ("S", "s", "f", "F", "f*", "B", "B*", "b", "b*", "n"):
            if pts and op_name != "n":
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                vb = pdf_to_visual_bbox((min(xs), min(ys), max(xs), max(ys)), cbox, rot)
                eff_h = vb[3] - vb[1]
                ctm_scale = max((ctm.a * ctm.a + ctm.b * ctm.b) ** 0.5, (ctm.c * ctm.c + ctm.d * ctm.d) ** 0.5, 1e-6)
                eff_lw = line_width * ctm_scale
                if op_name in ("S", "s") and not has_re and seg_count <= 2:
                    eff_h = max(eff_h, eff_lw)
                painted_paths.append((op_idx, op_name, vb, seg_count, has_re, fill_rgb, eff_h, has_curve, stroke_rgb, eff_lw))
            pts = []
            seg_count = 0
            has_re = False
            has_curve = False

    if not painted_paths:
        for blk in page_ir.blocks:
            blk.list_marker = None
            blk.fixed_left_marker = False
        return set()

    neutralize: set[int] = set()
    for blk in page_ir.blocks:
        is_locked = blk.base_locked if use_base_locked else blk.locked
        if is_locked or len(blk.src_bbox) < 4:
            continue
        expanded = blk.src_text
        for k, tok in blk.protected_tokens.items():
            if tok and tok.text:
                expanded = expanded.replace(k, tok.text)
        n_non_ws = sum(1 for ch in expanded if not ch.isspace())
        if n_non_ws <= 0:
            continue

        bx0, by0, bx1, by1 = blk.src_bbox[:4]
        fs = max(blk.style.font_size, 6.0)
        max_w, max_h = max(fs * 1.8, 28.0), max(fs * 1.6, 26.0)
        glyph_cands = [
            p
            for p in painted_paths
            if p[1] in ("S", "s")
            and (
                not p[4]
                or ((p[2][2] - p[2][0]) <= fs * 0.9 and (p[2][3] - p[2][1]) <= fs * 0.35)
            )
            and p[2][0] >= bx0 - 3.5
            and p[2][1] >= by0 - 3.5
            and p[2][2] <= bx1 + 3.5
            and p[2][3] <= by1 + 3.5
            and (p[2][2] - p[2][0]) <= max_w
            and (p[2][3] - p[2][1]) <= max_h
        ]
        complex_cands = [p for p in glyph_cands if p[3] >= 6]
        if len(complex_cands) >= 2 and len(complex_cands) >= max(2, int(n_non_ws * 0.45)):
            for p in glyph_cands:
                neutralize.add(p[0])
            blk.style.is_bold = True

        blk_has_invisible_text = any(
            op_i in invisible_text_ops
            for ref in blk.stream_op_refs
            if ref.stream_id == "main"
            for op_i in ref.op_indices
        )
        if has_hollow_type3 or blk_has_invisible_text:
            bw = max(bx1 - bx0, 6.0)
            bh = max(by1 - by0, 6.0)
            blk_pad = (bx0 - 4.0, by0 - 4.0, bx1 + 4.0, by1 + 4.0)
            filled_cands = [
                p
                for p in painted_paths
                if p[1] in ("f", "F", "f*")
                and not p[4]
                and p[3] >= 12
                and (p[2][2] - p[2][0]) <= bw * 1.30 + 10.0
                and (p[2][3] - p[2][1]) <= bh * 1.65 + 10.0
                and bbox_ioa(p[2], blk_pad) >= 0.85
            ]
            if filled_cands:
                for p in filled_cands:
                    neutralize.add(p[0])
                if blk_has_invisible_text:
                    blk.style.is_bold = True
                for p in filled_cands:
                    if p[5] != (0, 0, 0):
                        blk.style.color_rgb = list(p[5])
                        break

    for op_idx, op_name, vb, seg_count, has_re, _fill_rgb, eff_h, has_curve, _stroke_rgb, _eff_lw in painted_paths:
        if has_curve:
            continue
        is_underline_shape = (
            has_re
            or (op_name in ("S", "s") and seg_count == 1)
            or (op_name in ("f", "F", "f*", "B", "B*", "b", "b*") and seg_count <= 5)
        )
        if is_underline_shape and is_inline_underline_rect(vb, page_ir, use_base_locked, eff_height=eff_h):
            neutralize.add(op_idx)
    neutralize.update(_match_vector_list_markers(painted_paths, page_ir, use_base_locked))
    return neutralize


def _is_monochrome_smask_image(xobj: Any) -> bool:
    """True when an /Image XObject carries an /SMask and its visible base pixels are monochrome."""
    if not isinstance(xobj, pikepdf.Stream) or str(xobj.get("/Subtype", "")) != "/Image":
        return False
    if "/SMask" not in xobj:
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            pil = pikepdf.PdfImage(xobj).as_pil_image()
        if pil.mode == "RGBA":
            arr = np.asarray(pil, dtype=np.float32)
            vis = arr[arr[:, :, 3] > 8.0][:, :3]
            rgb_px = vis if vis.shape[0] > 0 else arr[:, :, :3].reshape(-1, 3)
        else:
            rgb_px = np.asarray(pil.convert("RGB"), dtype=np.float32).reshape(-1, 3)
        if rgb_px.shape[0] == 0:
            return False
        return float(np.mean(np.std(rgb_px, axis=0))) <= 12.0
    except Exception:
        return False


def _find_text_drop_shadow_image_ops(
    ops: list[Any],
    page_ir: PageIR,
    xobjs: Any,
    use_base_locked: bool,
) -> set[int]:
    """Identify `Do` ops drawing monochrome /SMask drop-shadow strips tightly behind unlocked vector text."""
    if not ops or not isinstance(xobjs, pikepdf.Dictionary):
        return set()
    unlocked_boxes: list[tuple[float, float, float, float, float]] = []
    for blk in page_ir.blocks:
        is_locked = blk.base_locked if use_base_locked else blk.locked
        if is_locked or blk.source_layer != "vector_text" or len(blk.src_bbox) < 4:
            continue
        bx0, by0, bx1, by1 = [float(v) for v in blk.src_bbox[:4]]
        unlocked_boxes.append((bx0, by0, bx1, by1, max(by1 - by0, 4.0)))
    if not unlocked_boxes:
        return set()

    cbox = (
        page_ir.crop_box[0],
        page_ir.crop_box[1],
        page_ir.crop_box[2],
        page_ir.crop_box[3],
    )
    rot = page_ir.page_rotation
    ctm = Matrix.identity()
    stack: list[Matrix] = []
    mono_cache: dict[str, bool] = {}
    drop_ops: set[int] = set()

    for op_idx, inst in enumerate(ops):
        op_name = str(inst.operator)
        args = inst.operands
        if op_name == "q":
            stack.append(ctm)
        elif op_name == "Q":
            if stack:
                ctm = stack.pop()
        elif op_name == "cm" and len(args) == 6:
            ctm = Matrix(*(float(x) for x in args)).matmul(ctm)
        elif op_name == "Do" and len(args) >= 1:
            xname = str(args[0])
            pts = [ctm.transform_point(px, py) for px, py in ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0))]
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            ix0, iy0, ix1, iy1 = pdf_to_visual_bbox((min(xs), min(ys), max(xs), max(ys)), cbox, rot)
            ih = iy1 - iy0
            matched = False
            for bx0, by0, bx1, by1, bh in unlocked_boxes:
                if min(ix1, bx1) - max(ix0, bx0) <= 0.5 or min(iy1, by1) - max(iy0, by0) <= 0.5:
                    continue
                if ih > max(bh * 3.0, 26.0):
                    continue
                if iy0 < by0 - max(bh * 1.6, 10.0) or iy1 > by1 + max(bh * 1.6, 10.0):
                    continue
                if ix0 < bx0 - max(bh * 2.2, 14.0) or ix1 > bx1 + max(bh * 2.2, 14.0):
                    continue
                matched = True
                break
            if not matched:
                continue
            is_shadow = mono_cache.get(xname)
            if is_shadow is None:
                is_shadow = _is_monochrome_smask_image(xobjs.get(xname))
                mono_cache[xname] = is_shadow
            if is_shadow:
                drop_ops.add(op_idx)
    return drop_ops


def _collect_page_deletions(page_ir: PageIR, use_base_locked: bool) -> dict[str, dict[int, list[TJSliceItem]]]:
    """Group StreamOpRefs to delete by stream_id -> op_index -> list[TJSliceItem]."""
    per_stream: dict[str, dict[int, list[TJSliceItem]]] = {}
    for blk in page_ir.blocks:
        is_locked = blk.base_locked if use_base_locked else blk.locked
        if is_locked:
            continue
        for ref in blk.stream_op_refs:
            if not ref.op_indices or not ref.tj_slice:
                continue
            op_map = per_stream.setdefault(ref.stream_id, {})
            for op_idx in ref.op_indices:
                op_map.setdefault(op_idx, []).extend(ref.tj_slice)
    return per_stream


def _apply_embedded_ocr_patches(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    page_ir: PageIR,
    use_base_locked: bool = True,
) -> None:
    """Erase unlocked embedded-image prose blocks cleanly via small background-colored vector patches."""
    mbox = [float(x) for x in page.mediabox]
    cbox = [float(x) for x in page.get("/CropBox", mbox)]
    cbox_t = (cbox[0], cbox[1], cbox[2], cbox[3])
    rot = int(page.get("/Rotate", 0) or 0) % 360
    cmds: list[str] = []
    for blk in page_ir.blocks:
        is_locked = blk.base_locked if use_base_locked else blk.locked
        if is_locked or blk.source_layer != "ocr_image":
            continue
        is_rot = abs(float(blk.rotation or 0.0)) > 1.0
        target_boxes = (blk.ocr_line_bboxes or [blk.src_bbox]) if is_rot else [blk.src_bbox]
        pad = 0.5 if is_rot else 1.5
        bg = blk.style.bg_color_rgb or [255, 255, 255]
        r, g, b = [max(0.0, min(1.0, float(c) / 255.0)) for c in bg[:3]]
        for tb in target_boxes:
            vx0 = max(0.0, tb[0] - pad)
            vy0 = max(0.0, tb[1] - pad)
            vx1 = min(page_ir.width, tb[2] + pad)
            vy1 = min(page_ir.height, tb[3] + pad)
            p0 = visual_to_pdf_point(vx0, vy0, cbox_t, rot)
            p1 = visual_to_pdf_point(vx1, vy1, cbox_t, rot)
            px0, py0 = min(p0[0], p1[0]), min(p0[1], p1[1])
            pw, ph = abs(p1[0] - p0[0]), abs(p1[1] - p0[1])
            if pw <= 0.5 or ph <= 0.5:
                continue
            cmds.append(f"q {r:.4f} {g:.4f} {b:.4f} rg {px0:.3f} {py0:.3f} {pw:.3f} {ph:.3f} re f Q\n")
    if cmds:
        page.contents_add(pdf.make_stream("".join(cmds).encode("ascii")))


def _strip_link_underline_annots(page: pikepdf.Page, page_ir: PageIR, use_base_locked: bool) -> None:
    """Clear underline /BS borders on /Link annotations overlapping unlocked native text blocks."""
    annots = page.get("/Annots")
    if not isinstance(annots, pikepdf.Array):
        return
    cbox = (
        page_ir.crop_box[0],
        page_ir.crop_box[1],
        page_ir.crop_box[2],
        page_ir.crop_box[3],
    )
    rot = page_ir.page_rotation
    unlocked_boxes = [
        tuple(b.src_bbox[:4])
        for b in page_ir.blocks
        if not (b.base_locked if use_base_locked else b.locked)
        and b.source_layer == "vector_text"
        and len(b.src_bbox) >= 4
    ]
    if not unlocked_boxes:
        return
    for an in annots:
        annot = an.get_object() if hasattr(an, "get_object") else an
        if not isinstance(annot, pikepdf.Dictionary) or str(annot.get("/Subtype")) != "/Link":
            continue
        bs = annot.get("/BS")
        if not isinstance(bs, pikepdf.Dictionary) or str(bs.get("/S")) != "/U":
            continue
        w_val = float(bs.get("/W", 1))
        if w_val <= 0:
            continue
        rect = annot.get("/Rect")
        if not rect or len(rect) < 4:
            continue
        vals = [float(x) for x in rect[:4]]
        vb = pdf_to_visual_bbox((min(vals[0], vals[2]), min(vals[1], vals[3]), max(vals[0], vals[2]), max(vals[1], vals[3])), cbox, rot)
        if any(bbox_ioa(vb, bx) >= 0.35 for bx in unlocked_boxes):
            bs["/W"] = 0
            annot["/Border"] = pikepdf.Array([0, 0, 0])


def strip_page_in_pdf(
    pdf: pikepdf.Pdf,
    page_idx: int,
    page_ir: PageIR,
    ref_counts: dict[tuple[int, int], int],
    use_base_locked: bool = True,
    source_ref_path: Optional[Path | str] = None,
) -> Optional[InkEraseStats]:
    """Mutate one page in `pdf` in place to strip unlocked blocks, inpaint OCR raster pages, and mount math XObjects.

    Returns the vector-outline erasure stats for this page (``None`` when erasure did not apply).
    """
    if not use_base_locked and getattr(page_ir, "page_bypass_original", False):
        return None
    if page_ir.preflight.route_channel == "ocr_inpainted":
        if source_ref_path is None:
            return None
        png_bytes = render_page_png(source_ref_path, page_idx, scale=ocr_render_scale(page_ir.width, page_ir.height))
        with Image.open(io.BytesIO(png_bytes)) as src_img:
            # Identical deterministic preprocess as Pass 3 OCR so boxes and raster stay pixel aligned.
            photo_img, _skew = preprocess_photo_image(src_img)
            clean_img = inpaint_page_image(
                photo_img,
                page_ir.width,
                page_ir.height,
                page_ir.blocks,
                use_base_locked=use_base_locked,
            )
            # Remove the chop raster from the base: Pass 9 re-stamps it above the translated text.
            overlay_dir = Path(source_ref_path).parent
            for rel in page_ir.foreground_overlays:
                clean_img = erase_red_seal_from_raster(clean_img, overlay_dir / rel)
        replace_page_with_raster_image(pdf, page_idx, clean_img, page_ir)
        return None
    if page_ir.preflight.route_channel != "native_vector":
        return None
    page = pdf.pages[page_idx]
    _mount_inline_math_xobjects(pdf, page, page_ir)
    _strip_link_underline_annots(page, page_ir, use_base_locked=use_base_locked)
    per_stream = _collect_page_deletions(page_ir, use_base_locked=use_base_locked)

    try:
        main_ops = list(pikepdf.parse_content_stream(page))
    except Exception:
        main_ops = []
    hollow_t3 = _has_hollow_type3_font(page)
    res = page.get("/Resources")
    ext_gs = res.get("/ExtGState") if isinstance(res, pikepdf.Dictionary) else None
    faux_bold_ops = _find_faux_bold_paint_ops(
        main_ops, page_ir, use_base_locked=use_base_locked, has_hollow_type3=hollow_t3, ext_gs=ext_gs
    )
    shadow_img_ops = _find_text_drop_shadow_image_ops(
        main_ops,
        page_ir,
        res.get("/XObject") if isinstance(res, pikepdf.Dictionary) else None,
        use_base_locked=use_base_locked,
    )

    has_ocr_patches = any(
        not (b.base_locked if use_base_locked else b.locked) and b.source_layer == "ocr_image"
        for b in page_ir.blocks
    )
    # Outlined-copy pages need a second eraser: their text operators paint nothing, so the TJ
    # surgery above is a no-op on pixels. The scan follows Do into Form XObjects and checks the
    # hollow-Type3 / Tr-3 text signal, not subpath counts alone (see outlined_ink.py).
    ink_scan = inspect_page_ink(page, page_ir, use_base_locked) if _outlined_ink_enabled() else None
    ink_candidate = bool(ink_scan is not None and ink_scan.candidate)
    if not per_stream and not faux_bold_ops and not shadow_img_ops and not has_ocr_patches and not ink_candidate:
        return None

    if "main" in per_stream or faux_bold_ops or shadow_img_ops:
        new_main = _apply_deletions_to_stream(
            page,
            per_stream.get("main", {}),
            neutralize_paint_ops=faux_bold_ops,
            parsed_ops=main_ops if main_ops else None,
            drop_ops=shadow_img_ops,
        )
        if new_main is not None:
            page.Contents = pdf.make_stream(new_main)

    cloned_set: set[tuple[int, str]] = set()
    for sid, op_map in per_stream.items():
        if sid == "main":
            continue
        target_xobj = _resolve_writable_form(pdf, page, sid, ref_counts, cloned_set)
        if target_xobj is not None:
            new_sub = _apply_deletions_to_stream(target_xobj, op_map)
            if new_sub is not None:
                target_xobj.write(new_sub)

    if has_ocr_patches:
        _apply_embedded_ocr_patches(pdf, page, page_ir, use_base_locked=use_base_locked)

    if not ink_candidate:
        return None

    def _writable(stream_id: str) -> Optional[pikepdf.Stream]:
        if stream_id == "main":
            return page.Contents
        return _resolve_writable_form(pdf, page, stream_id, ref_counts, cloned_set)

    ink_stats = erase_page_ink(pdf, page, page_ir, _writable, use_base_locked=use_base_locked)
    return ink_stats


_MAX_IN_MEM_PDF_BYTES = 64 * 1024 * 1024


def _open_pdf_snapshot(path: Path) -> pikepdf.Pdf:
    """Open a PDF without retaining a Windows mmap file lock on small/medium files."""
    if path.stat().st_size <= _MAX_IN_MEM_PDF_BYTES:
        with PDFIUM_LOCK:
            raw = path.read_bytes()
        return pikepdf.open(io.BytesIO(raw))
    return pikepdf.open(path)


def _atomic_replace_pdf(tmp_path: Path, target: Path) -> None:
    """Replace target with tmp_path safely on Windows, retrying transient reader locks."""
    last_err: Optional[OSError] = None
    for attempt in range(20):
        with PDFIUM_LOCK:
            try:
                os.replace(tmp_path, target)
                return
            except PermissionError as exc:
                last_err = exc
        if attempt == 2:
            gc.collect()
        time.sleep(min(0.02 * (attempt + 1), 0.15))
    if last_err is not None:
        raise last_err


def run_pass5_clean_base(
    source_ref_path: Path | str,
    clean_base_path: Path | str,
    pages_ir: list[PageIR],
    *,
    base_pdf_path: Optional[Path | str] = None,
    on_progress: Optional[Callable[[int, int], Any]] = None,
) -> Path:
    """Generate clean_base.pdf from source_ref.pdf (or merge into base_pdf_path) using base_locked flags."""
    target = Path(clean_base_path)
    open_src = Path(base_pdf_path) if (base_pdf_path is not None and Path(base_pdf_path).is_file()) else Path(source_ref_path)
    tmp_path = target.with_name(f"{target.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with _open_pdf_snapshot(open_src) as pdf:
            ref_counts = _count_form_refs(pdf)
            ocr_pages_done = 0
            total = len(pages_ir)
            ink_pages: list[PageIR] = []
            for idx_i, p_ir in enumerate(pages_ir):
                ink_stats = strip_page_in_pdf(
                    pdf, p_ir.page_index, p_ir, ref_counts, use_base_locked=True, source_ref_path=source_ref_path
                )
                if ink_stats is not None:
                    # Every candidate page is pixel-verified, including ones that dropped nothing: that
                    # is precisely the pre-fix failure mode (TJ surgery deleted invisible operators).
                    p_ir.outlined_ink = _report_from_stats(ink_stats)
                    ink_pages.append(p_ir)
                if p_ir.preflight.route_channel == "ocr_inpainted":
                    ocr_pages_done += 1
                    # Inpainting allocates a full-page raster per OCR page; force a collection
                    # every 20 such pages so a 500+ page scan job does not grow unbounded.
                    if ocr_pages_done % 20 == 0 and idx_i < total - 1:
                        gc.collect()
                if on_progress is not None:
                    on_progress(idx_i + 1, total)
            pdf.save(tmp_path)
        _atomic_replace_pdf(tmp_path, target)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    if ink_pages and _outlined_ink_gate_enabled():
        _verify_ink_erasure(source_ref_path, target, ink_pages)
        failed = [p for p in ink_pages if p.outlined_ink is not None and p.outlined_ink.gate == "fail"]
        if failed:
            _raster_fallback_pages(source_ref_path, target, failed)
    return target


def _report_from_stats(stats: InkEraseStats) -> OutlinedInkReport:
    return OutlinedInkReport(
        streams=stats.streams,
        subpaths=stats.subpaths,
        dropped=stats.dropped,
        kept=stats.kept,
        mixed_paths=stats.mixed_paths,
        kept_rect=stats.kept_rect,
        kept_clip=stats.kept_clip,
    )


def _apply_gate_result(report: OutlinedInkReport, effect: Optional[dict[str, Any]]) -> None:
    if not effect:
        report.gate = "skipped"
        return
    report.changed_ratio = effect.get("changed_ratio")
    report.residual_ratio = effect.get("residual_ratio")
    report.blocks_total = int(effect.get("blocks_total", 0))
    report.blocks_evaluated = int(effect.get("blocks_evaluated", 0))
    report.stalled_blocks = list(effect.get("stalled_blocks") or [])
    report.stalled_share = float(effect.get("stalled_share", 0.0))
    if not report.blocks_evaluated:
        report.gate = "skipped"
    elif report.stalled_blocks:
        report.gate = "fail"
    else:
        report.gate = "ok"


def _verify_ink_erasure(
    source_ref_path: Path | str,
    clean_base_path: Path | str,
    ink_pages: list[PageIR],
) -> None:
    """Prove the erase on pixels, per block.

    A single page-wide average lies on mixed pages: stripping one real-font heading changes >1% of
    the page area and would mark a page "ok" while every outlined body block still sits untouched.
    So the gate requires that no measurable block stayed visually identical to its source.

    Failed pages are flagged ``WARN_OUTLINED_INK_RESIDUAL`` and handed to `_raster_fallback_pages`.
    """
    try:
        effects = ink_erase_gate_pages(source_ref_path, clean_base_path, ink_pages, use_base_locked=True)
    except Exception as exc:
        log.warning("outlined-ink pixel gate could not open the PDFs: %s", exc)
        return
    for p_ir in ink_pages:
        if p_ir.outlined_ink is None:
            continue
        _apply_gate_result(p_ir.outlined_ink, effects.get(p_ir.page_index))
        if p_ir.outlined_ink.gate == "fail" and WARN_OUTLINED_INK_RESIDUAL not in p_ir.runtime_warnings:
            p_ir.runtime_warnings.append(WARN_OUTLINED_INK_RESIDUAL)


def _raster_fallback_pages(
    source_ref_path: Path | str,
    target_base_path: Path | str,
    pages_ir: list[PageIR],
    scale: float = 2.0,
) -> None:
    """Rasterise + inpaint pages whose vector outline ink survived the erase.

    Inpainted pages are the conservative trunk: they lose vector crispness on that page but never
    ship a double-printed one. Callers pass no lock flags: the fallback only runs on a page whose
    unlocked blocks could not be cleared, and a locked block's ink stays in the rendered raster.
    """
    if not pages_ir:
        return
    from fidelpdf.pdfium_guard import PDFIUM_LOCK

    prepared: dict[int, Any] = {}
    for p_ir in pages_ir:
        png_bytes = render_page_png(
            source_ref_path,
            p_ir.page_index,
            scale=min(scale, ocr_render_scale(p_ir.width, p_ir.height)),
        )
        with Image.open(io.BytesIO(png_bytes)) as src_img:
            # Identical deterministic preprocess as Pass 3 OCR so boxes and raster stay pixel aligned.
            photo_img, _skew = preprocess_photo_image(src_img)
            clean_img = inpaint_page_image(photo_img, p_ir.width, p_ir.height, p_ir.blocks, use_base_locked=True)
            prepared[p_ir.page_index] = clean_img

    target = Path(target_base_path)
    tmp_path = target.with_name(f"{target.name}.{uuid.uuid4().hex[:8]}.fb.tmp")
    try:
        with _open_pdf_snapshot(target) as pdf:
            for p_ir in pages_ir:
                clean_img = prepared[p_ir.page_index]
                replace_page_with_raster_image(pdf, p_ir.page_index, clean_img, p_ir)
                # Same normalisation the Parse stage applies to OCR pages: visual coordinates, no rotation.
                norm_box = [0.0, 0.0, round(float(p_ir.width), 2), round(float(p_ir.height), 2)]
                p_ir.media_box = list(norm_box)
                p_ir.crop_box = list(norm_box)
                p_ir.page_rotation = 0
                p_ir.preflight.route_channel = "ocr_inpainted"
                if p_ir.outlined_ink is not None:
                    p_ir.outlined_ink.gate = "fallback_raster"
                    p_ir.outlined_ink.fallback = "raster_inpaint"
                p_ir.runtime_warnings = [w for w in p_ir.runtime_warnings if w != WARN_OUTLINED_INK_RESIDUAL]
            pdf.save(tmp_path)
        _atomic_replace_pdf(tmp_path, target)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def rebuild_single_page_base(
    source_ref_path: Path | str,
    target_base_path: Path | str,
    page_ir: PageIR,
) -> Path:
    """Single-page re-strip from source_ref.pdf onto target_base_path (CoW lock toggle).

    Keeps the outline-ink telemetry honest: stats are recorded, the pixel gate is applied to this
    page only, and the raster fallback runs here too if vector erase cannot clear the block.
    """
    target = Path(target_base_path)
    tmp_path = target.with_name(f"{target.name}.{uuid.uuid4().hex[:8]}.rb.tmp")
    try:
        with _open_pdf_snapshot(Path(source_ref_path)) as src_pdf, _open_pdf_snapshot(target) as dst_pdf:
            ref_counts = _count_form_refs(src_pdf)
            ink_stats = strip_page_in_pdf(
                src_pdf, page_ir.page_index, page_ir, ref_counts, use_base_locked=False, source_ref_path=source_ref_path
            )
            dst_pdf.pages[page_ir.page_index] = src_pdf.pages[page_ir.page_index]
            dst_pdf.save(tmp_path)
        _atomic_replace_pdf(tmp_path, target)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    if ink_stats is not None:
        page_ir.outlined_ink = _report_from_stats(ink_stats)
        if _outlined_ink_gate_enabled():
            try:
                effects = ink_erase_gate_pages(source_ref_path, target_base_path, [page_ir], use_base_locked=False)
                _apply_gate_result(page_ir.outlined_ink, effects.get(page_ir.page_index))
            except Exception as exc:
                log.warning("outlined-ink single-page gate failed for page %s: %s", page_ir.page_index, exc)
            if page_ir.outlined_ink.gate == "fail":
                if WARN_OUTLINED_INK_RESIDUAL not in page_ir.runtime_warnings:
                    page_ir.runtime_warnings.append(WARN_OUTLINED_INK_RESIDUAL)
                _raster_fallback_pages(source_ref_path, target_base_path, [page_ir])
    return Path(target_base_path)
