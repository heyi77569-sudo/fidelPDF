"""Pass 3: BlockAndTableRebuilder (lines -> paragraphs, XY-Cut N-col, vector table grids)."""

from __future__ import annotations

import difflib
import math
import os
import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

from fidelpdf.errors import WARN_UNMAPPED_STREAM_OPS
from fidelpdf.geometry import bbox_ioa, bbox_iou
from fidelpdf.passes.pass3_vision_fusion import (
    LABEL_TO_BLOCK_TYPE,
    PageLayoutProfile,
    classify_page_archetype,
    clip_vectors_to_bbox,
    cluster_borderless_table_columns,
    find_fragment_parents,
    merge_same_row_lines,
    partition_lines_with_vision,
    sort_blocks_xy_order,
)
from fidelpdf.pua import normalize_pua
from fidelpdf.text_sanitize import sanitize_text
from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    CharMap,
    FlowLink,
    PageIR,
    StreamOpRef,
    TJSliceItem,
    TableCell,
    TableGrid,
)
from fidelpdf.passes.pass2_parser import VectorSegment

_PAGE_NUM_RE = re.compile(
    r"^(?:[-–—]?\s*\d{1,5}\s*[-–—]?|page\s+\d+(?:\s+of\s+\d+)?|第\s*\d+\s*页(?:\s*/\s*共\s*\d+\s*页)?)$",
    re.IGNORECASE,
)
_SENTENCE_END_RE = re.compile(r"[.!?。？！:：…\"”’\)]$")
_LIST_START_RE = re.compile(r"^(?:[•●▪■◆▲►➤]|(?:\(?[a-zA-Z]\)|\d{1,2}[\.\)])\s+)")
_ALPHA_DOT_LIST_RE = re.compile(r"^[A-Za-z]\.\s+")
_SPEC_KEY_RE = re.compile(r"^[A-Z][A-Za-z0-9 ./\-]{1,26}[:：]\s*")
_VISION_PROSE_LABELS = frozenset(
    {
        "text",
        "abstract",
        "figure_title",
        "table_caption",
        "aside_text",
        "content",
        "footnote",
        "vision_footnote",
        "reference",
        "reference_content",
    }
)


@dataclass
class _TextLine:
    chars: list[CharMap]
    text: str
    bbox: tuple[float, float, float, float]
    baseline_y: float
    font_size: float
    font_name: str
    font_family: str
    is_bold: bool
    is_italic: bool
    fill_rgb: tuple[int, int, int]
    fill_cmyk: Optional[tuple[float, float, float, float]]
    table_cell_ref: Optional[str] = None
    col_bbox: Optional[tuple[float, float, float, float]] = None
    rotation: float = 0.0


def _merge_superscript_bands(ybands: list[tuple[float, list[CharMap]]]) -> list[tuple[float, list[CharMap]]]:
    """Fold small superscript/subscript clusters into overlapping parent text lines.

    Multiple superscripts on the same baseline (e.g. author affiliation numbers across a
    full row, or `Ctsk^{Spp1} Spp1^{f/f}` genotypes) share one y-band; splitting that band
    into horizontal short clusters first ensures each superscript folds onto its parent line
    instead of rejecting the entire band and leaving floating orphan blocks.
    """
    if len(ybands) < 2:
        return ybands
    ordered = sorted(ybands, key=lambda b: b[0])
    meta: list[tuple[float, float, float, float, float, float, int]] = []
    for by, grp in ordered:
        nws = [c for c in grp if not c.char.isspace()] or grp
        fs_m = statistics.median(c.font_size for c in nws)
        meta.append((
            by,
            fs_m,
            min(c.src_bbox[0] for c in nws),
            max(c.src_bbox[2] for c in nws),
            min(c.src_bbox[1] for c in nws),
            max(c.src_bbox[3] for c in nws),
            len(nws),
        ))

    def _split_clusters(chars: list[CharMap], fs_band: float) -> list[list[CharMap]]:
        xs = sorted(chars, key=lambda c: c.src_bbox[0])
        clusters: list[list[CharMap]] = []
        last_nws: Optional[CharMap] = None
        gap_lim = max(fs_band * 1.5, 6.0)
        for ch in xs:
            if not clusters:
                clusters.append([ch])
                if not ch.char.isspace():
                    last_nws = ch
                continue
            if ch.char.isspace():
                clusters[-1].append(ch)
                continue
            if last_nws is not None and (ch.src_bbox[0] - last_nws.src_bbox[2]) > gap_lim:
                clusters.append([ch])
            else:
                clusters[-1].append(ch)
            last_nws = ch
        return clusters

    absorbed_all: set[int] = set()
    kept_override: dict[int, list[CharMap]] = {}
    parent_additions: dict[int, list[CharMap]] = {}

    for i, (_by_i, fs_i, _x0_i, _x1_i, _y0_i, _y1_i, _cnt_i) in enumerate(meta):
        # Only try to fold bands that are genuinely smaller than at least one neighboring band.
        has_bigger_neighbor = any(
            j != i and meta[j][1] <= 24.0 and fs_i < meta[j][1] * 0.85
            for j in range(max(0, i - 4), min(len(meta), i + 5))
        )
        if not has_bigger_neighbor:
            continue
        clusters = _split_clusters(ordered[i][1], fs_i)
        unmerged: list[CharMap] = []
        moved_any = False
        for cl in clusters:
            nws = [c for c in cl if not c.char.isspace()]
            if not nws:
                unmerged.extend(cl)
                continue
            c_cnt = len(nws)
            cx0 = min(c.src_bbox[0] for c in nws)
            cx1 = max(c.src_bbox[2] for c in nws)
            cy0 = min(c.src_bbox[1] for c in nws)
            cy1 = max(c.src_bbox[3] for c in nws)
            c_by = statistics.median(c.baseline_y for c in nws)
            best_j = -1
            best_dy = 1e9
            for j in range(max(0, i - 4), min(len(meta), i + 5)):
                if i == j or j in absorbed_all:
                    continue
                by_j, fs_j, x0_j, x1_j, y0_j, y1_j, _ = meta[j]
                if fs_i >= fs_j * 0.85 or fs_j > 24.0 or c_cnt > 14 or (cx1 - cx0) > fs_j * 7.5:
                    continue
                dy = abs(c_by - by_j)
                v_ov = min(cy1, y1_j) - max(cy0, y0_j)
                h_ov = min(cx1, x1_j + fs_j * 0.8) - max(cx0, x0_j - fs_j * 0.8)
                if h_ov > 0 and (v_ov > 0.5 or dy <= fs_j * 0.58) and dy < best_dy:
                    best_dy = dy
                    best_j = j
            if best_j >= 0:
                parent_additions.setdefault(best_j, []).extend(cl)
                moved_any = True
            else:
                unmerged.extend(cl)
        if moved_any:
            if not [c for c in unmerged if not c.char.isspace()]:
                absorbed_all.add(i)
            else:
                kept_override[i] = unmerged

    out: list[tuple[float, list[CharMap]]] = []
    for idx in range(len(ordered)):
        if idx in absorbed_all:
            continue
        by, grp = ordered[idx]
        base = kept_override.get(idx, grp)
        extra = parent_additions.get(idx)
        out.append((by, (base + extra) if extra else base))
    return out


# 同一 y 带内允许的最大字号比。超过即视为不同排版元素（巨型序号 / 图注 / 脚注），
# 必须分带，否则按 x 排序会把两段文字交错。
_MAX_BAND_SIZE_RATIO = 1.35

# 双绘制（假粗 / 阴影 / 叠印）的位移上限，单位 pt。远小于 4pt 字号下的最小字距（>=2pt）。
_DOUBLE_DRAW_PT = 1.5


def _absorb_double_draws(chars: list[CharMap]) -> list[CharMap]:
    """Collapse text painted twice at almost the same spot (fake bold / shadow / overprint).

    Real documents simulate fake bold or a drop shadow by painting the *same* run twice with a
    sub-point offset (observed: `google_org_impact_report_2025_en.pdf` page 11 paints
    "About Google.org" at op 399 and again at op 17450, offset 0.26pt in x / 1.06pt in y).
    Both copies reach the block builder, so the text becomes
    `AAbboouutt GGooooggllee..oorrgg` and the overlay paints every glyph twice.

    The second copy must **not** simply disappear: Pass 5 detects faux-bold from multiple
    coincident `stream_op_refs` (and would otherwise leave a ghost strike in the clean base).
    So the duplicate is dropped from the text track and its op ref is attached to the glyph
    that stays, via `extra_op_refs` -- which `_chars_to_op_refs` already merges.

    Tolerance stays well under a single character advance even at the 4pt floor (>=2pt), so a
    genuine double letter ("ll") is never collapsed; combining marks differ in code.
    """
    kept: list[CharMap] = []
    for ch in chars:
        duplicate_of: Optional[CharMap] = None
        for other in kept:
            if (
                other.char == ch.char
                and other.font_key == ch.font_key
                and round(other.font_size, 2) == round(ch.font_size, 2)
                and abs(other.src_bbox[0] - ch.src_bbox[0]) <= _DOUBLE_DRAW_PT
                and abs(other.src_bbox[1] - ch.src_bbox[1]) <= _DOUBLE_DRAW_PT
            ):
                duplicate_of = other
                break
        if duplicate_of is None:
            kept.append(ch)
            continue
        if ch.op_index >= 0:
            duplicate_of.extra_op_refs.append(
                StreamOpRef(
                    stream_id=ch.stream_id,
                    op_indices=[ch.op_index],
                    tj_slice=[
                        TJSliceItem(
                            elem_index=ch.elem_index,
                            code_index=ch.code_index,
                            bytes_per_char=ch.bytes_per_char,
                            code=ch.code,
                            width_raw=ch.width_raw,
                            em_scale=ch.em_scale,
                        )
                    ],
                )
            )
    return kept


def _build_lines_from_chars(
    chars: list[CharMap],
    v_dividers: Optional[list[tuple[float, float, float]]] = None,
) -> list[_TextLine]:
    if not chars:
        return []
    chars = _absorb_double_draws(chars)
    ordered = sorted(chars, key=lambda c: c.baseline_y)
    ybands: list[tuple[float, list[CharMap]]] = []
    for ch in ordered:
        tol = max(ch.font_size * 0.45, 3.0)
        placed = False
        for i in range(len(ybands) - 1, max(-1, len(ybands) - 8), -1):
            by, grp = ybands[i]
            if abs(ch.baseline_y - by) > tol:
                continue
            # 巨型装饰序号（如扉页的 105pt「03」）与紧邻的说明文字（20pt）基线几乎重合，
            # 但它们是**不同排版元素**：合并到一行会让按 x 排序把它们交错成
            # `0O3ur philanthropy`，渲染出来就是字体互相压字。字号相差超过
            # `_MAX_BAND_SIZE_RATIO` 倍一律分带；上标/下标由
            # `_merge_superscript_bands` 之后单独合并，不受影响。
            if abs(ch.font_size - grp[-1].font_size) > 1.5:
                lo = min(c.font_size for c in grp)
                hi = max(c.font_size for c in grp)
                if max(hi, ch.font_size) > min(lo, ch.font_size) * _MAX_BAND_SIZE_RATIO:
                    continue
            grp.append(ch)
            ybands[i] = ((by * (len(grp) - 1) + ch.baseline_y) / len(grp), grp)
            placed = True
            break
        if not placed:
            ybands.append((ch.baseline_y, [ch]))

    ybands = _merge_superscript_bands(ybands)
    lines: list[_TextLine] = []
    for _, grp in sorted(ybands, key=lambda b: b[0]):
        grp.sort(key=lambda c: c.src_bbox[0])
        # Split horizontal gaps (columns / table cells on same Y) or vertical divider lines
        segments: list[list[CharMap]] = [[grp[0]]]
        last_real: Optional[CharMap] = (
            None if (grp[0].char.isspace() and (grp[0].src_bbox[2] - grp[0].src_bbox[0]) < 0.5) else grp[0]
        )
        for ch in grp[1:]:
            if ch.char.isspace() and (ch.src_bbox[2] - ch.src_bbox[0]) < 0.5:
                segments[-1].append(ch)
                continue
            prev = last_real if last_real is not None else segments[-1][-1]
            fs_min = max(min(prev.font_size, ch.font_size), 6.0)
            gap = ch.src_bbox[0] - prev.src_bbox[2]
            crosses_v = False
            if v_dividers and gap >= max(fs_min * 0.22, 1.8):
                ym = (prev.src_bbox[1] + prev.src_bbox[3]) * 0.5
                crosses_v = any(
                    vy0 - 2.0 <= ym <= vy1 + 2.0 and prev.src_bbox[2] - 1.5 <= vx <= ch.src_bbox[0] + 1.5
                    for vx, vy0, vy1 in v_dividers
                )
            if crosses_v or gap > max(fs_min * 1.15, 10.0) or (abs(prev.font_size - ch.font_size) > 1.5 and gap > max(fs_min * 0.90, 9.5)):
                segments.append([ch])
            else:
                segments[-1].append(ch)
            last_real = ch
        for seg in segments:
            # Build line text inserting virtual spaces where needed, ignoring spurious zero-width spaces
            parts: list[str] = []
            last_non_ws: Optional[CharMap] = None
            for idx, ch in enumerate(seg):
                if ch.char.isspace() and (ch.src_bbox[2] - ch.src_bbox[0]) < 0.5:
                    nxt_non_ws = next((c for c in seg[idx + 1 :] if not c.char.isspace()), None)
                    if last_non_ws is not None and nxt_non_ws is not None:
                        ink_gap = nxt_non_ws.src_bbox[0] - last_non_ws.src_bbox[2]
                        fs_pair = max(last_non_ws.font_size, nxt_non_ws.font_size)
                        adv_gap = (
                            nxt_non_ws.src_bbox[0] - (last_non_ws.src_bbox[0] + last_non_ws.advance_pt)
                            if last_non_ws.advance_pt > 0
                            else 0.0
                        )
                        not_buried = ch.src_bbox[0] >= last_non_ws.src_bbox[2] - 0.5
                        if not_buried and (ink_gap > fs_pair * 0.14 or adv_gap > fs_pair * 0.08):
                            if not parts or not parts[-1].endswith(" "):
                                parts.append(" ")
                    continue
                if ch.char.isspace():
                    if parts and not parts[-1].endswith(" "):
                        parts.append(ch.char)
                    continue
                if last_non_ws is not None and (not parts or not parts[-1].endswith(" ")):
                    fs_pair = max(ch.font_size, last_non_ws.font_size)
                    # CJK writes without inter-word spaces, so a wide gap between two
                    # ideographs is letter-spacing (a display title, a justified cell), never
                    # a word break. Inserting one there produced "检 验 报 告" / "检验项 目".
                    cjk_pair = _cjk_like(last_non_ws.char) and _cjk_like(ch.char)
                    if last_non_ws.advance_pt > 0:
                        adv_gap = ch.src_bbox[0] - (last_non_ws.src_bbox[0] + last_non_ws.advance_pt)
                        ink_gap = ch.src_bbox[0] - last_non_ws.src_bbox[2]
                        if not cjk_pair and adv_gap > fs_pair * 0.16 and ink_gap > fs_pair * 0.22:
                            parts.append(" ")
                    else:
                        gap = ch.src_bbox[0] - last_non_ws.src_bbox[2]
                        if not cjk_pair and gap > fs_pair * 0.32:
                            parts.append(" ")
                parts.append(ch.char)
                last_non_ws = ch
            text = _normalize_cjk_spacing("".join(parts).strip())
            if not text:
                continue
            non_ws = [c for c in seg if not c.char.isspace()] or seg
            x0 = min(c.src_bbox[0] for c in non_ws)
            y0 = min(c.src_bbox[1] for c in non_ws)
            x1 = max(c.src_bbox[2] for c in non_ws)
            y1 = max(c.src_bbox[3] for c in non_ws)
            prose_chars = [c for c in non_ws if c.char.isalnum()] or non_ws
            fs_max = max(c.font_size for c in prose_chars)
            non_mono_main = [c for c in prose_chars if c.font_family != "mono" and c.font_size >= fs_max - 0.5]
            mono_ratio = sum(1 for c in prose_chars if c.font_family == "mono") / max(len(prose_chars), 1)
            style_pool = non_mono_main if (non_mono_main and mono_ratio < 0.75) else prose_chars
            # In CJK documents (Word/WPS/LibreOffice), inline ASCII numbers/acronyms often fall back to a
            # Western serif face (e.g. LiberationSerif) even when the document's CJK prose font is sans.
            cjk_pool = [c for c in style_pool if _cjk_like(c.char)] if mono_ratio < 0.75 else []
            fam_pool = cjk_pool if len(cjk_pool) >= 2 else style_pool
            maj_fam = Counter(c.font_family for c in fam_pool).most_common(1)[0][0]
            rep = next((c for c in fam_pool if c.font_family == maj_fam), non_ws[0])
            maj_rgb = Counter(c.fill_rgb for c in style_pool).most_common(1)[0][0]
            rgb_rep = next((c for c in style_pool if c.fill_rgb == maj_rgb), rep)
            fs_med = statistics.median(c.font_size for c in style_pool)
            # ClearScan synthesized OCR fonts (/Fd123456) can report inflated nominal font_size (e.g. 19.4pt)
            # on glyphs whose actual visual height is ~8.7pt; clamp against visual line height only for ClearScan.
            line_h = y1 - y0
            is_clearscan_line = bool(
                re.fullmatch(r"(?:[a-z]{6}\+)?fd\d{4,}(?:-.*)?", (rep.font_name or "").lstrip("/").lower())
            )
            if (
                is_clearscan_line
                and line_h >= 4.0
                and fs_med > line_h * 1.45
                and any(ch.isupper() or ch.isdigit() or ch in "bdfhklt" or ord(ch) > 0x2E7F for ch in text)
            ):
                fs_med = round(line_h * 0.95, 2)
            by_med = statistics.median(c.baseline_y for c in non_ws)
            bold_cnt = sum(1 for c in style_pool if c.is_bold)
            ital_cnt = sum(1 for c in style_pool if c.is_italic)
            lines.append(
                _TextLine(
                    chars=seg,
                    text=text,
                    bbox=(x0, y0, x1, y1),
                    baseline_y=by_med,
                    font_size=fs_med,
                    font_name=rep.font_name,
                    font_family=rep.font_family,
                    is_bold=bold_cnt > len(style_pool) * 0.5,
                    is_italic=ital_cnt > len(style_pool) * 0.5,
                    fill_rgb=maj_rgb,
                    fill_cmyk=rgb_rep.fill_cmyk,
                )
            )
    return lines


