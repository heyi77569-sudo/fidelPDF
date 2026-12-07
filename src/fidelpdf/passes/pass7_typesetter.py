"""Pass 7: AdaptiveTypesetter (HarfBuzz width measurement, 4-tier Auto-Fit, table row sync)."""

from __future__ import annotations

import re
from typing import Any, Callable, Optional

from fidelpdf.errors import WARN_OVERFLOW
from fidelpdf.fonts.embedder import shape_text
from fidelpdf.fonts.resolver import FontSpec, resolve_font
from fidelpdf.ir.schema import BlockIR, IRDocument, PageIR, TypesetResult

_INLINE_TOKEN_RE = re.compile(r"(\{\{KEEP_\d+\}\})")


def expand_display_tokens(blk: BlockIR, raw_text: str) -> list[tuple[str, str]]:
    """Split text into [(kind, val)] where kind is 'text' or 'formula' (kept {{KEEP_n}})."""
    out: list[tuple[str, str]] = []
    for part in _INLINE_TOKEN_RE.split(raw_text):
        if not part:
            continue
        tok = blk.protected_tokens.get(part)
        if tok is not None:
            if tok.kind == "inline_formula":
                out.append(("formula", part))
            else:
                out.append(("text", tok.text))
        else:
            out.append(("text", part))
    return out


