"""Pass 9: VectorOverlayWriter (CIDFontType2 overlay, inline XObjects, outlines, 3 export modes)."""

from __future__ import annotations

import decimal
import io
import math
import os
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import pikepdf
from PIL import Image

from fidelpdf.fonts.embedder import EmbeddedFontHandle, subset_and_embed_font
from fidelpdf.fonts.resolver import FontSpec, resolve_font
from fidelpdf.geometry import visual_dimensions, visual_to_pdf_point, visual_to_pdf_text_matrix
from fidelpdf.ir.schema import BlockIR, IRDocument, OutlineNode, PageIR
from fidelpdf.langs import has_ltr_strong, mirror_rtl_punctuation
from fidelpdf.passes.pass7_typesetter import expand_display_tokens, project_spans_to_expanded, span_font_size_at
from fidelpdf.pdfium_guard import PDFIUM_LOCK


def _hex_gid_bytes(gids: list[int]) -> bytes:
    """Pack GIDs as 2-byte big-endian bytes for pikepdf.String inside Identity-H TJ."""
    out = bytearray()
    for g in gids:
        out.append((g >> 8) & 0xFF)
        out.append(g & 0xFF)
    return bytes(out)


def _format_num(val: float) -> str:
    return f"{val:.4f}".rstrip("0").rstrip(".") or "0"


def _fmt(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".") or "0"


def _color_cmd(color_rgb: Optional[list[int]], color_cmyk: Optional[list[float]] = None) -> str:
    if color_cmyk and len(color_cmyk) == 4:
        c, m_v, y_v, k_v = color_cmyk
        return f"{_format_num(c)} {_format_num(m_v)} {_format_num(y_v)} {_format_num(k_v)} k\n"
    rgb = color_rgb or [0, 0, 0]
    r, g, b = [max(0.0, min(1.0, v / 255.0)) for v in rgb[:3]]
    return f"{_format_num(r)} {_format_num(g)} {_format_num(b)} rg\n"


def _span_text_and_runs(blk: BlockIR) -> tuple[str, list[tuple[int, int, bool, bool, list[int]]]]:
    """Return (text_in_run_coords, valid_runs) for a block, expanding plain-text {{KEEP_n}} tokens."""
    spans = getattr(blk, "spans", None) or []
    text = blk.dst_text if blk.dst_text is not None else blk.src_text
    if not spans or not text:
        return text, []
    return project_spans_to_expanded(text, blk.protected_tokens or {}, spans)


def _span_runs_for_block(blk: BlockIR) -> list[tuple[int, int, bool, bool, list[int]]]:
    """Valid translated style runs of a block, expressed in expanded-text coordinates."""
    _exp, runs = _span_text_and_runs(blk)
    return runs


def _style_at(
    pos: int,
    runs: list[tuple[int, int, bool, bool, list[int]]],
    default: tuple[bool, bool, Optional[list[int]]] = (False, False, None),
) -> tuple[bool, bool, Optional[list[int]]]:
    for s, e, bold, italic, rgb in runs:
        if s <= pos < e:
            return bold, italic, rgb
    return default


def _split_by_style(
    text: str,
    start_off: int,
    runs: list[tuple[int, int, bool, bool, list[int]]],
    default: tuple[bool, bool, Optional[list[int]]] = (False, False, None),
) -> list[tuple[str, bool, bool, Optional[list[int]]]]:
    """Slice one rendered line into (text, bold, italic, rgb) chunks at span boundaries.

    Characters outside every span use the block's own default style, so a partially-annotated
    paragraph still renders its untouched regions with the original face and colour.
    """
    if not runs or not text:
        return [(text, default[0], default[1], default[2])] if text else []
    segments: list[tuple[str, bool, bool, Optional[list[int]]]] = []
    cur_start = 0
    cur_style = _style_at(start_off, runs, default)
    for i in range(1, len(text) + 1):
        nxt = _style_at(start_off + i, runs, default) if i < len(text) else None
        if nxt is None or nxt != cur_style:
            seg = text[cur_start:i]
            if seg:
                segments.append((seg, cur_style[0], cur_style[1], cur_style[2]))
            cur_start = i
            if nxt is not None:
                cur_style = nxt
    return segments


def _draw_tj(
    text: str,
    handle: EmbeddedFontHandle,
    fs: float,
    ls: float,
    cur_vx: float,
    cur_vy: float,
    cbox_t: tuple[float, float, float, float],
    page_rot: int,
    block_rot: float,
    horiz_scale: float = 100.0,
) -> tuple[str, float]:
    """Emit one TJ run at (cur_vx, cur_vy); return (pdf chunk, advance_pt)."""
    run = handle.shape_line(text, letter_spacing_em=ls)
    if not run.gids:
        return "", 0.0
    a, b, c, d, e, f = visual_to_pdf_text_matrix(cur_vx, cur_vy, cbox_t, page_rot, block_rot)
    tm_str = (
        f"{_format_num(a * fs)} {_format_num(b * fs)} {_format_num(c * fs)} {_format_num(d * fs)} "
        f"{_format_num(e)} {_format_num(f)} Tm"
    )
    parts: list[str] = []
    for gid, x_adv_em in zip(run.gids, run.x_advances):
        parts.append(f"<{gid:04X}>")
        adj = handle.default_widths_1000.get(gid, 1000) - x_adv_em
        if abs(adj) >= 0.5:
            parts.append(f"{adj:.2f}")
    tz_prefix = f"{horiz_scale:.1f} Tz " if horiz_scale < 99.5 else ""
    tz_suffix = " 100 Tz" if horiz_scale < 99.5 else ""
    chunk = f"BT /{handle.resource_name.lstrip('/')} 1 Tf {tz_prefix}{tm_str} [{' '.join(parts)}] TJ{tz_suffix} ET\n"
    return chunk, (run.total_advance_em / 1000.0) * fs * (horiz_scale / 100.0)


