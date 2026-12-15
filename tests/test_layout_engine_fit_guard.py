"""Global type-scale solver：提交前的「放得下」兜底与行内标签保护。

回归来源（2026-12 全量语料 A/B）：Arm B（`FIDELPDF_LAYOUT_ENGINE=global` +
`FIDELPDF_FONT_SCALE_SYNC=doc`）在 28/28 份样本上把渲染字形碰撞从 13,372 抬到
19,418、溢出块从 1,493 抬到 3,528。根因有两条：

1. `feasible_curve` 按 **intent 盒**测量，而 Pass 7 会合法地把 `layout_bbox` 撑大
   （借沟槽宽度 / 向下 clearance）。于是曲线认为「scale 1.0 可行」，提交后行数却超过
   真实渲染盒，文字压到下一块上。
2. 单行「行内标签」框（如 `Received: 2026-03-23`）的框高只是字形框，fitter 靠向左右
   邻块借白才放下；重新换行必然拆成多行并压邻居。
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from fidelpdf.config import LayoutConfig  # noqa: E402
from fidelpdf.errors import WARN_OVERFLOW  # noqa: E402
from fidelpdf.ir.schema import (  # noqa: E402
    BlockIR,
    BlockStyle,
    PageIR,
    PagePreflight,
    TypesetResult,
)
from fidelpdf.layout.engine import _enforce_fit, _is_inline_label  # noqa: E402


def _page(*blocks: BlockIR) -> PageIR:
    return PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=list(blocks),
    )


def _block(bid: str, bbox: list[float], lines: list[str], fs: float, lh: float = 1.28) -> BlockIR:
    return BlockIR(
        id=bid,
        src_bbox=bbox,
        layout_bbox=bbox,
        intent_bbox=bbox,
        src_text="word " * 40,
        dst_text="word " * 40,
        style=BlockStyle(font_size=fs, line_height=lh),
        typeset_result=TypesetResult(
            fitted_font_size=fs,
            fitted_line_height=lh,
            lines=lines,
            line_tokens=[[ln] for ln in lines],
        ),
    )


def test_inline_label_detection() -> None:
    tight = _block("b1", [54.0, 332.0, 143.0, 338.0], ["Received"], 9.0)  # 6pt 框，单行
    tall = _block("b2", [54.0, 400.0, 540.0, 500.0], ["a", "b"], 9.0)
    assert _is_inline_label(tight, 6.0)
    assert not _is_inline_label(tall, 100.0)


def test_enforce_fit_shrinks_a_block_that_overflows_its_box() -> None:
    """盒高 203pt 却提交 22 行 → 必须缩到放得下，而不是留着压下一块。"""
    lines = [f"line {i}" for i in range(22)]
    block = _block("b1", [54.0, 408.0, 297.0, 611.0], lines, 9.0, lh=1.277)
    page = _page(block)
    assert block.typeset_result is not None
    before = block.typeset_result.fitted_font_size

    shrunk, still = _enforce_fit(page, LayoutConfig(engine="global", font_scale_sync="doc"))

    tr = block.typeset_result
    assert tr is not None
    assert shrunk == 1 and still == 0
    assert tr.fitted_font_size < before
    needed = tr.fitted_font_size + (len(tr.lines) - 1) * tr.fitted_font_size * tr.fitted_line_height
    assert needed <= 203.3 * 1.05 + 0.01


def test_enforce_fit_leaves_fitting_blocks_untouched() -> None:
    block = _block("b1", [54.0, 408.0, 297.0, 611.0], ["one", "two"], 9.0)
    page = _page(block)
    before = block.typeset_result.model_dump()
    shrunk, still = _enforce_fit(page, LayoutConfig(engine="global", font_scale_sync="doc"))
    assert (shrunk, still) == (0, 0)
    assert block.typeset_result.model_dump() == before


def test_enforce_fit_flags_when_even_floor_cannot_fit() -> None:
    """8 行文字塞进 6pt 高的框：连 floor 都放不下时保留 WARN_OVERFLOW 交给门禁。"""
    lines = [f"line {i}" for i in range(8)]
    block = _block("b1", [54.0, 100.0, 200.0, 106.0], lines, 9.0)
    page = _page(block)
    shrunk, still = _enforce_fit(page, LayoutConfig(engine="global", font_scale_sync="doc"))
    assert still == 1
    assert WARN_OVERFLOW in block.warnings


def test_locked_and_math_blocks_are_never_rewrapped() -> None:
    locked = _block("b1", [54.0, 408.0, 297.0, 611.0], ["x"] * 30, 9.0)
    locked.locked = True
    math = _block("b2", [54.0, 100.0, 297.0, 200.0], ["y"] * 30, 9.0)
    math.block_type = "display_math"
    page = _page(locked, math)
    shrunk, still = _enforce_fit(page, LayoutConfig(engine="global", font_scale_sync="doc"))
    assert (shrunk, still) == (0, 0)


def test_drawn_height_matches_pass9_paint_extent() -> None:
    """判定必须用真实绘制高度，而不是盒高的百分比容差。

    32 行 8.73pt 段落放进 337.7pt 的盒子：`_fits_height` 的 5% 容差放出 16.9pt，实测
    Pass 9 绘制高度 361.0pt，越界 23pt 压住下一块（oxazine 第 6 页 p5_b5）。
    """
    from fidelpdf.layout.engine import _drawn_height

    assert round(_drawn_height(32, 8.73, 1.3), 1) == 361.0
    assert round(_drawn_height(1, 9.0, 1.2), 2) == 9.45
    # 该块在 337.7pt 的盒子里放不下
    assert _drawn_height(32, 8.73, 1.3) > 337.7


def test_enforce_fit_shrinks_block_that_passes_legacy_tolerance() -> None:
    """即使 fitter 认为「在 5% 容差内放得下」，只要真实绘制高度越界就必须缩。"""
    from fidelpdf.layout.engine import _enforce_fit

    lines = [f"line {i}" for i in range(32)]
    block = _block("b1", [53.1, 75.7, 302.2, 413.4], lines, 8.73, lh=1.3)
    page = _page(block)
    shrunk, still = _enforce_fit(page, LayoutConfig(engine="global", font_scale_sync="doc"))
    tr = block.typeset_result
    assert tr is not None
    assert shrunk == 1 and still == 0
    # 缩完后真实绘制高度必须落在 337.7pt 盒子内（0.75pt 为取整余量）
    painted = 1.05 * tr.fitted_font_size + (len(tr.lines) - 1) * tr.fitted_font_size * tr.fitted_line_height
    assert painted <= 337.7 + 0.75


def test_table_cells_are_never_treated_as_inline_labels() -> None:
    """表格单元格不得享受「行内标签」豁免。

    单元格高度就是行高（6.9pt），9.7pt 的单行文字必然画不下；若被当成行内标签跳过，
    溢出就被静默掩盖（实测 organoids 第 35 页 54 个单元格全被判「已放下」）。
    """
    from fidelpdf.layout.engine import _is_inline_label

    cell = _block("b1", [90.5, 74.9, 137.9, 81.8], ["zhang j"], 9.70)
    cell.table_cell_ref = "tbl1_r0_c0"
    assert not _is_inline_label(cell, 6.9)

    label = _block("b2", [54.0, 332.0, 143.0, 338.0], ["Received"], 9.0)
    assert _is_inline_label(label, 6.0)


def test_fit_guard_clears_false_overflow_warning() -> None:
    """复核放得下时必须撤掉 fitter 的误报溢出告警。

    jike 检验报告第 3 页 315 个 11pt 单元格里 63 个被 fitter 标了 WARN_OVERFLOW，
    但真实绘制高度 9.5pt < 10.6pt 盒高；QA 同时读 block.warnings 与
    typeset_result.warning，两处都必须清掉。
    """
    block = _block("b1", [300.0, 500.0, 340.0, 510.6], ["mg/kg"], 9.0)
    block.table_cell_ref = "tbl1_r0_c2"  # 单元格不享受行内标签豁免
    block.warnings = [WARN_OVERFLOW]
    assert block.typeset_result is not None
    block.typeset_result.warning = WARN_OVERFLOW
    page = _page(block)

    _enforce_fit(page, LayoutConfig(engine="global", font_scale_sync="doc"))

    assert WARN_OVERFLOW not in block.warnings
    assert block.typeset_result is not None and block.typeset_result.warning != WARN_OVERFLOW


def test_same_cell_stacking_is_clamped_vertically() -> None:
    """合并单元格里的多个行组不能互相压：纵向钳制下边界到下一组的上边界。

    `_resolve_block_overlaps` 对同单元格的块有意不横向切（会把 `检|验` 切两半），
    于是 Pass 7 的 clearance 扩盒让它们叠在一起（organoids 23-30 页各 6-7 对）。
    """
    from fidelpdf.layout.engine import _clamp_same_cell_stacking

    upper = _block("b1", [94.0, 704.0, 166.0, 760.0], ["DOI"], 9.0)
    upper.table_cell_ref = "tbl1_r2_c0"
    lower = _block("b2", [94.0, 716.0, 166.0, 730.0], ["BIOL"], 9.0)
    lower.table_cell_ref = "tbl1_r2_c0"
    page = _page(upper, lower)

    assert _clamp_same_cell_stacking(page) == 1
    assert upper.layout_bbox[3] <= lower.layout_bbox[1] + 0.01


def test_same_cell_siblings_on_one_row_are_left_alone() -> None:
    """起点几乎同高的两块是同一行的左右两半，纵向钳制会把文字压扁。"""
    from fidelpdf.layout.engine import _clamp_same_cell_stacking

    left = _block("b1", [324.0, 534.0, 400.0, 567.0], ["a"], 9.0)
    left.table_cell_ref = "tbl1_r1_c4"
    right = _block("b2", [357.0, 533.0, 456.0, 539.0], ["b"], 6.4)
    right.table_cell_ref = "tbl1_r1_c4"
    page = _page(left, right)

    assert _clamp_same_cell_stacking(page) == 0
