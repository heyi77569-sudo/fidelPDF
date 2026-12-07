"""Tests for Pass 3 (3-col XY-Cut, vector table grids), Pass 4 guard, and Pass 6 validator."""

from __future__ import annotations

from pathlib import Path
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