def _locate_token(text: str, tok: str, pos: int) -> tuple[int, int]:
    """Return `(start, end)` of `tok` at/after `pos`, tolerating collapsed whitespace.

    `end` is the real cursor after matching, so soft-broken hyphens (inserted "-" with no
    source char) never shift the next token.
    """
    if not tok:
        return pos, pos
    if tok.startswith("{{KEEP_"):
        idx = text.find(tok, pos)
        return (idx, idx + len(tok)) if idx >= 0 else (pos, pos)
    if tok.isspace():
        i = pos
        while i < len(text) and not text[i].isspace():
            i += 1
        return (i, i + 1) if i < len(text) else (pos, pos)
    i = pos
    n = len(text)
    while i < n and text[i].isspace():
        i += 1
    start = i
    for ch in tok:
        if i >= n:
            return start, i
        if text[i] == ch:
            i += 1
            continue
        if ch == " ":
            while i < n and text[i].isspace():
                i += 1
            continue
        if ch == "-":
            # Soft-broken compounds carry an inserted "-" the source never had. Skipping it
            # without searching prevents jumping to a *later* real hyphen ("self-check").
            continue
        j = text.find(ch, i)
        if j < 0:
            return start, i
        i = j + 1
    return start, i


def _align_token_offsets(
    blk: BlockIR,
    tok_lines: list[list[str]],
    base_text: Optional[str] = None,
) -> list[list[int]]:
    """Explicit character offset of every rendered token inside `dst_text` (D3).

    The wrapper splits CJK per character and collapses whitespace runs, so
    `sum(len(tok))` drifts away from the real offset. Walking both sequences once gives
    exact starts, which is what per-span bold/italic/colour slicing needs.
    """
    text = base_text if base_text is not None else (blk.dst_text if blk.dst_text is not None else blk.src_text)
    pos = 0
    out: list[list[int]] = []
    for line in tok_lines:
        starts: list[int] = []
        for tok in line:
            start, end = _locate_token(text, tok, pos)
            starts.append(start)
            if tok and end > start:
                pos = min(len(text), end)
        out.append(starts)
    return out


def _draw_list_marker(
    marker: dict[str, Any],
    cx: float,
    cy: float,
    cbox_t: tuple[float, float, float, float],
    page_rot: int,
) -> str:
    """Re-render a promoted vector list bullet centered at visual (cx, cy)."""
    rx = max(float(marker.get("w", 3.6)), 1.0) * 0.5
    ry = max(float(marker.get("h", 3.6)), 1.0) * 0.5
    rgb = marker.get("fill_rgb") or [0, 0, 0]
    r, g, b = [max(0.0, min(1.0, float(v) / 255.0)) for v in rgb[:3]]
    stroked = bool(marker.get("stroked", False))
    if stroked:
        lw = max(float(marker.get("line_width", 0.5)), 0.1)
        style_cmd = f"{_format_num(r)} {_format_num(g)} {_format_num(b)} RG {_format_num(lw)} w "
        paint_op = "S"
    else:
        style_cmd = f"{_format_num(r)} {_format_num(g)} {_format_num(b)} rg "
        paint_op = "f"

    def _pt(vx: float, vy: float) -> str:
        px, py = visual_to_pdf_point(vx, vy, cbox_t, page_rot)
        return f"{_format_num(px)} {_format_num(py)}"

    if marker.get("shape") == "circle":
        k = 0.5522847498
        kx, ky = rx * k, ry * k
        path = (
            f"{_pt(cx + rx, cy)} m "
            f"{_pt(cx + rx, cy + ky)} {_pt(cx + kx, cy + ry)} {_pt(cx, cy + ry)} c "
            f"{_pt(cx - kx, cy + ry)} {_pt(cx - rx, cy + ky)} {_pt(cx - rx, cy)} c "
            f"{_pt(cx - rx, cy - ky)} {_pt(cx - kx, cy - ry)} {_pt(cx, cy - ry)} c "
            f"{_pt(cx + kx, cy - ry)} {_pt(cx + rx, cy - ky)} {_pt(cx + rx, cy)} c"
        )
    else:
        path = (
            f"{_pt(cx - rx, cy - ry)} m "
            f"{_pt(cx + rx, cy - ry)} l "
            f"{_pt(cx + rx, cy + ry)} l "
            f"{_pt(cx - rx, cy + ry)} l h"
        )
    return f"q {style_cmd}{path} {paint_op} Q\n"


