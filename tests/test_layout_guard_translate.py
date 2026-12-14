"""Tests for Pass 3 (3-col XY-Cut, vector table grids), Pass 4 guard, and Pass 6 validator."""

from __future__ import annotations

from pathlib import Path
import pikepdf
import pypdfium2 as pdfium

from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.passes.pass6_translator import normalize_keep_tokens, validate_translation, _split_flow_translation
from fidelpdf.passes.pass7_typesetter import typeset_page
from fidelpdf.pipeline import FidelPDFEngine


def test_three_column_reading_order_and_table_grid_sync(tmp_path: Path, make_three_col_and_table_pdf) -> None:
    src = make_three_col_and_table_pdf()
    ws_dir = tmp_path / "ws_3col"
    engine = FidelPDFEngine()
    base_ir = engine.parse(src, ws_dir)

    # Page 0: Banner -> Col 1 -> Col 2 -> Col 3
    p0_texts = [b.raw_src_text for b in base_ir.pages[0].blocks]
    assert len(p0_texts) >= 4
    assert "Full Width Title Banner" in p0_texts[0]
    assert "Column one" in p0_texts[1]
    assert "Column two" in p0_texts[2]
    assert "Column three" in p0_texts[3]

    # Page 1: 2x2 Table Grid detected and cells isolated
    p1 = base_ir.pages[1]
    assert len(p1.table_grids) == 1
    assert p1.table_grids[0].row_count == 2 and p1.table_grids[0].col_count == 2
    assert all(b.table_cell_ref is not None for b in p1.blocks)

    # Mock translate & typeset -> verify row 0 uniform_row_font_sync pulls shorter cell font down to match wrapped cell
    from fidelpdf.pipeline import build_provider
    ir_zh = engine.translate_lang(ws_dir, "zh", build_provider("mock", "zh"))
    typeset_page(ir_zh.pages[1])
    row0_blocks = [b for b in ir_zh.pages[1].blocks if b.table_cell_ref and "_r0_" in b.table_cell_ref]
    assert len(row0_blocks) == 2
    fs0 = row0_blocks[0].typeset_result.fitted_font_size
    fs1 = row0_blocks[1].typeset_result.fitted_font_size
    assert abs(fs0 - fs1) <= 0.05


def test_pass4_guard_and_pass6_validator(tmp_path: Path, make_sample_pdf) -> None:
    src = make_sample_pdf()
    ws_dir = tmp_path / "ws_guard"
    engine = FidelPDFEngine()
    base_ir = engine.parse(src, ws_dir)
    all_keeps = {
        tok.text
        for b in base_ir.pages[0].blocks
        for tok in b.protected_tokens.values()
    }
    assert "XR-900" in all_keeps
    assert any("1,250.50" in t or "$1,250.50" in t for t in all_keeps)
    assert any("https://example.com" in t for t in all_keeps)
    assert "CE" in all_keeps and "RoHS" in all_keeps

    # Pass 6 validator: {{ KEEP_0 }} spacing normalization + CJK magnitude equivalence
    ok, norm = validate_translation("收入 1.5亿元 见 {{KEEP_0}}", "Revenue is 150 million, see {{ KEEP_0 }}")
    assert ok and "{{KEEP_0}}" in norm

    bad_ok, _ = validate_translation("收入 1.5亿元 见 {{KEEP_0}}", "Revenue is 15 million, see {{KEEP_0}}")
    assert not bad_ok

    # flow_link split never slices inside {{KEEP_n}}
    parts = _split_flow_translation("First part {{KEEP_0}} and second part {{KEEP_1}} end", [0.45, 0.55])
    assert len(parts) == 2
    assert "{{KEEP_0}}" in parts[0] and "{{KEEP_1}}" in parts[1]


def test_mixed_font_size_18pt_gutter_does_not_bridge_columns() -> None:
    from fidelpdf.ir.schema import CharMap
    from fidelpdf.passes.pass3_layout import rebuild_page_blocks

    chars = [
        # Left column 10pt line ending at x=300
        CharMap(char="c", src_bbox=(270.0, 200.0, 275.0, 210.0), stream_id="main", op_index=0, elem_index=0, code=99, advance_pt=5.0, width_raw=500, font_size=10.0, baseline_y=208.0),
        CharMap(char="a", src_bbox=(275.0, 200.0, 280.0, 210.0), stream_id="main", op_index=0, elem_index=1, code=97, advance_pt=5.0, width_raw=500, font_size=10.0, baseline_y=208.0),
        CharMap(char="l", src_bbox=(280.0, 200.0, 283.0, 210.0), stream_id="main", op_index=0, elem_index=2, code=108, advance_pt=3.0, width_raw=300, font_size=10.0, baseline_y=208.0),
        CharMap(char="l", src_bbox=(283.0, 200.0, 300.0, 210.0), stream_id="main", op_index=0, elem_index=3, code=108, advance_pt=5.0, width_raw=500, font_size=10.0, baseline_y=208.0),
        # Right column 12pt heading starting at x=318 (18pt gutter!)
        CharMap(char="2", src_bbox=(318.0, 198.0, 325.0, 210.0), stream_id="main", op_index=1, elem_index=0, code=50, advance_pt=7.0, width_raw=550, font_size=12.0, baseline_y=208.0),
        CharMap(char=" ", src_bbox=(325.0, 198.0, 329.0, 210.0), stream_id="main", op_index=1, elem_index=1, code=32, advance_pt=4.0, width_raw=300, font_size=12.0, baseline_y=208.0),
        CharMap(char="R", src_bbox=(329.0, 198.0, 338.0, 210.0), stream_id="main", op_index=1, elem_index=2, code=82, advance_pt=9.0, width_raw=720, font_size=12.0, baseline_y=208.0),
    ]
    _, blocks = rebuild_page_blocks(0, chars, [])
    assert len(blocks) == 2
    assert blocks[0].raw_src_text == "call"
    assert blocks[1].raw_src_text == "2 R"


