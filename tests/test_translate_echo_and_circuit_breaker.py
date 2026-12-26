"""Regression tests for FIX-056: cognate-with-digits echo false positive & Pass 6 circuit breaker."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from fidelpdf.errors import WARN_PAGE_TRANSLATE_FAILED, WARN_TRANSLATE_FALLBACK
from fidelpdf.ir.schema import BlockIR, DocMeta, IRDocument, PageIR
from fidelpdf.passes.pass6_translator import (
    looks_like_untranslated_echo,
    run_pass6_translate,
)


def _make_ir(texts: list[str], target_lang: str = "en") -> IRDocument:
    blocks = [
        BlockIR(
            id=f"p0_b{i + 1}",
            src_text=t,
            src_bbox=[40.0, 60.0 + i * 24.0, 500.0, 78.0 + i * 24.0],
            layout_bbox=[40.0, 60.0 + i * 24.0, 500.0, 78.0 + i * 24.0],
        )
        for i, t in enumerate(texts)
    ]
    return IRDocument(
        job_id="test_fix056",
        doc_meta=DocMeta(source_lang="en", target_lang=target_lang, page_count=1),
        pages=[
            PageIR(
                page_index=0,
                width=595.0,
                height=842.0,
                media_box=[0.0, 0.0, 595.0, 842.0],
                crop_box=[0.0, 0.0, 595.0, 842.0],
                blocks=blocks,
            )
        ],
    )


def test_echo_allows_cognate_label_with_long_date_or_digits() -> None:
    # Spanish -> English bank statement header: only "Periodo" -> "Period" changes,
    # while 21 date/punctuation characters stay identical.
    assert (
        looks_like_untranslated_echo(
            "Periodo: 01/10/2026 - 31/10/2026",
            "Period: 01/10/2026 - 31/10/2026",
        )
        == ""
    )
    # Exact untouched copy must still be rejected.
    assert (
        looks_like_untranslated_echo(
            "Periodo: 01/10/2026 - 31/10/2026",
            "Periodo: 01/10/2026 - 31/10/2026",
        )
        != ""
    )
    # Long prose near-copy (>=24 alpha chars) must still be caught.
    assert (
        looks_like_untranslated_echo(
            "Documento creado para una prueba bancaria ficticia.",
            "Documento creado para una prueba bancaria fictici.",
        )
        != ""
    )


def test_pass6_circuit_breaker_stops_binary_split_on_connect_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)

    async def _no_sleep(_sec: float) -> None:
        return None

    monkeypatch.setattr("fidelpdf.passes.pass6_translator.asyncio.sleep", _no_sleep)

    class _DownProvider:
        model_name = "test-down"
        calls = 0

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            self.calls += 1
            raise httpx.ConnectError("Connection refused")

    prov = _DownProvider()
    ir = _make_ir([f"Movimiento bancario numero {i}" for i in range(12)])
    asyncio.run(run_pass6_translate(ir, prov, cache_mode="off"))

    # Without circuit breaking, 12 blocks would expand to 23 binary-split nodes x retries (~69 calls).
    # With fast-fail + circuit breaker: prescan (<=2) + first batch (<=2) = <=4 calls total.
    assert prov.calls <= 4
    stats = ir.doc_meta.translation_stats
    assert stats["circuit_broken"] is True
    assert "ConnectError" in stats["last_error"]
    assert stats["llm_fallbacks"] == 12
    assert WARN_PAGE_TRANSLATE_FAILED in ir.pages[0].runtime_warnings
    assert all(WARN_TRANSLATE_FALLBACK in b.warnings for b in ir.pages[0].blocks)


def test_pass6_circuit_breaker_immediate_on_http_401(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)

    class _AuthFailProvider:
        model_name = "test-401"
        calls = 0

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            self.calls += 1
            req = httpx.Request("POST", "https://example.invalid/v1/chat/completions")
            resp = httpx.Response(401, request=req)
            raise httpx.HTTPStatusError("Unauthorized", request=req, response=resp)

    prov = _AuthFailProvider()
    ir = _make_ir([f"Transferencia bancaria {i}" for i in range(8)])
    asyncio.run(run_pass6_translate(ir, prov, cache_mode="off"))

    # 1 prescan + 1 batch = 2 calls (no backoff retries, no binary splitting).
    assert prov.calls <= 2
    stats = ir.doc_meta.translation_stats
    assert stats["circuit_broken"] is True
    assert "HTTP 401" in stats["last_error"]


def test_index_html_surfaces_translation_error_in_status_bar() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert "txStats.last_error" in html
    assert "翻译失败" in html


def test_doc_spacing_canonicalization_unifies_spurious_split_spaces(monkeypatch: pytest.MonkeyPatch) -> None:
    from fidelpdf.passes.pass6_translator import _build_doc_spacing_canonical_map

    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    ir = _make_ir(
        [
            "ATM Cash Deposit",
            "AT M Cash Deposit",
            "A TM Cash Deposit",
            "in to",
            "into",
        ],
        target_lang="es",
    )
    cmap = _build_doc_spacing_canonical_map(ir)
    assert cmap.get("AT M Cash Deposit") == "ATM Cash Deposit"
    assert cmap.get("A TM Cash Deposit") == "ATM Cash Deposit"
    # Distinct lowercase 2-word phrase must not be merged into 1-word "into".
    assert "in to" not in cmap

    seen_prompts: list[str] = []

    class _FakeEsProvider:
        model_name = "test-es-canon"

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            if "terminology extractor" in system_prompt.lower():
                return '{"doc_summary": "Bank statement", "glossary": {}, "do_not_translate": []}'
            seen_prompts.append(user_prompt)
            import json as _json

            req = _json.loads(user_prompt)
            out = {}
            for k, v in req.items():
                if v == "ATM Cash Deposit":
                    out[k] = "Depósito en efectivo en cajero automático"
                elif v == "in to":
                    out[k] = "en para"
                else:
                    out[k] = "dentro de"
            return _json.dumps(out, ensure_ascii=False)

    asyncio.run(run_pass6_translate(ir, _FakeEsProvider(), cache_mode="off"))
    dsts = [b.dst_text for b in ir.pages[0].blocks[:3]]
    assert dsts == [
        "Depósito en efectivo en cajero automático",
        "Depósito en efectivo en cajero automático",
        "Depósito en efectivo en cajero automático",
    ]
    assert all("A TM" not in p and "AT M" not in p for p in seen_prompts)