def _build_page_overlay_bytes(
    page_ir: PageIR,
    font_handles: dict[tuple[str, int], EmbeddedFontHandle],
) -> bytes:
    cbox_t = (
        float(page_ir.crop_box[0]),
        float(page_ir.crop_box[1]),
        float(page_ir.crop_box[2]),
        float(page_ir.crop_box[3]),
    )
    rot = page_ir.page_rotation
    chunks: list[str] = ["q\n"]

    for blk in page_ir.blocks:
        if blk.locked or getattr(blk, "erased", False) or blk.typeset_result is None:
            continue
        tr = blk.typeset_result
        fs = max(tr.fitted_font_size, 4.0)
        lh = max(tr.fitted_line_height, 1.0)
        ls = tr.letter_spacing
        lx0, ly0, lx1, ly1 = blk.layout_bbox
        box_w = max(lx1 - lx0, 10.0)
        box_h = max(ly1 - ly0, fs)

        tok_lines = tr.line_tokens or [[ln] for ln in tr.lines]
        n_lines = max(len(tok_lines), 1)
        total_h = fs + (n_lines - 1) * fs * lh

        raw_full = blk.dst_text if blk.dst_text is not None else blk.src_text
        plain_for_font = "".join(v for k, v in expand_display_tokens(blk, raw_full) if k == "text")
        use_cond = bool(getattr(tr, "use_condensed", False))
        spec = resolve_font(
            blk.style.font_family, blk.style.is_bold, blk.style.is_italic, plain_for_font or raw_full, condensed=use_cond
        )
        handle = font_handles.get((spec.path, spec.font_number))
        if handle is None:
            continue

        # D1: anchor on the real (subset) hhea ascent instead of the 0.85 em estimate, so
        # CJK and Latin faces share one baseline.
        ascent = handle.ascent_em if handle.ascent_em > 0 else 0.85
        if blk.style.valign == "middle":
            y0_base = ly0 + max(0.0, (box_h - total_h) * 0.5) + fs * ascent
        elif blk.style.valign == "bottom":
            y0_base = ly1 - total_h + fs * ascent
        else:
            y0_base = ly0 + fs * ascent

        # G5: per-span bold/italic/colour runs (empty unless translated span offsets are valid).
        span_text, runs = _span_text_and_runs(blk)
        span_handles: dict[tuple[bool, bool], Optional[EmbeddedFontHandle]] = {}
        if runs:
            def_style = (bool(blk.style.is_bold), bool(blk.style.is_italic))
            span_handles[def_style] = handle
            has_cjk_blk = any("\u4e00" <= ch <= "\u9fff" for ch in plain_for_font)
            for s, e, bold, italic, _rgb in runs:
                if (bold, italic) in span_handles:
                    continue
                sample = span_text[s:e] or plain_for_font
                if has_cjk_blk and not any("\u4e00" <= ch <= "\u9fff" for ch in sample):
                    sample = f"{sample}\u4e2d"
                spec_s = resolve_font(blk.style.font_family, bold, italic, sample)
                span_handles[(bold, italic)] = font_handles.get((spec_s.path, spec_s.font_number))

        default_color_cmd = _color_cmd(blk.style.color_rgb, blk.style.color_cmyk)

        # Rotated blocks advance lines along the rotated "visual down" basis instead of +Y.
        rot_deg = float(blk.rotation or 0.0)
        rotated = abs(rot_deg) > 1e-3
        if rotated:
            rad = math.radians(rot_deg)
            cos_r, sin_r = math.cos(rad), math.sin(rad)
        else:
            cos_r, sin_r = 1.0, 0.0

        # G7: genuine upright 直排 columns: glyphs stack downward, columns march right-to-left.
        vertical = blk.writing_mode == "vertical" and not rotated
        if vertical:
            col_step = fs * lh
            col_idx = 0
            for line_toks in tok_lines:
                col_vx = lx1 - col_idx * col_step - fs * 0.9
                row_idx = 0
                for tok in line_toks:
                    if not tok:
                        continue
                    for ch in tok:
                        if ch.isspace():
                            continue
                        cur_vy = ly0 + row_idx * fs * 1.05 + fs * ascent
                        chunk, _adv = _draw_tj(
                            ch, handle, fs, 0.0, col_vx, cur_vy, cbox_t, rot, 0.0
                        )
                        if chunk:
                            chunks.append(default_color_cmd)
                            chunks.append(chunk)
                        row_idx += 1
                col_idx += 1
            continue

        if blk.user_edited and blk.style.bg_color_rgb is not None and not rotated:
            br, bg_c, bb = [max(0.0, min(1.0, float(v) / 255.0)) for v in blk.style.bg_color_rgb[:3]]
            p0x, p0y = visual_to_pdf_point(lx0, ly0, cbox_t, rot)
            p1x, p1y = visual_to_pdf_point(lx1, ly0, cbox_t, rot)
            p2x, p2y = visual_to_pdf_point(lx1, ly1, cbox_t, rot)
            p3x, p3y = visual_to_pdf_point(lx0, ly1, cbox_t, rot)
            chunks.append(
                f"q {_format_num(br)} {_format_num(bg_c)} {_format_num(bb)} rg "
                f"{_format_num(p0x)} {_format_num(p0y)} m {_format_num(p1x)} {_format_num(p1y)} l "
                f"{_format_num(p2x)} {_format_num(p2y)} l {_format_num(p3x)} {_format_num(p3y)} l h f Q\n"
            )
        chunks.append(default_color_cmd)
        default_style = (bool(blk.style.is_bold), bool(blk.style.is_italic), list(blk.style.color_rgb[:3]))
        tok_offsets = _align_token_offsets(blk, tok_lines, base_text=span_text if runs else None)
        # Q12: an RTL paragraph is laid out right-to-left, so the *token sequence* must be
        # emitted in visual (reversed) order while every token keeps its logical dst_text
        # offset. Each token is still shaped by HarfBuzz with its own direction, so Latin
        # words and numbers inside the paragraph stay upright and unreversed.
        rtl_block = blk.direction == "rtl"
        marker = getattr(blk, "list_marker", None)
        if marker and not rotated:
            dx = float(marker.get("dx", -7.5))
            mcx = (lx1 - dx) if rtl_block else (lx0 + dx)
            mcy = y0_base - 0.35 * fs
            chunks.append(_draw_list_marker(marker, mcx, mcy, cbox_t, rot))
        for li, logical_toks in enumerate(tok_lines):
            logical_offsets = tok_offsets[li] if li < len(tok_offsets) else []
            if rtl_block:
                paired: list[tuple[str, int]] = []
                for ti, tok in enumerate(logical_toks):
                    off = logical_offsets[ti] if ti < len(logical_offsets) else 0
                    if tok and tok not in blk.protected_tokens and not has_ltr_strong(tok):
                        tok = mirror_rtl_punctuation(tok)
                    paired.append((tok, off))
                paired.reverse()
                line_toks = [t for t, _o in paired]
                line_offsets = [o for _t, o in paired]
            else:
                line_toks = logical_toks
                line_offsets = logical_offsets
            line_start_off = line_offsets[0] if line_offsets else 0

            # Measure line width for align (using per-span handles when runs exist)
            line_w = 0.0
            measure_off = line_start_off
            for ti, tok in enumerate(line_toks):
                if ti < len(line_offsets):
                    measure_off = line_offsets[ti]
                ptok = blk.protected_tokens.get(tok)
                if ptok and ptok.kind == "inline_formula":
                    line_w += ptok.bbox_size[0] if ptok.bbox_size else fs * 1.5
                elif ptok and ptok.kind == "superscript":
                    ratio = ptok.size_ratio if ptok.size_ratio > 0 else 1.0
                    line_w += (handle.shape_line(ptok.text, ls).total_advance_em / 1000.0) * fs * ratio
                elif tok:
                    if runs:
                        for seg_text, seg_bold, seg_italic, _seg_rgb in _split_by_style(
                            tok, measure_off, runs, default=default_style
                        ):
                            use_h = span_handles.get((seg_bold, seg_italic)) or handle
                            line_w += (use_h.shape_line(seg_text, ls).total_advance_em / 1000.0) * fs
                    else:
                        line_w += (handle.shape_line(tok, ls).total_advance_em / 1000.0) * fs
                measure_off += len(tok)

            line_hz = 100.0
            is_rot90 = rotated and abs(abs(rot_deg) - 90.0) <= 1.0
            if is_rot90:
                rot_line_span = max(ly1 - ly0, 10.0)
                rot_stack_span = max(lx1 - lx0, 4.0)
                line_hz = float(getattr(tr, "horiz_scale", 100.0) or 100.0)
                if line_w * (line_hz / 100.0) > rot_line_span * 1.005 and rot_line_span > 0 and line_w > 0:
                    line_hz = min(line_hz, max(55.0, min(100.0, (rot_line_span / line_w) * 98.0)))
                line_w = line_w * (line_hz / 100.0)
            elif (blk.table_cell_ref is not None or blk.block_type == "table_cell") and not rotated:
                line_hz = float(getattr(tr, "horiz_scale", 100.0) or 100.0)
                if line_w * (line_hz / 100.0) > box_w * 1.005 and box_w > 0 and line_w > 0:
                    line_hz = min(line_hz, max(55.0, min(100.0, (box_w / line_w) * 98.0)))
                line_w = line_w * (line_hz / 100.0)

            if is_rot90:
                stack_pad = (
                    max(0.0, (rot_stack_span - total_h) * 0.5)
                    if (blk.style.valign == "middle" or len(tok_lines) == 1)
                    else 0.0
                )
                if rot_deg < 0:
                    origin_vx = lx0 + stack_pad + fs * ascent
                    origin_vy = ly1
                else:
                    origin_vx = lx1 - stack_pad - fs * ascent
                    origin_vy = ly0
                line_vx = origin_vx - li * fs * lh * sin_r
                line_vy = origin_vy + li * fs * lh * cos_r
                if blk.style.align == "center":
                    align_off = (rot_line_span - line_w) * 0.5
                elif blk.style.align == "right":
                    align_off = rot_line_span - line_w
                else:
                    align_off = 0.0
                cur_vx = line_vx + align_off * cos_r
                cur_vy = line_vy + align_off * sin_r
            elif rotated:
                if len(tok_lines) == 1:
                    # Center single-line oblique text (e.g. tilted watermarks) symmetrically inside AABB.
                    cx = (lx0 + lx1) * 0.5
                    cy = (ly0 + ly1) * 0.5
                    cur_vx = cx - 0.5 * line_w * cos_r - 0.35 * fs * sin_r
                    cur_vy = cy - 0.5 * line_w * sin_r + 0.35 * fs * cos_r
                else:
                    # Visual down basis after clockwise rotation: (-sin_r, cos_r)
                    line_vx = lx0 - li * fs * lh * sin_r
                    line_vy = y0_base + li * fs * lh * cos_r
                    if blk.style.align == "center":
                        align_off = (box_w - line_w) * 0.5
                    elif blk.style.align == "right":
                        align_off = box_w - line_w
                    else:
                        align_off = 0.0
                    cur_vx = line_vx + align_off * cos_r
                    cur_vy = line_vy + align_off * sin_r
            else:
                cur_vy = y0_base + li * fs * lh
                if blk.style.align == "center":
                    cur_vx = lx0 + (box_w - line_w) * 0.5
                elif blk.style.align == "right":
                    cur_vx = lx1 - line_w
                else:
                    cur_vx = lx0

            # Walk tokens with an explicit absolute offset so style runs line up with dst_text.
            line_start_vx = cur_vx
            tok_off = line_start_off
            for ti, tok in enumerate(line_toks):
                if ti < len(line_offsets):
                    tok_off = line_offsets[ti]
                ptok = blk.protected_tokens.get(tok)
                if ptok and ptok.kind == "inline_formula" and ptok.xobj_id:
                    a, b, c, d, e, f = visual_to_pdf_text_matrix(cur_vx, cur_vy, cbox_t, rot, blk.rotation)
                    xname = "/" + ptok.xobj_id.lstrip("/")
                    chunks.append(f"q {_format_num(a)} {_format_num(b)} {_format_num(c)} {_format_num(d)} {_format_num(e)} {_format_num(f)} cm {xname} Do Q\n")
                    step = ptok.bbox_size[0] if ptok.bbox_size else fs * 1.5
                    if rotated:
                        cur_vx += step * cos_r
                        cur_vy += step * sin_r
                    else:
                        cur_vx += step
                    tok_off += len(tok)
                    continue
                if ptok and ptok.kind == "superscript":
                    # Render the run at its original size ratio, raised along the block's
                    # own "up" basis so rotated blocks lift perpendicular to the baseline.
                    ratio = ptok.size_ratio if ptok.size_ratio > 0 else 1.0
                    super_fs = max(fs * ratio, 1.0)
                    rise = (ptok.rise_ratio or 0.0) * fs
                    if rotated:
                        super_vx = cur_vx + sin_r * rise
                        super_vy = cur_vy - cos_r * rise
                    else:
                        super_vx, super_vy = cur_vx, cur_vy - rise
                    chunk, adv = _draw_tj(
                        ptok.text, handle, super_fs, 0.0, super_vx, super_vy, cbox_t, rot, blk.rotation
                    )
                    if chunk:
                        chunks.append(default_color_cmd)
                        chunks.append(chunk)
                        if rotated:
                            cur_vx += adv * cos_r
                            cur_vy += adv * sin_r
                        else:
                            cur_vx += adv
                    tok_off += len(tok)
                    continue
                if not tok:
                    continue

                segments = _split_by_style(
                    tok,
                    tok_off,
                    runs,
                    default=(bool(blk.style.is_bold), bool(blk.style.is_italic), list(blk.style.color_rgb[:3])),
                ) if runs else [(tok, bool(blk.style.is_bold), bool(blk.style.is_italic), list(blk.style.color_rgb[:3]))]
                seg_off = tok_off
                has_span_fs = any(sp.get("font_size") is not None for sp in (blk.spans or []))
                for seg_text, seg_bold, seg_italic, seg_rgb in segments:
                    use_handle = (span_handles.get((seg_bold, seg_italic)) or handle) if runs else handle
                    if seg_rgb is not None:
                        chunks.append(_color_cmd(seg_rgb))
                    if has_span_fs and seg_text:
                        sub_s = 0
                        cur_sfs = span_font_size_at(blk, seg_off, fs)
                        for ci in range(1, len(seg_text) + 1):
                            nxt_sfs = span_font_size_at(blk, seg_off + ci, fs) if ci < len(seg_text) else None
                            if nxt_sfs is None or abs(nxt_sfs - cur_sfs) > 1e-3:
                                piece = seg_text[sub_s:ci]
                                if piece:
                                    chunk, adv = _draw_tj(
                                        piece, use_handle, cur_sfs, ls, cur_vx, cur_vy, cbox_t, rot, blk.rotation, horiz_scale=line_hz
                                    )
                                    if chunk:
                                        chunks.append(chunk)
                                        if rotated:
                                            cur_vx += adv * cos_r
                                            cur_vy += adv * sin_r
                                        else:
                                            cur_vx += adv
                                sub_s = ci
                                if nxt_sfs is not None:
                                    cur_sfs = nxt_sfs
                    else:
                        chunk, adv = _draw_tj(
                            seg_text, use_handle, fs, ls, cur_vx, cur_vy, cbox_t, rot, blk.rotation, horiz_scale=line_hz
                        )
                        if chunk:
                            chunks.append(chunk)
                            if rotated:
                                cur_vx += adv * cos_r
                                cur_vy += adv * sin_r
                            else:
                                cur_vx += adv
                    seg_off += len(seg_text)
                if runs and any(rgb is not None for _t, _b, _i, rgb in segments):
                    chunks.append(default_color_cmd)
                tok_off += len(tok)
            if getattr(blk.style, "is_underline", False) and not rotated and (cur_vx - line_start_vx) > 0.5:
                ur, ug, ub = [max(0.0, min(1.0, float(v) / 255.0)) for v in blk.style.color_rgb[:3]]
                ul_w = max(0.45, fs * 0.06)
                uy = cur_vy + 0.14 * fs
                u0x, u0y = visual_to_pdf_point(line_start_vx, uy, cbox_t, rot)
                u1x, u1y = visual_to_pdf_point(cur_vx, uy, cbox_t, rot)
                chunks.append(
                    f"q {_format_num(ur)} {_format_num(ug)} {_format_num(ub)} RG {_format_num(ul_w)} w "
                    f"{_format_num(u0x)} {_format_num(u0y)} m {_format_num(u1x)} {_format_num(u1y)} l S Q\n"
                )

    chunks.append("Q\n")
    return "".join(chunks).encode("ascii")


