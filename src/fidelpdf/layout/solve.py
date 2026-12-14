"""Group scale selection: robust quantile + PAVA hierarchy + escape classification.

For a group the feasible uniform scale is bounded by every member's `m_b`; taking the
minimum would let one pathological block shrink the whole group, so the solver takes a high
quantile (default 0.9) and routes the few blocks below it through an escape hatch
(compress / overflow). That is the exact optimum of the cost model in
docs/TYPE_SCALE_SOLVER.md §2.3 under uniform escape costs.
"""

from __future__ import annotations

import math

from fidelpdf.config import LayoutConfig
from fidelpdf.layout.groups import GroupMap
from fidelpdf.layout.types import BlockCurve, GroupPlan, block_text, parse_group_key

_EPS = 1e-6


def _quantile_desc(values: list[float], q: float) -> float:
    """Nearest-rank quantile over a descending list (q=1.0 -> the tightest block fits all)."""
    if not values:
        return 1.0
    vals = sorted(values, reverse=True)
    if len(vals) == 1:
        return vals[0]
    q = min(max(q, 0.0), 1.0)
    idx = int(math.floor(q * (len(vals) - 1)))
    return vals[min(max(idx, 0), len(vals) - 1)]


def _group_floor(members: list[str], blocks_by_id: dict[str, object], cfg: LayoutConfig) -> float:
    floors = []
    for bid in members:
        block = blocks_by_id.get(bid)
        if block is None:
            continue
        fs0 = max(float(getattr(block, "style").font_size), 1e-6)
        floors.append(min(1.0, max(cfg.floor_ratio, cfg.floor_pt / fs0)))
    return max(floors, default=cfg.floor_ratio)


def _enforce_hierarchy(plans: list[GroupPlan]) -> None:
    """Weighted PAVA **per role**: within a role, scale must not increase as rank increases.

    Roles are not comparable (a 12pt caption and 12pt body legitimately scale differently),
    and pooling all ranks through a single `min` made one tight block drag every smaller rank
    down. Floors stay hard: if a pooled value would drop below a group's readability floor,
    the floor wins and the hierarchy softens.
    """
    by_role: dict[str, list[GroupPlan]] = {}
    for plan in plans:
        by_role.setdefault(plan.role, []).append(plan)
    for role_plans in by_role.values():
        role_plans.sort(key=lambda p: p.rank)
        weights = [max(len(p.members), 1) for p in role_plans]
        stack: list[list[float]] = []
        for plan, weight in zip(role_plans, weights):
            stack.append([plan.scale * weight, float(weight), 1.0])
            while len(stack) > 1 and stack[-2][0] / stack[-2][1] < stack[-1][0] / stack[-1][1] - 1e-12:
                wv1, w1, c1 = stack.pop()
                wv0, w0, c0 = stack.pop()
                stack.append([wv0 + wv1, w0 + w1, c0 + c1])
        pooled: list[float] = []
        for wv, weight, count in stack:
            pooled.extend([wv / weight] * int(count))
        for plan, value in zip(role_plans, pooled):
            plan.scale = round(max(value, plan.floor_scale), 4)


def build_plans(
    gm: GroupMap,
    curves: dict[str, BlockCurve],
    blocks_by_id: dict[str, object],
    cfg: LayoutConfig,
) -> dict[str, GroupPlan]:
    """Solve one uniform scale per group and classify members that need an escape hatch."""
    plans: dict[str, GroupPlan] = {}
    for gid, members in gm.groups.items():
        if gid.startswith("pass:"):
            plans[gid] = GroupPlan(group_id=gid, rank=-1, role="passthrough", scale=1.0, members=list(members))
            continue
        cols = [curves[bid] for bid in members if bid in curves]
        if not cols:
            continue
        rank, role = parse_group_key(gid)
        floor_scale = _group_floor(members, blocks_by_id, cfg)
        scale = _quantile_desc([c.max_scale for c in cols], cfg.quantile)
        plans[gid] = GroupPlan(
            group_id=gid,
            rank=rank,
            role=role,
            scale=round(min(1.0, max(scale, floor_scale)), 4),
            members=list(members),
            floor_scale=round(floor_scale, 4),
        )

    _enforce_hierarchy([p for p in plans.values() if p.rank >= 0])

    for plan in plans.values():
        if plan.rank < 0:
            continue
        for bid in plan.members:
            curve = curves.get(bid)
            if curve is None:
                continue
            if curve.max_scale + _EPS < plan.scale:
                block = blocks_by_id.get(bid)
                plan.escapes[bid] = "compress" if block is not None and _compressible(block) else "overflow"
    return plans


def _compressible(block: object) -> bool:
    """Any non-empty prose can be shortened; only an empty block is a hard overflow."""
    return bool(block_text(block).strip())
