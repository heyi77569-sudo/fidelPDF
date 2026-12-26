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


def _sort_chars_reading_order(chars: list[CharMap]) -> list[CharMap]:
    """Cluster main-sized chars into lines first, attach smaller sup/sub chars, and sort L->R."""
    non_ws = [c for c in chars if not c.char.isspace()]
    if len(non_ws) < 2:
        return list(chars)
    max_fs = max(c.font_size for c in non_ws)
    main_chars = [c for c in chars if c.font_size >= max_fs * 0.72] or list(chars)
    small_chars = [c for c in chars if c.font_size < max_fs * 0.72] if main_chars is not chars else []
    main_nws = [c for c in main_chars if not c.char.isspace()] or main_chars
    fs_med = statistics.median(c.font_size for c in main_nws)
    tol = max(fs_med * 0.55, 2.5)
    lines: list[list[CharMap]] = []
    for ch in sorted(main_chars, key=lambda c: (c.baseline_y, c.src_bbox[0])):
        if lines:
            l_by = statistics.median(c.baseline_y for c in lines[-1])
            if abs(ch.baseline_y - l_by) <= tol:
                lines[-1].append(ch)
                continue
        lines.append([ch])
    line_bys = [statistics.median(c.baseline_y for c in ln) for ln in lines]
    attach_tol = max(fs_med * 0.65, 4.5)
    for ch in small_chars:
        best_idx = -1
        best_score = 1e9
        for li, l_by in enumerate(line_bys):
            diff = l_by - ch.baseline_y
            dist = abs(diff)
            if dist <= attach_tol:
                # Prefer the baseline below for raised superscripts.
                score = dist if 0.0 <= diff <= fs_med * 0.65 else dist + 1.5
                if score < best_score:
                    best_score = score
                    best_idx = li
        if best_idx >= 0:
            lines[best_idx].append(ch)
        else:
            lines.append([ch])
            line_bys.append(ch.baseline_y)
    ordered_pairs = sorted(zip(line_bys, lines), key=lambda p: p[0])
    out: list[CharMap] = []
    for _by, ln in ordered_pairs:
        ln.sort(key=lambda c: c.src_bbox[0])
        out.extend(ln)
    return out


def _block_chars_from_page(blk: BlockIR, page_chars: list[CharMap]) -> list[CharMap]:
    x0, y0, x1, y1 = blk.src_bbox
    out: list[CharMap] = []
    for ch in page_chars:
        cx = (ch.src_bbox[0] + ch.src_bbox[2]) * 0.5
        cy = (ch.src_bbox[1] + ch.src_bbox[3]) * 0.5
        if (x0 - 2.0) <= cx <= (x1 + 2.0) and (y0 - 2.0) <= cy <= (y1 + 2.0):
            out.append(ch)
    return _sort_chars_reading_order(out)


def _char_positions(chars: list[CharMap], text: str) -> dict[int, tuple[int, int]]:
    """Map each char to its [start, end) offset inside `text` (which Pass 3 built from them).

    Chars are in reading order, so a forward `find` is exact. A char that cannot be found
    forward is *skipped*: falling back to `find` from 0 would silently bind it to an earlier
    identical character and corrupt the whole replacement.
    """
    pos_of: dict[int, tuple[int, int]] = {}
    pos = 0
    for ch in chars:
        if not ch.char or ch.char.isspace():
            continue
        # Bound the forward window so a single ligature/artifact glyph cannot jump past the rest of the paragraph.
        idx = text.find(ch.char, pos, pos + 24)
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
    # Standalone numeric/affiliation index blocks (e.g. "1,2,10") must never self-nest superscripts.
    if re.fullmatch(r"[\d,.\-\u2013\u2014+*;\s]+", "".join(c.char for c in non_ws)):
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
        line_sup_ids: list[int] = []
        for ch in line:
            rise = (line_by - ch.baseline_y) / line_fs
            if ch.font_size <= line_fs * 0.88 and 0.15 <= rise <= 0.70:
                line_sup_ids.append(id(ch))
                metrics[id(ch)] = (round(ch.font_size / line_fs, 3), round(rise, 3))
        # A real superscript never spans >35% of a prose line (e.g. mixed-size engineering notes).
        if len(line) >= 8 and len(line_sup_ids) / len(line) > 0.35:
            continue
        sup_ids.update(line_sup_ids)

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
        if not run_txt.strip() or len(run_txt) > 16:
            continue
        if len(run_txt) > 6 and re.fullmatch(r"[A-Za-z][A-Za-z\-., ]+", run_txt.strip()):
            continue
        size_ratio = statistics.median(metrics[id(c)][0] for c in run)
        rise_ratio = statistics.median(metrics[id(c)][1] for c in run)
        out.append((run, round(size_ratio, 3), round(rise_ratio, 3)))
    return out


