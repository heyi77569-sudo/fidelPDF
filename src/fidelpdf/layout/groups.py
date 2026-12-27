"""Style grouping: source-size ranks, typographic roles, and table intent.

A group is `(rank, role)` where `rank` is the descending name of the block's *source* size
(clustered with a tolerance). Grouping by rank instead of an absolute size threshold keeps
the source hierarchy (18 / 14 / 10 / 9) intact while making every page of the book share
the same group. Table cells get an extra intent pass: a numeric index column is a
passthrough (scale 1.0), a one-off smaller column is promoted to the table mode, and
`table_policy="unify"` forces the whole table onto one rank.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from fidelpdf.config import LayoutConfig
from fidelpdf.ir.schema import BlockIR, PageIR
from fidelpdf.layout.types import block_text, group_key, passthrough_key

_NUMERIC_RE = re.compile(r"^[\s\d.,:;/\-–—+()%#№]*$")
_SKIP_TYPES = frozenset({"display_math"})
_OUTLIER_RATIO = 0.15


@dataclass
class GroupMap:
    groups: dict[str, list[str]] = field(default_factory=dict)
    assignment: dict[str, str] = field(default_factory=dict)
    passthrough: set[str] = field(default_factory=set)
    promoted: dict[str, str] = field(default_factory=dict)
    rank_of_block: dict[str, int] = field(default_factory=dict)


def _eligible(block: BlockIR) -> bool:
    if block.locked or getattr(block, "erased", False) or block.user_edited or block.custom_font_size:
        return False
    if block.block_type in _SKIP_TYPES:
        return False
    if block.writing_mode != "horizontal" or abs(block.rotation) > 1e-3:
        return False
    return bool(block_text(block).strip())


def _role(block: BlockIR) -> str:
    if block.block_type == "title":
        return "title"
    if block.block_type in ("header", "footer"):
        return "header_footer"
    if block.block_type == "table_cell":
        return "table"
    if block.block_type == "caption":
        return "caption"
    return "body"


def _cluster_ranks(sizes: list[float], tolerance: float) -> dict[float, int]:
    """Map each distinct source size to a descending rank (0 = largest)."""
    rank_of: dict[float, int] = {}
    reps: list[float] = []
    for size in sorted({round(s, 2) for s in sizes}, reverse=True):
        if not reps or abs(size - reps[-1]) / max(reps[-1], 1e-6) > tolerance:
            reps.append(size)
        rank_of[size] = len(reps) - 1
    return rank_of


def _weighted_mode(items: list[tuple[float, int]]) -> float:
    acc: dict[float, int] = {}
    for size, weight in items:
        acc[size] = acc.get(size, 0) + max(weight, 1)
    return max(acc.items(), key=lambda kv: kv[1])[0]


def _table_intent(
    blocks: list[BlockIR],
    pages: list[PageIR],
    rank_of: dict[float, int],
    policy: str,
) -> tuple[dict[str, str], dict[str, str], set[str]]:
    """Return (assignment_override, promoted_audit, passthrough_ids)."""
    cell_of: dict[str, tuple[str, int]] = {}
    for page in pages:
        for grid in page.table_grids:
            for cell in grid.cells:
                cell_of[cell.cell_id] = (grid.id, int(cell.col))

    table_cells: dict[str, list[BlockIR]] = {}
    for block in blocks:
        ref = block.table_cell_ref
        if ref and ref in cell_of:
            table_cells.setdefault(cell_of[ref][0], []).append(block)
    if not table_cells:
        return {}, {}, set()

    column_items: dict[tuple[str, int], list[tuple[float, int]]] = {}
    cell_numeric: dict[str, bool] = {}
    column_hits: dict[tuple[str, int], int] = {}
    column_total: dict[tuple[str, int], int] = {}
    table_items: dict[str, list[tuple[float, int]]] = {}
    for table_id, cells in table_cells.items():
        for block in cells:
            col = cell_of[block.table_cell_ref or ""][1]
            size = round(max(float(block.style.font_size), 1.0), 2)
            weight = len(block_text(block))
            column_items.setdefault((table_id, col), []).append((size, weight))
            table_items.setdefault(table_id, []).append((size, weight))
            cell_numeric[block.id] = bool(_NUMERIC_RE.fullmatch(block_text(block).strip()))
            column_total[(table_id, col)] = column_total.get((table_id, col), 0) + 1
            if cell_numeric[block.id]:
                column_hits[(table_id, col)] = column_hits.get((table_id, col), 0) + 1

    column_mode = {key: _weighted_mode(items) for key, items in column_items.items()}
    table_mode = {tid: _weighted_mode(items) for tid, items in table_items.items()}

    override: dict[str, str] = {}
    promoted: dict[str, str] = {}
    passthrough: set[str] = set()
    rank_counts: dict[tuple[str, int], int] = {}
    for table_id, cells in table_cells.items():
        for block in cells:
            _, col = cell_of[block.table_cell_ref or ""]
            rank = rank_of.get(round(max(float(block.style.font_size), 1.0), 2), 0)
            rank_counts[(table_id, rank)] = rank_counts.get((table_id, rank), 0) + 1

    for table_id, cells in table_cells.items():
        for block in cells:
            _, col = cell_of[block.table_cell_ref or ""]
            size = round(max(float(block.style.font_size), 1.0), 2)
            rank = rank_of.get(size, 0)
            if policy == "unify":
                target_size = table_mode[table_id]
                override[block.id] = group_key(rank_of.get(target_size, rank), "table")
                if rank_of.get(target_size, rank) != rank:
                    promoted[block.id] = "unify"
                continue
            numeric_ratio = column_hits.get((table_id, col), 0) / max(column_total.get((table_id, col), 1), 1)
            if cell_numeric.get(block.id, False) and numeric_ratio >= 0.5:
                passthrough.add(block.id)
                override[block.id] = passthrough_key(table_id, col)
                continue
            mode = column_mode[(table_id, col)]
            is_outlier = (
                rank_counts.get((table_id, rank), 0) < 2
                and abs(size - mode) / max(mode, 1e-6) > _OUTLIER_RATIO
            )
            if is_outlier:
                override[block.id] = group_key(rank_of.get(mode, rank), "table")
                promoted[block.id] = "outlier"
    return override, promoted, passthrough


def infer_groups(pages: list[PageIR], cfg: LayoutConfig) -> GroupMap:
    """Assign every eligible block to `(rank, role)` (or a table passthrough group)."""
    blocks = [b for page in pages for b in page.blocks if _eligible(b)]
    rank_of = _cluster_ranks([float(b.style.font_size) for b in blocks], cfg.tolerance)

    override, promoted, passthrough = _table_intent(blocks, pages, rank_of, cfg.table_policy)

    gm = GroupMap(promoted=promoted, passthrough=passthrough)
    for block in blocks:
        rank = rank_of.get(round(max(float(block.style.font_size), 1.0), 2), 0)
        gm.rank_of_block[block.id] = rank
        key = override.get(block.id) or group_key(rank, _role(block))
        gm.assignment[block.id] = key
        gm.groups.setdefault(key, []).append(block.id)
    return gm
