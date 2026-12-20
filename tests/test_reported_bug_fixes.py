"""Regression tests for reported real-document issues: F1 (span tofu), F2 (flow_link fallback), F3 (ALL-CAPS superscript), F4/D11 (table Tz & no mid-word break)."""

from __future__ import annotations

import asyncio
import json

from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    CharMap,
    DocMeta,
    FlowLink,
    IRDocument,
    PageIR,
    PagePreflight,
)
from fidelpdf.passes.pass4_guard import apply_pass4_guard
from fidelpdf.passes.pass6_translator import run_pass6_translate
from fidelpdf.passes.pass7_typesetter import typeset_page
from fidelpdf.passes.pass9_writer import _build_page_overlay_bytes
from fidelpdf.fonts.embedder import subset_and_embed_font
from fidelpdf.fonts.resolver import resolve_font


def test_f1_ascii_span_inside_cjk_block_keeps_cjk_font() -> None:
    """An ASCII-only non-default span (e.g. blue ref '1') must not switch the block's CJK text to a Latin-only font."""
    txt = "整体评估框架详见图1C。"
    blk = BlockIR(
        id="p1_b11",
        src_bbox=[50.0, 50.0, 300.0, 90.0],
        layout_bbox=[50.0, 50.0, 300.0, 90.0],
        src_text="See Fig. 1C.",
        dst_text=txt,
        style=BlockStyle(font_family="serif", font_size=9.0),
        spans=[
            {"id": 0, "src_start": 0, "src_end": 9, "is_bold": False, "is_italic": False, "color_rgb": [0, 0, 0], "is_default": True, "dst_start": None, "dst_end": None},
            {"id": 1, "src_start": 9, "src_end": 10, "is_bold": False, "is_italic": False, "color_rgb": [0, 104, 165], "is_default": False, "dst_start": 9, "dst_end": 10},
        ],
    )
    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[blk],
    )
    typeset_page(page)
    import pikepdf

    pdf = pikepdf.new()
    spec_cjk = resolve_font("serif", False, False, txt)
    h_cjk = subset_and_embed_font(pdf, spec_cjk, [txt], resource_name="/FidelF0")
    spec_lat = resolve_font("serif", False, False, "1")
    h_lat = subset_and_embed_font(pdf, spec_lat, ["1"], resource_name="/FidelF1")
    handles = {
        (spec_cjk.path, spec_cjk.font_number): h_cjk,
        (spec_lat.path, spec_lat.font_number): h_lat,
    }
    ov = _build_page_overlay_bytes(page, handles).decode("ascii")
    # Every run in this block must use the CJK handle (/FidelF0), never the Latin-only (/FidelF1)
    assert "/FidelF0 1 Tf" in ov
    if (spec_lat.path, spec_lat.font_number) != (spec_cjk.path, spec_cjk.font_number):
        assert "/FidelF1 1 Tf" not in ov


def test_f2_flow_link_degrades_to_individual_blocks_on_flow_failure() -> None:
    """When flow_link merged translation fails, members must fall back to individual translation instead of staying English."""
    b0 = BlockIR(
        id="p0_b17",
        src_bbox=[40.0, 500.0, 290.0, 620.0],
        layout_bbox=[40.0, 500.0, 290.0, 620.0],
        src_text="Primary alkaline batteries are widely used portable energy sources.",
        flow_link=FlowLink(group_id="flow_1", part_index=0, total_parts=2, char_ratio=0.5),
    )
    b1 = BlockIR(
        id="p0_b18",
        src_bbox=[305.0, 460.0, 555.0, 500.0],
        layout_bbox=[305.0, 460.0, 555.0, 500.0],
        src_text="There is a lack of regulations for proper waste management.",
        flow_link=FlowLink(group_id="flow_1", part_index=1, total_parts=2, char_ratio=0.5),
    )
    ir = IRDocument(
        job_id="flow_fallback",
        doc_meta=DocMeta(source_lang="en", target_lang="zh"),
        pages=[
            PageIR(
                page_index=0,
                width=595.0,
                height=842.0,
                media_box=[0.0, 0.0, 595.0, 842.0],
                crop_box=[0.0, 0.0, 595.0, 842.0],
                preflight=PagePreflight(page_type="native", route_channel="native_vector"),
                blocks=[b0, b1],
            )
        ],
    )

    class _FailFlowPassBatch:
        model_name = "fail-flow"

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            if "terminology extractor" in system_prompt.lower():
                return json.dumps({"doc_summary": "Doc", "glossary": {}})
            req = json.loads(user_prompt)
            if "flow" in req:
                raise RuntimeError("Simulated flow timeout")
            return json.dumps({k: f"中文译文_{k}" for k in req}, ensure_ascii=False)

    out = asyncio.run(run_pass6_translate(ir, _FailFlowPassBatch(), max_concurrency=1))
    assert out.pages[0].blocks[0].dst_text == "中文译文_p0_b17"
    assert out.pages[0].blocks[1].dst_text == "中文译文_p0_b18"


