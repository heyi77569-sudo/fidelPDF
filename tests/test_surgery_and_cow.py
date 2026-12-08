"""Tests for Pass 2 + Pass 5 -Width zero-displacement, zero Tr=3 ghosts, and CoW isolation."""

from __future__ import annotations

from pathlib import Path
import pikepdf
import pypdfium2 as pdfium

from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.passes.pass0_gatekeeper import run_pass0_gatekeeper
from fidelpdf.passes.pass2_parser import parse_page_stream_and_layout
from fidelpdf.passes.pass5_clean_base import _apply_deletions_to_stream
from fidelpdf.ir.schema import StreamOpRef, TJSliceItem
from fidelpdf.pipeline import FidelPDFEngine


def test_tj_partial_glyph_delete_zero_displacement(tmp_path: Path, make_tj_kerning_pdf) -> None:
    pdf_path = make_tj_kerning_pdf()
    with pikepdf.open(pdf_path) as pike_pdf:
        doc = pdfium.PdfDocument(str(pdf_path))
        p_page = doc[0]
        chars, _ = parse_page_stream_and_layout(pike_pdf.pages[0], p_page, (0, 0, 595, 842), 0)
        # Collect before-X positions of trailing 'KEEP' characters
        before_keep = [(c.char, c.src_bbox[0]) for c in chars if c.char in ("K", "E", "P")]
        assert len(before_keep) == 4

        # Delete 'ergone computer' glyphs while leaving ' KEEP' untouched in the same TJ array
        del_items = [
            TJSliceItem(
                elem_index=c.elem_index,
                code_index=c.code_index,
                bytes_per_char=c.bytes_per_char,
                code=c.code,
                width_raw=c.width_raw,
                em_scale=c.em_scale,
            )
            for c in chars
            if c.op_index >= 0 and c.char not in ("K", "E", "P") and c.elem_index < chars[-4].elem_index
        ]
        op_idx = chars[0].op_index
        new_bytes = _apply_deletions_to_stream(pike_pdf.pages[0], {op_idx: del_items})
        assert new_bytes is not None
        assert b"Tr" not in new_bytes  # Zero Tr=3 ghost character hacks!
        pike_pdf.pages[0].Contents = pike_pdf.make_stream(new_bytes)
        out_p = tmp_path / "deleted.pdf"
        pike_pdf.save(out_p)
        p_page.close()
        doc.close()

    doc2 = pdfium.PdfDocument(str(out_p))
    tp = doc2[0].get_textpage()
    extracted = tp.get_text_range().strip()
    assert extracted == "KEEP", f"Expected zero ghost text, got {extracted!r}"
    after_keep = []
    for i in range(tp.count_chars()):
        ch = chr(tp.get_text_range(i, 1)[0] if False else 0)
    # Use raw get_charbox on remaining non-space characters
    with pikepdf.open(out_p) as p2:
        chars2, _ = parse_page_stream_and_layout(p2.pages[0], doc2[0], (0, 0, 595, 842), 0)
    after_keep = [(c.char, c.src_bbox[0]) for c in chars2 if c.char in ("K", "E", "P")]
    doc2.close()
    assert len(after_keep) == 4
    for (c1, x1), (c2, x2) in zip(before_keep, after_keep):
        assert c1 == c2
        assert abs(x1 - x2) < 0.05, f"Glyph {c1} displaced: {x1} -> {x2}"


def test_shared_form_xobject_cow_on_partial_pages(tmp_path: Path, make_shared_xobj_pdf) -> None:
    pdf_path = make_shared_xobj_pdf()
    ws_dir = tmp_path / "ws_cow"
    engine = FidelPDFEngine()
    engine.parse(pdf_path, ws_dir, pages_spec="1")  # Only translate page 1 (0-based 0), keep page 2!

    clean_pdf = JobWorkspace(ws_dir).shared_clean_base_path
    doc = pdfium.PdfDocument(str(clean_pdf))
    p0_txt = doc[0].get_textpage().get_text_range()
    p1_txt = doc[1].get_textpage().get_text_range()
    doc.close()
    # Page 0 shared header was stripped; Page 1 (out_of_range_bypass) MUST retain Shared Header Text!
    assert "Shared Header Text" not in p0_txt
    assert "Shared Header Text" in p1_txt
    assert "Page One Body" in p1_txt


