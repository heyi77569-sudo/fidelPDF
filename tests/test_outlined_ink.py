"""Artwork-encoded (vector-outlined) copy erasure — synthetic fixtures only.

Coverage map (review findings, see docs/GHOST_ROOT_CAUSE_OUTLINED_TEXT.md):
  * detection requires BOTH path density and a non-painting text signal, and walks into Forms;
  * path state machine: `n` ends a path, W/W* protects every subpath, new m/re split subpaths,
    only geometry is voided (interleaved colour operators survive), per-group mixed_paths;
  * only Form XObjects are opened (images are not), and no CoW resolve happens when nothing drops;
  * pixel gate is per block (a stripped heading cannot mask an untouched body block);
  * gate failure falls back to raster inpaint and flips the page to ocr_inpainted.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pikepdf

from fidelpdf.ir.schema import BlockIR, BlockStyle, PageIR
from fidelpdf.passes.outlined_ink import (
    InkEraseStats,
    count_glyph_subpaths,
    erase_page_ink,
    ink_erase_gate_pages,
    inspect_page_ink,
)
from fidelpdf.passes.pass5_clean_base import run_pass5_clean_base

PAGE_W, PAGE_H = 612.0, 792.0
# visual band of the strippable block: pdf y 668..750 -> visual y 42..124
BLOCK_BOX = [95.0, 38.0, 268.0, 128.0]


def _glyph(x: float, y: float, w: float = 6.0, h: float = 10.0) -> str:
    return f"{x:g} {y:g} m {x + w:g} {y:g} l {x + w:g} {y + h:g} l {x:g} {y + h:g} h "


def _grid(count: int, x0: float, y0: float, step_x: float, step_y: float, per_row: int) -> str:
    """One compound fill over `count` glyph boxes — how an export tool writes outlined copy."""
    paths = "".join(_glyph(x0 + (i % per_row) * step_x, y0 - (i // per_row) * step_y) for i in range(count))
    return paths + "0 0 0 rg f "


def _form_resolver(page: Any):
    """Writable-resolver for tests: walk page -> XObject streams by path ("main/Fm0[/Fm1...]")."""

    def _resolve(path: str):
        node = page
        for name in path.split("/")[1:]:
            res = node.get("/Resources")
            if not isinstance(res, pikepdf.Dictionary):
                return None
            xo = res.get("/XObject")
            if not isinstance(xo, pikepdf.Dictionary):
                return None
            node = xo.get(pikepdf.Name("/" + name))
            if node is None:
                return None
        return node

    return _resolve


def _hollow_t3(pdf: pikepdf.Pdf, tag: str = "T3_0") -> pikepdf.Dictionary:
    """Type3 whose CharProcs only carry d0 metrics: its text layer paints nothing."""
    procs = pikepdf.Dictionary()
    widths = []
    for i in range(6):
        stream = pdf.make_stream(f"{600 + i * 10} 0 d0\n".encode())
        procs[pikepdf.Name(f"/C{i}")] = pdf.make_indirect(stream)
        widths.append(620 + i * 10)
    return pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type3"),
                "/Name": pikepdf.Name(f"/{tag}"),
                "/FontBBox": pikepdf.Array([0, 0, 620, 750]),
                "/FontMatrix": pikepdf.Array([0.001, 0, 0, 0.001, 0, 0]),
                "/CharProcs": procs,
                "/Encoding": pikepdf.Dictionary(
                    {
                        "/Type": pikepdf.Name("/Encoding"),
                        "/Differences": pikepdf.Array([0, pikepdf.Name("/C0"), pikepdf.Name("/C1"),
                                                        pikepdf.Name("/C2"), pikepdf.Name("/C3"),
                                                        pikepdf.Name("/C4"), pikepdf.Name("/C5")]),
                    }
                ),
                "/FirstChar": 48,
                "/LastChar": 53,
                "/Widths": pikepdf.Array(widths),
                "/Resources": pikepdf.Dictionary(),
            }
        )
    )


def _page_ir(chars: int = 120) -> PageIR:
    blk = BlockIR(
        id="b1", src_bbox=list(BLOCK_BOX), layout_bbox=list(BLOCK_BOX),
        src_text="A" * chars, style=BlockStyle(font_size=12.0),
    )
    locked = BlockIR(
        id="b2", src_bbox=[540.0, 720.0, 600.0, 760.0], layout_bbox=[540.0, 720.0, 600.0, 760.0],
        src_text="50", style=BlockStyle(font_size=10.0), base_locked=True, locked=True,
    )
    return PageIR(
        page_index=0, width=PAGE_W, height=PAGE_H,
        media_box=[0.0, 0.0, PAGE_W, PAGE_H], crop_box=[0.0, 0.0, PAGE_W, PAGE_H],
        blocks=[blk, locked],
    )


def _make_pdf(
    main_content: str,
    *,
    hollow_main: bool = True,
    forms: dict[str, dict[str, Any]] | None = None,
) -> pikepdf.Pdf:
    """Build a one-page PDF. `forms[name]` = {"content": str, "hollow": bool, "matrix": [6]}."""
    pdf = pikepdf.Pdf.new()
    pdf.add_blank_page(page_size=(int(PAGE_W), int(PAGE_H)))
    page = pdf.pages[0]
    page.Contents = pdf.make_stream(main_content.encode())
    resources = pikepdf.Dictionary()
    if hollow_main:
        resources["/Font"] = pikepdf.Dictionary({"/T3_0": _hollow_t3(pdf)})
    if forms:
        xobjects = pikepdf.Dictionary()
        for name, spec in forms.items():
            form = pdf.make_stream(spec["content"].encode())
            form["/Type"] = pikepdf.Name("/XObject")
            form["/Subtype"] = pikepdf.Name("/Form")
            form["/BBox"] = pikepdf.Array([0, 0, PAGE_W, PAGE_H])
            if spec.get("matrix"):
                form["/Matrix"] = pikepdf.Array(spec["matrix"])
            fres = pikepdf.Dictionary()
            if spec.get("hollow"):
                fres["/Font"] = pikepdf.Dictionary({"/T3_0": _hollow_t3(pdf)})
            form["/Resources"] = fres
            xobjects["/" + name] = pdf.make_indirect(form)
        resources["/XObject"] = xobjects
    page["/Resources"] = resources
    return pdf


# ======================================================================================
# Detection
# ======================================================================================


def test_detector_needs_both_density_and_nonpainting_text():
    # outlines only, text is absent -> not enough evidence
    with _make_pdf(_grid(140, 100.0, 740.0, 8.0, 12.0, 20), hollow_main=False) as pdf:
        scan = inspect_page_ink(pdf.pages[0], _page_ir())
        assert scan.candidate is False
        assert scan.hollow_used is False
        assert scan.subpaths == 140
    # dense paths + hollow Type3 show-text -> candidate
    body = _grid(140, 100.0, 740.0, 8.0, 12.0, 20) + "BT /T3_0 10 Tf 100 700 Td (012345) Tj ET"
    with _make_pdf(body) as pdf:
        scan = inspect_page_ink(pdf.pages[0], _page_ir())
        assert scan.candidate is True
        assert scan.hollow_used is True
        assert scan.invisible_show_ops == 1
    # same page but text drawn with a real (non-hollow) font: must not be treated as outlined copy
    with _make_pdf(_grid(140, 100.0, 740.0, 8.0, 12.0, 20), hollow_main=False) as pdf:
        pdf.pages[0]["/Resources"]["/Font"] = pikepdf.Dictionary({
            "/Helvetica": pdf.make_indirect(pikepdf.Dictionary({
                "/Type": pikepdf.Name("/Font"), "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
            }))
        })
        pdf.pages[0].Contents = pdf.make_stream((body.replace("/T3_0", "/Helvetica")).encode())
        scan = inspect_page_ink(pdf.pages[0], _page_ir())
        assert scan.candidate is False and scan.hollow_used is False


def test_detector_walks_into_form_xobject_with_its_own_hollow_font():
    """P0 regression: p10-style page = 8 ops in main, all outlined copy inside /Fm0."""
    form_body = _grid(140, 100.0, 740.0, 8.0, 12.0, 20) + "BT /T3_0 10 Tf 100 700 Td (012345) Tj ET"
    with _make_pdf("q /Fm0 Do Q", hollow_main=False, forms={"Fm0": {"content": form_body, "hollow": True}}) as pdf:
        page = pdf.pages[0]
        assert len(list(pikepdf.parse_content_stream(page))) == 3
        scan = inspect_page_ink(page, _page_ir())
        assert scan.candidate is True
        assert scan.streams == 2
        assert scan.invisible_show_ops == 1
        assert scan.subpaths == 140


def test_detector_counts_invisible_text_render_mode_in_form():
    form_body = _grid(140, 100.0, 740.0, 8.0, 12.0, 20) + "BT 3 Tr /T3_0 10 Tf 100 700 Td (012345) Tj ET"
    with _make_pdf("q /Fm0 Do Q", hollow_main=False, forms={"Fm0": {"content": form_body, "hollow": True}}) as pdf:
        scan = inspect_page_ink(pdf.pages[0], _page_ir())
        assert scan.candidate is True  # Tr 3 marks the text layer invisible even without hollow Type3


# ======================================================================================
# State machine
# ======================================================================================


def _stats(stream: str, *, forms: dict[str, Any] | None = None, hollow: bool = False) -> InkEraseStats:
    with _make_pdf(stream, hollow_main=hollow, forms=forms) as pdf:
        return erase_page_ink(pdf, pdf.pages[0], _page_ir(), lambda _p: None)


def test_n_flushes_pending_and_does_not_leak_into_next_paint():
    # a clip path terminated by `n`, then an unrelated fill: the clip must stay, the fill is separate
    body = "100 720 20 20 re 200 720 20 20 re W n 50 50 6 10 re f "
    stats = _stats(body)
    assert stats.kept_clip == 2
    assert stats.mixed_paths == 0
    # faux-bold neutralised paint (`n`) between two glyph groups must not merge the groups either
    body = _grid(2, 100.0, 740.0, 8.0, 12.0, 2).replace("f", "n") + _grid(2, 120.0, 740.0, 8.0, 12.0, 2)
    stats = _stats(body)
    assert stats.subpaths == 4 and stats.dropped == 4


def test_clip_protects_every_subpath_of_a_compound_path():
    body = "100 720 m 110 720 l 110 730 l 100 730 l h 200 720 m 210 720 l 210 730 l 200 730 l h W n "
    stats = _stats(body)
    assert stats.kept_clip == 2 and stats.dropped == 0
    assert stats.subpaths == 2


def test_new_m_and_re_start_new_subpaths():
    # an open glyph-ish subpath followed by `re` (rect) must not swallow the rectangle
    body = "100 740 m 106 750 l 110 740 6 10 re f "
    stats = _stats(body)
    assert stats.subpaths == 2
    assert stats.dropped == 1      # the open triangle inside the block
    assert stats.kept_rect == 1    # the rectangle is preserved
    body = "100 740 m 106 740 l 106 750 l 100 750 l 120 740 m 126 740 l 126 750 l 120 750 l h f "
    stats = _stats(body)
    assert stats.subpaths == 2 and stats.dropped == 2


def test_only_geometry_is_voided_colour_state_interleaved_survives():
    body = "100 740 m 0 0 1 rg 106 740 l 100 740 l h f "
    with _make_pdf(body) as pdf:
        erase_page_ink(pdf, pdf.pages[0], _page_ir(), lambda _p: None)
        raw = pdf.pages[0].Contents.read_bytes().decode()
        assert "0 0 1 rg" in raw
        assert "100 740 m" not in raw and "106 740 l" not in raw


def test_mixed_paths_is_per_group_not_cumulative():
    inside = "100 740 m 106 740 l 106 750 l 100 750 l h "
    outside = "560 60 m 566 60 l 566 70 l 560 70 l h "
    body = f"0 0 0 rg {inside} {outside} f " * 2
    stats = _stats(body)
    assert stats.subpaths == 4 and stats.dropped == 2
    assert stats.mixed_paths == 2  # one mixed group per fill, not a running total


def test_image_xobject_is_never_opened_as_a_content_stream():
    """p15-style page: /Im0 Image beside /Fm0 Form. The image Do must be ignored, not parsed."""
    form_body = _grid(140, 100.0, 740.0, 8.0, 12.0, 20) + "BT /T3_0 10 Tf 100 700 Td (012345) Tj ET"
    with _make_pdf("q /Fm0 Do Q", hollow_main=False, forms={"Fm0": {"content": form_body, "hollow": True}}) as pdf:
        page = pdf.pages[0]
        img = pdf.make_stream(b"\xff\xd8\xff\xd9")
        img["/Type"] = pikepdf.Name("/XObject"); img["/Subtype"] = pikepdf.Name("/Image")
        img["/Width"] = 2; img["/Height"] = 2; img["/ColorSpace"] = pikepdf.Name("/DeviceRGB"); img["/BitsPerComponent"] = 8
        page["/Resources"]["/XObject"]["/Im0"] = pdf.make_indirect(img)
        page.Contents = pdf.make_stream(b"q /Fm0 Do Q q 4 0 0 4 40 40 cm /Im0 Do Q")
        stats = erase_page_ink(pdf, page, _page_ir(), _form_resolver(page))
        assert stats.dropped == 140
        # image stream bytes untouched
        assert page["/Resources"]["/XObject"]["/Im0"].read_bytes() == b"\xff\xd8\xff\xd9"


def test_no_cow_resolve_when_form_drops_nothing():
    # form only paints far outside the block: rewrite visits it but must not request a writable clone
    form_body = _glyph(560.0, 60.0) + "0 0 0 rg f "
    calls: list[str] = []

    def resolver(path: str) -> Any:
        calls.append(path)
        return None

    with _make_pdf("q /Fm0 Do Q", hollow_main=False, forms={"Fm0": {"content": form_body, "hollow": False}}) as pdf:
        stats = erase_page_ink(pdf, pdf.pages[0], _page_ir(), resolver)
        assert stats.dropped == 0
        assert calls == []


def test_form_invoked_through_cm_is_judged_in_page_coordinates():
    glyphs = _grid(12, 100.0, 1340.0, 10.0, 12.0, 4)  # local y 1340 -> page y 740 inside block
    with _make_pdf("q 1 0 0 1 0 -600 cm /F1 Do Q", hollow_main=False,
                   forms={"F1": {"content": glyphs, "hollow": False}}) as pdf:
        page = pdf.pages[0]
        stats = erase_page_ink(pdf, page, _page_ir(), _form_resolver(page))
        assert stats.dropped == 12
        # the written form is actually empty of those glyphs now
        form = page["/Resources"]["/XObject"]["/F1"]
        assert count_glyph_subpaths(list(pikepdf.parse_content_stream(form))) == 0


# ======================================================================================
# Pass 5 integration: report, gate, fallback
# ======================================================================================


def test_pass5_reports_and_pixel_gate(tmp_path: Path, monkeypatch):
    body = "BT /T3_0 10 Tf 100 700 Td (012345) Tj ET " + "0 0 0 rg " + _glyph(100.0, 700.0)
    with _make_pdf(body) as pdf:
        pass
    # use a robustly outlined body: 90 glyphs in the block, hollow text layer
    body = _grid(90, 100.0, 740.0, 8.0, 12.0, 20) + "BT /T3_0 10 Tf 100 700 Td (012345) Tj ET"
    src = tmp_path / "source_ref.pdf"
    with _make_pdf(body) as pdf:
        pdf.save(src)
    page_ir = _page_ir()
    out = tmp_path / "clean_base.pdf"
    run_pass5_clean_base(src, out, [page_ir])
    assert page_ir.outlined_ink is not None
    assert page_ir.outlined_ink.dropped == 90
    assert page_ir.outlined_ink.gate == "ok"
    assert page_ir.outlined_ink.stalled_blocks == []
    assert page_ir.outlined_ink.changed_ratio is not None and page_ir.outlined_ink.changed_ratio > 0.0
    assert "WARN_OUTLINED_INK_RESIDUAL" not in page_ir.runtime_warnings

    off = tmp_path / "clean_base_off.pdf"
    page_off = _page_ir()
    monkeypatch.setenv("FIDELPDF_OUTLINED_ERASE", "0")
    run_pass5_clean_base(src, off, [page_off])
    assert page_off.outlined_ink is None
    with pikepdf.open(off) as probe:
        assert count_glyph_subpaths(list(pikepdf.parse_content_stream(probe.pages[0]))) == 90


def test_gate_failure_falls_back_to_raster_inpaint(tmp_path: Path):
    """Outlines made only of `re` rects are protected by design -> nothing drops -> gate must fail
    and the page must be rasterised + inpainted and routed to ocr_inpainted."""
    body = ("0.2 0.2 0.2 rg " + "".join(f"{100 + i * 8} 740 6 10 re " for i in range(130)) + "f "
            "BT /T3_0 10 Tf 100 700 Td (012345) Tj ET")
    src = tmp_path / "source_ref.pdf"
    with _make_pdf(body) as pdf:
        pdf.save(src)
    page_ir = _page_ir()
    out = tmp_path / "clean_base.pdf"
    run_pass5_clean_base(src, out, [page_ir])
    assert page_ir.outlined_ink is not None
    assert page_ir.outlined_ink.dropped == 0
    assert page_ir.outlined_ink.gate == "fallback_raster"
    assert page_ir.outlined_ink.fallback == "raster_inpaint"
    assert page_ir.preflight.route_channel == "ocr_inpainted"
    assert "WARN_OUTLINED_INK_RESIDUAL" not in page_ir.runtime_warnings
    with pikepdf.open(out) as probe:
        res = probe.pages[0]["/Resources"]
        assert "/FidelBg0" in res["/XObject"]
        assert "/Font" not in res


def test_pixel_gate_is_per_block_so_stripped_heading_cannot_mask_stalled_body(tmp_path: Path):
    """The previous page-wide changed_ratio blind spot: one big changed block lifts the average
    above 1% while another block is untouched. Gate must still name the stalled block."""
    src = tmp_path / "gate_src.pdf"
    cln = tmp_path / "gate_cln.pdf"
    src_pdf = pikepdf.Pdf.new(); src_pdf.add_blank_page(page_size=(612, 792))
    # heading band (pdf y 592..732 -> visual 60..200) dark; body band (pdf y 292..392 -> visual 400..500)
    src_pdf.pages[0].Contents = src_pdf.make_stream(
        b"0.1 0.1 0.1 rg 40 592 500 140 re f 0.1 0.1 0.1 rg 100 292 300 100 re f"
    )
    src_pdf.save(src)
    cln_pdf = pikepdf.Pdf.new(); cln_pdf.add_blank_page(page_size=(612, 792))
    # clean: heading erased to white, body redrawn pixel-identical
    cln_pdf.pages[0].Contents = cln_pdf.make_stream(
        b"1 1 1 rg 0 0 612 792 re f 0.1 0.1 0.1 rg 100 292 300 100 re f"
    )
    cln_pdf.save(cln)

    heading = BlockIR(id="h", src_bbox=[30.0, 60.0, 580.0, 200.0], layout_bbox=[30.0, 60.0, 580.0, 200.0],
                      src_text="Heading", style=BlockStyle(font_size=20.0))
    body = BlockIR(id="b", src_bbox=[90.0, 400.0, 420.0, 500.0], layout_bbox=[90.0, 400.0, 420.0, 500.0],
                   src_text="Body " * 30, style=BlockStyle(font_size=12.0))
    pir = PageIR(page_index=0, width=612, height=792, media_box=[0, 0, 612, 792],
                 crop_box=[0, 0, 612, 792], blocks=[heading, body])
    res = ink_erase_gate_pages(src, cln, [pir])[0]
    assert res is not None
    assert res["changed_ratio"] > 0.01        # page-wide average lifted by the erased heading
    assert res["stalled_blocks"] == ["b"]     # but the untouched body block is caught
    assert res["blocks_evaluated"] == 2


def test_glyph_size_gate_keeps_full_page_colour_panels_behind_text():
    """P1 regression from the first rewrite: the full-page colour panel behind the pull quote has
    its centre inside the (unlocked) quote block. It is a background, not a glyph: its bbox is far
    larger than a glyph at the block font size (Impact Report p13/p25/p37/p49 lost their panels)."""
    block = _page_ir(120)
    block.blocks[0].style.font_size = 16.0
    panel = "0 0.4 0.8 rg 0 0 612 792 re f "      # page-size rect drawn in a Resources-free paint
    # polygon version (not `re`) so only the glyph-size gate protects it
    poly = "0 0 m 612 0 l 612 792 l 0 792 l h "
    glyphs = _grid(60, 120.0, 740.0, 9.0, 14.0, 10)
    with _make_pdf(f"q {poly} 0 0.4 0.8 rg f Q q {glyphs} Q") as pdf:
        stats = erase_page_ink(pdf, pdf.pages[0], block, lambda _p: None)
        raw = pdf.pages[0].Contents.read_bytes().decode()
        assert stats.dropped == 60 and stats.kept == 1
        assert "0 0 m" in raw and "612 792 l" in raw
        assert "0 0.4 0.8 rg" in raw
        assert "120 740 m" not in raw
        _ = panel


def test_qa_gate_counts_stalled_blocks_on_outlined_pages(tmp_path: Path):
    """qa_gate had no pixel witness: on outlined pages its text-layer ghost count was a false green.
    A page whose body block did not move between source and clean_base must fail the gate."""
    from fidelpdf.qa_gate import evaluate_rendered_pdf
    from fidelpdf.ir.schema import DocMeta, IRDocument, OutlinedInkReport

    src = tmp_path / "src.pdf"; cln = tmp_path / "cln.pdf"; out = tmp_path / "out.pdf"
    for path, content in (
        (src, b"0.1 0.1 0.1 rg 40 592 500 140 re f 0.1 0.1 0.1 rg 100 292 300 100 re f"),
        (cln, b"1 1 1 rg 0 0 612 792 re f 0.1 0.1 0.1 rg 100 292 300 100 re f"),
        (out, b"1 1 1 rg 0 0 612 792 re f 0.1 0.1 0.1 rg 100 292 300 100 re f"),
    ):
        pdf = pikepdf.Pdf.new(); pdf.add_blank_page(page_size=(612, 792))
        pdf.pages[0].Contents = pdf.make_stream(content); pdf.save(path)

    heading = BlockIR(id="h", src_bbox=[30.0, 60.0, 580.0, 200.0], layout_bbox=[30.0, 60.0, 580.0, 200.0],
                      src_text="Heading", style=BlockStyle(font_size=20.0))
    body = BlockIR(id="b", src_bbox=[90.0, 400.0, 420.0, 500.0], layout_bbox=[90.0, 400.0, 420.0, 500.0],
                   src_text="Body " * 30, style=BlockStyle(font_size=12.0))
    page = PageIR(page_index=0, width=612, height=792, media_box=[0, 0, 612, 792],
                  crop_box=[0, 0, 612, 792], blocks=[heading, body], outlined_ink=OutlinedInkReport())
    ir = IRDocument(schema_version="1.2", ir_kind="derived_translation", ir_revision=1, job_id="t",
                    doc_meta=DocMeta(target_lang="zh"), pages=[page])
    rep = evaluate_rendered_pdf(src, cln, out, ir)
    assert rep.total_ink_stalled_blocks == 1
    assert rep.ink_stalled_pages == 1
    assert rep.passed is False
