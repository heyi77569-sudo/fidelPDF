"""Vision-vector fusion helpers for Pass 3 (PP-DocLayoutV3 regions + PDF vector lines)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import re
from typing import Any, Optional

from fidelpdf.geometry import bbox_ioa

_LATIN_WORD_RE = re.compile(r"[A-Za-zÀ-ÿ]{2,}")
_CJK_KANA_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")

_HARD_LOCK_LABELS = frozenset(
    {"display_formula", "formula_number", "seal", "chart", "algorithm", "header_image", "footer_image"}
)
_FIGURE_LABELS = frozenset({"image"})
_TRANSLATABLE_LABELS = frozenset(
    {
        "doc_title",
        "paragraph_title",
        "text",
        "abstract",
        "figure_title",
        "table_caption",
        "header",
        "footer",
        "footnote",
        "vision_footnote",
        "reference",
        "reference_content",
        "aside_text",
        "content",
        "table",
        "number",
    }
)

LABEL_TO_BLOCK_TYPE: dict[str, str] = {
    "doc_title": "title",
    "paragraph_title": "title",
    "figure_title": "caption",
    "table_caption": "caption",
    "header": "header",
    "footer": "footer",
    "footnote": "footer",
    "vision_footnote": "footer",
    "table": "table_cell",
    "display_formula": "display_math",
}


@dataclass(frozen=True)
class PageLayoutProfile:
    """Archetype-specific tuning parameters so CAD/table/academic/brochure rules stay isolated."""

    archetype: str = "general"
    prose_row_gap_mult: float = 2.2
    prose_baseline_mult: float = 1.60
    prose_dy_mult: float = 0.85
    prose_short_line_ratio: float = 0.72
    allow_vision_prose_cohesion: bool = True
    strict_table_authority: bool = True


_PROSE_ARCHETYPE_LABELS = frozenset(
    {"text", "abstract", "reference", "reference_content", "footnote", "vision_footnote", "figure_title", "table_caption"}
)


def classify_page_archetype(
    visual_regions: Optional[list[Any]],
    vectors: list[Any],
    page_size: Optional[tuple[float, float]] = None,
) -> PageLayoutProfile:
    """Classify one page into an isolated layout profile from cheap visual + vector cues."""
    if not visual_regions:
        return PageLayoutProfile(archetype="general", strict_table_authority=False)

    pw, ph = page_size if (page_size and page_size[0] > 0 and page_size[1] > 0) else (595.0, 842.0)
    page_area = max(pw * ph, 1.0)

    n_tables = 0
    table_area = 0.0
    n_prose = 0
    prose_area = 0.0
    n_images = 0
    n_titles = 0
    n_text = 0
    n_formula = 0
    n_footnote = 0
    n_reference = 0
    n_header = 0
    n_footer = 0

    for vr in visual_regions:
        lbl = getattr(vr, "label", "")
        area = _vr_area(vr)
        if lbl == "table":
            n_tables += 1
            table_area += area
        elif lbl in ("image", "chart"):
            n_images += 1
        elif lbl in ("doc_title", "paragraph_title"):
            n_titles += 1
        elif lbl == "display_formula":
            n_formula += 1
        elif lbl == "header":
            n_header += 1
        elif lbl == "footer":
            n_footer += 1
        if lbl == "text":
            n_text += 1
        if lbl in ("footnote", "vision_footnote"):
            n_footnote += 1
        if lbl in ("reference", "reference_content"):
            n_reference += 1
        if lbl in _PROSE_ARCHETYPE_LABELS:
            n_prose += 1
            prose_area += area

    if (max(pw, ph) >= 1000.0 or page_area >= 750_000.0) and (
        n_images >= 3 or (len(vectors) >= 180 and n_text <= 4)
    ):
        return PageLayoutProfile(
            archetype="cad_drawing",
            prose_row_gap_mult=2.2,
            prose_baseline_mult=1.50,
            prose_dy_mult=0.75,
            prose_short_line_ratio=0.72,
            allow_vision_prose_cohesion=True,
            strict_table_authority=True,
        )
    if table_area / page_area >= 0.30 or (n_tables >= 2 and table_area / page_area >= 0.20):
        return PageLayoutProfile(
            archetype="table_form",
            prose_row_gap_mult=2.2,
            prose_baseline_mult=1.60,
            prose_dy_mult=0.85,
            prose_short_line_ratio=0.72,
            allow_vision_prose_cohesion=True,
            strict_table_authority=True,
        )
    has_academic_cue = n_formula > 0 or n_footnote > 0 or n_reference > 0 or (n_header > 0 and n_footer > 0 and pw < ph)
    if n_prose >= 4 and (has_academic_cue or prose_area / page_area >= 0.30):
        return PageLayoutProfile(
            archetype="academic_prose",
            prose_row_gap_mult=2.4,
            prose_baseline_mult=1.68,
            prose_dy_mult=0.92,
            prose_short_line_ratio=0.72,
            allow_vision_prose_cohesion=True,
            strict_table_authority=True,
        )
    if table_area / page_area < 0.15 and (n_images >= 1 or n_titles >= 2 or pw > ph):
        return PageLayoutProfile(
            archetype="brochure_poster",
            prose_row_gap_mult=2.2,
            prose_baseline_mult=1.60,
            prose_dy_mult=0.85,
            prose_short_line_ratio=0.72,
            allow_vision_prose_cohesion=True,
            strict_table_authority=True,
        )
    return PageLayoutProfile(archetype="general", strict_table_authority=True)


def clip_vectors_to_bbox(
    vectors: list[Any],
    bbox: tuple[float, float, float, float],
    pad: float = 14.0,
) -> list[Any]:
    """Clip H/V VectorSegments to a padded visual region bbox so outer borders never leak in."""
    bx0, by0, bx1, by1 = bbox
    out: list[Any] = []
    for seg in vectors:
        if seg.orientation == "H":
            if not (by0 - pad <= seg.y0 <= by1 + pad):
                continue
            nx0 = max(bx0 - pad, seg.x0)
            nx1 = min(bx1 + pad, seg.x1)
            if nx1 - nx0 >= 8.0:
                out.append(type(seg)(x0=nx0, y0=seg.y0, x1=nx1, y1=seg.y1, orientation="H"))
        elif seg.orientation == "V":
            if not (bx0 - pad <= seg.x0 <= bx1 + pad):
                continue
            ny0 = max(by0 - pad, seg.y0)
            ny1 = min(by1 + pad, seg.y1)
            if ny1 - ny0 >= 8.0:
                out.append(type(seg)(x0=seg.x0, y0=ny0, x1=seg.x1, y1=ny1, orientation="V"))
    return out


def _vr_area(vr: Any) -> float:
    return max(0.0, (vr.bbox[2] - vr.bbox[0]) * (vr.bbox[3] - vr.bbox[1]))


def partition_lines_with_vision(
    free_lines: list[Any],
    visual_regions: list[Any],
    page_w: float,
    page_h: float,
    median_fs: float,
    lock_figure_text: bool = True,
) -> tuple[list[tuple[Any, list[Any]]], list[tuple[Any, list[Any]]], list[Any]]:
    """Partition vector text lines into (locked_groups, semantic_groups, unassigned_lines)."""
    if not free_lines or not visual_regions:
        return [], [], list(free_lines)

    page_area = max(page_w * page_h, 1.0)
    allow_hard_lock = len(free_lines) > 5

    lock_cands: list[tuple[int, Any]] = []
    sem_cands: list[tuple[int, Any]] = []
    for idx, vr in enumerate(visual_regions):
        lbl = getattr(vr, "label", "")
        sc = float(getattr(vr, "score", 0.0))
        if lbl in _HARD_LOCK_LABELS and sc >= 0.50 and allow_hard_lock:
            lock_cands.append((idx, vr))
        elif lock_figure_text and lbl in _FIGURE_LABELS and sc >= 0.65 and _vr_area(vr) < 0.45 * page_area:
            lock_cands.append((idx, vr))
        elif lbl in _TRANSLATABLE_LABELS and sc >= 0.42:
            sem_cands.append((idx, vr))

    def _find_best_sem(ln: Any) -> tuple[float, int, Any] | None:
        lb = ln.bbox
        lw = max(lb[2] - lb[0], 1.0)
        cy = (lb[1] + lb[3]) * 0.5
        best_s = None
        for r_idx, vr in sem_cands:
            if not (vr.bbox[1] - 3.0 <= cy <= vr.bbox[3] + 3.0):
                continue
            h_ov = min(lb[2], vr.bbox[2]) - max(lb[0], vr.bbox[0])
            if h_ov < lw * 0.60:
                continue
            area = _vr_area(vr)
            if best_s is None or area < best_s[0]:
                best_s = (area, r_idx, vr)
        return best_s

    locked_buckets: dict[int, tuple[Any, list[Any]]] = {}
    sem_buckets: dict[int, tuple[Any, list[Any]]] = {}
    unassigned: list[Any] = []

    for ln in free_lines:
        lb = ln.bbox
        best_sem = _find_best_sem(ln)

        best_lock = None
        for r_idx, vr in lock_cands:
            ioa = bbox_ioa(lb, vr.bbox)
            if vr.label in _FIGURE_LABELS:
                area = _vr_area(vr)
                if best_sem is not None and best_sem[0] < area * 0.60:
                    continue
                is_ann = len(ln.text.strip()) <= 45 or ln.font_size <= median_fs * 0.95
                if ioa >= 0.70 and is_ann:
                    if best_lock is None or area < best_lock[0]:
                        best_lock = (area, r_idx, vr)
            elif ioa >= 0.65:
                area = _vr_area(vr)
                if best_lock is None or area < best_lock[0]:
                    best_lock = (area, r_idx, vr)

        if best_lock is not None:
            _, r_idx, vr = best_lock
            locked_buckets.setdefault(r_idx, (vr, []))[1].append(ln)
            continue

        if best_sem is not None:
            _, r_idx, vr = best_sem
            sem_buckets.setdefault(r_idx, (vr, []))[1].append(ln)
        else:
            unassigned.append(ln)

    # Release multi-line prose callout boxes mistakenly swallowed by a visual `image` region.
    for r_idx, (vr, llines) in list(locked_buckets.items()):
        if vr.label not in _FIGURE_LABELS or len(llines) < 3:
            continue
        joined = " ".join(ln.text.strip() for ln in llines)
        n_nws = sum(1 for ch in joined if not ch.isspace())
        word_count = len(_LATIN_WORD_RE.findall(joined))
        cjk_kana_count = len(_CJK_KANA_RE.findall(joined))
        if n_nws >= 55 and (word_count >= 8 or cjk_kana_count >= 20):
            locked_buckets.pop(r_idx)
            for rel_ln in llines:
                rel_sem = _find_best_sem(rel_ln)
                if rel_sem is not None:
                    _, s_idx, s_vr = rel_sem
                    sem_buckets.setdefault(s_idx, (s_vr, []))[1].append(rel_ln)
                else:
                    unassigned.append(rel_ln)

    locked_groups = [locked_buckets[k] for k in sorted(locked_buckets)]
    semantic_groups = [sem_buckets[k] for k in sorted(sem_buckets)]
    return locked_groups, semantic_groups, unassigned


def cluster_borderless_table_columns(
    lines: list[Any],
    region_bbox: tuple[float, float, float, float],
) -> list[tuple[tuple[float, float], list[Any]]]:
    """Split borderless visual table lines into non-overlapping X columns separated by >=6pt gaps."""
    if not lines:
        return []
    ordered = sorted(lines, key=lambda ln: (ln.bbox[0], ln.bbox[1]))
    cols: list[tuple[float, float, list[Any]]] = []
    for ln in ordered:
        lx0, _, lx1, _ = ln.bbox
        if cols and lx0 <= cols[-1][1] + 6.0:
            c0, c1, grp = cols[-1]
            grp.append(ln)
            cols[-1] = (min(c0, lx0), max(c1, lx1), grp)
        else:
            cols.append((lx0, lx1, [ln]))

    out: list[tuple[tuple[float, float], list[Any]]] = []
    for i, (cx0, cx1, grp) in enumerate(cols):
        span_x0 = max(region_bbox[0], cx0) if i > 0 else cx0
        if i + 1 < len(cols):
            nxt_x0 = cols[i + 1][0]
            span_x1 = min(region_bbox[2], max(cx1, nxt_x0 - 2.0), nxt_x0 - 2.0)
        else:
            span_x1 = max(cx1, region_bbox[2])
        if span_x1 < cx1:
            span_x1 = cx1
        out.append(((round(span_x0, 2), round(span_x1, 2)), grp))
    return out


def sort_blocks_xy_order(blocks: list[Any], median_fs: float, rtl: bool = False) -> list[Any]:
    """Order BlockIR items using recursive XY-Cut (top/bottom banners then columns)."""
    if len(blocks) <= 1:
        return blocks
    x_gap_min = max(min(12.0, 0.85 * median_fs), 7.0)
    y_gap_min = max(median_fs * 0.9, 8.0)

    def best_gap(items: list[Any], axis: int, min_g: float) -> float | None:
        if len(items) < 2:
            return None
        ivs = sorted((b.src_bbox[axis], b.src_bbox[axis + 2]) for b in items)
        merged: list[tuple[float, float]] = [ivs[0]]
        for s, e in ivs[1:]:
            if s <= merged[-1][1] + 0.5:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        best_g, best_p = 0.0, None
        for i in range(len(merged) - 1):
            g = merged[i + 1][0] - merged[i][1]
            if g >= min_g and g > best_g:
                best_g = g
                best_p = (merged[i][1] + merged[i + 1][0]) * 0.5
        return best_p

    def rec(items: list[Any], prefer_x: bool = False) -> list[Any]:
        if len(items) <= 1:
            return items
        if not prefer_x:
            yc = best_gap(items, 1, y_gap_min)
            if yc is not None:
                top = [b for b in items if (b.src_bbox[1] + b.src_bbox[3]) * 0.5 < yc]
                bot = [b for b in items if (b.src_bbox[1] + b.src_bbox[3]) * 0.5 >= yc]
                if top and bot:
                    return rec(top, True) + rec(bot, True)
        xc = best_gap(items, 0, x_gap_min)
        if xc is not None:
            left = [b for b in items if (b.src_bbox[0] + b.src_bbox[2]) * 0.5 < xc]
            right = [b for b in items if (b.src_bbox[0] + b.src_bbox[2]) * 0.5 >= xc]
            if left and right:
                halves = [right, left] if rtl else [left, right]
                return rec(halves[0], False) + rec(halves[1], False)
        yc = best_gap(items, 1, y_gap_min * 0.6)
        if yc is not None:
            top = [b for b in items if (b.src_bbox[1] + b.src_bbox[3]) * 0.5 < yc]
            bot = [b for b in items if (b.src_bbox[1] + b.src_bbox[3]) * 0.5 >= yc]
            if top and bot:
                return rec(top, True) + rec(bot, True)
        return sorted(items, key=lambda b: (b.src_bbox[1], -b.src_bbox[0] if rtl else b.src_bbox[0]))

    ordered = rec(blocks, prefer_x=False)
    for idx, blk in enumerate(ordered):
        blk.reading_order = idx + 1
    return ordered


def merge_same_row_lines(
    lines: list[Any],
    line_cls: Any,
    max_gap_mult: float | None = None,
) -> list[Any]:
    """Sort lines into reading order and fuse segments sharing one visual row into a single line."""
    if not lines:
        return []
    ordered = sorted(lines, key=lambda ln: (ln.baseline_y, ln.bbox[0]))
    rows: list[list[Any]] = [[ordered[0]]]
    for ln in ordered[1:]:
        ref = rows[-1][0]
        tol = max(min(ref.font_size, ln.font_size) * 0.45, 2.0)
        if abs(ln.baseline_y - ref.baseline_y) <= tol:
            rows[-1].append(ln)
        else:
            rows.append([ln])

    def _emit_chain(chain: list[Any]) -> Any:
        if len(chain) == 1:
            return chain[0]
        chain.sort(key=lambda ln: ln.bbox[0])
        rep = max(chain, key=lambda ln: len(ln.chars))
        text = chain[0].text
        for ln in chain[1:]:
            text = text + ("" if text.endswith(" ") else " ") + ln.text
        all_chars = [c for ln in chain for c in ln.chars]
        rgb_counts = Counter(c.fill_rgb for c in all_chars if not c.char.isspace())
        fill_rgb = rgb_counts.most_common(1)[0][0] if rgb_counts else rep.fill_rgb
        return line_cls(
            chars=all_chars,
            text=text,
            bbox=(
                min(ln.bbox[0] for ln in chain),
                min(ln.bbox[1] for ln in chain),
                max(ln.bbox[2] for ln in chain),
                max(ln.bbox[3] for ln in chain),
            ),
            baseline_y=rep.baseline_y,
            font_size=rep.font_size,
            font_name=rep.font_name,
            font_family=rep.font_family,
            is_bold=rep.is_bold,
            is_italic=rep.is_italic,
            fill_rgb=fill_rgb,
            fill_cmyk=rep.fill_cmyk,
            table_cell_ref=getattr(rep, "table_cell_ref", None),
        )

    out: list[Any] = []
    for row in rows:
        row.sort(key=lambda ln: ln.bbox[0])
        if max_gap_mult is None:
            out.append(_emit_chain(row))
            continue
        chains: list[list[Any]] = [[row[0]]]
        for nxt in row[1:]:
            cur_chain = chains[-1]
            cur = cur_chain[-1]
            cur_x1 = max(ln.bbox[2] for ln in cur_chain)
            min_fs = min(cur.font_size, nxt.font_size)
            same_cell = getattr(nxt, "table_cell_ref", None) == getattr(cur, "table_cell_ref", None)
            same_fs = abs(cur.font_size - nxt.font_size) <= max(1.5, min_fs * 0.2)
            gap_ok = (nxt.bbox[0] - cur_x1) <= max(min_fs * max_gap_mult, 18.0)
            if same_cell and same_fs and gap_ok:
                cur_chain.append(nxt)
            else:
                chains.append([nxt])
        for ch in chains:
            out.append(_emit_chain(ch))
    out.sort(key=lambda ln: (ln.baseline_y, ln.bbox[0]))
    return out


def find_fragment_parents(blocks: list[Any]) -> dict[int, int]:
    """Map fragment block index -> parent index when fragment src_bbox lies inside parent src_bbox."""
    cands = [
        i
        for i, b in enumerate(blocks)
        if not b.locked and b.table_cell_ref is None and b.block_type != "table_cell" and b.writing_mode != "vertical"
    ]
    area = {i: max((blocks[i].src_bbox[2] - blocks[i].src_bbox[0]) * (blocks[i].src_bbox[3] - blocks[i].src_bbox[1]), 0.0) for i in cands}
    parent_of: dict[int, int] = {}
    for f in sorted(cands, key=lambda i: area[i]):
        fb = blocks[f]
        fs = max(fb.style.font_size, 4.0)
        best: tuple[float, int] | None = None
        for p in cands:
            if p == f or area[p] <= area[f] or p in parent_of:
                continue
            pb = blocks[p]
            pad_x, pad_y = 3.0, max(fs * 0.4, 2.5)
            inside = (
                fb.src_bbox[0] >= pb.src_bbox[0] - pad_x
                and fb.src_bbox[2] <= pb.src_bbox[2] + pad_x
                and fb.src_bbox[1] >= pb.src_bbox[1] - pad_y
                and fb.src_bbox[3] <= pb.src_bbox[3] + pad_y
            )
            if not inside:
                continue
            if abs(pb.style.font_size - fb.style.font_size) > max(1.5, pb.style.font_size * 0.2):
                continue
            if best is None or area[p] < best[0]:
                best = (area[p], p)
        if best is not None:
            parent_of[f] = best[1]
    # Resolve chains so each fragment points to its final root parent
    for f in list(parent_of):
        root = parent_of[f]
        seen = {f}
        while root in parent_of and root not in seen:
            seen.add(root)
            root = parent_of[root]
        parent_of[f] = root
    return parent_of
