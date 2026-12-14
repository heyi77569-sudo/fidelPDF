"""Global type-scale solver tests (docs/TYPE_SCALE_SOLVER.md)."""

from __future__ import annotations

from typing import Any

import pytest

from fidelpdf.config import LayoutConfig
from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    IRDocument,
    DocMeta,
    PageIR,
    PagePreflight,
    TableCell,
    TableGrid,
)
from fidelpdf.layout.engine import normalize_document, normalize_page
from fidelpdf.layout.groups import infer_groups
from fidelpdf.layout.measure import clear_curve_cache
from fidelpdf.passes.pass7_typesetter import run_pass7_typeset, typeset_page


@pytest.fixture(autouse=True)
def _clean_cache():
    clear_curve_cache()
    yield
    clear_curve_cache()


def _page(blocks: list[BlockIR], tables: list[TableGrid] | None = None, index: int = 0) -> PageIR:
    return PageIR(
        page_index=index,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        table_grids=tables or [],
        blocks=blocks,
    )


def _block(
    bid: str,
    text: str,
    *,
    fs: float = 10.0,
    bbox: tuple[float, float, float, float] = (50.0, 100.0, 350.0, 120.0),
    role: str = "paragraph",
    **kwargs: Any,
) -> BlockIR:
    return BlockIR(
        id=bid,
        block_type=role,  # type: ignore[arg-type]
        src_bbox=list(bbox),
        layout_bbox=list(bbox),
        src_text=text,
        dst_text=text,
        style=BlockStyle(font_size=fs, line_height=1.2),
        **kwargs,
    )


def _ir(pages: list[PageIR]) -> IRDocument:
    return IRDocument(
        job_id="scale_test",
        doc_meta=DocMeta(source_lang="en", target_lang="zh"),
        pages=pages,
    )


def _cfg(**overrides: Any) -> LayoutConfig:
    base = LayoutConfig()
    for key, value in overrides.items():
        setattr(base, key, value)
    return base


def test_rank_clustering_preserves_source_hierarchy() -> None:
    page = _page(
        [
            _block("t", "Heading", fs=18.0, bbox=(50.0, 60.0, 400.0, 85.0), role="title"),
            _block("s", "Sub heading", fs=14.0, bbox=(50.0, 90.0, 400.0, 110.0), role="title"),
            _block("b", "Body text that is a little longer.", fs=10.0),
        ]
    )
    gm = infer_groups([page], _cfg())
    assert gm.rank_of_block["t"] == 0
    assert gm.rank_of_block["s"] == 1
    assert gm.rank_of_block["b"] == 2
    assert gm.assignment["t"].endswith(":title")
    assert gm.assignment["b"].endswith(":body")


def test_quantile_keeps_group_scale_and_escapes_outlier() -> None:
    blocks = [_block(f"b{i}", "Short roomy line.", fs=10.0) for i in range(9)]
    blocks.append(_block("tight", "A much longer line " * 12, fs=10.0))
    page = _page(blocks)
    typeset_page(page)
    report = normalize_page(page, _cfg(quantile=0.9))
    plan = report.groups[0]
    assert plan.scale == 1.0, f"quantile 0.9 should ignore one outlier, got {plan.scale}"
    assert "tight" in plan.escapes
    assert page.blocks[-1].typeset_result is not None
    assert page.blocks[-1].typeset_result.escape == "compress"


def test_quantile_one_drags_group_to_tightest_block() -> None:
    blocks = [_block(f"b{i}", "Short roomy line.", fs=10.0) for i in range(3)]
    blocks.append(_block("tight", "A much longer line " * 12, fs=10.0))
    page = _page(blocks)
    typeset_page(page)
    report = normalize_page(page, _cfg(quantile=1.0))
    plan = report.groups[0]
    assert plan.scale < 1.0
    assert not plan.escapes, "q=1.0 must fit every block, so no escapes are allowed"


def test_pava_respects_floor_per_role() -> None:
    title = _block("title", "A very long title that needs a smaller size " * 3, fs=18.0, bbox=(50.0, 40.0, 500.0, 90.0), role="title")
    body = _block("body", "Body.", fs=10.0)
    page = _page([title, body])
    typeset_page(page)
    report = normalize_page(page, _cfg(quantile=1.0))
    for plan in report.groups:
        assert plan.scale >= plan.floor_scale - 1e-6, (plan.role, plan.scale, plan.floor_scale)


