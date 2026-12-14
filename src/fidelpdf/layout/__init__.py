"""Global type-scale solver (docs/TYPE_SCALE_SOLVER.md)."""

from fidelpdf.layout.engine import normalize_document, normalize_page
from fidelpdf.layout.groups import GroupMap, infer_groups
from fidelpdf.layout.measure import feasible_curve, floor_scale_for
from fidelpdf.layout.solve import build_plans
from fidelpdf.layout.types import BlockCurve, GroupPlan, ScaleReport

__all__ = [
    "BlockCurve",
    "GroupMap",
    "GroupPlan",
    "ScaleReport",
    "build_plans",
    "feasible_curve",
    "floor_scale_for",
    "infer_groups",
    "normalize_document",
    "normalize_page",
]