def _cluster_coords(vals: list[float], tol: float = 2.5) -> list[float]:
    if not vals:
        return []
    s = sorted(vals)
    clusters: list[list[float]] = [[s[0]]]
    for v in s[1:]:
        if v - clusters[-1][-1] <= tol:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    return [sum(c) / len(c) for c in clusters]


def _collapse_thin_gaps(coords: list[float], min_gap: float) -> list[float]:
    """Merge neighbouring coordinates closer than `min_gap`.

    Table borders are often drawn twice (a double rule, or one stroke per cell edge), leaving
    two coordinates 3-4pt apart. Clustering alone keeps both, which fabricates a 3.8pt-wide
    column that no glyph can fit in, so the typesetter shrinks the whole table to 6pt. A real
    column is never narrower than a character, so anything below `min_gap` is one border.
    """
    if len(coords) < 2:
        return list(coords)
    out: list[float] = [coords[0]]
    run: list[float] = [coords[0]]
    for v in coords[1:]:
        if v - run[-1] < min_gap:
            run.append(v)
        else:
            out[-1] = sum(run) / len(run)
            run = [v]
            out.append(v)
    out[-1] = sum(run) / len(run)
    return out


def _detect_table_grids(
    page_index: int,
    vectors: list[VectorSegment],
    page_size: Optional[tuple[float, float]] = None,
) -> tuple[list[TableGrid], list[tuple[float, float, float, float]]]:
    """Detect true multi-column/multi-row tables (>=2x2) and single-column framed boxes."""
    h_segs = [v for v in vectors if v.orientation == "H" and (v.x1 - v.x0) >= 20.0]
    v_segs = [v for v in vectors if v.orientation == "V" and (v.y1 - v.y0) >= 12.0]
    if len(h_segs) < 2 or len(v_segs) < 2:
        return [], []

    adj: dict[tuple[str, int], list[tuple[str, int]]] = {}
    for hi, h in enumerate(h_segs):
        for vi, v in enumerate(v_segs):
            if (h.x0 - 3.0) <= v.x0 <= (h.x1 + 3.0) and (v.y0 - 3.0) <= h.y0 <= (v.y1 + 3.0):
                adj.setdefault(("H", hi), []).append(("V", vi))
                adj.setdefault(("V", vi), []).append(("H", hi))

    seen: set[tuple[str, int]] = set()
    grids: list[TableGrid] = []
    frame_boxes: list[tuple[float, float, float, float]] = []
    for start in list(adj.keys()):
        if start in seen:
            continue
        stack = [start]
        comp_h: list[VectorSegment] = []
        comp_v: list[VectorSegment] = []
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            if node[0] == "H":
                comp_h.append(h_segs[node[1]])
            else:
                comp_v.append(v_segs[node[1]])
            for nb in adj.get(node, ()):
                if nb not in seen:
                    stack.append(nb)

        ys = _cluster_coords([s.y0 for s in comp_h], tol=2.5)
        xs = _cluster_coords([s.x0 for s in comp_v], tol=2.5)
        # A double-ruled border leaves two coordinates a few points apart; keep only one
        # boundary per real rule, or the table grows a column no glyph can fit in.
        ys = _collapse_thin_gaps(ys, min_gap=8.0)
        xs = _collapse_thin_gaps(xs, min_gap=8.0)
        if len(ys) < 2 or len(xs) < 2:
            continue
        if (xs[-1] - xs[0]) < 40.0 or (ys[-1] - ys[0]) < 14.0:
            continue
        rows, cols = len(ys) - 1, len(xs) - 1
        # Framed boxes / 1-column cards (e.g. 1x1 or 2x1) are containers, not multi-col tables
        if rows < 2 or cols < 2:
            for r in range(rows):
                for c in range(cols):
                    frame_boxes.append((xs[c], ys[r], xs[c + 1], ys[r + 1]))
            continue
        # Giant 2x2 / 2x1-like packaging/bleed panels are layout frames, not data tables
        if rows <= 2 and cols <= 2:
            max_cw = max(xs[c + 1] - xs[c] for c in range(cols))
            max_ch = max(ys[r + 1] - ys[r] for r in range(rows))
            is_giant = max_cw >= 260.0 and max_ch >= 260.0
            if page_size and page_size[0] > 0 and page_size[1] > 0:
                is_giant = is_giant or (max_cw >= page_size[0] * 0.35 and max_ch >= page_size[1] * 0.45)
            if is_giant:
                for r in range(rows):
                    for c in range(cols):
                        frame_boxes.append((xs[c], ys[r], xs[c + 1], ys[r + 1]))
                continue
        tbl_id = f"p{page_index}_tbl{len(grids) + 1}"
        cells: list[TableCell] = []

        def _v_rule_present(x: float, y_top: float, y_bottom: float) -> bool:
            """True when a vertical rule at `x` really spans this row.

            A full rectangular grid assumes every column rule runs through every row. Real
            tables merge cells: the row label `检验结论` spans two columns, so no rule exists
            between them *in that row*. Treating it as two cells split the word across two
            blocks (检|验 / 结|论) and squeezed it into one column's width.
            """
            for v in comp_v:
                if abs(v.x0 - x) <= 2.5 and v.y0 <= y_top + 2.5 and v.y1 >= y_bottom - 2.5:
                    return True
            return False

        for r in range(rows):
            c = 0
            while c < cols:
                c_end = c
                while c_end + 1 < cols and not _v_rule_present(xs[c_end + 1], ys[r], ys[r + 1]):
                    c_end += 1
                cell_w = xs[c_end + 1] - xs[c]
                cell_h = ys[r + 1] - ys[r]
                px = round(min(5.0, max(1.5, cell_w * 0.06)), 2)
                py = round(min(3.0, max(1.0, cell_h * 0.08)), 2)
                cells.append(
                    TableCell(
                        cell_id=f"{tbl_id}_r{r}_c{c}",
                        row=r,
                        col=c,
                        colspan=c_end - c + 1,
                        bbox=[
                            round(xs[c], 2),
                            round(ys[r], 2),
                            round(xs[c_end + 1], 2),
                            round(ys[r + 1], 2),
                        ],
                        padding=[py, px, py, px],
                    )
                )
                c = c_end + 1
        grids.append(
            TableGrid(
                id=tbl_id,
                bbox=[round(xs[0], 2), round(ys[0], 2), round(xs[-1], 2), round(ys[-1], 2)],
                row_count=rows,
                col_count=cols,
                uniform_row_font_sync=True,
                cells=cells,
            )
        )
    return grids, frame_boxes


def _renumber_grid(grid: TableGrid, page_index: int, grid_num: int) -> TableGrid:
    """Assign sequential unique IDs to a table grid and all of its cells."""
    new_tid = f"p{page_index}_tbl{grid_num}"
    grid.id = new_tid
    for cell in grid.cells:
        cell.cell_id = f"{new_tid}_r{cell.row}_c{cell.col}"
    return grid


def _detect_tables_with_vision(
    page_index: int,
    vectors: list[VectorSegment],
    visual_regions: Optional[list[Any]],
    page_size: Optional[tuple[float, float]],
    profile: PageLayoutProfile,
) -> tuple[list[TableGrid], list[tuple[float, float, float, float]]]:
    """Vision-first table authority: clip vector grids inside visual `table` boxes first.

    Vector lines outside visual `table` regions become layout `frame_boxes` by default, with a
    strict `>=3x3`, non-canvas, non-figure fallback so genuine unlabeled ruled tables still work.
    When `visual_regions` is absent, falls back cleanly to `_detect_table_grids`.
    """
    if not visual_regions or not profile.strict_table_authority:
        return _detect_table_grids(page_index, vectors, page_size=page_size)

    pw, ph = page_size if (page_size and page_size[0] > 0 and page_size[1] > 0) else (595.0, 842.0)
    table_vrs = [
        vr for vr in visual_regions if getattr(vr, "label", "") == "table" and float(getattr(vr, "score", 0.0)) >= 0.38
    ]
    figure_vrs = [
        vr
        for vr in visual_regions
        if getattr(vr, "label", "") in ("image", "chart") and float(getattr(vr, "score", 0.0)) >= 0.55
    ]

    grids: list[TableGrid] = []
    frame_boxes: list[tuple[float, float, float, float]] = []

    # Stage A: Authoritative visual `table` regions with vectors clipped to prevent outer-border bleed.
    for vr in table_vrs:
        vb = tuple(float(v) for v in vr.bbox[:4])
        clipped = clip_vectors_to_bbox(vectors, vb, pad=14.0)
        sub_grids, sub_frames = _detect_table_grids(page_index, clipped, page_size=page_size)
        frame_boxes.extend(sub_frames)
        for g in sub_grids:
            gb = (g.bbox[0], g.bbox[1], g.bbox[2], g.bbox[3])
            if any(bbox_iou(gb, (eg.bbox[0], eg.bbox[1], eg.bbox[2], eg.bbox[3])) >= 0.50 for eg in grids):
                continue
            grids.append(_renumber_grid(g, page_index, len(grids) + 1))

    # Stage B: Outside visual `table` regions -> frames by default, strict >=3x3 non-figure fallback.
    outside_vecs: list[VectorSegment] = []
    for seg in vectors:
        mx = (seg.x0 + seg.x1) * 0.5
        my = (seg.y0 + seg.y1) * 0.5
        if any(
            g.bbox[0] - 3.0 <= mx <= g.bbox[2] + 3.0 and g.bbox[1] - 3.0 <= my <= g.bbox[3] + 3.0
            for g in grids
        ):
            continue
        outside_vecs.append(seg)

    extra_grids, extra_frames = _detect_table_grids(page_index, outside_vecs, page_size=page_size)
    frame_boxes.extend(extra_frames)
    for g in extra_grids:
        gb = (g.bbox[0], g.bbox[1], g.bbox[2], g.bbox[3])
        has_canvas = any(
            c.colspan >= 3 and (c.bbox[2] - c.bbox[0]) >= pw * 0.45 and (c.bbox[3] - c.bbox[1]) >= ph * 0.16
            for c in g.cells
        )
        hits_figure = any(bbox_ioa(tuple(f.bbox[:4]), gb) >= 0.40 for f in figure_vrs)
        hits_existing = any(bbox_iou(gb, (eg.bbox[0], eg.bbox[1], eg.bbox[2], eg.bbox[3])) >= 0.30 for eg in grids)
        if g.row_count >= 3 and g.col_count >= 3 and not has_canvas and not hits_figure and not hits_existing:
            grids.append(_renumber_grid(g, page_index, len(grids) + 1))
        else:
            for c in g.cells:
                frame_boxes.append((c.bbox[0], c.bbox[1], c.bbox[2], c.bbox[3]))
    return grids, frame_boxes