def _remap_spans_on_replace(
    spans: list[dict[str, Any]],
    start: int,
    end: int,
    new_len: int,
) -> None:
    """Adjust [src_start, src_end) on each span after replacing text[start:end] with new_len chars."""
    delta = new_len - (end - start)
    if delta == 0:
        return
    for sp in spans:
        try:
            s = int(sp["src_start"])
            e = int(sp["src_end"])
        except (KeyError, TypeError, ValueError):
            continue
        if s >= end:
            s += delta
        elif s > start:
            s = start
        if e >= end:
            e += delta
        elif e > start:
            e = start + new_len
        sp["src_start"] = max(0, s)
        sp["src_end"] = max(sp["src_start"], e)


def _apply_regex_with_spans(
    text: str,
    pat: re.Pattern[str],
    kind: str,
    tokens: dict[str, ProtectedToken],
    keep_idx: int,
    spans: list[dict[str, Any]],
) -> tuple[str, int]:
    """Replace regex matches outside existing {{KEEP_n}} tokens while keeping span offsets aligned."""
    keep_ranges = [(m.start(), m.end()) for m in re.finditer(r"\{\{KEEP_\d+\}\}", text)]
    repls: list[tuple[int, int, str]] = []
    pos = 0
    for ks, ke in keep_ranges:
        for rm in pat.finditer(text, pos, ks):
            k = f"{{{{KEEP_{keep_idx}}}}}"
            keep_idx += 1
            tokens[k] = ProtectedToken(text=rm.group(0), kind=kind)  # type: ignore[arg-type]
            repls.append((rm.start(), rm.end(), k))
        pos = ke
    for rm in pat.finditer(text, pos):
        k = f"{{{{KEEP_{keep_idx}}}}}"
        keep_idx += 1
        tokens[k] = ProtectedToken(text=rm.group(0), kind=kind)  # type: ignore[arg-type]
        repls.append((rm.start(), rm.end(), k))
    if not repls:
        return text, keep_idx
    for rs, re_end, k in reversed(repls):
        text = text[:rs] + k + text[re_end:]
        if spans:
            _remap_spans_on_replace(spans, rs, re_end, len(k))
    return text, keep_idx


_LOREM_MARKERS = (
    "dolor sit amet",
    "consectetur",
    "adipiscing",
    "sed do eiusmod",
    "tempor incididunt",
    "donec consequat",
    "sollicitudin",
)


