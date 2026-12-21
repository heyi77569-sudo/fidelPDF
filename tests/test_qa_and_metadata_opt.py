"""Tests for FIX-044: TM test isolation, abbreviation guard, unified retranslate, 3-state QA, /Info & outline sync."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pikepdf
import pytest

from fidelpdf.config import TranslationConfig
from fidelpdf.errors import WARN_OVERFLOW, WARN_TERM_MISS
from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    DocMeta,
    IRDocument,
    OutlineNode,
    PageIR,
    PagePreflight,
    TypesetResult,
)
from fidelpdf.passes.pass6_translator import (
    _is_over_abbreviated,
    _sync_outlines_with_headings,
    retranslate_block_text,
    retranslate_page_blocks,
    run_pass6_translate,
    shorten_text_with_llm,
)
from fidelpdf.passes.pass9_writer import run_pass9_write
from fidelpdf.pipeline import FidelPDFEngine
from fidelpdf.qa_gate import evaluate_rendered_pdf
from fidelpdf.tm_cache import TranslationMemoryStore


def _make_page(page_index: int, blocks: list[BlockIR]) -> PageIR:
    return PageIR(
        page_index=page_index,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=blocks,
    )


def _blk(bid: str, src: str, dst: str = "", block_type: str = "paragraph") -> BlockIR:
    return BlockIR(
        id=bid,
        block_type=block_type,  # type: ignore[arg-type]
        src_bbox=[50.0, 50.0, 300.0, 70.0],
        layout_bbox=[50.0, 50.0, 300.0, 70.0],
        src_text=src,
        dst_text=dst or None,
        style=BlockStyle(font_size=10.0),
    )


def test_conftest_isolates_tm_path_even_with_dotenv() -> None:
    assert TranslationConfig.from_env().tm_path is None


def test_shorten_rejects_cryptic_dot_abbreviation_and_preserves_dnt() -> None:
    assert _is_over_abbreviated("Safe handling", "Безопасное обращение", "Безопасн.", "ru", 12) is True
    assert _is_over_abbreviated("Safe handling", "Безопасное обращение", "Безопасность", "ru", 16) is False

    class _BadShortenProvider:
        model_name = "short-bad"

        async def complete(self, sys_p: str, usr_p: str) -> str:
            return "Безопасн."

    res_bad = asyncio.run(
        shorten_text_with_llm(
            _BadShortenProvider(),
            "Safe handling",
            "Безопасное обращение",
            "ru",
            12,
        )
    )
    assert res_bad == "Безопасное обращение"

    class _DropDntProvider:
        model_name = "short-dnt"

        async def complete(self, sys_p: str, usr_p: str) -> str:
            return "紧凑灯具"

    res_dnt = asyncio.run(
        shorten_text_with_llm(
            _DropDntProvider(),
            "Forza 60B compact spotlight",
            "Forza 60B 紧凑型聚光灯设备",
            "zh",
            10,
            do_not_translate=["Forza 60B"],
        )
    )
    assert res_dnt == "Forza 60B 紧凑型聚光灯设备"


def test_retranslate_block_and_page_retry_and_writeback_tm(tmp_path: Path) -> None:
    store = TranslationMemoryStore(tmp_path / "tm.sqlite")
    try:
        ir = IRDocument(
            job_id="rt_test",
            doc_meta=DocMeta(source_lang="en", target_lang="zh", glossary={"valve": "阀门"}),
            pages=[_make_page(0, [_blk("p0_b1", "Open the valve safely")])],
        )
        calls: list[int] = []

        class _RetryOnceProvider:
            model_name = "rt-model"

            async def complete(self, sys_p: str, usr_p: str) -> str:
                calls.append(1)
                data = json.loads(usr_p)
                key = next(iter(data))
                if len(calls) == 1:
                    return json.dumps({key: "Open the valve safely"}, ensure_ascii=False)
                return json.dumps({key: "安全打开阀门"}, ensure_ascii=False)

        out = asyncio.run(
            retranslate_block_text(
                _RetryOnceProvider(), ir, "Open the valve safely", tm_store=store, block_id="p0_b1"
            )
        )
        assert out == "安全打开阀门"
        assert len(calls) == 2
        assert store.get_reuse("rt-model", "en", "zh", False, "Open the valve safely") == "安全打开阀门"

        # Page retranslate also retries and writes back cleanly.
        calls.clear()
        page = _make_page(0, [_blk("p0_b2", "Close the valve slowly")])
        ir.pages = [page]
        asyncio.run(retranslate_page_blocks(ir, page, _RetryOnceProvider(), tm_store=store))
        assert page.blocks[0].dst_text == "安全打开阀门"
        assert len(calls) == 2
        assert store.get_reuse("rt-model", "en", "zh", False, "Close the valve slowly") == "安全打开阀门"
    finally:
        store.close()


def test_qa_gate_three_state_verdict_and_wrong_script_hard_fail(tmp_path: Path) -> None:
    src = tmp_path / "src.pdf"
    clean = tmp_path / "clean.pdf"
    out = tmp_path / "out.pdf"
    for p in (src, clean, out):
        pdf = pikepdf.new()
        pdf.add_blank_page(page_size=(595.0, 842.0))
        pdf.save(p)

    # 1. Deliverable
    blk_ok = _blk("p0_b1", "Hello world", "你好世界")
    blk_ok.typeset_result = TypesetResult(fitted_font_size=10.0, fitted_line_height=1.2, lines=["你好世界"])
    ir_ok = IRDocument(job_id="qa_ok", doc_meta=DocMeta(target_lang="zh"), pages=[_make_page(0, [blk_ok])])
    rep_ok = evaluate_rendered_pdf(src, clean, out, ir_ok)
    assert rep_ok.passed is True and rep_ok.verdict == "deliverable" and rep_ok.review_blocks == []

    # 2. Needs review (term miss + compressed + overflow)
    blk_rev = _blk("p0_b2", "Long sentence", "短译文")
    blk_rev.warnings = [WARN_TERM_MISS, WARN_OVERFLOW]
    blk_rev.llm_compressed = True
    blk_rev.typeset_result = TypesetResult(fitted_font_size=5.5, fitted_line_height=1.2, lines=["短译文"], warning=WARN_OVERFLOW)
    ir_rev = IRDocument(job_id="qa_rev", doc_meta=DocMeta(target_lang="zh"), pages=[_make_page(0, [blk_rev])])
    rep_rev = evaluate_rendered_pdf(src, clean, out, ir_rev)
    assert rep_rev.passed is True and rep_rev.verdict == "needs_review"
    assert rep_rev.total_term_miss_blocks == 1 and rep_rev.total_compressed_blocks == 1
    assert rep_rev.review_blocks == ["p0_b2"]

    # 3. Hard fail (wrong script for English target)
    blk_ws = _blk("p0_b3", "无忧指南", "无忧 Guide")
    blk_ws.typeset_result = TypesetResult(fitted_font_size=10.0, fitted_line_height=1.2, lines=["无忧 Guide"])
    ir_ws = IRDocument(job_id="qa_ws", doc_meta=DocMeta(target_lang="en"), pages=[_make_page(0, [blk_ws])])
    rep_ws = evaluate_rendered_pdf(src, clean, out, ir_ws)
    assert rep_ws.passed is False and rep_ws.verdict == "failed"


def test_pdf_info_translation_and_outline_heading_sync(tmp_path: Path) -> None:
    src = tmp_path / "meta.pdf"
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(595.0, 842.0))
    pdf.docinfo["/Title"] = "Annual Technical Report"
    pdf.docinfo["/Subject"] = "System Architecture"
    pdf.docinfo["/Author"] = "FidelPDF Team"
    pdf.save(src)

    ws = tmp_path / "ws"
    eng = FidelPDFEngine()
    base_ir = eng.parse(src, ws)
    assert base_ir.doc_meta.pdf_info["Title"] == "Annual Technical Report"
    assert base_ir.doc_meta.pdf_info["Subject"] == "System Architecture"
    assert base_ir.doc_meta.pdf_info["Author"] == "FidelPDF Team"

    ir = base_ir.derive_for_language("zh")
    ir.pages[0].blocks = [_blk("p0_b1", "Annual Technical Report", block_type="title")]
    ir.outlines = [OutlineNode(id="o1", src_title="Annual Technical Report", target_page=0)]

    class _MetaProvider:
        model_name = "meta-llm"

        async def complete(self, sys_p: str, usr_p: str) -> str:
            low = sys_p.lower()
            if "terminology extractor" in low:
                return json.dumps({"doc_summary": "Report", "glossary": {}, "do_not_translate": []})
            data = json.loads(usr_p)
            mapping = {
                "Annual Technical Report": "年度技术报告",
                "System Architecture": "系统架构",
            }
            return json.dumps({k: mapping.get(v, f"译:{v}") for k, v in data.items()}, ensure_ascii=False)

    asyncio.run(run_pass6_translate(ir, _MetaProvider(), max_concurrency=1))
    assert ir.outlines[0].dst_title == "年度技术报告"
    assert ir.doc_meta.dst_pdf_info["Title"] == "年度技术报告"
    assert ir.doc_meta.dst_pdf_info["Subject"] == "系统架构"

    out_pdf = tmp_path / "out_meta.pdf"
    run_pass9_write(ws / "clean_base.pdf", src, ir, out_pdf)
    with pikepdf.open(out_pdf) as pk:
        assert str(pk.docinfo["/Title"]) == "年度技术报告"
        assert str(pk.docinfo["/Subject"]) == "系统架构"
        assert str(pk.docinfo["/Author"]) == "FidelPDF Team"
