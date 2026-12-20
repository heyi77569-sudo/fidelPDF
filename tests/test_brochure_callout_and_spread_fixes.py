"""Tests for FIX-035~036: OCR brochure callout unlocking, image-stealing guard, and spread spine cap."""

from __future__ import annotations

from types import SimpleNamespace

from fidelpdf.ir.schema import BlockIR, BlockStyle, PageIR, PagePreflight
from fidelpdf.passes.pass3_layout import _TextLine, cluster_lines_into_blocks
from fidelpdf.passes.pass3_vision_fusion import partition_lines_with_vision
from fidelpdf.passes.pass7_typesetter import _horizontal_clearance


def _mk_line(text: str, x0: float, y0: float, x1: float, y1: float, fs: float = 10.0) -> _TextLine:
    return _TextLine(
        chars=[],
        text=text,
        bbox=(x0, y0, x1, y1),
        baseline_y=y1 - 1.0,
        font_size=fs,
        font_name="Arial",
        font_family="sans",
        is_bold=False,
        is_italic=False,
        fill_rgb=(0, 0, 0),
        fill_cmyk=None,
    )


def test_ocr_page_does_not_lock_figure_callouts_inside_image_regions() -> None:
    lines = [
        _mk_line("工厂全貌", 140.0, 60.0, 260.0, 88.0, fs=20.0),
        _mk_line("注射机（26X）", 650.0, 206.0, 723.0, 220.0, fs=10.0),
        _mk_line("表扣", 700.0, 520.0, 730.0, 534.0, fs=10.0),
        _mk_line("MIC底座", 810.0, 640.0, 860.0, 654.0, fs=10.0),
    ]
    vrs = [
        SimpleNamespace(label="image", score=0.93, bbox=(8.0, 15.0, 596.0, 355.0)),
        SimpleNamespace(label="image", score=0.85, bbox=(637.0, 95.0, 821.0, 225.0)),
        SimpleNamespace(label="image", score=0.80, bbox=(660.0, 495.0, 1138.0, 768.0)),
    ]
    blocks = cluster_lines_into_blocks(
        lines, page_index=1, page_w=1191.0, page_h=842.0, visual_regions=vrs, source_layer="ocr_image"
    )
    assert len(blocks) == 4
    assert all(not b.locked for b in blocks)
    texts = {b.src_text for b in blocks}
    assert {"工厂全貌", "注射机（26X）", "表扣", "MIC底座"} == texts


def test_overlapping_image_does_not_steal_lines_from_smaller_text_region() -> None:
    lines = [
        _mk_line("目标材质原料粉末和粘结剂充分混合均匀的喂料，在注射机料筒加热后，粘", 55.0, 193.0, 322.0, 205.0, fs=8.0),
        _mk_line("结剂熔融产生流动性，在螺杆射压作用下，粘结带着原料粉末注入模具型腔", 54.0, 210.0, 314.0, 221.0, fs=8.0),
        _mk_line("从而使产品成型。粘结剂作为流动载体，成型完成后经过脱脂、烧结被去除", 54.0, 226.0, 322.0, 238.0, fs=8.0),
        _mk_line("即得到最终目标材质的产品。", 54.0, 243.0, 181.0, 255.0, fs=8.0),
    ]
    vrs = [
        SimpleNamespace(label="text", score=0.75, bbox=(52.7, 192.6, 324.6, 255.3)),
        SimpleNamespace(label="image", score=0.72, bbox=(52.7, 198.6, 545.3, 755.9)),
    ]
    locked, sem, unassigned = partition_lines_with_vision(
        lines, vrs, page_w=1191.0, page_h=842.0, median_fs=8.0, lock_figure_text=True
    )
    assert locked == []
    assert unassigned == []
    assert len(sem) == 1
    assert sem[0][0].label == "text"
    assert len(sem[0][1]) == 4


def test_horizontal_clearance_respects_two_page_spread_spine_and_caps_wide_prose() -> None:
    wide_para = BlockIR(
        id="p2_b6",
        src_bbox=[55.0, 193.0, 322.0, 205.0],
        layout_bbox=[55.0, 193.0, 322.0, 205.0],
        block_type="paragraph",
        src_text="A",
        style=BlockStyle(font_size=7.0, align="left"),
    )
    near_fold = BlockIR(
        id="p2_b62",
        src_bbox=[418.0, 488.0, 525.0, 500.0],
        layout_bbox=[418.0, 488.0, 525.0, 500.0],
        block_type="caption",
        src_text="B",
        style=BlockStyle(font_size=9.0, align="left"),
    )
    right_page_blk = BlockIR(
        id="p2_b99",
        src_bbox=[930.0, 168.0, 1135.0, 286.0],
        layout_bbox=[930.0, 168.0, 1135.0, 286.0],
        block_type="paragraph",
        src_text="C",
        style=BlockStyle(font_size=7.0, align="left"),
    )
    page = PageIR(
        page_index=2,
        width=1190.55,
        height=841.89,
        media_box=[0.0, 0.0, 1190.55, 841.89],
        crop_box=[0.0, 0.0, 1190.55, 841.89],
        preflight=PagePreflight(page_type="scan_or_image", route_channel="ocr_inpainted"),
        blocks=[wide_para, near_fold, right_page_blk],
    )
    w_avail = _horizontal_clearance(page, wide_para)
    assert wide_para.layout_bbox[0] + w_avail <= 595.28 - 11.5
    assert w_avail <= 267.0 * 1.30

    f_avail = _horizontal_clearance(page, near_fold)
    assert near_fold.layout_bbox[0] + f_avail <= 595.28 - 11.5
