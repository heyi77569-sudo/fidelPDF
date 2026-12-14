"""Q1/Q2/Q3 translation-quality fixes (kinsoku, glossary enforcement, superscripts)."""

from __future__ import annotations

import pytest

from fidelpdf.fonts.resolver import resolve_font
from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    CharMap,
    DocMeta,
    IRDocument,
    PageIR,
    PagePreflight,
    ProtectedToken,
)
from fidelpdf.passes.pass4_guard import apply_pass4_guard
from fidelpdf.passes.pass6_translator import validate_translation_detail
from fidelpdf.passes.pass7_typesetter import (
    _CJK_NO_LINE_END,
    _CJK_NO_LINE_START,
    _wrap_and_measure,
    expand_display_tokens,
    typeset_page,
)


def _block(
    text: str,
    *,
    fs: float = 10.0,
    bbox: tuple[float, float, float, float] = (40.0, 100.0, 360.0, 130.0),
    **kwargs: object,
) -> BlockIR:
    return BlockIR(
        id="b1",
        src_bbox=list(bbox),
        layout_bbox=list(bbox),
        raw_src_text=text,
        src_text=text,
        dst_text=text,
        style=BlockStyle(font_family="sans", font_size=fs, line_height=1.2),
        **kwargs,
    )


# ---------------------------------------------------------------------------
# Q1: CJK kinsoku (no punctuation at line start / opening bracket at line end)
# ---------------------------------------------------------------------------


def test_kinsoku_keeps_punctuation_off_line_starts() -> None:
    text = (
        "这是一个用于测试断行禁则的中文句子，包含逗号、顿号和句号。"
        "还有括号（测试）与引号“内容”，以及省略号……和百分号50%。"
    ) * 2
    blk = _block(text)
    spec = resolve_font("sans", False, False, text)
    lines, tok_lines, _ = _wrap_and_measure(blk, spec, text, 10.0, 0.0, 90.0)
    assert len(lines) >= 3
    for line in lines:
        if line:
            assert line[0] not in _CJK_NO_LINE_START, f"line starts with punctuation: {line!r}"
            assert line[-1] not in _CJK_NO_LINE_END, f"line ends with opening bracket: {line!r}"


def test_kinsoku_leaves_latin_wrapping_unchanged() -> None:
    text = "Hello, world. This is a plain Latin paragraph, with punctuation. " * 3
    blk = _block(text)
    spec = resolve_font("sans", False, False, text)
    lines, _, _ = _wrap_and_measure(blk, spec, text, 10.0, 0.0, 120.0)
    assert all(line == line.strip() for line in lines)
    assert all(line for line in lines)


# ---------------------------------------------------------------------------
# Q2: glossary enforcement
# ---------------------------------------------------------------------------


def test_glossary_term_is_enforced() -> None:
    glossary = {"Device": "装置"}
    ok, _norm, reason = validate_translation_detail(
        "The Device must be grounded.", "设备必须接地。", glossary=glossary
    )
    assert not ok
    assert reason.startswith("missing glossary term")


def test_glossary_term_present_passes() -> None:
    ok, _norm, _reason = validate_translation_detail(
        "The Device must be grounded.", "该装置必须接地。", glossary={"Device": "装置"}
    )
    assert ok


def test_glossary_term_not_in_source_is_ignored() -> None:
    ok, _norm, _reason = validate_translation_detail(
        "The printer is ready.", "打印机已就绪。", glossary={"Device": "装置"}
    )
    assert ok


def test_glossary_matching_is_case_insensitive() -> None:
    ok, _norm, _reason = validate_translation_detail(
        "the DEVICE is ready", "该装置已就绪。", glossary={"device": "装置"}
    )
    assert ok


# ---------------------------------------------------------------------------
# Q3: superscript detection + protected-token round trip
# ---------------------------------------------------------------------------


def _cm(ch: str, x: float, baseline_y: float, fs: float) -> CharMap:
    return CharMap(
        char=ch,
        src_bbox=(x, baseline_y - fs * 0.8, x + fs * 0.6, baseline_y + fs * 0.2),
        stream_id="main",
        op_index=0,
        elem_index=0,
        code=ord(ch),
        advance_pt=fs * 0.5,
        width_raw=500,
        em_scale=1000,
        font_name="Arial",
        font_size=fs,
        baseline_y=baseline_y,
    )


def test_pass4_detects_superscript_run() -> None:
    chars = [
        _cm("H", 40.0, 100.0, 20.0),
        _cm("2", 52.0, 94.0, 12.0),
        _cm("O", 60.0, 100.0, 20.0),
    ]
    blk = _block("H2O", fs=20.0, bbox=(30.0, 80.0, 200.0, 110.0))
    page = PageIR(
        page_index=0,
        width=400.0,
        height=300.0,
        media_box=[0.0, 0.0, 400.0, 300.0],
        crop_box=[0.0, 0.0, 400.0, 300.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[blk],
    )
    apply_pass4_guard(page, chars)

    assert blk.src_text == "H{{KEEP_0}}O"
    tok = blk.protected_tokens["{{KEEP_0}}"]
    assert tok.kind == "superscript"
    assert tok.text == "2"
    assert 0.4 <= tok.size_ratio <= 0.8
    assert tok.rise_ratio >= 0.15


def test_expand_display_tokens_keeps_superscript_atomic() -> None:
    blk = _block("H{{KEEP_0}}O")
    blk.protected_tokens = {
        "{{KEEP_0}}": ProtectedToken(text="2", kind="superscript", size_ratio=0.7, rise_ratio=0.4)
    }
    assert expand_display_tokens(blk, blk.dst_text or "") == [
        ("text", "H"),
        ("superscript", "{{KEEP_0}}"),
        ("text", "O"),
    ]


def test_superscript_measures_narrower_than_body_text() -> None:
    blk = _block("H{{KEEP_0}}O")
    blk.protected_tokens = {
        "{{KEEP_0}}": ProtectedToken(text="2", kind="superscript", size_ratio=0.7, rise_ratio=0.4)
    }
    spec = resolve_font("sans", False, False, "H2O")
    lines, tok_lines, _ = _wrap_and_measure(blk, spec, blk.dst_text or "", 20.0, 0.0, 400.0)
    assert tok_lines[0] == ["H", "{{KEEP_0}}", "O"]
    assert lines[0] == "H{{KEEP_0}}O"
