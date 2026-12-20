"""Offline unit tests for translation quality evaluation suite (L2 + L3 + HTML + CLI)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from fidelpdf.errors import WARN_TRANSLATE_FALLBACK
from fidelpdf.eval_quality import (
    build_quality_html_report,
    evaluate_ir_translation_quality,
    judge_pairwise_blind,
    judge_single_run,
    select_stratified_sample,
)
from fidelpdf.ir.schema import (
    BlockIR,
    DocMeta,
    IRDocument,
    PageIR,
    PagePreflight,
    ProtectedToken,
)
from scripts import eval_translation


def _blk(
    bid: str,
    src: str,
    dst: str | None,
    *,
    block_type: str = "paragraph",
    locked: bool = False,
    warnings: list[str] | None = None,
    protected_tokens: dict[str, ProtectedToken] | None = None,
) -> BlockIR:
    return BlockIR(
        id=bid,
        block_type=block_type,  # type: ignore[arg-type]
        src_bbox=[0.0, 0.0, 100.0, 20.0],
        layout_bbox=[0.0, 0.0, 100.0, 20.0],
        src_text=src,
        dst_text=dst,
        locked=locked,
        warnings=list(warnings or []),
        protected_tokens=dict(protected_tokens or {}),
    )


def _make_ir(
    blocks: list[BlockIR],
    *,
    target_lang: str = "zh",
    source_lang: str = "en",
    glossary: dict[str, str] | None = None,
    route_channel: str = "native_vector",
    job_id: str = "job_test",
) -> IRDocument:
    return IRDocument(
        job_id=job_id,
        ir_kind="derived_translation",
        doc_meta=DocMeta(
            source_lang=source_lang,
            target_lang=target_lang,
            page_count=1,
            glossary=dict(glossary or {}),
        ),
        pages=[
            PageIR(
                page_index=0,
                width=595.0,
                height=842.0,
                media_box=[0.0, 0.0, 595.0, 842.0],
                crop_box=[0.0, 0.0, 595.0, 842.0],
                preflight=PagePreflight(route_channel=route_channel),  # type: ignore[arg-type]
                blocks=blocks,
            )
        ],
    )


def test_l2_clean_cjk_ir_scores_100() -> None:
    blocks = [
        _blk(
            "b1",
            "The pressure sensor operates at 25.5 bar with model {{KEEP_0}}.",
            "压力传感器在25.5 bar下运行，型号为{{KEEP_0}}。",
            block_type="paragraph",
            protected_tokens={"{{KEEP_0}}": ProtectedToken(text="PT-100", kind="model")},
        ),
        _blk("b2", "Safety Instructions", "安全说明", block_type="title"),
        _blk("b3", "Safety Instructions", "安全说明", block_type="title"),
        _blk("b4", "mg/kg", "mg/kg", block_type="table_cell"),  # non-translatable cell ignored
        _blk("b5", "Locked footer text here", "Locked footer text here", locked=True),
    ]
    ir = _make_ir(blocks, glossary={"pressure sensor": "压力传感器"})
    res = evaluate_ir_translation_quality(ir)
    assert res.translatable_blocks == 3
    assert res.translated_blocks == 3
    assert res.fallback_count == 0
    assert res.echo_count == 0
    assert res.source_leak_count == 0
    assert res.keep_token_total == 1
    assert res.keep_token_preserved == 1
    assert res.numeric_checked == 1
    assert res.numeric_passed == 1
    assert res.glossary_matched == 1
    assert res.glossary_passed == 1
    assert res.term_consistency == 1.0
    assert res.cjk_punct_anomaly_count == 0
    assert res.composite_score == 100.0
    assert res.worst_blocks == []


def test_l2_defective_cjk_ir_catches_all_issues() -> None:
    blocks = [
        _blk(
            "b_fallback",
            "Connect the valve carefully before testing.",
            "Connect the valve carefully before testing.",
            warnings=[WARN_TRANSLATE_FALLBACK],
        ),
        _blk(
            "b_keep_miss",
            "Install module {{KEEP_0}} at 120 volts immediately.",
            "立即安装模块。",
            protected_tokens={"{{KEEP_0}}": ProtectedToken(text="MOD-9", kind="model")},
        ),
        _blk(
            "b_leak",
            "Please configure the industrial controller properly.",
            "请正确配置 the industrial controller properly system.",
        ),
        _blk(
            "b_gloss",
            "The pressure sensor requires calibration.",
            "该传感器需要校准。",
        ),
        _blk("b_rep1", "Emergency Stop", "紧急停止", block_type="table_cell"),
        _blk("b_rep2", "Emergency Stop", "急停开关", block_type="table_cell"),
        _blk(
            "b_len",
            "Short source line ok",
            "这是一个非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常长的异常翻译输出用于触发长度异常检测",
            block_type="paragraph",
        ),
        _blk(
            "b_punct",
            "First clause, second clause.",
            "第一子句,第二子句.还有第三子句?",
            block_type="paragraph",
        ),
        _blk(
            "b_decimal",
            "Ratio is 1.5 times baseline.",
            "比例为1.5倍基准值。",
            block_type="paragraph",
        ),
    ]
    ir = _make_ir(blocks, glossary={"pressure sensor": "压力传感器"})
    res = evaluate_ir_translation_quality(ir)
    assert res.fallback_count == 1
    assert res.echo_count >= 1
    assert res.source_leak_count >= 1
    assert res.keep_token_total == 1
    assert res.keep_token_preserved == 0
    assert res.numeric_checked >= 2
    assert res.numeric_passed < res.numeric_checked
    assert res.glossary_matched == 1
    assert res.glossary_passed == 0
    assert res.term_consistency == 0.5
    assert res.length_anomaly_count == 1
    assert res.cjk_punct_anomaly_count == 2  # `,` and `.` flanked by CJK; `1.5` NOT flagged
    assert res.composite_score < 70.0
    assert len(res.worst_blocks) > 0
    assert res.worst_blocks[0].severity >= res.worst_blocks[-1].severity
    issue_tags = {i for b in res.worst_blocks for i in b.issues}
    assert "fallback" in issue_tags
    assert "untranslated_echo" in issue_tags
    assert "source_leak" in issue_tags
    assert any(t.startswith("missing_keep:") for t in issue_tags)
    assert "numeric_mismatch" in issue_tags
    assert any(t.startswith("glossary_miss:") for t in issue_tags)
    assert "inconsistent_term" in issue_tags
    assert any(t.startswith("length_anomaly:") for t in issue_tags)
    assert any(t.startswith("cjk_ascii_punct:") for t in issue_tags)


def test_l2_non_cjk_source_leak_detection() -> None:
    blocks = [
        _blk("b1", "压力传感器规格", "Pressure sensor specification"),
        _blk("b2", "安装前请断开电源", "Disconnect power before 安装"),
    ]
    ir = _make_ir(blocks, source_lang="zh", target_lang="en")
    res = evaluate_ir_translation_quality(ir)
    assert res.source_leak_count == 1
    assert res.source_leak_rate == 0.5
    assert res.cjk_punct_anomaly_count == 0
    assert res.cjk_punct_score == 1.0


def test_stratified_sampler_diversity_and_determinism() -> None:
    blocks = [
        _blk("t1", "Document Title One", "文档标题一", block_type="title"),
        _blk("t2", "Document Title Two", "文档标题二", block_type="title"),
        _blk("c1", "Table Value Alpha", "表格值甲", block_type="table_cell"),
        _blk("c2", "Table Value Beta", "表格值乙", block_type="table_cell"),
        _blk(
            "k1",
            "Device {{KEEP_0}} ready",
            "设备 {{KEEP_0}} 就绪",
            protected_tokens={"{{KEEP_0}}": ProtectedToken(text="X-1", kind="model")},
        ),
        _blk("p1", "This is a long technical paragraph describing system behavior.", "这是一段描述系统行为的长技术段落。", block_type="paragraph"),
        _blk("p2", "Another longer paragraph explaining calibration steps carefully.", "另一段详细说明校准步骤的长段落。", block_type="paragraph"),
        _blk("l1", "Check power supply cable.", "检查电源线。", block_type="list_item"),
        _blk("cap1", "Figure 1 System overview", "图1 系统概览", block_type="caption"),
    ]
    ir = _make_ir(blocks)
    s1 = select_stratified_sample(ir, max_samples=5, seed=123)
    s2 = select_stratified_sample(ir, max_samples=5, seed=123)
    assert [x.block_id for x in s1] == [x.block_id for x in s2]
    assert len(s1) == 5
    buckets = {x.bucket for x in s1}
    assert buckets == {"title", "table_cell", "protected_tokens", "long_paragraph", "caption_or_list"}


class _FakeJudgeProvider:
    def __init__(self, handler: Any) -> None:
        self.model_name = "fake-judge"
        self.handler = handler
        self.calls: list[str] = []

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.calls.append(user_prompt)
        return self.handler(system_prompt, user_prompt)


def test_pairwise_blind_judge_unshuffles_and_skips_identical() -> None:
    blocks_a = [
        _blk("same", "Power supply module", "电源模块", block_type="title"),
        _blk("diff1", "Check valve pressure regularly.", "定期检查阀门压力。", block_type="paragraph"),
        _blk("diff2", "Calibrate sensor before use.", "使用前请校准传感器。", block_type="paragraph"),
        _blk("diff3", "Do not exceed rated voltage.", "切勿超过额定电压。", block_type="paragraph"),
        _blk("diff4", "Ensure proper grounding wire.", "确保接地线连接正确。", block_type="paragraph"),
    ]
    blocks_b = [
        _blk("same", "Power supply module", "电源模块", block_type="title"),
        _blk("diff1", "Check valve pressure regularly.", "阀门压力经常查。", block_type="paragraph"),
        _blk("diff2", "Calibrate sensor before use.", "用前校传感器。", block_type="paragraph"),
        _blk("diff3", "Do not exceed rated voltage.", "别超电压。", block_type="paragraph"),
        _blk("diff4", "Ensure proper grounding wire.", "接好地线。", block_type="paragraph"),
    ]
    ir_a = _make_ir(blocks_a)
    ir_b = _make_ir(blocks_b)

    # Judge always prefers whichever option matches IR A's polished translation.
    a_texts = {b.dst_text for b in blocks_a if b.id != "same"}

    def _pick_a(_sys: str, usr: str) -> str:
        opt1 = usr.split("OPTION 1:\n", 1)[1].split("\n\nOPTION 2:", 1)[0].strip()
        if opt1 in a_texts:
            return json.dumps({
                "winner": "1",
                "scores_1": {"faithfulness": 5, "fluency": 5, "terminology": 5, "formatting": 5},
                "scores_2": {"faithfulness": 3, "fluency": 2, "terminology": 3, "formatting": 4},
                "reason": "Option 1 is clearer",
            })
        return json.dumps({
            "winner": "2",
            "scores_1": {"faithfulness": 3, "fluency": 2, "terminology": 3, "formatting": 4},
            "scores_2": {"faithfulness": 5, "fluency": 5, "terminology": 5, "formatting": 5},
            "reason": "Option 2 is clearer",
        })

    prov = _FakeJudgeProvider(_pick_a)
    summary = asyncio.run(judge_pairwise_blind(ir_a, ir_b, prov, max_samples=10, seed=7))
    assert summary.sample_count == 5
    assert summary.identical_ties == 1
    assert summary.judged_count == 4
    assert len(prov.calls) == 4  # identical block skipped with 0 LLM calls
    assert summary.a_wins == 4
    assert summary.b_wins == 0
    assert summary.ties == 1
    assert summary.mean_scores_a["fluency"] == 5.0
    assert summary.mean_scores_b["fluency"] == 2.0
    orders = {it.presented_order for it in summary.items if not it.skipped_identical}
    assert orders == {"AB", "BA"}


def test_pairwise_blind_judge_malformed_json_graceful() -> None:
    ir_a = _make_ir([_blk("b1", "Keep sensor dry.", "保持传感器干燥。")])
    ir_b = _make_ir([_blk("b1", "Keep sensor dry.", "传感器保持干。")])
    prov = _FakeJudgeProvider(lambda _s, _u: "not valid json at all {{{")
    summary = asyncio.run(judge_pairwise_blind(ir_a, ir_b, prov, max_samples=5, seed=1))
    assert summary.judged_count == 1
    assert summary.ties == 1
    assert summary.items[0].winner == "tie"
    assert summary.items[0].reason == "unparseable_judge_response"


def test_single_run_judge_summary() -> None:
    ir = _make_ir([
        _blk("b1", "System startup complete.", "系统启动完成。", block_type="title"),
        _blk("b2", "Maximum torque is 10 Nm.", "最大扭矩为10 Nm。", block_type="paragraph"),
    ])
    prov = _FakeJudgeProvider(
        lambda _s, _u: json.dumps({
            "scores": {"faithfulness": 5, "fluency": 4, "terminology": 5, "formatting": 4},
            "reason": "Accurate and fluent",
        })
    )
    summary = asyncio.run(judge_single_run(ir, prov, max_samples=5, seed=42))
    assert summary.sample_count == 2
    assert summary.judged_count == 2
    assert summary.mean_scores["faithfulness"] == 5.0
    assert summary.mean_scores["fluency"] == 4.0
    assert summary.overall_mean == 4.5


def test_html_report_escaping_and_stats_bill(tmp_path: Path) -> None:
    ir = _make_ir([_blk("b1", "Test <script>alert(1)</script> input", "测试 <script> 输出")])
    l2 = evaluate_ir_translation_quality(ir).model_dump()
    l2["translation_stats"] = {
        "llm_calls": 3,
        "cache_hits": 12,
        "tm_hits": 5,
        "prompt_tokens": 1400,
        "completion_tokens": 420,
    }
    report_data = {
        "title": "Eval Report Test",
        "mode": "ir",
        "generated_at": "2026-12-19T00:00:00Z",
        "documents": [
            {
                "name": "sample.json",
                "l2": l2,
                "judge": {
                    "sample_count": 1,
                    "judged_count": 1,
                    "mean_scores": {"faithfulness": 4.0},
                    "overall_mean": 4.0,
                    "items": [
                        {
                            "page_index": 0,
                            "block_id": "b1",
                            "bucket": "long_paragraph",
                            "mean_score": 4.0,
                            "src_text": "<b>src</b>",
                            "dst_text": "<i>dst</i>",
                            "reason": "ok",
                        }
                    ],
                },
            }
        ],
    }
    out_path = build_quality_html_report(report_data, tmp_path / "report.html")
    content = out_path.read_text(encoding="utf-8")
    assert "Eval Report Test" in content
    assert "Token &amp; Cache Bill" in content
    assert "1400" in content
    assert "<script>alert(1)</script>" not in content
    assert "&lt;script&gt;" in content
    assert "&lt;b&gt;src&lt;/b&gt;" in content
    assert "http://" not in content and "https://" not in content  # no external CDN


def test_cli_ir_and_compare_ir_modes(tmp_path: Path) -> None:
    ir_a = _make_ir([_blk("b1", "Connect power cable safely.", "安全连接电源线。")], job_id="job_a")
    ir_b = _make_ir([_blk("b1", "Connect power cable safely.", "Connect power cable safely.")], job_id="job_b")
    path_a = tmp_path / "ir_zh_a.json"
    path_b = tmp_path / "ir_zh_b.json"
    path_a.write_text(ir_a.model_dump_json(), encoding="utf-8")
    path_b.write_text(ir_b.model_dump_json(), encoding="utf-8")

    out1 = tmp_path / "out_single"
    rc1 = eval_translation.main(["--ir", str(path_a), "--out", str(out1)])
    assert rc1 == 0
    s1 = json.loads((out1 / "eval_summary.json").read_text(encoding="utf-8"))
    assert s1["mode"] == "ir"
    assert s1["documents"][0]["l2"]["composite_score"] == 100.0
    assert (out1 / "eval_report.html").is_file()

    out2 = tmp_path / "out_compare"
    rc2 = eval_translation.main(["--compare-ir", str(path_a), str(path_b), "--out", str(out2)])
    assert rc2 == 0
    s2 = json.loads((out2 / "eval_summary.json").read_text(encoding="utf-8"))
    assert s2["mode"] == "compare-ir"
    assert s2["documents"][0]["l2"]["composite_score"] > s2["documents"][0]["l2_b"]["composite_score"]
    assert (out2 / "eval_report.html").is_file()


def test_cli_help_exits_zero() -> None:
    with pytest.raises(SystemExit) as exc:
        eval_translation.main(["--help"])
    assert exc.value.code == 0