def _find_best_gap_cut(
    lines: list[_TextLine],
    axis: int,
    min_gap: float,
) -> Optional[float]:
    """Projection gap finder on axis 0 (X) or 1 (Y)."""
    if len(lines) < 2:
        return None
    intervals = sorted((ln.bbox[axis], ln.bbox[axis + 2]) for ln in lines)
    merged: list[tuple[float, float]] = [intervals[0]]
    for s, e in intervals[1:]:
        if s <= merged[-1][1] + 0.5:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    best_gap = 0.0
    best_pos: Optional[float] = None
    for i in range(len(merged) - 1):
        gap = merged[i + 1][0] - merged[i][1]
        if gap >= min_gap and gap > best_gap:
            best_gap = gap
            best_pos = (merged[i][1] + merged[i + 1][0]) * 0.5
    return best_pos


def _xy_cut_lines(
    lines: list[_TextLine],
    median_fs: float,
    v_dividers: list[VectorSegment],
    rtl: bool = False,
    prefer_x: bool = True,
) -> list[list[_TextLine]]:
    if len(lines) <= 1:
        return [lines] if lines else []

    x_min_gap = max(min(12.0, 0.85 * median_fs), 7.0)
    y_min_gap = max(median_fs * 1.15, 10.0)
    y_banner_gap = max(median_fs * 0.65, 6.0)

    def try_x_cut() -> Optional[list[list[_TextLine]]]:
        xcut = _find_best_gap_cut(lines, 0, x_min_gap)
        if xcut is None and v_dividers:
            # Explicit vertical divider fallback when gutter is slightly narrower
            ymin = min(ln.bbox[1] for ln in lines)
            ymax = max(ln.bbox[3] for ln in lines)
            for dv in v_dividers:
                if (dv.y1 - dv.y0) >= (ymax - ymin) * 0.5:
                    left = [ln for ln in lines if (ln.bbox[0] + ln.bbox[2]) * 0.5 < dv.x0]
                    right = [ln for ln in lines if (ln.bbox[0] + ln.bbox[2]) * 0.5 >= dv.x0]
                    if left and right and all(ln.bbox[2] <= dv.x0 + 2.0 for ln in left):
                        xcut = dv.x0
                        break
        if xcut is not None:
            left = [ln for ln in lines if (ln.bbox[0] + ln.bbox[2]) * 0.5 < xcut]
            right = [ln for ln in lines if (ln.bbox[0] + ln.bbox[2]) * 0.5 >= xcut]
            if left and right:
                ordered_halves = [right, left] if rtl else [left, right]
                out: list[list[_TextLine]] = []
                for half in ordered_halves:
                    out.extend(_xy_cut_lines(half, median_fs, v_dividers, rtl=rtl, prefer_x=True))
                return out
        return None

    def try_y_cut() -> Optional[list[list[_TextLine]]]:
        ycut = _find_best_gap_cut(lines, 1, y_min_gap)
        if ycut is None:
            # Allow tighter Y-cut when it separates a banner from a multi-column region
            cand_cut = _find_best_gap_cut(lines, 1, y_banner_gap)
            if cand_cut is not None:
                t_part = [ln for ln in lines if (ln.bbox[1] + ln.bbox[3]) * 0.5 < cand_cut]
                b_part = [ln for ln in lines if (ln.bbox[1] + ln.bbox[3]) * 0.5 >= cand_cut]
                if t_part and b_part and (
                    _find_best_gap_cut(t_part, 0, x_min_gap) is not None
                    or _find_best_gap_cut(b_part, 0, x_min_gap) is not None
                ):
                    ycut = cand_cut
        if ycut is not None:
            top = [ln for ln in lines if (ln.bbox[1] + ln.bbox[3]) * 0.5 < ycut]
            bot = [ln for ln in lines if (ln.bbox[1] + ln.bbox[3]) * 0.5 >= ycut]
            if top and bot:
                out: list[list[_TextLine]] = []
                out.extend(_xy_cut_lines(top, median_fs, v_dividers, rtl=rtl, prefer_x=True))
                out.extend(_xy_cut_lines(bot, median_fs, v_dividers, rtl=rtl, prefer_x=True))
                return out
        return None

    if prefer_x:
        res = try_x_cut() or try_y_cut()
    else:
        res = try_y_cut() or try_x_cut()
    return res if res is not None else [sorted(lines, key=lambda ln: (ln.bbox[1], ln.bbox[0]))]


