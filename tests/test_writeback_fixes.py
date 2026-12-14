"""D1/D3/D9 write-back fixes and the global-engine end-to-end switch."""

from __future__ import annotations

import asyncio
import re

import pikepdf
import pytest

from fidelpdf.fonts.embedder import subset_and_embed_font
from fidelpdf.fonts.resolver import resolve_font
from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    DocMeta,
    IRDocument,
    PageIR,
    PagePreflight,
    TypesetResult,
)
from fidelpdf.passes.pass6_translator import shorten_text_with_llm
from fidelpdf.passes.pass9_writer import _align_token_offsets, _build_page_overlay_bytes, _split_by_style


def _page(block: BlockIR) -> PageIR:
    return PageIR(
        page_index=0,
        width=300.0,
        height=400.0,
        media_box=[0.0, 0.0, 300.0, 400.0],
        crop_box=[0.0, 0.0, 300.0, 400.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[block],
    )


def _block(text: str, fs: float = 20.0) -> BlockIR:
    return BlockIR(
        id="b1",
        src_bbox=[50.0, 50.0, 240.0, 80.0],
        layout_bbox=[50.0, 50.0, 240.0, 80.0],
        src_text=text,
        dst_text=text,
        style=BlockStyle(font_family="sans", font_size=fs, line_height=1.2),
    )


# ---------------------------------------------------------------------------
# D1: baseline anchors on the real subset ascender
# ---------------------------------------------------------------------------


def test_embedded_handle_exposes_real_ascent() -> None:
    pdf = pikepdf.new()
    spec = resolve_font("sans", False, False, "A")
    handle = subset_and_embed_font(pdf, spec, ["A"], "/F0")
    assert 0.6 <= handle.ascent_em <= 1.5
    assert handle.descent_em > 0.0


def test_baseline_uses_handle_ascent() -> None:
    pdf = pikepdf.new()
    spec = resolve_font("sans", False, False, "A")
    handle = subset_and_embed_font(pdf, spec, ["A"], "/F0")
    handle.ascent_em = 1.1

    blk = _block("A", fs=20.0)
    blk.typeset_result = TypesetResult(
        fitted_font_size=20.0, fitted_line_height=1.2, lines=["A"], line_tokens=[["A"]]
    )
    page = _page(blk)
    data = _build_page_overlay_bytes(page, {(handle.spec.path, handle.spec.font_number): handle}).decode("ascii")
    matrices = re.findall(r"([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+) Tm", data)
    assert matrices, data
    pdf_y = float(matrices[0][5])
    expected = 400.0 - (50.0 + 20.0 * 1.1)
    assert abs(pdf_y - expected) <= 0.01, (pdf_y, expected)


# ---------------------------------------------------------------------------
# D3: explicit token offsets (no more dst_text.find heuristic)
# ---------------------------------------------------------------------------


def test_token_offsets_align_duplicate_lines() -> None:
    blk = _block("Total: 10\nTotal: 20")
    tok_lines = [["Total: 10"], ["Total: 20"]]
    offsets = _align_token_offsets(blk, tok_lines)
    assert offsets == [[0], [10]], offsets


def test_token_offsets_survive_collapsed_whitespace() -> None:
    blk = _block("A   B  C")
    offsets = _align_token_offsets(blk, [["A", " ", "B"]])
    starts = offsets[0]
    assert starts[0] == 0
    assert blk.dst_text[starts[2]] == "B"


def test_span_style_uses_explicit_offsets_not_find() -> None:
    text = "Total: 10\nTotal: 20"
    blk = _block(text)
    blk.spans = [{"dst_start": 10, "dst_end": 19, "is_bold": True, "is_italic": False, "color_rgb": [0, 0, 0]}]
    tok_lines = [["Total: 10"], ["Total: 20"]]
    offsets = _align_token_offsets(blk, tok_lines)
    runs = [(10, 19, True, False, [0, 0, 0])]
    first = _split_by_style(tok_lines[0][0], offsets[0][0], runs, default=(False, False, [0, 0, 0]))
    second = _split_by_style(tok_lines[1][0], offsets[1][0], runs, default=(False, False, [0, 0, 0]))
    assert first == [("Total: 10", False, False, [0, 0, 0])]
    assert second == [("Total: 20", True, False, [0, 0, 0])]


# ---------------------------------------------------------------------------
# D9: compression prompt carries the box, glossary and semantic guard
# ---------------------------------------------------------------------------


class _CapturingProvider:
    model_name = "capture"

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.system_prompt = ""

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        self.system_prompt = system_prompt
        return self.reply


def test_shorten_prompt_includes_box_and_glossary() -> None:
    provider = _CapturingProvider("设备已就绪。")
    asyncio.run(
        shorten_text_with_llm(
            provider,
            "The Device is ready.",
            "该设备已就绪。",
            "zh",
            6,
            box_w=200.0,
            box_h=40.0,
            font_size=10.0,
            glossary={"Device": "装置"},
        )
    )
    assert "200pt" in provider.system_prompt
    assert "40pt" in provider.system_prompt
    assert "10.0pt" in provider.system_prompt
    assert "装置" in provider.system_prompt
    assert "Do not add or remove facts" in provider.system_prompt


def test_shorten_rejects_glossary_violation() -> None:
    provider = _CapturingProvider("设备已就绪。")
    out = asyncio.run(
        shorten_text_with_llm(
            provider,
            "The Device is ready.",
            "该设备已就绪。",
            "zh",
            6,
            glossary={"Device": "装置"},
        )
    )
    # Shorter but misses the mandated glossary rendering: keep the original translation.
    assert out == "该设备已就绪。"


def test_compression_metadata_fields_round_trip() -> None:
    blk = _block("设备已就绪。")
    blk.dst_text_origin = "该设备已就绪。"
    blk.llm_compressed = True
    clone = BlockIR.model_validate(blk.model_dump())
    assert clone.dst_text_origin == "该设备已就绪。"
    assert clone.llm_compressed is True


# ---------------------------------------------------------------------------
# Global engine switch: end-to-end through the public API
# ---------------------------------------------------------------------------


def test_global_engine_sets_group_ids(tmp_path, make_sample_pdf, monkeypatch) -> None:
    from fidelpdf.ir.workspace import JobWorkspace
    from fidelpdf.pipeline import FidelPDFEngine

    monkeypatch.setenv("FIDELPDF_LAYOUT_ENGINE", "global")
    src = make_sample_pdf()
    ws_dir = tmp_path / "ws_global"
    engine = FidelPDFEngine()
    out = tmp_path / "out_global.pdf"
    engine.translate_pdf(src, out, ws_dir, dst_lang="zh", mode="mono", provider_name="mock")

    ir = JobWorkspace(ws_dir).load_lang_ir("zh")
    grouped = [
        b for p in ir.pages for b in p.blocks if b.typeset_result is not None and b.typeset_result.group_id
    ]
    assert grouped, "global engine did not annotate any group_id"
    assert out.is_file() and out.stat().st_size > 0
