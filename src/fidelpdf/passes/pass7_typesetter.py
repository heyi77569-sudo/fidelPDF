"""Pass 7: AdaptiveTypesetter (HarfBuzz width measurement, 4-tier Auto-Fit, table row sync)."""

from __future__ import annotations

import re
import statistics
from typing import Any, Callable, Optional

from fidelpdf.errors import WARN_OVERFLOW
from fidelpdf.fonts.embedder import shape_text
from fidelpdf.fonts.resolver import FontSpec, detect_script, resolve_font
from fidelpdf.ir.schema import BlockIR, IRDocument, PageIR, TypesetResult

_INLINE_TOKEN_RE = re.compile(r"(\{\{KEEP_\d+\}\})")
_KEEP_TOKEN_RE = re.compile(r"\{\{KEEP_\d+\}\}")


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
            elif tok.kind == "superscript":
                out.append(("superscript", part))
            else:
                out.append(("text", tok.text))
        elif _KEEP_TOKEN_RE.fullmatch(part):
            # Orphan placeholder (no protected-token mapping): never print it literally.
            continue
        else:
            out.append(("text", part))
    return out


def _tokenize_for_wrap(segments: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Break text segments into wrappable atoms (words+trailing space or CJK chars), keeping formulas atomic."""
    atoms: list[tuple[str, str]] = []
    for kind, val in segments:
        if kind in ("formula", "superscript"):
            atoms.append((kind, val))
            continue
        # Split into runs: whitespace-delimited words, or individual CJK chars
        i = 0
        n = len(val)
        while i < n:
            ch = val[i]
            if ch in ("\n", "\r"):
                if ch == "\r" and i + 1 < n and val[i + 1] == "\n":
                    i += 2
                else:
                    i += 1
                atoms.append(("newline", "\n"))
            elif "\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" or "\uac00" <= ch <= "\ud7af":
                atoms.append(("text", ch))
                i += 1
            elif ch.isspace():
                j = i
                while j < n and val[j].isspace() and val[j] not in ("\n", "\r"):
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


_CJK_NO_LINE_START = frozenset("，。、；：？！）〕］｝〉》」』】·…—～‰°℃’”％")
_CJK_NO_LINE_END = frozenset("（〔［｛〈《「『【‘“[")


def _atom_text(blk: BlockIR, kind: str, val: str) -> str:
    if kind in ("formula", "superscript"):
        tok = blk.protected_tokens.get(val)
        return tok.text if tok else ""
    return val


def _first_glyph(blk: BlockIR, tokens: list[tuple[str, str]]) -> str:
    for kind, val in tokens:
        text = _atom_text(blk, kind, val)
        if text:
            return text[0]
    return ""


def _last_glyph(blk: BlockIR, tokens: list[tuple[str, str]]) -> str:
    for kind, val in reversed(tokens):
        text = _atom_text(blk, kind, val)
        if text:
            return text[-1]
    return ""


def _apply_kinsoku(blk: BlockIR, lines: list[list[tuple[str, str]]], max_moves: int = 6) -> bool:
    """CJK 禁则：不让标点落在行首、开括号留在行尾。

    Returns True when any token moved (so the caller knows to remeasure line widths).
    """
    moved_any = False
    for i in range(len(lines) - 1):
        cur, nxt = lines[i], lines[i + 1]
        while nxt and nxt[0] == ("text", " "):
            nxt.pop(0)
        while cur and cur[-1] == ("text", " "):
            cur.pop()
        if not cur or not nxt:
            continue
        moved = 0
        while nxt and moved < max_moves and _first_glyph(blk, nxt) in _CJK_NO_LINE_START:
            cur.append(nxt.pop(0))
            moved += 1
        moved_any = moved_any or moved > 0
        moved = 0
        while len(cur) > 1 and moved < max_moves and _last_glyph(blk, cur) in _CJK_NO_LINE_END:
            nxt.insert(0, cur.pop())
            moved += 1
        moved_any = moved_any or moved > 0
    if moved_any:
        lines[:] = [line for line in lines if line]
    return moved_any


def _apply_kinsoku_str(lines: list[list[tuple[str, int]]], max_moves: int = 6) -> bool:
    """String-token variant of `_apply_kinsoku` used by the span-aware wrapper."""
    moved_any = False
    for i in range(len(lines) - 1):
        cur, nxt = lines[i], lines[i + 1]
        while nxt and nxt[0][0] == " ":
            nxt.pop(0)
        while cur and cur[-1][0] == " ":
            cur.pop()
        if not cur or not nxt:
            continue
        moved = 0
        while nxt and moved < max_moves and nxt[0][0] and nxt[0][0][0] in _CJK_NO_LINE_START:
            cur.append(nxt.pop(0))
            moved += 1
        moved_any = moved_any or moved > 0
        moved = 0
        while len(cur) > 1 and moved < max_moves and cur[-1][0] and cur[-1][0][-1] in _CJK_NO_LINE_END:
            nxt.insert(0, cur.pop())
            moved += 1
        moved_any = moved_any or moved > 0
    if moved_any:
        lines[:] = [line for line in lines if line]
    return moved_any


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
    if kind == "superscript":
        tok = blk.protected_tokens.get(val)
        text = tok.text if tok else ""
        ratio = tok.size_ratio if tok and tok.size_ratio > 0 else 1.0
        run = shape_text(spec, text, letter_spacing_em=letter_spacing_em)
        return (run.total_advance_em / 1000.0) * font_size * ratio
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
    if _measure_atom_width(spec, blk, "text", word, font_size, letter_spacing_em) <= max_w * 1.01:
        return [word]
    # 短的不可断 token（`2025<a`、`mm3`、`USA`）在窄表格单元格里也必须能断开，
    # 否则整块横向溢出（organoids 第 31 页 19.2pt 宽的格子放 `[译] 2025<a` 超 8pt）。
    # 只有 1-2 个字符的原子不拆（拆了没有意义、且会把单位切碎）。
    if len(word) < 3:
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
    if len(rem) >= 3:
        # 收尾：剩下的部分仍超宽时按字符硬断（窄表格单元格里 `2025<a` / `mm3` 这类
        # 不可断 token 必须切开，否则整块横向溢出）。至少保留 2 字符，避免出现孤字。
        while len(rem) > 2 and _measure_atom_width(
            spec, blk, "text", rem, font_size, letter_spacing_em
        ) > max_w:
            out.append(rem[:2])
            rem = rem[2:]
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
    # G5: a block with valid translated span ranges is measured per style run (bold/italic runs are
    # wider than the default face, so measuring with a single spec would under-count).
    if getattr(blk, "spans", None):
        span_lines, span_tokens, span_w = _wrap_spans(blk, text, font_size, letter_spacing_em, max_width)
        if span_lines:
            return span_lines, span_tokens, span_w
    raw_atoms = _tokenize_for_wrap(expand_display_tokens(blk, text))
    if not raw_atoms:
        return [""], [[""]], 0.0

    is_free_cjk = blk.table_cell_ref is None and any(
        "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u4dbf" or "\u4e00" <= ch <= "\u9fff"
        for ch in text
    )
    max_w = max(max_width * (0.98 if is_free_cjk else 1.0), font_size * 1.2)
    if allow_word_break:
        atoms: list[tuple[str, str]] = []
        for kind, val in raw_atoms:
            # 长的拉丁复合词一律尝试断开（原有行为）；**本身已超宽**的短 token
            # （`2025<a`、`mm3`、长度 3-7）在窄表格单元格里也必须断，否则整块横向溢出
            # （organoids 第 31 页 19.2pt 宽的格子放 `2025<a` 超 8pt）。
            needs_break = (
                kind == "text"
                and val != " "
                and (
                    len(val) >= 8
                    or (
                        len(val) >= 3
                        and _measure_atom_width(spec, blk, "text", val, font_size, letter_spacing_em) > max_w
                    )
                )
            )
            if needs_break:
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
        if kind == "newline":
            if lines_tokens[-1] and lines_tokens[-1][-1] == ("text", " "):
                lines_tokens[-1].pop()
                cur_w -= space_w
            max_line_w = max(max_line_w, cur_w)
            lines_tokens.append([])
            cur_w = 0.0
            continue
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

    if _apply_kinsoku(blk, lines_tokens):
        max_line_w = max(
            (
                sum(
                    _measure_atom_width(spec, blk, k, v, font_size, letter_spacing_em)
                    for k, v in line
                )
                for line in lines_tokens
            ),
            default=0.0,
        )

    # Coalesce adjacent text atoms per line
    str_lines: list[str] = []
    tok_lines: list[list[str]] = []
    for line in lines_tokens:
        merged: list[str] = []
        buf: list[str] = []
        for k, v in line:
            if k in ("formula", "superscript"):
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


# ---------------------------------------------------------------------------
# W4-1 (G5): span-aware measurement / wrapping
# ---------------------------------------------------------------------------

_SPAN_STYLE_CACHE: dict[tuple[str, bool, bool, str], FontSpec] = {}


def _has_graphic_protected_tokens(protected_tokens: dict[str, Any]) -> bool:
    return any(getattr(pt, "kind", "") in ("inline_formula", "superscript") for pt in (protected_tokens or {}).values())


def project_spans_to_expanded(
    text: str,
    protected_tokens: dict[str, Any],
    spans: list[dict[str, Any]],
) -> tuple[str, list[tuple[int, int, bool, bool, list[int]]]]:
    """Expand plain-text {{KEEP_n}} tokens and remap span [dst_start, dst_end) onto the expanded string."""
    if not spans or not text or _has_graphic_protected_tokens(protected_tokens):
        return text, []
    if not protected_tokens:
        expanded = text
        pos_map: Optional[list[int]] = None
    else:
        parts: list[str] = []
        pos_map = [0] * (len(text) + 1)
        out_pos = 0
        cursor = 0
        for m in re.finditer(r"\{\{KEEP_\d+\}\}", text):
            s, e = m.start(), m.end()
            for idx in range(cursor, s):
                pos_map[idx] = out_pos
                parts.append(text[idx])
                out_pos += 1
            tok = m.group(0)
            ptok = protected_tokens.get(tok)
            rep = str(getattr(ptok, "text", tok)) if ptok is not None else tok
            tok_out_start = out_pos
            parts.append(rep)
            out_pos += len(rep)
            pos_map[s] = tok_out_start
            for idx in range(s + 1, e):
                pos_map[idx] = tok_out_start
            cursor = e
        for idx in range(cursor, len(text)):
            pos_map[idx] = out_pos
            parts.append(text[idx])
            out_pos += 1
        pos_map[len(text)] = out_pos
        expanded = "".join(parts)

    runs: list[tuple[int, int, bool, bool, list[int]]] = []
    for sp in spans:
        s = sp.get("dst_start")
        e = sp.get("dst_end")
        if s is None or e is None:
            continue
        try:
            si, ei = int(s), int(e)
        except (TypeError, ValueError):
            return expanded, []
        si = max(0, min(si, len(text)))
        ei = max(0, min(ei, len(text)))
        if pos_map is not None:
            si, ei = pos_map[si], pos_map[ei]
        si = max(0, min(si, len(expanded)))
        ei = max(0, min(ei, len(expanded)))
        if ei <= si:
            continue
        runs.append((si, ei, bool(sp.get("is_bold")), bool(sp.get("is_italic")), list(sp.get("color_rgb") or [])))
    if not runs:
        return expanded, []
    runs.sort(key=lambda r: r[0])
    prev_end = 0
    for r in runs:
        if r[0] < prev_end:
            return expanded, []
        prev_end = r[1]
    return expanded, runs


def span_style_runs(blk: BlockIR, text_len: int) -> list[tuple[int, int, bool, bool, list[int]]]:
    """Return usable (dst_start, dst_end, bold, italic, color_rgb) runs clipped to `text_len`.

    Only spans carrying a *valid* translated range participate. Spans left without a range are the
    block's default style, so they simply fall through to the main font/colour. Anything reversed or
    overlapping is discarded so the caller keeps the block's default main style.
    Blocks with plain-text `{{KEEP_n}}` tokens remap offsets through token expansion; blocks with
    graphic `inline_formula`/`superscript` tokens are excluded.
    """
    spans = getattr(blk, "spans", None) or []
    if not spans or _has_graphic_protected_tokens(blk.protected_tokens):
        return []
    raw_text = blk.dst_text if blk.dst_text is not None else blk.src_text
    if blk.protected_tokens and text_len != len(raw_text):
        _exp, runs = project_spans_to_expanded(raw_text, blk.protected_tokens, spans)
        return [(max(0, min(s, text_len)), max(0, min(e, text_len)), b, i, rgb) for s, e, b, i, rgb in runs if min(e, text_len) > max(0, min(s, text_len))]
    runs: list[tuple[int, int, bool, bool, list[int]]] = []
    for sp in spans:
        s = sp.get("dst_start")
        e = sp.get("dst_end")
        if s is None or e is None:
            continue
        try:
            si, ei = int(s), int(e)
        except (TypeError, ValueError):
            return []
        si, ei = max(0, min(si, text_len)), max(0, min(ei, text_len))
        if ei <= si:
            continue
        runs.append((si, ei, bool(sp.get("is_bold")), bool(sp.get("is_italic")), list(sp.get("color_rgb") or [])))
    if not runs:
        return []
    runs.sort(key=lambda r: r[0])
    prev_end = 0
    for r in runs:
        if r[0] < prev_end:
            return []
        prev_end = r[1]
    return runs


def _span_spec(
    blk: BlockIR,
    bold: bool,
    italic: bool,
    sample: str,
    block_script: str = "",
) -> FontSpec:
    fam = blk.style.font_family
    atom_script = detect_script(sample)
    eff_script = block_script if (block_script and atom_script == "latin") else atom_script
    key = (fam, bold, italic, eff_script)
    cached = _SPAN_STYLE_CACHE.get(key)
    if cached is None:
        probe = sample
        if eff_script == "cjk" and not any(
            "\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" or "\uac00" <= ch <= "\ud7af"
            for ch in probe
        ):
            probe = f"{probe}\u4e2d"
        elif eff_script == "rtl" and detect_script(probe) != "rtl":
            probe = f"{probe}\u0627"
        cached = resolve_font(fam, bold, italic, probe)
        _SPAN_STYLE_CACHE[key] = cached
    return cached


def _style_at(
    runs: list[tuple[int, int, bool, bool, list[int]]],
    pos: int,
    default: tuple[bool, bool] = (False, False),
) -> tuple[bool, bool]:
    """Return the (bold, italic) of the span covering `pos`, else `default`."""
    for s, e, bold, italic, _rgb in runs:
        if s <= pos < e:
            return bold, italic
    return default


def span_font_size_at(blk: BlockIR, pos: int, default_fs: float) -> float:
    """Return per-span font_size override covering expanded/raw offset `pos`, else `default_fs`."""
    spans = getattr(blk, "spans", None) or []
    if not spans:
        return default_fs
    for sp in spans:
        fs_ov = sp.get("font_size")
        if fs_ov is None:
            continue
        s, e = sp.get("dst_start"), sp.get("dst_end")
        if s is None or e is None:
            continue
        try:
            if int(s) <= pos < int(e):
                return max(4.0, float(fs_ov))
        except (TypeError, ValueError):
            continue
    return default_fs


def _measure_atom_styled(
    blk: BlockIR,
    runs: list[tuple[int, int, bool, bool, list[int]]],
    atom: str,
    start: int,
    font_size: float,
    letter_spacing_em: float,
    block_script: str = "",
) -> float:
    """Measure one wrap atom with the font of the style run its first character belongs to."""
    default_style = (bool(blk.style.is_bold), bool(blk.style.is_italic))
    bold, italic = _style_at(runs, start, default=default_style)
    spec = _span_spec(blk, bold, italic, atom, block_script=block_script)
    run = shape_text(spec, atom, letter_spacing_em=letter_spacing_em)
    eff_fs = span_font_size_at(blk, start, font_size)
    return (run.total_advance_em / 1000.0) * eff_fs


def _iter_atoms_with_offsets(text: str) -> list[tuple[str, int, int]]:
    """Split plain text into wrappable atoms, keeping each atom's [start, end) character offsets."""
    atoms: list[tuple[str, int, int]] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in ("\n", "\r"):
            j = i + 2 if (ch == "\r" and i + 1 < n and text[i + 1] == "\n") else i + 1
            atoms.append(("\n", i, j))
            i = j
        elif "\u4e00" <= ch <= "\u9fff" or "\u3040" <= ch <= "\u30ff" or "\uac00" <= ch <= "\ud7af":
            atoms.append((ch, i, i + 1))
            i += 1
        elif ch.isspace():
            j = i
            while j < n and text[j].isspace() and text[j] not in ("\n", "\r"):
                j += 1
            atoms.append((" ", i, j))
            i = j
        else:
            j = i
            while j < n and not text[j].isspace() and not ("\u4e00" <= text[j] <= "\u9fff"):
                j += 1
            atoms.append((text[i:j], i, j))
            i = j
    return atoms


def _wrap_spans(
    blk: BlockIR,
    text: str,
    font_size: float,
    letter_spacing_em: float,
    max_width: float,
) -> tuple[list[str], list[list[str]], float]:
    """Wrap a multi-style block, measuring each atom with the style of the characters it covers."""
    if getattr(blk, "protected_tokens", None):
        text, runs = project_spans_to_expanded(text, blk.protected_tokens, getattr(blk, "spans", None) or [])
    else:
        runs = span_style_runs(blk, len(text))
    if not runs or not text:
        return [], [], 0.0
    atoms = _iter_atoms_with_offsets(text)
    is_free_cjk = blk.table_cell_ref is None and any(
        "\u3040" <= ch <= "\u30ff" or "\u3400" <= ch <= "\u4dbf" or "\u4e00" <= ch <= "\u9fff"
        for ch in text
    )
    max_w = max(max_width * (0.98 if is_free_cjk else 1.0), font_size * 1.2)
    block_script = detect_script(text)
    space_w = _measure_atom_styled(blk, runs, " ", 0, font_size, letter_spacing_em, block_script=block_script)

    lines_tokens: list[list[tuple[str, int]]] = [[]]
    cur_w = 0.0
    max_line_w = 0.0
    for atom, s, _e in atoms:
        if atom == "\n":
            if lines_tokens[-1] and lines_tokens[-1][-1][0] == " ":
                lines_tokens[-1].pop()
                cur_w -= space_w
            max_line_w = max(max_line_w, cur_w)
            lines_tokens.append([])
            cur_w = 0.0
            continue
        if atom == " ":
            if lines_tokens[-1]:
                lines_tokens[-1].append((" ", s))
                cur_w += space_w
            continue
        aw = _measure_atom_styled(blk, runs, atom, s, font_size, letter_spacing_em, block_script=block_script)
        if lines_tokens[-1] and (cur_w + aw) > max_w * 1.01:
            if lines_tokens[-1][-1][0] == " ":
                lines_tokens[-1].pop()
                cur_w -= space_w
            max_line_w = max(max_line_w, cur_w)
            lines_tokens.append([(atom, s)])
            cur_w = aw
        else:
            lines_tokens[-1].append((atom, s))
            cur_w += aw
    max_line_w = max(max_line_w, cur_w)

    if _apply_kinsoku_str(lines_tokens):
        # Remeasure with each atom's real character offset, not the style at offset 0.
        max_line_w = max(
            (
                sum(
                    _measure_atom_styled(
                        blk, runs, atom, start, font_size, letter_spacing_em, block_script=block_script
                    )
                    for atom, start in line
                )
                for line in lines_tokens
            ),
            default=0.0,
        )

    str_lines: list[str] = []
    tok_lines: list[list[str]] = []
    for line in lines_tokens:
        merged = "".join(atom for atom, _s in line).rstrip()
        tok_lines.append([merged] if merged else [""])
        str_lines.append(merged)
    return str_lines, tok_lines, max_line_w


def _vertical_cjk(text: str) -> bool:
    """True when a vertical target script is still predominantly CJK (so it stays 直排)."""
    compact = [c for c in text if not c.isspace()]
    if not compact:
        return False
    cjk = sum(
        1
        for c in compact
        if "\u4e00" <= c <= "\u9fff"
        or "\u3400" <= c <= "\u4dbf"
        or "\u3040" <= c <= "\u30ff"
        or "\uac00" <= c <= "\ud7af"
        or "\u3000" <= c <= "\u303f"
    )
    return cjk / len(compact) >= 0.50


def _fit_rotated_90_block(blk: BlockIR) -> None:
    """Typeset a ±90° rotated block using box height as line width and box width as stack height."""
    text = blk.dst_text if blk.dst_text is not None else blk.src_text
    expanded_plain = "".join(v for k, v in expand_display_tokens(blk, text) if k == "text")
    spec = resolve_font(
        blk.style.font_family,
        blk.style.is_bold,
        blk.style.is_italic,
        expanded_plain or text,
    )
    line_w_cap = max(blk.layout_bbox[3] - blk.layout_bbox[1], 10.0)
    stack_h_cap = max(blk.layout_bbox[2] - blk.layout_bbox[0], 4.0)
    orig_fs = max(blk.style.font_size, 4.0)
    orig_lh = max(blk.style.line_height, 1.05)
    min_fs = max(4.5, min(orig_fs, orig_fs * 0.50))

    best_fs = orig_fs
    best_lh = min(orig_lh, 1.18)
    best_lines: list[str] = []
    best_tok: list[list[str]] = []
    best_lw = 0.0
    allow_break = stack_h_cap >= min_fs * 1.9
    cur_fs = orig_fs
    while cur_fs >= min_fs - 1e-4:
        t_fs = max(min_fs, cur_fs)
        for lh in (orig_lh, min(orig_lh, 1.12), 1.05):
            lines, tok_lines, max_lw = _wrap_and_measure(
                blk, spec, text, t_fs, 0.0, line_w_cap, allow_word_break=allow_break
            )
            best_fs, best_lh, best_lines, best_tok, best_lw = t_fs, lh, lines, tok_lines, max_lw
            if _fits_box(len(lines), max_lw, t_fs, lh, line_w_cap, max(stack_h_cap, t_fs * 1.05)):
                blk.typeset_result = TypesetResult(
                    fitted_font_size=round(t_fs, 2),
                    fitted_line_height=round(lh, 3),
                    letter_spacing=0.0,
                    lines=lines,
                    line_tokens=tok_lines,
                    warning=None,
                    horiz_scale=100.0,
                )
                return
        if t_fs <= min_fs + 1e-4:
            break
        cur_fs -= max(orig_fs * 0.08, 0.4)

    hz = 100.0
    if best_lw > line_w_cap * 1.005 and line_w_cap > 0 and best_lw > 0:
        hz = round(max(55.0, min(100.0, (line_w_cap / best_lw) * 98.0)), 1)
    warn = None if _fits_box(len(best_lines), best_lw * (hz / 100.0), best_fs, best_lh, line_w_cap, max(stack_h_cap, best_fs * 1.05)) else WARN_OVERFLOW
    if warn and WARN_OVERFLOW not in blk.warnings:
        blk.warnings.append(WARN_OVERFLOW)
    blk.typeset_result = TypesetResult(
        fitted_font_size=round(best_fs, 2),
        fitted_line_height=round(best_lh, 3),
        letter_spacing=0.0,
        lines=best_lines,
        line_tokens=best_tok,
        warning=warn,
        horiz_scale=hz,
    )


def _fit_vertical_block(page: PageIR, blk: BlockIR) -> None:
    """G7: typeset one unlocked vertical column.

    * CJK target -> genuine 直排: every glyph stacks down its column, columns march right-to-left
      (`typeset_result.lines` holds one string per column, columns ordered right-to-left).
    * Latin/other target -> the column is too narrow for stacked latin letters, so the block is
      rotated 90 degrees clockwise: `box_h` becomes the line width and `box_w` caps the stack.
    """
    text = blk.dst_text if blk.dst_text is not None else blk.src_text
    plain = "".join(v for k, v in expand_display_tokens(blk, text) if k == "text")
    orig_fs = max(blk.style.font_size, 4.0)
    bx0, by0, bx1, by1 = blk.layout_bbox
    box_w = max(bx1 - bx0, 6.0)
    box_h = max(by1 - by0, 6.0)
    min_fs = max(orig_fs * 0.65, 6.0)

    if not plain.strip():
        blk.typeset_result = TypesetResult(
            fitted_font_size=round(orig_fs, 2), fitted_line_height=round(blk.style.line_height, 3), lines=[""]
        )
        return

    if not _vertical_cjk(plain):
        # Latin in a vertical column: keep the 90-degree rotated flow, but bound it by the column.
        blk.rotation = 90.0
        line_h = max(blk.style.line_height, 1.05)
        fs = orig_fs
        while fs >= min_fs - 1e-4:
            chars_per_line = max(1, int(box_h / max(fs, 1e-6)))
            n_cols = 0
            n_lines = 0
            for word in plain.split():
                wl = max(1, len(word) + 1)
                n_lines += max(1, -(-wl // chars_per_line))
            n_cols = max(1, -(-n_lines // max(1, int(box_w / (fs * line_h)))))
            if n_cols <= 1:
                break
            fs -= max(orig_fs * 0.05, 0.3)
        fs = max(fs, min_fs)
        # Re-wrap for the rotated flow so Pass 9 can emit real multi-line rotated text.
        spec = resolve_font(blk.style.font_family, blk.style.is_bold, blk.style.is_italic, plain)
        lines, tok_lines, max_lw = _wrap_and_measure(
            blk, spec, text, fs, 0.0, box_h, allow_word_break=True
        )
        warn = None
        if len(lines) * fs * line_h > box_w * 1.02:
            warn = WARN_OVERFLOW
            if WARN_OVERFLOW not in blk.warnings:
                blk.warnings.append(WARN_OVERFLOW)
        blk.typeset_result = TypesetResult(
            fitted_font_size=round(fs, 2),
            fitted_line_height=round(line_h, 3),
            letter_spacing=0.0,
            lines=lines,
            line_tokens=tok_lines,
            warning=warn,
        )
        return

    # Genuine vertical CJK: stack glyphs down each column, columns right-to-left.
    chars = [c for c in plain if not c.isspace()]
    fs = orig_fs
    col_step = 1.0
    max_cols = 1
    per_col = 1
    while fs >= min_fs - 1e-4:
        col_step = max(fs * 1.05, 1.0)
        max_cols = max(1, int(box_w / col_step))
        per_col = max(1, int(box_h / col_step))
        if -(-len(chars) // per_col) <= max_cols:
            break
        fs -= max(orig_fs * 0.04, 0.3)
    fs = max(fs, min_fs)
    col_step = max(fs * 1.05, 1.0)
    max_cols = max(1, int(box_w / col_step))
    per_col = max(1, int(box_h / col_step))

    columns: list[str] = []
    cur: list[str] = []
    for ch in chars:
        cur.append(ch)
        if len(cur) >= per_col:
            columns.append("".join(cur))
            cur = []
    if cur:
        columns.append("".join(cur))
    if len(columns) > max_cols:
        # Still too many columns: fold the remainder into the last allowed column.
        columns = columns[: max_cols - 1] + ["".join(columns[max_cols - 1 :])]

    warn = None
    if len(columns) > max_cols or len(columns[0]) * col_step > box_h * 1.02:
        warn = WARN_OVERFLOW
        if WARN_OVERFLOW not in blk.warnings:
            blk.warnings.append(WARN_OVERFLOW)
    blk.rotation = 0.0
    blk.typeset_result = TypesetResult(
        fitted_font_size=round(fs, 2),
        fitted_line_height=round(max(col_step / max(fs, 1e-6), 1.0), 3),
        letter_spacing=0.0,
        lines=columns,
        line_tokens=[[col] if col else [""] for col in columns],
        warning=warn,
    )


def _fits_height(n_lines: int, fs: float, lh: float, max_h: float) -> bool:
    if n_lines <= 1:
        return fs <= max_h * 1.15
    total_h = fs + (n_lines - 1) * fs * lh
    return total_h <= max_h * 1.01


def _fits_box(n_lines: int, max_line_w: float, fs: float, lh: float, box_w: float, box_h: float) -> bool:
    return _fits_height(n_lines, fs, lh, box_h) and (max_line_w <= box_w * 1.02)


def _non_bg_images(page: PageIR) -> list[list[float]]:
    page_area = max(page.width * page.height, 1.0)
    return [
        img.bbox
        for img in page.image_blocks
        if len(img.bbox) >= 4 and ((img.bbox[2] - img.bbox[0]) * (img.bbox[3] - img.bbox[1])) < 0.60 * page_area
    ]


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
        ox0, oy0, ox1, _ = other.layout_bbox
        if max(bx0, ox0) < min(bx1, ox1) and oy0 >= by1 - 2.0 and oy0 < new_y1 + 2.0:
            return False
    for grid in page.table_grids:
        gx0, gy0, gx1, _ = grid.bbox
        if max(bx0, gx0) < min(bx1, gx1) and gy0 >= by1 - 2.0 and gy0 < new_y1 + 2.0:
            return False
    for ib in _non_bg_images(page):
        ix0, iy0, ix1, _ = ib
        if max(bx0, ix0) < min(bx1, ix1) and iy0 >= by1 - 2.0 and iy0 < new_y1 + 2.0:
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
        ox0, oy0, ox1, _ = other.layout_bbox
        if min(bx1, ox1) - max(bx0, ox0) > 2.0 and oy0 >= by0 + 2.0:
            limit_y = min(limit_y, oy0 - 1.5)
    if blk.table_cell_ref is None:
        for grid in page.table_grids:
            gx0, gy0, gx1, _ = grid.bbox
            if min(bx1, gx1) - max(bx0, gx0) > 2.0 and gy0 >= by0 + 2.0:
                limit_y = min(limit_y, gy0 - 1.5)
        for ib in _non_bg_images(page):
            ix0, iy0, ix1, _ = ib
            if min(bx1, ix1) - max(bx0, ix0) > 2.0 and iy0 >= by0 + 2.0:
                limit_y = min(limit_y, iy0 - 1.5)
    return max(4.0, limit_y - by0)


def _min_bottom_gap(page: PageIR, blk: BlockIR, orig_fs: float) -> float:
    """Require generous breathing room above section headings and visual obstacles."""
    bx0, by0, bx1, _ = blk.layout_bbox
    best_y: Optional[float] = None
    is_heading_or_img = False
    for other in page.blocks:
        if other.id == blk.id:
            continue
        if blk.table_cell_ref is not None and other.table_cell_ref != blk.table_cell_ref:
            continue
        ox0, oy0, ox1, _ = other.layout_bbox
        if min(bx1, ox1) - max(bx0, ox0) > 2.0 and oy0 >= by0 + 2.0:
            if best_y is None or oy0 < best_y:
                best_y = oy0
                is_heading_or_img = (other.block_type == "title") or (other.style.font_size >= orig_fs * 1.25)
    if blk.table_cell_ref is None:
        for ib in _non_bg_images(page):
            ix0, iy0, ix1, _ = ib
            if min(bx1, ix1) - max(bx0, ix0) > 2.0 and iy0 >= by0 + 2.0:
                if best_y is None or iy0 < best_y:
                    best_y = iy0
                    is_heading_or_img = True
    if is_heading_or_img:
        return max(8.0, orig_fs * 0.85)
    return max(4.5, orig_fs * 0.45)


def _left_horizontal_clearance(page: PageIR, blk: BlockIR, box_w: float, avail_w: float, orig_fs: float) -> float:
    """Leftward expansion width for right-edge single-line labels/roles blocked on the right."""
    bx0, by0, bx1, by1 = blk.layout_bbox
    box_h_raw = max(by1 - by0, 4.0)
    if (
        blk.table_cell_ref is not None
        or blk.user_edited
        or blk.style.bg_color_rgb is not None
        or abs(blk.rotation) > 1e-3
        or blk.writing_mode != "horizontal"
        or box_h_raw >= orig_fs * 1.9
        or avail_w > box_w + 4.0
    ):
        return box_w
    content_right = max((b.layout_bbox[2] for b in page.blocks if not b.locked), default=page.width * 0.90)
    if bx1 < content_right - 18.0:
        return box_w
    nearest_left_x1 = page.width * 0.06
    for other in page.blocks:
        if other.id == blk.id:
            continue
        _, oy0, ox1, oy1 = other.layout_bbox
        if min(by1, oy1) - max(by0, oy0) > -2.0 and ox1 <= bx0 + 2.0:
            nearest_left_x1 = max(nearest_left_x1, ox1)
    for grid in page.table_grids:
        _, gy0, gx1, gy1 = grid.bbox
        if min(by1, gy1) - max(by0, gy0) > -2.0 and gx1 <= bx0 + 2.0:
            nearest_left_x1 = max(nearest_left_x1, gx1)
    for ib in _non_bg_images(page):
        _, iy0, ix1, iy1 = ib
        if min(by1, iy1) - max(by0, iy0) > -2.0 and ix1 <= bx0 + 2.0:
            nearest_left_x1 = max(nearest_left_x1, ix1)
    limit_x0 = max(page.width * 0.06, nearest_left_x1 + 12.0, bx1 - page.width * 0.48)
    return max(box_w, bx1 - limit_x0)


def _horizontal_clearance(page: PageIR, blk: BlockIR) -> float:
    """Maximum safe right-expansion width without crossing column gutters or hitting same-row obstacles."""
    bx0, by0, bx1, by1 = blk.layout_bbox
    cur_w = max(bx1 - bx0, 10.0)
    if (
        blk.user_edited
        or blk.table_cell_ref is not None
        or blk.style.align not in ("left", "justify")
        or blk.style.bg_color_rgb is not None
        or abs(blk.rotation) > 1e-3
        or blk.writing_mode != "horizontal"
    ):
        return cur_w

    content_right = max((b.layout_bbox[2] for b in page.blocks if not b.locked), default=page.width * 0.90)
    sym_right = page.width - min(bx0, page.width * 0.15)
    limit_x = max(bx1, min(page.width * 0.94, max(content_right, sym_right)))

    # 2-page landscape spread spine guard: never let left-page blocks expand across the center fold.
    is_landscape_spread = False
    if page.width >= page.height * 1.25:
        mid = page.width * 0.5
        has_left = any(b.src_bbox[2] <= mid + 8.0 for b in page.blocks)
        has_right = any(b.src_bbox[0] >= mid - 8.0 for b in page.blocks)
        spans_spine = any(
            b.block_type != "title" and b.src_bbox[0] < mid - 12.0 and b.src_bbox[2] > mid + 12.0
            for b in page.blocks
        )
        if has_left and has_right and not spans_spine:
            is_landscape_spread = True
            if bx1 <= mid + 4.0:
                limit_x = min(limit_x, mid - 12.0)

    # Cap horizontal stretching on wide prose blocks on landscape spreads (or already wide multi-line
    # blocks) so they wrap cleanly, while letting short single-column portrait clauses expand right.
    is_wide_multiline = cur_w >= page.width * 0.45 and (by1 - by0) >= blk.style.font_size * 2.2
    if (
        (is_landscape_spread and cur_w >= 140.0) or is_wide_multiline
    ) and blk.block_type in ("paragraph", "caption", "footer"):
        limit_x = min(limit_x, bx0 + max(cur_w * 1.28, cur_w + 54.0))

    for other in page.blocks:
        if other.id == blk.id:
            continue
        ox0, oy0, _, oy1 = other.layout_bbox
        if min(by1, oy1) - max(by0, oy0) > -2.0 and ox0 >= bx1 - 2.0:
            limit_x = min(limit_x, ox0 - 4.0)
    for grid in page.table_grids:
        gx0, gy0, _, gy1 = grid.bbox
        if min(by1, gy1) - max(by0, gy0) > -2.0 and gx0 >= bx1 - 2.0:
            limit_x = min(limit_x, gx0 - 4.0)
    for ib in _non_bg_images(page):
        ix0, iy0, _, iy1 = ib
        if min(by1, iy1) - max(by0, iy0) > -2.0 and ix0 >= bx1 - 2.0:
            limit_x = min(limit_x, ix0 - 4.0)

    for rc in page.blocks:
        if rc.id == blk.id:
            continue
        rx0, ry0, _, ry1 = rc.layout_bbox
        if rx0 <= bx1 + 12.0 or rx0 <= page.width * 0.35:
            continue
        has_col_pair = any(
            lc.layout_bbox[0] <= bx0 + 35.0
            and lc.layout_bbox[2] < rx0 - 8.0
            and (min(lc.layout_bbox[3], ry1) - max(lc.layout_bbox[1], ry0)) > 2.0
            for lc in page.blocks
        )
        has_full_span = any(
            b.block_type != "title"
            and abs(b.layout_bbox[0] - bx0) <= 45.0
            and b.layout_bbox[2] > rx0 + 20.0
            for b in page.blocks
        )
        if has_col_pair and not has_full_span:
            limit_x = min(limit_x, rx0 - 12.0)

    return max(cur_w, limit_x - bx0)


def _has_fixed_left_marker(page: PageIR, blk: BlockIR) -> bool:
    """True if the block has an un-erased left-margin vector icon or small icon image aligned with line 1."""
    if bool(getattr(blk, "fixed_left_marker", False)):
        return True
    if len(blk.src_bbox) < 4:
        return False
    bx0, by0, _bx1, _by1 = blk.src_bbox[:4]
    y_hi = by0 + max(blk.style.font_size * 1.4, 14.0)
    for ib in _non_bg_images(page):
        ix0, iy0, ix1, iy1 = ib
        if (ix1 - ix0) <= 28.0 and (iy1 - iy0) <= 28.0:
            if ix1 <= bx0 + 2.0 and (bx0 - ix1) <= 24.0 and iy1 > by0 - 2.0 and iy0 < y_hi:
                return True
    return False


def _is_hard_anchor(page: PageIR, blk: BlockIR) -> bool:
    if (
        blk.locked
        or blk.user_edited
        or blk.table_cell_ref is not None
        or blk.block_type == "table_cell"
        or blk.style.bg_color_rgb is not None
        or _has_fixed_left_marker(page, blk)
    ):
        return True
    _, by0, _, by1 = blk.layout_bbox
    for other in page.blocks:
        if other.id != blk.id and (other.locked or other.style.bg_color_rgb is not None):
            if min(by1, other.layout_bbox[3]) - max(by0, other.layout_bbox[1]) > 0.0:
                return True
    for grid in page.table_grids:
        if min(by1, grid.bbox[3]) - max(by0, grid.bbox[1]) > 0.0:
            return True
    for ib in _non_bg_images(page):
        if min(by1, ib[3]) - max(by0, ib[1]) > 0.0:
            return True
    return False


def _has_right_row_sibling(page: PageIR, blk: BlockIR) -> bool:
    if blk.table_cell_ref is not None:
        return False
    _, by0, bx1, by1 = blk.layout_bbox
    for other in page.blocks:
        if other.id == blk.id:
            continue
        ox0, oy0, _, oy1 = other.layout_bbox
        if min(by1, oy1) - max(by0, oy0) > 2.0 and ox0 >= bx1 - 2.0:
            return True
    return False


def _elastic_push_down(page: PageIR, blk: BlockIR, extra_h: float, min_gap: float) -> bool:
    """Dry-run & commit safe downward shift of unlocked downstream blocks without touching hard anchors."""
    if page.preflight.route_channel == "ocr_inpainted":
        return False
    if extra_h <= 0.0 or _is_hard_anchor(page, blk):
        return False
    bx0, by0, bx1, by1 = blk.layout_bbox
    target_y1 = by1 + extra_h
    if target_y1 > page.height * 0.94:
        return False
    for grid in page.table_grids:
        gx0, gy0, gx1, _ = grid.bbox
        if min(bx1, gx1) - max(bx0, gx0) > 2.0 and gy0 >= by0 + 1.0 and gy0 < target_y1 + min_gap:
            return False
    for ib in _non_bg_images(page):
        ix0, iy0, ix1, _ = ib
        if min(bx1, ix1) - max(bx0, ix0) > 2.0 and iy0 >= by0 + 1.0 and iy0 < target_y1 + min_gap:
            return False

    left_prose = sum(
        1
        for o in page.blocks
        if not o.locked
        and (o.src_bbox[0] + o.src_bbox[2]) * 0.5 < page.width * 0.48
        and (o.src_bbox[3] - o.src_bbox[1]) >= max(o.style.font_size * 2.0, 18.0)
    )
    right_prose = sum(
        1
        for o in page.blocks
        if not o.locked
        and (o.src_bbox[0] + o.src_bbox[2]) * 0.5 > page.width * 0.52
        and (o.src_bbox[3] - o.src_bbox[1]) >= max(o.style.font_size * 2.0, 18.0)
    )
    lock_horizontal_rows = not (left_prose >= 2 and right_prose >= 2)

    downstream = sorted(
        (o for o in page.blocks if o.id != blk.id and o.layout_bbox[1] >= by0 + 1.0),
        key=lambda o: (o.layout_bbox[1], o.layout_bbox[0]),
    )
    active: list[tuple[float, float, float]] = [(bx0, bx1, target_y1)]
    shifts: dict[str, float] = {}
    i = 0
    n_down = len(downstream)
    while i < n_down:
        cand = downstream[i]
        row_group = [cand]
        cand_single = (
            lock_horizontal_rows
            and cand.table_cell_ref is None
            and (cand.src_bbox[3] - cand.src_bbox[1]) < max(cand.style.font_size * 2.2, 20.0)
        )
        j = i + 1
        while cand_single and j < n_down:
            nxt = downstream[j]
            if (
                nxt.table_cell_ref is None
                and (nxt.src_bbox[3] - nxt.src_bbox[1]) < max(nxt.style.font_size * 2.2, 20.0)
                and abs(nxt.layout_bbox[1] - cand.layout_bbox[1]) <= 4.0
                and abs(nxt.src_bbox[1] - cand.src_bbox[1]) <= 4.0
            ):
                row_group.append(nxt)
                j += 1
            else:
                break
        i = j if len(row_group) > 1 else i + 1

        row_dy = 0.0
        for member in row_group:
            cx0, cy0, cx1, _ = member.layout_bbox
            req_y0 = cy0
            for ax0, ax1, push_y1 in active:
                if min(ax1, cx1) - max(ax0, cx0) > 2.0 and cy0 < push_y1 + min_gap:
                    req_y0 = max(req_y0, push_y1 + min_gap)
            row_dy = max(row_dy, req_y0 - cy0)
        if row_dy <= 0.0:
            continue

        for member in row_group:
            cx0, cy0, cx1, cy1 = member.layout_bbox
            if _is_hard_anchor(page, member):
                return False
            new_y1 = cy1 + row_dy
            if new_y1 > page.height * 0.94:
                return False
            for grid in page.table_grids:
                gx0, gy0, gx1, gy1 = grid.bbox
                if min(cx1, gx1) - max(cx0, gx0) > 2.0 and gy1 > cy0 + row_dy - 2.0 and gy0 < new_y1 + min_gap:
                    return False
            for ib in _non_bg_images(page):
                ix0, iy0, ix1, iy1 = ib
                if min(cx1, ix1) - max(cx0, ix0) > 2.0 and iy1 > cy0 + row_dy - 2.0 and iy0 < new_y1 + min_gap:
                    return False
            shifts[member.id] = row_dy
            active.append((cx0, cx1, new_y1))

    blk.layout_bbox[3] = round(target_y1, 2)
    for cand in downstream:
        dy = shifts.get(cand.id, 0.0)
        if dy > 0.0:
            cand.layout_bbox[1] = round(cand.layout_bbox[1] + dy, 2)
            cand.layout_bbox[3] = round(cand.layout_bbox[3] + dy, 2)
    return True


def _needed_height(n_lines: int, fs: float, lh: float) -> float:
    return fs if n_lines <= 1 else fs + (n_lines - 1) * fs * lh


def _script_leading_candidates(text: str, orig_lh: float) -> list[float]:
    """Return script-appropriate comfortable leading tiers (CJK, RTL/Indic/SEA, Latin/Cyrillic)."""
    script = detect_script(text)
    if script == "latin":
        for ch in text:
            if 0x0900 <= ord(ch) <= 0x0E7F:
                script = "indic_sea"
                break
    if script == "cjk":
        prefs = (1.54, 1.46, 1.38, 1.30, 1.24)
    elif script in ("rtl", "indic_sea"):
        prefs = (1.48, 1.40, 1.34, 1.26)
    else:
        prefs = (1.38, 1.32, 1.26, 1.22)
    return sorted({round(v, 3) for v in (*prefs, orig_lh) if v >= orig_lh - 1e-4}, reverse=True)


def _commit_typeset(
    blk: BlockIR,
    fs: float,
    lh: float,
    ls: float,
    lines: list[str],
    tok_lines: list[list[str]],
    max_lw: float,
    box_w: float,
    avail_w: float,
    box_h_raw: float,
    max_h_cap: Optional[float] = None,
    warn: Optional[str] = None,
    use_condensed: bool = False,
    horiz_scale: float = 100.0,
) -> None:
    if max_lw + 2.0 > box_w and avail_w > box_w + 0.5:
        new_w = min(avail_w, max(box_w, max_lw + 2.0))
        blk.layout_bbox[2] = round(blk.layout_bbox[0] + new_w, 2)
    need_h = _needed_height(len(lines), fs, lh)
    if max_h_cap is not None and need_h > box_h_raw and max_h_cap > box_h_raw:
        new_h = min(max_h_cap, max(box_h_raw, need_h + 1.0))
        blk.layout_bbox[3] = round(blk.layout_bbox[1] + new_h, 2)
    blk.typeset_result = TypesetResult(
        fitted_font_size=round(fs, 2),
        fitted_line_height=round(lh, 3),
        letter_spacing=ls,
        lines=lines,
        line_tokens=tok_lines,
        warning=warn,
        use_condensed=use_condensed,
        horiz_scale=round(float(horiz_scale), 1),
    )


def _try_push_and_commit(
    page: PageIR,
    blk: BlockIR,
    fs: float,
    lh: float,
    ls: float,
    lines: list[str],
    tok_lines: list[list[str]],
    max_lw: float,
    box_w: float,
    avail_w: float,
    box_h_raw: float,
    extra_h: float,
    min_gap: float,
) -> bool:
    orig_x1 = blk.layout_bbox[2]
    if max_lw + 2.0 > box_w and avail_w > box_w + 0.5:
        blk.layout_bbox[2] = round(blk.layout_bbox[0] + min(avail_w, max(box_w, max_lw + 2.0)), 2)
    if _elastic_push_down(page, blk, extra_h, min_gap):
        blk.typeset_result = TypesetResult(
            fitted_font_size=round(fs, 2),
            fitted_line_height=round(lh, 3),
            letter_spacing=ls,
            lines=lines,
            line_tokens=tok_lines,
            warning=None,
        )
        return True
    blk.layout_bbox[2] = orig_x1
    return False


def _try_nudge_right_row_sibling(
    page: PageIR,
    blk: BlockIR,
    spec: FontSpec,
    text: str,
    orig_fs: float,
    orig_lh: float,
    box_w: float,
    box_h_raw: float,
) -> bool:
    """On a flex-style header row (`[Title] [Role]      [Date]`), nudge `[Role]` into open right space."""
    if (
        blk.table_cell_ref is not None
        or blk.user_edited
        or blk.style.bg_color_rgb is not None
        or blk.style.align not in ("left", "justify")
        or blk.writing_mode != "horizontal"
        or abs(blk.rotation) > 1e-3
    ):
        return False

    bx0, by0, bx1, by1 = blk.layout_bbox
    sib: Optional[BlockIR] = None
    for other in page.blocks:
        if other.id == blk.id:
            continue
        ox0, oy0, _, oy1 = other.layout_bbox
        if min(by1, oy1) - max(by0, oy0) > 2.0 and ox0 >= bx1 - 2.0:
            if sib is None or ox0 < sib.layout_bbox[0]:
                sib = other
    if sib is None:
        return False

    sx0, sy0, sx1, sy1 = sib.layout_bbox
    if (
        sib.locked
        or sib.user_edited
        or sib.table_cell_ref is not None
        or sib.style.bg_color_rgb is not None
        or sib.writing_mode != "horizontal"
        or abs(sib.rotation) > 1e-3
        or (sy1 - sy0) >= max(sib.style.font_size * 1.9, 18.0)
        or (sx0 - bx1) > max(orig_fs * 6.0, 48.0)
    ):
        return False

    non_bg = _non_bg_images(page)
    # Never expand across an inline icon or table border sitting between `blk` and `sib`.
    for ix0, iy0, ix1, iy1 in non_bg:
        if min(by1, iy1) - max(by0, iy0) > -1.0 and ix1 > bx1 - 2.0 and ix0 < sx0 + 2.0:
            return False
    for grid in page.table_grids:
        gx0, gy0, gx1, gy1 = grid.bbox
        if min(by1, gy1) - max(by0, gy0) > -1.0 and gx1 > bx1 - 2.0 and gx0 < sx0 + 2.0:
            return False

    sib_txt = sib.dst_text if sib.dst_text is not None else sib.src_text
    sib_plain = "".join(v for k, v in expand_display_tokens(sib, sib_txt) if k == "text")
    sib_fs = max(sib.style.font_size, 4.0)
    sib_spec = resolve_font(sib.style.font_family, sib.style.is_bold, sib.style.is_italic, sib_plain or sib_txt)
    _, _, sib_lw = _wrap_and_measure(sib, sib_spec, sib_txt, sib_fs, 0.0, page.width, allow_word_break=False)
    sib_need_w = max(sx1 - sx0, sib_lw + 2.0)

    sib_max_x1 = page.width * 0.94
    for other in page.blocks:
        if other.id in (blk.id, sib.id):
            continue
        ox0, oy0, _, oy1 = other.layout_bbox
        if min(sy1, oy1) - max(sy0, oy0) > -2.0 and ox0 >= sx1 - 2.0:
            sib_max_x1 = min(sib_max_x1, ox0 - 12.0)
    for ix0, iy0, _, iy1 in non_bg:
        if min(sy1, iy1) - max(sy0, iy0) > -2.0 and ix0 >= sx0 - 1.0:
            sib_max_x1 = min(sib_max_x1, ix0 - 6.0)
    for grid in page.table_grids:
        gx0, gy0, _, gy1 = grid.bbox
        if min(sy1, gy1) - max(sy0, gy0) > -2.0 and gx0 >= sx0 - 1.0:
            sib_max_x1 = min(sib_max_x1, gx0 - 6.0)

    max_shift = sib_max_x1 - (sx0 + sib_need_w)
    if max_shift <= 6.0:
        return False

    gap = max(10.0, min(16.0, sx0 - bx1))
    flex_w = (sx0 + max_shift - gap) - bx0
    if flex_w <= box_w + 4.0:
        return False

    for fs_mult in (1.0, 0.94, 0.88, 0.82):
        cur_fs = max(orig_fs * fs_mult, min(6.0, orig_fs))
        lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, cur_fs, 0.0, flex_w, allow_word_break=False)
        if len(lines) == 1 and max_lw <= flex_w * 1.01:
            new_w = max(box_w, max_lw + 2.0)
            new_sx0 = round(max(sx0, bx0 + new_w + gap), 2)
            sib.layout_bbox[0] = new_sx0
            sib.layout_bbox[2] = round(max(sx1 + (new_sx0 - sx0), new_sx0 + sib_need_w), 2)
            _commit_typeset(blk, cur_fs, orig_lh, 0.0, lines, tok_lines, max_lw, box_w, new_w, box_h_raw)
            return True
    return False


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
    avail_w = _horizontal_clearance(page, blk)
    box_h = box_h_raw
    if blk.table_cell_ref is not None:
        # A table cell may use its full row height: the source text often occupies one short
        # line of a taller row, and a translation that needs two lines should spend that
        # space instead of shrinking the glyphs.
        box_h = max(box_h_raw, clearance_h)
    elif box_h_raw < orig_fs * 1.18:
        box_h = min(max(box_h_raw, orig_fs * 1.25), max(box_h_raw, clearance_h))
    bottom_gap = _min_bottom_gap(page, blk, orig_fs)
    min_gap = max(6.0, orig_fs * 0.42)
    is_inline_row_label = (box_h_raw < orig_fs * 1.8) and _has_right_row_sibling(page, blk)
    can_borrow = (
        blk.table_cell_ref is None
        and not blk.user_edited
        and blk.style.bg_color_rgb is None
        and not is_inline_row_label
    )
    borrow_cap = max(box_h_raw, clearance_h - bottom_gap)
    borrow_h = max(box_h, borrow_cap) if can_borrow else box_h
    eff_w = avail_w if avail_w > box_w + 2.0 else box_w
    allow_break = max(borrow_h, clearance_h) >= orig_fs * 1.9
    # In table cells, avoid mid-word breaks (e.g. "Gr / ade") until size/Tz compression is tried.
    early_break = False if blk.table_cell_ref is not None else allow_break

    if blk.user_edited and blk.custom_font_size:
        lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, orig_fs, 0.0, box_w, allow_word_break=allow_break)
        warn = None if _fits_box(len(lines), max_lw, orig_fs, orig_lh, box_w, box_h) else WARN_OVERFLOW
        _commit_typeset(blk, orig_fs, orig_lh, 0.0, lines, tok_lines, max_lw, box_w, box_w, box_h_raw, warn=warn)
        return

    stage0_lhs = _script_leading_candidates(expanded_plain or text, orig_lh)

    # Stage 0: Exact original box
    lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, orig_fs, 0.0, box_w, allow_word_break=early_break)
    base_n_lines = len(lines)
    for lh in (stage0_lhs if base_n_lines >= 2 else [orig_lh]):
        if _fits_box(len(lines), max_lw, orig_fs, lh, box_w, box_h):
            _commit_typeset(blk, orig_fs, lh, 0.0, lines, tok_lines, max_lw, box_w, box_w, box_h_raw)
            return

    # Stage 1: Safe horizontal expansion at original size & leading
    if eff_w > box_w + 2.0:
        lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, orig_fs, 0.0, eff_w, allow_word_break=early_break)
        cand_lhs = stage0_lhs if len(lines) >= 2 else [orig_lh]
        for lh in cand_lhs:
            if _fits_box(len(lines), max_lw, orig_fs, lh, eff_w, box_h):
                _commit_typeset(blk, orig_fs, lh, 0.0, lines, tok_lines, max_lw, box_w, avail_w, box_h_raw)
                return

    # Stage 1b: Right-edge single-line label/role borrows open whitespace to its left
    left_avail_w = _left_horizontal_clearance(page, blk, box_w, avail_w, orig_fs)
    if left_avail_w > box_w + 8.0:
        bx1 = blk.layout_bbox[2]
        for fs_mult in (1.0, 0.92, 0.85):
            cur_fs = max(orig_fs * fs_mult, min(6.0, orig_fs))
            lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, cur_fs, 0.0, left_avail_w, allow_word_break=False)
            new_w = min(left_avail_w, max(box_w, max_lw + 2.0))
            if len(lines) == 1 and max_lw <= left_avail_w * 1.02:
                blk.layout_bbox[0] = round(bx1 - new_w, 2)
                blk.style.align = "right"
                _commit_typeset(blk, cur_fs, orig_lh, 0.0, lines, tok_lines, max_lw, new_w, new_w, box_h_raw)
                return
            if can_borrow and 1 < len(lines) < base_n_lines and max_lw <= left_avail_w * 1.02:
                orig_x0 = blk.layout_bbox[0]
                blk.layout_bbox[0] = round(bx1 - new_w, 2)
                left_clear_h = _vertical_clearance(page, blk)
                left_gap = _min_bottom_gap(page, blk, cur_fs)
                left_cap = max(box_h_raw, left_clear_h - left_gap)
                if _fits_box(len(lines), max_lw, cur_fs, orig_lh, new_w, left_cap):
                    blk.style.align = "right"
                    _commit_typeset(blk, cur_fs, orig_lh, 0.0, lines, tok_lines, max_lw, new_w, new_w, box_h_raw, max_h_cap=left_cap)
                    return
                blk.layout_bbox[0] = orig_x0

    # Stage 1c: Centered single-line standalone title borrows symmetric open space on both sides
    if (
        blk.style.align == "center"
        and blk.table_cell_ref is None
        and not blk.user_edited
        and abs(blk.rotation) <= 1e-3
        and blk.writing_mode == "horizontal"
        and box_h_raw < orig_fs * 1.9
    ):
        bx0_c, by0_c, bx1_c, by1_c = blk.layout_bbox
        cx_c = (bx0_c + bx1_c) * 0.5
        l_bound = page.width * 0.06
        r_bound = page.width * 0.94
        for other in page.blocks:
            if other is blk:
                continue
            ox0, oy0, ox1, oy1 = other.src_bbox
            if min(by1_c, oy1) - max(by0_c, oy0) > -2.0:
                if ox1 <= bx0_c + 2.0:
                    l_bound = max(l_bound, ox1 + 10.0)
                elif ox0 >= bx1_c - 2.0:
                    r_bound = min(r_bound, ox0 - 10.0)
        sym_half = min(cx_c - l_bound, r_bound - cx_c, page.width * 0.42)
        sym_w = max(box_w, sym_half * 2.0)
        if sym_w > box_w + 4.0:
            lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, orig_fs, 0.0, sym_w, allow_word_break=False)
            if len(lines) == 1 and max_lw <= sym_w * 1.02:
                new_w = min(sym_w, max(box_w, max_lw + 4.0))
                blk.layout_bbox[0] = round(cx_c - new_w * 0.5, 2)
                blk.layout_bbox[2] = round(cx_c + new_w * 0.5, 2)
                _commit_typeset(blk, orig_fs, orig_lh, 0.0, lines, tok_lines, max_lw, new_w, new_w, box_h_raw)
                return

    if is_inline_row_label:
        if _try_nudge_right_row_sibling(page, blk, spec, text, orig_fs, orig_lh, box_w, box_h_raw):
            return
        inline_floor = max(orig_fs * 0.70, min(6.0, orig_fs))
        fs = orig_fs * 0.95
        while fs >= inline_floor - 1e-4:
            cur_fs = max(fs, inline_floor)
            for ls in (0.0, -0.015):
                lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, cur_fs, ls, eff_w, allow_word_break=False)
                if len(lines) == 1 and max_lw <= eff_w * 1.02:
                    _commit_typeset(blk, cur_fs, orig_lh, ls, lines, tok_lines, max_lw, box_w, avail_w, box_h_raw)
                    return
            fs -= max(orig_fs * 0.04, 0.3)

    # Stage 2: Safe vertical whitespace borrowing + comfortable leading at orig_fs
    comfort_floor = min(orig_lh, 1.18)
    extra_lh = tuple(v for v in stage0_lhs if v <= 1.36)
    comfort_lhs = sorted(
        {round(v, 3) for v in (orig_lh, max(1.22, orig_lh - 0.10), max(1.18, orig_lh - 0.15)) if comfort_floor <= v <= orig_lh + 1e-4}
        | {round(v, 3) for v in extra_lh if v >= orig_lh - 1e-4},
        reverse=True,
    )
    for lh in comfort_lhs:
        lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, orig_fs, 0.0, eff_w, allow_word_break=early_break)
        if _fits_box(len(lines), max_lw, orig_fs, lh, eff_w, borrow_h):
            _commit_typeset(blk, orig_fs, lh, 0.0, lines, tok_lines, max_lw, box_w, avail_w, box_h_raw, max_h_cap=borrow_cap)
            return

    # Stage 3: Safe elastic vertical reflow at orig_fs with comfortable leading
    max_push = max(orig_fs * 3.5, box_h_raw * 0.75)
    if not is_inline_row_label:
        reflow_lhs = sorted({round(orig_lh, 3), round(min(orig_lh, 1.25), 3), round(min(orig_lh, 1.20), 3)}, reverse=True)
        for lh in reflow_lhs:
            lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, orig_fs, 0.0, eff_w, allow_word_break=early_break)
            extra_h = (_needed_height(len(lines), orig_fs, lh) + 1.5) - box_h_raw
            if max_lw <= eff_w * 1.02 and 0.0 < extra_h <= max_push:
                if _try_push_and_commit(page, blk, orig_fs, lh, 0.0, lines, tok_lines, max_lw, box_w, avail_w, box_h_raw, extra_h, min_gap):
                    return

    min_fs = max(orig_fs * 0.65, min(6.0, orig_fs))
    # Stage 4a: Gentle shrink (0.95 -> 0.80) with comfortable leading >= 1.18
    gentle_floor = max(orig_fs * 0.80, min_fs)
    fs = orig_fs * 0.95
    while fs >= gentle_floor - 1e-4:
        cur_fs = max(fs, gentle_floor)
        for lh, ls in ((min(orig_lh, 1.25), 0.0), (min(orig_lh, 1.20), 0.0), (min(orig_lh, 1.18), -0.01)):
            lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, cur_fs, ls, eff_w, allow_word_break=early_break)
            if _fits_box(len(lines), max_lw, cur_fs, lh, eff_w, borrow_h):
                _commit_typeset(blk, cur_fs, lh, ls, lines, tok_lines, max_lw, box_w, avail_w, box_h_raw, max_h_cap=borrow_cap)
                return
        if not is_inline_row_label and cur_fs >= orig_fs * 0.85 - 1e-4:
            lh_p = min(orig_lh, 1.20)
            lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, cur_fs, 0.0, eff_w, allow_word_break=early_break)
            extra_h = (_needed_height(len(lines), cur_fs, lh_p) + 1.5) - box_h_raw
            if max_lw <= eff_w * 1.02 and 0.0 < extra_h <= max_push * 0.8:
                if _try_push_and_commit(page, blk, cur_fs, lh_p, 0.0, lines, tok_lines, max_lw, box_w, avail_w, box_h_raw, extra_h, min_gap):
                    return
        fs -= max(orig_fs * 0.04, 0.3)

    # Stage 4b: Moderate shrink with gradual leading/tracking compression
    for lh, ls in ((1.12, -0.015), (1.05, -0.03)):
        lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, orig_fs, ls, eff_w, allow_word_break=early_break)
        if _fits_box(len(lines), max_lw, orig_fs, lh, eff_w, borrow_h):
            _commit_typeset(blk, orig_fs, lh, ls, lines, tok_lines, max_lw, box_w, avail_w, box_h_raw, max_h_cap=borrow_cap)
            return

    best_fs, best_lh, best_ls = min_fs, 1.05, -0.03
    best_lines, best_tok, best_lw = _wrap_and_measure(blk, spec, text, min_fs, -0.03, eff_w, allow_word_break=early_break)
    fs = orig_fs * 0.92
    while fs >= min_fs - 1e-4:
        cur_fs = max(fs, min_fs)
        for lh, ls in ((1.15, -0.015), (1.10, -0.02), (1.05, -0.03)):
            lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, text, cur_fs, ls, eff_w, allow_word_break=early_break)
            if _fits_box(len(lines), max_lw, cur_fs, lh, eff_w, borrow_h):
                _commit_typeset(blk, cur_fs, lh, ls, lines, tok_lines, max_lw, box_w, avail_w, box_h_raw, max_h_cap=borrow_cap)
                return
            if lh == 1.05 and ls == -0.03:
                best_fs, best_lines, best_tok, best_lw = cur_fs, lines, tok_lines, max_lw
        fs -= max(orig_fs * 0.05, 0.3)

    # Stage 4c (narrow Latin table cell, gridded or borderless): try a true condensed face
    # and mild Tz (>= 78%) before resorting to mid-word breaks (e.g. "Gr / ade") or extreme shrinking.
    is_table_cell = blk.table_cell_ref is not None or blk.block_type == "table_cell"
    use_cond = False
    if is_table_cell and detect_script(expanded_plain or text) == "latin":
        narrow_spec = resolve_font(
            blk.style.font_family,
            blk.style.is_bold,
            blk.style.is_italic,
            expanded_plain or text,
            condensed=True,
        )
        if (narrow_spec.path, narrow_spec.font_number) != (spec.path, spec.font_number):
            # Pass 1: condensed face at natural width (Tz = 100%)
            fs_c = orig_fs
            while fs_c >= min_fs - 1e-4:
                cur_fs = max(fs_c, min_fs)
                for lh, ls in ((min(orig_lh, 1.20), 0.0), (1.08, -0.015), (1.05, -0.02)):
                    lines_c, tok_c, lw_c = _wrap_and_measure(
                        blk, narrow_spec, text, cur_fs, ls, eff_w, allow_word_break=False
                    )
                    if _fits_box(len(lines_c), lw_c, cur_fs, lh, eff_w, borrow_h):
                        _commit_typeset(
                            blk, cur_fs, lh, ls, lines_c, tok_c, lw_c, box_w, avail_w, box_h_raw,
                            max_h_cap=borrow_cap, use_condensed=True, horiz_scale=100.0,
                        )
                        return
                fs_c -= max(orig_fs * 0.05, 0.3)
            # Pass 2: condensed face with mild Tz (>= 78%)
            mild_w = eff_w / 0.78
            fs_c = orig_fs
            while fs_c >= min_fs - 1e-4:
                cur_fs = max(fs_c, min_fs)
                for lh, ls in ((min(orig_lh, 1.18), 0.0), (1.05, -0.02)):
                    lines_c, tok_c, lw_c = _wrap_and_measure(
                        blk, narrow_spec, text, cur_fs, ls, mild_w, allow_word_break=False
                    )
                    if _fits_box(len(lines_c), lw_c, cur_fs, lh, mild_w, borrow_h):
                        hz = round(max(78.0, min(100.0, (eff_w / max(lw_c, 1e-3)) * 98.0)), 1) if lw_c > eff_w * 1.005 else 100.0
                        _commit_typeset(
                            blk, cur_fs, lh, ls, lines_c, tok_c, lw_c, box_w, avail_w, box_h_raw,
                            max_h_cap=borrow_cap, use_condensed=True, horiz_scale=hz,
                        )
                        return
                    if lh == 1.05 and ls == -0.02:
                        best_fs, best_lh, best_ls = cur_fs, lh, ls
                        best_lines, best_tok, best_lw = lines_c, tok_c, lw_c
                fs_c -= max(orig_fs * 0.05, 0.3)
            spec = narrow_spec
            use_cond = True
        elif _fits_box(len(best_lines), best_lw, best_fs, best_lh, eff_w / 0.78, borrow_h):
            hz = round(max(78.0, min(100.0, (eff_w / max(best_lw, 1e-3)) * 98.0)), 1) if best_lw > eff_w * 1.005 else 100.0
            _commit_typeset(
                blk, best_fs, best_lh, best_ls, best_lines, best_tok, best_lw, box_w, avail_w, box_h_raw,
                max_h_cap=borrow_cap, use_condensed=False, horiz_scale=hz,
            )
            return

    # Stage 5 (Tier 4): optional LLM shortening when still overflowing > 10%
    fit_h = max(box_h, borrow_h)
    needed_h = _needed_height(len(best_lines), best_fs, best_lh)
    if shorten_cb is not None and not blk.user_edited and needed_h > fit_h * 1.10:
        cap_ratio = max(0.3, min(0.9, (fit_h / max(needed_h, 1.0)) * 0.9))
        max_chars = max(8, int(len(text) * cap_ratio))
        shortened = shorten_cb(blk, max_chars)
        if shortened and shortened != text:
            blk.dst_text = shortened
            lines, tok_lines, max_lw = _wrap_and_measure(blk, spec, shortened, best_fs, best_ls, eff_w, allow_word_break=allow_break)
            if _fits_box(len(lines), max_lw, best_fs, best_lh, eff_w, fit_h):
                _commit_typeset(blk, best_fs, best_lh, best_ls, lines, tok_lines, max_lw, box_w, avail_w, box_h_raw, max_h_cap=borrow_cap)
                return
            best_lines, best_tok, best_lw = lines, tok_lines, max_lw

    # Stage 6: safe downward expansion or Tier 3b anti-overlap shrink
    max_exp = max(0.0, min(box_h * 0.25, clearance_h - box_h_raw))
    extra = min(max_exp, max(0.0, needed_h - box_h_raw + 1.5))
    if (
        extra > 0
        and _can_expand_downward(page, blk, extra)
        and _fits_box(len(best_lines), best_lw, best_fs, best_lh, eff_w, box_h_raw + extra)
    ):
        blk.layout_bbox[3] = round(blk.layout_bbox[3] + extra, 2)
        warn = None
    else:
        avail_clear = max(box_h_raw, clearance_h)
        # The anti-overlap fallback must not undercut the readability floor `min_fs` that
        # every earlier stage respects. It used to hard-code 4.0pt, so a cell that no stage
        # could fit ended up at 4.0-5.0pt while its neighbours stayed at 10pt.
        # Exception (D11): if a table cell still exceeds Pass 9's 70% Tz width capacity,
        # step down to 4.5pt so text never punches through adjacent table columns.
        tz_cap_w = eff_w * 1.38 if is_table_cell else eff_w
        hard_floor = max(4.5, min(min_fs, orig_fs * 0.45)) if (is_table_cell and best_lw > tz_cap_w) else max(min_fs, 4.0)
        needs_w_fit = is_table_cell and best_lw > tz_cap_w
        if (not _fits_box(len(best_lines), best_lw, best_fs, best_lh, eff_w, avail_clear) or needs_w_fit) and best_fs > hard_floor:
            cur_fs = max(hard_floor, best_fs - max(best_fs * 0.08, 0.3))
            while cur_fs >= hard_floor - 1e-4:
                t_fs = max(hard_floor, cur_fs)
                lines_e, tok_e, lw_e = _wrap_and_measure(blk, spec, text, t_fs, -0.035, eff_w, allow_word_break=allow_break)
                best_fs, best_lh, best_ls, best_lines, best_tok, best_lw = t_fs, 1.02, -0.035, lines_e, tok_e, lw_e
                if (_fits_box(len(lines_e), lw_e, t_fs, 1.02, eff_w, avail_clear) and lw_e <= tz_cap_w) or t_fs <= hard_floor + 1e-4:
                    break
                cur_fs -= max(orig_fs * 0.06, 0.35)
        warn = WARN_OVERFLOW
        if WARN_OVERFLOW not in blk.warnings:
            blk.warnings.append(WARN_OVERFLOW)

    final_hz = 100.0
    if is_table_cell and best_lw > eff_w * 1.005 and eff_w > 0:
        final_hz = round(max(55.0, min(100.0, (eff_w / best_lw) * 98.0)), 1)
    _commit_typeset(
        blk, best_fs, best_lh, best_ls, best_lines, best_tok, best_lw, box_w, avail_w, box_h_raw,
        warn=warn, use_condensed=use_cond, horiz_scale=final_hz,
    )