def test_multilang_cow_lock_restore_isolation(tmp_path: Path, make_sample_pdf) -> None:
    src = make_sample_pdf()
    ws_dir = tmp_path / "ws_ml"
    engine = FidelPDFEngine()
    engine.translate_pdf(src, tmp_path / "out_zh.pdf", ws_dir, dst_lang="zh", provider_name="mock")

    # Derive German too from same base_ir
    from fidelpdf.pipeline import build_provider
    engine.translate_lang(ws_dir, "de", build_provider("mock", "de"))

    ws = JobWorkspace(ws_dir)
    ir_zh = ws.load_lang_ir("zh")
    first_blk_id = ir_zh.pages[0].blocks[0].id
    patch_res = engine.patch_ir(ws_dir, "zh", ir_zh.ir_revision, [{"id": first_blk_id, "locked": True}])
    assert patch_res["base_pdf_updated"] is True
    assert patch_res["clean_base_pdf"] == "clean_base_zh.pdf"
    assert ws.lang_clean_base_path("zh").is_file()

    # Shared clean_base.pdf & ir_de.json remain untouched (stripped)
    doc_shared = pdfium.PdfDocument(str(ws.shared_clean_base_path))
    assert "XR-900 Industrial Manual" not in doc_shared[0].get_textpage().get_text_range()
    doc_shared.close()

    # zh clean_base_zh.pdf restored original glyphs for the locked block!
    doc_zh = pdfium.PdfDocument(str(ws.lang_clean_base_path("zh")))
    assert "XR-900 Industrial Manual" in doc_zh[0].get_textpage().get_text_range()
    doc_zh.close()



def test_faux_bold_stroked_glyph_outlines_stripped_preserving_icons(tmp_path: Path) -> None:
    """Faux-bold vector glyph outlines (WPS/Word) are neutralized while icons/triangles stay intact."""
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    page["/Resources"] = pikepdf.Dictionary(
        {"/Font": pikepdf.Dictionary({"/F1": pikepdf.Dictionary({"/Type": pikepdf.Name("/Font"), "/Subtype": pikepdf.Name("/Type1"), "/BaseFont": pikepdf.Name("/Helvetica")})})}
    )

    # Emulate WPS faux-bold heading at visual y ~ 120 (PDF y ~ 722): text + 18 complex stroked paths + 1 4-seg path
    parts: list[str] = [
        "q 1 0 0 1 0 0 cm BT /F1 18 Tf 1 0 0 1 64 720 Tm (Product Information) Tj ET Q",
        "0.5 w",
    ]
    for k in range(18):
        gx = 65.0 + k * 8.0
        parts.append(
            f"{gx:.1f} 720 m {gx+1:.1f} 725 {gx+3:.1f} 730 {gx+5:.1f} 732 c "
            f"{gx+6:.1f} 730 {gx+6:.1f} 724 {gx+5:.1f} 720 c "
            f"{gx+4:.1f} 720 l {gx+3:.1f} 724 l {gx+1:.1f} 724 l {gx:.1f} 720 l S"
        )
    # 4-segment simple faux-bold path inside the heading bbox (like a hyphen/stroke)
    parts.append("128 725 m 134 725 l 134 726 l 128 726 l 128 725 l S")

    # Normal warning text + warning triangle icon (only 3 segments -> must NOT be stripped!)
    parts.append("BT /F1 9 Tf 1 0 0 1 64 600 Tm (! Danger ahead) Tj ET")
    parts.append("64 600 m 68 608 l 72 600 l 64 600 l S")

    page.Contents = pdf.make_stream("\n".join(parts).encode("latin-1"))
    src_pdf = tmp_path / "faux_bold.pdf"
    pdf.save(src_pdf)

    ws_dir = tmp_path / "ws_fb"
    engine = FidelPDFEngine()
    base_ir = engine.parse(src_pdf, ws_dir)
    p0 = base_ir.pages[0]

    heading = next(b for b in p0.blocks if "Product Information" in b.src_text)
    danger = next(b for b in p0.blocks if "Danger" in b.src_text)
    assert heading.style.is_bold is True
    assert danger.style.is_bold is False

    # Inspect clean_base.pdf operators: heading stroked paths became 'n', warning triangle 'S' remains!
    with pikepdf.open(ws_dir / "clean_base.pdf") as cb:
        ops = list(pikepdf.parse_content_stream(cb.pages[0]))
        s_ops = [idx for idx, inst in enumerate(ops) if str(inst.operator) == "S"]
        n_ops = [idx for idx, inst in enumerate(ops) if str(inst.operator) == "n"]
        assert len(n_ops) == 19
        assert len(s_ops) == 1  # warning triangle preserved!

    # Locking heading restores both its text and stroked paths in single-page rebuild
    ws = JobWorkspace(ws_dir)
    ws.save_lang_ir("zh", base_ir.model_copy(update={"ir_kind": "derived_translation"}))
    patch_res = engine.patch_ir(ws_dir, "zh", base_ir.ir_revision, [{"id": heading.id, "locked": True}])
    assert patch_res["base_pdf_updated"] is True
    with pikepdf.open(ws.lang_clean_base_path("zh")) as cb_zh:
        ops_zh = list(pikepdf.parse_content_stream(cb_zh.pages[0]))
        s_ops_zh = [idx for idx, inst in enumerate(ops_zh) if str(inst.operator) == "S"]
        assert len(s_ops_zh) == 20  # 19 heading strokes + 1 warning triangle restored



