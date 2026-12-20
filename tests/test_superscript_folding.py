"""Regression tests for FIX-019: per-cluster superscript folding, reading-order guard, and sup preview."""

from __future__ import annotations

from pathlib import Path

from fidelpdf.ir.schema import BlockIR, BlockStyle, CharMap, PageIR, PagePreflight
from fidelpdf.passes.pass3_layout import _merge_superscript_bands
from fidelpdf.passes.pass4_guard import apply_pass4_guard


def _ch(ch: str, x0: float, by: float, fs: float, w: float = 4.5, op: int = 1) -> CharMap:
    return CharMap(
        char=ch,
        src_bbox=[x0, by - fs * 0.8, x0 + w, by + fs * 0.15],
        baseline_y=by,
        font_size=fs,
        font_name="TestFont",
        op_index=op,
        elem_index=0,
        code=ord(ch) if len(ch) == 1 else 32,
        advance_pt=w,
        stream_id="main",
    )


def _str_chars(text: str, x0: float, by: float, fs: float, step: float = 4.5) -> list[CharMap]:
    return [_ch(c, x0 + i * step, by, fs, w=step * 0.9) for i, c in enumerate(text)]


def test_merge_superscript_bands_folds_multi_cluster_author_row() -> None:
    # Wide parent author row (fs=9.0, by=196.3) + 3 distant superscript clusters on one y-band (fs=6.3, by=193.6).
    main = _str_chars("Jia-Nan Cheng,", 53.0, 196.3, 9.0) + _str_chars("Zheng Jin,", 140.0, 196.3, 9.0) + _str_chars("Chunxia Su,", 210.0, 196.3, 9.0)
    sups = _str_chars("1,2,23", 117.0, 193.6, 6.3, step=3.0) + _str_chars("3,4,23", 185.0, 193.6, 6.3, step=3.0) + _str_chars("5,23", 260.0, 193.6, 6.3, step=3.0)
    ybands = [(193.6, sups), (196.3, main)]
    merged = _merge_superscript_bands(ybands)
    assert len(merged) == 1, f"Expected all superscript clusters folded into parent row, got {len(merged)} bands"
    assert len(merged[0][1]) == len(main) + len(sups)


def test_merge_superscript_bands_folds_genotype_row() -> None:
    main = _str_chars("by Ctsk or Spp1 mice.", 60.0, 283.1, 8.5)
    sups = _str_chars("Spp1", 89.3, 279.3, 6.0, step=3.2) + _str_chars("f/f", 136.0, 279.3, 6.0, step=3.0)
    merged = _merge_superscript_bands([(279.3, sups), (283.1, main)])
    assert len(merged) == 1
    assert len(merged[0][1]) == len(main) + len(sups)


def test_pass4_guard_protects_zipcodes_and_sorts_stream_order_chars() -> None:
    # Build stream-order (unsorted) chars mimicking Cancer Cell P2 affiliation block:
    # superscript "16" & "17" appear BEFORE main lines in the PDF content stream.
    line1 = "16Institute Chongqing 400016, China"
    line2 = "17Hospital Fuzhou 350017, China"
    chars = (
        _str_chars("16", 53.0, 253.7, 5.7, step=3.0)
        + _str_chars("17", 53.0, 263.7, 5.7, step=3.0)
        + _str_chars("Institute Chongqing 400016, China", 60.0, 256.1, 8.0, step=4.5)
        + _str_chars("Hospital Fuzhou 350017, China", 60.0, 266.1, 8.0, step=4.5)
    )
    raw = f"{line1} {line2}"
    blk = BlockIR(
        id="p1_b51",
        block_type="paragraph",
        src_bbox=[50.0, 248.0, 260.0, 272.0],
        layout_bbox=[50.0, 248.0, 260.0, 272.0],
        raw_src_text=raw,
        src_text=raw,
        style=BlockStyle(font_size=8.0),
    )
    page = PageIR(
        page_index=1, width=595.0, height=792.0,
        media_box=[0, 0, 595, 792], crop_box=[0, 0, 595, 792],
        preflight=PagePreflight(route_channel="native_vector"), blocks=[blk],
    )
    apply_pass4_guard(page, chars)
    # Postcodes 400016 and 350017 must stay intact — only leading superscript "16"/"17" are masked.
    assert "400016" in blk.src_text
    assert "350017" in blk.src_text
    sup_vals = sorted(pt.text for pt in blk.protected_tokens.values() if pt.kind == "superscript")
    assert sup_vals == ["16", "17"], f"Unexpected superscripts: {sup_vals}"


def test_pass4_guard_masks_citation_after_pct_and_skips_numeric_block() -> None:
    raw = "(frequency >=0.5%47), showing"
    chars = (
        _str_chars("(frequency >=0.5%", 60.0, 436.5, 8.5, step=4.2)
        + _str_chars("47", 132.0, 432.7, 6.0, step=3.2)
        + _str_chars("), showing", 139.0, 436.5, 8.5, step=4.2)
    )
    blk = BlockIR(
        id="p10_b7", block_type="paragraph",
        src_bbox=[58.0, 428.0, 200.0, 442.0], layout_bbox=[58.0, 428.0, 200.0, 442.0],
        raw_src_text=raw, src_text=raw, style=BlockStyle(font_size=8.5),
    )
    num_blk = BlockIR(
        id="p1_b23", block_type="paragraph",
        src_bbox=[480.0, 198.0, 510.0, 206.0], layout_bbox=[480.0, 198.0, 510.0, 206.0],
        raw_src_text="1,2,10", src_text="1,2,10", style=BlockStyle(font_size=6.35),
    )
    num_chars = _str_chars("1,2,", 484.0, 203.6, 6.3, step=3.0) + _str_chars("10", 497.0, 201.5, 5.0, step=2.8)
    page = PageIR(
        page_index=10, width=595.0, height=792.0,
        media_box=[0, 0, 595, 792], crop_box=[0, 0, 595, 792],
        preflight=PagePreflight(route_channel="native_vector"), blocks=[blk, num_blk],
    )
    apply_pass4_guard(page, chars + num_chars)
    sup_vals = [pt.text for pt in blk.protected_tokens.values() if pt.kind == "superscript"]
    assert "47" in sup_vals
    assert num_blk.protected_tokens == {} and num_blk.src_text == "1,2,10"


def test_index_html_renders_superscript_tokens_as_sup() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert 'ptok.kind === "superscript"' in html
    assert 'document.createElement("sup")' in html
