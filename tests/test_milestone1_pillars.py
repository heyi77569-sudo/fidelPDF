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
    assert any("max chars per block ID" in p for p in prompts)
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
