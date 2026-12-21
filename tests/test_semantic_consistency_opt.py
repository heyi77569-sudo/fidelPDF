"""Regression tests for FIX-047: full-doc term harvesting, bilingual context, Pass 6d, cross-page flow_link, CSV glossary."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fidelpdf.errors import WARN_TERM_MISS
from fidelpdf.ir.schema import (
    BlockIR,
    DocMeta,
    IRDocument,
    PageIR,
    PagePreflight,
    BlockStyle,
    TableCell,
    TableGrid,
)
from fidelpdf.passes.pass3_layout import finalize_cross_page_layout
from fidelpdf.passes.pass6_translator import (
    _build_batch_system_prompt,
    _build_stratified_prescan_sample,
    _find_same_column_prev_context,
    _harvest_doc_term_candidates,
    _reconcile_term_consistency,
    run_pass6_translate,
)


def _blk(
    bid: str,
    text: str,
    bbox: list[float] | None = None,
    *,
    block_type: str = "paragraph",
    font_size: float = 10.0,
    reading_order: int = 0,
    dst_text: str | None = None,
    locked: bool = False,
    warnings: list[str] | None = None,
    table_cell_ref: str | None = None,
) -> BlockIR:
    return BlockIR(
        id=bid,
        block_type=block_type,  # type: ignore[arg-type]
        src_bbox=bbox or [50.0, 100.0, 500.0, 140.0],
        layout_bbox=bbox or [50.0, 100.0, 500.0, 140.0],
        src_text=text,
        raw_src_text=text,
        dst_text=dst_text,
        style=BlockStyle(font_size=font_size),
        reading_order=reading_order,
        locked=locked,
        warnings=list(warnings or []),
        table_cell_ref=table_cell_ref,
    )


def _page(idx: int, blocks: list[BlockIR], height: float = 800.0) -> PageIR:
    return PageIR(
        page_index=idx,
        width=600.0,
        height=height,
        media_box=[0.0, 0.0, 600.0, height],
        crop_box=[0.0, 0.0, 600.0, height],
        preflight=PagePreflight(route_channel="native_vector"),
        blocks=blocks,
    )


def test_harvest_doc_term_candidates_covers_full_document_and_acronyms() -> None:
    pages = []
    for i in range(12):
        blks = [_blk(f"p{i}_b0", f"Routine paragraph {i} about standard setup steps.", reading_order=0)]
        if i == 10:
            blks.append(
                _blk(
                    f"p{i}_b1",
                    "We measure Metal Injection Molding (MIM) quality on every lot.",
                    reading_order=1,
                )
            )
            blks.append(
                _blk(
                    f"p{i}_b2",
                    "该工艺采用高致密粉末冶金烧结工艺，适用于精密结构件。",
                    reading_order=2,
                )
            )
        if i in (4, 11):
            blks.append(_blk(f"p{i}_b3", "Asia Pacific University campus guidelines apply.", reading_order=3))
        if i == 11:
            blks.append(_blk(f"p{i}_b4", "粉末冶金烧结工艺控制温度在合理范围。", reading_order=4))
            blks.append(_blk(f"p{i}_b5", "粉末冶金零件的强度高于常规件。", reading_order=5))
        pages.append(_page(i, blks))

    ir = IRDocument(job_id="test_harvest", doc_meta=DocMeta(source_lang="en", target_lang="zh"), pages=pages)
    cands = _harvest_doc_term_candidates(ir)
    assert any("Metal Injection Molding (MIM)" in c for c in cands)
    assert any("Asia Pacific University" in c for c in cands)
    assert any("粉末冶金" in c for c in cands)
    sample = _build_stratified_prescan_sample(ir)
    assert "CANDIDATE_TERMS (across all pages):" in sample
    assert "Metal Injection Molding (MIM)" in sample


def test_bilingual_prev_context_flows_across_same_page_batches() -> None:
    prompts: list[str] = []

    class _SeqProvider:
        model_name = "test-seq-llm"

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            prompts.append(system_prompt)
            if "terminology extractor" in system_prompt:
                return json.dumps({"doc_summary": "Technical overview.", "glossary": {}, "do_not_translate": []})
            data = json.loads(user_prompt)
            out = {}
            for k in data:
                if k == "p0_b0":
                    out[k] = "第一段关于金属注射成型工艺的完整说明。"
                else:
                    out[k] = "后续段落继续说明该工艺的优势。"
            return json.dumps(out, ensure_ascii=False)

    # Make p0_b0 large enough (~1500 chars) and p0_b1 large enough (~1000 chars) to force 2 batches on page 0.
    p0_b0 = _blk(
        "p0_b0",
        "First paragraph explains Metal Injection Molding. " + ("detail " * 210),
        bbox=[50.0, 60.0, 500.0, 300.0],
        reading_order=0,
    )
    p0_b1 = _blk(
        "p0_b1",
        "Second paragraph continues describing its sintering density benefits. " + ("notes " * 160),
        bbox=[50.0, 320.0, 500.0, 560.0],
        reading_order=1,
    )
    ir = IRDocument(job_id="test_seq", doc_meta=DocMeta(source_lang="en", target_lang="zh"), pages=[_page(0, [p0_b0, p0_b1])])
    asyncio.run(run_pass6_translate(ir, _SeqProvider(), max_concurrency=2))

    batch_prompts = [p for p in prompts if "Translate every value in the user JSON" in p]
    assert len(batch_prompts) == 2
    assert "SRC=" in batch_prompts[1]
    assert "DST=第一段关于金属注射成型工艺的完整说明。" in batch_prompts[1]

    # Static prefix invariant check
    static_expected = (
        "Translate every value in the user JSON into Simplified Chinese. "
        "Answer every block ID in the request: the response must contain all of them, "
        "each with its translation, and no value may repeat the source text unchanged. "
        "Preserve ALL {{KEEP_n}} placeholders and numeric values verbatim. "
        "Respect per-cell character limits if provided. "
        "Return ONLY a valid JSON object mapping the EXACT same block IDs."
    )
    p_bilingual = _build_batch_system_prompt(
        "Simplified Chinese",
        has_tags=False,
        budgets={},
        prev_tail="alpha tail",
        prev_dst_tail="阿尔法尾部",
        req_text="beta",
        glossary={},
    )
    assert p_bilingual.startswith(static_expected)
    assert "SRC=alpha tail | DST=阿尔法尾部" in p_bilingual


def test_pass6d_reconciles_short_phrase_and_term_miss_without_extra_calls_when_clean() -> None:
    class _CountingProvider:
        model_name = "test-repair-llm"

        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            self.calls += 1
            data = json.loads(user_prompt)
            return json.dumps({k: "我们采用亚太科技大学制定的标准。" for k in data}, ensure_ascii=False)

    p0 = _page(0, [
        _blk("p0_b0", "Not Available", block_type="table_cell", dst_text="不适用", table_cell_ref="t0:0:0"),
        _blk("p0_b1", "Not Available", block_type="table_cell", dst_text="暂无数据", table_cell_ref="t0:1:0"),
    ])
    p1 = _page(1, [
        _blk("p1_b0", "Not Available", block_type="table_cell", dst_text="暂无数据", table_cell_ref="t1:0:0"),
    ])
    ir_clean = IRDocument(
        job_id="test_pass6d",
        doc_meta=DocMeta(source_lang="en", target_lang="zh", glossary={"APU": "亚太科技大学"}),
        pages=[p0, p1],
    )
    prov = _CountingProvider()
    touched = asyncio.run(_reconcile_term_consistency(ir_clean, prov, sem=asyncio.Semaphore(2)))
    assert prov.calls == 0  # No WARN_TERM_MISS -> 0 LLM calls
    assert 0 in touched
    assert p0.blocks[0].dst_text == "暂无数据"  # Majority vote unified

    # Now add a WARN_TERM_MISS block and confirm targeted Pass 6d repair clears it
    bad_blk = _blk(
        "p1_b1",
        "We follow APU standards.",
        dst_text="我们采用旧译名制定的标准。",
        warnings=[WARN_TERM_MISS],
    )
    ir_clean.pages[1].blocks.append(bad_blk)
    touched2 = asyncio.run(_reconcile_term_consistency(ir_clean, prov, sem=asyncio.Semaphore(2)))
    assert prov.calls == 1
    assert 1 in touched2
    assert WARN_TERM_MISS not in bad_blk.warnings
    assert "亚太科技大学" in (bad_blk.dst_text or "")


def test_finalize_cross_page_layout_bridges_unmarked_header_and_dangling_split() -> None:
    p0 = _page(0, [
        _blk("p0_b0", "This procedure applies to", bbox=[50.0, 620.0, 500.0, 650.0], reading_order=0),
        _blk("p0_b1", "Confidential Draft", bbox=[50.0, 770.0, 200.0, 782.0], reading_order=1),  # unmarked footer
    ])
    p1 = _page(1, [
        _blk("p1_b0", "Header Line", bbox=[50.0, 18.0, 200.0, 30.0], reading_order=0),  # unmarked header
        _blk("p1_b1", "Industrial Systems across the site", bbox=[50.0, 80.0, 500.0, 110.0], reading_order=1),
        _blk("p1_b2", "First item stays separate", bbox=[50.0, 130.0, 400.0, 150.0], block_type="list_item", reading_order=2),
    ])
    p3 = _page(3, [
        _blk("p3_b0", "continuing much later across skipped page", bbox=[50.0, 80.0, 500.0, 110.0], reading_order=0),
    ])
    finalize_cross_page_layout([p0, p1, p3])
    assert p0.blocks[0].flow_link is not None
    assert p1.blocks[1].flow_link is not None
    assert p0.blocks[0].flow_link.group_id == p1.blocks[1].flow_link.group_id
    # Must NOT append list_item or skip non-adjacent pages (p1 -> p3)
    assert p1.blocks[2].flow_link is None
    assert p3.blocks[0].flow_link is None


def test_index_html_exposes_glossary_csv_import_export() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert 'id="glossaryCsvFile"' in html
    assert "导入 CSV" in html
    assert "导出 CSV" in html
    assert "function parseGlossaryCsv(" in html
    assert "function handleGlossaryCsvImport(" in html
    assert "function exportGlossaryCsv()" in html
    assert "flex-wrap:wrap" in html


def test_cross_page_prev_context_provides_src_when_pending_and_dst_when_ready() -> None:
    # Case 1: p0 bottom prose has no dst yet -> p1 first prose gets SRC only, 0 wait.
    p0_bot = _blk(
        "p0_b0",
        "The reactor operates under stable vacuum pressure.",
        bbox=[50.0, 620.0, 500.0, 680.0],
        reading_order=0,
        dst_text=None,
    )
    p1_first = _blk(
        "p1_b0",
        "It reduces porosity during sintering.",
        bbox=[50.0, 60.0, 260.0, 100.0],
        reading_order=0,
    )
    p1_second = _blk(
        "p1_b1",
        "Further cooling ensures dimensional stability.",
        bbox=[320.0, 140.0, 540.0, 180.0],
        reading_order=1,
    )
    p0 = _page(0, [p0_bot], height=800.0)
    p1 = _page(1, [p1_first, p1_second], height=800.0)

    src_tail, dst_tail = _find_same_column_prev_context(p1.blocks, p1_first, prev_page=p0)
    assert src_tail.endswith("stable vacuum pressure.")
    assert dst_tail == ""

    # Case 2: p0 already translated / TM-cached -> p1 gets both SRC and DST.
    p0_bot.dst_text = "反应器在稳定真空压力下运行。"
    src_tail2, dst_tail2 = _find_same_column_prev_context(p1.blocks, p1_first, prev_page=p0)
    assert src_tail2.endswith("stable vacuum pressure.")
    assert dst_tail2 == "反应器在稳定真空压力下运行。"

    # Case 3: guards
    # 3a: p1 second prose (reading_order=1) must NOT fall back across pages to p0.
    assert _find_same_column_prev_context(p1.blocks, p1_second, prev_page=p0) == ("", "")
    # 3b: p0 floating top-left note must NOT leak into unrelated p1 top-right block.
    p0_note = _page(
        0,
        [_blk("p0_n", "Left column narrative.", bbox=[40.0, 50.0, 200.0, 70.0], reading_order=0)],
        height=800.0,
    )
    p1_other = _page(
        1,
        [_blk("p1_o", "Unrelated note on page two.", bbox=[340.0, 60.0, 540.0, 80.0], reading_order=0)],
        height=800.0,
    )
    assert _find_same_column_prev_context(p1_other.blocks, p1_other.blocks[0], prev_page=p0_note) == ("", "")


def test_cross_page_table_continuation_headers_and_split_cell_flow_link() -> None:
    def _grid(gid: str, y0: float, rows: int) -> TableGrid:
        cols_x = [(40.0, 160.0), (160.0, 280.0), (280.0, 540.0)]
        rh = 30.0
        cells = [
            TableCell(cell_id=f"{gid}_r{r}c{c}", row=r, col=c, bbox=[x0, y0 + r * rh, x1, y0 + (r + 1) * rh])
            for r in range(rows)
            for c, (x0, x1) in enumerate(cols_x)
        ]
        return TableGrid(id=gid, bbox=[40.0, y0, 540.0, y0 + rows * rh], row_count=rows, col_count=3, cells=cells)

    def _cell_blk(bid: str, gid: str, r: int, c: int, txt: str, y0: float) -> BlockIR:
        cols_x = [(40.0, 160.0), (160.0, 280.0), (280.0, 540.0)]
        x0, x1 = cols_x[c]
        return _blk(
            bid,
            txt,
            bbox=[x0 + 4.0, y0 + r * 30.0 + 4.0, x1 - 4.0, y0 + (r + 1) * 30.0 - 4.0],
            block_type="table_cell",
            reading_order=r * 3 + c,
            table_cell_ref=f"{gid}_r{r}c{c}",
        )

    g0 = _grid("p0_t0", 660.0, 2)
    p0 = _page(0, [
        _cell_blk("p0_c00", "p0_t0", 0, 0, "Model", 660.0),
        _cell_blk("p0_c01", "p0_t0", 0, 1, "Power", 660.0),
        _cell_blk("p0_c02", "p0_t0", 0, 2, "Description", 660.0),
        _cell_blk("p0_c10", "p0_t0", 1, 0, "X100", 660.0),
        _cell_blk("p0_c11", "p0_t0", 1, 1, "50W", 660.0),
        _cell_blk("p0_c12", "p0_t0", 1, 2, "Requires stable cooling for", 660.0),
    ])
    p0.table_grids = [g0]

    g1 = _grid("p1_t0", 60.0, 2)
    p1 = _page(1, [
        _cell_blk("p1_c02", "p1_t0", 0, 2, "continuous high-load operation.", 60.0),
        _cell_blk("p1_c10", "p1_t0", 1, 0, "X200", 60.0),
        _cell_blk("p1_c11", "p1_t0", 1, 1, "Light", 60.0),
        _cell_blk("p1_c12", "p1_t0", 1, 2, "Compact unit.", 60.0),
    ])
    p1.table_grids = [g1]

    g2 = _grid("p2_t0", 60.0, 2)
    p2 = _page(2, [
        _cell_blk("p2_c00", "p2_t0", 0, 0, "Model", 60.0),
        _cell_blk("p2_c01", "p2_t0", 0, 1, "Power", 60.0),
        _cell_blk("p2_c02", "p2_t0", 0, 2, "Description", 60.0),
        _cell_blk("p2_c10", "p2_t0", 1, 0, "X300", 60.0),
        _cell_blk("p2_c11", "p2_t0", 1, 1, "Heavy", 60.0),
        _cell_blk("p2_c12", "p2_t0", 1, 2, "Standard unit.", 60.0),
    ])
    p2.table_grids = [g2]

    finalize_cross_page_layout([p0, p1, p2])
    assert g1.continued_from_grid_id == "p0_t0"
    assert g1.has_repeated_header is False
    assert g1.inherited_headers == ["Model", "Power", "Description"]
    assert g2.continued_from_grid_id == "p1_t0"
    assert g2.has_repeated_header is True
    assert g2.inherited_headers == ["Model", "Power", "Description"]

    # Split Description cells share flow_link; P2 row 1 does NOT falsely link.
    p0_desc = next(b for b in p0.blocks if b.id == "p0_c12")
    p1_desc = next(b for b in p1.blocks if b.id == "p1_c02")
    p2_desc = next(b for b in p2.blocks if b.id == "p2_c12")
    assert p0_desc.flow_link is not None and p1_desc.flow_link is not None
    assert p0_desc.flow_link.group_id == p1_desc.flow_link.group_id
    assert p2_desc.flow_link is None

    batch_prompts: list[tuple[str, dict[str, str]]] = []

    class _TableSpy:
        model_name = "test-table-spy"

        async def complete(self, sys_p: str, user_p: str) -> str:
            if "terminology extractor" in sys_p.lower():
                return json.dumps({"doc_summary": "Spec.", "glossary": {}, "do_not_translate": []})
            data = json.loads(user_p)
            if "flow" in data:
                return json.dumps({"flow": "需要稳定冷却以支持持续高负载运行。"}, ensure_ascii=False)
            batch_prompts.append((sys_p, data))
            return json.dumps({k: f"译:{v}" for k, v in data.items()}, ensure_ascii=False)

    ir = IRDocument(job_id="tbl_cont", doc_meta=DocMeta(source_lang="en", target_lang="zh"), pages=[p0, p1, p2])
    asyncio.run(run_pass6_translate(ir, _TableSpy(), max_concurrency=1))

    # P1's headerless continuation cell prompt carries column header context for "Light"
    p1_prompts = [s for s, d in batch_prompts if "p1_c11" in d]
    assert p1_prompts and "table_cell (col: Power)" in p1_prompts[0]
    # P2 repeats its own header -> plain "table_cell", not "col: Power"
    p2_prompts = [s for s, d in batch_prompts if "p2_c11" in d]
    assert p2_prompts and '"p2_c11": "table_cell"' in p2_prompts[0]
    # Split description cells merged and translated via flow_link
    assert p0_desc.dst_text and p1_desc.dst_text
    assert "稳定冷却" in p0_desc.dst_text + p1_desc.dst_text