def typeset_page(
    page: PageIR,
    shorten_cb: Optional[Callable[[BlockIR, int], Optional[str]]] = None,
) -> None:
    if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
        return
    # Capture the intent box before any auto-fit expansion; the global scale solver measures
    # feasibility against it (see docs/TYPE_SCALE_SOLVER.md §2.1).
    for blk in page.blocks:
        if blk.intent_bbox is None and len(blk.layout_bbox) >= 4:
            blk.intent_bbox = [float(v) for v in blk.layout_bbox[:4]]
    unlocked_by_y = sorted(
        (b for b in page.blocks if not b.locked and not getattr(b, "erased", False)),
        key=lambda b: (b.layout_bbox[1], b.layout_bbox[0]),
    )
    ordered_blocks: list[BlockIR] = []
    idx_u = 0
    while idx_u < len(unlocked_by_y):
        row_y = unlocked_by_y[idx_u].layout_bbox[1]
        row_slice = [unlocked_by_y[idx_u]]
        idx_u += 1
        while idx_u < len(unlocked_by_y) and abs(unlocked_by_y[idx_u].layout_bbox[1] - row_y) <= 3.5:
            row_slice.append(unlocked_by_y[idx_u])
            idx_u += 1
        row_slice.sort(key=lambda b: b.layout_bbox[0])
        ordered_blocks.extend(row_slice)
    for blk in ordered_blocks:
        # G7: unlocked vertical columns get the dedicated column/rotation branch.
        if blk.writing_mode == "vertical":
            _fit_vertical_block(page, blk)
            continue
        if abs(abs(blk.rotation or 0.0) - 90.0) <= 1.0:
            _fit_rotated_90_block(blk)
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
        if not blk.locked and not getattr(blk, "erased", False) and blk.table_cell_ref in cell_row_map and blk.typeset_result is not None:
            key = cell_row_map[blk.table_cell_ref]
            if key[0] in sync_grids:
                row_blocks.setdefault(key, []).append(blk)

    for blks in row_blocks.values():
        per_cell: dict[str, list[BlockIR]] = {}
        for b in blks:
            per_cell.setdefault(b.table_cell_ref or "", []).append(b)
        # A cell's paragraphs move together: give every paragraph in one cell the tightest
        # size that cell needs, so a numbered list (eight note lines in a merged cell) is
        # evenly set instead of mixing 6.9pt and 9pt down the list.
        cell_fs: dict[str, float] = {}
        hetero_cells: set[str] = set()
        for cid, group in per_cell.items():
            if len(group) >= 2:
                orig_sizes = [max(b.style.font_size, 4.0) for b in group]
                if max(orig_sizes) / min(orig_sizes) > 1.45:
                    hetero_cells.add(cid)
                    continue
            sizes = [b.typeset_result.fitted_font_size for b in group if b.typeset_result]
            if sizes:
                cell_fs[cid] = min(sizes)
        if not cell_fs:
            continue
        # Side-by-side cells sync to their *median*, not their minimum: taking the minimum
        # let one pathological cell drag the whole row down (a 27pt "Serial Number" header
        # shrank its entire row to 4.96pt while the next row stayed at 10pt, so one table
        # showed six different sizes down its length).
        # A table row is only as readable as its tightest cell: a cell whose translation
        # needs two lines in a one-line row must pull the row down, or its text spills into
        # the row below. (`_collapse_thin_gaps` removed the 3.8pt phantom columns that used
        # to make this rule shrink whole rows to 4.96pt, so the minimum is safe again.)
        single_cell_sizes = [fs for cid, fs in cell_fs.items() if len(per_cell[cid]) == 1]
        row_fs = statistics.median(single_cell_sizes) if single_cell_sizes else None
        if row_fs is not None:
            # Never sync below the readability floor the single-block fitter already
            # respects (`min_fs` in _fit_single_block); below this a cell is better left
            # overflowing than unreadable.
            orig_fs = statistics.median([max(b.style.font_size, 4.0) for b in blks])
            row_fs = max(row_fs, max(orig_fs * 0.65, min(6.0, orig_fs)))
        for cid, group in per_cell.items():
            if cid in hetero_cells:
                continue
            # A multi-paragraph cell keeps its own (tighter) target; raising it to the row
            # median would re-wrap its paragraphs into overflow.
            target = cell_fs[cid] if len(group) > 1 or row_fs is None else row_fs
            for b in group:
                if not b.typeset_result or abs(b.typeset_result.fitted_font_size - target) <= 0.05:
                    continue
                if b.user_edited and b.custom_font_size:
                    continue
                txt = b.dst_text if b.dst_text is not None else b.src_text
                plain = "".join(v for k, v in expand_display_tokens(b, txt) if k == "text")
                use_c = bool(b.typeset_result.use_condensed)
                spec = resolve_font(b.style.font_family, b.style.is_bold, b.style.is_italic, plain or txt, condensed=use_c)
                bw = max(b.layout_bbox[2] - b.layout_bbox[0], 10.0)
                ls = b.typeset_result.letter_spacing
                lines, tok_lines, max_lw = _wrap_and_measure(b, spec, txt, target, ls, bw, allow_word_break=False)
                box_h = max(b.layout_bbox[3] - b.layout_bbox[1], 4.0)
                needed_h = _needed_height(len(lines), target, max(b.style.line_height, 1.05))
                w_cap = bw * (1.0 / 0.78 if use_c else 1.02)
                if (needed_h > box_h * 1.05 or max_lw > w_cap) and b.typeset_result.fitted_font_size < target:
                    # Raising this cell to the row size would push its text into the row
                    # below. Evenness is worth a lot, but never at the cost of overlapping
                    # rows, so this cell keeps the smaller size it actually fitted at.
                    if WARN_OVERFLOW not in b.warnings:
                        b.warnings.append(WARN_OVERFLOW)
                    continue
                b.typeset_result.fitted_font_size = round(target, 2)
                b.typeset_result.lines = lines
                b.typeset_result.line_tokens = tok_lines
                b.typeset_result.horiz_scale = (
                    round(max(55.0, min(100.0, (bw / max_lw) * 98.0)), 1) if max_lw > bw * 1.005 else 100.0
                )
                # A cell that no longer fits at the row size is reported, not silently
                # absorbed: the QA gate counts these and a reviewer can widen the column.
                if needed_h > box_h * 1.05:
                    if WARN_OVERFLOW not in b.warnings:
                        b.warnings.append(WARN_OVERFLOW)
                else:
                    b.warnings = [w for w in b.warnings if w != WARN_OVERFLOW]

    _compact_vertical_flow(page)


