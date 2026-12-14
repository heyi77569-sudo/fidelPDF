"""Pass 4: ElementGuard (Display/Inline math split, garbled font lock, {{KEEP_n}} masking)."""

from __future__ import annotations

import re
import statistics
from typing import Iterable, Optional

from fidelpdf.errors import WARN_FONT_GARBLED_LOCKED
from fidelpdf.ir.schema import (
    BlockIR,
    CharMap,
    PageIR,
    ProtectedToken,
    StreamOpRef,
    TJSliceItem,
)

_MATH_FONT_RE = re.compile(r"CMMI|CMSY|CMEX|MSAM|MSBM|Asana-Math", re.I)

_GUARD_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("url", re.compile(r"https?://[^\s\)\]>]+", re.I)),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("cert", re.compile(r"\b(?:CE|FCC|RoHS|UL|ISO\s?\d{4,5}(?:-\d+)?|IEC\s?\d{4,5}|IP\d{2}[A-Z]?)\b")),
    (
        "measurement",
        re.compile(
            r"(?<![A-Za-z0-9])[±+\-]?\d+(?:[.,]\d+)?\s*(?:°[CF]|℃|℉|mm|cm|km|µm|um|nm|kg|mg|mAh|kWh|MHz|GHz|Hz|kV|mV|V|mA|A|kW|mW|W|Pa|kPa|MPa|dB|ppm|%)(?![A-Za-z])"
        ),
    ),
    ("currency", re.compile(r"(?:[$€£¥]\s?\d[\d,]*(?:\.\d+)?|\b(?:USD|EUR|GBP|RMB|CNY)\s?\d[\d,]*(?:\.\d+)?)(?!\s*[万亿兆])")),
    ("model", re.compile(r"\b[A-Z]{1,6}[-_]?[0-9]{2,}[A-Z0-9\-_]*\b|\b[A-Z]{2,}[0-9]+[A-Z0-9]*\b")),
]


def _is_math_char(ch: CharMap) -> bool:
    if _MATH_FONT_RE.search(ch.font_name or ""):
        return True
    if not ch.char:
        return False
    cp = ord(ch.char)
    return (
        (0x2200 <= cp <= 0x22FF)
        or (0x27C0 <= cp <= 0x27EF)
        or (0x2A00 <= cp <= 0x2AFF)
        or (0x1D400 <= cp <= 0x1D7FF)
    )


def _strip_subset(name: str) -> str:
    n = name.lstrip("/")
    return n.split("+", 1)[1] if "+" in n and len(n.split("+", 1)[0]) == 6 else n


def _is_display_math(blk: BlockIR, blk_chars: list[CharMap]) -> bool:
    txt = blk.raw_src_text.strip()
    if not txt:
        return False
    non_ws = [c for c in blk_chars if not c.char.isspace()]
    if not non_ws:
        return False
    math_cnt = sum(1 for c in non_ws if _is_math_char(c))
    alpha_words = [w for w in re.findall(r"[A-Za-z]{4,}", txt)]
    cjk_chars = sum(1 for ch in txt if "\u4e00" <= ch <= "\u9fff")
    if math_cnt / len(non_ws) >= 0.45 and len(alpha_words) <= 1 and cjk_chars == 0:
        return True
    return False


def _chars_to_refs(chars: list[CharMap]) -> list[StreamOpRef]:
    by_op: dict[tuple[str, int], list[TJSliceItem]] = {}
    for ch in chars:
        if ch.op_index < 0 or ch.is_ligature_extra:
            continue
        by_op.setdefault((ch.stream_id, ch.op_index), []).append(
            TJSliceItem(
                elem_index=ch.elem_index,
                code_index=ch.code_index,
                bytes_per_char=ch.bytes_per_char,
                code=ch.code,
                width_raw=ch.width_raw,
                em_scale=ch.em_scale,
            )
        )
    return [StreamOpRef(stream_id=sid, op_indices=[op], tj_slice=items) for (sid, op), items in by_op.items()]


def _block_chars_from_page(blk: BlockIR, page_chars: list[CharMap]) -> list[CharMap]:
    x0, y0, x1, y1 = blk.src_bbox
    out: list[CharMap] = []
    for ch in page_chars:
        cx = (ch.src_bbox[0] + ch.src_bbox[2]) * 0.5
        cy = (ch.src_bbox[1] + ch.src_bbox[3]) * 0.5
        if (x0 - 2.0) <= cx <= (x1 + 2.0) and (y0 - 2.0) <= cy <= (y1 + 2.0):
            out.append(ch)
    return out