def _write_outlines(pdf: pikepdf.Pdf, outlines: list[OutlineNode], page_multiplier: int = 1) -> None:
    if not outlines:
        return
    n_pages = len(pdf.pages)

    def build_items(nodes: list[OutlineNode]) -> list[pikepdf.OutlineItem]:
        items: list[pikepdf.OutlineItem] = []
        for n in nodes:
            title = n.dst_title or n.src_title or "Untitled"
            t_page = min(max(0, n.target_page * page_multiplier), max(0, n_pages - 1))
            oi = pikepdf.OutlineItem(title, t_page)
            if n.children:
                oi.children.extend(build_items(n.children))
            items.append(oi)
        return items

    with pdf.open_outline() as outline:
        outline.root.clear()
        outline.root.extend(build_items(outlines))


_REMAPPED_TAG = "/FidelPDFRemapped"


def _image_xobject(pdf: pikepdf.Pdf, raw: bytes, width: int, height: int, colorspace: str) -> pikepdf.Stream:
    """Build an 8-bit image XObject; qpdf applies /FlateDecode when the document is saved."""
    stream = pdf.make_stream(raw)
    stream["/Type"] = pikepdf.Name("/XObject")
    stream["/Subtype"] = pikepdf.Name("/Image")
    stream["/Width"] = int(width)
    stream["/Height"] = int(height)
    stream["/ColorSpace"] = pikepdf.Name(colorspace)
    stream["/BitsPerComponent"] = 8
    return stream


