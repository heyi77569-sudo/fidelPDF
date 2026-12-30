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


def test_fix072_uniform_colored_outer_ring_fixes_inverted_white_on_blue() -> None:
    import numpy as np
    from fidelpdf.vision.ocr_inpaint import _estimate_fg_bg_rgb

    # Solid blue banner (13, 144, 203) with tight bold white letters (248, 250, 251) filling >55% of box
    img = np.full((60, 120, 3), (13, 144, 203), dtype=np.uint8)
    img[15:45, 20:100] = (248, 250, 251)
    # Leave small blue gaps inside box
    img[22:38, 30:36] = (13, 144, 203)
    img[22:38, 60:66] = (13, 144, 203)
    fg, bg = _estimate_fg_bg_rgb(img, 18, 13, 102, 47)
    # Outer ring is solid blue -> bg must be blue, fg must be white (not inverted!)
    assert bg[2] > 180 and bg[0] < 40
    assert fg[0] > 220 and fg[1] > 220 and fg[2] > 220


def test_fix072_wispy_tall_cursive_signature_locked_but_bold_title_unlocked() -> None:
    # Tall wispy cursive signature ("JameASomple" h=80, dens=0.29 vs med h=39, med dens=0.44) -> locked
    assert _is_handwritten_signature_line(
        "JameASomple", 0.96, 80.0, 0.98, 39.0, False, fg_rgb=(102, 115, 120), dens=0.29, page_med_dens=0.44
    ) is True
    # All-caps bold printed title ("WASHINGTON" h=77, dens=0.52) -> NOT locked
    assert _is_handwritten_signature_line(
        "WASHINGTON", 1.00, 77.0, 0.98, 39.0, False, fg_rgb=(33, 76, 42), dens=0.52, page_med_dens=0.44
    ) is False


def test_fix073_solid_banner_no_vertical_split_and_card_column_not_centered() -> None:
    import numpy as np
    from types import SimpleNamespace
    from fidelpdf.ir.schema import BlockIR, BlockStyle
    from fidelpdf.passes.pass3_layout import _detect_centered_titles
    from fidelpdf.vision.ocr_inpaint import (
        _harmonize_ocr_font_sizes,
        _is_giant_decorative_emblem,
        _is_red_seal_box,
        _split_ocr_cands_by_vertical_rules,
    )

    # 1. Solid blue footer banner must NOT be sliced by _split_ocr_cands_by_vertical_rules
    rgb = np.full((300, 400, 3), 255, dtype=np.uint8)
    rgb[220:300, :] = (13, 144, 203)  # solid blue footer
    cands = [
        {
            "clean": "SEGURIDAD",
            "sc": 1.0,
            "px": (30, 240, 150, 265),
            "bbox": (30.0, 240.0, 150.0, 265.0),
            "h_true": 25.0,
            "fs": 12.8,
            "fg": (250, 250, 250),
            "bg": (13, 144, 203),
            "dens": 0.42,
            "rot": 0.0,
        }
    ]
    out = _split_ocr_cands_by_vertical_rules(cands, rgb, None, 1.0, 1.0, 400.0, 300.0, 72.0)
    assert [c["clean"] for c in out] == ["SEGURIDAD"]

    # 2. Left-aligned card column crossing page_w/2 must NOT be centered by _detect_centered_titles
    blks = [
        BlockIR(id="p0_b1", src_bbox=[158.0, 60.0, 280.0, 72.0], layout_bbox=[158.0, 60.0, 280.0, 72.0], raw_src_text="5. License No.", style=BlockStyle(font_size=9.5)),
        BlockIR(id="p0_b2", src_bbox=[158.0, 97.0, 246.0, 114.0], layout_bbox=[158.0, 97.0, 246.0, 114.0], raw_src_text="GUEVARA", style=BlockStyle(font_size=12.8)),
        BlockIR(id="p0_b3", src_bbox=[158.0, 153.0, 433.0, 170.0], layout_bbox=[158.0, 153.0, 433.0, 170.0], raw_src_text="MITRE 62-6A-LA ESMERALDA", style=BlockStyle(font_size=12.8)),
        BlockIR(id="p0_b4", src_bbox=[159.5, 186.0, 304.5, 198.0], layout_bbox=[159.5, 186.0, 304.5, 198.0], raw_src_text="3. Date of birth", style=BlockStyle(font_size=9.5)),
    ]
    _detect_centered_titles(blks, page_w=468.0)
    assert blks[3].style.align == "left"

    # 3. Distinct-color display title must NOT be crushed down to dark body font_size
    lines = [
        SimpleNamespace(text="Licencia Nacional de Conducir", font_size=18.4, fill_rgb=(5, 101, 174), bbox=[60.0, 10.0, 410.0, 33.0]),
        SimpleNamespace(text="GUEVARA", font_size=12.8, fill_rgb=(25, 20, 20), bbox=[158.0, 97.0, 246.0, 114.0]),
        SimpleNamespace(text="ANAVICTORIA", font_size=12.8, fill_rgb=(25, 20, 20), bbox=[158.0, 126.0, 279.0, 142.0]),
        SimpleNamespace(text="14 AGO 2016", font_size=12.8, fill_rgb=(25, 20, 20), bbox=[158.0, 226.0, 268.0, 242.0]),
        SimpleNamespace(text="99999999", font_size=12.8, fill_rgb=(25, 20, 20), bbox=[158.0, 69.0, 255.0, 85.0]),
    ]
    _harmonize_ocr_font_sizes(lines)
    assert lines[0].font_size == 18.4

    # 4. Giant decorative emblem ('囍') and circular red seal ('婚姻证件管理专用章') auto-lock
    assert _is_giant_decorative_emblem("囍", (500.0, 230.0, 720.0, 460.0)) is True
    assert _is_giant_decorative_emblem("A", (10.0, 10.0, 24.0, 26.0)) is False
    seal_img = np.full((260, 260, 3), 245, dtype=np.uint8)
    seal_img[60:72, 80:180] = (220, 50, 55)   # top red arc
    seal_img[190:202, 80:180] = (220, 50, 55)  # bottom red arc
    assert _is_red_seal_box(seal_img, 70, 120, 190, 150, (220, 60, 65), "婚姻证件管理专用章") is True