def _char_positions(chars: list[CharMap], text: str) -> dict[int, tuple[int, int]]:
    """Map each char to its [start, end) offset inside `text` (which Pass 3 built from them).

    Chars are in reading order, so a forward `find` is exact. A char that cannot be found
    forward is *skipped*: falling back to `find` from 0 would silently bind it to an earlier
    identical character and corrupt the whole replacement.
    """
    pos_of: dict[int, tuple[int, int]] = {}
    pos = 0
    for ch in chars:
        idx = text.find(ch.char, pos)
        if idx < 0:
            continue
        pos_of[id(ch)] = (idx, idx + len(ch.char))
        pos = idx + len(ch.char)
    return pos_of


def _superscript_runs(chars: list[CharMap]) -> list[tuple[list[CharMap], float, float]]:
    """Find superscript/footnote runs **relative to their own text line**.

    Clustering by baseline first is what makes multi-line paragraphs safe: the old
    block-wide median baseline flagged the entire upper half of any paragraph as
    superscript. Each run's rise is measured from its line baseline and clamped to a
    plausible 0.15..0.70 em so a mis-detection can never fly off the page.
    """
    non_ws = [c for c in chars if not c.char.isspace()]
    if len(non_ws) < 3:
        return []
    fs_med = statistics.median(c.font_size for c in non_ws)
    if fs_med <= 0:
        return []
    tol = max(fs_med * 0.55, 2.5)
    lines: list[list[CharMap]] = []
    for ch in sorted(non_ws, key=lambda c: c.baseline_y):
        # Anchor on the first char of the line, never the previous char: chaining against
        # the previous baseline drifts in tight leading and can merge two lines.
        if lines and abs(ch.baseline_y - lines[-1][0].baseline_y) <= tol:
            lines[-1].append(ch)
        else:
            lines.append([ch])

    sup_ids: set[int] = set()
    metrics: dict[int, tuple[float, float]] = {}
    for line in lines:
        max_fs = max(c.font_size for c in line)
        main = [c for c in line if c.font_size >= max_fs * 0.90]
        if not main:
            continue
        line_fs = statistics.median(c.font_size for c in main)
        line_by = statistics.median(c.baseline_y for c in main)
        if line_fs <= 0:
            continue
        for ch in line:
            rise = (line_by - ch.baseline_y) / line_fs
            if ch.font_size <= line_fs * 0.88 and 0.15 <= rise <= 0.70:
                sup_ids.add(id(ch))
                metrics[id(ch)] = (round(ch.font_size / line_fs, 3), round(rise, 3))

    runs: list[list[CharMap]] = []
    cur: list[CharMap] = []
    for ch in chars:
        if id(ch) in sup_ids:
            cur.append(ch)
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)

    out: list[tuple[list[CharMap], float, float]] = []
    for run in runs:
        run_txt = "".join(c.char for c in run)
        if not run_txt.strip() or len(run_txt) > 24:
            continue
        size_ratio = statistics.median(metrics[id(c)][0] for c in run)
        rise_ratio = statistics.median(metrics[id(c)][1] for c in run)
        out.append((run, round(size_ratio, 3), round(rise_ratio, 3)))
    return out