def _horiz_overlap_ratio(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ov = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    min_w = max(min(a[2] - a[0], b[2] - b[0]), 1.0)
    return ov / min_w


def _rgb_dist(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _first_word_width(line: _TextLine, fs: float) -> float:
    """Measure visual width of the leading token on `line` for hard-newline wrap testing."""
    started = False
    x0 = line.bbox[0]
    x1 = x0
    for ch in line.chars:
        if ch.char.isspace():
            if started:
                break
            continue
        if not started:
            x0 = ch.src_bbox[0]
            x1 = ch.src_bbox[2]
            started = True
        else:
            x1 = max(x1, ch.src_bbox[2])
    if started and x1 > x0:
        return x1 - x0
    first_tok = line.text.strip().split(" ", 1)[0] if line.text.strip() else ""
    return len(first_tok) * fs * 0.55


def _should_merge_lines(
    prev: _TextLine,
    curr: _TextLine,
    col_width: float,
    fs_tol: float = 1.5,
    color_tol: float = 35.0,
    row_siblings: Optional[list[_TextLine]] = None,
    vr_label: Optional[str] = None,
    profile: Optional[PageLayoutProfile] = None,
) -> bool:
    if prev.table_cell_ref != curr.table_cell_ref:
        return False
    if abs(prev.rotation - curr.rotation) > 3.0 or abs(prev.rotation) >= 4.0 or abs(curr.rotation) >= 4.0:
        return False
    in_vision_prose = (vr_label in _VISION_PROSE_LABELS) and (
        profile is None or profile.allow_vision_prose_cohesion
    )
    max_dy_mult = profile.prose_dy_mult if (profile is not None and in_vision_prose) else 0.85
    max_bl_mult = profile.prose_baseline_mult if (profile is not None and in_vision_prose) else 1.60
    short_line_ratio = profile.prose_short_line_ratio if profile is not None else 0.72
    eff_col_w = max(col_width, prev.bbox[2] - prev.bbox[0])
    prev_w = prev.bbox[2] - prev.bbox[0]
    curr_w = curr.bbox[2] - curr.bbox[0]
    fs = max(prev.font_size, curr.font_size, 6.0)
    dy = curr.bbox[1] - prev.bbox[3]
    if dy < -fs * 0.4 or dy > fs * max_dy_mult:
        # Also check baseline-to-baseline <= max_bl_mult * fs
        if (curr.baseline_y - prev.baseline_y) > max_bl_mult * fs or (curr.baseline_y - prev.baseline_y) < 0.3 * fs:
            return False
    if abs(prev.font_size - curr.font_size) > fs_tol:
        return False
    if _rgb_dist(prev.fill_rgb, curr.fill_rgb) > color_tol:
        prev_has_curr = (
            sum(1 for c in prev.chars if not c.char.isspace() and _rgb_dist(c.fill_rgb, curr.fill_rgb) <= color_tol) >= 2
        )
        curr_has_prev = (
            sum(1 for c in curr.chars if not c.char.isspace() and _rgb_dist(c.fill_rgb, prev.fill_rgb) <= color_tol) >= 2
        )
        if in_vision_prose:
            style_ok = abs(prev.font_size - curr.font_size) <= 0.6 and (
                prev.is_bold == curr.is_bold or vr_label in ("figure_title", "table_caption")
            )
            if not style_ok:
                return False
            is_standalone_subhead = (
                not (prev_has_curr or curr_has_prev)
                and bool(_SENTENCE_END_RE.search(prev.text))
                and curr_w < eff_col_w * 0.65
                and not curr.text.lstrip().startswith(("(", "[", "http", "www.", "doi:"))
                and not _SENTENCE_END_RE.search(curr.text)
            )
            if is_standalone_subhead:
                return False
        else:
            # Allow a continuation prose line whose long inline citation link dominates its majority RGB
            # to stay merged with adjacent lines sharing the same prose font/size/weight/edge and color.
            same_prose_style = (
                prev.font_family == curr.font_family
                and abs(prev.font_size - curr.font_size) <= 0.35
                and prev.is_bold == curr.is_bold
                and abs(prev.bbox[0] - curr.bbox[0]) <= 4.0
            )
            if not same_prose_style:
                return False
            if not (prev_has_curr or curr_has_prev):
                return False
    if _horiz_overlap_ratio(prev.bbox, curr.bbox) < 0.60:
        # Allow centered multi-line headings if their X centers match closely
        c_prev = (prev.bbox[0] + prev.bbox[2]) * 0.5
        c_curr = (curr.bbox[0] + curr.bbox[2]) * 0.5
        indent_tail = (
            in_vision_prose
            and 0.0 < (prev.bbox[0] - curr.bbox[0]) <= fs * 3.5
            and curr.bbox[2] <= prev.bbox[2] + 4.0
            and prev_w >= eff_col_w * 0.60
        )
        if abs(c_prev - c_curr) > fs * 1.2 and not indent_tail:
            return False
    curr_s = curr.text.strip()
    prev_s = prev.text.strip()
    # Keep independent centered letterhead lines separate (e.g. "SYRACUSE UNIVERSITY" /
    # "Office of the Registrar" / "Academic Transcript") instead of flattening into one
    # space-joined title block that wraps awkwardly mid-word after translation.
    c_prev = (prev.bbox[0] + prev.bbox[2]) * 0.5
    c_curr = (curr.bbox[0] + curr.bbox[2]) * 0.5
    if (
        (vr_label in ("doc_title", "title", "header") or fs >= 12.0)
        and abs(c_prev - c_curr) <= fs * 0.75
        and abs(prev.bbox[0] - curr.bbox[0]) >= 3.0
        and abs(prev.bbox[2] - curr.bbox[2]) >= 3.0
        and prev_s
        and curr_s
        and len(prev_s) <= 36
        and len(curr_s) <= 36
    ):
        prev_alpha = [ch for ch in prev_s if ch.isalpha()]
        prev_all_caps = len(prev_alpha) >= 4 and prev_s == prev_s.upper()
        curr_has_lower = any(ch.islower() for ch in curr_s)
        if prev_all_caps and curr_has_lower and not prev_s.endswith(("-", "—", "–", ",", ":")):
            return False
        _minor_words = frozenset({"of", "the", "and", "for", "to", "in", "on", "at", "by", "de", "del", "la", "des", "der", "und"})
        prev_words = [w.strip(".,;:()[]") for w in prev_s.split() if w.strip(".,;:()[]")]
        curr_words = [w.strip(".,;:()[]") for w in curr_s.split() if w.strip(".,;:()[]")]
        prev_open_tail = bool(
            prev_s.endswith((",", "-", "—", "–", "&", "/", ":"))
            or (prev_words and prev_words[-1].lower() in _minor_words)
        )
        curr_title_case = bool(
            curr_words
            and curr_words[0][0].isupper()
            and all(w[0].isupper() for w in curr_words if w.lower() not in _minor_words and w[0].isalpha())
        )
        if not prev_open_tail and curr_title_case and not _SENTENCE_END_RE.search(prev_s):
            return False
    if _LIST_START_RE.match(curr_s):
        return False
    if _ALPHA_DOT_LIST_RE.match(curr_s) and (
        _SENTENCE_END_RE.search(prev.text)
        or _ALPHA_DOT_LIST_RE.match(prev_s)
        or _LIST_START_RE.match(prev_s)
    ):
        return False
    if prev_s.endswith((":", "：")) and prev_w < eff_col_w * 0.78:
        return False
    if _SPEC_KEY_RE.match(curr_s) and (
        _SPEC_KEY_RE.match(prev_s) or prev_w < eff_col_w * 0.85 or curr_s.endswith((":", "："))
    ):
        return False
    if row_siblings:
        curr_h = max(curr.bbox[3] - curr.bbox[1], 1.0)
        for sib in row_siblings:
            if sib is curr or sib is prev or sib.bbox[2] > curr.bbox[0] - 4.0:
                continue
            sib_h = max(sib.bbox[3] - sib.bbox[1], 1.0)
            ov_curr = min(curr.bbox[3], sib.bbox[3]) - max(curr.bbox[1], sib.bbox[1])
            if ov_curr < 0.45 * min(curr_h, sib_h):
                continue
            sib_w = sib.bbox[2] - sib.bbox[0]
            if sib_w >= 160.0:
                continue
            sib_s = sib.text.strip()
            ov_prev = max(0.0, min(prev.bbox[3], sib.bbox[3]) - max(prev.bbox[1], sib.bbox[1]))
            sib_cy = (sib.bbox[1] + sib.bbox[3]) * 0.5
            prev_cy = (prev.bbox[1] + prev.bbox[3]) * 0.5
            curr_cy = (curr.bbox[1] + curr.bbox[3]) * 0.5
            if abs(sib_cy - curr_cy) < abs(sib_cy - prev_cy) * 0.65 and ov_prev < ov_curr * 0.65:
                if sib_s.endswith((":", "：")) or _SPEC_KEY_RE.match(sib_s) or prev_w < eff_col_w * 0.85:
                    return False
    if _SENTENCE_END_RE.search(prev.text) and prev_w < eff_col_w * short_line_ratio:
        return False
    # Preserve line breaks in short structured address / header stacks (e.g. recipient address blocks).
    if (
        vr_label not in ("title", "doc_title", "paragraph_title")
        and abs(prev.bbox[0] - curr.bbox[0]) <= 6.0
        and len(prev_s) <= 30
        and not prev_s.endswith(("-", ",", ";"))
        and not _SENTENCE_END_RE.search(prev_s)
        and curr_s
    ):
        starts_postal_or_num = bool(re.match(r"^\d{4,6}\s+[A-Z\u00c0-\u00de]", curr_s))
        both_short_entries = (
            len(prev_s.split()) <= 2
            and len(curr_s.split()) <= 3
            and len(prev_s) <= 22
            and len(curr_s) <= 26
            and prev_s[0].isupper()
            and curr_s[0].isupper()
            and (any(ch.isdigit() for ch in curr_s) or prev_w < eff_col_w * 0.72)
        )
        if starts_postal_or_num or both_short_entries:
            return False
    if abs(prev.bbox[0] - curr.bbox[0]) <= fs * 1.2 and prev_w < eff_col_w * short_line_ratio:
        mid_sentence_cont = (
            in_vision_prose
            and not _SENTENCE_END_RE.search(prev.text)
            and not prev_s.endswith((":", "："))
            and bool(curr_s)
            and (curr_s[0].islower() or _cjk_like(curr_s[0]))
        )
        if not mid_sentence_cont:
            first_word_w = _first_word_width(curr, fs)
            if prev_w + first_word_w + fs * 0.6 < eff_col_w * 0.88:
                return False
    return True


def _join_lines_text(lines: list[_TextLine]) -> str:
    if not lines:
        return ""
    out = lines[0].text
    for ln in lines[1:]:
        nxt = ln.text
        if out.endswith(("-", "\xad", "\x02")) and len(out) >= 2 and out[-2].isalpha() and nxt and nxt[0].isalpha():
            out = out[:-1] + nxt
        elif out and nxt and out[-1].isascii() and out[-1].isalnum() and nxt[0].isascii() and nxt[0].isalnum():
            out = out + " " + nxt
        else:
            out = out + nxt
    # 孤立代理项（符号字体 / 拆分的 UTF-16 代理对）会让后续 IR JSON 序列化整体失败，
    # 在这里一次性合并/替换，保证 block 文本始终是合法 Unicode。
    # 私有区码位（Symbol/Wingdings 的 U+F0xx 项目符号）不是字符，任何正文字体都画不出，
    # 会渲染成豆腐块，同样在这里还原成真实字符。
    return normalize_pua(sanitize_text(out.replace("\x02", "-").replace("\xad", "")))


def _chars_to_op_refs(chars: list[CharMap]) -> list[StreamOpRef]:
    by_op: dict[tuple[str, int], list[TJSliceItem]] = {}
    for ch in chars:
        if ch.op_index >= 0 and not ch.is_ligature_extra:
            key = (ch.stream_id, ch.op_index)
            by_op.setdefault(key, []).append(
                TJSliceItem(
                    elem_index=ch.elem_index,
                    code_index=ch.code_index,
                    bytes_per_char=ch.bytes_per_char,
                    code=ch.code,
                    width_raw=ch.width_raw,
                    em_scale=ch.em_scale,
                )
            )
        for extra in getattr(ch, "extra_op_refs", ()) or ():
            if extra.tj_slice:
                for op_idx in extra.op_indices:
                    by_op.setdefault((extra.stream_id, op_idx), []).extend(extra.tj_slice)
    refs: list[StreamOpRef] = []
    for (sid, op_idx), slices in by_op.items():
        refs.append(StreamOpRef(stream_id=sid, op_indices=[op_idx], tj_slice=slices))
    return refs


def _infer_align(lines: list[_TextLine], col_x0: float, col_x1: float) -> str:
    if len(lines) < 1:
        return "left"
    col_w = max(col_x1 - col_x0, 1.0)
    b0 = min(ln.bbox[0] for ln in lines)
    b1 = max(ln.bbox[2] for ln in lines)
    left_margin = abs(b0 - col_x0)
    right_margin = abs(col_x1 - b1)
    if abs(left_margin - right_margin) <= col_w * 0.10 and left_margin >= col_w * 0.12:
        return "center"
    if right_margin <= 8.0 and left_margin > col_w * 0.20:
        return "right"
    if len(lines) >= 2:
        ws = [ln.bbox[2] - ln.bbox[0] for ln in lines]
        cxs = [(ln.bbox[0] + ln.bbox[2]) * 0.5 for ln in lines]
        x0s = [ln.bbox[0] for ln in lines]
        max_w = max(ws)
        min_w = min(ws)
        med_cx = statistics.median(cxs)
        if (
            max_w > 0
            and min_w <= max_w * 0.80
            and max(abs(c - med_cx) for c in cxs) <= max_w * 0.08
            and (max(x0s) - min(x0s)) >= max_w * 0.10
        ):
            return "center"
    return "left"


# ---------------------------------------------------------------------------
# W4-1 (G5): inline rich-text span extraction
# ---------------------------------------------------------------------------

_SPAN_COLOR_TOL = 35.0
_SPAN_MAX_DEVIATIONS = 8
_SPAN_MIN_DISTINCT = 2


def _cjk_like(ch: str) -> bool:
    """True for CJK ideographs, kana, hangul and CJK punctuation (i.e. vertical-capable scripts)."""
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0xF900 <= code <= 0xFAFF
        or 0x3040 <= code <= 0x30FF
        or 0x31F0 <= code <= 0x31FF
        or 0xAC00 <= code <= 0xD7AF
        or 0x1100 <= code <= 0x11FF
        or 0x3000 <= code <= 0x303F
        or 0xFF00 <= code <= 0xFF60
        or 0xFFE0 <= code <= 0xFFE6
    )


# A space between two ideographs is never word separation in CJK: typesetters insert it to
# stretch a display title, and Word/WPS exports carry it over. Keeping it printed
# "检 验 报 告" / "《绿茶 第 1 部分》" into the translated page.
_INTER_CJK_SPACE_RE = re.compile(r"(?<=[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF])[ \t]+(?=[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF])")


def _normalize_cjk_spacing(text: str) -> str:
    """Drop spaces that sit between two CJK ideographs (letter-spacing artifacts)."""
    if not text:
        return text
    return _INTER_CJK_SPACE_RE.sub("", text)


def _char_offsets_in_text(lines: list[_TextLine], raw_text: str) -> dict[int, int]:
    """Map id(CharMap) -> character index in `raw_text` for a block's characters."""
    out: dict[int, int] = {}
    cursor = 0
    for ln in lines:
        for ch in ln.chars:
            c = ch.char
            if not c or c == "\xad":
                continue
            probe = "-" if c == "\x02" else c
            if probe.isspace():
                continue
            pos = raw_text.find(probe, cursor)
            if pos < 0:
                pos = cursor
            out[id(ch)] = pos
            cursor = pos + 1
    return out


def _style_key(ch: CharMap) -> tuple[bool, bool, tuple[int, int, int]]:
    rgb = tuple(int(v) for v in (ch.fill_rgb or (0, 0, 0)))[:3]
    return (bool(ch.is_bold), bool(ch.is_italic), (rgb[0], rgb[1], rgb[2]))  # type: ignore[return-value]


def _extract_inline_spans(
    lines: list[_TextLine],
    all_chars: list[CharMap],
    raw_text: str,
    default_bold: bool,
    default_italic: bool,
    default_rgb: tuple[int, int, int],
) -> list[dict[str, Any]]:
    """Enumerate contiguous style runs; return [] unless the block genuinely mixes >= 2 styles.

    A run is a maximal stretch of characters sharing (bold, italic, colour) where colour equality
    is Euclidean distance < 35 from the run seed, so anti-aliased colour jitter never fragments a
    run. Intervening whitespace is absorbed into the current run, so a bold keyword is never split
    into two spans by its trailing space.

    Red line (Section 0): a paragraph whose characters all share the block's main style MUST keep
    `spans == []` -- no `<sN>` markers are ever injected for single-style text.
    """
    if not all_chars or not raw_text:
        return []
    offsets = _char_offsets_in_text(lines, raw_text)
    if not offsets:
        return []

    ordered: list[tuple[int, CharMap]] = []
    for ln in lines:
        for ch in ln.chars:
            pos = offsets.get(id(ch))
            if pos is not None:
                ordered.append((pos, ch))
    if not ordered:
        return []
    ordered.sort(key=lambda t: t[0])

    runs: list[tuple[int, int, tuple[bool, bool, tuple[int, int, int]]]] = []
    run_start = ordered[0][0]
    prev_pos = ordered[0][0]
    run_style = _style_key(ordered[0][1])
    seed_rgb = run_style[2]

    for pos, ch in ordered[1:]:
        key = _style_key(ch)
        same = (
            key[0] == run_style[0]
            and key[1] == run_style[1]
            and _rgb_dist(key[2], seed_rgb) < _SPAN_COLOR_TOL
        )
        if same:
            prev_pos = pos
            continue
        runs.append((run_start, prev_pos + 1, run_style))
        run_start = pos
        prev_pos = pos
        run_style = key
        seed_rgb = key[2]
    runs.append((run_start, prev_pos + 1, run_style))

    def _is_default(style: tuple[bool, bool, tuple[int, int, int]]) -> bool:
        return (
            style[0] == default_bold
            and style[1] == default_italic
            and _rgb_dist(style[2], default_rgb) < _SPAN_COLOR_TOL
        )

    distinct = {(st[0], st[1], st[2]) for s, e, st in runs if e > s}
    deviations = [r for r in runs if r[1] > r[0] and not _is_default(r[2])]
    if len(distinct) < _SPAN_MIN_DISTINCT or not (1 <= len(deviations) <= _SPAN_MAX_DEVIATIONS):
        return []

    cmyk_by_pos: dict[int, list[float]] = {}
    for pos, ch in ordered:
        if ch.fill_cmyk:
            cmyk_by_pos[pos] = [round(float(v), 4) for v in ch.fill_cmyk]

    spans: list[dict[str, Any]] = []
    for idx, (s, e, st) in enumerate(runs):
        if e <= s:
            continue
        spans.append(
            {
                "id": idx,
                "src_start": s,
                "src_end": e,
                "is_bold": bool(st[0]),
                "is_italic": bool(st[1]),
                "color_rgb": [int(st[2][0]), int(st[2][1]), int(st[2][2])],
                "color_cmyk": cmyk_by_pos.get(s),
                "is_default": _is_default(st),
            }
        )
    return spans


def _make_block(
    page_index: int,
    block_idx: int,
    lines: list[_TextLine],
    col_x0: float,
    col_x1: float,
    cell: Optional[TableCell],
    page_median_fs: float,
    cell_multi: bool = False,
    next_y0: Optional[float] = None,
) -> BlockIR:
    all_chars = [ch for ln in lines for ch in ln.chars]

    # Unmapped glyph audit: chars whose content-stream operator could not be bound
    # (op_index < 0) can never be removed from clean_base.pdf, so translating them
    # would silently overlay the translation on top of the surviving original glyphs.
    block_warnings: list[str] = []
    unmapped_lock = False
    mapped_total = [c for c in all_chars if c.char and not c.char.isspace() and not c.is_ligature_extra]
    if mapped_total:
        unmapped_cnt = sum(1 for c in mapped_total if c.op_index < 0)
        if unmapped_cnt > 0:
            block_warnings.append(WARN_UNMAPPED_STREAM_OPS)
            if unmapped_cnt / max(len(mapped_total), 1) >= 0.30:
                unmapped_lock = True

    x0 = min(ln.bbox[0] for ln in lines)
    y0 = min(ln.bbox[1] for ln in lines)
    x1 = max(ln.bbox[2] for ln in lines)
    y1 = max(ln.bbox[3] for ln in lines)
    src_bbox = [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)]

    align = _infer_align(lines, col_x0, col_x1)
    if cell is not None:
        pt, pr, pb, pl = cell.padding
        if not cell_multi:
            lx0 = min(x0, cell.bbox[0] + pl)
            ly0 = min(y0, cell.bbox[1] + pt)
            lx1 = max(x1, cell.bbox[2] - pr)
            ly1 = max(y1, cell.bbox[3] - pb)
        else:
            lx0 = max(cell.bbox[0] + pl, x0) if align != "center" else cell.bbox[0] + pl
            ly0 = y0
            lx1 = max(x1, cell.bbox[2] - pr)
            max_y1 = cell.bbox[3] - pb
            if next_y0 is not None:
                max_y1 = min(max_y1, max(y1, next_y0 - 2.0))
            ly1 = max(y1, max_y1)
            ly1 = max(ly1, ly0 + max(y1 - y0, 4.0))
        if cell.bbox[2] - 1.0 > lx0 + 8.0:
            lx1 = min(lx1, cell.bbox[2] - 1.0)
        layout_bbox = [round(lx0, 2), round(ly0, 2), round(lx1, 2), round(ly1, 2)]
    else:
        lx0 = col_x0 if align == "center" else x0
        lx1 = max(x1, col_x1)
        layout_bbox = [round(lx0, 2), round(y0, 2), round(lx1, 2), round(y1, 2)]

    rep = lines[0]
    fs = statistics.median(ln.font_size for ln in lines)
    lh = 1.2
    if len(lines) >= 2:
        dy_med = statistics.median(lines[i + 1].baseline_y - lines[i].baseline_y for i in range(len(lines) - 1))
        if fs > 0 and 0.9 <= (dy_med / fs) <= 2.2:
            lh = round(dy_med / fs, 3)

    btype = "table_cell" if cell is not None else "paragraph"
    if cell is None and fs >= page_median_fs * 1.25 and len(lines) <= 3:
        btype = "title"

    raw_text = _join_lines_text(lines)
    blk_rgb = rep.fill_rgb
    blk_cmyk = rep.fill_cmyk
    if len(lines) >= 2:
        blk_nws = [c for c in all_chars if not c.char.isspace()]
        if blk_nws:
            blk_rgb = Counter(c.fill_rgb for c in blk_nws).most_common(1)[0][0]
            blk_rgb_rep = next((c for c in blk_nws if c.fill_rgb == blk_rgb), None)
            if blk_rgb_rep is not None:
                blk_cmyk = blk_rgb_rep.fill_cmyk
    blk_is_bold = rep.is_bold
    if not all_chars and len(lines) >= 2:
        total_w = sum(max(len(ln.text.strip()), 1) for ln in lines)
        bold_w = sum(max(len(ln.text.strip()), 1) for ln in lines if ln.is_bold)
        blk_is_bold = bold_w > total_w * 0.5
    style = BlockStyle(
        original_font_name=rep.font_name,
        font_family=rep.font_family,  # type: ignore[arg-type]
        is_bold=blk_is_bold,
        is_italic=rep.is_italic,
        font_size=round(fs, 2),
        color_rgb=list(blk_rgb),
        color_cmyk=list(blk_cmyk) if blk_cmyk else None,
        align=align,  # type: ignore[arg-type]
        valign="middle" if (cell is not None and not cell_multi) else "top",
        line_height=lh,
    )
    # G5: inline rich-text spans. `raw_src_text` stays pure text (Pass 4 guards parse it directly),
    # and single-style paragraphs keep `spans == []` so no existing behaviour changes.
    spans = _extract_inline_spans(
        lines,
        all_chars,
        raw_text,
        default_bold=bool(rep.is_bold),
        default_italic=bool(rep.is_italic),
        default_rgb=(int(blk_rgb[0]), int(blk_rgb[1]), int(blk_rgb[2])),
    )
    blk_rotation = round(lines[0].rotation, 1) if (len(lines) == 1 and abs(lines[0].rotation) >= 4.0) else 0.0
    return BlockIR(
        id=f"p{page_index}_b{block_idx}",
        source_layer="vector_text",
        block_type=btype,  # type: ignore[arg-type]
        table_cell_ref=cell.cell_id if cell else None,
        reading_order=block_idx,
        src_bbox=src_bbox,
        layout_bbox=layout_bbox,
        rotation=blk_rotation,
        stream_op_refs=_chars_to_op_refs(all_chars),
        raw_src_text=raw_text,
        src_text=raw_text,
        style=style,
        spans=spans,
        warnings=block_warnings,
        base_locked=unmapped_lock,
        locked=unmapped_lock,
    )