def test_fix089_ocr_bold_density_watermark_immune_and_no_median_inversion() -> None:
    import numpy as np
    from fidelpdf.passes.pass3_layout import _TextLine, _make_block
    from fidelpdf.vision.ocr_inpaint import (
        _compute_ocr_bold_threshold,
        _estimate_ink_density,
        _is_faint_watermark_line,
    )

    # 1. Identical thin text on pure white paper vs over a pale beige watermark must yield matching density.
    white_img = np.full((50, 140, 3), 254, dtype=np.uint8)
    wm_img = white_img.copy()
    wm_img[4:46, 8:132] = (228, 221, 190)  # pale beige watermark spanning full patch height
    for canvas in (white_img, wm_img):
        for x in range(16, 124, 7):
            canvas[16:32, x : x + 2] = (48, 48, 48)
    d_white = _estimate_ink_density(white_img, 4, 2, 136, 48, fg_rgb=(48, 48, 48), bg_rgb=(254, 254, 254))
    d_wm = _estimate_ink_density(wm_img, 4, 2, 136, 48, fg_rgb=(48, 48, 48), bg_rgb=(254, 254, 254))
    assert abs(d_white - d_wm) < 0.03

    # 2. Full-page dense scan (med=0.41) must NOT invert bold threshold below median (unlike old 0.40 cap).
    dense_page = [
        {"dens": 0.41, "fg": (50, 50, 50), "bg": (253, 253, 253), "clean": f"Regular clause line {i}"}
        for i in range(40)
    ]
    thr_full = _compute_ocr_bold_threshold(dense_page)
    assert thr_full > 0.45

    # Compact ID card (<30 lines, ~50% bold values + ~50% regular gray labels) still recovers bold values.
    id_card = [
        {"dens": 0.34, "fg": (108, 112, 116), "bg": (235, 238, 240), "clean": f"Label {i}"}
        for i in range(10)
    ] + [
        {"dens": 0.46, "fg": (25, 20, 20), "bg": (235, 238, 240), "clean": f"VALUE {i}"}
        for i in range(10)
    ]
    thr_card = _compute_ocr_bold_threshold(id_card)
    assert 0.38 < thr_card < 0.46

    # 3. Pale beige paper watermark ("PODERJU"/"SUPREMA") locks while dark gray text stays unlocked.
    assert _is_faint_watermark_line((228, 221, 190), (254, 253, 253), 340.0, 0.38) is True
    assert _is_faint_watermark_line((189, 167, 173), (208, 195, 196), 200.0, 0.04) is True
    assert _is_faint_watermark_line((112, 112, 112), (254, 254, 254), 340.0, 0.25) is False

    # 4. Multi-line OCR block uses character-weighted majority for is_bold rather than lines[0].
    lines = [
        _TextLine([], "First noisy line of paragraph", (40, 100, 300, 112), 110, 10.6, "", "sans", True, False, (50, 50, 50), None),
        _TextLine([], "Second regular line of the same paragraph", (40, 114, 300, 126), 124, 10.6, "", "sans", False, False, (50, 50, 50), None),
        _TextLine([], "Third regular line of the same paragraph", (40, 128, 300, 140), 138, 10.6, "", "sans", False, False, (50, 50, 50), None),
    ]
    blk = _make_block(0, 1, lines, 40.0, 300.0, None, 10.6)
    assert blk.style.is_bold is False