def _has_vertical_barrier(
    page: PageIR,
    exclude_ids: set[str],
    x0: float,
    y0: float,
    x1: float,
    y1: float,
) -> bool:
    for o in page.blocks:
        if o.id in exclude_ids:
            continue
        ox0, oy0, ox1, oy1 = o.layout_bbox
        if min(x1, ox1) - max(x0, ox0) > 1.5 and min(y1, oy1) - max(y0, oy0) > 0.0:
            return True
    for grid in page.table_grids:
        gx0, gy0, gx1, gy1 = grid.bbox
        if min(x1, gx1) - max(x0, gx0) > 1.5 and min(y1, gy1) - max(y0, gy0) > 0.0:
            return True
    for ib in _non_bg_images(page):
        ix0, iy0, ix1, iy1 = ib
        if min(x1, ix1) - max(x0, ix0) > 1.5 and min(y1, iy1) - max(y0, iy0) > 0.0:
            return True
    for hd in page.h_dividers:
        if len(hd) >= 3:
            dx0, dy, dx1 = hd[0], hd[1], hd[2]
            if min(x1, dx1) - max(x0, dx0) > 4.0 and y0 <= dy <= y1:
                return True
    return False


def _compact_vertical_flow(page: PageIR) -> None:
    """Safely compact large post-translation dead voids inside continuous native_vector prose columns."""
    if page.preflight.route_channel != "native_vector":
        return
    hdr_y = page.height * 0.065
    ftr_y = page.height * 0.925

    def _is_margin_band(b: BlockIR) -> bool:
        if b.block_type in ("header", "footer"):
            return True
        bh = b.src_bbox[3] - b.src_bbox[1]
        return bh < max(b.style.font_size * 1.9, 16.0) and (b.src_bbox[1] < hdr_y or b.src_bbox[3] > ftr_y)

    row_aligned_ids: set[str] = set()
    for i, a in enumerate(page.blocks):
        if (a.src_bbox[3] - a.src_bbox[1]) >= max(a.style.font_size * 2.2, 18.0):
            continue
        for j, b in enumerate(page.blocks):
            if i == j:
                continue
            if abs(a.src_bbox[1] - b.src_bbox[1]) <= 3.5 and max(a.src_bbox[0], b.src_bbox[0]) > min(a.src_bbox[2], b.src_bbox[2]) - 1.0:
                row_aligned_ids.add(a.id)
                # Keep multi-line paragraphs beside a hanging single-line text bullet/number anchored with it.
                if a.src_bbox[2] <= b.src_bbox[0] + 2.0 and (b.src_bbox[0] - a.src_bbox[2]) <= 36.0:
                    row_aligned_ids.add(b.id)
                    continue
                break

    movable = [
        b
        for b in page.blocks
        if not b.locked
        and not b.user_edited
        and b.table_cell_ref is None
        and b.style.bg_color_rgb is None
        and b.source_layer == "vector_text"
        and b.writing_mode == "horizontal"
        and b.block_type in ("paragraph", "title", "list_item")
        and b.typeset_result is not None
        and len(b.typeset_result.lines) >= 1
        and not _is_margin_band(b)
        and b.id not in row_aligned_ids
        and not _has_fixed_left_marker(page, b)
    ]
    if len(movable) < 2:
        return
    movable.sort(key=lambda b: (b.layout_bbox[1], b.layout_bbox[0]))

    for idx, curr in enumerate(movable):
        cw = max(curr.layout_bbox[2] - curr.layout_bbox[0], 1.0)
        best_prev: Optional[BlockIR] = None
        for p in movable[:idx]:
            if p.layout_bbox[1] >= curr.layout_bbox[1] - 0.5:
                continue
            pw = max(p.layout_bbox[2] - p.layout_bbox[0], 1.0)
            ov_x = min(p.layout_bbox[2], curr.layout_bbox[2]) - max(p.layout_bbox[0], curr.layout_bbox[0])
            if ov_x < 0.45 * min(pw, cw):
                continue
            if best_prev is None or (p.layout_bbox[3], p.layout_bbox[1]) > (best_prev.layout_bbox[3], best_prev.layout_bbox[1]):
                best_prev = p
        if best_prev is None or best_prev.typeset_result is None or curr.typeset_result is None:
            continue

        psrc_w = max(best_prev.src_bbox[2] - best_prev.src_bbox[0], 1.0)
        csrc_w = max(curr.src_bbox[2] - curr.src_bbox[0], 1.0)
        p_short = (best_prev.src_bbox[3] - best_prev.src_bbox[1]) < best_prev.style.font_size * 1.8
        c_short = (curr.src_bbox[3] - curr.src_bbox[1]) < curr.style.font_size * 1.8
        if max(psrc_w, csrc_w) > min(psrc_w, csrc_w) * 2.4 and not (p_short or c_short):
            continue

        sx0 = min(best_prev.src_bbox[0], curr.src_bbox[0])
        sx1 = max(best_prev.src_bbox[2], curr.src_bbox[2])
        if _has_vertical_barrier(page, {best_prev.id, curr.id}, sx0, best_prev.src_bbox[3] - 1.0, sx1, curr.src_bbox[1] + 1.0):
            continue

        ptr, ctr = best_prev.typeset_result, curr.typeset_result
        prev_used_h = _needed_height(len(ptr.lines), ptr.fitted_font_size, ptr.fitted_line_height)
        prev_visual_bottom = best_prev.layout_bbox[1] + prev_used_h + 1.5
        orig_gap = max(0.0, curr.src_bbox[1] - best_prev.src_bbox[3])
        is_heading_lead = len(ptr.lines) == 1 and orig_gap <= best_prev.style.font_size * 0.9
        target_gap = max(orig_gap, ptr.fitted_font_size * 0.45 if is_heading_lead else ctr.fitted_font_size * 0.85)
        actual_gap = curr.layout_bbox[1] - prev_visual_bottom
        if actual_gap <= target_gap + 5.0:
            continue

        shift = round(actual_gap - target_gap, 2)
        new_y0 = max(round(curr.layout_bbox[1] - shift, 2), round(prev_visual_bottom + target_gap, 2))
        actual_shift = round(curr.layout_bbox[1] - new_y0, 2)
        if actual_shift <= 5.0:
            continue
        new_y1 = round(curr.layout_bbox[3] - actual_shift, 2)
        if _has_vertical_barrier(page, {best_prev.id, curr.id}, curr.layout_bbox[0], new_y0 - 1.0, curr.layout_bbox[2], max(new_y1 + 1.0, curr.layout_bbox[1])):
            continue

        best_prev.layout_bbox[3] = round(min(best_prev.layout_bbox[3], max(prev_visual_bottom, new_y0 - 2.0)), 2)
        curr.layout_bbox[1] = new_y0
        curr.layout_bbox[3] = new_y1


def typeset_page_with_layout(page: PageIR) -> None:
    """Run the per-block fitter, then the optional page-scope scale normalizer.

    The live preview and the incremental edit paths use this so the canvas matches the
    exported PDF whenever `FIDELPDF_LAYOUT_ENGINE=global`.
    """
    from fidelpdf.config import LayoutConfig

    typeset_page(page)
    cfg = LayoutConfig.from_env()
    if cfg.engine == "global" and cfg.font_scale_sync != "off":
        from fidelpdf.layout.engine import normalize_page

        normalize_page(page, cfg)


def run_pass7_typeset(
    ir: IRDocument,
    shorten_cb: Optional[Callable[[BlockIR, int], Optional[str]]] = None,
    engine: Optional[str] = None,
) -> IRDocument:
    """Run Pass 7 AdaptiveTypesetter across all pages, then the global scale solver."""
    from fidelpdf.config import LayoutConfig

    cfg = LayoutConfig.from_env()
    for page in ir.pages:
        typeset_page(page, shorten_cb=shorten_cb)
    if (engine or cfg.engine).lower() == "global" and cfg.font_scale_sync != "off":
        from fidelpdf.layout.engine import normalize_document

        normalize_document(ir, cfg)
    return ir
