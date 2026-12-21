"""Tests for FIX-043: all 6 core translation engine optimizations."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest

from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    DocMeta,
    FlowLink,
    IRDocument,
    PageIR,
    PagePreflight,
)
from fidelpdf.passes.pass6_translator import (
    _build_batch_system_prompt,
    _prescan_glossary,
    is_already_target_language,
    run_pass6_translate,
    validate_translation_detail,
)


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


def _blk(
    bid: str,
    text: str,
    bbox: tuple[float, float, float, float] = (50.0, 50.0, 300.0, 70.0),
    block_type: str = "paragraph",
    reading_order: int = 0,
    table_cell_ref: str | None = None,
    flow_link: FlowLink | None = None,
    spans: list[dict[str, Any]] | None = None,
) -> BlockIR:
    return BlockIR(
        id=bid,
        block_type=block_type,  # type: ignore[arg-type]
        reading_order=reading_order,
        table_cell_ref=table_cell_ref,
        flow_link=flow_link,
        src_bbox=list(bbox),
        layout_bbox=list(bbox),
        src_text=text,
        style=BlockStyle(font_size=10.0),
        spans=spans or [],
    )


def test_prompt_injects_preset_doc_summary_dnt_roles_preserving_static_prefix() -> None:
    p_a = _build_batch_system_prompt(
        "Simplified Chinese",
        has_tags=False,
        budgets={"p0_b1": 18},
        prev_tail="tail A",
        req_text="Forza 60B specifications",
        glossary={"specification": "规格"},
        target_lang="zh",
        preset="brochure_manual",
        doc_summary="Lighting catalog for LED spotlights.",
        do_not_translate=["Forza 60B", "Nanlite"],
        block_roles={"p0_b1": "title"},
    )
    p_b = _build_batch_system_prompt(
        "Simplified Chinese",
        has_tags=True,
        budgets={"p1_b2": 40},
        prev_tail="tail B",
        req_text="Payment obligations",
        glossary={},
        target_lang="zh",
        preset="contract_finance",
        doc_summary="Commercial supply agreement.",
        do_not_translate=["Forza 60B"],
        block_roles={"p1_b2": "table_cell"},
    )
    prefix = "Return ONLY a valid JSON object mapping the EXACT same block IDs."
    assert prefix in p_a and prefix in p_b
    assert p_a.split(prefix, 1)[0] == p_b.split(prefix, 1)[0]
    assert "brochures and spec sheets" in p_a
    assert "Lighting catalog for LED spotlights." in p_a
    assert "Forza 60B" in p_a and "Nanlite" not in p_a
    assert '"p0_b1": "title"' in p_a
    assert "legal/financial terminology" in p_b
    assert "Forza 60B" not in p_b
    assert '"p1_b2": "table_cell"' in p_b


def test_prescan_stratified_sampling_and_do_not_translate_protection(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    pages = [
        _make_page(i, [_blk(f"p{i}_b1", f"Page {i+1} content {'Forza 60B spotlight' if i == 9 else 'general text'}")])
        for i in range(12)
    ]
    ir = IRDocument(job_id="prescan_test", doc_meta=DocMeta(source_lang="en", target_lang="zh"), pages=pages)
    seen: list[tuple[str, str]] = []

    class _Provider:
        model_name = "test-model"

        async def complete(self, sys_p: str, user_p: str) -> str:
            seen.append((sys_p, user_p))
            return json.dumps(
                {
                    "doc_summary": "LED lighting brochure.",
                    "glossary": {"spotlight": "聚光灯"},
                    "do_not_translate": ["Forza 60B", "the", "NonExistentBrand"],
                },
                ensure_ascii=False,
            )

    asyncio.run(_prescan_glossary(ir, _Provider(), user_glossary=None))
    assert seen and "Forza 60B" in seen[0][1], "page 10 must be sampled by stratified prescan"
    assert ir.doc_meta.doc_summary == "LED lighting brochure."
    assert ir.doc_meta.do_not_translate == ["Forza 60B"]

    ok_bad, _, r_bad = validate_translation_detail(
        "The Forza 60B provides high output.",
        "力量 60 提供高输出。",
        target_lang="zh",
        do_not_translate=ir.doc_meta.do_not_translate,
    )
    assert not ok_bad and "Forza 60B" in r_bad

    ok_good, _, _ = validate_translation_detail(
        "The Forza 60B provides high output.",
        "Forza 60B 提供高输出。",
        target_lang="zh",
        do_not_translate=ir.doc_meta.do_not_translate,
    )
    assert ok_good


def test_symmetric_script_leak_validation_and_already_target_lang() -> None:
    ok_ja, _, r_ja = validate_translation_detail("こんにちは世界", "こんにちは 世界", target_lang="zh")
    assert not ok_ja and "wrong target script" in r_ja

    ok_ko, _, r_ko = validate_translation_detail("粉末冶金轴承", "분말 야금 粉末冶金", target_lang="ko")
    assert not ok_ko and "wrong target script" in r_ko

    ok_en_leak, _, r_en = validate_translation_detail(
        "The student must submit all required documents before the enrollment deadline date.",
        "学生须提交 all required documents before the enrollment deadline date.",
        target_lang="zh",
    )
    assert not ok_en_leak and "wrong target script" in r_en

    ok_acr, _, _ = validate_translation_detail(
        "Submit your e-VAL and APU letter for MIM review.",
        "请提交您的 e-VAL 和 APU 函件供 MIM 审核。",
        target_lang="zh",
    )
    assert ok_acr

    assert is_already_target_language("안녕하세요 테스트입니다", "en", "ko") is True
    assert is_already_target_language("こんにちはテストです", "en", "ja") is True
    assert is_already_target_language("Привет мир тест", "en", "ru") is True
    assert is_already_target_language("안녕하세요 English word", "en", "ko") is False


def test_streaming_on_page_done_fires_incrementally(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    ir = IRDocument(
        job_id="stream_test",
        doc_meta=DocMeta(source_lang="en", target_lang="zh"),
        pages=[
            _make_page(0, [_blk("p0_b1", "Fast first page paragraph text.")]),
            _make_page(1, [_blk("p1_b1", "Slow second page paragraph text.")]),
        ],
    )
    events: list[tuple[int, float]] = []
    t0 = time.monotonic()

    class _TimedProvider:
        model_name = "test-stream-model"

        async def complete(self, sys_p: str, user_p: str) -> str:
            if "terminology extractor" in sys_p.lower():
                return json.dumps({"doc_summary": "S", "glossary": {}, "do_not_translate": []})
            data = json.loads(user_p)
            if "p1_b1" in data:
                await asyncio.sleep(0.22)
            else:
                await asyncio.sleep(0.01)
            return json.dumps({k: f"译文:{k}" for k in data}, ensure_ascii=False)

    asyncio.run(
        run_pass6_translate(
            ir,
            _TimedProvider(),
            max_concurrency=2,
            on_page_done=lambda p_idx: events.append((p_idx, time.monotonic() - t0)),
        )
    )
    assert [p for p, _ in events] == [0, 1]
    assert events[1][1] - events[0][1] >= 0.12


def test_same_column_prev_tail_and_cross_budget_short_phrase_dedup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    ir = IRDocument(
        job_id="dedup_ctx_test",
        doc_meta=DocMeta(source_lang="en", target_lang="zh"),
        pages=[
            _make_page(
                0,
                [
                    _blk("p0_b1", "Left column narrative.", bbox=(40.0, 50.0, 260.0, 70.0), reading_order=0),
                    _blk("p0_b2", "Not Available", bbox=(40.0, 100.0, 165.0, 120.0), block_type="table_cell", reading_order=1, table_cell_ref="t1:0:0"),
                    _blk("p0_b3", "NOT AVAILABLE", bbox=(200.0, 100.0, 420.0, 120.0), block_type="table_cell", reading_order=2, table_cell_ref="t1:0:1"),
                ],
            ),
            _make_page(
                1,
                [
                    _blk("p1_b1", "Unrelated table note on page two.", bbox=(320.0, 60.0, 540.0, 80.0), reading_order=0),
                ],
            ),
        ],
    )
    batch_calls: list[tuple[str, dict[str, str]]] = []

    class _SpyProvider:
        model_name = "test-spy-model"

        async def complete(self, sys_p: str, user_p: str) -> str:
            if "terminology extractor" in sys_p.lower():
                return json.dumps({"doc_summary": "D", "glossary": {}, "do_not_translate": []})
            data = json.loads(user_p)
            batch_calls.append((sys_p, data))
            return json.dumps({k: ("不适用" if "available" in v.lower() else f"译:{v}") for k, v in data.items()}, ensure_ascii=False)

    asyncio.run(run_pass6_translate(ir, _SpyProvider(), max_concurrency=1))
    assert ir.pages[0].blocks[1].dst_text == "不适用"
    assert ir.pages[0].blocks[2].dst_text == "不适用"
    sent_keys = [k for _s, d in batch_calls for k in d.keys()]
    assert sent_keys.count("p0_b2") + sent_keys.count("p0_b3") == 1
    assert all("Left column narrative." not in s for s, d in batch_calls if "p1_b1" in d)


def test_flow_link_preserves_inline_spans_and_inspector_ui_markers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    b0 = _blk(
        "p0_b1",
        "Important rule applies to every player",
        bbox=(40.0, 50.0, 260.0, 90.0),
        flow_link=FlowLink(group_id="g1", part_index=0, total_parts=2, char_ratio=0.5),
        spans=[
            {"id": 0, "src_start": 0, "src_end": 9, "is_bold": True, "is_italic": False, "color_rgb": [200, 0, 0], "is_default": False},
        ],
    )
    b1 = _blk(
        "p1_b1",
        "and ends after the final phase.",
        bbox=(40.0, 50.0, 260.0, 90.0),
        flow_link=FlowLink(group_id="g1", part_index=1, total_parts=2, char_ratio=0.5),
        spans=[
            {"id": 0, "src_start": 19, "src_end": 24, "is_bold": True, "is_italic": False, "color_rgb": [0, 0, 200], "is_default": False},
        ],
    )
    ir = IRDocument(
        job_id="flow_span_test",
        doc_meta=DocMeta(source_lang="en", target_lang="zh"),
        pages=[_make_page(0, [b0]), _make_page(1, [b1])],
    )

    class _FlowProvider:
        model_name = "test-flow-model"

        async def complete(self, sys_p: str, user_p: str) -> str:
            if "terminology extractor" in sys_p.lower():
                return json.dumps({"doc_summary": "Game", "glossary": {}, "do_not_translate": []})
            data = json.loads(user_p)
            assert "<s0>Important</s0>" in data["flow"] and "<s1>final</s1>" in data["flow"]
            return json.dumps({"flow": "<s0>重要规则</s0>适用于所有玩家，并在<s1>最终阶段</s1>后结束。"}, ensure_ascii=False)

    asyncio.run(run_pass6_translate(ir, _FlowProvider(), max_concurrency=1))
    assert b0.spans[0]["dst_start"] is not None and b0.spans[0]["dst_end"] is not None
    assert b1.spans[0]["dst_start"] is not None and b1.spans[0]["dst_end"] is not None

    html_text = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert 'id="insOriginRow"' in html_text
    assert "restoreOriginTranslation" in html_text
    assert "已自动精简" in html_text
