"""私有区（PUA）码位规范化：Symbol/Wingdings 项目符号不能渲染成豆腐块。

真实语料 `spirit_island_rules_reference_v1_2_en.pdf` 用 Symbol 字体画项目符号，
抽取出的码位是 `U+F0B7`（Symbol 编码 0xB7）。它不是字符：Arial / STHeiti / Arial
Unicode 全都没有这个字形，overlay 于是画出豆腐块，在 3 页上各自压住正文。
"""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from fidelpdf.pua import normalize_pua  # noqa: E402


def test_symbol_bullet_becomes_real_bullet() -> None:
    assert normalize_pua("\uf0b7 Shuffle the Fear Cards") == "\u2022 Shuffle the Fear Cards"


def test_symbol_math_codes_map_to_unicode() -> None:
    # γ (0x67) / − (0x2D) / ± (0xB1)
    assert normalize_pua("\uf067") == "\u03b3"
    assert normalize_pua("\uf02d") == "\u2212"
    assert normalize_pua("\uf0b1") == "\u00b1"


def test_non_decodable_pua_falls_back_to_bullet() -> None:
    # F8xx 是应用私有区，没有标准含义；宁可给一个项目符号也不要豆腐块
    assert normalize_pua("\uf8a0") == "\u2022"


def test_plain_text_is_untouched() -> None:
    for s in ("plain text", "中文段落", "", "äöü ©®™"):
        assert normalize_pua(s) is s or normalize_pua(s) == s


def test_pua_is_normalized_at_block_extraction() -> None:
    """block 文本装配点必须净化，否则 IR 里留下豆腐块码位。"""
    from fidelpdf.passes.pass3_layout import _join_lines_text, _TextLine

    line = _TextLine(
        chars=[],
        text="\uf0b7 bullet item",
        bbox=(10.0, 10.0, 100.0, 20.0),
        baseline_y=18.0,
        font_size=7.0,
        font_name="Symbol",
        font_family="sans",
        is_bold=False,
        is_italic=False,
        fill_rgb=(0, 0, 0),
        fill_cmyk=None,
    )
    assert _join_lines_text([line]) == "\u2022 bullet item"