def test_f3_all_caps_engineering_sentence_not_masked_as_superscript() -> None:
    """An ALL-CAPS engineering line slightly smaller/higher than a leading prefix must not turn into 100% {{KEEP_n}} tokens."""
    sentence = '1. ALL WOOD MUST BE DE-BARKED.'
    chars: list[CharMap] = []
    x = 44.0
    for i, ch in enumerate(sentence):
        is_prefix = i < 2
        fs = 8.0 if is_prefix else 6.0
        by = 668.0 if is_prefix else 666.0  # rise = 2.0 / 8.0 = 0.25, fs ratio = 0.75
        chars.append(
            CharMap(
                char=ch,
                src_bbox=(x, by - fs, x + 4.0, by),
                stream_id="s0",
                op_index=i,
                elem_index=0,
                code=ord(ch),
                advance_pt=4.0,
                font_size=fs,
                baseline_y=by,
            )
        )
        x += 4.5
    blk = BlockIR(
        id="p0_b11",
        src_bbox=[44.0, 658.0, 300.0, 670.0],
        layout_bbox=[44.0, 658.0, 300.0, 670.0],
        raw_src_text=sentence,
        src_text=sentence,
    )
    page = PageIR(
        page_index=0,
        width=1190.0,
        height=842.0,
        media_box=[0.0, 0.0, 1190.0, 842.0],
        crop_box=[0.0, 0.0, 1190.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[blk],
    )
    apply_pass4_guard(page, chars)
    assert "{{KEEP_" not in blk.src_text
    assert blk.protected_tokens == {}


def test_f4_d11_table_cell_avoids_mid_word_break_and_emits_tz() -> None:
    """Narrow table header 'Grade' should stay on one line instead of 'Gr / ade', and wide cells emit Tz scaling."""
    b_grade = BlockIR(
        id="c1",
        table_cell_ref="t1_r0_c3",
        block_type="table_cell",
        src_bbox=[200.0, 50.0, 226.0, 76.0],
        layout_bbox=[200.0, 50.0, 226.0, 76.0],
        src_text="成绩",
        dst_text="Grade",
        style=BlockStyle(font_family="sans", font_size=9.5),
    )
    b_comp = BlockIR(
        id="c2",
        table_cell_ref="t1_r1_c1",
        block_type="table_cell",
        src_bbox=[140.0, 80.0, 182.0, 96.0],
        layout_bbox=[140.0, 80.0, 182.0, 96.0],
        src_text="公共必修",
        dst_text="GenCompCrse",
        style=BlockStyle(font_family="sans", font_size=9.5),
    )
    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[b_grade, b_comp],
    )
    typeset_page(page)
    assert b_grade.typeset_result is not None
    assert len(b_grade.typeset_result.lines) == 1
    assert b_grade.typeset_result.lines[0] == "Grade"

    import pikepdf

    pdf = pikepdf.new()
    spec = resolve_font("sans", False, False, "Grade GenCompCrse")
    h = subset_and_embed_font(pdf, spec, ["Grade GenCompCrse"], resource_name="/FidelF0")
    ov = _build_page_overlay_bytes(page, {(spec.path, spec.font_number): h}).decode("ascii")
    assert " Tz " in ov