def _mount_foreground_overlays(
    pdf: pikepdf.Pdf,
    page: Any,
    page_ir: PageIR,
    base_dir: Path,
    vw: float,
    vh: float,
) -> bytes:
    """Mount PageIR.foreground_overlays as /FidelFg{k} image XObjects and return their `Do` operators."""
    if not page_ir.foreground_overlays or vw <= 0 or vh <= 0:
        return b""

    chunks: list[str] = []
    mounted = 0
    for rel in page_ir.foreground_overlays:
        overlay_path = base_dir / rel
        if not overlay_path.is_file():
            continue
        try:
            with Image.open(overlay_path) as raw_img:
                rgba = raw_img.convert("RGBA")
                img_w, img_h = rgba.size
                if img_w <= 0 or img_h <= 0:
                    continue
                r_ch, g_ch, b_ch, a_ch = rgba.split()
                rgb_bytes = Image.merge("RGB", (r_ch, g_ch, b_ch)).tobytes()
                alpha_bytes = a_ch.tobytes()
        except Exception:
            continue

        rgb_stream = _image_xobject(pdf, rgb_bytes, img_w, img_h, "/DeviceRGB")
        # Grayscale soft mask keeps the seal's anti-aliased edges while the paper turns transparent.
        rgb_stream["/SMask"] = _image_xobject(pdf, alpha_bytes, img_w, img_h, "/DeviceGray")

        res = page.get("/Resources")
        if not isinstance(res, pikepdf.Dictionary):
            res = pikepdf.Dictionary()
            page["/Resources"] = res
        xobjs = res.get("/XObject")
        if not isinstance(xobjs, pikepdf.Dictionary):
            xobjs = pikepdf.Dictionary()
            res["/XObject"] = xobjs
        mounted += 1
        name = f"/FidelFg{mounted}"
        xobjs[pikepdf.Name(name)] = rgb_stream
        chunks.append(f"q {vw:.3f} 0 0 {vh:.3f} 0 0 cm {name} Do Q\n")

    if not chunks:
        return b""
    return "".join(chunks).encode("ascii")