def _tokenize_for_wrap(segments: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Break text segments into wrappable atoms (words+trailing space or CJK chars), keeping formulas atomic."""
    atoms: list[tuple[str, str]] = []
    for kind, val in segments:
        if kind == "formula":
            atoms.append(("formula", val))
            continue
        # Split into runs: whitespace-delimited words, or individual CJK chars
        i = 0
        n = len(val)
        while i < n:
            ch = val[i]
            if "\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" or "\uac00" <= ch <= "\ud7af":
                atoms.append(("text", ch))
                i += 1
            elif ch.isspace():
                j = i
                while j < n and val[j].isspace():
                    j += 1
                atoms.append(("text", " "))
                i = j
            else:
                j = i
                while j < n and not val[j].isspace() and not ("\u4e00" <= val[j] <= "\u9fff"):
                    j += 1
                atoms.append(("text", val[i:j]))
                i = j
    return atoms


def _measure_atom_width(
    spec: FontSpec,
    blk: BlockIR,
    kind: str,
    val: str,
    font_size: float,
    letter_spacing_em: float,
) -> float:
    if kind == "formula":
        tok = blk.protected_tokens.get(val)
        if tok and tok.bbox_size and len(tok.bbox_size) >= 1:
            return float(tok.bbox_size[0])
        return font_size * 1.5
    run = shape_text(spec, val, letter_spacing_em=letter_spacing_em)
    return (run.total_advance_em / 1000.0) * font_size


_VOWELS = frozenset("aeiouyäöüAEIOUYÄÖÜ")
_COMPOUND_MORPHEMES = (
    "temperatur",
    "spannung",
    "grenze",
    "schutz",
    "dichte",
    "druck",
    "daten",
    "blatt",
    "leitung",
    "anlage",
    "system",
    "punkt",
    "werte",
    "stoffe",
    "mittel",
    "ierung",
    "lichkeit",
    "schaft",
    "keit",
    "heit",
    "ung",
    "tion",
    "ment",
    "able",
    "ible",
    "ness",
    "ship",
)


def _soft_break_word(
    spec: FontSpec,
    blk: BlockIR,
    word: str,
    font_size: float,
    letter_spacing_em: float,
    max_w: float,
) -> list[str]:
    """Break an over-wide Latin/German compound word at separators or syllable boundaries."""
    if _measure_atom_width(spec, blk, "text", word, font_size, letter_spacing_em) <= max_w * 1.01 or len(word) < 8:
        return [word]

    # 1. Split cleanly after existing hyphen/slash separators first
    parts = re.split(r"(?<=[-/])(?=.)", word)
    if len(parts) > 1:
        refined: list[str] = []
        for p in parts:
            refined.extend(_soft_break_word(spec, blk, p, font_size, letter_spacing_em, max_w))
        return refined

    # 2. Break long unhyphenated compound words with trailing '-'
    out: list[str] = []
    rem = word
    while len(rem) >= 8 and _measure_atom_width(spec, blk, "text", rem, font_size, letter_spacing_em) > max_w * 1.01:
        best_cut = -1
        rem_low = rem.lower()
        for k in range(len(rem) - 3, 2, -1):
            cand = rem[:k] + "-"
            if _measure_atom_width(spec, blk, "text", cand, font_size, letter_spacing_em) <= max_w:
                if any(rem_low.startswith(m, k) for m in _COMPOUND_MORPHEMES):
                    best_cut = k
                    break
        if best_cut <= 2:
            for k in range(len(rem) - 3, 2, -1):
                cand = rem[:k] + "-"
                if _measure_atom_width(spec, blk, "text", cand, font_size, letter_spacing_em) <= max_w:
                    if best_cut < 0:
                        best_cut = k
                    # Prefer vowel -> consonant transition near the widest fit
                    if rem[k - 1] in _VOWELS and rem[k] not in _VOWELS:
                        best_cut = k
                        break
        if best_cut <= 2:
            break
        out.append(rem[:best_cut] + "-")
        rem = rem[best_cut:]
    out.append(rem)
    return out


def _wrap_and_measure(
    blk: BlockIR,
    spec: FontSpec,
    text: str,
    font_size: float,
    letter_spacing_em: float,
    max_width: float,
    allow_word_break: bool = False,
) -> tuple[list[str], list[list[str]], float]:
    """Wrap block text into lines and return (str_lines, tok_lines, max_line_width_pt)."""
    raw_atoms = _tokenize_for_wrap(expand_display_tokens(blk, text))
    if not raw_atoms:
        return [""], [[""]], 0.0

    max_w = max(max_width, font_size * 1.2)
    if allow_word_break:
        atoms: list[tuple[str, str]] = []
        for kind, val in raw_atoms:
            if kind == "text" and val != " " and len(val) >= 8:
                for piece in _soft_break_word(spec, blk, val, font_size, letter_spacing_em, max_w):
                    atoms.append(("text", piece))
            else:
                atoms.append((kind, val))
    else:
        atoms = raw_atoms

    lines_tokens: list[list[tuple[str, str]]] = [[]]
    cur_w = 0.0
    max_line_w = 0.0
    space_w = _measure_atom_width(spec, blk, "text", " ", font_size, letter_spacing_em)

    for kind, val in atoms:
        if kind == "text" and val == " ":
            if lines_tokens[-1]:
                lines_tokens[-1].append((kind, val))
                cur_w += space_w
            continue
        aw = _measure_atom_width(spec, blk, kind, val, font_size, letter_spacing_em)
        if lines_tokens[-1] and (cur_w + aw) > max_w * 1.01:
            if lines_tokens[-1] and lines_tokens[-1][-1] == ("text", " "):
                lines_tokens[-1].pop()
                cur_w -= space_w
            max_line_w = max(max_line_w, cur_w)
            lines_tokens.append([(kind, val)])
            cur_w = aw
        else:
            lines_tokens[-1].append((kind, val))
            cur_w += aw
    max_line_w = max(max_line_w, cur_w)

    # Coalesce adjacent text atoms per line
    str_lines: list[str] = []
    tok_lines: list[list[str]] = []
    for line in lines_tokens:
        merged: list[str] = []
        buf: list[str] = []
        for k, v in line:
            if k == "formula":
                if buf:
                    merged.append("".join(buf))
                    buf.clear()
                merged.append(v)
            else:
                buf.append(v)
        if buf:
            merged.append("".join(buf).rstrip())
        if not merged:
            merged = [""]
        tok_lines.append(merged)
        str_lines.append("".join(merged))
    return str_lines, tok_lines, max_line_w


def wrap_block_lines(
    blk: BlockIR,
    spec: FontSpec,
    text: str,
    font_size: float,
    letter_spacing_em: float,
    max_width: float,
) -> tuple[list[str], list[list[str]]]:
    """Wrap block text into lines and per-line token lists (preserving inline formula keys)."""
    str_lines, tok_lines, _ = _wrap_and_measure(blk, spec, text, font_size, letter_spacing_em, max_width)
    return str_lines, tok_lines


def _fits_height(n_lines: int, fs: float, lh: float, max_h: float) -> bool:
    if n_lines <= 1:
        return fs <= max_h * 1.15
    total_h = fs + (n_lines - 1) * fs * lh
    return total_h <= max_h * 1.05


def _fits_box(n_lines: int, max_line_w: float, fs: float, lh: float, box_w: float, box_h: float) -> bool:
    return _fits_height(n_lines, fs, lh, box_h) and (max_line_w <= box_w * 1.02)


def _can_expand_downward(page: PageIR, blk: BlockIR, extra_h: float) -> bool:
    if blk.table_cell_ref is not None or extra_h <= 0:
        return False
    bx0, by0, bx1, by1 = blk.layout_bbox
    new_y1 = by1 + extra_h
    if new_y1 > page.height * 0.96:
        return False
    for other in page.blocks:
        if other.id == blk.id:
            continue
        ox0, oy0, ox1, oy1 = other.layout_bbox
        if max(bx0, ox0) < min(bx1, ox1) and oy0 >= by1 - 2.0 and oy0 < new_y1 + 2.0:
            return False
    for grid in page.table_grids:
        gx0, gy0, gx1, gy1 = grid.bbox
        if max(bx0, gx0) < min(bx1, gx1) and gy0 >= by1 - 2.0 and gy0 < new_y1 + 2.0:
            return False
    return True


def _vertical_clearance(page: PageIR, blk: BlockIR) -> float:
    """Maximum downward height from `blk.layout_bbox[1]` before hitting a cell border or lower block."""
    bx0, by0, bx1, by1 = blk.layout_bbox
    limit_y = page.height * 0.96
    if blk.table_cell_ref:
        for grid in page.table_grids:
            for cell in grid.cells:
                if cell.cell_id == blk.table_cell_ref:
                    limit_y = min(limit_y, cell.bbox[3] - 1.0)
                    break
    for other in page.blocks:
        if other.id == blk.id:
            continue
        if blk.table_cell_ref is not None and other.table_cell_ref != blk.table_cell_ref:
            continue
        ox0, oy0, _, _ = other.layout_bbox
        ox1 = other.layout_bbox[2]
        if min(bx1, ox1) - max(bx0, ox0) > 2.0 and oy0 >= by0 + 2.0:
            limit_y = min(limit_y, oy0 - 1.5)
    if blk.table_cell_ref is None:
        for grid in page.table_grids:
            gx0, gy0, gx1, _ = grid.bbox
            if min(bx1, gx1) - max(bx0, gx0) > 2.0 and gy0 >= by0 + 2.0:
                limit_y = min(limit_y, gy0 - 1.5)
    return max(4.0, limit_y - by0)


def _fit_single_block(
    page: PageIR,
    blk: BlockIR,
    shorten_cb: Optional[Callable[[BlockIR, int], Optional[str]]] = None,
) -> None:
    text = blk.dst_text if blk.dst_text is not None else blk.src_text
    expanded_plain = "".join(v for k, v in expand_display_tokens(blk, text) if k == "text")
    spec = resolve_font(
        blk.style.font_family,
        blk.style.is_bold,
        blk.style.is_italic,
        expanded_plain or text,
    )
    box_w = max(blk.layout_bbox[2] - blk.layout_bbox[0], 10.0)
    orig_fs = max(blk.style.font_size, 4.0)
    orig_lh = max(blk.style.line_height, 1.05)
    box_h_raw = max(blk.layout_bbox[3] - blk.layout_bbox[1], 4.0)
    clearance_h = _vertical_clearance(page, blk)
    box_h = box_h_raw
    if box_h_raw < orig_fs * 1.18:
        box_h = min(max(box_h_raw, orig_fs * 1.25), max(box_h_raw, clearance_h))

    allow_break = max(box_h, clearance_h) >= orig_fs * 1.9

    # User explicitly locked custom font size: wrap only at that exact size
    if blk.user_edited and blk.custom_font_size:
        lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, orig_fs, 0.0, box_w, allow_word_break=allow_break)
        ok = _fits_box(len(lines), max_lw, orig_fs, orig_lh, box_w, box_h)
        warn = None if ok else WARN_OVERFLOW
        blk.typeset_result = TypesetResult(
            fitted_font_size=round(orig_fs, 2),
            fitted_line_height=round(orig_lh, 3),
            letter_spacing=0.0,
            lines=lines,
            line_tokens=tok_lines,
            warning=warn,
        )
        return

    # Tier 1 -> 2 -> 3 adaptive ladder
    min_fs = max(orig_fs * 0.65, min(6.0, orig_fs))
    lh_steps = sorted({round(orig_lh, 3), round(max(1.05, orig_lh - 0.1), 3), 1.05}, reverse=True)
    ls_steps = [0.0, -0.015, -0.03]

    # Fast check at original settings
    lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, orig_fs, 0.0, box_w, allow_word_break=allow_break)
    if _fits_box(len(lines), max_lw, orig_fs, orig_lh, box_w, box_h):
        blk.typeset_result = TypesetResult(
            fitted_font_size=round(orig_fs, 2),
            fitted_line_height=round(orig_lh, 3),
            letter_spacing=0.0,
            lines=lines,
            line_tokens=tok_lines,
            warning=None,
        )
        return

    # Try Tier 1 (line_height) & Tier 2 (letter_spacing) at orig_fs
    for lh in lh_steps:
        for ls in ls_steps:
            lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, orig_fs, ls, box_w, allow_word_break=allow_break)
            if _fits_box(len(lines), max_lw, orig_fs, lh, box_w, box_h):
                blk.typeset_result = TypesetResult(
                    fitted_font_size=round(orig_fs, 2),
                    fitted_line_height=round(lh, 3),
                    letter_spacing=ls,
                    lines=lines,
                    line_tokens=tok_lines,
                    warning=None,
                )
                return

    # Tier 3: shrink font size proportionally down to min_fs
    best_fs = min_fs
    best_lh = 1.05
    best_ls = -0.03
    best_lines, best_tok, best_lw = _wrap_and_measure(blk, spec, text, min_fs, -0.03, box_w, allow_word_break=allow_break)
    fs = orig_fs * 0.95
    while fs >= min_fs - 1e-4:
        cur_fs = max(fs, min_fs)
        lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, cur_fs, -0.03, box_w, allow_word_break=allow_break)
        if _fits_box(len(lines), max_lw, cur_fs, 1.05, box_w, box_h):
            blk.typeset_result = TypesetResult(
                fitted_font_size=round(cur_fs, 2),
                fitted_line_height=1.05,
                letter_spacing=-0.03,
                lines=lines,
                line_tokens=tok_lines,
                warning=None,
            )
            return
        best_fs, best_lines, best_tok, best_lw = cur_fs, lines, tok_lines, max_lw
        fs -= max(orig_fs * 0.05, 0.3)

    # Tier 4: optional LLM shortening when still overflowing > 10%
    needed_h = best_fs + max(len(best_lines) - 1, 0) * best_fs * best_lh
    if shorten_cb is not None and not blk.user_edited and needed_h > box_h * 1.10:
        cap_ratio = max(0.3, min(0.9, (box_h / max(needed_h, 1.0)) * 0.9))
        max_chars = max(8, int(len(text) * cap_ratio))
        shortened = shorten_cb(blk, max_chars)
        if shortened and shortened != text:
            blk.dst_text = shortened
            lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, shortened, best_fs, best_ls, box_w, allow_word_break=allow_break)
            if _fits_box(len(lines), max_lw, best_fs, best_lh, box_w, box_h):
                blk.typeset_result = TypesetResult(
                    fitted_font_size=round(best_fs, 2),
                    fitted_line_height=best_lh,
                    letter_spacing=best_ls,
                    lines=lines,
                    line_tokens=tok_lines,
                    warning=None,
                )
                return
            best_lines, best_tok, best_lw = lines, tok_lines, max_lw

    # Tier 5: safe downward box expansion up to min(+25%, clearance_h) when width also fits
    max_exp = max(0.0, min(box_h * 0.25, clearance_h - box_h_raw))
    extra = min(max_exp, max(0.0, needed_h - box_h_raw + 1.5))
    if (
        extra > 0
        and _can_expand_downward(page, blk, extra)
        and _fits_box(len(best_lines), best_lw, best_fs, best_lh, box_w, box_h_raw + extra)
    ):
        blk.layout_bbox[3] = round(blk.layout_bbox[3] + extra, 2)
        warn = None
    else:
        # Tier 3b: Anti-overlap & width-invariant shrink until both height <= avail_clear and max_lw <= box_w
        avail_clear = max(box_h_raw, clearance_h)
        if not _fits_box(len(best_lines), best_lw, best_fs, best_lh, box_w, avail_clear) and best_fs > 4.0:
            cur_fs = max(4.0, best_fs - max(best_fs * 0.08, 0.3))
            while cur_fs >= 4.0 - 1e-4:
                t_fs = max(4.0, cur_fs)
                lines_e, tok_e, lw_e = _wrap_and_measure(blk, spec, text, t_fs, -0.035, box_w, allow_word_break=allow_break)
                best_fs, best_lh, best_ls, best_lines, best_tok, best_lw = t_fs, 1.02, -0.035, lines_e, tok_e, lw_e
                if _fits_box(len(lines_e), lw_e, t_fs, 1.02, box_w, avail_clear) or t_fs <= 4.0 + 1e-4:
                    break
                cur_fs -= max(orig_fs * 0.06, 0.35)
        warn = WARN_OVERFLOW
        if WARN_OVERFLOW not in blk.warnings:
            blk.warnings.append(WARN_OVERFLOW)

    blk.typeset_result = TypesetResult(
        fitted_font_size=round(best_fs, 2),
        fitted_line_height=best_lh,
        letter_spacing=best_ls,
        lines=best_lines,
        line_tokens=best_tok,
        warning=warn,
    )


def typeset_page(
    page: PageIR,
    shorten_cb: Optional[Callable[[BlockIR, int], Optional[str]]] = None,
) -> None:
    if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
        return
    for blk in page.blocks:
        if blk.locked:
            continue
        _fit_single_block(page, blk, shorten_cb=shorten_cb)

    # Table row uniform font synchronization
    cell_row_map: dict[str, tuple[str, int]] = {}
    sync_grids: set[str] = set()
    for grid in page.table_grids:
        if grid.uniform_row_font_sync:
            sync_grids.add(grid.id)
            for cell in grid.cells:
                cell_row_map[cell.cell_id] = (grid.id, cell.row)

    row_blocks: dict[tuple[str, int], list[BlockIR]] = {}
    for blk in page.blocks:
        if not blk.locked and blk.table_cell_ref in cell_row_map and blk.typeset_result is not None:
            key = cell_row_map[blk.table_cell_ref]
            if key[0] in sync_grids:
                row_blocks.setdefault(key, []).append(blk)

    for blks in row_blocks.values():
        if len(blks) < 2:
            continue
        min_fs = min(b.typeset_result.fitted_font_size for b in blks if b.typeset_result)
        for b in blks:
            if b.typeset_result and b.typeset_result.fitted_font_size > min_fs + 0.05 and not (b.user_edited and b.custom_font_size):
                txt = b.dst_text if b.dst_text is not None else b.src_text
                plain = "".join(v for k, v in expand_display_tokens(b, txt) if k == "text")
                spec = resolve_font(b.style.font_family, b.style.is_bold, b.style.is_italic, plain or txt)
                bw = max(b.layout_bbox[2] - b.layout_bbox[0], 10.0)
                ls = b.typeset_result.letter_spacing
                lines, tok_lines = wrap_block_lines(b, spec, txt, min_fs, ls, bw)
                b.typeset_result.fitted_font_size = round(min_fs, 2)
                b.typeset_result.lines = lines
                b.typeset_result.line_tokens = tok_lines


def run_pass7_typeset(
    ir: IRDocument,
    shorten_cb: Optional[Callable[[BlockIR, int], Optional[str]]] = None,
) -> IRDocument:
    """Run Pass 7 AdaptiveTypesetter across all pages."""
    for page in ir.pages:
        typeset_page(page, shorten_cb=shorten_cb)
    return ir