def test_callout_box_and_multiblock_table_cell_no_overlap() -> None:
    from fidelpdf.geometry import bbox_iou
    from fidelpdf.ir.schema import CharMap
    from fidelpdf.passes.pass2_parser import VectorSegment
    from fidelpdf.passes.pass3_layout import rebuild_page_blocks

    # 2x1 framed callout box (70..300, 100..260) with centered header + 2 stacked paragraphs
    vectors = [
        VectorSegment(70, 100, 300, 100, "H"),
        VectorSegment(70, 120, 300, 120, "H"),
        VectorSegment(70, 260, 300, 260, "H"),
        VectorSegment(70, 100, 70, 260, "V"),
        VectorSegment(300, 100, 300, 260, "V"),
    ]

    def mk_word(word: str, x: float, y: float, fs: float = 9.0) -> list[CharMap]:
        return [
            CharMap(
                char=ch,
                src_bbox=(x + i * 5.0, y, x + (i + 1) * 5.0, y + fs),
                stream_id="main",
                op_index=0,
                elem_index=i,
                code=ord(ch),
                advance_pt=5.0,
                width_raw=500,
                font_size=fs,
                baseline_y=y + fs * 0.8,
            )
            for i, ch in enumerate(word)
        ]

    chars = (
        mk_word("State", 172.0, 106.0, 9.0)
        + mk_word("Persistent", 80.0, 130.0, 8.5)
        + mk_word("currentTerm", 80.0, 160.0, 8.5)
        + mk_word("latest", 160.0, 160.0, 8.5)
    )
    grids, blocks = rebuild_page_blocks(0, chars, vectors)
    assert len(grids) == 0  # 2x1 framed callout box is NOT misclassified as multi-col TableGrid
    assert len(blocks) == 4
    state_blk = next(b for b in blocks if b.raw_src_text == "State")
    assert state_blk.style.align == "center"
    for i in range(len(blocks)):
        for j in range(i + 1, len(blocks)):
            assert bbox_iou(tuple(blocks[i].layout_bbox), tuple(blocks[j].layout_bbox)) == 0.0



def test_list_spec_hard_newline_splitting_and_keep_self_heal() -> None:
    """Pass 3 splits list bullets, spec Key: lines, and short lines; Pass 6 self-heals {{KEEP_n}}."""
    from fidelpdf.ir.schema import CharMap
    from fidelpdf.passes.pass3_layout import rebuild_page_blocks
    from fidelpdf.passes.pass6_translator import validate_translation_detail

    chars: list[CharMap] = []

    def add_line(y: float, txt: str, x_start: float = 50.0, fs: float = 8.0) -> None:
        cx = x_start
        for ch in txt:
            w = fs * 0.52
            chars.append(
                CharMap(
                    char=ch,
                    src_bbox=[cx, y, cx + w, y + fs],
                    baseline_y=y + fs * 0.8,
                    font_size=fs,
                    font_name="Helvetica",
                    font_family="sans",
                    stream_id="main",
                    op_index=0,
                    elem_index=0,
                    code_index=len(chars),
                    code=ord(ch),
                    width_raw=500.0,
                    advance_pt=w,
                )
            )
            cx += w

    # 1. Spec key-value block lines inside a 240pt wide column
    add_line(100.0, "Range: -50 to 200C")
    add_line(112.0, "Output: 4-20mA HART, RS485, Pt100 (1/3B level) signal line")
    add_line(124.0, "Accuracy: 0.25% FS")

    # 2. Bullet list items a) / b) with wrapped continuation line under b)
    add_line(150.0, "a) Wide voltage supply, non-linear correction")
    add_line(162.0, "b) Small size, light weight, easy installation with")
    add_line(174.0, "strong anti-interference ability.")

    # 3. Left-aligned explicit hard newlines
    add_line(200.0, "Chemical monitoring")
    add_line(212.0, "Chemical and Petrochemical Industry")

    _, blocks = rebuild_page_blocks(0, chars, [])
    texts = [b.src_text for b in blocks]
    assert any(t.startswith("Range:") and "Output:" not in t for t in texts), texts
    assert any(t.startswith("Output:") and "Accuracy:" not in t for t in texts), texts
    assert any(t.startswith("Accuracy:") for t in texts), texts
    assert any(t.startswith("a) ") and "b) " not in t for t in texts), texts
    assert any("b) Small size" in t and "strong anti-interference ability." in t for t in texts), texts
    assert "Chemical monitoring" in texts and "Chemical and Petrochemical Industry" in texts, texts

    # Pass 6 self-healing when LLM emits literal token or duplicates {{KEEP_0}}
    ptoks = {
        "{{KEEP_0}}": {"text": "CWDZ71CY", "kind": "model"},
        "{{KEEP_1}}": {"text": "CWDZ71CY", "kind": "model"},
    }
    src = "The {{KEEP_0}} series uses Pt100, making {{KEEP_1}} series excellent."
    ok1, norm1, _ = validate_translation_detail(
        src, "CWDZ71CY系列采用Pt100，使CWDZ71CY系列表现优异。", ptoks
    )
    assert ok1 and "{{KEEP_0}}" in norm1 and "{{KEEP_1}}" in norm1

    ok2, norm2, _ = validate_translation_detail(
        src, "{{KEEP_0}}系列采用Pt100，使{{KEEP_0}}系列表现优异。", ptoks
    )
    assert ok2 and "{{KEEP_0}}" in norm2 and "{{KEEP_1}}" in norm2

    # Alphanumeric technical codes like Pt100 / RS485 must NOT slice trailing digits ('00' -> 0)
    ok3, _, reason3 = validate_translation_detail(
        "The {{KEEP_0}} series uses Pt100 (1/3B level).",
        "{{KEEP_0}}系列采用铂电阻（1/3B级）。",
        ptoks,
    )
    assert ok3 and reason3 == "", reason3