def _dest_target_index(dest: Any, page_objgen_to_dst_page: dict[tuple[int, int], int]) -> Optional[int]:
    """Resolve the first element of a /Dest (or /GoTo /D) array to a destination page index."""
    if not isinstance(dest, pikepdf.Array) or len(dest) == 0:
        return None
    try:
        og = dest[0].objgen
    except Exception:
        return None
    if not isinstance(og, tuple) or len(og) != 2:
        return None
    return page_objgen_to_dst_page.get((int(og[0]), int(og[1])))


def _link_target_index(annot: pikepdf.Dictionary, page_objgen_to_dst_page: dict[tuple[int, int], int]) -> Optional[int]:
    """Find the internal jump target page index of a /Link annotation (direct /Dest or /GoTo action)."""
    try:
        dest = annot.get("/Dest")
        if isinstance(dest, pikepdf.Array):
            return _dest_target_index(dest, page_objgen_to_dst_page)
        action = annot.get("/A")
        if isinstance(action, pikepdf.Dictionary) and str(action.get("/S", "")) == "/GoTo":
            return _dest_target_index(action.get("/D"), page_objgen_to_dst_page)
    except Exception:
        return None
    return None


def _rewrite_link_target(annot: pikepdf.Dictionary, target_idx: int, out_pdf: pikepdf.Pdf) -> None:
    """Point a (already copied) link annotation at out_pdf.pages[target_idx] keeping /XYZ leftovers."""
    new_page_obj = out_pdf.pages[target_idx].obj
    dest = annot.get("/Dest")
    if isinstance(dest, pikepdf.Array) and len(dest) > 0:
        dest[0] = new_page_obj
        return
    action = annot.get("/A")
    if isinstance(action, pikepdf.Dictionary):
        d = action.get("/D")
        if isinstance(d, pikepdf.Array) and len(d) > 0:
            d[0] = new_page_obj


def _remap_annots(
    dst_page: pikepdf.Page,
    src_page: pikepdf.Page,
    page_objgen_to_dst_page: dict[tuple[int, int], int],
    out_pdf: pikepdf.Pdf,
    rect_x_offset: float = 0.0,
) -> None:
    """Copy /Link annotations onto dst_page, shifting /Rect by rect_x_offset and remapping internal /GoTo."""
    try:
        raw = src_page.obj.get("/Annots")
    except Exception:
        return
    if not isinstance(raw, pikepdf.Array):
        return
    try:
        src_annots = list(raw)
    except Exception:
        return

    copied: list[Any] = []
    copied_objgens: set[tuple[int, int]] = set()
    for annot in src_annots:
        try:
            if not isinstance(annot, pikepdf.Dictionary):
                continue
            if str(annot.get("/Subtype", "")) != "/Link":
                continue
            target_idx = _link_target_index(annot, page_objgen_to_dst_page)
            new_annot = out_pdf.copy_foreign(annot)
            if not isinstance(new_annot, pikepdf.Dictionary):
                continue
            if rect_x_offset != 0.0:
                rect = new_annot.get("/Rect")
                if isinstance(rect, pikepdf.Array) and len(rect) == 4:
                    x0, y0, x1, y1 = (float(v) for v in rect)
                    new_annot["/Rect"] = pikepdf.Array([x0 + rect_x_offset, y0, x1 + rect_x_offset, y1])
            if target_idx is not None and 0 <= target_idx < len(out_pdf.pages):
                _rewrite_link_target(new_annot, target_idx, out_pdf)
            # Tag our own copies so a later _remap_annots() call on the same destination page
            # (dual_side calls it twice: source column then translated column) keeps them.
            new_annot[_REMAPPED_TAG] = pikepdf.String("1")
            try:
                copied_objgens.add(tuple(new_annot.objgen))
            except Exception:
                pass
            copied.append(new_annot)
        except Exception:
            continue

    # add_overlay()/page-append already carry the source /Link annotations across, but with
    # unshifted /Rect and destinations still pointing at the *input* page objects. Drop those
    # (untagged, or a duplicate of the copy we just made) and keep everything else.
    kept: list[Any] = []
    try:
        existing = dst_page.obj.get("/Annots")
        if isinstance(existing, pikepdf.Array):
            for old in list(existing):
                try:
                    if isinstance(old, pikepdf.Dictionary) and str(old.get("/Subtype", "")) == "/Link":
                        try:
                            if tuple(old.objgen) in copied_objgens:
                                continue
                        except Exception:
                            pass
                        if _REMAPPED_TAG not in old:
                            continue
                except Exception:
                    pass
                kept.append(old)
    except Exception:
        kept = []
    dst_page.obj["/Annots"] = pikepdf.Array(kept + copied)


def _write_pdf_info(pdf: pikepdf.Pdf, ir: IRDocument) -> None:
    """Write translated /Info metadata (Title/Subject/Keywords) and preserve Author."""
    dst = ir.doc_meta.dst_pdf_info or {}
    src = ir.doc_meta.pdf_info or {}
    if not dst and not src:
        return
    try:
        with pdf.open_metadata() as _meta:
            pass
    except Exception:
        pass
    di = pdf.docinfo
    for k in ("Title", "Subject", "Keywords"):
        val = (dst.get(k) or "").strip()
        if val:
            di[f"/{k}"] = val
    author = (src.get("Author") or "").strip()
    if author and f"/Author" not in di:
        di["/Author"] = author