def test_syracuse_letterhead_watermark_align_and_cjk_institution_dnt() -> None:
    from fidelpdf.passes.pass2_parser import StreamGlyph, _PdfiumChar, _align_chars
    from fidelpdf.passes.pass3_layout import _TextLine, _detect_centered_titles, _make_block, _should_merge_lines
    from fidelpdf.passes.pass6_translator import _sanitize_do_not_translate

    # 1. 60pt diagonal watermark 'C' must NOT steal an 8pt body 'C' stream glyph in _align_chars
    wm_pc = _PdfiumChar("C", (70.0, 114.5, 130.3, 173.5), 173.0, 60.0, "Helvetica", "sans", False, False, 0, (200, 200, 200))
    body_pc = _PdfiumChar("C", (75.8, 167.5, 80.5, 172.8), 172.8, 8.0, "Courier-Bold", "mono", True, False, 0, (0, 0, 0))
    body_sg = StreamGlyph(
        stream_id="main", op_index=10, elem_index=0, code_index=0, bytes_per_char=1, code=67,
        unicode_guess="C", vx=76.0, vy=172.8, advance_pt=4.8, width_raw=600.0, em_scale=1000.0,
        font_key="/F1", font_name="Courier-Bold", font_size=8.0, tr=0, fill_rgb=(0, 0, 0),
        fill_cmyk=None, fill_alpha=1.0,
    )
    wm_sg = StreamGlyph(
        stream_id="main", op_index=2, elem_index=0, code_index=0, bytes_per_char=1, code=67,
        unicode_guess="C", vx=71.0, vy=173.0, advance_pt=40.0, width_raw=600.0, em_scale=1000.0,
        font_key="/F2", font_name="Helvetica", font_size=60.0, tr=0, fill_rgb=(180, 180, 180),
        fill_cmyk=None, fill_alpha=0.1,
    )
    aligned = _align_chars([wm_pc, body_pc], [wm_sg, body_sg])
    assert len(aligned) == 1
    assert aligned[0].font_size == 8.0
    assert aligned[0].src_bbox[3] - aligned[0].src_bbox[1] < 10.0

    # 2. Centered letterhead lines stay split; wrapped lowercase continuation centered title stays merged
    l1 = _TextLine([], "SYRACUSE UNIVERSITY", (213.1, 17.1, 400.8, 29.0), 28.0, 16.0, "", "sans", False, False, (0, 0, 0), None)
    l2 = _TextLine([], "Office of the Registrar", (226.7, 35.1, 381.4, 50.1), 49.0, 16.0, "", "sans", False, False, (0, 0, 0), None)
    l3 = _TextLine([], "Academic Transcript", (230.4, 53.3, 375.2, 68.0), 67.0, 16.0, "", "sans", False, False, (0, 0, 0), None)
    assert _should_merge_lines(l1, l2, 200.0, vr_label="doc_title") is False
    assert _should_merge_lines(l2, l3, 200.0, vr_label="doc_title") is False

    w1 = _TextLine([], "Real-Time Temporal Stereo Matching", (110.0, 40.0, 490.0, 56.0), 54.0, 16.0, "", "serif", True, False, (0, 0, 0), None)
    w2 = _TextLine([], "using Iterative Adaptive Support Weights", (95.0, 59.0, 505.0, 75.0), 73.0, 16.0, "", "serif", True, False, (0, 0, 0), None)
    assert _should_merge_lines(w1, w2, 420.0, vr_label="doc_title") is True

    # 3. 16pt centered title is NOT blocked by 8pt table cells sharing x0 below it
    hdr = _make_block(0, 1, [l1], 213.1, 400.8, None, 10.0)
    hdr.block_type = "title"
    cell1 = _make_block(0, 2, [_TextLine([], "CIS600 3.0 A", (212.7, 176.0, 271.4, 182.0), 181.0, 8.0, "", "mono", False, False, (0, 0, 0), None)], 212.7, 271.4, None, 10.0)
    cell2 = _make_block(0, 3, [_TextLine([], "CIS655 3.0 A", (212.7, 185.0, 271.4, 191.0), 190.0, 8.0, "", "mono", False, False, (0, 0, 0), None)], 212.7, 271.4, None, 10.0)
    _detect_centered_titles([hdr, cell1, cell2], 612.0)
    assert hdr.style.align == "center"

    # 4. CJK DNT drops translatable institutional names while preserving brands/models
    doc_txt = "Syracuse University Office of the Registrar DJI Mavic 4 Pro USB-C"
    dnt_zh = _sanitize_do_not_translate(["Syracuse University", "University Registrar", "DJI Mavic 4 Pro", "USB-C"], doc_txt, None, target_lang="zh")
    assert "Syracuse University" not in dnt_zh
    assert "University Registrar" not in dnt_zh
    assert "DJI Mavic 4 Pro" in dnt_zh and "USB-C" in dnt_zh
