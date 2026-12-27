"""Regression tests for FIX-069, FIX-070, FIX-071 (SEO vertical scenarios)."""

from __future__ import annotations

import decimal
import pikepdf
import pytest

from fidelpdf.ir.schema import TJSliceItem
from fidelpdf.passes.pass2_parser import StreamGlyph, _PdfiumChar, _align_chars
from fidelpdf.passes.pass5_clean_base import _apply_deletions_to_stream, _split_string_element
from fidelpdf.passes.pass6_translator import _looks_translatable
from fidelpdf.vision.ocr_inpaint import _is_handwritten_signature_line


def test_pass5_tj_split_compensates_tw_word_space_and_tc() -> None:
    # Mimics Austrian Laborbefund P1: Tf=1, Tc=0.0036, Tw=21.288, erasing leading space before "+ "
    items = [
        TJSliceItem(elem_index=0, code_index=0, bytes_per_char=1, code=32, width_raw=278.0, em_scale=1000.0),
    ]
    parts = _split_string_element(b" + ", items, font_size=1.0, char_space=0.0036, word_space=21.288)
    assert isinstance(parts[0], decimal.Decimal)
    assert abs(float(parts[0]) - (-(278.0 + 3.6 + 21288.0))) < 0.05
    assert bytes(parts[1]) == b"+ "

    # Full stream test with Tw + TJ
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    stream = pdf.make_stream(b"BT /F1 1 Tf 0.0036 Tc 21.288 Tw [( + ) 21298.5 (8.2)] TJ ET")
    page.Contents = stream
    op_dels = {4: [TJSliceItem(elem_index=0, code_index=0, bytes_per_char=1, code=32, width_raw=278.0, em_scale=1000.0)]}
    new_bytes = _apply_deletions_to_stream(stream, op_dels)
    assert new_bytes is not None
    assert b"-21569.6" in new_bytes


def test_looks_translatable_allows_single_cjk_and_exempts_si_units() -> None:
    # Single-character CJK words (e.g. driver's license Sex: 男 / 女) must translate
    for ch in ("男", "女", "是", "否", "高", "低"):
        assert _looks_translatable(ch) is True

    # Single ASCII letters / symbols remain non-translatable
    for s in ("T", "A", "1", "-", "%", ""):
        assert _looks_translatable(s) is False

    # Clinical laboratory SI units must be exempt so de->en / en->zh don't burn retries
    for unit in ("mmol/l", "mg/dl", "g/dl", "U/l", "µg/dl", "ng/ml", "mg/l", "x10E3/uL", "x10E6/uL", "fL", "pg", "mmHg"):
        assert _looks_translatable(unit) is False, f"unit should be non-translatable: {unit}"

    # Normal prose words remain translatable
    assert _looks_translatable("Total protein") is True
    assert _looks_translatable("Gesamteiweiß") is True


def test_low_alpha_watermark_and_tiled_white_wallpaper_skipped() -> None:
    def _pc(ch: str, x: float, y: float, fs: float = 10.0) -> _PdfiumChar:
        return _PdfiumChar(
            char=ch,
            src_bbox=(x, y - fs, x + fs * 0.6, y),
            font_name="Helvetica",
            font_size=fs,
            font_family="sans",
            is_bold=False,
            is_italic=False,
            tr=0,
            fill_rgb=(0, 0, 0),
            baseline_y=y,
        )

    def _sg(ch: str, x: float, y: float, fs: float = 10.0, alpha: float = 1.0, sid: str = "main", rgb=(0, 0, 0)) -> StreamGlyph:
        return StreamGlyph(
            stream_id=sid,
            op_index=1,
            elem_index=0,
            code_index=0,
            bytes_per_char=1,
            code=ord(ch),
            unicode_guess=ch,
            vx=x,
            vy=y,
            advance_pt=fs * 0.6,
            width_raw=600.0,
            em_scale=1000.0,
            font_key="/F1",
            font_name="Helvetica",
            font_size=fs,
            tr=0,
            fill_rgb=rgb,
            fill_cmyk=None,
            fill_alpha=alpha,
        )

    pchars = [_pc("A", 50.0, 100.0, 10.0), _pc("W", 100.0, 300.0, 62.0)]
    sglyphs = [
        _sg("A", 50.0, 100.0, 10.0, alpha=1.0),
        _sg("W", 100.0, 300.0, 62.0, alpha=0.10),
    ]
    aligned = _align_chars(pchars, sglyphs)
    assert [c.char for c in aligned] == ["A"]


def test_handwritten_signature_locks_blue_ink_marginal_initial_and_rule_sig() -> None:
    # Blue-ink marginal initial ("my" at 67pt vs 13pt body) must lock even at high OCR score
    assert _is_handwritten_signature_line("my", 0.94, 67.0, 0.98, 13.0, False, fg_rgb=(73, 109, 146)) is True
    # Normal black printed heading ("SECTION" or "II") must NOT lock
    assert _is_handwritten_signature_line("II", 0.96, 36.0, 0.98, 13.0, False, fg_rgb=(20, 20, 20)) is False
    # Witness signature above a horizontal rule with moderate drop in OCR confidence must lock
    assert _is_handwritten_signature_line("J. Smith", 0.87, 24.0, 0.97, 14.0, True, fg_rgb=(40, 40, 60)) is True