def _detect_and_expand_right_aligned_columns(blocks: list[BlockIR]) -> None:
    """Detect right-aligned label columns (shared x1, varying x0) and borrow leftward space safely."""
    cands = [
        b
        for b in blocks
        if not b.locked
        and b.table_cell_ref is None
        and not b.writing_mode == "vertical"
        and (b.src_bbox[3] - b.src_bbox[1]) < max(b.style.font_size * 2.2, 18.0)
        and (b.src_bbox[2] - b.src_bbox[0]) < 220.0
    ]
    if len(cands) < 4:
        return
    cands.sort(key=lambda b: b.src_bbox[2])
    clusters: list[list[BlockIR]] = [[cands[0]]]
    for b in cands[1:]:
        if abs(b.src_bbox[2] - clusters[-1][-1].src_bbox[2]) <= 3.5:
            clusters[-1].append(b)
        else:
            clusters.append([b])

    for grp in clusters:
        if len(grp) < 4:
            continue
        x0s = [b.src_bbox[0] for b in grp]
        x1s = [b.src_bbox[2] for b in grp]
        # Chained clustering (3.5pt hops) can drift into a loose 6pt+ band of unrelated lines; a
        # genuinely right-aligned column shares one tight right edge.
        if (max(x1s) - min(x1s)) > 3.5:
            continue
        med_x0 = statistics.median(x0s)
        mad_x0 = statistics.median(abs(x - med_x0) for x in x0s)
        if (max(x0s) - min(x0s)) < 12.0 or statistics.pstdev(x0s) < 6.0 or mad_x0 < 4.0:
            continue
        # A genuine right-aligned label column is ragged on the LEFT. If most members actually share
        # one left edge they are ordinary left-aligned lines (list items, headings, contact rows)
        # whose right edges merely coincide -- forcing "right" + a shared x1 would squeeze them.
        left_edge_mode = max(sum(1 for y in x0s if abs(y - x) <= 4.0) for x in x0s)
        if left_edge_mode / len(grp) >= 0.5:
            continue
        col_min_x0 = min(x0s)
        anchor_x1 = max(b.src_bbox[2] for b in grp)
        for b in grp:
            b.style.align = "right"
            safe_x0 = min(b.layout_bbox[0], col_min_x0)
            for o in blocks:
                if o.id == b.id:
                    continue
                if min(b.layout_bbox[3], o.layout_bbox[3]) - max(b.layout_bbox[1], o.layout_bbox[1]) > 1.0:
                    if o.src_bbox[2] <= b.src_bbox[0] + 1.0:
                        safe_x0 = max(safe_x0, o.src_bbox[2] + 4.0)
            b.layout_bbox[0] = round(min(b.src_bbox[0], safe_x0), 2)
            b.layout_bbox[2] = round(anchor_x1, 2)


def _resolve_block_overlaps(blocks: list[BlockIR]) -> None:
    """Prevent blocks from overlapping horizontally or vertically via layout_bbox."""
    active = [b for b in blocks if not b.locked]
    active.sort(key=lambda b: (b.layout_bbox[1], b.layout_bbox[0]))
    for _ in range(2):
        for i, b1 in enumerate(active):
            x0, y0, x1, y1 = b1.layout_bbox
            for j in range(i + 1, len(active)):
                b2 = active[j]
                ox0, oy0, ox1, oy1 = b2.layout_bbox
                if oy0 > y1 + 1.0:
                    break
                if bbox_iou((x0, y0, x1, y1), (ox0, oy0, ox1, oy1)) <= 0.02:
                    continue
                ov_y = min(y1, oy1) - max(y0, oy0)
                min_h = max(min(y1 - y0, oy1 - oy0), 1.0)
                ov_x = min(x1, ox1) - max(x0, ox0)
                w1 = max(b1.src_bbox[2] - b1.src_bbox[0], 1.0)
                w2 = max(b2.src_bbox[2] - b2.src_bbox[0], 1.0)
                c1x = (b1.src_bbox[0] + b1.src_bbox[2]) * 0.5
                c2x = (b2.src_bbox[0] + b2.src_bbox[2]) * 0.5
                left, right = (b1, b2) if c1x <= c2x else (b2, b1)
                is_side_by_side = (left.src_bbox[2] <= right.src_bbox[0] + 4.0) or (
                    ov_x < min(w1, w2) * 0.55 and abs(c1x - c2x) > 0.25 * max(w1, w2)
                )
                if ov_y > min_h * 0.50 and is_side_by_side:
                    if left.src_bbox[2] <= right.src_bbox[0]:
                        mid = (left.src_bbox[2] + right.src_bbox[0]) * 0.5
                        left.layout_bbox[2] = round(min(left.layout_bbox[2], mid - 0.8), 2)
                        right.layout_bbox[0] = round(max(right.layout_bbox[0], mid + 0.8), 2)
                    else:
                        src_w = max(left.src_bbox[2] - left.src_bbox[0], 10.0)
                        min_w = min(src_w, max(left.style.font_size * 4.0, 18.0))
                        left.layout_bbox[2] = round(
                            min(left.layout_bbox[2], max(left.layout_bbox[0] + min_w, right.src_bbox[0] - 1.0)), 2
                        )
                    x0, y0, x1, y1 = b1.layout_bbox
                elif y0 < oy0 - 0.5 and y1 > oy0 - 1.0:
                    y1 = max(y0 + max(b1.style.font_size * 0.9, 6.0), oy0 - 1.5)
                    b1.layout_bbox[3] = round(y1, 2)

    # Strict final anti-overlap clamp across all unlocked pairs (handles small/wide low-IoU overlaps)
    active.sort(key=lambda b: (b.layout_bbox[1], b.layout_bbox[0]))
    for i, b1 in enumerate(active):
        x0, y0, x1, y1 = b1.layout_bbox
        for j in range(i + 1, len(active)):
            b2 = active[j]
            ox0, oy0, ox1, oy1 = b2.layout_bbox
            if oy0 >= y1 - 1.0:
                break
            ov_x = min(x1, ox1) - max(x0, ox0)
            ov_y = min(y1, oy1) - max(y0, oy0)
            if ov_x <= 1.5 or ov_y <= 1.5:
                continue
            min_h = max(min(y1 - y0, oy1 - oy0), 1.0)
            w1 = max(b1.src_bbox[2] - b1.src_bbox[0], 1.0)
            w2 = max(b2.src_bbox[2] - b2.src_bbox[0], 1.0)
            c1x = (b1.src_bbox[0] + b1.src_bbox[2]) * 0.5
            c2x = (b2.src_bbox[0] + b2.src_bbox[2]) * 0.5
            left, right = (b1, b2) if c1x <= c2x else (b2, b1)
            is_side_by_side = (left.src_bbox[2] <= right.src_bbox[0] + 4.0) or (
                ov_x < min(w1, w2) * 0.55 and abs(c1x - c2x) > 0.25 * max(w1, w2)
            )
            if ov_y > min_h * 0.45 and is_side_by_side:
                # Only clamp horizontally when source text is genuinely side-by-side
                if left.src_bbox[2] <= right.src_bbox[0] + 2.0:
                    new_rx0 = right.layout_bbox[0]
                    if left.layout_bbox[2] > new_rx0 - 1.0:
                        floor_x1 = max(left.layout_bbox[0] + 8.0, left.src_bbox[2])
                        left.layout_bbox[2] = round(max(floor_x1, new_rx0 - 1.0), 2)
                    if left.layout_bbox[2] > right.layout_bbox[0] - 1.0:
                        ceil_x0 = min(right.layout_bbox[2] - 8.0, right.src_bbox[0])
                        right.layout_bbox[0] = round(min(ceil_x0, left.layout_bbox[2] + 1.0), 2)
                x0, y0, x1, y1 = b1.layout_bbox
            elif y0 < oy0 - 0.5:
                new_y1 = max(y0 + 6.0, oy0 - 1.0)
                if new_y1 < y1:
                    b1.layout_bbox[3] = round(new_y1, 2)
                    y1 = b1.layout_bbox[3]


def _enclosing_frame_x(
    reg: list[_TextLine],
    frame_boxes: list[tuple[float, float, float, float]],
) -> Optional[tuple[float, float]]:
    rx0 = min(ln.bbox[0] for ln in reg)
    ry0 = min(ln.bbox[1] for ln in reg)
    rx1 = max(ln.bbox[2] for ln in reg)
    ry1 = max(ln.bbox[3] for ln in reg)
    cx, cy = (rx0 + rx1) * 0.5, (ry0 + ry1) * 0.5
    best: Optional[tuple[float, float, float]] = None
    for fx0, fy0, fx1, fy1 in frame_boxes:
        if fx0 - 2.0 <= cx <= fx1 + 2.0 and fy0 - 2.0 <= cy <= fy1 + 2.0 and rx0 >= fx0 - 4.0 and rx1 <= fx1 + 4.0:
            area = (fx1 - fx0) * (fy1 - fy0)
            if best is None or area < best[0]:
                best = (area, fx0 + 4.0, fx1 - 4.0)
    return (best[1], best[2]) if best else None


def _cjk_strict_count(text: str) -> int:
    """Count vertically-typesettable CJK letters (ideographs, kana, hangul), excluding punctuation."""
    n = 0
    for ch in text:
        if not _cjk_like(ch):
            continue
        code = ord(ch)
        if 0x3000 <= code <= 0x303F or 0xFF00 <= code <= 0xFF60 or 0xFFE0 <= code <= 0xFFE6:
            continue
        n += 1
    return n


def _vertical_translation_enabled() -> bool:
    return os.getenv("FIDELPDF_TRANSLATE_VERTICAL", "1") != "0"


def _build_vertical_blocks(page_index: int, start_idx: int, vert_chars: list[CharMap]) -> list[BlockIR]:
    """Split rotated text into per-column blocks (G7).

    A column whose text is genuinely CJK (>= 3 CJK letters and >= 50% CJK) becomes a translatable
    vertical body column: unlocked, re-anchored to `rotation=0.0` so the typesetter can emit upright
    直排 glyphs, with right-to-left column ordering following traditional vertical reading. Every
    non-CJK rotated run (English watermarks, numeric serials in the margin) keeps the historical
    treatment required by Section 0: `rotation=90.0` and fully locked.
    """
    if not vert_chars:
        return []
    ordered = sorted(vert_chars, key=lambda c: (c.src_bbox[0] + c.src_bbox[2]) * 0.5)
    xbands: list[tuple[float, list[CharMap]]] = []
    for ch in ordered:
        cx = (ch.src_bbox[0] + ch.src_bbox[2]) * 0.5
        tol = max(ch.font_size * 0.6, 4.0)
        placed = False
        for i in range(len(xbands) - 1, max(-1, len(xbands) - 6), -1):
            bx, grp = xbands[i]
            if abs(cx - bx) <= tol:
                grp.append(ch)
                xbands[i] = ((bx * (len(grp) - 1) + cx) / len(grp), grp)
                placed = True
                break
        if not placed:
            xbands.append((cx, [ch]))

    allow_vertical = _vertical_translation_enabled()
    # Right-to-left column bands = traditional vertical reading direction.
    xbands.sort(key=lambda b: b[0], reverse=True)

    out: list[BlockIR] = []
    for _, grp in xbands:
        grp.sort(key=lambda c: c.src_bbox[1])
        non_ws = [c for c in grp if not c.char.isspace()] or grp
        txt = "".join(c.char for c in grp).strip()
        if not txt:
            continue
        bx = [
            round(min(c.src_bbox[0] for c in non_ws), 2),
            round(min(c.src_bbox[1] for c in non_ws), 2),
            round(max(c.src_bbox[2] for c in non_ws), 2),
            round(max(c.src_bbox[3] for c in non_ws), 2),
        ]
        rep = non_ws[0]
        fs = round(statistics.median(c.font_size for c in non_ws), 2)
        idx = start_idx + len(out)
        compact = "".join(c.char for c in non_ws if not c.char.isspace())
        cjk_n = _cjk_strict_count(compact)
        cjk_ratio = cjk_n / max(len(compact), 1)
        translatable = allow_vertical and cjk_n >= 3 and cjk_ratio >= 0.50

        out.append(
            BlockIR(
                id=f"p{page_index}_b{idx}",
                source_layer="vector_text",
                block_type="paragraph",
                reading_order=idx,
                src_bbox=bx,
                layout_bbox=list(bx),
                rotation=0.0 if translatable else 90.0,
                writing_mode="vertical",
                stream_op_refs=_chars_to_op_refs(grp),
                raw_src_text=txt,
                src_text=txt,
                style=BlockStyle(
                    original_font_name=rep.font_name,
                    font_family=rep.font_family,  # type: ignore[arg-type]
                    is_bold=rep.is_bold,
                    is_italic=rep.is_italic,
                    font_size=fs,
                    color_rgb=list(rep.fill_rgb),
                ),
                base_locked=not translatable,
                locked=not translatable,
            )
        )
    return out


def _apply_layer_metadata(
    blk: BlockIR,
    grp: list[_TextLine],
    source_layer: str,
    include_bg: bool,
    bg_map: Optional[dict[int, tuple[int, int, int]]],
) -> None:
    if source_layer == "vector_text":
        return
    blk.source_layer = source_layer  # type: ignore[assignment]
    blk.ocr_line_bboxes = [[round(v, 2) for v in ln.bbox] for ln in grp]
    if include_bg and bg_map:
        bgs = [bg_map[id(ln)] for ln in grp if id(ln) in bg_map]
        if bgs:
            blk.style.bg_color_rgb = [int(round(statistics.median(c[k] for c in bgs))) for k in range(3)]