def is_typeface_specimen(text: str) -> bool:
    """True for alphabet font specimens (AaBbCcDdEe, A-Z, a-z) and classic Lorem Ipsum blocks."""
    clean = re.sub(r"\{\{KEEP_\d+\}\}", " ", text or "").strip()
    if not clean:
        return False
    low = re.sub(r"\s+", " ", clean).casefold()
    if "lorem ipsum dolor" in low or (
        "lorem ipsum" in low and any(mk in low for mk in _LOREM_MARKERS)
    ):
        return True
    # Alphabet specimens contain only ASCII letters (plus optional punctuation/digits/spaces).
    if any(ch.isalpha() and not ch.isascii() for ch in clean):
        return False
    letters = re.findall(r"[A-Za-z]", clean)
    if len(letters) < 8:
        return False
    collapsed: list[str] = []
    for ch in letters:
        lc = ch.lower()
        if not collapsed or collapsed[-1] != lc:
            collapsed.append(lc)
    if len(collapsed) < 5:
        return False
    steps_plus1 = sum(
        1 for i in range(len(collapsed) - 1) if ord(collapsed[i + 1]) - ord(collapsed[i]) == 1
    )
    ratio = steps_plus1 / max(len(collapsed) - 1, 1)
    if len(collapsed) >= 8 and ratio >= 0.75:
        return True
    words = re.findall(r"[A-Za-z]+", clean)
    return len(collapsed) >= 5 and ratio >= 0.85 and len(words) <= 6 and all(len(w) >= 6 for w in words)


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
        _is_pure_num_or_date = bool(
            raw_stripped
            and not any(ch.isalpha() for ch in raw_stripped)
            and any(ch.isdigit() for ch in raw_stripped)
            and re.fullmatch(
                r"[=+\-−–]?\s*[$€£¥]?\s*[+\-−–]?\s*\d+(?:[\s.,/:\-−–]\d+)*[.,%$€£¥]?",
                raw_stripped,
            )
        )
        _is_barcode_or_symbol_noise = bool(
            len(raw_stripped) >= 8
            and not any(ch.isalpha() for ch in raw_stripped)
            and re.fullmatch(r"[0-9.\s•·|_\-−–]+", raw_stripped)
        )
        _is_clearscan_top_logo = bool(
            non_ws
            and blk.src_bbox[1] < page_ir.height * 0.12
            and blk.style.font_size >= 13.0
            and len(raw_stripped) >= 4
            and " " not in raw_stripped
            and raw_stripped.isupper()
            and all(
                re.fullmatch(r"(?:[a-z]{6}\+)?fd\d{4,}(?:-.*)?", (c.font_name or "").lstrip("/").lower())
                for c in non_ws
            )
        )
        if blk.table_cell_ref is None and raw_stripped and (
            _is_pure_num_or_date
            or _is_barcode_or_symbol_noise
            or _is_clearscan_top_logo
            or (len(raw_stripped) == 1 and not ("\u4e00" <= raw_stripped <= "\u9fff"))
            or is_typeface_specimen(raw_stripped)
        ):
            blk.base_locked = True
            blk.locked = True
            continue

        # 1) Superscript / footnote markers & 2) Inline math runs:
        #    Map both against original `raw_src_text` via `_char_positions()` so we NEVER
        #    fall back to blind `text.find()` (which could carve single letters out of prose words).
        tokens: dict[str, ProtectedToken] = {}
        keep_idx = 0
        orig_text = blk.raw_src_text
        text = orig_text
        orig_spans = [dict(sp) for sp in (blk.spans or [])]
        work_spans = [dict(sp) for sp in orig_spans]
        pos_of = _char_positions(bchars, orig_text) if orig_text else {}
        scheduled: list[tuple[int, int, ProtectedToken]] = []
        claimed_ranges: list[tuple[int, int]] = []

        def _overlaps_claimed(s: int, e: int) -> bool:
            return any(not (e <= cs or s >= ce) for cs, ce in claimed_ranges)

        sup_runs = _superscript_runs(bchars)
        if sup_runs and orig_text:
            for run, size_ratio, rise_ratio in sup_runs:
                first = pos_of.get(id(run[0]))
                last = pos_of.get(id(run[-1]))
                if not first or not last:
                    continue
                start, end = first[0], last[1]
                if start < 0 or end <= start or _overlaps_claimed(start, end):
                    continue
                run_txt = "".join(c.char for c in run)
                if orig_text[start:end] != run_txt:
                    continue
                # Never carve digits out of the middle/end of a postcode or number (e.g. 400016, 350017).
                if re.fullmatch(r"[\d,]+", run_txt) and (
                    (start > 0 and orig_text[start - 1].isdigit())
                    or (end < len(orig_text) and orig_text[end].isdigit())
                ):
                    continue
                claimed_ranges.append((start, end))
                scheduled.append((
                    start,
                    end,
                    ProtectedToken(
                        text=run_txt,
                        kind="superscript",
                        size_ratio=size_ratio,
                        rise_ratio=rise_ratio,
                    ),
                ))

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
            # Trim leading/trailing whitespace or ordinary punctuation glued onto math vars (e.g. "p,")
            while run and (not run[0].char or run[0].char.isspace() or run[0].char in ",.;:()[]{}"):
                run = run[1:]
            while run and (not run[-1].char or run[-1].char.isspace() or run[-1].char in ",.;:()[]{}"):
                run = run[:-1]
            if not run:
                continue
            run_txt = "".join(c.char for c in run).strip()
            if not run_txt or re.fullmatch(r"[A-Za-z]{2,}", run_txt):
                continue
            first = pos_of.get(id(run[0]))
            last = pos_of.get(id(run[-1]))
            if not first or not last:
                continue
            start, end = first[0], last[1]
            if start < 0 or end <= start or _overlaps_claimed(start, end):
                continue
            if orig_text[start:end] != run_txt:
                continue
            # Never carve a single ASCII letter out of an adjacent English word (e.g. "is" -> "i{{KEEP}}").
            if re.fullmatch(r"[A-Za-z]", run_txt) and (
                (start > 0 and orig_text[start - 1].isalpha())
                or (end < len(orig_text) and orig_text[end].isalpha())
            ):
                continue
            rx0 = min(c.src_bbox[0] for c in run)
            ry0 = min(c.src_bbox[1] for c in run)
            rx1 = max(c.src_bbox[2] for c in run)
            ry1 = max(c.src_bbox[3] for c in run)
            claimed_ranges.append((start, end))
            scheduled.append((
                start,
                end,
                ProtectedToken(
                    text=run_txt,
                    kind="inline_formula",
                    xobj_id="",
                    bbox_size=[round(max(rx1 - rx0, 4.0), 2), round(max(ry1 - ry0, 6.0), 2)],
                    baseline_offset=0.0,
                    src_op_refs=_chars_to_refs(run),
                ),
            ))

        # Assign {{KEEP_0..k}} in reading order, then apply replacements in reverse offset order.
        scheduled.sort(key=lambda item: item[0])
        keyed: list[tuple[int, int, str]] = []
        for start, end, tok in scheduled:
            key = f"{{{{KEEP_{keep_idx}}}}}"
            if tok.kind == "inline_formula":
                tok.xobj_id = f"/Fm_{blk.id}_keep{keep_idx}"
            tokens[key] = tok
            keyed.append((start, end, key))
            keep_idx += 1
        for start, end, key in reversed(keyed):
            text = text[:start] + key + text[end:]
            if work_spans:
                _remap_spans_on_replace(work_spans, start, end, len(key))

        # 3) Regex hard-element masking (avoid re-matching already inserted {{KEEP_n}} placeholders)
        for kind, pat in all_rules:
            text, keep_idx = _apply_regex_with_spans(text, pat, kind, tokens, keep_idx, work_spans)

        # 4) Over-masking circuit breaker: if >= 4 placeholders consumed nearly all prose
        #    words (leaving <= 2 alphabetic chars) in an English sentence, drop model/cert/
        #    superscript masking so the sentence is not skipped verbatim.
        if len(tokens) >= 4 and len(raw_stripped) >= 20 and len(re.findall(r"[A-Za-z]{3,}", raw_stripped)) >= 3:
            plain_rem = re.sub(r"\{\{KEEP_\d+\}\}", "", text)
            if sum(1 for ch in plain_rem if ch.isalpha()) <= 2:
                text = blk.raw_src_text
                tokens = {}
                work_spans = orig_spans

        blk.src_text = text
        blk.protected_tokens = tokens
        if orig_spans:
            blk.spans = work_spans
