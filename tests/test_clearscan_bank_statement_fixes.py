from __future__ import annotations

import pytest

from fidelpdf.ir.schema import BlockIR, BlockStyle, CharMap, PageIR, PagePreflight
from fidelpdf.passes.pass2_parser import _classify_font_family
from fidelpdf.passes.pass3_layout import _TextLine, _build_lines_from_chars, _emit_borderless_table_blocks
from fidelpdf.passes.pass4_guard import apply_pass4_guard
from fidelpdf.passes.pass7_typesetter import typeset_page


def _mk_char(
    ch: str,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    fs: float = 8.3,
    font_name: str = "Fd446532-Identity-H",
    font_family: str = "sans",
) -> CharMap:
    return CharMap(
        char=ch,
        src_bbox=(x0, y0, x1, y1),
        stream_id="main",
        op_index=1,
        elem_index=0,
        code_index=0,
        bytes_per_char=2,
        code=ord(ch) if len(ch) == 1 else 65,
        advance_pt=max(x1 - x0, 1.0),
        width_raw=500.0,
        em_scale=1000.0,
        font_key="/C0_0",
        font_name=font_name,
        font_size=fs,
        font_family=font_family,  # type: ignore[arg-type]
        is_bold=False,
        is_italic=False,
        tr=0,
        fill_rgb=(0, 0, 0),
        baseline_y=y1 - 1.0,
    )


def test_clearscan_synth_font_defaults_to_sans() -> None:
    fam, _, _ = _classify_font_family("Fd446532-Identity-H", flags=6)
    assert fam == "sans"
    fam_sub, _, _ = _classify_font_family("ABCDEF+Fd291503", flags=6)
    assert fam_sub == "sans"
    fam_real_serif, _, _ = _classify_font_family("TimesNewRomanPSMT", flags=6)
    assert fam_real_serif == "serif"


def test_build_lines_clamps_clearscan_inflated_font_size() -> None:
    text = "One of our bankers"
    chars = [_mk_char(ch, 50.0 + i * 5.0, 542.5, 54.5 + i * 5.0, 551.4, fs=19.4) for i, ch in enumerate(text)]
    lines = _build_lines_from_chars(chars)
    assert len(lines) == 1
    assert 7.5 <= lines[0].font_size <= 9.2


def test_borderless_table_does_not_merge_amount_header_or_numeric_rows() -> None:
    def _ln(txt: str, y0: float, y1: float) -> _TextLine:
        return _TextLine(
            chars=[],
            text=txt,
            bbox=(500.0, y0, 533.0, y1),
            baseline_y=y1 - 1.0,
            font_size=8.0,
            font_name="Fd167180",
            font_family="sans",
            is_bold=False,
            is_italic=False,
            fill_rgb=(0, 0, 0),
            fill_cmyk=None,
        )

    slines = [
        _ln("AMOUNT", 629.0, 634.5),
        _ln("$150.00", 639.5, 646.8),
        _ln("-3,936.92", 650.0, 657.3),
        _ln("- 12.00", 660.0, 667.3),
    ]
    blocks: list[BlockIR] = []
    _emit_borderless_table_blocks(0, slines, (498.0, 625.0, 536.0, 675.0), 8.0, blocks)
    texts = [b.raw_src_text.strip() for b in blocks]
    assert texts == ["AMOUNT", "$150.00", "-3,936.92", "- 12.00"]


def test_pass4_locks_currency_barcode_and_clearscan_top_logo() -> None:
    logo_chars = [_mk_char(ch, 60.0 + i * 12.0, 30.0, 71.0 + i * 12.0, 46.0, fs=17.8) for i, ch in enumerate("CHASEO")]
    b_logo = BlockIR(
        id="p0_b1",
        block_type="title",
        src_bbox=[60.0, 30.0, 146.0, 46.0],
        layout_bbox=[60.0, 30.0, 146.0, 46.0],
        raw_src_text="CHASEO",
        src_text="CHASEO",
        style=BlockStyle(original_font_name="Fd446532-Identity-H", font_family="sans", font_size=17.8),
    )
    b_bar = BlockIR(
        id="p0_b2",
        block_type="title",
        src_bbox=[56.0, 112.0, 253.0, 121.0],
        layout_bbox=[56.0, 112.0, 253.0, 121.0],
        raw_src_text="1...1 111 ... 11••••••111.1",
        src_text="1...1 111 ... 11••••••111.1",
        style=BlockStyle(font_family="sans", font_size=10.8),
    )
    b_amt = BlockIR(
        id="p0_b3",
        block_type="table_cell",
        src_bbox=[500.0, 320.0, 535.0, 328.0],
        layout_bbox=[500.0, 320.0, 535.0, 328.0],
        raw_src_text="-$18.00",
        src_text="-$18.00",
        style=BlockStyle(font_family="sans", font_size=8.3),
    )
    page = PageIR(
        page_index=0,
        width=613.0,
        height=793.0,
        media_box=[0.0, 0.0, 613.0, 793.0],
        crop_box=[0.0, 0.0, 613.0, 793.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[b_logo, b_bar, b_amt],
    )
    apply_pass4_guard(page, logo_chars)
    assert b_logo.locked is True
    assert b_bar.locked is True
    assert b_amt.locked is True


def test_borderless_table_cell_uses_condensed_and_tz_without_overflow() -> None:
    b_atm = BlockIR(
        id="p1_b1",
        block_type="table_cell",
        table_cell_ref=None,
        src_bbox=[83.3, 639.5, 158.6, 648.1],
        layout_bbox=[83.3, 639.5, 168.0, 648.1],
        raw_src_text="ATM Cash Deposit",
        src_text="ATM Cash Deposit",
        dst_text="Depósito en efectivo en cajero automático",
        style=BlockStyle(font_family="sans", font_size=8.35, line_height=1.2),
    )
    b_right = BlockIR(
        id="p1_b2",
        block_type="table_cell",
        table_cell_ref=None,
        src_bbox=[179.0, 639.5, 347.8, 646.4],
        layout_bbox=[179.0, 639.5, 497.7, 646.4],
        raw_src_text="01/23 69 5th Ave",
        src_text="01/23 69 5th Ave",
        dst_text="01/23 69 5 Avenida",
        style=BlockStyle(font_family="sans", font_size=8.35, line_height=1.2),
    )
    page = PageIR(
        page_index=1,
        width=613.0,
        height=793.0,
        media_box=[0.0, 0.0, 613.0, 793.0],
        crop_box=[0.0, 0.0, 613.0, 793.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[b_atm, b_right],
    )
    typeset_page(page)
    assert b_atm.typeset_result is not None
    assert len(b_atm.typeset_result.lines) == 1
    assert "WARN_OVERFLOW" not in b_atm.warnings