def _emit_region_blocks(
    page_index: int,
    reg: list[_TextLine],
    free_lines: list[_TextLine],
    frame_boxes: list[tuple[float, float, float, float]],
    median_fs: float,
    blocks: list[BlockIR],
    vr_label: Optional[str] = None,
    vr_bbox: Optional[tuple[float, float, float, float]] = None,
    line_map: Optional[dict[int, list[_TextLine]]] = None,
    fs_tol: float = 1.5,
    color_tol: float = 35.0,
    source_layer: str = "vector_text",
    include_bg: bool = False,
    bg_map: Optional[dict[int, tuple[int, int, int]]] = None,
    profile: Optional[PageLayoutProfile] = None,
) -> None:
    if vr_label in _VISION_PROSE_LABELS and len(reg) > 1:
        gap_mult = profile.prose_row_gap_mult if profile is not None else 2.2
        reg = merge_same_row_lines(reg, _TextLine, max_gap_mult=gap_mult)
    col_x0 = min(ln.bbox[0] for ln in reg)
    col_x1 = max(ln.bbox[2] for ln in reg)
    frame_span = _enclosing_frame_x(reg, frame_boxes)
    col_w = max(col_x1 - col_x0, 20.0)
    groups: list[list[_TextLine]] = [[reg[0]]]
    for ln in reg[1:]:
        if _should_merge_lines(
            groups[-1][-1],
            ln,
            col_w,
            fs_tol=fs_tol,
            color_tol=color_tol,
            row_siblings=free_lines,
            vr_label=vr_label,
            profile=profile,
        ):
            groups[-1].append(ln)
        else:
            groups.append([ln])
    for gi, grp in enumerate(groups):
        gx0 = min(ln.bbox[0] for ln in grp)
        gx1 = max(ln.bbox[2] for ln in grp)
        gy0 = min(ln.bbox[1] for ln in grp)
        gy1 = max(ln.bbox[3] for ln in grp)
        is_centered_in_frame = False
        if frame_span is not None and len(grp) == 1:
            fx0, fx1 = frame_span
            fw = fx1 - fx0
            gcx, fcx = (gx0 + gx1) * 0.5, (fx0 + fx1) * 0.5
            has_y_sibling = any(
                ln not in grp
                and min(gy1, ln.bbox[3]) - max(gy0, ln.bbox[1]) > 1.0
                and ln.bbox[0] >= fx0 - 4.0
                and ln.bbox[2] <= fx1 + 4.0
                for ln in free_lines
            )
            if not has_y_sibling and fw > 0 and abs(gcx - fcx) <= fw * 0.08 and (gx1 - gx0) <= fw * 0.65:
                is_centered_in_frame = True
        if is_centered_in_frame and frame_span is not None:
            eff_x0, eff_x1 = frame_span
        else:
            eff_x0 = col_x0 if abs(gx0 - col_x0) <= 20.0 else gx0
            eff_x1 = frame_span[1] if (frame_span and col_x1 <= frame_span[1]) else col_x1
            for ln in free_lines:
                if ln not in grp and min(gy1, ln.bbox[3]) - max(gy0, ln.bbox[1]) > 1.5 and ln.bbox[0] >= gx1 - 1.0:
                    eff_x1 = min(eff_x1, max(gx1, ln.bbox[0] - 2.0))
        nxt_y0 = min(ln.bbox[1] for ln in groups[gi + 1]) if gi + 1 < len(groups) else None
        blk = _make_block(page_index, len(blocks) + 1, grp, eff_x0, eff_x1, None, median_fs, next_y0=nxt_y0)
        if vr_bbox is not None and not is_centered_in_frame:
            blk.layout_bbox[0] = round(max(blk.layout_bbox[0], min(blk.src_bbox[0], vr_bbox[0])), 2)
            blk.layout_bbox[2] = round(min(blk.layout_bbox[2], max(blk.src_bbox[2], vr_bbox[2])), 2)
        if vr_label is not None:
            if vr_label in LABEL_TO_BLOCK_TYPE:
                blk.block_type = LABEL_TO_BLOCK_TYPE[vr_label]  # type: ignore[assignment]
            if vr_label == "number" and _PAGE_NUM_RE.match(blk.raw_src_text.strip()):
                blk.base_locked = True
                blk.locked = True
        _apply_layer_metadata(blk, grp, source_layer, include_bg, bg_map)
        if line_map is not None:
            line_map[id(blk)] = list(grp)
        blocks.append(blk)


def _emit_borderless_table_blocks(
    page_index: int,
    slines: list[_TextLine],
    vr_bbox: tuple[float, float, float, float],
    median_fs: float,
    blocks: list[BlockIR],
    fs_tol: float = 1.5,
    color_tol: float = 35.0,
    source_layer: str = "vector_text",
    include_bg: bool = False,
    bg_map: Optional[dict[int, tuple[int, int, int]]] = None,
) -> None:
    for (cx0, cx1), col_lines in cluster_borderless_table_columns(slines, vr_bbox):
        ordered = sorted(col_lines, key=lambda ln: (ln.bbox[1], ln.bbox[0]))
        cw = max(cx1 - cx0, 15.0)
        col_min_x0 = min(ln.bbox[0] for ln in col_lines)
        col_max_x1 = max(ln.bbox[2] for ln in col_lines)
        left_aligned_cnt = sum(1 for ln in col_lines if abs(ln.bbox[0] - col_min_x0) <= 6.0)
        right_aligned_cnt = sum(1 for ln in col_lines if abs(ln.bbox[2] - col_max_x1) <= 6.0)
        col_align: Optional[str] = None
        if len(col_lines) >= 2:
            if right_aligned_cnt >= max(2, len(col_lines) * 0.5) and right_aligned_cnt > left_aligned_cnt:
                col_align = "right"
            elif left_aligned_cnt >= max(2, len(col_lines) * 0.5):
                col_align = "left"
        groups: list[list[_TextLine]] = [[ordered[0]]]
        for ln in ordered[1:]:
            prev = groups[-1][-1]
            vgap = ln.bbox[1] - prev.bbox[3]
            prev_w = prev.bbox[2] - prev.bbox[0]
            prev_s = prev.text.strip()
            curr_s = ln.text.strip()
            prev_is_num_or_amt = bool(
                prev_s and not any(ch.isalpha() for ch in prev_s) and any(ch.isdigit() for ch in prev_s)
            )
            curr_is_num_or_amt = bool(
                curr_s and not any(ch.isalpha() for ch in curr_s) and any(ch.isdigit() for ch in curr_s)
            )
            prev_is_short_caps_hdr = bool(
                prev_s
                and len(prev_s) <= 24
                and any(ch.isalpha() for ch in prev_s)
                and prev_s == prev_s.upper()
                and not prev_s.endswith("-")
                and (not curr_s or curr_s != curr_s.upper())
            )
            curr_is_structured_line = bool(
                re.match(r"^(?:\d{4}[年./-]\d{1,2}|\d{2}[./-]\d{2}|[A-Z]{2,}[A-Z0-9+/\-]{2,}\b)", curr_s)
            )
            # If the next line starts a new table record (has its own sibling cell in another column
            # on the same horizontal row, e.g. a date on the left or an amount on the right), never merge.
            ln_h = max(ln.bbox[3] - ln.bbox[1], 1.0)
            prev_h = max(prev.bbox[3] - prev.bbox[1], 1.0)
            has_own_row_sibling = any(
                sib is not ln
                and sib is not prev
                and (sib.bbox[2] <= ln.bbox[0] - 4.0 or sib.bbox[0] >= ln.bbox[2] + 4.0)
                and (min(ln.bbox[3], sib.bbox[3]) - max(ln.bbox[1], sib.bbox[1])) >= 0.45 * min(ln_h, max(sib.bbox[3] - sib.bbox[1], 1.0))
                and (min(prev.bbox[3], sib.bbox[3]) - max(prev.bbox[1], sib.bbox[1])) < 0.25 * min(prev_h, max(sib.bbox[3] - sib.bbox[1], 1.0))
                for sib in slines
            )
            looks_like_wrapped_prose = (
                not prev_is_num_or_amt
                and not curr_is_num_or_amt
                and not prev_is_short_caps_hdr
                and not curr_is_structured_line
                and not has_own_row_sibling
                and (
                    prev_w >= cw * 0.72
                    or prev_s.endswith("-")
                    or (bool(curr_s) and curr_s[0].islower())
                )
            )
            if (
                looks_like_wrapped_prose
                and _should_merge_lines(prev, ln, cw, fs_tol=fs_tol, color_tol=color_tol, row_siblings=slines)
                and vgap <= max(ln.font_size * 0.65, 4.0)
                and abs(ln.bbox[0] - prev.bbox[0]) <= ln.font_size * 2.0
            ):
                groups[-1].append(ln)
            else:
                groups.append([ln])
        for gi, grp in enumerate(groups):
            nxt_y0 = min(ln.bbox[1] for ln in groups[gi + 1]) if gi + 1 < len(groups) else None
            grp_x0 = min(ln.bbox[0] for ln in grp)
            # Do not let expanded inter-column whitespace (cx0 << grp_x0) trick _infer_align into "center".
            eff_cx0 = cx0 if (col_align == "right" or (grp_x0 - cx0) <= 10.0) else grp_x0
            blk = _make_block(page_index, len(blocks) + 1, grp, eff_cx0, cx1, None, median_fs, next_y0=nxt_y0)
            blk.block_type = "table_cell"
            if col_align == "left":
                blk.style.align = "left"
                blk.layout_bbox[0] = blk.src_bbox[0]
            elif col_align == "right":
                blk.style.align = "right"
                blk.layout_bbox[0] = round(min(blk.src_bbox[0], cx0), 2)
                blk.layout_bbox[2] = round(min(max(blk.src_bbox[2], col_max_x1), cx1), 2)
            else:
                if blk.style.align == "center" and (grp_x0 - cx0) > 10.0:
                    blk.style.align = "left"
                    blk.layout_bbox[0] = blk.src_bbox[0]
                blk.layout_bbox[2] = round(min(blk.layout_bbox[2], max(blk.src_bbox[2], cx1)), 2)
            _apply_layer_metadata(blk, grp, source_layer, include_bg, bg_map)
            blocks.append(blk)


def cluster_lines_into_blocks(
    lines: list[_TextLine],
    page_index: int,
    page_w: float,
    page_h: float,
    visual_regions: Optional[list[Any]] = None,
    source_layer: str = "ocr_image",
    include_bg: bool = False,
    bg_map: Optional[dict[int, tuple[int, int, int]]] = None,
    fs_tol: float = 2.5,
    color_tol: float = 70.0,
) -> list[BlockIR]:
    """Cluster pre-built `_TextLine` entries (e.g. OCR lines) via Pass 3 XY-Cut + vision fusion."""
    if not lines:
        return []
    median_fs = statistics.median(ln.font_size for ln in lines)
    profile = classify_page_archetype(visual_regions, [], page_size=(page_w, page_h))
    blocks: list[BlockIR] = []
    line_map: dict[int, list[_TextLine]] = {}

    if visual_regions:
        locked_groups, semantic_groups, unassigned = partition_lines_with_vision(
            lines,
            visual_regions,
            page_w,
            page_h,
            median_fs,
            lock_figure_text=(source_layer == "vector_text"),
        )
        for vr, llines in locked_groups:
            llines.sort(key=lambda ln: (ln.bbox[1], ln.bbox[0]))
            blk = _make_block(page_index, len(blocks) + 1, llines, vr.bbox[0], vr.bbox[2], None, median_fs)
            blk.block_type = "display_math" if vr.label == "display_formula" else "caption"  # type: ignore[assignment]
            blk.layout_bbox = list(blk.src_bbox)
            blk.base_locked = True
            blk.locked = True
            _apply_layer_metadata(blk, llines, source_layer, include_bg, bg_map)
            blocks.append(blk)
        for vr, slines in semantic_groups:
            if vr.label == "table":
                _emit_borderless_table_blocks(
                    page_index,
                    slines,
                    vr.bbox,
                    median_fs,
                    blocks,
                    fs_tol=fs_tol,
                    color_tol=color_tol,
                    source_layer=source_layer,
                    include_bg=include_bg,
                    bg_map=bg_map,
                )
            else:
                sub_regs = (
                    _xy_cut_lines(slines, median_fs, [], prefer_x=True)
                    if (vr.bbox[2] - vr.bbox[0]) > page_w * 0.50
                    else [sorted(slines, key=lambda ln: (ln.bbox[1], ln.bbox[0]))]
                )
                for sreg in sub_regs:
                    _emit_region_blocks(
                        page_index,
                        sreg,
                        lines,
                        [],
                        median_fs,
                        blocks,
                        vr_label=vr.label,
                        vr_bbox=vr.bbox,
                        line_map=line_map,
                        fs_tol=fs_tol,
                        color_tol=color_tol,
                        source_layer=source_layer,
                        include_bg=include_bg,
                        bg_map=bg_map,
                        profile=profile,
                    )
        for reg in _xy_cut_lines(unassigned, median_fs, [], prefer_x=True):
            _emit_region_blocks(
                page_index,
                reg,
                lines,
                [],
                median_fs,
                blocks,
                line_map=line_map,
                fs_tol=fs_tol,
                color_tol=color_tol,
                source_layer=source_layer,
                include_bg=include_bg,
                bg_map=bg_map,
                profile=profile,
            )
    else:
        for reg in _xy_cut_lines(lines, median_fs, [], prefer_x=True):
            _emit_region_blocks(
                page_index,
                reg,
                lines,
                [],
                median_fs,
                blocks,
                line_map=line_map,
                fs_tol=fs_tol,
                color_tol=color_tol,
                source_layer=source_layer,
                include_bg=include_bg,
                bg_map=bg_map,
            )

    blocks = _absorb_fragment_blocks(page_index, blocks, line_map, median_fs)
    if page_w > 0:
        _detect_centered_titles(blocks, page_w)
    blocks = sort_blocks_xy_order(blocks, median_fs)
    _resolve_block_overlaps(blocks)
    for idx, b in enumerate(blocks):
        b.id = f"p{page_index}_b{idx + 1}"
        b.reading_order = idx + 1
    return blocks


def _absorb_fragment_blocks(
    page_index: int,
    blocks: list[BlockIR],
    line_map: dict[int, list[_TextLine]],
    median_fs: float,
) -> list[BlockIR]:
    """Merge tiny fragment blocks lying inside a parent paragraph's src_bbox back into that parent."""
    parent_of = find_fragment_parents(blocks)
    parent_of = {f: p for f, p in parent_of.items() if id(blocks[f]) in line_map and id(blocks[p]) in line_map}
    if not parent_of:
        return blocks
    children: dict[int, list[int]] = {}
    for f, p in parent_of.items():
        children.setdefault(p, []).append(f)
    out: list[BlockIR] = []
    for i, blk in enumerate(blocks):
        if i in parent_of:
            continue
        if i not in children:
            out.append(blk)
            continue
        all_lines = list(line_map[id(blk)])
        for f in children[i]:
            all_lines.extend(line_map[id(blocks[f])])
        merged = merge_same_row_lines(all_lines, _TextLine)
        cx0 = min(ln.bbox[0] for ln in merged)
        cx1 = max(ln.bbox[2] for ln in merged)
        nb = _make_block(page_index, len(out) + 1, merged, cx0, max(cx1, blk.layout_bbox[2]), None, median_fs)
        nb.block_type = blk.block_type
        nb.source_layer = blk.source_layer
        if blk.source_layer != "vector_text":
            nb.ocr_line_bboxes = [[round(v, 2) for v in ln.bbox] for ln in merged]
            if blk.style.bg_color_rgb is not None:
                nb.style.bg_color_rgb = list(blk.style.bg_color_rgb)
        nb.layout_bbox[0] = round(min(nb.layout_bbox[0], blk.layout_bbox[0]), 2)
        nb.layout_bbox[2] = round(max(nb.layout_bbox[2], blk.layout_bbox[2]), 2)
        nb.reading_order = blk.reading_order
        line_map[id(nb)] = merged
        out.append(nb)
    for idx, b in enumerate(out):
        b.id = f"p{page_index}_b{idx + 1}"
    return out