def test_prescan_glossary_drops_english_definitions_for_cjk_target() -> None:
    """Extracted glossary entries that are English definitions must be dropped for CJK targets."""
    from fidelpdf.passes.pass6_translator import _sanitize_extracted_glossary

    raw = {
        "Spent alkaline batteries": "Used alkaline batteries that have been discharged and are no longer functional.",
        "Fenton oxidation": "芬顿氧化",
        "Pt100": "Pt100",
        "COD": "化学需氧量",
    }
    cleaned = _sanitize_extracted_glossary(raw, "zh")
    assert "Spent alkaline batteries" not in cleaned
    assert "Pt100" not in cleaned  # identical verbatim codes don't need glossary enforcement
    assert cleaned == {"Fenton oxidation": "芬顿氧化", "COD": "化学需氧量"}


def test_qa_gate_catches_tofu_glyphs(tmp_path) -> None:
    """Any <0000> (.notdef) glyph emitted by /FidelF* must fail qa_gate."""
    import pikepdf
    from fidelpdf.qa_gate import _count_tofu_glyphs_per_page

    bad_pdf = tmp_path / "tofu.pdf"
    pdf = pikepdf.new()
    pg = pdf.add_blank_page(page_size=(595.0, 842.0))
    pg.Contents = pdf.make_stream(b"BT /FidelF0 1 Tf 10 0 0 10 50 700 Tm [<0000> <0000> <0041>] TJ ET\n")
    pdf.save(bad_pdf)

    counts = _count_tofu_glyphs_per_page(bad_pdf, [0])
    assert counts[0] == 2


def test_pass4_over_masking_circuit_breaker() -> None:
    """If >=4 {{KEEP_n}} tokens swallow an entire English sentence, circuit breaker restores raw text."""
    sentence = "ISO 9001 ISO 14001 ISO 45001 ISO 50001"
    # Use a sentence with >=3 ordinary English words and >=4 cert/model hits leaving <=2 alpha chars
    text = "CE FCC RoHS UL COMPLIANCE REQUIRED"
    blk = BlockIR(
        id="b_breaker",
        src_bbox=[10.0, 10.0, 300.0, 24.0],
        layout_bbox=[10.0, 10.0, 300.0, 24.0],
        raw_src_text=text,
        src_text=text,
    )
    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[blk],
    )
    # Without circuit breaker, CE/FCC/RoHS/UL are masked; remaining COMPLIANCE REQUIRED has >2 alpha chars so it's kept.
    apply_pass4_guard(page, [])
    assert "{{KEEP_0}}" in blk.src_text

    # Now test a sentence where >=4 rules swallow all words leaving <=2 alpha chars:
    over = "ISO 9001 ISO 14001 ISO 45001 ISO 50001"
    blk2 = BlockIR(
        id="b_breaker2",
        src_bbox=[10.0, 30.0, 300.0, 44.0],
        layout_bbox=[10.0, 30.0, 300.0, 44.0],
        raw_src_text=over,
        src_text=over,
    )
    page2 = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[blk2],
    )
    apply_pass4_guard(page2, [])
    assert blk2.src_text == over
    assert blk2.protected_tokens == {}


def test_sanitize_extracted_glossary_drops_cjk_for_non_cjk_target() -> None:
    """When translating zh -> en, CJK values in the extracted glossary must be dropped."""
    from fidelpdf.passes.pass6_translator import _sanitize_extracted_glossary

    raw = {
        "课程性质": "课程类型",
        "学分": "课程学分",
        "成绩": "课程成绩",
        "化妆品经营与管理": "Cosmetics Business and Management",
        "Pt100": "Pt100",
    }
    cleaned = _sanitize_extracted_glossary(raw, "en")
    assert cleaned == {"化妆品经营与管理": "Cosmetics Business and Management"}
