"""Tests for Milestone 1 Pillars 2, 3, and 4 (shaded rects, morphemes, budgets/shorten, QA gate)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pikepdf
from typer.testing import CliRunner

from fidelpdf.cli import app
from fidelpdf.fonts.resolver import resolve_font
from fidelpdf.ir.schema import BlockIR, BlockStyle, ProtectedToken
from fidelpdf.passes.pass2_parser import GState, _interpret_stream
from fidelpdf.passes.pass6_translator import _estimate_char_budget, run_pass6_translate, shorten_text_with_llm
from fidelpdf.passes.pass7_typesetter import _soft_break_word
from fidelpdf.pipeline import FidelPDFEngine
from fidelpdf.qa_gate import evaluate_rendered_pdf


def test_shaded_table_rect_emits_vector_segments(tmp_path: Path) -> None:
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    # Light gray cell (0.90), pure white bg (1.0), and dark banner (0.10)
    stream = (
        b"0.90 g 50 700 180 24 re f\n"
        b"1.00 g 50 650 180 24 re f\n"
        b"0.10 g 50 600 180 24 re f\n"
    )
    page.Contents = pdf.make_stream(stream)
    vectors: list[Any] = []
    _interpret_stream(page.Contents, "main", (0.0, 0.0, 595.0, 842.0), 0, GState(), page.get("/Resources"), [], vectors, set())
    assert len(vectors) == 4
    assert sum(1 for v in vectors if v.orientation == "H") == 2
    assert sum(1 for v in vectors if v.orientation == "V") == 2


def test_soft_break_morpheme_german_compound() -> None:
    spec = resolve_font("Helvetica", False, False, "Selbstentzündungstemperatur")
    blk = BlockIR(id="b1", src_bbox=[0, 0, 80, 30], layout_bbox=[0, 0, 80, 30], style=BlockStyle(font_size=10.0))
    pieces = _soft_break_word(spec, blk, "Selbstentzündungstemperatur", 10.0, 0.0, 90.0)
    assert len(pieces) >= 2
    assert pieces[0].endswith("-")
    assert any("temperatur" in p.lower() for p in pieces[1:])


def test_budget_hint_and_tier4_shorten(tmp_path: Path, make_sample_pdf) -> None:
    cell_blk = BlockIR(
        id="cell1",
        block_type="table_cell",
        src_bbox=[0, 0, 90, 14],
        layout_bbox=[0, 0, 90, 14],
        src_text="Relative density",
        style=BlockStyle(font_size=10.0),
    )
    para_blk = BlockIR(
        id="para1",
        block_type="paragraph",
        src_bbox=[0, 0, 420, 140],
        layout_bbox=[0, 0, 420, 140],
        src_text="This is a normal multi-line body paragraph with plenty of room.",
        style=BlockStyle(font_size=10.0),
    )
    bud = _estimate_char_budget(cell_blk, "de")
    assert bud is not None and 8 <= bud <= 35
    assert _estimate_char_budget(para_blk, "zh") is None

    prompts_seen: list[str] = []

    class FakeLLM:
        model_name = "fake-llm"

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            prompts_seen.append(system_prompt)
            if "terminology extractor" in system_prompt.lower():
                return json.dumps({"doc_summary": "Doc", "glossary": {}})
            if "shorten" in system_prompt.lower():
                return "Kurz: {{KEEP_0}} 42"
            req = json.loads(user_prompt)
            return json.dumps({k: "Very long expanded translation that will surely overflow {{KEEP_0}} 42" for k in req})

    # Verify shorten_text_with_llm rejects outputs dropping KEEP tokens
    class DropTokenLLM:
        model_name = "drop-llm"

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            return "Short without placeholder"

    import asyncio

    toks = {"{{KEEP_0}}": ProtectedToken(token="{{KEEP_0}}", kind="inline_formula", text="Pt100")}
    kept = asyncio.run(shorten_text_with_llm(DropTokenLLM(), "Use {{KEEP_0}} 42", "Use {{KEEP_0}} 42 very long text", "de", 15, toks))
    assert kept == "Use {{KEEP_0}} 42 very long text"

    ok_short = asyncio.run(shorten_text_with_llm(FakeLLM(), "Use {{KEEP_0}} 42", "Very long text with {{KEEP_0}} and 42 inside", "de", 20, toks))
    assert ok_short == "Kurz: {{KEEP_0}} 42"


def test_pipeline_tier4_shorten_and_budget_prompt(tmp_path: Path, make_sample_pdf) -> None:
    pdf_path = make_sample_pdf()
    ws_dir = tmp_path / "ws_shorten"
    engine = FidelPDFEngine()
    engine.parse(pdf_path, ws_dir, src_lang="en")

    prompts: list[str] = []

    class VerboseThenShortProvider:
        model_name = "test-verbose-llm"

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            prompts.append(system_prompt)
            lo = system_prompt.lower()
            if "terminology extractor" in lo or "bookmark titles" in lo:
                return json.dumps({"doc_summary": "Overview", "glossary": {}})
            if "shorten" in lo:
                m = user_prompt.split("TEXT:", 1)[-1].strip()
                # Strip verbose filler while keeping all original tokens/numbers
                return m.replace("zusätzlicher langer Beschreibungstext für schmale Box", "").strip()
            req = json.loads(user_prompt)
            return json.dumps(
                {k: f"DE: {v} " + ("zusätzlicher langer Beschreibungstext für schmale Box " * 8) for k, v in req.items()}
            )

    ir = engine.translate_lang(ws_dir, "de", VerboseThenShortProvider())
    # The budget hint names the per-cell character limits so the model can size its output.
    assert any("per-cell character limits" in p for p in prompts)
    assert any("shorten" in p.lower() for p in prompts)
    assert any(
        b.dst_text and b.dst_text != b.src_text and "zusätzlicher" not in b.dst_text
        for p in ir.pages
        for b in p.blocks
    )


def test_qa_gate_clean_and_cli(tmp_path: Path, make_sample_pdf) -> None:
    pdf_path = make_sample_pdf()
    ws_dir = tmp_path / "ws_qa"
    engine = FidelPDFEngine()
    engine.parse(pdf_path, ws_dir, src_lang="en")
    from fidelpdf.passes.pass6_translator import MockTranslatorProvider

    ir = engine.translate_lang(ws_dir, "zh", MockTranslatorProvider("zh"))
    out_pdf = tmp_path / "out_zh.pdf"
    engine.render(ws_dir, "zh", out_pdf, mode="mono")

    rep = evaluate_rendered_pdf(pdf_path, ws_dir / "clean_base.pdf", out_pdf, ir)
    assert rep.pages_evaluated == 1
    assert rep.total_ghost_chars == 0
    assert rep.total_width_oob == 0
    assert rep.total_fallback_blocks == 0
    assert rep.passed is True

    runner = CliRunner()
    json_out = tmp_path / "qa.json"
    res = runner.invoke(app, ["qa", str(pdf_path), "--langs", "zh", "--max-pages", "1", "--provider", "mock", "--json-out", str(json_out)])
    assert res.exit_code == 0, res.output
    loaded = json.loads(json_out.read_text(encoding="utf-8"))
    assert len(loaded) == 1 and loaded[0]["total_ghost_chars"] == 0


def test_typesetter_horizontal_expand_and_elastic_reflow() -> None:
    from fidelpdf.ir.schema import PageIR
    from fidelpdf.passes.pass7_typesetter import typeset_page
    from fidelpdf.qa_gate import _count_layout_overlaps

    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        blocks=[
            # Narrow title with open right margin -> should expand horizontally and stay 22pt
            BlockIR(
                id="title1",
                block_type="title",
                src_bbox=[57.0, 60.0, 187.0, 82.0],
                layout_bbox=[57.0, 60.0, 187.0, 82.0],
                src_text="一、项目简介",
                dst_text="1. Project Overview",
                style=BlockStyle(font_size=22.0, line_height=1.2, is_bold=True),
            ),
            # Expanded paragraph -> triggers comfortable leading / elastic push of p2 below
            BlockIR(
                id="p1",
                block_type="paragraph",
                src_bbox=[57.0, 105.0, 530.0, 165.0],
                layout_bbox=[57.0, 105.0, 530.0, 165.0],
                src_text="示例短段落",
                dst_text=(
                    "FidelPDF is an open source PDF translation tool designed to address the pain points "
                    "of translating academic literature and technical documentation, preserving layout, "
                    "tables, formulas, and adaptive fonts cleanly across pages."
                ),
                style=BlockStyle(font_size=16.0, line_height=1.375),
            ),
            # Unlocked downstream block -> can shift down safely
            BlockIR(
                id="p2",
                block_type="paragraph",
                src_bbox=[57.0, 182.0, 530.0, 212.0],
                layout_bbox=[57.0, 182.0, 530.0, 212.0],
                src_text="下游段落",
                dst_text="Downstream unlocked paragraph stays readable.",
                style=BlockStyle(font_size=16.0, line_height=1.2),
            ),
            # Same-row left + right sibling pair -> left block must NOT collide with right sibling
            BlockIR(
                id="left_sib",
                block_type="paragraph",
                src_bbox=[57.0, 260.0, 190.0, 276.0],
                layout_bbox=[57.0, 260.0, 190.0, 276.0],
                src_text="Windows:",
                dst_text="Windows installer package:",
                style=BlockStyle(font_size=16.0, line_height=1.2),
            ),
            BlockIR(
                id="right_sib",
                block_type="paragraph",
                src_bbox=[208.0, 260.0, 360.0, 276.0],
                layout_bbox=[208.0, 260.0, 360.0, 276.0],
                src_text="Setup.exe",
                dst_text="Setup.exe",
                style=BlockStyle(font_size=14.0, line_height=1.2),
            ),
            # Locked bullet anchor + paired text -> neither may move vertically
            BlockIR(
                id="bullet_lock",
                block_type="paragraph",
                src_bbox=[68.0, 320.0, 74.0, 326.0],
                layout_bbox=[68.0, 320.0, 74.0, 326.0],
                src_text="•",
                dst_text="•",
                locked=True,
                style=BlockStyle(font_size=16.0, line_height=1.2),
            ),
            BlockIR(
                id="bullet_text",
                block_type="paragraph",
                src_bbox=[93.0, 315.0, 523.0, 338.0],
                layout_bbox=[93.0, 315.0, 523.0, 338.0],
                src_text="支持系统",
                dst_text="Supported OS: Windows, macOS, and Linux.",
                style=BlockStyle(font_size=16.0, line_height=1.2),
            ),
        ],
    )

    typeset_page(page)
    by_id = {b.id: b for b in page.blocks}
    assert by_id["title1"].typeset_result.fitted_font_size == 22.0
    assert by_id["title1"].typeset_result.letter_spacing == 0.0
    assert by_id["title1"].layout_bbox[2] > 187.0

    assert by_id["p1"].typeset_result.fitted_font_size >= 15.0
    assert by_id["p1"].typeset_result.fitted_line_height >= 1.18
    assert by_id["p2"].layout_bbox[1] > 182.0  # pushed down safely
    assert by_id["left_sib"].layout_bbox[2] <= by_id["right_sib"].layout_bbox[0] - 3.0
    assert by_id["bullet_lock"].layout_bbox == [68.0, 320.0, 74.0, 326.0]
    assert by_id["bullet_text"].layout_bbox[1] == 315.0
    assert _count_layout_overlaps(page) == 0

    # Verify idempotency when typeset_page is invoked a second time
    snap = [(b.id, list(b.layout_bbox), b.typeset_result.fitted_font_size if b.typeset_result else None) for b in page.blocks]
    typeset_page(page)
    snap2 = [(b.id, list(b.layout_bbox), b.typeset_result.fitted_font_size if b.typeset_result else None) for b in page.blocks]
    assert snap == snap2
    assert _count_layout_overlaps(page) == 0


def test_sc_filled_rect_bg_anchor_and_inline_row_sibling() -> None:
    from fidelpdf.ir.schema import PageIR
    from fidelpdf.passes.pass2_parser import FilledRect, annotate_block_backgrounds
    from fidelpdf.passes.pass7_typesetter import typeset_page

    pdf = pikepdf.new()
    page_pdf = pdf.add_blank_page(page_size=(595, 842))
    # sc RGB + path fill m/l/f behind pill region (visual y=720..742 on 842pt page -> pdf y=100..122)
    page_pdf.Contents = pdf.make_stream(
        b"0.92 0.93 0.95 sc\n"
        b"207 122 m 367 122 l 367 100 l 207 100 l f\n"
    )
    rects: list[FilledRect] = []
    _interpret_stream(
        page_pdf.Contents,
        "main",
        (0.0, 0.0, 595.0, 842.0),
        0,
        GState(),
        page_pdf.get("/Resources"),
        [],
        [],
        set(),
        filled_rects_out=rects,
    )
    assert len(rects) == 1
    assert rects[0].fill_rgb == (235, 237, 242)

    pill_blk = BlockIR(
        id="pill_a",
        src_bbox=[208.0, 725.0, 365.0, 739.0],
        layout_bbox=[208.0, 725.0, 365.0, 739.0],
        src_text="RetainPDF_Setup.exe",
        dst_text="RetainPDF_Setup.exe",
        style=BlockStyle(font_family="mono", font_size=14.0),
    )
    annotate_block_backgrounds([pill_blk], rects)
    assert pill_blk.style.bg_color_rgb == [235, 237, 242]

    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        blocks=[
            BlockIR(
                id="p0_b19",
                src_bbox=[68.6, 724.9, 201.8, 739.9],
                layout_bbox=[68.6, 724.9, 201.8, 739.9],
                src_text="• Windows：下载",
                dst_text="• Windows: download",
                style=BlockStyle(font_size=16.0, line_height=1.2),
            ),
            BlockIR(
                id="p0_b20",
                src_bbox=[207.9, 727.6, 366.3, 741.1],
                layout_bbox=[207.9, 727.6, 366.3, 741.1],
                src_text="RetainPDF_Setup.exe",
                dst_text="RetainPDF_Setup.exe",
                style=BlockStyle(font_family="mono", font_size=14.0, bg_color_rgb=[235, 238, 242]),
            ),
            BlockIR(
                id="p0_b21",
                src_bbox=[68.6, 746.9, 190.2, 761.9],
                layout_bbox=[68.6, 746.9, 190.2, 761.9],
                src_text="• macOS：下载",
                dst_text="• macOS: Download",
                style=BlockStyle(font_size=16.0, line_height=1.2),
            ),
            BlockIR(
                id="p0_b22",
                src_bbox=[196.3, 749.6, 303.6, 763.2],
                layout_bbox=[196.3, 749.6, 303.6, 763.2],
                src_text="RetainPDF.dmg",
                dst_text="RetainPDF.dmg",
                style=BlockStyle(font_family="mono", font_size=14.0, bg_color_rgb=[235, 238, 242]),
            ),
        ],
    )
    typeset_page(page)
    by_id = {b.id: b for b in page.blocks}
    assert len(by_id["p0_b19"].typeset_result.lines) == 1
    assert by_id["p0_b19"].layout_bbox[2] <= by_id["p0_b20"].layout_bbox[0] - 3.0
    assert by_id["p0_b21"].layout_bbox[1] == 746.9
    assert by_id["p0_b22"].layout_bbox[1] == 749.6


def test_spot_color_preserves_pdfium_rgb_and_records_filled_rect() -> None:
    from fidelpdf.passes.pass2_parser import FilledRect, _PdfiumChar, _align_chars

    pdf = pikepdf.new()
    page_pdf = pdf.add_blank_page(page_size=(595, 842))
    page_pdf["/Resources"] = pikepdf.Dictionary({
        "/Font": pikepdf.Dictionary({
            "/F1": pdf.make_indirect(pikepdf.Dictionary({
                "/Type": pikepdf.Name("/Font"), "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"), "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
            }))
        })
    })
    page_pdf.Contents = pdf.make_stream(
        b"/Cs8 cs 1 scn\n500 780 50 18 re f\nBT /F1 10 Tf 60 784 Td (Journal) Tj ET\n"
    )
    sglyphs, rects = [], []
    _interpret_stream(page_pdf.Contents, "main", (0.0, 0.0, 595.0, 842.0), 0, GState(), page_pdf.get("/Resources"), sglyphs, [], set(), filled_rects_out=rects)
    assert len(rects) == 1 and rects[0].fill_rgb == (128, 128, 128)
    assert sglyphs and sglyphs[0].fill_rgb == (128, 128, 128)
    pchars = [
        _PdfiumChar(
            char=sg.unicode_guess or "J",
            src_bbox=(sg.vx, sg.vy - 8.0, sg.vx + 5.0, sg.vy + 1.0),
            baseline_y=sg.vy, font_size=10.0, font_name="Helvetica",
            font_family="sans", is_bold=False, is_italic=False, tr=0, fill_rgb=(39, 49, 126),
        )
        for sg in sglyphs
    ]
    aligned = _align_chars(pchars, sglyphs)
    assert aligned and aligned[0].fill_rgb == (39, 49, 126)


def test_justified_right_column_not_marked_right_aligned() -> None:
    from fidelpdf.passes.pass3_layout import _detect_and_expand_right_aligned_columns

    blocks = [
        BlockIR(id=f"p_{i}", src_bbox=[324.2, 60.0 + i * 90.0, 564.5, 130.0 + i * 90.0], layout_bbox=[324.2, 60.0 + i * 90.0, 564.5, 130.0 + i * 90.0], src_text="Paragraph", style=BlockStyle(font_size=10.0, align="left"))
        for i in range(4)
    ]
    blocks.append(BlockIR(id="doi", block_type="footer", src_bbox=[477.7, 774.0, 564.3, 784.0], layout_bbox=[477.7, 774.0, 564.3, 784.0], src_text="DOI: 10.1021", style=BlockStyle(font_size=6.0, align="left")))
    _detect_and_expand_right_aligned_columns(blocks)
    assert all(b.style.align == "left" for b in blocks[:4])


def test_cjk_leading_relaxes_when_room_permits() -> None:
    from fidelpdf.ir.schema import PageIR
    from fidelpdf.passes.pass7_typesetter import typeset_page

    page = PageIR(
        page_index=0, width=595.0, height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0], crop_box=[0.0, 0.0, 595.0, 842.0],
        blocks=[
            BlockIR(
                id="cjk_p", src_bbox=[50.0, 100.0, 290.0, 170.0], layout_bbox=[50.0, 100.0, 290.0, 170.0],
                src_text="Original English paragraph taking multiple lines.",
                dst_text="这是翻译后的简明中文段落，整体高度比英文原文宽松很多，适合自动舒展行距。",
                style=BlockStyle(font_size=10.0, line_height=1.10),
            )
        ],
    )
    typeset_page(page)
    assert page.blocks[0].typeset_result.fitted_line_height >= 1.20


def test_embedded_ocr_patch_on_native_vector_page(tmp_path: Path, make_sample_pdf) -> None:
    from fidelpdf.ir.schema import PageIR
    from fidelpdf.passes.pass5_clean_base import run_pass5_clean_base

    src = make_sample_pdf()
    out_cb = tmp_path / "clean_base.pdf"
    p_ir = PageIR(
        page_index=0, width=595.0, height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0], crop_box=[0.0, 0.0, 595.0, 842.0],
        blocks=[
            BlockIR(
                id="ocr_box4", source_layer="ocr_image",
                src_bbox=[100.0, 200.0, 260.0, 240.0], layout_bbox=[100.0, 200.0, 260.0, 240.0],
                src_text="Box 4. How to polish glassy carbon electrodes?",
                style=BlockStyle(font_size=10.0, bg_color_rgb=[245, 248, 250]),
            )
        ],
    )
    run_pass5_clean_base(src, out_cb, [p_ir])
    with pikepdf.open(out_cb) as cb:
        raw = b"".join(bytes(s.read_bytes()) for s in cb.pages[0].Contents) if isinstance(cb.pages[0].Contents, pikepdf.Array) else bytes(cb.pages[0].Contents.read_bytes())
        assert b"re f Q" in raw and b"0.9608 0.9725 0.9804 rg" in raw


def test_transparent_ca0_faux_bold_glyph_path_neutralized(tmp_path: Path) -> None:
    from fidelpdf.passes.pass2_parser import FilledRect

    src = tmp_path / "ca0_heading.pdf"
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    font = pdf.make_indirect(pikepdf.Dictionary({
        "/Type": pikepdf.Name("/Font"), "/Subtype": pikepdf.Name("/Type1"),
        "/BaseFont": pikepdf.Name("/Helvetica"), "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
    }))
    ext_g12 = pdf.make_indirect(pikepdf.Dictionary({"/Type": pikepdf.Name("/ExtGState"), "/ca": 0}))
    ext_g1 = pdf.make_indirect(pikepdf.Dictionary({"/Type": pikepdf.Name("/ExtGState"), "/ca": 1}))
    page["/Resources"] = pikepdf.Dictionary({
        "/Font": pikepdf.Dictionary({"/F1": font}),
        "/ExtGState": pikepdf.Dictionary({"/G12": ext_g12, "/G1": ext_g1}),
    })
    curves = "\n".join(
        f"{40 + (i % 5) * 8} {701 + (i % 3) * 4} {42 + (i % 5) * 8} {703 + (i % 3) * 4} {44 + (i % 5) * 8} {705 + (i % 3) * 4} c"
        for i in range(25)
    )
    stream = (
        f"0 0 0 rg\n40 700 m\n{curves}\nh\nf\n"
        f"/G12 gs\nBT /F1 16 Tf 40 702 Td (Title) Tj ET\n"
        f"/G1 gs\nBT /F1 12 Tf 40 620 Td (Visible body paragraph text on the same page.) Tj ET\n"
    ).encode("ascii")
    page.Contents = pdf.make_stream(stream)
    pdf.save(src)

    with pikepdf.open(src) as pk:
        rects: list[FilledRect] = []
        _interpret_stream(pk.pages[0], "main", (0.0, 0.0, 595.0, 842.0), 0, GState(), pk.pages[0].get("/Resources"), [], [], set(), filled_rects_out=rects)
        assert len(rects) == 0

    ws_dir = tmp_path / "ws_ca0"
    base_ir = FidelPDFEngine().parse(src, ws_dir, use_vision_layout=False, use_vision_ocr=False)
    blk = base_ir.pages[0].blocks[0]
    assert blk.style.bg_color_rgb is None
    assert blk.style.is_bold is True

    with pikepdf.open(ws_dir / "clean_base.pdf") as cb:
        ops = [str(op) for _, op in pikepdf.parse_content_stream(cb.pages[0])]
        assert "f" not in ops
        assert "n" in ops