def apply_pass4_guard(
    page_ir: PageIR,
    page_chars: list[CharMap],
    custom_patterns: Optional[list[str]] = None,
) -> None:
    """Apply Display/Inline math split, suspect font locking, and {{KEEP_n}} masking."""
    suspect_names = {_strip_subset(sf.base_font) for sf in page_ir.preflight.metrics.suspect_fonts}
    extra_rules = [(f"custom", re.compile(p)) for p in (custom_patterns or [])]
    all_rules = _GUARD_RULES + extra_rules

    for blk in page_ir.blocks:
        if blk.base_locked:
            continue
        bchars = _block_chars_from_page(blk, page_chars)
        non_ws = [c for c in bchars if not c.char.isspace()]
        if non_ws and suspect_names:
            bad_cnt = sum(1 for c in non_ws if _strip_subset(c.font_name) in suspect_names)
            if bad_cnt / len(non_ws) >= 0.35:
                blk.base_locked = True
                blk.locked = True
                if WARN_FONT_GARBLED_LOCKED not in blk.warnings:
                    blk.warnings.append(WARN_FONT_GARBLED_LOCKED)
                continue

        if _is_display_math(blk, bchars):
            blk.block_type = "display_math"
            blk.base_locked = True
            blk.locked = True
            continue

        raw_stripped = blk.raw_src_text.strip()
        if blk.table_cell_ref is None and raw_stripped and (
            re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?%?", raw_stripped)
            or (len(raw_stripped) == 1 and not ("\u4e00" <= raw_stripped <= "\u9fff"))
        ):
            blk.base_locked = True
            blk.locked = True
            continue

        # 1) Superscript / footnote markers first: preserve the run verbatim as a token so
        #    the model cannot move or translate it, and Pass 9 can raise it (Ts-equivalent).
        tokens: dict[str, ProtectedToken] = {}
        keep_idx = 0
        text = blk.raw_src_text
        sup_runs = _superscript_runs(bchars)
        if sup_runs and text:
            pos_of = _char_positions(bchars, text)
            for run, size_ratio, rise_ratio in reversed(sup_runs):
                first = pos_of.get(id(run[0]))
                last = pos_of.get(id(run[-1]))
                if not first or not last:
                    continue
                start, end = first[0], last[1]
                if start < 0 or end <= start:
                    continue
                run_txt = "".join(c.char for c in run)
                key = f"{{{{KEEP_{keep_idx}}}}}"
                tokens[key] = ProtectedToken(
                    text=run_txt,
                    kind="superscript",
                    size_ratio=size_ratio,
                    rise_ratio=rise_ratio,
                )
                text = text[:start] + key + text[end:]
                keep_idx += 1

        # 2) Inline math extraction (runs of >=1 math-font or math-op chars inside prose)

        math_runs: list[list[CharMap]] = []
        cur_run: list[CharMap] = []
        for c in bchars:
            if _is_math_char(c) and c.op_index >= 0:
                cur_run.append(c)
            else:
                if cur_run:
                    math_runs.append(cur_run)
                    cur_run = []
        if cur_run:
            math_runs.append(cur_run)

        for run in math_runs:
            run_txt = "".join(c.char for c in run).strip()
            if not run_txt or run_txt not in text or re.fullmatch(r"[A-Za-z]{2,}", run_txt):
                continue
            key = f"{{{{KEEP_{keep_idx}}}}}"
            keep_idx += 1
            rx0 = min(c.src_bbox[0] for c in run)
            ry0 = min(c.src_bbox[1] for c in run)
            rx1 = max(c.src_bbox[2] for c in run)
            ry1 = max(c.src_bbox[3] for c in run)
            tokens[key] = ProtectedToken(
                text=run_txt,
                kind="inline_formula",
                xobj_id=f"/Fm_{blk.id}_keep{keep_idx - 1}",
                bbox_size=[round(max(rx1 - rx0, 4.0), 2), round(max(ry1 - ry0, 6.0), 2)],
                baseline_offset=0.0,
                src_op_refs=_chars_to_refs(run),
            )
            text = text.replace(run_txt, key, 1)

        # 3) Regex hard-element masking (avoid re-matching already inserted {{KEEP_n}} placeholders)
        for kind, pat in all_rules:
            parts: list[str] = []
            pos = 0
            for m in re.finditer(r"\{\{KEEP_\d+\}\}", text):
                seg = text[pos : m.start()]
                def _repl(rm: re.Match[str]) -> str:
                    nonlocal keep_idx
                    val = rm.group(0)
                    k = f"{{{{KEEP_{keep_idx}}}}}"
                    keep_idx += 1
                    tokens[k] = ProtectedToken(text=val, kind=kind)  # type: ignore[arg-type]
                    return k
                parts.append(pat.sub(_repl, seg))
                parts.append(m.group(0))
                pos = m.end()
            tail = text[pos:]
            def _repl_tail(rm: re.Match[str]) -> str:
                nonlocal keep_idx
                val = rm.group(0)
                k = f"{{{{KEEP_{keep_idx}}}}}"
                keep_idx += 1
                tokens[k] = ProtectedToken(text=val, kind=kind)  # type: ignore[arg-type]
                return k
            parts.append(pat.sub(_repl_tail, tail))
            text = "".join(parts)

        blk.src_text = text
        blk.protected_tokens = tokens