def test_pava_is_monotone_within_a_role() -> None:
    h1 = _block("h1", "Heading", fs=18.0, bbox=(50.0, 40.0, 350.0, 70.0), role="title")
    h2 = _block("h2", "Sub heading with a much longer translated line " * 3, fs=14.0, bbox=(50.0, 80.0, 350.0, 100.0), role="title")
    page = _page([h1, h2])
    typeset_page(page)
    report = normalize_page(page, _cfg(quantile=1.0))
    scales = {p.rank: p.scale for p in report.groups if p.role == "title"}
    assert scales[0] >= scales[1] - 1e-6, scales


def test_normalized_group_shares_exactly_one_size() -> None:
    page = _page(
        [
            _block("a", "One paragraph of prose.", fs=10.0, bbox=(50.0, 100.0, 300.0, 130.0)),
            _block("b", "Another paragraph of prose that is much longer than the first one and wraps.", fs=10.0, bbox=(50.0, 140.0, 300.0, 190.0)),
        ]
    )
    typeset_page(page)
    report = normalize_page(page, _cfg(quantile=1.0))
    assert report.group_count == 1
    sizes = {round(b.typeset_result.fitted_font_size, 3) for b in page.blocks if b.typeset_result}
    assert len(sizes) == 1, sizes
    assert report.scale_variance() == 0.0


def test_floor_keeps_text_readable_and_marks_overflow() -> None:
    """可读性下限是「优先约束」而非「硬约束」。

    20x10pt 的盒子里塞 80 个词，在任何字号下都放不下：此时让位于可排下（避免文字互相
    压字），但**最多下探到 floor 的 90%（硬地板 0.5 倍）**，并且必须记
    `WARN_FONT_SCALE_ESCAPE` 留痕，由调用方决定压缩或重排。
    """
    page = _page([_block("tiny", "Long text " * 40, fs=10.0, bbox=(50.0, 100.0, 70.0, 110.0))])
    typeset_page(page)
    normalize_page(page, _cfg(quantile=1.0))
    tr = page.blocks[0].typeset_result
    assert tr is not None
    # 绝不把整行拖到 4.96pt（docs/TYPE_SCALE_SOLVER.md §4）
    assert tr.fitted_font_size >= 9.0 * 0.9 - 1e-6
    assert "WARN_FONT_SCALE_ESCAPE" in page.blocks[0].warnings


def _grid(table_id: str, rows: int, cols: int, *, w: float = 100.0, h: float = 24.0) -> TableGrid:
    cells = []
    for r in range(rows):
        for c in range(cols):
            cells.append(
                TableCell(
                    cell_id=f"{table_id}_r{r}_c{c}",
                    row=r,
                    col=c,
                    bbox=[50.0 + c * w, 480.0 + r * h, 50.0 + (c + 1) * w, 480.0 + (r + 1) * h],
                )
            )
    return TableGrid(
        id=table_id,
        bbox=[50.0, 480.0, 50.0 + cols * w, 480.0 + rows * h],
        row_count=rows,
        col_count=cols,
        cells=cells,
    )


def _cell_block(cell: TableCell, text: str, fs: float = 10.0) -> BlockIR:
    return BlockIR(
        id=f"blk_{cell.cell_id}",
        block_type="table_cell",
        table_cell_ref=cell.cell_id,
        src_bbox=list(cell.bbox),
        layout_bbox=list(cell.bbox),
        src_text=text,
        dst_text=text,
        style=BlockStyle(font_size=fs),
    )


def _table_page(outlier_fs: float | None = None) -> PageIR:
    grid = _grid("t1", 3, 3)
    texts = [
        ["No.", "Item", "Unit"],
        ["1", "Dinocap", "mg/kg"],
        ["2", "Chlorfenvinphos", "mg/kg"],
    ]
    blocks = []
    for cell in grid.cells:
        fs = 10.0
        if outlier_fs is not None and cell.cell_id.endswith("_r2_c2"):
            fs = outlier_fs
        blocks.append(_cell_block(cell, texts[cell.row][cell.col], fs))
    return _page(blocks, tables=[grid])


