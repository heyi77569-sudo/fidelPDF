"""Regression tests for FIX-055: OCR seal red-pixel filtering, prose font harmonization, and portrait right clearance."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from fidelpdf.ir.schema import BlockIR, BlockStyle, PageIR, PagePreflight
from fidelpdf.passes.pass3_layout import _detect_centered_titles
from fidelpdf.passes.pass7_typesetter import _horizontal_clearance
from fidelpdf.vision.ocr_inpaint import (
    _estimate_fg_bg_rgb,
    _estimate_ink_height_pt,
    _harmonize_ocr_font_sizes,
)


def test_estimate_fg_and_ink_height_ignore_red_seal_overlapping_black_text() -> None:
    # White paper 100x200 with black text band in rows 36..58 and a tall red seal ring in rows 5..95.
    img = np.full((100, 200, 3), 245, dtype=np.uint8)
    img[36:58, 20:140] = [42, 42, 42]  # Black printed text
    img[5:95, 130:190] = [215, 55, 65]  # Red company seal overlapping right side
    fg, _bg = _estimate_fg_bg_rgb(img, 0, 0, 200, 100)
    # Must sample dark neutral text, NOT red seal!
    assert fg[0] - max(fg[1], fg[2]) < 20
    assert fg[0] < 100
    h_pt = _estimate_ink_height_pt(img, 0, 0, 200, 100, sy=1.0, fallback_h=100.0)
    assert h_pt < 40.0

    # Pure red title (no black text) MUST still sample red.
    pure_red = np.full((60, 160, 3), 250, dtype=np.uint8)
    pure_red[15:40, 20:140] = [205, 30, 35]
    fg_red, _ = _estimate_fg_bg_rgb(pure_red, 0, 0, 160, 60)
    assert fg_red[0] - max(fg_red[1], fg_red[2]) > 100


def test_harmonize_ocr_font_sizes_snaps_tilted_long_prose_but_keeps_short_titles() -> None:
    @dataclass
    class _Ln:
        text: str
        font_size: float

    lines = [
        _Ln("一、总则", 32.0),  # Genuine short heading -> keep 32.0
        _Ln("甲乙双方根据《中华人民共和国民法典》及其他相关法律法规的规定，本着诚实守信原则", 30.0),  # Long prose tilted -> snap to 20.6
        _Ln("1.1 协议范围说明", 20.6),
        _Ln("1.2 运费结算方式", 20.5),
        _Ln("1.3 承运起始地点", 20.7),
        _Ln("1.4 承运任务详细条款说明内容", 27.4),  # Long prose tilted -> snap to 20.6
        _Ln("1.5 承运方式说明", 20.6),
    ]
    _harmonize_ocr_font_sizes(lines)
    assert lines[0].font_size == 32.0
    assert lines[1].font_size == 20.6
    assert lines[5].font_size == 20.6


def test_portrait_single_column_right_clearance_and_key_value_not_centered() -> None:
    short_clause = BlockIR(
        id="p1_b15",
        block_type="paragraph",
        src_bbox=[149.0, 1195.0, 559.0, 1226.0],
        layout_bbox=[149.0, 1195.0, 559.0, 1226.0],
        raw_src_text="5.乙方必须严格保密，禁止商业信息外传。",
        src_text="5.乙方必须严格保密，禁止商业信息外传。",
        style=BlockStyle(font_size=21.5, align="left"),
    )
    wide_ref = BlockIR(
        id="p1_b14",
        block_type="paragraph",
        src_bbox=[147.0, 1149.0, 1320.0, 1190.0],
        layout_bbox=[147.0, 1149.0, 1320.0, 1190.0],
        raw_src_text="4.本合同经甲乙双方签字盖章后生效。",
        src_text="4.本合同经甲乙双方签字盖章后生效。",
        style=BlockStyle(font_size=21.5, align="left"),
    )
    party_b = BlockIR(
        id="p1_b19",
        block_type="paragraph",
        src_bbox=[519.0, 1466.0, 813.0, 1493.0],
        layout_bbox=[519.0, 1466.0, 813.0, 1493.0],
        raw_src_text="乙方：北亚汽车运输服务中心",
        src_text="乙方：北亚汽车运输服务中心",
        style=BlockStyle(font_size=21.5, align="left"),
    )
    page = PageIR(
        page_index=1,
        width=1479.0,
        height=2106.0,
        media_box=[0.0, 0.0, 1479.0, 2106.0],
        crop_box=[0.0, 0.0, 1479.0, 2106.0],
        preflight=PagePreflight(route_channel="ocr_inpainted"),
        blocks=[wide_ref, short_clause, party_b],
    )
    _detect_centered_titles(page.blocks, page.width)
    assert party_b.style.align == "left"
    avail = _horizontal_clearance(page, short_clause)
    assert short_clause.layout_bbox[0] + avail >= 1300.0
