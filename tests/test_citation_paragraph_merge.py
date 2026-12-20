"""Regression tests for FIX-021: majority RGB line color, inline-citation merging, and 1-line preview."""

from __future__ import annotations

from pathlib import Path

from fidelpdf.ir.schema import CharMap
from fidelpdf.passes.pass3_layout import _build_lines_from_chars, _should_merge_lines, _TextLine


def _mk_char(ch: str, x0: float, by: float, rgb: tuple[int, int, int], fs: float = 9.5, step: float = 4.6) -> CharMap:
    return CharMap(
        char=ch,
        src_bbox=[x0, by - fs * 0.8, x0 + step * 0.9, by + fs * 0.15],
        baseline_y=by,
        font_size=fs,
        font_name="BodyFont",
        font_family="serif",
        op_index=1,
        elem_index=0,
        code=ord(ch) if len(ch) == 1 else 32,
        advance_pt=step,
        fill_rgb=rgb,
        stream_id="main",
    )


def _mk_str(text: str, x0: float, by: float, rgb: tuple[int, int, int], fs: float = 9.5, step: float = 4.6) -> list[CharMap]:
    return [_mk_char(c, x0 + i * step, by, rgb, fs=fs, step=step) for i, c in enumerate(text)]


def test_build_lines_uses_majority_rgb_not_first_citation_char() -> None:
    gray = (109, 111, 113)
    black = (0, 0, 0)
    chars = _mk_str("(Yang et al., 2011).", 306.0, 160.0, gray) + _mk_str(
        " The polymer material prepared with PVA is", 400.0, 160.0, black
    )
    lines = _build_lines_from_chars(chars)
    assert len(lines) == 1
    assert lines[0].fill_rgb == black


def test_should_merge_lines_merges_mixed_citation_line_but_keeps_colored_heading_separate() -> None:
    gray = (109, 111, 113)
    black = (0, 0, 0)
    blue = (0, 152, 209)

    c_prev = _mk_str("SA can serve as an active site for adsorbing metal", 45.0, 100.0, black)
    c_mix = _mk_str("(Saravanakumar et al., 2020; Zhang et al., 2020),", 45.0, 111.5, gray) + _mk_str(
        " drug", 275.0, 111.5, black
    )
    c_head = _mk_str("Methods overview for hydrogel preparation", 45.0, 111.5, blue)

    l_prev = _build_lines_from_chars(c_prev)[0]
    l_mix = _build_lines_from_chars(c_mix)[0]
    l_head = _build_lines_from_chars(c_head)[0]
    assert l_mix.fill_rgb == gray  # majority of this single line is the long citation

    assert _should_merge_lines(l_prev, l_mix, col_width=245.0) is True
    assert _should_merge_lines(l_prev, l_head, col_width=245.0) is False


def test_index_html_flow_paragraph_requires_multiline() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert "function isFlowParagraph(b)" in html
    assert "&& nLines >= 2" in html