def _detect_centered_titles(blocks: list[BlockIR], page_w: float) -> None:
    """Center standalone cover/section titles whose bbox sits squarely on the page centerline."""
    if page_w <= 0:
        return
    pcx = page_w * 0.5
    for b in blocks:
        if b.locked or b.table_cell_ref is not None or b.style.align != "left":
            continue
        bx0, by0, bx1, by1 = b.src_bbox
        bw = bx1 - bx0
        bh = by1 - by0
        if bw <= 0 or bw >= page_w * 0.85:
            continue
        if abs((bx0 + bx1) * 0.5 - pcx) > page_w * 0.05:
            continue
        # Never center a left-aligned form/card column field whose center happens to cross page_w/2
        # (e.g. ID-card fields to the right of a portrait photo sharing the same left margin x0).
        # Skip for explicit title/header blocks so a centered page header is never blocked by a table column below.
        if b.block_type not in ("title", "header"):
            same_left_non_centered = sum(
                1
                for o in blocks
                if o is not b
                and abs(o.src_bbox[0] - bx0) <= 5.0
                and abs((o.src_bbox[0] + o.src_bbox[2]) * 0.5 - pcx) > page_w * 0.06
            )
            if same_left_non_centered >= 2:
                continue
        has_y_sibling = any(
            o is not b
            and (min(by1, o.src_bbox[3]) - max(by0, o.src_bbox[1])) > min(bh, max(o.src_bbox[3] - o.src_bbox[1], 1.0)) * 0.35
            for o in blocks
        )
        if has_y_sibling:
            continue
        txt = (b.raw_src_text or "").strip()
        if not txt:
            continue
        if b.block_type == "paragraph" and (":" in txt or "：" in txt):
            continue
        fs = max(b.style.font_size, 1.0)
        is_title = b.block_type in ("title", "header") and len(txt) <= 60
        is_short_standalone = (
            bh <= fs * 2.2
            and len(txt) <= 40
            and not txt.endswith((".", "。"))
        )
        if is_title or is_short_standalone:
            b.style.align = "center"
            if b.block_type in ("title", "header") and bh > fs * 1.6:
                b.style.valign = "middle"


def rebuild_page_blocks(
    page_index: int,
    chars: list[CharMap],
    vectors: list[VectorSegment],
    rtl: bool = False,
    visual_regions: Optional[list[Any]] = None,
    page_size: Optional[tuple[float, float]] = None,
) -> tuple[list[TableGrid], list[BlockIR]]:
    """Run Pass 3 on a single page: vector tables, optional vision fusion, XY-Cut order, merge."""
    profile = classify_page_archetype(visual_regions, vectors, page_size=page_size)
    grids, frame_boxes = _detect_tables_with_vision(
        page_index, vectors, visual_regions, page_size=page_size, profile=profile
    )
    grid_v_divs = [(v.x0, v.y0, v.y1) for v in vectors if v.orientation == "V" and (v.y1 - v.y0) >= 12.0]
    vert_chars = [c for c in chars if getattr(c, "is_vertical", False)]
    horiz_chars = [c for c in chars if not getattr(c, "is_vertical", False)]

    lines = _build_lines_from_chars(horiz_chars, v_dividers=grid_v_divs)
    if not lines:
        return grids, _build_vertical_blocks(page_index, 1, vert_chars)
    cell_map: dict[str, TableCell] = {}
    cell_lines: dict[str, list[_TextLine]] = {}
    free_lines: list[_TextLine] = []

    canvas_boxes: list[tuple[float, float, float, float]] = []
    for grid in grids:
        for cell in grid.cells:
            is_canvas_cell = (
                page_size is not None
                and cell.colspan >= 3
                and (cell.bbox[2] - cell.bbox[0]) >= page_size[0] * 0.50
                and (cell.bbox[3] - cell.bbox[1]) >= page_size[1] * 0.18
            )
            if is_canvas_cell:
                cb = tuple(cell.bbox)
                frame_boxes.append(cb)
                canvas_boxes.append((cb[0], cb[1], cb[2], cb[3]))
                continue
            cell_map[cell.cell_id] = cell

    for ln in lines:
        cx = (ln.bbox[0] + ln.bbox[2]) * 0.5
        cy = (ln.bbox[1] + ln.bbox[3]) * 0.5
        matched_cid: Optional[str] = None
        for cid, cell in cell_map.items():
            if cell.bbox[0] <= cx <= cell.bbox[2] and cell.bbox[1] <= cy <= cell.bbox[3]:
                matched_cid = cid
                break
        if not matched_cid and not any(cb[0] <= cx <= cb[2] and cb[1] <= cy <= cb[3] for cb in canvas_boxes):
            for cid, cell in cell_map.items():
                if cell.bbox[0] - 2.0 <= cx <= cell.bbox[2] + 2.0 and cell.bbox[1] - 2.0 <= cy <= cell.bbox[3] + 2.0:
                    matched_cid = cid
                    break
        if matched_cid:
            ln.table_cell_ref = matched_cid
            cell_lines.setdefault(matched_cid, []).append(ln)
        else:
            free_lines.append(ln)

    median_fs = statistics.median(ln.font_size for ln in lines)
    v_divs = [v for v in vectors if v.orientation == "V" and (v.y1 - v.y0) >= 60.0]
    blocks: list[BlockIR] = []
    line_map: dict[int, list[_TextLine]] = {}

    def _emit_grid(grid: TableGrid) -> None:
        for cell in grid.cells:
            clines = sorted(cell_lines.get(cell.cell_id, []), key=lambda ln: (ln.bbox[1], ln.bbox[0]))
            if not clines:
                continue
            cw = max(cell.bbox[2] - cell.bbox[0], 10.0)
            # Lines are split at every vertical rule, so a merged cell's word arrives as one
            # fragment per column (检|验). Stitch close same-baseline/same-font fragments
            # before grouping without gluing distant callouts or dimensions across empty space.
            merged_cell = cell.colspan > 1
            if merged_cell and len(clines) > 1:
                clines = merge_same_row_lines(clines, _TextLine, max_gap_mult=3.0)
                clines.sort(key=lambda ln: (ln.bbox[1], ln.bbox[0]))
            groups = [[clines[0]]]
            for ln in clines[1:]:
                prev = groups[-1][-1]
                if _should_merge_lines(prev, ln, cw):
                    groups[-1].append(ln)
                else:
                    groups.append([ln])
            c_multi = len(groups) > 1
            for gi, grp in enumerate(groups):
                gx0 = min(ln.bbox[0] for ln in grp)
                gx1 = max(ln.bbox[2] for ln in grp)
                nxt_candidates = [
                    min(ln.bbox[1] for ln in og)
                    for og in groups[gi + 1 :]
                    if min(gx1, max(ln.bbox[2] for ln in og)) - max(gx0, min(ln.bbox[0] for ln in og)) > 2.0
                ]
                nxt_y0 = min(nxt_candidates) if nxt_candidates else None
                blocks.append(
                    _make_block(
                        page_index,
                        len(blocks) + 1,
                        grp,
                        cell.bbox[0] + cell.padding[3],
                        cell.bbox[2] - cell.padding[1],
                        cell,
                        median_fs,
                        cell_multi=c_multi,
                        next_y0=nxt_y0,
                    )
                )

    if visual_regions and free_lines:
        pw = page_size[0] if page_size else max((ln.bbox[2] for ln in lines), default=595.0)
        ph = page_size[1] if page_size else max((ln.bbox[3] for ln in lines), default=842.0)
        locked_groups, semantic_groups, unassigned = partition_lines_with_vision(
            free_lines, visual_regions, pw, ph, median_fs
        )
        for grid in sorted(grids, key=lambda g: (g.bbox[1], g.bbox[0])):
            _emit_grid(grid)
        for vr, llines in locked_groups:
            llines.sort(key=lambda ln: (ln.bbox[1], ln.bbox[0]))
            blk = _make_block(page_index, len(blocks) + 1, llines, vr.bbox[0], vr.bbox[2], None, median_fs)
            blk.block_type = "display_math" if vr.label == "display_formula" else "caption"  # type: ignore[assignment]
            blk.layout_bbox = list(blk.src_bbox)
            blk.base_locked = True
            blk.locked = True
            blocks.append(blk)
        for vr, slines in semantic_groups:
            has_vec_grid = any(bbox_ioa(vr.bbox, g.bbox) >= 0.50 or bbox_iou(vr.bbox, g.bbox) >= 0.35 for g in grids)
            if vr.label == "table" and not has_vec_grid:
                _emit_borderless_table_blocks(page_index, slines, vr.bbox, median_fs, blocks)
            else:
                sub_regs = (
                    _xy_cut_lines(slines, median_fs, v_divs, rtl=rtl, prefer_x=True)
                    if (vr.bbox[2] - vr.bbox[0]) > pw * 0.55
                    else [sorted(slines, key=lambda ln: (ln.bbox[1], ln.bbox[0]))]
                )
                for sreg in sub_regs:
                    _emit_region_blocks(
                        page_index,
                        sreg,
                        free_lines,
                        frame_boxes,
                        median_fs,
                        blocks,
                        vr_label=vr.label,
                        vr_bbox=vr.bbox,
                        line_map=line_map,
                        profile=profile,
                    )
        for reg in _xy_cut_lines(unassigned, median_fs, v_divs, rtl=rtl, prefer_x=True):
            _emit_region_blocks(
                page_index, reg, free_lines, frame_boxes, median_fs, blocks, line_map=line_map, profile=profile
            )
        blocks = sort_blocks_xy_order(blocks, median_fs, rtl=rtl)
        for idx, b in enumerate(blocks):
            b.id = f"p{page_index}_b{idx + 1}"
    else:
        regions = _xy_cut_lines(free_lines, median_fs, v_divs, rtl=rtl, prefer_x=True)
        items_ordered: list[tuple[float, float, str, object]] = []
        sorted_grids = sorted(grids, key=lambda g: (g.bbox[1], g.bbox[0]))
        g_idx = 0
        for reg in regions:
            rx0 = min(ln.bbox[0] for ln in reg)
            ry0 = min(ln.bbox[1] for ln in reg)
            while g_idx < len(sorted_grids) and sorted_grids[g_idx].bbox[1] <= ry0:
                g = sorted_grids[g_idx]
                items_ordered.append((g.bbox[1], g.bbox[0], "table", g))
                g_idx += 1
            items_ordered.append((ry0, rx0, "region", reg))
        while g_idx < len(sorted_grids):
            g = sorted_grids[g_idx]
            items_ordered.append((g.bbox[1], g.bbox[0], "table", g))
            g_idx += 1
        for _, _, kind, payload in items_ordered:
            if kind == "region":
                _emit_region_blocks(page_index, payload, free_lines, frame_boxes, median_fs, blocks, line_map=line_map)  # type: ignore[arg-type]
            else:
                _emit_grid(payload)  # type: ignore[arg-type]

    blocks = _absorb_fragment_blocks(page_index, blocks, line_map, median_fs)
    _detect_and_expand_right_aligned_columns(blocks)
    if page_size and page_size[0] > 0:
        _detect_centered_titles(blocks, page_size[0])
    blocks = _merge_duplicate_blocks(blocks)
    blocks = _merge_intertwined_fragments(blocks)
    _resolve_block_overlaps(blocks)
    if vert_chars:
        blocks.extend(_build_vertical_blocks(page_index, len(blocks) + 1, vert_chars))
    for idx, b in enumerate(blocks):
        b.id = f"p{page_index}_b{idx + 1}"
        b.reading_order = idx + 1
    return grids, blocks


def _merge_intertwined_fragments(blocks: list[BlockIR]) -> list[BlockIR]:
    """Merge two blocks whose boxes interleave in **both** axes -- they are one line.

    Two-column reference lists are the common case: PDFium reports the first line of an entry
    spanning y 55.0-61.2 and the rest spanning y 56.6-76.8, i.e. they interpenetrate. Pass 3
    then emits them as two blocks; `_resolve_block_overlaps` clamps the upper one's bottom,
    but the upper one still needs a full line of height, so on painting the two runs
    interleave glyph-by-glyph (`[7[]]Dr.eLdiunc,ed.gLria,…` -- 119 collisions on
    `alkaline_effluent_..._fenton_en.pdf` page 13).

    Merging is the correct repair: the fragments are one paragraph. Conditions are strict
    enough that stacked rows (y overlap ~0) and side-by-side columns (x overlap ~0) are never
    touched.
    """
    if len(blocks) < 2:
        return blocks
    changed = True
    while changed:
        changed = False
        for i in range(len(blocks)):
            for j in range(i + 1, len(blocks)):
                a, b = blocks[i], blocks[j]
                if a.locked or b.locked:
                    continue
                if a.table_cell_ref != b.table_cell_ref:
                    continue
                ax0, ay0, ax1, ay1 = (float(v) for v in a.src_bbox[:4])
                bx0, by0, bx1, by1 = (float(v) for v in b.src_bbox[:4])
                aw, ah = max(ax1 - ax0, 1.0), max(ay1 - ay0, 1.0)
                bw, bh = max(bx1 - bx0, 1.0), max(by1 - by0, 1.0)
                ov_x = min(ax1, bx1) - max(ax0, bx0)
                ov_y = min(ay1, by1) - max(ay0, by0)
                if ov_x < 0.5 * min(aw, bw):
                    continue
                # 真正的「交错」：纵向重叠超过较矮者的一半（普通相邻行重叠≈0）
                if ov_y < 0.5 * min(ah, bh):
                    continue
                if abs(float(a.style.font_size) - float(b.style.font_size)) > 0.2 * max(
                    float(a.style.font_size), float(b.style.font_size), 1.0
                ):
                    continue
                # 上块在前：按 y0 排序拼接文本，保持阅读顺序
                upper, lower = (a, b) if ay0 <= by0 else (b, a)
                upper.src_text = f"{upper.src_text} {lower.src_text}".strip()
                upper.raw_src_text = f"{upper.raw_src_text} {lower.raw_src_text}".strip()
                upper.src_bbox = [
                    round(min(ax0, bx0), 2),
                    round(min(ay0, by0), 2),
                    round(max(ax1, bx1), 2),
                    round(max(ay1, by1), 2),
                ]
                upper.layout_bbox = list(upper.src_bbox)
                upper.stream_op_refs.extend(lower.stream_op_refs)
                for warn in lower.warnings or []:
                    if warn not in upper.warnings:
                        upper.warnings.append(warn)
                blocks.pop(blocks.index(lower))
                changed = True
                break
            if changed:
                break
    return blocks