def test_type3_fractional_widths_and_tj_spec_zero_ghost(tmp_path: Path) -> None:
    """Type3 fractional /Widths and TJ /1000 kerning must align all glyphs with zero ghost text."""
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))

    # Minimal /Type3 font with /FontMatrix [1 0 0 1 0 0], fractional widths [0.561, ...], and ToUnicode "ABCDE"
    cmap = (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def "
        "/CMapName /Adobe-Identity-UCS def /CMapType 2 def "
        "1 begincodespacerange <00> <FF> endcodespacerange "
        "5 beginbfchar <01> <0041> <02> <0042> <03> <0043> <04> <0044> <05> <0045> endbfchar "
        "endcmap CMapName currentdict /CMap defineresource pop end end"
    ).encode("ascii")
    g_procs = {}
    for gname in ("g1", "g2", "g3", "g4", "g5"):
        gs = pdf.make_stream(b"0.55 0 0 0 0.55 0.7 d1 0.05 0 0.45 0.7 re f")
        g_procs[f"/{gname}"] = gs

    t3 = pikepdf.Dictionary(
        {
            "/Type": pikepdf.Name("/Font"),
            "/Subtype": pikepdf.Name("/Type3"),
            "/FontBBox": pikepdf.Array([0, 0, 1, 1]),
            "/FontMatrix": pikepdf.Array([1, 0, 0, 1, 0, 0]),
            "/CharProcs": pikepdf.Dictionary(g_procs),
            "/Encoding": pikepdf.Dictionary(
                {
                    "/Type": pikepdf.Name("/Encoding"),
                    "/Differences": pikepdf.Array([1, pikepdf.Name("/g1"), pikepdf.Name("/g2"), pikepdf.Name("/g3"), pikepdf.Name("/g4"), pikepdf.Name("/g5")]),
                }
            ),
            "/FirstChar": 1,
            "/LastChar": 5,
            "/Widths": pikepdf.Array([0.561, 0.512, 0.498, 0.531, 0.511]),
            "/ToUnicode": pdf.make_stream(cmap),
        }
    )
    page["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/T3_0": t3})})
    page.Contents = pdf.make_stream(b"BT /T3_0 1 Tf 24 0 0 24 60 720 Tm [<01> 35.2 <0203> 18.5 <0405>] TJ ET")
    src = tmp_path / "type3.pdf"
    pdf.save(src)

    ws_dir = tmp_path / "ws_t3"
    ir = FidelPDFEngine().parse(src, ws_dir)
    assert len(ir.pages[0].blocks) >= 1
    assert any("ABCDE" in b.src_text for b in ir.pages[0].blocks)

    doc = pdfium.PdfDocument(str(ws_dir / "clean_base.pdf"))
    rem = doc[0].get_textpage().get_text_range().strip()
    doc.close()
    assert rem == "", f"Ghost Type3 text remained: {rem!r}"


