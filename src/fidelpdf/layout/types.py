"""Dataclasses for the global type-scale solver (docs/TYPE_SCALE_SOLVER.md)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

EscapeKind = Literal["compress", "expand", "reflow", "overflow"]


@dataclass(frozen=True)
class BlockCurve:
    """Largest feasible scale for one block, plus its wrap at that scale."""

    block_id: str
    max_scale: float
    lines: tuple[str, ...]
    tok_lines: tuple[tuple[str, ...], ...]
    max_lw: float


@dataclass
class GroupPlan:
    """One style group solved onto a single scale."""

    group_id: str
    rank: int
    role: str
    scale: float
    members: list[str] = field(default_factory=list)
    escapes: dict[str, EscapeKind] = field(default_factory=dict)
    floor_scale: float = 0.0


@dataclass
class ScaleReport:
    """Outcome of one normalization pass (page or document scope)."""

    scope: str
    groups: list[GroupPlan] = field(default_factory=list)
    normalized_blocks: int = 0
    escape_blocks: int = 0

    @property
    def group_count(self) -> int:
        return len(self.groups)

    def scale_variance(self) -> float:
        """Population variance of group scales (0 when every group shares one scale)."""
        vals = [g.scale for g in self.groups]
        if len(vals) < 2:
            return 0.0
        mean = sum(vals) / len(vals)
        return sum((v - mean) ** 2 for v in vals) / len(vals)

    def min_scale(self) -> float:
        return min((g.scale for g in self.groups), default=1.0)


def group_key(rank: int, role: str) -> str:
    return f"r{rank}:{role}"


def passthrough_key(table_id: str, col: int) -> str:
    return f"pass:{table_id}:{col}"


def parse_group_key(key: str) -> tuple[int, str]:
    """Split `r{rank}:{role}` (or a passthrough key) back into rank/role."""
    if key.startswith("pass:"):
        return -1, "passthrough"
    head, _, role = key.partition(":")
    try:
        rank = int(head[1:])
    except (ValueError, IndexError):
        rank = 0
    return rank, role or "body"


def block_text(block: object) -> str:
    """Translated text when present, otherwise the source text."""
    dst: Optional[str] = getattr(block, "dst_text", None)
    return dst if dst is not None else str(getattr(block, "src_text", ""))
