"""Comprehensive offline tests for SQLite Translation Memory, replay mode, token optimizations & telemetry."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest

from fidelpdf.config import LLMConfig, TranslationConfig
from fidelpdf.ir.schema import BlockIR, BlockStyle, DocMeta, IRDocument, OutlineNode, PageIR, PagePreflight
from fidelpdf.passes.pass6_translator import (
    MockTranslatorProvider,
    OpenAICompatibleProvider,
    _build_batch_system_prompt,
    _llm_stage,
    run_pass6_translate,
    shorten_text_with_llm,
)
from fidelpdf.tm_cache import (
    CacheStats,
    ReplayCacheMissError,
    TranslationMemoryStore,
    block_glossary_hash,
    budget_bucket,
    is_mock_model,
    normalize_src_for_reuse,
)


def _page(idx: int, texts: list[tuple[str, str]], widths: list[float] | None = None) -> PageIR:
    blocks: list[BlockIR] = []
    for bi, (bid, txt) in enumerate(texts):
        w = widths[bi] if widths and bi < len(widths) else 320.0
        y0 = 40.0 + bi * 30.0
        blocks.append(
            BlockIR(
                id=bid,
                block_type="table_cell" if widths else "paragraph",
                src_bbox=[20.0, y0, 20.0 + w, y0 + 18.0],
                layout_bbox=[20.0, y0, 20.0 + w, y0 + 18.0],
                src_text=txt,
                style=BlockStyle(font_size=10.0),
            )
        )
    return PageIR(
        page_index=idx,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=blocks,
    )


class _FakeLLM:
    def __init__(self, model_name: str = "fake-gpt-4o", prefix: str = "译:") -> None:
        self.model_name = model_name
        self.prefix = prefix
        self.calls: list[tuple[str, str]] = []

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.calls.append((system_prompt, user_prompt))
        lo = system_prompt.lower()
        if "terminology extractor" in lo:
            return json.dumps({"doc_summary": "Manual", "glossary": {"Sensor": "传感器"}}, ensure_ascii=False)
        if "bookmark titles" in lo:
            req = json.loads(user_prompt)
            return json.dumps({k: f"目录:{v}" for k, v in req.items()}, ensure_ascii=False)
        if "shorten" in lo:
            return "传感器就绪。"
        req = json.loads(user_prompt)
        out: dict[str, str] = {}
        for k, v in req.items():
            translated = f"{self.prefix}{v}"
            if "sensor" in system_prompt.lower() and "传感器" in system_prompt:
                translated = translated.replace("Sensor", "传感器")
            out[k] = translated
        return json.dumps(out, ensure_ascii=False)


def test_tm_helpers_and_config_env(monkeypatch: pytest.MonkeyPatch) -> None:
    assert normalize_src_for_reuse("  Hello\n  world   {{KEEP_0}}  ") == "Hello world {{KEEP_0}}"
    assert budget_bucket(None) == "none"
    assert budget_bucket(10) == "tight"
    assert budget_bucket(16) == "tight"
    assert budget_bucket(32) == "medium"
    assert budget_bucket(48) == "medium"
    assert budget_bucket(80) == "wide"
    assert is_mock_model("mock-deterministic") is True
    assert is_mock_model("MockCustom") is True
    assert is_mock_model("gpt-4o") is False

    h1 = block_glossary_hash("The Sensor failed", {"Sensor": "传感器", "Valve": "阀门"})
    h2 = block_glossary_hash("The Sensor failed", {"Sensor": "传感器", "Pump": "泵"})
    assert h1 and h1 == h2
    assert block_glossary_hash("No match here", {"Valve": "阀门"}) == ""

    monkeypatch.setattr("fidelpdf.config.load_dotenv_file", lambda *a, **kw: {})
    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    monkeypatch.delenv("FIDELPDF_CACHE_MODE", raising=False)
    cfg = TranslationConfig.from_env()
    assert cfg.tm_path is None
    assert cfg.cache_mode == "reuse"

    monkeypatch.setenv("FIDELPDF_TM_PATH", "off")
    assert TranslationConfig.from_env().tm_path is None
    monkeypatch.setenv("FIDELPDF_TM_PATH", "some/tm.sqlite")
    monkeypatch.setenv("FIDELPDF_CACHE_MODE", "replay")
    cfg2 = TranslationConfig.from_env()
    assert cfg2.tm_path == Path("some/tm.sqlite")
    assert cfg2.cache_mode == "replay"


def test_l1_hits_for_glossary_outlines_blocks_and_shorten(tmp_path: Path) -> None:
    store = TranslationMemoryStore(tmp_path / "tm.sqlite")
    try:
        def _ir() -> IRDocument:
            return IRDocument(
                job_id="l1",
                doc_meta=DocMeta(source_lang="en", target_lang="zh"),
                outlines=[OutlineNode(id="o1", src_title="Overview", target_page=0)],
                pages=[_page(0, [("p0_b1", "The Sensor is ready.")])],
            )

        p1 = _FakeLLM()
        stats1 = CacheStats()
        ir1 = asyncio.run(run_pass6_translate(_ir(), p1, tm_store=store, stats=stats1, max_concurrency=1))
        assert ir1.doc_meta.glossary.get("Sensor") == "传感器"
        assert ir1.outlines[0].dst_title == "目录:Overview"
        assert ir1.pages[0].blocks[0].dst_text == "译:The 传感器 is ready."
        assert len(p1.calls) == 3

        s1 = asyncio.run(
            shorten_text_with_llm(
                p1,
                "The Sensor is ready.",
                "该传感器目前已经完全准备就绪了。",
                "zh",
                10,
                glossary={"Sensor": "传感器"},
                tm_store=store,
                stats=stats1,
            )
        )
        assert s1 == "传感器就绪。"
        assert stats1.shorten_llm_calls == 1

        p2 = _FakeLLM()
        stats2 = CacheStats()
        ir2 = asyncio.run(run_pass6_translate(_ir(), p2, tm_store=store, stats=stats2, max_concurrency=1))
        assert len(p2.calls) == 0
        assert stats2.glossary_cached == 1
        assert stats2.outlines_cached == 1
        assert stats2.l1_hits == 1
        assert ir2.pages[0].blocks[0].dst_text == "译:The 传感器 is ready."

        s2 = asyncio.run(
            shorten_text_with_llm(
                p2,
                "The Sensor is ready.",
                "该传感器目前已经完全准备就绪了。",
                "zh",
                10,
                glossary={"Sensor": "传感器"},
                tm_store=store,
                stats=stats2,
            )
        )
        assert s2 == "传感器就绪。"
        assert stats2.shorten_cached == 1
        assert stats2.shorten_llm_calls == 0
        assert len(p2.calls) == 0
    finally:
        store.close()


def test_l2_reuse_and_strict_mode_isolation(tmp_path: Path) -> None:
    store = TranslationMemoryStore(tmp_path / "tm.sqlite")
    try:
        ir_a = IRDocument(
            job_id="a",
            doc_meta=DocMeta(source_lang="en", target_lang="zh", preset="general"),
            pages=[_page(0, [("p0_b1", "System calibration completed.")], widths=[360.0])],
        )
        p_warm = _FakeLLM(prefix="V1:")
        asyncio.run(run_pass6_translate(ir_a, p_warm, tm_store=store, user_glossary={"Pump": "泵"}))

        # Different preset, budget bucket (tight 60pt cell), and unrelated glossary -> L2 reuse hit!
        ir_b = IRDocument(
            job_id="b",
            doc_meta=DocMeta(source_lang="en", target_lang="zh", preset="medical"),
            pages=[_page(0, [("p0_b1", "System calibration completed.")], widths=[60.0])],
        )
        p_reuse = _FakeLLM(prefix="V2:")
        st_reuse = CacheStats()
        out_b = asyncio.run(
            run_pass6_translate(ir_b, p_reuse, tm_store=store, cache_mode="reuse", stats=st_reuse, user_glossary={"Valve": "阀门"})
        )
        assert len(p_reuse.calls) == 0
        assert st_reuse.l2_reuse_hits == 1
        assert out_b.pages[0].blocks[0].dst_text == "V1:System calibration completed."

        # Strict mode misses L2 when exact key differs, calls LLM, and keeps the original V1 record intact.
        ir_c = IRDocument(
            job_id="c",
            doc_meta=DocMeta(source_lang="en", target_lang="zh", preset="medical"),
            pages=[_page(0, [("p0_b1", "System calibration completed.")], widths=[60.0])],
        )
        p_strict = _FakeLLM(prefix="V2:")
        st_strict = CacheStats()
        out_c = asyncio.run(
            run_pass6_translate(ir_c, p_strict, tm_store=store, cache_mode="strict", stats=st_strict, user_glossary={"Valve": "阀门"})
        )
        assert len(p_strict.calls) == 1
        assert st_strict.l2_reuse_hits == 0
        assert out_c.pages[0].blocks[0].dst_text == "V2:System calibration completed."

        conn = sqlite3.connect(str(tmp_path / "tm.sqlite"))
        rows = conn.execute("SELECT preset, dst_text FROM block_translations").fetchall()
        conn.close()
        assert ("general", "V1:System calibration completed.") in rows
        assert ("medical", "V2:System calibration completed.") in rows
    finally:
        store.close()


def test_replay_mode_warm_and_cold_misses(tmp_path: Path) -> None:
    store = TranslationMemoryStore(tmp_path / "tm.sqlite")
    try:
        def _ir(extra: bool = False) -> IRDocument:
            texts = [("p0_b1", "System ready.")]
            if extra:
                texts.append(("p0_b2", "New uncached sentence."))
            return IRDocument(
                job_id="rep",
                doc_meta=DocMeta(source_lang="en", target_lang="zh"),
                outlines=[OutlineNode(id="o1", src_title="Intro" if not extra else "Uncached Title", target_page=0)],
                pages=[_page(0, texts)],
            )

        p_warm = _FakeLLM()
        asyncio.run(run_pass6_translate(_ir(extra=False), p_warm, tm_store=store))

        p_replay_ok = _FakeLLM()
        asyncio.run(run_pass6_translate(_ir(extra=False), p_replay_ok, tm_store=store, cache_mode="replay"))
        assert len(p_replay_ok.calls) == 0

        p_replay_miss = _FakeLLM()
        with pytest.raises(ReplayCacheMissError) as exc_info:
            asyncio.run(run_pass6_translate(_ir(extra=True), p_replay_miss, tm_store=store, cache_mode="replay"))
        assert len(p_replay_miss.calls) == 0
        kinds = {m["kind"] for m in exc_info.value.missing_items}
        bids = {m["block_id"] for m in exc_info.value.missing_items}
        assert {"outline", "block"} <= kinds
        assert {"o1", "p0_b2"} <= bids
    finally:
        store.close()


def test_mock_provider_never_writes_to_tm(tmp_path: Path) -> None:
    db = tmp_path / "tm.sqlite"
    store = TranslationMemoryStore(db)
    try:
        ir = IRDocument(
            job_id="mock",
            doc_meta=DocMeta(source_lang="en", target_lang="zh"),
            outlines=[OutlineNode(id="o1", src_title="Chapter One", target_page=0)],
            pages=[_page(0, [("p0_b1", "Hello mock world.")])],
        )
        asyncio.run(run_pass6_translate(ir, MockTranslatorProvider("zh"), tm_store=store))
        conn = sqlite3.connect(str(db))
        bt_cnt = conn.execute("SELECT COUNT(*) FROM block_translations").fetchone()[0]
        aux_cnt = conn.execute("SELECT COUNT(*) FROM aux_cache").fetchone()[0]
        conn.close()
        assert bt_cnt == 0
        assert aux_cnt == 0
    finally:
        store.close()


def test_nontranslatable_prefilter_and_cross_page_dedup(tmp_path: Path) -> None:
    store = TranslationMemoryStore(tmp_path / "tm.sqlite")
    try:
        ir = IRDocument(
            job_id="opt",
            doc_meta=DocMeta(source_lang="en", target_lang="zh"),
            pages=[
                _page(0, [("p0_b1", "123.45"), ("p0_b2", "mg/kg"), ("p0_b3", "{{KEEP_0}}"), ("p0_b4", "Confidential Header")]),
                _page(1, [("p1_b1", "-"), ("p1_b2", "Confidential Header")]),
            ],
        )
        provider = _FakeLLM()
        stats = CacheStats()
        out = asyncio.run(run_pass6_translate(ir, provider, tm_store=store, stats=stats, max_concurrency=1))

        assert out.pages[0].blocks[0].dst_text == "123.45"
        assert out.pages[0].blocks[1].dst_text == "mg/kg"
        assert out.pages[0].blocks[2].dst_text == "{{KEEP_0}}"
        assert out.pages[1].blocks[0].dst_text == "-"
        assert out.pages[0].blocks[3].dst_text == "译:Confidential Header"
        assert out.pages[1].blocks[1].dst_text == "译:Confidential Header"

        assert stats.passthrough_skipped == 4
        assert stats.dedup_reused == 1
        assert stats.llm_translated == 1
        batch_calls = [u for s, u in provider.calls if "translate every value" in s.lower()]
        assert len(batch_calls) == 1
        assert json.loads(batch_calls[0]) == {"p0_b4": "Confidential Header"}
    finally:
        store.close()


def test_openai_usage_telemetry_and_static_prompt_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_post(self: Any, url: str, headers: dict[str, str], json: dict[str, Any]) -> httpx.Response:
        stage_resp = {
            "choices": [{"message": {"content": "{}"}}],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 25,
                "total_tokens": 125,
                "prompt_tokens_details": {"cached_tokens": 40},
            },
        }
        return httpx.Response(200, json=stage_resp, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", _fake_post)
    prov = OpenAICompatibleProvider(LLMConfig(base_url="https://example.invalid/v1", api_key="k", model="gpt-x"))

    async def _run() -> None:
        with _llm_stage("prescan_glossary"):
            await prov.complete("sys", "usr")
        with _llm_stage("translate_batch"):
            await prov.complete("sys", "usr")
            await prov.complete("sys", "usr")

    asyncio.run(_run())
    summary = prov.get_usage_summary()
    assert summary["prescan_glossary"]["calls"] == 1
    assert summary["prescan_glossary"]["cached_tokens"] == 40
    assert summary["translate_batch"]["calls"] == 2
    assert summary["translate_batch"]["total_tokens"] == 250

    st = CacheStats()
    st.merge_usage(summary)
    d = st.to_dict()
    assert d["totals"]["calls"] == 3
    assert d["totals"]["prompt_tokens"] == 300
    assert d["totals"]["cached_tokens"] == 120
    assert d["totals"]["completion_tokens"] == 75
    assert d["totals"]["total_tokens"] == 375

    p_a = _build_batch_system_prompt(
        "Simplified Chinese",
        has_tags=False,
        budgets={"p0_b1": 12},
        prev_tail="tail A",
        req_text="Pump failure",
        glossary={"Pump": "泵"},
    )
    p_b = _build_batch_system_prompt(
        "Simplified Chinese",
        has_tags=True,
        budgets={"p1_b9": 44},
        prev_tail="tail B",
        req_text="Valve open",
        glossary={"Valve": "阀门"},
    )
    prefix = "Return ONLY a valid JSON object mapping the EXACT same block IDs."
    assert prefix in p_a and prefix in p_b
    assert p_a.split(prefix, 1)[0] == p_b.split(prefix, 1)[0]