def test_double_strike_faux_bold_inside_form_xobject_zero_ghost(tmp_path: Path) -> None:
    """Double-strike faux-bold text (2 offset Tj strikes inside /Fm0) strips both strikes & sets is_bold=True."""
    pdf = pikepdf.Pdf.new()
    font = pikepdf.Dictionary({"/Type": pikepdf.Name("/Font"), "/Subtype": pikepdf.Name("/Type1"), "/BaseFont": pikepdf.Name("/Helvetica")})
    form = pdf.make_stream(
        b"BT /F1 14 Tf 1 0 0 1 60 740 Tm (Educational Guide) Tj 1 0 0 1 60.18 740 Tm (Educational Guide) Tj ET\n"
    )
    form["/Type"] = pikepdf.Name("/XObject")
    form["/Subtype"] = pikepdf.Name("/Form")
    form["/BBox"] = pikepdf.Array([0, 0, 595, 842])
    form["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})

    p = pdf.add_blank_page(page_size=(595, 842))
    p["/Resources"] = pikepdf.Dictionary({"/XObject": pikepdf.Dictionary({"/Fm0": form})})
    p.Contents = pdf.make_stream(b"/Fm0 Do\n")
    src = tmp_path / "double_strike.pdf"
    pdf.save(src)

    ws_dir = tmp_path / "ws_ds"
    ir = FidelPDFEngine().parse(src, ws_dir)
    blk = next(b for b in ir.pages[0].blocks if "Educational Guide" in b.src_text)
    assert blk.style.is_bold is True

    doc = pdfium.PdfDocument(str(ws_dir / "clean_base.pdf"))
    rem = doc[0].get_textpage().get_text_range().strip()
    doc.close()
    assert rem == "", f"Ghost second strike remained: {rem!r}"



def test_hollow_type3_filled_outline_erased_and_color_recovered(tmp_path: Path) -> None:
    """Hollow d1-only Type3 text erases matching 12+ seg filled outline paths, keeps cards, and recovers color."""
    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))

    cmap = (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def "
        "/CMapName /Adobe-Identity-UCS def /CMapType 2 def "
        "1 begincodespacerange <00> <FF> endcodespacerange "
        "5 beginbfchar <01> <0048> <02> <0065> <03> <006C> <04> <006F> <05> <0021> endbfchar "
        "endcmap CMapName currentdict /CMap defineresource pop end end"
    ).encode("ascii")
    # Hollow CharProcs: ONLY d1 metrics, NO f/S/B paint ops!
    g_procs = {f"/g{i}": pdf.make_stream(b"0.55 0 0 0 0.55 0.7 d1\n") for i in range(1, 6)}
    t3 = pikepdf.Dictionary(
        {
            "/Type": pikepdf.Name("/Font"),
            "/Subtype": pikepdf.Name("/Type3"),
            "/FontBBox": pikepdf.Array([0, 0, 1, 1]),
            "/FontMatrix": pikepdf.Array([1, 0, 0, 1, 0, 0]),
            "/CharProcs": pikepdf.Dictionary(g_procs),
            "/Encoding": pikepdf.Dictionary(
                {"/Type": pikepdf.Name("/Encoding"), "/Differences": pikepdf.Array([1] + [pikepdf.Name(f"/g{i}") for i in range(1, 6)])}
            ),
            "/FirstChar": 1,
            "/LastChar": 5,
            "/Widths": pikepdf.Array([0.55, 0.55, 0.55, 0.55, 0.55]),
            "/ToUnicode": pdf.make_stream(cmap),
        }
    )
    page["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/T3_0": t3})})

    # Large rounded gray card (only 8 segments) MUST survive; green 14-seg glyph outline inside text bbox MUST neutralize + set color
    card_ops = (
        "0.95 0.96 0.97 rg 40 650 m 520 650 l 530 660 530 660 530 670 c "
        "530 780 l 520 790 520 790 510 790 c 50 790 l 40 780 40 780 40 770 c 40 660 l h f\n"
    )
    text_ops = "BT /T3_0 1 Tf 24 0 0 24 60 720 Tm <010203030405> Tj ET\n"
    curve_segs = " ".join(f"{62 + i * 4} {722 + (i % 2) * 14} l" for i in range(1, 15))
    glyph_outline_ops = f"0.118 0.557 0.243 scn 62 722 m {curve_segs} h f\n"
    page.Contents = pdf.make_stream((card_ops + text_ops + glyph_outline_ops).encode("ascii"))

    src = tmp_path / "hollow_t3.pdf"
    pdf.save(src)
    ws_dir = tmp_path / "ws_ht3"
    ir = FidelPDFEngine().parse(src, ws_dir)
    blk = next(b for b in ir.pages[0].blocks if "Hello!" in b.src_text)
    assert blk.style.color_rgb == [30, 142, 62]

    with pikepdf.open(ws_dir / "clean_base.pdf") as cb:
        ops = list(pikepdf.parse_content_stream(cb.pages[0]))
        assert sum(1 for o in ops if str(o.operator) == "f") == 1  # card preserved
        assert sum(1 for o in ops if str(o.operator) == "n") == 1  # glyph outline neutralized


