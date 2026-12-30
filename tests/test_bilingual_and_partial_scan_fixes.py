"""Regression tests for FIX-023 (target-lang passthrough & script guard) and FIX-024 (partial scan OCR)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from fidelpdf.ir.schema import BlockIR, DocMeta, ImageBlock, IRDocument, PageIR
from fidelpdf.passes.pass6_translator import (
    _DiskCache,
    is_already_target_language,
    run_pass6_translate,
    validate_translation_detail,
)
from fidelpdf.pipeline import _should_upgrade_partial_ocr_page
from fidelpdf.vision.ocr_inpaint import extract_embedded_image_prose_blocks


def _mk_blk(bid: str, text: str, bbox: list[float] | None = None, locked: bool = False) -> BlockIR:
    b = bbox or [10.0, 10.0, 120.0, 26.0]
    return BlockIR(
        id=bid,
        src_bbox=list(b),
        layout_bbox=list(b),
        raw_src_text=text,
        src_text=text,
        dst_text="",
        locked=locked,
    )


def test_already_target_language_skips_llm_for_zh_to_en_and_en_to_zh(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    monkeypatch.setattr("fidelpdf.config.load_dotenv_file", lambda *a, **kw: None)

    assert is_already_target_language("CEMENTED CARBIDE", "zh", "en") is True
    assert is_already_target_language("metal powder polymer binder", "zh", "en") is True
    assert is_already_target_language("硬质合金 CEMENTED", "zh", "en") is False
    assert is_already_target_language("Bonjour tout le monde", "fr", "en") is False
    assert is_already_target_language("硬质合金工艺简介", "ja", "zh") is False
    assert is_already_target_language("硬质合金工艺简介", "en", "zh") is True
    assert is_already_target_language("硬质合金 MIM", "en", "zh") is False

    seen_ids: list[str] = []

    class _Recorder:
        model_name = "test-bilingual-guard"

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            if "terminology extractor" in system_prompt.lower():
                return json.dumps({"doc_summary": "Doc", "glossary": {}})
            if "bookmark" in system_prompt.lower():
                return "{}"
            req = json.loads(user_prompt)
            seen_ids.extend(req.keys())
            return json.dumps({k: "Translated EN" for k in req}, ensure_ascii=False)

    page = PageIR(
        page_index=0,
        width=600.0,
        height=800.0,
        media_box=[0.0, 0.0, 600.0, 800.0],
        crop_box=[0.0, 0.0, 600.0, 800.0],
        blocks=[
            _mk_blk("b1", "CEMENTED CARBIDE"),
            _mk_blk("b2", "metal powder polymer binder"),
            _mk_blk("b3", "工厂全貌"),
            _mk_blk("b4", "硬质合金 MIM"),
        ],
    )
    ir = IRDocument(job_id="bi_skip", doc_meta=DocMeta(source_lang="zh", target_lang="en"), pages=[page])
    asyncio.run(run_pass6_translate(ir, _Recorder(), cache_path=tmp_path / "tx.json", max_concurrency=1))

    assert "b1" not in seen_ids
    assert "b2" not in seen_ids
    assert set(seen_ids) == {"b3", "b4"}
    assert page.blocks[0].dst_text == "CEMENTED CARBIDE"
    assert page.blocks[1].dst_text == "metal powder polymer binder"
    assert page.blocks[2].dst_text == "Translated EN"


def test_validate_translation_rejects_cjk_output_for_english_target_and_invalidates_cache(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    monkeypatch.setattr("fidelpdf.config.load_dotenv_file", lambda *a, **kw: None)

    ok1, _, r1 = validate_translation_detail("CEMENTED CARBIDE", "硬质合金", target_lang="en")
    assert ok1 is False and r1.startswith("wrong target script")
    ok2, _, r2 = validate_translation_detail("无忧指南", "Graduation 无忧 Guide", target_lang="en")
    assert ok2 is False and r2.startswith("wrong target script")

    calls = 0

    class _Provider:
        model_name = "test-script-cache"

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            nonlocal calls
            if "terminology extractor" in system_prompt.lower():
                return json.dumps({"doc_summary": "Doc", "glossary": {}})
            if "bookmark" in system_prompt.lower():
                return "{}"
            calls += 1
            return json.dumps({k: "Factory Overview" for k in json.loads(user_prompt)})

    cache_path = tmp_path / "tx.json"

    def _mk_ir() -> IRDocument:
        return IRDocument(
            job_id="script_cache",
            doc_meta=DocMeta(source_lang="zh", target_lang="en"),
            pages=[
                PageIR(
                    page_index=0,
                    width=600.0,
                    height=800.0,
                    media_box=[0.0, 0.0, 600.0, 800.0],
                    crop_box=[0.0, 0.0, 600.0, 800.0],
                    blocks=[_mk_blk("b1", "工厂全貌")],
                )
            ],
        )

    asyncio.run(run_pass6_translate(_mk_ir(), _Provider(), cache_path=cache_path, max_concurrency=1))
    disk = _DiskCache(cache_path)
    disk.data = {k: "混入中文 Factory" for k in disk.data}
    disk.flush()

    calls = 0
    second = _mk_ir()
    asyncio.run(run_pass6_translate(second, _Provider(), cache_path=cache_path, max_concurrency=1))
    assert calls > 0
    assert second.pages[0].blocks[0].dst_text == "Factory Overview"


def test_should_upgrade_partial_ocr_page_thresholds() -> None:
    vec = [_mk_blk("v1", "EQUIPMENT LIST", [800.0, 60.0, 1000.0, 90.0])]
    ocr_partial = [
        _mk_blk("o1", "工厂全貌", [50.0, 50.0, 150.0, 80.0]),
        _mk_blk("o2", "注射机（26X）", [650.0, 200.0, 740.0, 220.0]),
        _mk_blk("o3", "烧结线", [300.0, 480.0, 350.0, 500.0]),
        _mk_blk("o4", "整形线", [300.0, 610.0, 350.0, 630.0]),
        _mk_blk("o5", "EQUIPMENT LIST", [802.0, 62.0, 998.0, 88.0]),
    ]
    assert _should_upgrade_partial_ocr_page(ocr_partial, vec, visible_non_ws_chars=121) is True
    assert _should_upgrade_partial_ocr_page(ocr_partial[:2], vec, visible_non_ws_chars=121) is False
    assert _should_upgrade_partial_ocr_page([ocr_partial[4]], vec, visible_non_ws_chars=121) is False


def test_extract_embedded_image_prose_blocks_short_titles_toggle() -> None:
    img = Image.new("RGB", (600, 400), (255, 255, 255))
    ibs = [ImageBlock(id="img0", bbox=[10.0, 10.0, 280.0, 180.0])]
    fake_blocks = [_mk_blk("c1", "工厂全貌", [20.0, 20.0, 110.0, 45.0])]
    with (
        patch("fidelpdf.vision.ocr_inpaint._get_ocr_engine", return_value=object()),
        patch("fidelpdf.vision.ocr_inpaint.extract_ocr_blocks_from_pil", return_value=fake_blocks),
    ):
        assert extract_embedded_image_prose_blocks(img, 0, 600.0, 400.0, ibs, [], allow_short_titles=False) == []
        kept = extract_embedded_image_prose_blocks(img, 0, 600.0, 400.0, ibs, [], allow_short_titles=True)
        assert len(kept) == 1
        assert kept[0].src_text == "工厂全貌"


def test_validate_translation_rejects_simplified_chinese_leak_in_ja() -> None:
    from fidelpdf.passes.pass6_translator import validate_translation_detail

    # Simplified-Chinese-only characters leaked into Japanese must be rejected
    for src, bad_ja in [
        ("Two stone islands", "二石之岛"),
        ("Fixed island — the light monolith", "固定岛台 — 光之巨石"),
        ("Kitchen Islands — Ruchey, Dom 1", "厨房中岛 — Ruchey, Dom 1"),
        (
            "The whole body is translucent stone, lit from inside.",
            "整体为半透明石材，内部发光；顶面与侧面浑然一体。",
        ),
    ]:
        ok, _norm, reason = validate_translation_detail(src, bad_ja, target_lang="ja")
        assert ok is False, f"Expected rejection for Simplified Chinese leak: {bad_ja}"
        assert "Simplified Chinese" in reason

    # Valid Japanese (both Kana+Kanji prose and pure JIS Kanji headings) must pass
    for src, good_ja in [
        ("Two stone islands", "2つのストーンアイランド"),
        ("Fixed island — the light monolith", "固定式アイランド — 光のモノリス"),
        ("Dimensions", "寸法"),
        ("Lighting", "背面発光"),
        ("Moving parts", "可動部品"),
    ]:
        ok, _norm, reason = validate_translation_detail(src, good_ja, target_lang="ja")
        assert ok is True, f"False positive rejection for valid Japanese '{good_ja}': {reason}"
