"""语料回归门禁：增量友好、只看净增、能点名最差页。

门禁的意义是「用户后续丢进新 PDF 时能自动发现并定位排版问题」，所以测试围绕
三件事：
  1. 源稿自身坏的文档不判失败（净增为 0）；
  2. 真净增超标时失败，并且失败信息里带页码；
  3. 与基线对比时，任何指标恶化都点名。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for p in (str(_ROOT / "src"), str(_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import argparse  # noqa: E402

from scripts.corpus_gate import (  # noqa: E402
    _compare_baseline,
    _doc_defects,
    _threshold_failures,
    _worst_pages,
)


def _row(
    rel: str = "01_tables_reports/a.pdf",
    col: int = 0,
    src_col: int = 0,
    oob: int = 0,
    src_oob: int = 0,
    overflow: int = 0,
    ghost: int = 0,
    fallback: int = 0,
    pages: list[dict] | None = None,
) -> dict:
    return {
        "rel_path": rel,
        "a": {"pages_evaluated": 2},
        "b": {
            "pages_evaluated": 2,
            "total_rendered_collisions": col,
            "source_rendered_collisions": src_col,
            "total_width_oob": oob,
            "source_width_oob": src_oob,
            "total_overflow_blocks": overflow,
            "total_ghost_chars": ghost,
            "total_fallback_blocks": fallback,
            "pages": pages or [],
        },
    }


def _args(**kw) -> argparse.Namespace:
    base = dict(max_net_collisions=60, max_net_oob=12, max_overflow=220)
    base.update(kw)
    return argparse.Namespace(**base)


def test_defects_are_net_of_source() -> None:
    d = _doc_defects(_row(col=700, src_col=1634, oob=8, src_oob=40))
    assert d["net_collisions"] == 0  # 源稿更差 -> 净增 0
    assert d["net_oob"] == 0


def test_threshold_passes_healthy_document() -> None:
    assert _threshold_failures([_row(col=10, overflow=5)], _args()) == []


def test_threshold_fails_on_real_regression() -> None:
    fails = _threshold_failures([_row(col=500, overflow=900)], _args())
    assert len(fails) == 2
    assert any("净增碰撞" in f for f in fails)
    assert any("溢出块" in f for f in fails)


def test_ghost_and_fallback_are_always_failures() -> None:
    fails = _threshold_failures([_row(ghost=1, fallback=2)], _args())
    assert any("重影" in f for f in fails)
    assert any("翻译回退" in f for f in fails)


def test_strict_mode_zeroes_every_threshold() -> None:
    args = _args(max_net_collisions=0, max_net_oob=0, max_overflow=0)
    assert _threshold_failures([_row(col=1)], args)


def test_worst_pages_points_at_the_bad_page() -> None:
    pages = [
        {"page_index": 0, "rendered_glyph_collisions": 0, "overflow_blocks": 0, "width_oob_blocks": 0},
        {"page_index": 7, "rendered_glyph_collisions": 42, "overflow_blocks": 3, "width_oob_blocks": 1},
    ]
    txt = _worst_pages(_row(pages=pages))
    assert "p8" in txt and "col42" in txt


def test_baseline_comparison_names_every_regressed_metric() -> None:
    current = [_row(rel="d.pdf", col=30, overflow=10, ghost=2)]
    baseline = {"d.pdf": _row(rel="d.pdf", col=10, overflow=10, ghost=0)}
    problems = _compare_baseline(current, baseline)
    assert any("净增碰撞 10 -> 30" in p for p in problems)
    assert any("重影字符 0 -> 2" in p for p in problems)
    # 没变的指标不点
    assert not any("溢出块" in p for p in problems)


def test_baseline_missing_document_is_not_a_regression() -> None:
    assert _compare_baseline([_row(rel="new.pdf", col=999)], {}) == []