def test_inline_text_underlines_stripped_preserving_dividers_and_table_borders(tmp_path: Path) -> None:
    """Pass 5 removes inline/hyperlink underlines inside unlocked text while keeping dividers & table borders."""
    import io
    from PIL import Image
    from fidelpdf.pdfium_guard import render_page_png

    pdf = pikepdf.Pdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    page["/Resources"] = pikepdf.Dictionary(
        {
            "/Font": pikepdf.Dictionary(
                {
                    "/F1": pikepdf.Dictionary(
                        {
                            "/Type": pikepdf.Name("/Font"),
                            "/Subtype": pikepdf.Name("/Type1"),
                            "/BaseFont": pikepdf.Name("/Helvetica"),
                        }
                    )
                }
            )
        }
    )
    cmds = [
        "BT /F1 14 Tf 72 760 Td (Education Background) Tj ET",
        "0 0 0 rg 72 754 451 1 re f",
        "BT /F1 12 Tf 72 700 Td (This article does not replace the official contest rules.) Tj ET",
        "0 0 0 rg 140 698 130 0.8 re f",
        "BT /F1 12 Tf 72 682 Td (Please visit www.mcmcontest.org for official registration instructions.) Tj ET",
        "0 0 1 RG 0.8 w 140 680 m 260 680 l S",
        "0 0 0 RG 0.8 w 72 620 m 500 620 l S 72 590 m 500 590 l S 72 560 m 500 560 l S",
        "72 560 m 72 620 l S 286 560 m 286 620 l S 500 560 m 500 620 l S",
        "BT /F1 10 Tf 82 602 Td (Col A) Tj ET",
        "BT /F1 10 Tf 296 602 Td (Col B) Tj ET",
        "BT /F1 10 Tf 82 572 Td (Val 1) Tj ET",
        "BT /F1 10 Tf 296 572 Td (Val 2) Tj ET",
    ]
    page.Contents = pdf.make_stream("\n".join(cmds).encode("ascii"))

    src = tmp_path / "underlines.pdf"
    pdf.save(src)
    ws_dir = tmp_path / "ws_underlines"
    ir = FidelPDFEngine().parse(src, ws_dir)

    p0 = ir.pages[0]
    assert any(abs(hd[1] - 87.5) < 2.0 and hd[2] - hd[0] > 400 for hd in p0.h_dividers)
    assert all(abs(hd[1] - 143.6) > 2.0 for hd in p0.h_dividers)

    png = render_page_png(ws_dir / "clean_base.pdf", 0, scale=2.0)
    img = Image.open(io.BytesIO(png)).convert("RGB")

    def _min_channel(x0: float, y0: float, x1: float, y1: float) -> int:
        crop = img.crop((int(x0 * 2), int(y0 * 2), int(x1 * 2), int(y1 * 2)))
        extrema = crop.getextrema()
        return min(lo for lo, _hi in extrema)

    # Inline black + blue underlines inside unlocked paragraph must be completely stripped
    assert _min_channel(142, 141, 268, 146) >= 250
    assert _min_channel(142, 160, 258, 165) >= 250
    # Section divider below heading and table horizontal borders must stay intact
    assert _min_channel(74, 85, 520, 91) < 100
    assert _min_channel(74, 219, 498, 225) < 100
    assert _min_channel(74, 249, 498, 255) < 100
    assert _min_channel(74, 279, 498, 285) < 100