def test_ctm_scaled_font_size_and_vertical_margin_lock_zero_overlap(tmp_path: Path) -> None:
    """CTM-scaled text uses visual font size, 90-deg rotated text locks vertically, tight blocks don't overlap."""
    import pikepdf
    from fidelpdf.geometry import bbox_iou
    from fidelpdf.passes.pass7_typesetter import typeset_page
    from fidelpdf.pipeline import FidelPDFEngine, build_provider

    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    font = pikepdf.Dictionary(
        {"/Type": pikepdf.Name("/Font"), "/Subtype": pikepdf.Name("/Type1"), "/BaseFont": pikepdf.Name("/Helvetica")}
    )
    page["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
    # CTM scales Tf=12 by 0.5 -> visual font size is 6pt! Plus a 90-deg vertical margin watermark at x=580.
    stream = (
        "q 0.5 0 0 0.5 0 0 cm\n"
        "BT /F1 12 Tf 100 1400 Td (Short line one with dense info) Tj ET\n"
        "BT /F1 12 Tf 100 1378 Td (Short line two immediately below) Tj ET\n"
        "Q\n"
        "BT /F1 7 Tf 0 1 -1 0 580 120 Tm (Downloaded from archive on Dec 2026) Tj ET\n"
    )
    page.Contents = pdf.make_stream(stream.encode("ascii"))
    src = tmp_path / "ctm_vert.pdf"
    pdf.save(src)

    ws_dir = tmp_path / "ws_cv"
    eng = FidelPDFEngine()
    eng.parse(src, ws_dir)
    ir_zh = eng.translate_lang(ws_dir, "zh", build_provider("mock", "zh"))
    pg = ir_zh.pages[0]

    vert = [b for b in pg.blocks if b.writing_mode == "vertical"]
    assert len(vert) == 1 and vert[0].locked is True

    horiz = [b for b in pg.blocks if not b.locked]
    assert len(horiz) == 2
    assert all(5.0 <= b.style.font_size <= 7.0 for b in horiz)
    # Neither rendered block overflows over its sibling below
    typeset_page(pg)
    for b in horiz:
        tr = b.typeset_result
        assert tr is not None
        assert bbox_iou(tuple(horiz[0].layout_bbox), tuple(horiz[1].layout_bbox)) <= 0.02



def test_stix_prose_not_inline_math_and_heading_subtitle_separated() -> None:
    """STIXGeneral prose words are not inline math; numeric chart ticks auto-lock; 60pt+14pt stay separate."""
    from fidelpdf.ir.schema import CharMap, PageIR
    from fidelpdf.passes.pass3_layout import rebuild_page_blocks
    from fidelpdf.passes.pass4_guard import apply_pass4_guard

    chars: list[CharMap] = []

    def add_line(y: float, txt: str, fs: float, font: str = "STIXGeneral") -> None:
        cx = 60.0
        for idx, ch in enumerate(txt):
            w = fs * 0.52
            chars.append(
                CharMap(
                    char=ch,
                    src_bbox=[cx, y, cx + w, y + fs],
                    baseline_y=y + fs * 0.8,
                    font_size=fs,
                    font_name=font,
                    font_family="serif",
                    stream_id="main",
                    op_index=0,
                    elem_index=idx,
                    code_index=0,
                    code=ord(ch),
                    width_raw=520.0,
                    advance_pt=w,
                )
            )
            cx += w

    add_line(100.0, "Our support", 60.0, "Helvetica")
    add_line(170.0, "Since 2004:", 14.0, "Helvetica")
    add_line(220.0, "Photophysical properties of ATTO655", 10.0, "STIXGeneral")
    add_line(260.0, "800", 8.0, "Helvetica")

    _, blocks = rebuild_page_blocks(0, chars, [])
    texts = [b.src_text for b in blocks]
    assert "Our support" in texts and "Since 2004:" in texts

    page_ir = PageIR(page_index=0, width=595, height=842, media_box=[0, 0, 595, 842], crop_box=[0, 0, 595, 842], blocks=blocks)
    apply_pass4_guard(page_ir, chars)

    stix_blk = next(b for b in page_ir.blocks if "Photophysical" in b.raw_src_text)
    assert all(tok.kind != "inline_formula" for tok in stix_blk.protected_tokens.values())

    tick_blk = next(b for b in page_ir.blocks if b.raw_src_text.strip() == "800")
    assert tick_blk.locked is True and tick_blk.base_locked is True



def test_horizontal_width_hard_invariant_and_right_aligned_column(tmp_path: Path) -> None:
    """Long German compound words never exceed right boundary; right-aligned labels borrow leftward."""
    import pikepdf
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_raw
    from fidelpdf.ir.schema import CharMap, PageIR
    from fidelpdf.passes.pass3_layout import rebuild_page_blocks
    from fidelpdf.passes.pass7_typesetter import typeset_page
    from fidelpdf.pipeline import FidelPDFEngine

    # 1. Right-aligned 5-label column + left sibling
    chars: list[CharMap] = []

    def add_right_label(y: float, txt: str, x1_anchor: float = 180.0, fs: float = 7.0) -> None:
        w_tot = len(txt) * fs * 0.50
        cx = x1_anchor - w_tot
        for idx, ch in enumerate(txt):
            cw = fs * 0.50
            chars.append(
                CharMap(
                    char=ch,
                    src_bbox=[cx, y, cx + cw, y + fs],
                    baseline_y=y + fs * 0.8,
                    font_size=fs,
                    font_name="Helvetica",
                    font_family="sans",
                    stream_id="main",
                    op_index=0,
                    elem_index=idx,
                    code_index=0,
                    code=ord(ch),
                    width_raw=500.0,
                    advance_pt=cw,
                )
            )
            cx += cw

    for idx, lbl in enumerate(["Appearance", "Physical state", "Odour", "Flammability", "Taste"]):
        add_right_label(200.0 + idx * 18.0, lbl)

    _, blocks = rebuild_page_blocks(0, chars, [])
    assert len(blocks) == 5
    min_x0 = min(b.src_bbox[0] for b in blocks)
    for b in blocks:
        assert b.style.align == "right"
        assert b.layout_bbox[0] <= min_x0 + 0.5
        assert b.layout_bbox[2] <= 180.5

    # 2. Horizontal width hard invariant + real PDFium rendered char bounds check
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    font = pikepdf.Dictionary(
        {"/Type": pikepdf.Name("/Font"), "/Subtype": pikepdf.Name("/Type1"), "/BaseFont": pikepdf.Name("/Helvetica")}
    )
    page["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
    page.Contents = pdf.make_stream(
        b"BT /F1 14 Tf 60 760 Td (Safety Data Sheet) Tj ET\n"
        b"BT /F1 10 Tf 202 760 Td (No.: EECSSDS2620017801_01) Tj ET\n"
    )
    src = tmp_path / "sds_hdr.pdf"
    pdf.save(src)

    ws_dir = tmp_path / "ws_sds"
    eng = FidelPDFEngine()
    ir = eng.parse(src, ws_dir)
    ir.ir_kind = "derived_translation"
    ir.doc_meta.target_lang = "de"
    ir.pages[0].blocks[0].dst_text = "Sicherheitsdatenblatt"
    ir.pages[0].blocks[1].dst_text = "Nr.: EECSSDS2620017801_01"
    typeset_page(ir.pages[0])
    from fidelpdf.ir.workspace import JobWorkspace
    JobWorkspace(ws_dir).save_lang_ir("de", ir)
    out = tmp_path / "sds_out.pdf"
    eng.render(ws_dir, "de", out, mode="mono")

    # Verify via PDFium charboxes that every char in Sicherheitsdatenblatt stops well left of x=202!
    doc = pdfium.PdfDocument(str(out))
    tp = doc[0].get_textpage()
    try:
        full_t = tp.get_text_range()
        nr_idx = full_t.find("Nr.:")
        assert nr_idx > 0
        # Collect rendered charboxes for Sicherheitsdatenblatt (before "Nr.:")
        max_x1_sich = 0.0
        for ci in range(tp.count_chars()):
            ch = chr(pdfium_raw.FPDFText_GetUnicode(tp.raw, ci) or 0)
            if ch.isspace():
                continue
            box = tp.get_charbox(ci)
            if box[2] < 200.0 and box[0] < 200.0:
                max_x1_sich = max(max_x1_sich, box[2])
        assert max_x1_sich < 200.0
        # Ensure nothing from Sicherheitsdatenblatt spilled past x=202 into Nr.:!
        left_chars = [tp.get_charbox(ci) for ci in range(len("Sicherheitsdatenblatt")) if not full_t[ci].isspace()]
        assert max(b[2] for b in left_chars) <= 200.5
    finally:
        tp.close()
        doc.close()


def test_zero_width_space_inline_code_and_wrapped_list_merge() -> None:
    from fidelpdf.ir.schema import CharMap
    from fidelpdf.passes.pass3_layout import rebuild_page_blocks

    chars: list[CharMap] = [
        CharMap(char="•", src_bbox=(68.6, 125.6, 72.5, 129.6), stream_id="main", op_index=0, elem_index=0, code=8226, advance_pt=4.0, width_raw=400, font_size=16.0, baseline_y=132.9, font_family="serif"),
    ]

    def _add_seq(items: list[tuple[str, float, float, float, str]], y0: float, y1: float, by: float) -> None:
        for ch, x0, x1, fs, fam in items:
            chars.append(
                CharMap(
                    char=ch,
                    src_bbox=(x0, y0, x1, y1),
                    stream_id="main",
                    op_index=1,
                    elem_index=len(chars),
                    code=ord(ch),
                    advance_pt=(fs * 0.6 if fam == "mono" else (fs if ch == "：" else max(x1 - x0, 0.0))),
                    width_raw=500,
                    font_size=fs,
                    baseline_y=by,
                    font_family=fam,
                )
            )

    _add_seq(
        [
            ("m", 93.7, 105.0, 16.0, "sans"),
            ("a", 106.7, 114.6, 16.0, "sans"),
            ("c", 115.4, 122.6, 16.0, "sans"),
            ("O", 123.5, 134.7, 16.0, "sans"),
            ("S", 136.1, 145.3, 16.0, "sans"),
            ("：", 149.1, 151.0, 16.0, "sans"),
            ("双", 162.7, 177.3, 16.0, "sans"),
            ("击", 179.0, 193.1, 16.0, "sans"),
            (" ", 179.0, 179.0, 16.0, "sans"),
            (".", 201.1, 203.6, 14.0, "mono"),
            ("d", 207.8, 214.0, 14.0, "mono"),
            ("m", 216.1, 223.1, 14.0, "mono"),
            (" ", 224.4, 224.4, 16.0, "mono"),
            ("g", 224.6, 230.9, 14.0, "mono"),
            ("文", 237.4, 252.0, 16.0, "sans"),
            ("件", 253.2, 267.9, 16.0, "sans"),
            ("，", 270.5, 272.8, 16.0, "sans"),
            ("将", 278.0, 293.0, 16.0, "sans"),
            ("R", 299.0, 309.0, 16.0, "sans"),
            ("e", 310.0, 318.0, 16.0, "sans"),
            ("t", 319.0, 324.0, 16.0, "sans"),
            ("a", 325.0, 333.0, 16.0, "sans"),
            ("i", 334.0, 336.0, 16.0, "sans"),
            ("n", 337.0, 345.0, 16.0, "sans"),
            ("P", 346.0, 356.0, 16.0, "sans"),
            ("D", 357.0, 367.0, 16.0, "sans"),
            ("F", 368.0, 377.0, 16.0, "sans"),
            ("拖", 383.0, 398.0, 16.0, "sans"),
            ("入", 399.0, 414.0, 16.0, "sans"),
            ("A", 420.0, 430.0, 16.0, "sans"),
            ("p", 431.0, 439.0, 16.0, "sans"),
            ("p", 440.0, 448.0, 16.0, "sans"),
            ("s", 449.0, 456.0, 16.0, "sans"),
            (" ", 457.0, 461.0, 16.0, "sans"),
            ("文", 462.0, 477.0, 16.0, "sans"),
        ],
        120.0,
        135.0,
        133.3,
    )
    _add_seq(
        [("件", 93.2, 108.0, 16.0, "sans"), ("夹", 109.5, 123.9, 16.0, "sans")],
        141.9,
        156.9,
        155.3,
    )

    _, blocks = rebuild_page_blocks(1, chars, [])
    prose = [b for b in blocks if b.raw_src_text.strip() != "•"]
    assert len(prose) == 1
    assert ".dmg" in prose[0].raw_src_text and ".dm g" not in prose[0].raw_src_text
    assert "文件夹" in prose[0].raw_src_text
    assert prose[0].style.font_family == "sans"
    assert prose[0].style.font_size == 16.0


def test_multilang_script_leading_and_vertical_compaction() -> None:
    from fidelpdf.ir.schema import BlockIR, BlockStyle, PageIR, PagePreflight
    from fidelpdf.passes.pass7_typesetter import _needed_height, _script_leading_candidates, typeset_page

    assert 1.54 in _script_leading_candidates("这是一段中文学术正文。", 1.2)
    assert 1.48 in _script_leading_candidates("هذه فقرة باللغة العربية للاختبار.", 1.2)
    assert 1.48 in _script_leading_candidates("นี่คือข้อความภาษาไทยสำหรับการทดสอบ", 1.2)
    assert 1.38 in _script_leading_candidates("This is an English paragraph.", 1.2)

    page = PageIR(
        page_index=6,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        h_dividers=[[60.0, 680.0, 520.0]],
        blocks=[
            BlockIR(
                id="p6_b10",
                block_type="paragraph",
                src_bbox=[60.0, 471.0, 140.0, 479.0],
                layout_bbox=[60.0, 471.0, 140.0, 479.0],
                src_text="2.4.1. General procedures",
                dst_text="2.4.1. 基本程序",
                style=BlockStyle(font_family="sans", font_size=8.0, line_height=1.2),
            ),
            BlockIR(
                id="p6_b11",
                block_type="paragraph",
                src_bbox=[60.0, 482.0, 520.0, 594.0],
                layout_bbox=[60.0, 482.0, 520.0, 594.0],
                src_text="A" * 800,
                dst_text="从本元分析纳入的研究中提取数据后，我们计算后测效应量，先将控制与处理条件的前测均值分别从各自后测均值中减去以比较不同研究结果并控制偏差。",
                style=BlockStyle(font_family="sans", font_size=8.0, line_height=1.31),
            ),
            BlockIR(
                id="p6_b12",
                block_type="paragraph",
                src_bbox=[60.0, 597.0, 520.0, 646.0],
                layout_bbox=[60.0, 597.0, 520.0, 646.0],
                src_text="B" * 350,
                dst_text="在计算某些后测与维持效应量之前，我们使用程序对条件均值与标准差进行合并计算。",
                style=BlockStyle(font_family="sans", font_size=8.0, line_height=1.31),
            ),
            BlockIR(
                id="p6_ftr",
                block_type="paragraph",
                src_bbox=[60.0, 695.0, 520.0, 710.0],
                layout_bbox=[60.0, 695.0, 520.0, 710.0],
                src_text="Footnote below rule.",
                dst_text="分割线下方脚注保持原位。",
                style=BlockStyle(font_family="sans", font_size=7.0, line_height=1.2),
            ),
        ],
    )
    typeset_page(page)
    b11 = page.blocks[1]
    b12 = page.blocks[2]
    ftr = page.blocks[3]
    assert b11.typeset_result is not None and b11.typeset_result.fitted_line_height >= 1.45
    used_h = _needed_height(len(b11.typeset_result.lines), b11.typeset_result.fitted_font_size, b11.typeset_result.fitted_line_height)
    gap_after = b12.layout_bbox[1] - (b11.layout_bbox[1] + used_h)
    assert gap_after <= 14.0
    assert b12.layout_bbox[1] < 580.0
    assert ftr.layout_bbox[1] == 695.0


def test_pass6_char_budget_batching_and_binary_split_recovery() -> None:
    import asyncio
    import json
    from fidelpdf.ir.schema import BlockIR, DocMeta, IRDocument, PageIR, PagePreflight
    from fidelpdf.passes.pass6_translator import _build_char_budget_batches, run_pass6_translate

    blks = [
        BlockIR(
            id=f"p0_b{i + 1}",
            src_bbox=[50.0, 80.0 + i * 20.0, 500.0, 95.0 + i * 20.0],
            layout_bbox=[50.0, 80.0 + i * 20.0, 500.0, 95.0 + i * 20.0],
            src_text=f"Paragraph {i + 1}: " + ("Academic evaluation text. " * 14),
        )
        for i in range(15)
    ]
    batches = _build_char_budget_batches(blks, max_chars=2200, max_blocks=10)
    assert len(batches) >= 3
    assert sum(len(b) for b in batches) == 15
    assert all(sum(len(x.src_text) for x in grp) <= 2200 for grp in batches)

    class _SizeSensitiveProvider:
        model_name = "split-test"

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            if "terminology extractor" in system_prompt.lower():
                return json.dumps({"doc_summary": "Paper", "glossary": {}})
            data = json.loads(user_prompt)
            if len(data) > 3:
                raise RuntimeError("Simulated truncation / timeout on large batch")
            return json.dumps({k: f"译文 {k.split('_b')[-1]}" for k in data}, ensure_ascii=False)

    ir = IRDocument(
        job_id="test_split",
        doc_meta=DocMeta(source_lang="en", target_lang="zh"),
        pages=[
            PageIR(
                page_index=0,
                width=595.0,
                height=842.0,
                media_box=[0.0, 0.0, 595.0, 842.0],
                crop_box=[0.0, 0.0, 595.0, 842.0],
                preflight=PagePreflight(page_type="native", route_channel="native_vector"),
                blocks=blks,
            )
        ],
    )
    out = asyncio.run(run_pass6_translate(ir, _SizeSensitiveProvider(), max_concurrency=2))
    assert all((b.dst_text or "").startswith("译文 ") for b in out.pages[0].blocks)
    assert all("WARN_TRANSLATE_FALLBACK" not in b.warnings for b in out.pages[0].blocks)


def test_validate_translation_multilang_numerals_and_ocr_pronoun_and_soft_fallback() -> None:
    import asyncio
    import json
    from fidelpdf.ir.schema import BlockIR, DocMeta, IRDocument, PageIR, PagePreflight
    from fidelpdf.passes.pass6_translator import run_pass6_translate, validate_translation_detail

    ok_zh, _, r_zh = validate_translation_detail(
        "Terminal 2 Automated Storage (T2)",
        "二号航站楼自动化仓储（T2）",
    )
    assert ok_zh and r_zh == "", r_zh

    ok_ocr, _, r_ocr = validate_translation_detail(
        "3) 1 am/We are *not a Director",
        "3) 本人/我们并非董事",
    )
    assert ok_ocr and r_ocr == "", r_ocr

    bad_mag, _, _ = validate_translation_detail("收入 1.5亿元", "Revenue is 15 million")
    assert bad_mag is False

    class _SoftNumProvider:
        model_name = "mock-soft-num"

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            if "terminology extractor" in system_prompt.lower():
                return json.dumps({"doc_summary": "Decl", "glossary": {}})
            data = json.loads(user_prompt)
            return json.dumps(
                {k: "本人/我们确认持股比例达到 {{KEEP_0}} 以上。" for k in data},
                ensure_ascii=False,
            )

    blk = BlockIR(
        id="p0_b1",
        src_bbox=[72.0, 100.0, 490.0, 130.0],
        layout_bbox=[72.0, 100.0, 490.0, 130.0],
        src_text="5) I am/We are not holding {{KEEP_0}} or more.",
        protected_tokens={"{{KEEP_0}}": {"text": "30%", "kind": "custom"}},
    )
    ir = IRDocument(
        job_id="test_soft_fallback",
        doc_meta=DocMeta(source_lang="en", target_lang="zh"),
        pages=[
            PageIR(
                page_index=0,
                width=595.0,
                height=842.0,
                media_box=[0.0, 0.0, 595.0, 842.0],
                crop_box=[0.0, 0.0, 595.0, 842.0],
                preflight=PagePreflight(page_type="native", route_channel="native_vector"),
                blocks=[blk],
            )
        ],
    )
    out = asyncio.run(run_pass6_translate(ir, _SoftNumProvider(), max_concurrency=1))
    b0 = out.pages[0].blocks[0]
    assert b0.dst_text == "本人/我们确认持股比例达到 {{KEEP_0}} 以上。"
    assert "WARN_TRANSLATE_FALLBACK" not in b0.warnings


def test_split_flow_translation_mixed_cjk_latin_visual_weight() -> None:
    """flow_link splitting must balance *visual* width, never cut a word or a {{KEEP_n}} token."""
    from fidelpdf.passes.pass6_translator import _visual_weight

    text = (
        "该控制器会在每个采样周期内读取 {{KEEP_0}} 的测量值 "
        "and forwards results to the cloud"
    )
    parts = _split_flow_translation(text, [0.5, 0.5])
    assert len(parts) == 2
    assert all(parts), parts

    # 1. No {{KEEP_n}} token is ever sliced apart.
    assert sum(p.count("{{KEEP_0}}") for p in parts) == 1
    for p in parts:
        assert "{{KEEP" not in p.replace("{{KEEP_0}}", ""), p

    # 2. No *latin* word is cut in half (CJK has no intra-sentence word boundary by design).
    for p in parts:
        for word in ("controller", "forwards", "results", "cloud"):
            if word in p:
                idx = p.find(word)
                assert idx == 0 or p[idx - 1] in " ,.;:，。；：", f"word {word} was truncated in {p!r}"

    # 3. Lossless reconstruction (ignoring the whitespace stripped at the cut).
    assert "".join(parts).replace(" ", "") == text.replace(" ", "")

    # 4. Visual weights are more balanced than a naive len//2 split.
    def _weights(chunks: list[str]) -> tuple[float, float]:
        return tuple(sum(_visual_weight(c) for c in ch) for ch in chunks)  # type: ignore[return-value]

    w_l, w_r = _weights(parts)
    half = len(text) // 2
    n_l, n_r = _weights([text[:half], text[half:]])
    imbalance = abs(w_l - w_r) / max(w_l + w_r, 1.0)
    naive_imbalance = abs(n_l - n_r) / max(n_l + n_r, 1.0)
    assert imbalance < naive_imbalance, (imbalance, naive_imbalance)
    assert imbalance <= 0.10, imbalance


def test_estimate_char_budget_refines_latin_family_widths() -> None:
    """Latin char budgets must differ per font family (mono > sans > serif glyph width)."""
    from fidelpdf.ir.schema import BlockIR, BlockStyle
    from fidelpdf.passes.pass6_translator import _estimate_char_budget

    def _budget(family: str) -> int:
        blk = BlockIR(
            id=f"p0_{family}",
            block_type="table_cell",
            src_bbox=[0.0, 0.0, 120.0, 20.0],
            layout_bbox=[0.0, 0.0, 120.0, 20.0],
            src_text="Rated operating voltage value",
            style=BlockStyle(font_family=family, font_size=10.0),  # type: ignore[arg-type]
        )
        bud = _estimate_char_budget(blk, "en")
        assert bud is not None
        return bud

    mono, sans, serif = _budget("mono"), _budget("sans"), _budget("serif")
    assert mono < sans < serif, (mono, sans, serif)
    # CJK stays on the 0.95 full-width factor: a zh budget is much narrower than any latin one.
    blk = BlockIR(
        id="p0_cjk",
        block_type="table_cell",
        src_bbox=[0.0, 0.0, 120.0, 20.0],
        layout_bbox=[0.0, 0.0, 120.0, 20.0],
        src_text="Rated operating voltage value",
        style=BlockStyle(font_family="sans", font_size=10.0),
    )
    cjk_bud = _estimate_char_budget(blk, "zh")
    assert cjk_bud is not None and cjk_bud < sans


def test_translate_lang_runs_pass7_once_per_page(tmp_path: Path, make_sample_pdf, monkeypatch) -> None:
    """translate_lang must typeset each page exactly once (no Pass 7 re-run of done pages)."""
    import fidelpdf.pipeline as pl
    from fidelpdf.passes.pass6_translator import MockTranslatorProvider

    src = make_sample_pdf()
    ws_dir = tmp_path / "ws_pass7_once"
    engine = FidelPDFEngine()
    base_ir = engine.parse(src, ws_dir)
    assert len(base_ir.pages) == 1

    calls: list[int] = []
    real_typeset = pl.typeset_page_with_layout

    def _counting(page):
        calls.append(page.page_index)
        return real_typeset(page)

    monkeypatch.setattr(pl, "typeset_page_with_layout", _counting)
    engine.translate_lang(ws_dir, "zh", MockTranslatorProvider(target_lang="zh"))

    assert calls.count(0) == 1, f"page 0 typeset {calls.count(0)} times, expected 1 (calls={calls})"


# ---------------------------------------------------------------------------------------
# Wave 4 W4-4 (G5): inline rich-text spans end-to-end
# ---------------------------------------------------------------------------------------


def _base14(pdf: pikepdf.Pdf, name: str) -> pikepdf.Dictionary:
    return pdf.make_indirect(
        pikepdf.Dictionary(
            {"/Type": pikepdf.Name("/Font"), "/Subtype": pikepdf.Name("/Type1"), "/BaseFont": pikepdf.Name(name)}
        )
    )


def _build_rich_text_pdf(path: Path) -> Path:
    """One paragraph: plain black body + red bold keyword + blue italic link + plain black tail."""
    import pikepdf

    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    page["/Resources"] = pikepdf.Dictionary(
        {
            "/Font": pikepdf.Dictionary(
                {
                    "/F1": _base14(pdf, "/Helvetica"),
                    "/F2": _base14(pdf, "/Helvetica-Bold"),
                    "/F3": _base14(pdf, "/Helvetica-Oblique"),
                }
            )
        }
    )
    page.Contents = pdf.make_stream(
        (
            "BT /F1 12 Tf 60 760 Td 0 0 0 rg (Plain body text before ) Tj "
            "/F2 12 Tf 1 0 0 rg (BOLDRED) Tj "
            "/F3 12 Tf 0 0 1 rg (italiclink) Tj "
            "/F1 12 Tf 0 0 0 rg ( and plain tail after it.) Tj ET\n"
            "BT /F1 12 Tf 60 730 Td (A second paragraph carries only one uniform style.) Tj ET\n"
        ).encode("ascii")
    )
    pdf.save(path)
    return path


def test_inline_spans_extracted_preserved_and_rendered_multicolor(tmp_path: Path) -> None:
    """Pass 3 extracts spans, Pass 6 round-trips <sN> markers, Pass 9 emits multi-colour/bold-italic runs."""
    import pikepdf

    from fidelpdf.passes.pass6_translator import MockTranslatorProvider, wrap_inline_span_tags
    from fidelpdf.passes.pass7_typesetter import span_style_runs, typeset_page
    from fidelpdf.pipeline import FidelPDFEngine

    src = _build_rich_text_pdf(tmp_path / "rich.pdf")
    ws_dir = tmp_path / "ws_rich"
    engine = FidelPDFEngine()
    base_ir = engine.parse(src, ws_dir, src_lang="en")
    rich = next(b for b in base_ir.pages[0].blocks if "BOLDRED" in b.src_text)
    plain = next(b for b in base_ir.pages[0].blocks if "uniform style" in b.src_text)

    # ---- Pass 3 extraction ----
    assert len(rich.spans) >= 2, rich.spans
    deviating = [s for s in rich.spans if not s["is_default"]]
    assert len(deviating) == 2, deviating
    bold_span = next(s for s in deviating if s["is_bold"])
    italic_span = next(s for s in deviating if s["is_italic"])
    assert bold_span["color_rgb"] == [255, 0, 0]
    assert italic_span["color_rgb"] == [0, 0, 255]
    assert rich.src_text[bold_span["src_start"] : bold_span["src_end"]] == "BOLDRED"
    assert rich.src_text[italic_span["src_start"] : italic_span["src_end"]] == "italiclink"
    # No `<sN>` leaked into the source text (Pass 4 guards parse it directly).
    assert "<s" not in rich.src_text and "<s" not in rich.raw_src_text

    # ---- Section 0 red line: single-style paragraph keeps spans == [] ----
    assert plain.spans == [], plain.spans
    assert "<s" not in wrap_inline_span_tags(plain)

    # ---- Pass 6 request tagging ----
    tagged = wrap_inline_span_tags(rich)
    assert f"<s{bold_span['id']}>BOLDRED</s{bold_span['id']}>" in tagged
    assert f"<s{italic_span['id']}>italiclink</s{italic_span['id']}>" in tagged

    # ---- Pass 6 response write-back ----
    ir = engine.translate_lang(ws_dir, "zh", MockTranslatorProvider("zh"))
    out_rich = next(b for b in ir.pages[0].blocks if "BOLDRED" in b.src_text)
    assert "<s" not in (out_rich.dst_text or ""), out_rich.dst_text
    assert "</s" not in (out_rich.dst_text or "")
    assert "BOLDRED" in (out_rich.dst_text or "")
    dst_runs = span_style_runs(out_rich, len(out_rich.dst_text or ""))
    assert len(dst_runs) == 2, dst_runs
    rb = next(r for r in dst_runs if r[2])
    ri = next(r for r in dst_runs if r[3])
    assert (out_rich.dst_text or "")[rb[0] : rb[1]] == "BOLDRED"
    assert (out_rich.dst_text or "")[ri[0] : ri[1]] == "italiclink"
    assert rb[4] == [255, 0, 0] and ri[4] == [0, 0, 255]

    # ---- Pass 9: multi-colour ops + real bold/italic font handles ----
    typeset_page(ir.pages[0])
    out_pdf = tmp_path / "rich_zh.pdf"
    engine.render(ws_dir, "zh", out_pdf, mode="mono")
    with pikepdf.open(out_pdf) as pdf:
        page = pdf.pages[0]
        contents = page["/Contents"]
        blob = (
            b"".join(s.read_bytes() for s in contents)
            if isinstance(contents, pikepdf.Array)
            else contents.read_bytes()
        )
        assert b"1 0 0 rg" in blob, "red span colour missing"
        assert b"0 0 1 rg" in blob, "blue span colour missing"
        assert blob.count(b" rg") >= 3, blob.count(b" rg")
        # Bold and italic faces were subset separately from the block's regular face.
        font_names = {str(k) for k in page["/Resources"]["/Font"].keys()}
        assert len([n for n in font_names if n.startswith("/FidelF")]) >= 2, font_names

    # The styled regions must also be reachable from the UI contract.
    assert all(
        ("dst_start" in s and "dst_end" in s) for s in out_rich.spans if not s.get("is_default")
    )


def test_inline_spans_fall_back_cleanly_on_tag_dropping_model() -> None:
    """A model that mangles/loses <sN> markers still yields clean dst_text and a single-style block."""
    from fidelpdf.ir.schema import BlockIR, BlockStyle
    from fidelpdf.passes.pass6_translator import apply_span_dst_ranges, strip_inline_span_tags

    blk = BlockIR(
        id="p0_b1",
        src_bbox=[0.0, 0.0, 300.0, 20.0],
        layout_bbox=[0.0, 0.0, 300.0, 20.0],
        src_text="Alpha BETA gamma",
        spans=[
            {"id": 0, "src_start": 0, "src_end": 6, "is_bold": False, "is_italic": False, "color_rgb": [0, 0, 0], "is_default": True},
            {"id": 1, "src_start": 6, "src_end": 10, "is_bold": True, "is_italic": False, "color_rgb": [255, 0, 0], "is_default": False},
        ],
        style=BlockStyle(font_size=12.0),
    )

    # Well-formed markers -> ranges recorded, text cleaned.
    clean, ranges = strip_inline_span_tags("Alfa <s1>BETA</s1> gamma")
    assert clean == "Alfa BETA gamma"
    assert ranges == [(1, 5, 9)]

    # Missing close tag -> text still cleaned, no surviving range.
    clean2, ranges2 = strip_inline_span_tags("Alfa <s1>BETA gamma")
    assert clean2 == "Alfa BETA gamma"
    assert ranges2 == []

    # Interleaved markers -> cleaned, nothing applied.
    clean3, ranges3 = strip_inline_span_tags("Alfa <s1>BE<s2>TA</s1> gamma")
    assert "<s" not in clean3 and "</s" not in clean3
    assert ranges3 == []

    out = apply_span_dst_ranges(blk, "Alfa <s1>BETA</s1> gamma")
    assert out == "Alfa BETA gamma"
    assert blk.spans[1]["dst_start"] == 5 and blk.spans[1]["dst_end"] == 9

    # Broken response -> block degrades to its default main style without stray markers.
    blk2 = blk.model_copy(deep=True)
    out2 = apply_span_dst_ranges(blk2, "Alfa <s1>BETA gamma")
    assert out2 == "Alfa BETA gamma"
    assert all(s.get("dst_start") is None and s.get("dst_end") is None for s in blk2.spans)


def test_strip_hallucinated_keep_tokens_and_mixed_cjk_latin_font_harmony() -> None:
    """Hallucinated {{KEEP_n}} tokens are stripped, and mixed CJK+ASCII lines inherit CJK prose family."""
    from fidelpdf.ir.schema import BlockIR, BlockStyle, CharMap, ProtectedToken
    from fidelpdf.passes.pass3_layout import _build_lines_from_chars
    from fidelpdf.passes.pass6_translator import strip_unknown_keep_tokens, validate_translation_detail
    from fidelpdf.passes.pass7_typesetter import expand_display_tokens

    # 1. Source without {{KEEP_0}}: hallucinated token is stripped cleanly and passes validation.
    ok, norm, reason = validate_translation_detail(
        "小卖柜无人零售平台",
        "Plateforme de vente autonome {{KEEP_0}}",
        protected_tokens={},
    )
    assert ok is True, reason
    assert norm == "Plateforme de vente autonome"

    # Real {{KEEP_0}} in source is still strictly required and preserved.
    ok2, norm2, _ = validate_translation_detail(
        "升级 {{KEEP_0}} 系统",
        "Mise à niveau de {{KEEP_0}} {{KEEP_9}}",
        protected_tokens={"{{KEEP_0}}": ProtectedToken(text="EMPI6.X", kind="model")},
    )
    assert ok2 is True
    assert norm2 == "Mise à niveau de {{KEEP_0}}"
    assert strip_unknown_keep_tokens("Titre {{KEEP_0}}", "纯中文标题") == "Titre"

    # Render-level guard drops any orphan {{KEEP_n}} lacking a protected_tokens mapping.
    blk = BlockIR(
        id="p1_b17",
        src_bbox=[0.0, 0.0, 150.0, 16.0],
        layout_bbox=[0.0, 0.0, 150.0, 16.0],
        src_text="小卖柜无人零售平台",
        dst_text="Plateforme autonome {{KEEP_0}}",
        style=BlockStyle(font_family="sans", font_size=11.0),
    )
    rendered_txt = "".join(v for k, v in expand_display_tokens(blk, blk.dst_text or "") if k == "text").strip()
    assert "{{KEEP" not in rendered_txt
    assert rendered_txt == "Plateforme autonome"

    # 2. Mixed CJK sans + fallback ASCII serif ("3. 升级20多家卫宁6.X EMPI") resolves to "sans".
    sample = "3.升级20多家卫宁6.XEMPI"
    chars: list[CharMap] = []
    for idx, ch in enumerate(sample):
        is_cjk = "\u4e00" <= ch <= "\u9fff"
        chars.append(
            CharMap(
                char=ch,
                src_bbox=[30.0 + idx * 8.0, 100.0, 37.5 + idx * 8.0, 110.0],
                stream_id="main",
                op_index=0,
                elem_index=idx,
                code=ord(ch),
                advance_pt=8.0,
                font_name="AlibabaPuHuiTi" if is_cjk else "LiberationSerif",
                font_family="sans" if is_cjk else "serif",
                font_size=10.0,
                baseline_y=108.0,
            )
        )
    lines = _build_lines_from_chars(chars)
    assert len(lines) == 1
    assert lines[0].font_family == "sans"


def test_inline_row_flex_nudge_and_lockstep_row_push_down() -> None:
    """Flex header rows nudge unlocked right siblings without crossing icons, and rows push down in lockstep."""
    from fidelpdf.ir.schema import BlockIR, BlockStyle, ImageBlock, PageIR, PagePreflight
    from fidelpdf.passes.pass7_typesetter import typeset_page

    # Row 1 (y=100): upper paragraph that wraps into 3 lines and pushes Row 2 down.
    b_upper = BlockIR(
        id="p0_up",
        src_bbox=[30.0, 100.0, 180.0, 110.0],
        layout_bbox=[30.0, 100.0, 180.0, 110.0],
        src_text="2. 参与微服务架构设计",
        dst_text="2. Participation à la conception produit de l'architecture microservices Weining 60",
        style=BlockStyle(font_family="sans", font_size=10.0),
    )
    # Row 2 (y=124): [Company]  [Role]                  [Date]
    b_comp = BlockIR(
        id="p0_comp",
        src_bbox=[30.0, 124.0, 138.0, 135.0],
        layout_bbox=[30.0, 124.0, 155.0, 135.0],
        src_text="美的智能科技有限公司",
        dst_text="Midea Intelligent Technology Co., Ltd.",
        style=BlockStyle(font_family="sans", font_size=11.0, is_bold=True),
    )
    b_role = BlockIR(
        id="p0_role",
        src_bbox=[160.0, 123.99, 203.0, 135.0],
        layout_bbox=[160.0, 123.99, 203.0, 135.0],
        src_text="高级研发",
        dst_text="Développeur senior",
        style=BlockStyle(font_family="sans", font_size=11.0),
    )
    b_date = BlockIR(
        id="p0_date",
        src_bbox=[488.0, 124.4, 564.0, 133.5],
        layout_bbox=[488.0, 124.4, 564.0, 133.5],
        src_text="2021.04-2023.06",
        dst_text="2021.04-2023.06",
        style=BlockStyle(font_family="sans", font_size=9.5),
    )
    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[b_upper, b_comp, b_role, b_date],
    )
    typeset_page(page)
    # Lockstep push-down: Company, Role, and Date remain on the exact same horizontal row (~<=1pt delta)
    assert abs(b_comp.layout_bbox[1] - b_role.layout_bbox[1]) <= 1.0
    assert abs(b_comp.layout_bbox[1] - b_date.layout_bbox[1]) <= 1.0
    # Flex nudge: Role shifted right to make room for single-line Company at full size without touching Date
    assert len(b_comp.typeset_result.lines) == 1  # type: ignore[union-attr]
    assert len(b_role.typeset_result.lines) == 1  # type: ignore[union-attr]
    assert b_role.layout_bbox[0] >= b_comp.layout_bbox[2] + 8.0
    assert b_role.layout_bbox[2] <= b_date.layout_bbox[0] - 10.0

    # Icon guard: an inline 12x12pt icon between two blocks blocks sibling nudging across the icon.
    b_left = BlockIR(
        id="p0_l",
        src_bbox=[30.0, 72.0, 99.0, 82.0],
        layout_bbox=[30.0, 72.0, 100.5, 82.0],
        src_text="男 | 26岁",
        dst_text="Homme | Âge : 26 ans |",
        style=BlockStyle(font_family="sans", font_size=10.0),
    )
    b_phone = BlockIR(
        id="p0_ph",
        src_bbox=[121.0, 72.0, 185.0, 82.0],
        layout_bbox=[121.0, 72.0, 185.0, 82.0],
        src_text="18325379033",
        dst_text="18325379033",
        style=BlockStyle(font_family="sans", font_size=10.0),
    )
    icon_page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        image_blocks=[ImageBlock(id="p0_img1", bbox=[102.7, 71.2, 114.7, 83.2])],
        blocks=[b_left, b_phone],
    )
    typeset_page(icon_page)
    assert b_left.layout_bbox[2] <= 102.7
    assert b_phone.layout_bbox[0] == 121.0