def _save_pdf(
    pdf: pikepdf.Pdf,
    output_path: Path,
    encryption: Optional[dict[str, Any]] = None,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if encryption:
        perms = pikepdf.Permissions(
            extract=bool(encryption.get("allow_extract", True)),
            print_highres=bool(encryption.get("allow_print", True)),
            modify_assembly=False,
            modify_form=False,
            modify_annotation=False,
            modify_other=False,
        )
        enc = pikepdf.Encryption(
            owner=str(encryption.get("owner_password", "fidelpdf-owner")),
            user=str(encryption.get("user_password", "")),
            allow=perms,
            aes=True,
        )
        pdf.save(output_path, encryption=enc)
    else:
        pdf.save(output_path)


def _collect_texts_by_spec(pages: list[PageIR]) -> dict[tuple[str, int], tuple[FontSpec, list[str]]]:
    """Collect main + inline-span glyph samples grouped by resolved FontSpec BEFORE subsetting."""
    texts_by_spec: dict[tuple[str, int], tuple[FontSpec, list[str]]] = {}
    for page_ir in pages:
        if page_ir.preflight.route_channel not in ("native_vector", "ocr_inpainted") or getattr(page_ir, "page_bypass_original", False):
            continue
        for blk in page_ir.blocks:
            if blk.locked or getattr(blk, "erased", False) or blk.typeset_result is None:
                continue
            raw_full = blk.dst_text if blk.dst_text is not None else blk.src_text
            plain = "".join(v for k, v in expand_display_tokens(blk, raw_full) if k == "text")
            use_cond = bool(getattr(blk.typeset_result, "use_condensed", False))
            spec = resolve_font(
                blk.style.font_family, blk.style.is_bold, blk.style.is_italic, plain or raw_full, condensed=use_cond
            )
            key = (spec.path, spec.font_number)
            bucket = texts_by_spec.setdefault(key, (spec, []))
            tok_lines = blk.typeset_result.line_tokens or [[ln] for ln in blk.typeset_result.lines]
            for lt in tok_lines:
                for tok in lt:
                    if not tok:
                        continue
                    ptok = blk.protected_tokens.get(tok)
                    if ptok is None:
                        bucket[1].append(tok)
                        continue
                    if ptok.kind == "inline_formula":
                        continue
                    bucket[1].append(tok)
                    if ptok.text and ptok.text not in bucket[1]:
                        bucket[1].append(ptok.text)

    # G5: collect bold/italic span glyph samples BEFORE subsetting (avoids <0000> tofu).
    for page_ir in pages:
        if page_ir.preflight.route_channel not in ("native_vector", "ocr_inpainted") or getattr(page_ir, "page_bypass_original", False):
            continue
        for blk in page_ir.blocks:
            if blk.locked or getattr(blk, "erased", False) or blk.typeset_result is None:
                continue
            span_text, runs = _span_text_and_runs(blk)
            if not runs:
                continue
            has_cjk_blk = any("\u4e00" <= ch <= "\u9fff" for ch in span_text)
            for s, e, bold, italic, _rgb in runs:
                sample = span_text[s:e]
                if not sample:
                    continue
                if (bold, italic) == (bool(blk.style.is_bold), bool(blk.style.is_italic)):
                    continue
                sample_res = f"{sample}\u4e2d" if (has_cjk_blk and not any("\u4e00" <= ch <= "\u9fff" for ch in sample)) else sample
                vspec = resolve_font(blk.style.font_family, bold, italic, sample_res)
                vkey = (vspec.path, vspec.font_number)
                sbucket = texts_by_spec.setdefault(vkey, (vspec, []))
                if sample not in sbucket[1]:
                    sbucket[1].append(sample)
    return texts_by_spec


def _overlay_page_in_pdf(
    mono_pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    page_ir: PageIR,
    font_handles: dict[tuple[str, int], EmbeddedFontHandle],
    base_dir: Path,
) -> None:
    """Mount embedded fonts and stamp translated text overlay + foreground seals onto `page`."""
    if getattr(page_ir, "page_bypass_original", False):
        return
    has_unlocked = any((not b.locked and not getattr(b, "erased", False) and b.typeset_result is not None) for b in page_ir.blocks)
    has_fg = bool(page_ir.foreground_overlays)
    if not has_unlocked and not has_fg:
        return
    res = page.get("/Resources")
    if not isinstance(res, pikepdf.Dictionary):
        res = pikepdf.Dictionary()
        page["/Resources"] = res
    if "/Font" not in res or not isinstance(res["/Font"], pikepdf.Dictionary):
        res["/Font"] = pikepdf.Dictionary()
    for handle in font_handles.values():
        res["/Font"][pikepdf.Name(handle.resource_name)] = handle.font_dict

    ov_bytes = _build_page_overlay_bytes(page_ir, font_handles) if has_unlocked else b""
    cbox_t = (
        float(page_ir.crop_box[0]),
        float(page_ir.crop_box[1]),
        float(page_ir.crop_box[2]),
        float(page_ir.crop_box[3]),
    )
    vw, vh = visual_dimensions(cbox_t, page_ir.page_rotation)
    fg_bytes = _mount_foreground_overlays(mono_pdf, page, page_ir, base_dir=base_dir, vw=vw, vh=vh)
    if "/Contents" in page:
        raw_c = page["/Contents"]
        orig_streams = list(raw_c) if isinstance(raw_c, pikepdf.Array) else [raw_c]
    else:
        orig_streams = []
    page["/Contents"] = pikepdf.Array(
        [mono_pdf.make_stream(b"q\n"), *orig_streams, mono_pdf.make_stream(b"\nQ\n" + ov_bytes + fg_bytes)]
    )


def render_single_page_pdf(
    clean_base_path: Path | str,
    page_ir: PageIR,
    output_path: Path | str,
) -> Path:
    """Render a standalone 1-page translated PDF using the exact Pass 8+9 writer pipeline."""
    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.parent / f".{out_path.name}.{uuid.uuid4().hex}.tmp"
    base_path = Path(clean_base_path)
    try:
        # Read small/medium clean_base into memory under PDFIUM_LOCK so Windows never holds an mmap
        # file lock while background Phase B merges remaining pages into clean_base.pdf.
        if base_path.stat().st_size <= 64 * 1024 * 1024:
            with PDFIUM_LOCK:
                base_buf = io.BytesIO(base_path.read_bytes())
            src_ctx = pikepdf.open(base_buf)
        else:
            src_ctx = pikepdf.open(base_path)
        with src_ctx as src_pdf, pikepdf.new() as single_pdf:
            single_pdf.pages.append(src_pdf.pages[page_ir.page_index])
            if page_ir.preflight.route_channel in ("native_vector", "ocr_inpainted") and not getattr(page_ir, "page_bypass_original", False):
                has_unlocked = any((not b.locked and not getattr(b, "erased", False) and b.typeset_result is not None) for b in page_ir.blocks)
                if has_unlocked or page_ir.foreground_overlays:
                    texts_by_spec = _collect_texts_by_spec([page_ir])
                    font_handles: dict[tuple[str, int], EmbeddedFontHandle] = {}
                    for idx, (key, (spec, texts)) in enumerate(texts_by_spec.items()):
                        font_handles[key] = subset_and_embed_font(
                            single_pdf,
                            spec,
                            texts or [" "],
                            resource_name=f"/FidelF{idx}",
                        )
                    _overlay_page_in_pdf(single_pdf, single_pdf.pages[0], page_ir, font_handles, base_dir=base_path.parent)
            single_pdf.save(tmp_path)
        for attempt in range(8):
            try:
                os.replace(tmp_path, out_path)
                break
            except PermissionError:
                if out_path.is_file():
                    break
                if attempt == 7:
                    raise
                time.sleep(0.02 * (attempt + 1))
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return out_path


def run_pass9_write(
    clean_base_path: Path | str,
    source_ref_path: Path | str,
    ir: IRDocument,
    output_path: Path | str,
    mode: str = "mono",
    slice_only: bool = False,
    encryption: Optional[dict[str, Any]] = None,
) -> Path:
    """Pass 8 + Pass 9: Embed subset CIDFontType2 fonts, overlay vector text, and export mono/dual_side/dual_alt."""
    out_path = Path(output_path)

    with pikepdf.open(clean_base_path) as mono_pdf:
        texts_by_spec = _collect_texts_by_spec(ir.pages)
        font_handles: dict[tuple[str, int], EmbeddedFontHandle] = {}
        for idx, (key, (spec, texts)) in enumerate(texts_by_spec.items()):
            font_handles[key] = subset_and_embed_font(
                mono_pdf,
                spec,
                texts or [" "],
                resource_name=f"/FidelF{idx}",
            )

        # Render overlay per native_vector / ocr_inpainted page
        base_dir = Path(clean_base_path).parent
        for page_ir in ir.pages:
            if page_ir.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
                continue
            _overlay_page_in_pdf(mono_pdf, mono_pdf.pages[page_ir.page_index], page_ir, font_handles, base_dir=base_dir)

        # Active page indices when slice_only=True
        active_indices = [
            p.page_index
            for p in ir.pages
            if not (slice_only and p.preflight.page_type == "out_of_range_bypass")
        ]
        if not active_indices:
            active_indices = [p.page_index for p in ir.pages]

        if mode == "mono":
            if slice_only and len(active_indices) < len(mono_pdf.pages):
                keep_set = set(active_indices)
                for idx in range(len(mono_pdf.pages) - 1, -1, -1):
                    if idx not in keep_set:
                        del mono_pdf.pages[idx]
            _write_outlines(mono_pdf, ir.outlines, page_multiplier=1)
            _write_pdf_info(mono_pdf, ir)
            _save_pdf(mono_pdf, out_path, encryption)
            return out_path

        with pikepdf.open(source_ref_path) as src_pdf:
            out_pdf = pikepdf.new()
            out_pos = {p_idx: i for i, p_idx in enumerate(active_indices)}
            # src_pdf and mono_pdf are independent documents, so their object numbers collide.
            # Two separate mapping tables are therefore required (never one shared dict).
            if mode == "dual_side":
                src_objgen_to_dst: dict[tuple[int, int], int] = {
                    tuple(src_pdf.pages[p].objgen): out_pos[p] for p in active_indices
                }
                mono_objgen_to_dst: dict[tuple[int, int], int] = {
                    tuple(mono_pdf.pages[p].objgen): out_pos[p] for p in active_indices
                }
                for p_idx in active_indices:
                    p_ir = ir.pages[p_idx]
                    cbox_t = (p_ir.crop_box[0], p_ir.crop_box[1], p_ir.crop_box[2], p_ir.crop_box[3])
                    vw, vh = visual_dimensions(cbox_t, p_ir.page_rotation)
                    dst_p = out_pdf.add_blank_page(page_size=(vw * 2.0, vh))
                    dst_p.add_overlay(src_pdf.pages[p_idx], pikepdf.Rectangle(0.0, 0.0, vw, vh))
                    dst_p.add_overlay(mono_pdf.pages[p_idx], pikepdf.Rectangle(vw, 0.0, vw * 2.0, vh))
                # All destination pages exist now; remap links in a second pass so that
                # forward references (page 0 -> page 1) resolve against real targets.
                for p_idx in active_indices:
                    p_ir = ir.pages[p_idx]
                    cbox_t = (p_ir.crop_box[0], p_ir.crop_box[1], p_ir.crop_box[2], p_ir.crop_box[3])
                    vw, _vh = visual_dimensions(cbox_t, p_ir.page_rotation)
                    out_idx = out_pos[p_idx]
                    _remap_annots(out_pdf.pages[out_idx], src_pdf.pages[p_idx], src_objgen_to_dst, out_pdf, 0.0)
                    _remap_annots(out_pdf.pages[out_idx], mono_pdf.pages[p_idx], mono_objgen_to_dst, out_pdf, vw)
                _write_outlines(out_pdf, ir.outlines, page_multiplier=1)
            elif mode == "dual_alt":
                # Even slot = source page, odd slot = translated page.
                src_objgen_to_dst = {
                    tuple(src_pdf.pages[p].objgen): out_pos[p] * 2 for p in active_indices
                }
                mono_objgen_to_dst = {
                    tuple(mono_pdf.pages[p].objgen): out_pos[p] * 2 + 1 for p in active_indices
                }
                for p_idx in active_indices:
                    out_pdf.pages.append(src_pdf.pages[p_idx])
                    out_pdf.pages.append(mono_pdf.pages[p_idx])
                for p_idx in active_indices:
                    base = out_pos[p_idx] * 2
                    _remap_annots(out_pdf.pages[base], src_pdf.pages[p_idx], src_objgen_to_dst, out_pdf, 0.0)
                    _remap_annots(out_pdf.pages[base + 1], mono_pdf.pages[p_idx], mono_objgen_to_dst, out_pdf, 0.0)
                _write_outlines(out_pdf, ir.outlines, page_multiplier=2)
            else:
                raise ValueError(f"Unsupported export mode: {mode}")

            _write_pdf_info(out_pdf, ir)
            _save_pdf(out_pdf, out_path, encryption)
            return out_path