def _merge_duplicate_blocks(blocks: list[BlockIR]) -> list[BlockIR]:
    """Merge blocks that occupy the same box with the same source text.

    Some producers paint a text run twice (dual-layer SDS forms, overprint layers, or a
    Form XObject placed twice). PDFium reports both copies, and any copy our stream parser
    could not bind to a glyph lands in the "leftover PDFium char" branch with
    `op_index = -1` -- producing a second block on top of the first. The overlay then paints
    the same glyphs twice, which is the single largest source of rendered-glyph collisions
    in the corpus (observed: 12,103 on `sgs_sds_cr_target_en_de_dual_side.pdf`, i.e. 4
    duplicated blocks per page).

    Keep the copy that carries `stream_op_refs` (Pass 5 needs them to delete the source
    text) and fold every other copy's refs into it.
    """
    if len(blocks) < 2:
        return blocks
    buckets: dict[tuple[Any, ...], list[BlockIR]] = {}
    order: list[tuple[Any, ...]] = []
    for blk in blocks:
        key = (
            round(float(blk.src_bbox[0]), 0),
            round(float(blk.src_bbox[1]), 0),
            round(float(blk.src_bbox[2]), 0),
            round(float(blk.src_bbox[3]), 0),
            (blk.src_text or "").strip(),
        )
        if not key[4]:
            key = (id(blk),)  # 空文本块按自身唯一，避免整页空块被合并
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(blk)

    if len(order) == len(blocks):
        return blocks

    merged: list[BlockIR] = []
    for key in order:
        group = buckets[key]
        keeper = max(group, key=lambda b: (len(b.stream_op_refs or []), -group.index(b)))
        for other in group:
            if other is keeper:
                continue
            existing = {
                (ref.stream_id, tuple(ref.op_indices)) for ref in (keeper.stream_op_refs or [])
            }
            for ref in other.stream_op_refs or []:
                if (ref.stream_id, tuple(ref.op_indices)) not in existing:
                    keeper.stream_op_refs.append(ref)
                    existing.add((ref.stream_id, tuple(ref.op_indices)))
            for warn in other.warnings or []:
                if warn not in keeper.warnings:
                    keeper.warnings.append(warn)
        merged.append(keeper)
    # 保持原有阅读顺序
    merged.sort(key=lambda b: blocks.index(b))
    return merged


def finalize_cross_page_layout(pages: list[PageIR]) -> None:
    """Detect repeated headers/footers across pages and link cross-column/cross-page sentences."""
    top_bands: dict[int, list[BlockIR]] = {}
    bot_bands: dict[int, list[BlockIR]] = {}

    for page in pages:
        if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
            continue
        top_lim = page.height * 0.08
        bot_lim = page.height * 0.92
        for blk in page.blocks:
            if blk.table_cell_ref is not None:
                continue
            txt = blk.raw_src_text.strip()
            if _PAGE_NUM_RE.match(txt) and (blk.src_bbox[1] <= top_lim * 1.4 or blk.src_bbox[3] >= page.height * 0.88):
                blk.block_type = "footer" if blk.src_bbox[1] > page.height * 0.5 else "header"
                blk.base_locked = True
                blk.locked = True
                continue
            y_bucket = int(round(blk.src_bbox[1] / 5.0))
            if blk.src_bbox[3] <= top_lim:
                top_bands.setdefault(y_bucket, []).append(blk)
            elif blk.src_bbox[1] >= bot_lim:
                bot_bands.setdefault(y_bucket, []).append(blk)

    for bucket_map, kind in ((top_bands, "header"), (bot_bands, "footer")):
        for blks in bucket_map.values():
            if len(blks) >= 3:
                for blk in blks:
                    blk.block_type = kind  # type: ignore[assignment]
                    if _PAGE_NUM_RE.match(blk.raw_src_text.strip()):
                        blk.base_locked = True
                        blk.locked = True

    # Build flow_link chains across adjacent paragraphs (cross-column / cross-page)
    _bullet_or_num_re = re.compile(r"^(?:[•●◦▪■▸►–—\-]\s+|\d{1,2}[.)]\s+|[A-Za-z][.)]\s+)")
    _dangling_prep_re = re.compile(
        r"\b(?:of|for|the|and|or|in|on|to|with|by|from|at|as)$", re.IGNORECASE
    )
    ordered_paras: list[tuple[int, BlockIR]] = []
    for page in pages:
        if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
            continue
        for blk in page.blocks:
            if blk.block_type not in ("paragraph", "list_item") or blk.locked or blk.table_cell_ref is not None:
                continue
            # Skip single-line unmarked margin headers/footers so they don't break cross-page links
            h_blk = blk.src_bbox[3] - blk.src_bbox[1]
            if h_blk < 18.0 and (blk.src_bbox[3] <= page.height * 0.065 or blk.src_bbox[1] >= page.height * 0.935):
                continue
            ordered_paras.append((page.page_index, blk))

    flow_idx = 1
    i = 0
    while i < len(ordered_paras) - 1:
        curr_pidx, first_blk = ordered_paras[i]
        chain = [first_blk]
        while i < len(ordered_paras) - 1:
            curr_pidx, curr = ordered_paras[i]
            nxt_pidx, nxt = ordered_paras[i + 1]
            if nxt_pidx - curr_pidx > 1:
                break
            if nxt.block_type == "list_item":
                break
            c_txt = curr.raw_src_text.strip()
            n_txt = nxt.raw_src_text.strip()
            if not c_txt or not n_txt or _SENTENCE_END_RE.search(c_txt):
                break
            if _bullet_or_num_re.match(n_txt):
                break
            hyphen_break = c_txt.endswith("-") and n_txt[0].islower()
            dangling_tail = (c_txt[-1] in ",;:(—–" or bool(_dangling_prep_re.search(c_txt))) and (
                nxt.block_type == "paragraph" and (n_txt[0].isalpha() or ("\u4e00" <= n_txt[0] <= "\u9fff"))
            )
            starts_cont = (
                n_txt[0].islower()
                or ("\u4e00" <= n_txt[0] <= "\u9fff")
                or hyphen_break
                or dangling_tail
            )
            same_fs = abs(curr.style.font_size - nxt.style.font_size) <= 1.2
            # Only link across columns or across page boundaries (or column jumps)
            cross_col_or_page = (curr_pidx != nxt_pidx) or (nxt.src_bbox[1] < curr.src_bbox[1] - 20.0)
            if starts_cont and same_fs and cross_col_or_page:
                chain.append(nxt)
                i += 1
            else:
                break
        if len(chain) >= 2:
            total_len = max(sum(len(b.raw_src_text) for b in chain), 1)
            gid = f"flow_{flow_idx}"
            flow_idx += 1
            for p_idx, blk in enumerate(chain):
                blk.flow_link = FlowLink(
                    group_id=gid,
                    part_index=p_idx,
                    total_parts=len(chain),
                    char_ratio=round(len(blk.raw_src_text) / total_len, 4),
                )
        i += 1

    _link_cross_page_tables(pages, flow_idx)


_CONT_TABLE_CAPTION_RE = re.compile(r"(?:continued|cont\.|续表|（续）|\(续\))", re.IGNORECASE)
_TABLE_BULLET_START_RE = re.compile(r"^(?:[•●◦▪■▸►–—\-]\s+|\d{1,2}[.)]\s+|[A-Za-z][.)]\s+)")
_TABLE_DANGLING_PREP_RE = re.compile(
    r"\b(?:of|for|the|and|or|in|on|to|with|by|from|at|as)$", re.IGNORECASE
)


def _table_row_blocks(page: PageIR, grid: TableGrid, row_idx: int) -> dict[int, list[BlockIR]]:
    cell_by_id = {c.cell_id: c for c in grid.cells if c.row == row_idx}
    out: dict[int, list[BlockIR]] = {}
    for blk in page.blocks:
        if blk.table_cell_ref in cell_by_id:
            col = cell_by_id[blk.table_cell_ref].col
            out.setdefault(col, []).append(blk)
    return out


def _table_row_texts(page: PageIR, grid: TableGrid, row_idx: int) -> list[str]:
    by_col = _table_row_blocks(page, grid, row_idx)
    res: list[str] = []
    for c in range(grid.col_count):
        parts = [(b.raw_src_text or "").strip() for b in by_col.get(c, []) if (b.raw_src_text or "").strip()]
        res.append(re.sub(r"\s+", " ", " ".join(parts)).strip())
    return res


def _link_cross_page_tables(pages: list[PageIR], start_flow_idx: int) -> int:
    """Detect cross-page table continuations, propagate headers, and link split cells via FlowLink."""
    flow_idx = start_flow_idx
    trans_pages = [p for p in pages if p.preflight.route_channel in ("native_vector", "ocr_inpainted")]
    for idx in range(len(trans_pages) - 1):
        prev_page, curr_page = trans_pages[idx], trans_pages[idx + 1]
        if curr_page.page_index != prev_page.page_index + 1:
            continue
        prev_cands = [g for g in prev_page.table_grids if g.col_count >= 2]
        curr_cands = [g for g in curr_page.table_grids if g.col_count >= 2]
        if not prev_cands or not curr_cands:
            continue
        prev_grid = max(prev_cands, key=lambda g: g.bbox[3])
        curr_grid = min(curr_cands, key=lambda g: g.bbox[1])
        if prev_grid.col_count != curr_grid.col_count:
            continue
        if abs(prev_grid.bbox[0] - curr_grid.bbox[0]) > 10.0 or abs(prev_grid.bbox[2] - curr_grid.bbox[2]) > 10.0:
            continue
        # Reject if non-trivial prose/title sits between prev_grid bottom and curr_grid top
        blocked = any(
            blk.table_cell_ref is None
            and not blk.locked
            and blk.block_type not in ("header", "footer")
            and blk.src_bbox[1] >= prev_grid.bbox[3] - 2.0
            and blk.src_bbox[3] <= prev_page.height * 0.92
            and len((blk.raw_src_text or "").strip()) >= 12
            for blk in prev_page.blocks
        )
        if not blocked:
            for blk in curr_page.blocks:
                if blk.table_cell_ref is not None or blk.locked or blk.block_type in ("header", "footer"):
                    continue
                if blk.src_bbox[3] <= curr_grid.bbox[1] + 2.0 and blk.src_bbox[1] >= curr_page.height * 0.08:
                    txt = (blk.raw_src_text or "").strip()
                    if len(txt) >= 12 and not (len(txt) <= 40 and _CONT_TABLE_CAPTION_RE.search(txt)):
                        blocked = True
                        break
        if blocked:
            continue
        # Per-column X alignment on colspan==1 cells
        p_cols = {c.col: (c.bbox[0], c.bbox[2]) for c in prev_grid.cells if c.colspan == 1}
        c_cols = {c.col: (c.bbox[0], c.bbox[2]) for c in curr_grid.cells if c.colspan == 1}
        shared_cols = sorted(set(p_cols) & set(c_cols))
        if len(shared_cols) < 2:
            continue
        if any(abs(p_cols[k][0] - c_cols[k][0]) > 8.0 or abs(p_cols[k][1] - c_cols[k][1]) > 8.0 for k in shared_cols):
            continue

        curr_grid.continued_from_grid_id = prev_grid.id
        root_headers = prev_grid.inherited_headers if prev_grid.inherited_headers else _table_row_texts(prev_page, prev_grid, 0)
        curr_row0 = _table_row_texts(curr_page, curr_grid, 0)
        comparable = [(a, b) for a, b in zip(root_headers, curr_row0) if a and b]
        if len(comparable) >= 2:
            matches = sum(
                1 for a, b in comparable
                if a.casefold() == b.casefold() or difflib.SequenceMatcher(None, a.casefold(), b.casefold()).ratio() >= 0.85
            )
            if matches / len(comparable) >= 0.70:
                curr_grid.has_repeated_header = True
        if any(root_headers):
            curr_grid.inherited_headers = [h[:60] for h in root_headers]

        # Same-column cross-page split-cell FlowLink
        prev_last_row = prev_grid.row_count - 1
        curr_data_row = 1 if curr_grid.has_repeated_header else 0
        if prev_last_row < 0 or curr_data_row >= curr_grid.row_count:
            continue
        p_row_blks = _table_row_blocks(prev_page, prev_grid, prev_last_row)
        c_row_blks = _table_row_blocks(curr_page, curr_grid, curr_data_row)
        p_cell_span = {c.col: c.colspan for c in prev_grid.cells if c.row == prev_last_row}
        c_cell_span = {c.col: c.colspan for c in curr_grid.cells if c.row == curr_data_row}
        p0_txt = " ".join((b.raw_src_text or "").strip() for b in p_row_blks.get(0, [])).strip()
        c0_txt = " ".join((b.raw_src_text or "").strip() for b in c_row_blks.get(0, [])).strip()
        col0_new_row = bool(c0_txt) and not c0_txt[0].islower() and not (
            p0_txt.endswith("-") or (p0_txt and p0_txt[-1] in ",;:(—–")
        )
        for col in range(curr_grid.col_count):
            if p_cell_span.get(col) != c_cell_span.get(col):
                continue
            p_list = [b for b in p_row_blks.get(col, []) if not b.locked and b.flow_link is None]
            c_list = [b for b in c_row_blks.get(col, []) if not b.locked and b.flow_link is None]
            if not p_list or not c_list:
                continue
            p_blk, c_blk = p_list[-1], c_list[0]
            p_txt = (p_blk.raw_src_text or "").strip()
            c_txt = (c_blk.raw_src_text or "").strip()
            if len(p_txt) < 12 or not c_txt or _SENTENCE_END_RE.search(p_txt) or _TABLE_BULLET_START_RE.match(c_txt):
                continue
            if abs(p_blk.style.font_size - c_blk.style.font_size) > 1.2:
                continue
            explicit_cont = (
                c_txt[0].islower()
                or (p_txt.endswith("-") and c_txt[0].islower())
                or (
                    (p_txt[-1] in ",;:(—–" or bool(_TABLE_DANGLING_PREP_RE.search(p_txt)))
                    and (c_txt[0].isalpha() or "\u4e00" <= c_txt[0] <= "\u9fff")
                )
            )
            cjk_cont = (
                (not col0_new_row)
                and len(p_txt) >= 16
                and ("\u4e00" <= p_txt[-1] <= "\u9fff")
                and ("\u4e00" <= c_txt[0] <= "\u9fff")
            )
            if not (explicit_cont or cjk_cont):
                continue
            total_len = max(len(p_blk.raw_src_text) + len(c_blk.raw_src_text), 1)
            gid = f"flow_{flow_idx}"
            flow_idx += 1
            p_blk.flow_link = FlowLink(group_id=gid, part_index=0, total_parts=2, char_ratio=round(len(p_blk.raw_src_text) / total_len, 4))
            c_blk.flow_link = FlowLink(group_id=gid, part_index=1, total_parts=2, char_ratio=round(len(c_blk.raw_src_text) / total_len, 4))
    return flow_idx
