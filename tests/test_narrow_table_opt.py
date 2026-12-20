"""Regression tests for narrow-table optimization (Layers 1-3)."""

from __future__ import annotations

from pathlib import Path

import pikepdf

from fidelpdf.fonts.embedder import shape_text
from fidelpdf.fonts.resolver import resolve_font
from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    DocMeta,
    IRDocument,
    PageIR,
    PagePreflight,
    TableCell,
    TableGrid,
)
from fidelpdf.passes.pass3_layout import _detect_table_grids
from fidelpdf.passes.pass6_translator import _build_batch_system_prompt
from fidelpdf.passes.pass7_typesetter import typeset_page
from fidelpdf.passes.pass9_writer import run_pass9_write
from fidelpdf.qa_gate import _count_width_oob


def test_adaptive_padding_wide_vs_narrow_cells() -> None:
    """Wide cells keep [3, 5, 3, 5]; narrow cells scale padding down to preserve usable area."""
    from fidelpdf.passes.pass2_parser import VectorSegment

    segs: list[VectorSegment] = []
    xs = [10.0, 34.0, 154.0]
    ys = [10.0, 25.0, 65.0]
    for x in xs:
        segs.append(VectorSegment(x0=x, y0=ys[0], x1=x, y1=ys[-1], orientation="V"))
    for y in ys:
        segs.append(VectorSegment(x0=xs[0], y0=y, x1=xs[-1], y1=y, orientation="H"))
    grids, _ = _detect_table_grids(0, segs)
    assert len(grids) == 1
    by_rc = {(c.row, c.col): c for c in grids[0].cells}
    narrow = by_rc[(0, 0)]  # 24 x 15
    wide = by_rc[(1, 1)]    # 120 x 40
    assert narrow.padding == [1.2, 1.5, 1.2, 1.5]
    assert wide.padding == [3.0, 5.0, 3.0, 5.0]


def test_condensed_font_resolves_narrower_for_latin() -> None:
    """resolve_font(condensed=True) picks a narrower Latin face when available."""
    std = resolve_font("sans", False, False, "Credits")
    cond = resolve_font("sans", False, False, "Credits", condensed=True)
    if (std.path, std.font_number) != (cond.path, cond.font_number):
        w_std = shape_text(std, "Credits").total_advance_em
        w_cond = shape_text(cond, "Credits").total_advance_em
        assert w_cond < w_std


def test_narrow_cell_prompt_adds_anti_camelcase_clause_only_when_needed() -> None:
    """Budget <= 12 + non-CJK target appends anti-CamelCase clause without touching static prefix."""
    p_wide = _build_batch_system_prompt(
        "English", has_tags=False, budgets={"b1": 30}, prev_tail="", req_text="课程名称", glossary={}, target_lang="en"
    )
    p_narrow = _build_batch_system_prompt(
        "English", has_tags=False, budgets={"b1": 8}, prev_tail="", req_text="学分", glossary={}, target_lang="en"
    )
    p_cjk = _build_batch_system_prompt(
        "Chinese", has_tags=False, budgets={"b1": 8}, prev_tail="", req_text="Credits", glossary={}, target_lang="zh"
    )
    assert "never invent unspaced CamelCase" not in p_wide
    assert "never invent unspaced CamelCase" not in p_cjk
    assert "never invent unspaced CamelCase" in p_narrow
    prefix_end = "mapping the EXACT same block IDs."
    assert p_wide.split(prefix_end)[0] == p_narrow.split(prefix_end)[0]


