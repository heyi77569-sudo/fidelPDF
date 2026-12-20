"""Unit tests for FIX-028: extended QA fidelity detectors and 0-token golden gate comparison."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from fidelpdf.ir.schema import BlockIR, CharMap, PageIR, PagePreflight
from fidelpdf.passes.pass3_layout import rebuild_page_blocks
from fidelpdf.pipeline import _next_block_idx
from fidelpdf.qa_gate import (
    _count_duplicate_block_ids,
    _count_ghost_underscore_blocks,
    _count_inverted_layout_boxes,
    _count_locked_translatable_blocks,
    _count_wrong_script_blocks,
    _evaluate_ocr_pixel_fidelity,
)
from scripts.golden_gate import _compare_golden_baseline


def _mk_page(blocks: list[BlockIR], route: str = "native_vector") -> PageIR:
    return PageIR(
        page_index=0,
        width=600.0,
        height=400.0,
        media_box=[0.0, 0.0, 600.0, 400.0],
        crop_box=[0.0, 0.0, 600.0, 400.0],
        preflight=PagePreflight(
            page_type="scan_or_image" if route == "ocr_inpainted" else "native",
            route_channel=route,
        ),
        blocks=blocks,
    )


def _mk_blk(
    bid: str,
    src: str,
    dst: str,
    layout_bbox: list[float] | None = None,
    layer: str = "vector_text",
) -> BlockIR:
    lb = layout_bbox or [20.0, 20.0, 120.0, 40.0]
    return BlockIR(
        id=bid,
        source_layer=layer,
        src_bbox=[20.0, 20.0, 120.0, 40.0],
        layout_bbox=lb,
        raw_src_text=src,
        src_text=src,
        dst_text=dst,
    )


def test_qa_gate_inverted_wrong_script_and_ghost_underscore() -> None:
    p_en = _mk_page(
        [
            _mk_blk("b1", "OK", "Valid English", [10.0, 50.0, 100.0, 40.0]),
            _mk_blk("b2", "CEMENTED", "硬质合金"),
            _mk_blk("b3", "Foo", "[en] Foo"),
            _mk_blk("b4", "______ CRI", "______ CRI", layer="ocr_outlined"),
        ]
    )
    assert _count_inverted_layout_boxes(p_en) == 1
    assert _count_wrong_script_blocks(p_en, "en") == 1
    assert _count_ghost_underscore_blocks(p_en) == 1

    p_zh = _mk_page([_mk_blk("b5", "キティ", "キティ包"), _mk_blk("b6", "Bag", "包包")])
    assert _count_wrong_script_blocks(p_zh, "zh") == 1
    assert _count_wrong_script_blocks(p_zh, "ja") == 0


def test_evaluate_ocr_pixel_fidelity_rules_and_luma_drift(tmp_path: Path) -> None:
    src_img = Image.new("RGB", (600, 400), (240, 236, 228))
    dr = ImageDraw.Draw(src_img)
    for y in (80, 180, 280):
        dr.line([(40, y), (560, y)], fill=(150, 150, 150), width=1)
    for x in (40, 300, 560):
        dr.line([(x, 80), (x, 280)], fill=(150, 150, 150), width=1)

    cln_good = src_img.copy()
    cln_bad = Image.new("RGB", (600, 400), (255, 255, 255))  # rules wiped + luma bleached

    src_pdf = tmp_path / "src.pdf"
    good_pdf = tmp_path / "good.pdf"
    bad_pdf = tmp_path / "bad.pdf"
    src_img.save(src_pdf, "PDF", resolution=72.0)
    cln_good.save(good_pdf, "PDF", resolution=72.0)
    cln_bad.save(bad_pdf, "PDF", resolution=72.0)

    page = _mk_page([_mk_blk("t1", "Model", "型号", layer="ocr_image")], route="ocr_inpainted")
    page.blocks[0].src_bbox = [120.0, 65.0, 260.0, 95.0]
    page.blocks[0].layout_bbox = [120.0, 65.0, 260.0, 95.0]
    er_good, ld_good = _evaluate_ocr_pixel_fidelity(src_pdf, good_pdf, [page], scale=1.5)[0]
    er_bad, ld_bad = _evaluate_ocr_pixel_fidelity(src_pdf, bad_pdf, [page], scale=1.5)[0]
    assert er_good == 0.0 and ld_good < 1.0
    assert er_bad > 0.50 and ld_bad > 10.0


def test_compare_golden_baseline_redlines_and_ratchet() -> None:
    base = {
        "a.pdf": {
            "net_collisions": 1, "net_oob": 0, "layout_overlaps": 0, "inverted_boxes": 0,
            "overflow": 2, "ghost": 0, "ink_stalled": 0, "tofu": 0, "wrong_script": 0,
            "ghost_underscores": 0, "erased_rule_ratio": 0.0, "scan_luma_drift": 1.0,
        }
    }
    assert _compare_golden_baseline(base, base, mode="tm") == []

    better = {"a.pdf": {**base["a.pdf"], "net_collisions": 0, "overflow": 1}}
    assert _compare_golden_baseline(better, base, mode="tm") == []

    worse = {
        "a.pdf": {
            **base["a.pdf"],
            "layout_overlaps": 1,
            "inverted_boxes": 1,
            "wrong_script": 2,
            "erased_rule_ratio": 0.20,
            "scan_luma_drift": 9.5,
        }
    }
    fails = _compare_golden_baseline(worse, base, mode="tm")
    assert any("框重叠" in f for f in fails)
    assert any("反转框" in f for f in fails)
    assert any("目标语混字" in f for f in fails)
    assert any("表格线擦断率" in f for f in fails)
    assert any("扫描页亮度漂移" in f for f in fails)


def test_count_locked_translatable_blocks_flags_ocr_callouts_only() -> None:
    b_cjk = _mk_blk("c1", "工厂全貌", "", layer="ocr_image")
    b_cjk.locked = True
    b_cjk.block_type = "caption"
    b_lat = _mk_blk("l1", "Precision Manufacturing", "", layer="ocr_image")
    b_lat.locked = True
    b_lat.block_type = "caption"
    b_hdr = _mk_blk("h1", "工厂页眉", "", layer="ocr_image")
    b_hdr.locked = True
    b_hdr.block_type = "header"
    b_num = _mk_blk("n1", "03", "", layer="ocr_image")
    b_num.locked = True
    b_num.block_type = "caption"
    b_math = _mk_blk("m1", "Alpha Beta", "", layer="ocr_image")
    b_math.locked = True
    b_math.block_type = "display_math"
    b_open = _mk_blk("o1", "烧结炉", "Horno", layer="ocr_image")
    b_open.locked = False

    ocr_page = _mk_page([b_cjk, b_lat, b_hdr, b_num, b_math, b_open], route="ocr_inpainted")
    assert _count_locked_translatable_blocks(ocr_page) == 2

    vec_page = _mk_page([b_cjk, b_lat], route="native_vector")
    assert _count_locked_translatable_blocks(vec_page) == 0


def test_compare_golden_baseline_flags_locked_translatable_regression() -> None:
    base = {
        "m.pdf": {
            "net_collisions": 0, "net_oob": 0, "layout_overlaps": 0, "inverted_boxes": 0,
            "overflow": 0, "ghost": 0, "ink_stalled": 0, "tofu": 0, "wrong_script": 0,
            "ghost_underscores": 0, "locked_translatable": 0, "erased_rule_ratio": 0.0, "scan_luma_drift": 0.0,
        }
    }
    worse = {"m.pdf": {**base["m.pdf"], "locked_translatable": 3}}
    fails = _compare_golden_baseline(worse, base, mode="tm")
    assert any("误锁可译块" in f for f in fails)


def test_duplicate_block_ids_detector_and_redline() -> None:
    page_ok = _mk_page([_mk_blk("p0_b1", "A", "甲"), _mk_blk("p0_b2", "B", "乙")])
    page_dup = _mk_page([_mk_blk("p0_b1", "A", "甲"), _mk_blk("p0_b2", "B", "乙"), _mk_blk("p0_b1", "C", "丙")])
    assert _count_duplicate_block_ids(page_ok) == 0
    assert _count_duplicate_block_ids(page_dup) == 1

    base = {
        "d.pdf": {
            "net_collisions": 0, "net_oob": 0, "layout_overlaps": 0, "inverted_boxes": 0,
            "overflow": 0, "ghost": 0, "ink_stalled": 0, "tofu": 0, "wrong_script": 0,
            "ghost_underscores": 0, "locked_translatable": 0, "duplicate_block_ids": 0,
            "erased_rule_ratio": 0.0, "scan_luma_drift": 0.0,
        }
    }
    worse = {"d.pdf": {**base["d.pdf"], "duplicate_block_ids": 1}}
    fails = _compare_golden_baseline(worse, base, mode="tm")
    assert any("[REDLINE] 重复块ID" in f for f in fails)


def _mk_charmap(ch: str, x0: float, y0: float, x1: float, y1: float, op_idx: int, is_vertical: bool = False) -> CharMap:
    return CharMap(
        char=ch,
        src_bbox=(x0, y0, x1, y1),
        stream_id="s0",
        op_index=op_idx,
        elem_index=0,
        code=ord(ch),
        advance_pt=max(x1 - x0, 4.0),
        font_size=10.0,
        is_vertical=is_vertical,
    )


def test_rebuild_page_blocks_renumbers_after_dedup_and_vertical() -> None:
    chars: list[CharMap] = []
    # Two identical overlapping text runs (merged by _merge_duplicate_blocks) + a trailing block
    for op_base, text, y0 in ((0, "Duplicate", 40.0), (1, "Duplicate", 40.0), (2, "NotAvailable", 100.0)):
        for i, ch in enumerate(text):
            chars.append(_mk_charmap(ch, 50.0 + i * 6.0, y0, 56.0 + i * 6.0, y0 + 10.0, op_base * 100 + i))
    # Vertical margin chars appended after dedup
    for i, ch in enumerate("VERT"):
        chars.append(_mk_charmap(ch, 20.0, 200.0 + i * 8.0, 28.0, 208.0 + i * 8.0, 500 + i, is_vertical=True))

    _grids, blocks = rebuild_page_blocks(3, chars, [], page_size=(600.0, 800.0))
    ids = [b.id for b in blocks]
    assert len(ids) == len(set(ids))
    assert ids == [f"p3_b{i + 1}" for i in range(len(blocks))]
    assert [b.reading_order for b in blocks] == list(range(1, len(blocks) + 1))


def test_next_block_idx_handles_gapped_ids() -> None:
    assert _next_block_idx([]) == 1
    assert _next_block_idx([_mk_blk("p3_b1", "A", ""), _mk_blk("p3_b116", "B", "")]) == 117
