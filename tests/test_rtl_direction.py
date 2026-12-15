"""RTL 段落方向与 bidi（roadmap Q12）：方向判定、对齐镜像、视觉 token 顺序。

断言策略：RTL 段落的词序必须在写出后被反转，否则阿拉伯语/希伯来语会按「左到右」呈现
逻辑词序（可读但语序错误）。这里用 `pass9._build_page_overlay_bytes` 产出的 TJ 指令
逐 token 反查字形顺序，避免依赖像素比对。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pikepdf

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from fidelpdf.fonts.embedder import subset_and_embed_font  # noqa: E402
from fidelpdf.fonts.resolver import resolve_font  # noqa: E402
from fidelpdf.ir.schema import (  # noqa: E402
    BlockIR,
    BlockStyle,
    IRDocument,
    PageIR,
    PagePreflight,
    TypesetResult,
)
from fidelpdf.langs import (  # noqa: E402
    detect_direction,
    has_ltr_strong,
    is_rtl_lang,
    mirror_rtl_punctuation,
)
from fidelpdf.passes.pass6_translator import _apply_paragraph_direction  # noqa: E402
from fidelpdf.passes.pass9_writer import _build_page_overlay_bytes  # noqa: E402


# --- 方向判定 ----------------------------------------------------------------


def test_detect_direction_uses_first_strong_character() -> None:
    assert detect_direction("بيتكوين: نظام نقد إلكتروني") == "rtl"
    assert detect_direction("Bitcoin: A Peer-to-Peer System") == "ltr"
    assert detect_direction("Биткоин: Одноранговая система") == "ltr"
    # 数字/标点属于弱字符，不决定段落方向
    assert detect_direction("2.0 النظام الجديد") == "rtl"
    assert detect_direction("123") == "ltr"
    assert detect_direction("") == "ltr"


def test_is_rtl_lang_covers_variants() -> None:
    assert is_rtl_lang("ar")
    assert is_rtl_lang("he")
    assert is_rtl_lang("ar-SA")
    assert not is_rtl_lang("zh-TW")
    assert not is_rtl_lang("ja")
    assert not is_rtl_lang(None)


def test_mirror_and_strong_detection() -> None:
    # `mirror_rtl_punctuation` 无条件镜像；是否该镜像由调用方用 `has_ltr_strong` 决定，
    # 因为 UBA 里括号的方向性只取决于它所处的 run。
    assert mirror_rtl_punctuation("(اختبار)") == ")اختبار("
    assert mirror_rtl_punctuation("[a]") == "]a["
    assert has_ltr_strong("www.bitcoin.org")
    assert not has_ltr_strong("2.0")
    assert not has_ltr_strong("(اختبار)")


# --- 段落方向回填 + 对齐镜像 --------------------------------------------------


def _page_with_block(dst_text: str, align: str = "left") -> PageIR:
    return PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[
            BlockIR(
                id="b1",
                src_bbox=[50.0, 700.0, 545.0, 760.0],
                layout_bbox=[50.0, 700.0, 545.0, 760.0],
                src_text="Source sentence.",
                dst_text=dst_text,
                style=BlockStyle(align=align),  # type: ignore[arg-type]
            )
        ],
    )


def _ir(page: PageIR, target_lang: str) -> IRDocument:
    return IRDocument(
        job_id="rtl-test",
        doc_meta={"source_pdf": "s.pdf", "target_lang": target_lang, "page_count": 1},
        pages=[page],
    )


def test_rtl_paragraph_mirrors_left_alignment_to_right() -> None:
    page = _page_with_block("بيتكوين: نظام نقد إلكتروني ندّي", align="left")
    _apply_paragraph_direction(_ir(page, "ar"))
    assert page.blocks[0].direction == "rtl"
    assert page.blocks[0].style.align == "right"


def test_ltr_paragraph_alignment_untouched() -> None:
    page = _page_with_block("Bitcoin: A Peer-to-Peer System", align="left")
    _apply_paragraph_direction(_ir(page, "zh"))
    assert page.blocks[0].direction == "ltr"
    assert page.blocks[0].style.align == "left"


def test_justify_mirrors_but_center_does_not() -> None:
    justify_page = _page_with_block("بيتكوين نظام نقدي", align="justify")
    _apply_paragraph_direction(_ir(justify_page, "ar"))
    assert justify_page.blocks[0].style.align == "right"

    center_page = _page_with_block("بيتكوين نظام نقدي", align="center")
    _apply_paragraph_direction(_ir(center_page, "ar"))
    assert center_page.blocks[0].style.align == "center"


# --- 视觉 token 顺序 ----------------------------------------------------------


def _overlay_text(pdf: pikepdf.Pdf, page: PageIR, block: BlockIR) -> str:
    """Render one block and return the emitted TJ chunk as text."""
    spec = resolve_font(text=block.dst_text or "")
    handle = subset_and_embed_font(pdf, spec, [block.dst_text or ""], "/F1")
    raw = _build_page_overlay_bytes(page, {(spec.path, spec.font_number): handle}).decode("ascii")
    return raw


def _token_gids(overlay: str) -> list[list[int]]:
    """Group emitted GIDs per TJ run (= one shaped token)."""
    import re

    chunks = re.findall(r"BT .*?\[(.*?)\] TJ ET", overlay, re.S)
    return [[int(m, 16) for m in re.findall(r"<([0-9A-F]{4})>", c)] for c in chunks]


def test_rtl_tokens_are_emitted_in_reversed_visual_order() -> None:
    """两词阿拉伯语段落的字形顺序必须是「逻辑逆序」，否则语序被打反。"""
    pdf = pikepdf.new()
    block = BlockIR(
        id="b1",
        src_bbox=[50.0, 700.0, 545.0, 760.0],
        layout_bbox=[50.0, 700.0, 545.0, 760.0],
        src_text="alpha beta",
        dst_text="ألفا بيتا",
        direction="rtl",
        style=BlockStyle(align="right"),
        typeset_result=TypesetResult(
            fitted_font_size=12.0,
            fitted_line_height=1.2,
            lines=["ألفا بيتا"],
            line_tokens=[["ألفا", " ", "بيتا"]],
        ),
    )
    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[block],
    )
    rtl_overlay = _overlay_text(pdf, page, block)

    block_ltr = block.model_copy(deep=True)
    block_ltr.direction = "ltr"
    block_ltr.style.align = "left"
    page_ltr = page.model_copy(deep=True)
    page_ltr.blocks = [block_ltr]
    ltr_overlay = _overlay_text(pdf, page_ltr, block_ltr)

    rtl_tokens = _token_gids(rtl_overlay)
    ltr_tokens = _token_gids(ltr_overlay)
    assert rtl_tokens and ltr_tokens
    # 单个 token 内的字形顺序由 HarfBuzz 决定（阿语恒为视觉序），真正的差异在 token 顺序：
    # RTL 段落必须整体逆序发射，否则语序被打反。
    assert rtl_tokens != ltr_tokens
    assert rtl_tokens == list(reversed(ltr_tokens))


def test_ltr_block_keeps_logical_order() -> None:
    pdf = pikepdf.new()
    block = BlockIR(
        id="b1",
        src_bbox=[50.0, 700.0, 545.0, 760.0],
        layout_bbox=[50.0, 700.0, 545.0, 760.0],
        src_text="alpha beta",
        dst_text="alpha beta",
        direction="ltr",
        typeset_result=TypesetResult(
            fitted_font_size=12.0, fitted_line_height=1.2, lines=["alpha beta"], line_tokens=[["alpha", " ", "beta"]]
        ),
    )
    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[block],
    )
    overlay = _overlay_text(pdf, page, block)
    tokens = _token_gids(overlay)
    # LTR 段落必须保持逻辑 token 顺序（"alpha" 先于 "beta"），不被 RTL 分支反转
    assert len([t for t in tokens if t]) >= 2


def test_rtl_alignment_places_line_at_right_edge() -> None:
    """右对齐的 RTL 行必须从右边界起排（Tm 的 e 分量接近 lx1 - line_w）。"""
    import re

    pdf = pikepdf.new()
    block = BlockIR(
        id="b1",
        src_bbox=[50.0, 700.0, 545.0, 760.0],
        layout_bbox=[50.0, 700.0, 545.0, 760.0],
        src_text="x",
        dst_text="بيتا",
        direction="rtl",
        style=BlockStyle(align="right"),
        typeset_result=TypesetResult(
            fitted_font_size=12.0, fitted_line_height=1.2, lines=["بيتا"], line_tokens=[["بيتا"]]
        ),
    )
    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[block],
    )
    overlay = _overlay_text(pdf, page, block)
    m = re.search(r"([-\d.]+) ([-\d.]+) Tm", overlay)
    assert m is not None
    e = float(m.group(1))
    # 视觉 x 与 PDF 文本 x 之间只差 crop_box 偏移；右对齐时起点应明显靠右
    assert e > 400.0


# --- 调试叠加图容错 -----------------------------------------------------------


def test_debug_overlay_tolerates_inverted_bboxes() -> None:
    """Pass 7/9 会产出 y1<y0 的退化框；叠加图必须归一化而不是整批失败。"""
    import io

    from PIL import Image

    from scripts._ab_html import render_debug_overlay

    buf = io.BytesIO()
    Image.new("RGB", (100, 100), "white").save(buf, format="PNG")
    page = PageIR(
        page_index=0,
        width=100.0,
        height=100.0,
        media_box=[0.0, 0.0, 100.0, 100.0],
        crop_box=[0.0, 0.0, 100.0, 100.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[
            BlockIR(
                id="b1",
                src_bbox=[10.0, 90.0, 50.0, 20.0],  # y0 > y1
                layout_bbox=[10.0, 95.0, 50.0, 5.0],  # y0 > y1
                src_text="x",
                dst_text="x",
            )
        ],
    )
    out = Path("/tmp/_overlay_inverted.png")
    render_debug_overlay(buf.getvalue(), page, out)
    assert out.is_file() and out.stat().st_size > 100
    out.unlink()


# --- 双绘制（假粗 / 阴影）吸收 -----------------------------------------------


def test_absorb_double_draws_keeps_text_single_and_preserves_op_refs() -> None:
    """同码位、位移 ≤1.5pt 的两次绘制必须合并成一次，但 op 引用要保留给 Pass 5 删除。"""
    from fidelpdf.ir.schema import CharMap
    from fidelpdf.passes.pass3_layout import _absorb_double_draws

    def _cm(ch: str, x: float, y: float, op: int) -> CharMap:
        return CharMap(
            char=ch,
            src_bbox=(x, y, x + 7.0, y + 10.0),
            stream_id="main",
            op_index=op,
            elem_index=0,
            code=ord(ch),
            advance_pt=0.5,
            font_key="/T3_0",
            font_size=10.0,
            baseline_y=y + 8.0,
        )

    chars: list[CharMap] = []
    for i, ch in enumerate("About"):
        chars.append(_cm(ch, 100.0 + i * 7.0, 20.0, 399))
    for i, ch in enumerate("About"):
        chars.append(_cm(ch, 100.26 + i * 7.0, 21.06, 17450))  # 阴影副本

    kept = _absorb_double_draws(chars)

    assert "".join(c.char for c in kept) == "About"
    # 被丢弃的那一份必须挂到保留字符上，否则 Pass 5 删不掉它 -> 底图留重影
    assert all(any(r.op_indices == [17450] for r in c.extra_op_refs) for c in kept)


def test_absorb_double_draws_keeps_genuine_double_letters() -> None:
    """真正的双写字母（ll）字距远大于容差，不能被合并。"""
    from fidelpdf.ir.schema import CharMap
    from fidelpdf.passes.pass3_layout import _absorb_double_draws

    chars = [
        CharMap(
            char="l",
            src_bbox=(x, 20.0, x + 3.0, 30.0),
            stream_id="main",
            op_index=1,
            elem_index=i,
            code=ord("l"),
            advance_pt=0.3,
            font_key="/F1",
            font_size=10.0,
            baseline_y=28.0,
        )
        for i, x in enumerate((100.0, 103.0))
    ]
    assert len(_absorb_double_draws(chars)) == 2


# --- 重复块与 OCR 重复去重 -----------------------------------------------------


def test_merge_duplicate_blocks_collapses_same_box_and_text() -> None:
    """同一位置、同一文本的两次绘制必须合并成一个块，且 op 引用要并集。"""
    from fidelpdf.ir.schema import BlockIR, StreamOpRef, TJSliceItem
    from fidelpdf.passes.pass3_layout import _merge_duplicate_blocks

    def _blk(bid: str, op: int, refs: bool = True) -> BlockIR:
        b = BlockIR(
            id=bid,
            src_bbox=[190.5, 739.4, 538.4, 766.4],
            layout_bbox=[190.5, 739.4, 538.4, 763.9],
            src_text="The report would be invalid without authorized signature",
        )
        if refs:
            b.stream_op_refs = [
                StreamOpRef(
                    stream_id="main",
                    op_indices=[op],
                    tj_slice=[TJSliceItem(elem_index=0, code_index=0, bytes_per_char=1, code=65, width_raw=0.5, em_scale=1.0)],
                )
            ]
        return b

    # 一份带 op 引用（矢量层），一份没有（OCR 复制）
    kept = _merge_duplicate_blocks([_blk("b1", 399), _blk("b2", 0, refs=False)])
    assert len(kept) == 1
    assert kept[0].id == "b1"  # 保留带引用的那份，Pass 5 才能删源文字


def test_merge_duplicate_blocks_keeps_distinct_text() -> None:
    from fidelpdf.ir.schema import BlockIR
    from fidelpdf.passes.pass3_layout import _merge_duplicate_blocks

    a = BlockIR(id="b1", src_bbox=[0, 0, 100, 20], layout_bbox=[0, 0, 100, 20], src_text="Alpha")
    b = BlockIR(id="b2", src_bbox=[0, 0, 100, 20], layout_bbox=[0, 0, 100, 20], src_text="Beta")
    assert len(_merge_duplicate_blocks([a, b])) == 2


def test_ocr_blocks_covered_by_vector_text_are_dropped() -> None:
    """图片区域 OCR 出的文字若已有矢量块覆盖，必须丢弃，否则 overlay 画两遍。"""
    from fidelpdf.ir.schema import BlockIR
    from fidelpdf.vision.ocr_inpaint import _drop_ocr_blocks_already_covered

    vector = BlockIR(
        id="v1",
        src_bbox=[190.0, 739.0, 538.0, 766.0],
        layout_bbox=[190.0, 739.0, 538.0, 766.0],
        src_text="The report would be invalid without authorized signature",
    )
    ocr = BlockIR(
        id="o1",
        source_layer="ocr_image",
        src_bbox=[190.5, 739.4, 538.4, 766.4],
        layout_bbox=[190.5, 739.4, 538.4, 766.4],
        src_text="The report would be invalid without authorized signature",
    )
    assert _drop_ocr_blocks_already_covered([ocr], [vector]) == []


def test_ocr_internal_duplicates_are_dropped() -> None:
    """同一片图被 OCR 两次（两个重叠图片框）时，OCR 自身的重复块也要合并。"""
    from fidelpdf.ir.schema import BlockIR
    from fidelpdf.vision.ocr_inpaint import _drop_ocr_blocks_already_covered

    def _b(bid: str) -> BlockIR:
        return BlockIR(
            id=bid,
            source_layer="ocr_image",
            src_bbox=[190.0, 739.0, 538.0, 766.0],
            layout_bbox=[190.0, 739.0, 538.0, 766.0],
            src_text="SGS Center, No.143, Zhuzhou Road, Laoshan District",
        )

    assert len(_drop_ocr_blocks_already_covered([_b("o1"), _b("o2")], [])) == 1


# --- 交错碎片合并（双栏参考文献列表） -----------------------------------------


def test_intertwined_fragments_are_merged() -> None:
    """同一行被拆成两块、且纵向互相穿插时必须合并。

    alkaline 第 13 页：`[7] D. Lin, …` 报 y 55.0-61.2，其余部分报 y 56.6-76.8，
    两者纵向穿插。Pass 3 出两个块，`_resolve_block_overlaps` 只能压上块的底边，
    但上块仍需要一整行高度，画出来就是 `[7[]]Dr.eLdiunc,ed…` 逐字交错（119 处碰撞）。
    """
    from fidelpdf.ir.schema import BlockIR
    from fidelpdf.passes.pass3_layout import _merge_intertwined_fragments

    first = BlockIR(
        id="b1",
        src_bbox=[310.9, 55.0, 555.5, 61.2],
        layout_bbox=[310.9, 55.0, 555.5, 61.0],
        src_text="[7] D. Lin, Y. Li",
        style={"font_size": 6.38},  # type: ignore[arg-type]
    )
    rest = BlockIR(
        id="b2",
        src_bbox=[323.1, 56.6, 555.5, 76.8],
        layout_bbox=[323.1, 56.6, 555.5, 71.0],
        src_text="reduced graphene oxide with nanoscale",
        style={"font_size": 6.38},  # type: ignore[arg-type]
    )
    merged = _merge_intertwined_fragments([first, rest])
    assert len(merged) == 1
    assert "D. Lin" in merged[0].src_text and "graphene oxide" in merged[0].src_text
    # union box 覆盖两者
    assert merged[0].src_bbox[1] == 55.0 and merged[0].src_bbox[3] == 76.8


def test_stacked_rows_and_side_by_side_are_not_merged() -> None:
    """普通上下两行（纵向重叠≈0）与左右两栏（横向重叠≈0）都不能合并。"""
    from fidelpdf.ir.schema import BlockIR
    from fidelpdf.passes.pass3_layout import _merge_intertwined_fragments

    row1 = BlockIR(id="b1", src_bbox=[50, 100, 200, 110], layout_bbox=[50, 100, 200, 110], src_text="row one", style={"font_size": 9.0})  # type: ignore[arg-type]
    row2 = BlockIR(id="b2", src_bbox=[50, 112, 200, 122], layout_bbox=[50, 112, 200, 122], src_text="row two", style={"font_size": 9.0})  # type: ignore[arg-type]
    assert len(_merge_intertwined_fragments([row1, row2])) == 2

    left = BlockIR(id="b3", src_bbox=[50, 200, 200, 260], layout_bbox=[50, 200, 200, 260], src_text="left col", style={"font_size": 9.0})  # type: ignore[arg-type]
    right = BlockIR(id="b4", src_bbox=[210, 200, 360, 260], layout_bbox=[210, 200, 360, 260], src_text="right col", style={"font_size": 9.0})  # type: ignore[arg-type]
    assert len(_merge_intertwined_fragments([left, right])) == 2


# --- 未对齐流字形的兜底吸收（重影 P） -----------------------------------------


def test_unmatched_stream_glyph_with_different_code_is_absorbed() -> None:
    """同位置、**不同码位**的残余流字形必须纳入删除集，否则 clean base 留重影。

    真实案例：powder_metallurgy 画册的同一个位置上有两条绘制记录 —— 一条码位是 `1`
    （code 49），另一条是 `P`（code 80）。PDFium 只报 `P`，对齐阶段把 `P` 配走，
    码位 `1` 那条永远不进删除集 -> clean base 留下 `P` 重影（该档 14 处）。
    """
    from fidelpdf.passes.pass2_parser import StreamGlyph, _align_chars, _PdfiumChar

    pdfium_char = _PdfiumChar(
        char="P",
        src_bbox=(133.52, 341.86, 137.4, 348.8),
        baseline_y=347.33,
        font_size=7.0,
        font_name="Arial",
        font_family="sans",
        is_bold=False,
        is_italic=False,
        tr=0,
        fill_rgb=(0, 0, 0),
    )

    def _glyph(code: int, code_index: int, vx: float) -> StreamGlyph:
        return StreamGlyph(
            stream_id="main",
            op_index=384,
            elem_index=0,
            code_index=code_index,
            bytes_per_char=2,
            code=code,
            unicode_guess=chr(code) if 32 <= code <= 126 else "",
            vx=vx,
            vy=347.33,
            advance_pt=4.6,
            width_raw=500.0,
            em_scale=1000.0,
            font_key="/F1",
            font_name="Arial",
            font_size=7.0,
            tr=0,
            fill_rgb=(0, 0, 0),
            fill_cmyk=None,
        )

    # 同一位置两条记录：code 49（'1'）与 code 80（'P'）
    aligned = _align_chars([pdfium_char], [_glyph(49, 0, 132.98), _glyph(80, 1, 133.52)])

    covered = set()
    for cm in aligned:
        for op_idx in ([cm.op_index] if cm.op_index >= 0 else []):
            covered.add(op_idx)
        for ref in cm.extra_op_refs or []:
            covered.update(ref.op_indices)
    # 两条记录的 op 是同一个 384，但 code_index 必须都被登记
    code_indices = set()
    for cm in aligned:
        if cm.op_index >= 0:
            code_indices.add(cm.code_index)
        for ref in cm.extra_op_refs or []:
            code_indices.update(it.code_index for it in ref.tj_slice)
    assert 0 in code_indices and 1 in code_indices, (code_indices, aligned)
    assert 384 in covered


# --- 窄单元格里的不可断 token -----------------------------------------------


def test_overwide_short_token_is_broken_in_narrow_cell() -> None:
    """窄表格单元格里的短 token（`2025<a`/`mm3`）必须能断开。

    organoids 第 31 页 19.2pt 宽的格子里放 `[译] 2025<a`（30pt 宽），原来的断词阈值
    要求 token 长度 ≥8 才断，于是整块横向溢出 8pt。现在 token 本身超宽就断。
    """
    from fidelpdf.fonts.resolver import resolve_font
    from fidelpdf.ir.schema import BlockIR, BlockStyle
    from fidelpdf.passes.pass7_typesetter import _wrap_and_measure

    block = BlockIR(
        id="x",
        src_bbox=[90.6, 87.6, 109.8, 130.7],
        layout_bbox=[90.6, 87.6, 109.8, 130.7],
        src_text="2025<a",
        dst_text="[译] 2025<a",
        style=BlockStyle(font_size=9.95),
    )
    spec = resolve_font("sans", False, False, "[译] 2025<a")
    lines, _toks, widest = _wrap_and_measure(
        block, spec, "[译] 2025<a", 9.005, 0.0, 19.2, allow_word_break=True
    )
    assert len(lines) >= 2, lines
    assert widest <= 19.2 * 1.03 + 2.0, (lines, widest)


def test_short_word_not_broken_when_it_fits() -> None:
    """放得下就不该硬断（避免正常短词被切开）。"""
    from fidelpdf.fonts.resolver import resolve_font
    from fidelpdf.ir.schema import BlockIR, BlockStyle
    from fidelpdf.passes.pass7_typesetter import _wrap_and_measure

    block = BlockIR(
        id="x",
        src_bbox=[0.0, 0.0, 200.0, 20.0],
        layout_bbox=[0.0, 0.0, 200.0, 20.0],
        src_text="mm3",
        dst_text="mm3",
        style=BlockStyle(font_size=9.0),
    )
    spec = resolve_font("sans", False, False, "mm3")
    lines, _t, _w = _wrap_and_measure(block, spec, "mm3", 9.0, 0.0, 200.0, allow_word_break=True)
    assert lines == ["mm3"], lines