def test_narrow_transcript_cells_stay_readable_and_no_midword_break(tmp_path: Path) -> None:
    """Credits/Grade stay 1 line, Major Core wraps on 2 lines, width_oob == 0, PDF writes cleanly."""
    cells = [
        TableCell(cell_id="t_r0_c0", row=0, col=0, bbox=[10.0, 10.0, 49.6, 38.0], padding=[2.24, 2.38, 2.24, 2.38]),
        TableCell(cell_id="t_r0_c1", row=0, col=1, bbox=[49.6, 10.0, 77.1, 38.0], padding=[2.24, 1.65, 2.24, 1.65]),
        TableCell(cell_id="t_r0_c2", row=0, col=2, bbox=[77.1, 10.0, 101.2, 38.0], padding=[2.24, 1.5, 2.24, 1.5]),
        TableCell(cell_id="t_r1_c0", row=1, col=0, bbox=[10.0, 38.0, 49.6, 53.0], padding=[1.2, 2.38, 1.2, 2.38]),
        TableCell(cell_id="t_r1_c2", row=1, col=2, bbox=[77.1, 38.0, 101.2, 53.0], padding=[1.2, 1.5, 1.2, 1.5]),
    ]

    def _blk(bid: str, cid: str, src: str, dst: str, x0: float, y0: float, x1: float, y1: float) -> BlockIR:
        return BlockIR(
            id=bid,
            table_cell_ref=cid,
            block_type="table_cell",
            src_bbox=[x0, y0, x1, y1],
            layout_bbox=[x0, y0, x1, y1],
            src_text=src,
            dst_text=dst,
            style=BlockStyle(font_family="sans", font_size=9.0, valign="middle", align="center"),
        )

    blocks = [
        _blk("b0", "t_r0_c0", "课程性质", "Course Type", 12.38, 12.24, 47.22, 35.76),
        _blk("b1", "t_r0_c1", "学分", "Credits", 51.25, 12.24, 75.45, 35.76),
        _blk("b2", "t_r0_c2", "成绩", "Grade", 78.6, 12.24, 99.7, 35.76),
        _blk("b3", "t_r1_c0", "专业核心", "Major Core", 12.38, 39.2, 47.22, 51.8),
        _blk("b4", "t_r1_c2", "中等", "Medium", 78.6, 39.2, 99.7, 51.8),
    ]
    page = PageIR(
        page_index=0,
        width=200.0,
        height=120.0,
        media_box=[0.0, 0.0, 200.0, 120.0],
        crop_box=[0.0, 0.0, 200.0, 120.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        table_grids=[TableGrid(id="t", bbox=[10.0, 10.0, 101.2, 53.0], row_count=2, col_count=3, cells=cells)],
        blocks=blocks,
    )
    typeset_page(page)
    assert blocks[1].typeset_result is not None and blocks[1].typeset_result.lines == ["Credits"]
    assert blocks[2].typeset_result is not None and blocks[2].typeset_result.lines == ["Grade"]
    assert blocks[3].typeset_result is not None
    assert blocks[3].typeset_result.warning is None
    assert all(tok in ("Major", "Core", "Major Core") for tok in blocks[3].typeset_result.lines)
    assert blocks[4].typeset_result is not None and blocks[4].typeset_result.lines == ["Medium"]
    assert _count_width_oob(page) == 0

    base_pdf = tmp_path / "base.pdf"
    p = pikepdf.new()
    p.add_blank_page(page_size=(200.0, 120.0))
    p.save(base_pdf)
    out_pdf = tmp_path / "out.pdf"
    ir = IRDocument(job_id="nt", doc_meta=DocMeta(source_lang="zh", target_lang="en"), pages=[page])
    run_pass9_write(base_pdf, base_pdf, ir, out_pdf, mode="mono")
    assert out_pdf.is_file() and out_pdf.stat().st_size > 200
    from fidelpdf.qa_gate import _count_tofu_glyphs_per_page
    assert _count_tofu_glyphs_per_page(out_pdf, [0])[0] == 0


def test_index_html_syncs_condensed_and_horiz_scale() -> None:
    html_text = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert "use_condensed" in html_text
    assert "horiz_scale" in html_text
    assert "Arial Narrow" in html_text


def test_readability_squeeze_shortens_multiword_cell_and_dedups_rows(tmp_path: Path, monkeypatch) -> None:
    """Repeated squeezed multi-word table cells trigger shorten ONCE and fan out to all rows."""
    import json
    from fidelpdf.ir.workspace import JobWorkspace
    from fidelpdf.pipeline import FidelPDFEngine

    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    monkeypatch.setattr("fidelpdf.config.load_dotenv_file", lambda *a, **kw: None)

    ws_dir = tmp_path / "ws_squeeze"
    ws = JobWorkspace(ws_dir)
    cells = [
        TableCell(cell_id=f"t_r{r}_c0", row=r, col=0, bbox=[10.0, 10.0 + r * 15.0, 44.0, 25.0 + r * 15.0], padding=[1.2, 1.5, 1.2, 1.5])
        for r in range(3)
    ]
    blocks = [
        BlockIR(
            id=f"p0_b{r}",
            table_cell_ref=f"t_r{r}_c0",
            block_type="table_cell",
            src_bbox=[11.5, 11.2 + r * 15.0, 42.5, 23.8 + r * 15.0],
            layout_bbox=[11.5, 11.2 + r * 15.0, 42.5, 23.8 + r * 15.0],
            src_text="公共必修课",
            style=BlockStyle(font_family="sans", font_size=9.0, valign="middle", align="center"),
        )
        for r in range(3)
    ]
    base_ir = IRDocument(
        job_id="sq",
        doc_meta=DocMeta(source_lang="zh", target_lang="en"),
        pages=[
            PageIR(
                page_index=0,
                width=200.0,
                height=120.0,
                media_box=[0.0, 0.0, 200.0, 120.0],
                crop_box=[0.0, 0.0, 200.0, 120.0],
                preflight=PagePreflight(page_type="native", route_channel="native_vector"),
                table_grids=[TableGrid(id="t", bbox=[10.0, 10.0, 44.0, 55.0], row_count=3, col_count=1, cells=cells)],
                blocks=blocks,
            )
        ],
    )
    ws.save_base_ir(base_ir)
    p = pikepdf.new()
    p.add_blank_page(page_size=(200.0, 120.0))
    p.save(ws.root / "clean_base.pdf")

    class _SqueezeProvider:
        model_name = "test-squeeze-llm"

        def __init__(self) -> None:
            self.shorten_calls = 0

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            lo = system_prompt.lower()
            if "terminology extractor" in lo or "bookmark titles" in lo:
                return json.dumps({"doc_summary": "Transcript", "glossary": {}})
            if "shorten" in lo:
                self.shorten_calls += 1
                return "Gen. Req."
            req = json.loads(user_prompt)
            return json.dumps({k: "Public Compulsory Course" for k in req})

    prov = _SqueezeProvider()
    ir_out = FidelPDFEngine().translate_lang(ws_dir, "en", prov)
    assert prov.shorten_calls == 1
    for blk in ir_out.pages[0].blocks:
        assert blk.dst_text == "Gen. Req."
        assert blk.dst_text_origin == "Public Compulsory Course"
        assert blk.llm_compressed is True
        assert blk.typeset_result is not None and blk.typeset_result.fitted_font_size >= 6.8


def test_readability_squeeze_skips_single_word_cells(tmp_path: Path) -> None:
    """Single-word narrow cells (Medium / Credits / Grade) must never trigger shorten."""
    import json
    from fidelpdf.ir.workspace import JobWorkspace
    from fidelpdf.pipeline import FidelPDFEngine

    ws_dir = tmp_path / "ws_single"
    ws = JobWorkspace(ws_dir)
    words = [("中等", "Medium"), ("学分", "Credits"), ("成绩", "Grade")]
    cells = [
        TableCell(cell_id=f"t_r{r}_c0", row=r, col=0, bbox=[10.0, 10.0 + r * 15.0, 34.0, 25.0 + r * 15.0], padding=[1.2, 1.5, 1.2, 1.5])
        for r in range(3)
    ]
    blocks = [
        BlockIR(
            id=f"p0_b{r}",
            table_cell_ref=f"t_r{r}_c0",
            block_type="table_cell",
            src_bbox=[11.5, 11.2 + r * 15.0, 32.5, 23.8 + r * 15.0],
            layout_bbox=[11.5, 11.2 + r * 15.0, 32.5, 23.8 + r * 15.0],
            src_text=src,
            style=BlockStyle(font_family="sans", font_size=9.0, valign="middle", align="center"),
        )
        for r, (src, _dst) in enumerate(words)
    ]
    base_ir = IRDocument(
        job_id="sq_single",
        doc_meta=DocMeta(source_lang="zh", target_lang="en"),
        pages=[
            PageIR(
                page_index=0,
                width=200.0,
                height=120.0,
                media_box=[0.0, 0.0, 200.0, 120.0],
                crop_box=[0.0, 0.0, 200.0, 120.0],
                preflight=PagePreflight(page_type="native", route_channel="native_vector"),
                table_grids=[TableGrid(id="t", bbox=[10.0, 10.0, 34.0, 55.0], row_count=3, col_count=1, cells=cells)],
                blocks=blocks,
            )
        ],
    )
    ws.save_base_ir(base_ir)
    p = pikepdf.new()
    p.add_blank_page(page_size=(200.0, 120.0))
    p.save(ws.root / "clean_base.pdf")
    tx_map = {src: dst for src, dst in words}

    class _SingleWordProvider:
        model_name = "test-single-llm"

        def __init__(self) -> None:
            self.shorten_calls = 0

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            lo = system_prompt.lower()
            if "terminology extractor" in lo or "bookmark titles" in lo:
                return json.dumps({"doc_summary": "Transcript", "glossary": {}})
            if "shorten" in lo:
                self.shorten_calls += 1
                return "X"
            req = json.loads(user_prompt)
            return json.dumps({k: tx_map[v] for k, v in req.items()})

    prov = _SingleWordProvider()
    FidelPDFEngine().translate_lang(ws_dir, "en", prov)
    assert prov.shorten_calls == 0