def test_numeric_column_is_passthrough() -> None:
    page = _table_page()
    typeset_page(page)
    normalize_page(page, _cfg(quantile=1.0))
    numeric = next(b for b in page.blocks if b.table_cell_ref == "t1_r1_c0")
    assert numeric.typeset_result is not None
    assert numeric.typeset_result.group_id.startswith("pass:")
    assert numeric.typeset_result.target_scale == 1.0


def test_single_small_cell_is_promoted_under_preserve_policy() -> None:
    page = _table_page(outlier_fs=8.0)
    typeset_page(page)
    gm = infer_groups([page], _cfg())
    stray = next(b for b in page.blocks if b.table_cell_ref == "t1_r2_c2")
    assert gm.assignment[stray.id] == "r0:table"
    assert gm.promoted.get(stray.id) == "outlier"


def test_unify_policy_puts_whole_table_on_one_rank() -> None:
    page = _table_page(outlier_fs=8.0)
    typeset_page(page)
    gm = infer_groups([page], _cfg(table_policy="unify"))
    groups = {gm.assignment[b.id] for b in page.blocks}
    assert groups == {"r0:table"}, groups


def test_normalization_is_idempotent() -> None:
    page = _page(
        [
            _block("a", "First paragraph that fits.", fs=10.0, bbox=(50.0, 100.0, 260.0, 130.0)),
            _block("b", "Second paragraph with a much longer translated sentence that wraps.", fs=10.0, bbox=(50.0, 140.0, 260.0, 190.0)),
        ]
    )
    typeset_page(page)
    normalize_page(page, _cfg(quantile=1.0))
    snap = [(b.id, list(b.layout_bbox), b.typeset_result.fitted_font_size, b.typeset_result.target_scale) for b in page.blocks]
    normalize_page(page, _cfg(quantile=1.0))
    snap2 = [(b.id, list(b.layout_bbox), b.typeset_result.fitted_font_size, b.typeset_result.target_scale) for b in page.blocks]
    assert snap == snap2


def test_engine_flag_defaults_to_legacy_and_switches_to_global(monkeypatch) -> None:
    page = _page([_block("a", "One paragraph.", fs=10.0), _block("b", "Two paragraph.", fs=10.0)])
    ir = _ir([page])
    run_pass7_typeset(ir)
    assert all(b.typeset_result and b.typeset_result.group_id is None for b in page.blocks)

    monkeypatch.setenv("FIDELPDF_LAYOUT_ENGINE", "global")
    run_pass7_typeset(ir)
    assert all(b.typeset_result and b.typeset_result.group_id for b in page.blocks)


def test_document_scope_shares_one_scale_across_pages() -> None:
    p0 = _page([_block("p0a", "Short page zero text.", fs=10.0, bbox=(50.0, 100.0, 300.0, 130.0))], index=0)
    p1 = _page([_block("p1a", "A much longer page one paragraph that needs more room to fit.", fs=10.0, bbox=(50.0, 100.0, 300.0, 170.0))], index=1)
    ir = _ir([p0, p1])
    for page in ir.pages:
        typeset_page(page)
    report = normalize_document(ir, _cfg(quantile=1.0))
    assert report.group_count == 1
    assert report.scale_variance() == 0.0
    sizes = {b.typeset_result.fitted_font_size for page in ir.pages for b in page.blocks if b.typeset_result}
    assert len(sizes) == 1, sizes


def test_escape_clears_after_compression() -> None:
    short = _block("short", "Short.", fs=10.0, bbox=(50.0, 100.0, 260.0, 120.0))
    long = _block("long", "A very long translated sentence that will not fit. " * 4, fs=10.0, bbox=(50.0, 130.0, 260.0, 150.0))
    page = _page([short, long])
    typeset_page(page)
    normalize_page(page, _cfg(quantile=0.9))
    assert long.typeset_result is not None and long.typeset_result.escape == "compress"

    long.dst_text = "Short."
    typeset_page(page)
    normalize_page(page, _cfg(quantile=0.9))
    assert long.typeset_result is not None
    assert long.typeset_result.escape is None
    assert "WARN_FONT_SCALE_ESCAPE" not in long.warnings

