"""Tests for geometry round-trips, Pass 0 gatekeeper, and Pass 1 PreFlightRouter."""

from __future__ import annotations

from pathlib import Path
import pikepdf
import pytest

from fidelpdf.errors import ERR_INVALID_PDF, ERR_PDF_ENCRYPTED, WARN_PERMISSION_STRIPPED, FidelPDFError
from fidelpdf.geometry import pdf_to_visual_bbox, pdf_to_visual_point, visual_to_pdf_point
from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.passes.pass0_gatekeeper import run_pass0_gatekeeper
from fidelpdf.passes.pass1_preflight import run_pass1_preflight


@pytest.mark.parametrize("rot", [0, 90, 180, 270])
def test_geometry_roundtrip_all_rotations_with_cropbox(rot: int) -> None:
    crop_box = (20.0, 30.0, 420.0, 630.0)
    pts = [(20.0, 30.0), (150.5, 240.25), (420.0, 630.0)]
    for px, py in pts:
        vx, vy = pdf_to_visual_point(px, py, crop_box, rot)
        rx, ry = visual_to_pdf_point(vx, vy, crop_box, rot)
        assert abs(rx - px) < 1e-6
        assert abs(ry - py) < 1e-6
    vb = pdf_to_visual_bbox((50.0, 100.0, 200.0, 300.0), crop_box, rot)
    assert vb[2] > vb[0] and vb[3] > vb[1]


def test_pass0_gatekeeper_states(tmp_path: Path, make_sample_pdf) -> None:
    bad_file = tmp_path / "bad.pdf"
    bad_file.write_text("not a pdf", encoding="utf-8")
    with pytest.raises(FidelPDFError) as exc_bad:
        run_pass0_gatekeeper(bad_file, JobWorkspace(tmp_path / "ws_bad"))
    assert exc_bad.value.code == ERR_INVALID_PDF

    src = make_sample_pdf()
    enc_pdf = tmp_path / "user_enc.pdf"
    with pikepdf.open(src) as pdf:
        pdf.save(enc_pdf, encryption=pikepdf.Encryption(owner="o", user="secret", aes=True))
    with pytest.raises(FidelPDFError) as exc_enc:
        run_pass0_gatekeeper(enc_pdf, JobWorkspace(tmp_path / "ws_enc"))
    assert exc_enc.value.code == ERR_PDF_ENCRYPTED

    owner_pdf = tmp_path / "owner_only.pdf"
    with pikepdf.open(src) as pdf:
        pdf.save(owner_pdf, encryption=pikepdf.Encryption(owner="owner_pw", user="", aes=True))
    ws_ok = JobWorkspace(tmp_path / "ws_owner")
    pf, outlines, count = run_pass0_gatekeeper(owner_pdf, ws_ok)
    assert pf.encryption_status == "owner_locked_only"
    assert WARN_PERMISSION_STRIPPED in pf.doc_warnings
    assert count == 1
    assert len(outlines) == 1 and outlines[0].src_title == "1. Overview"


def test_pass1_preflight_waterfall(tmp_path: Path, make_preflight_mix_pdf) -> None:
    pdf_path = make_preflight_mix_pdf()
    ws = JobWorkspace(tmp_path / "ws_pf")
    run_pass0_gatekeeper(pdf_path, ws)
    res = run_pass1_preflight(str(ws.source_ref_path), target_pages={0, 1, 2})
    assert res[0][0].page_type == "invisible_ocr_layer"
    assert res[0][0].route_channel == "bypass_visual"
    assert res[1][0].page_type == "scan_or_image"
    assert res[1][0].route_channel == "bypass_visual"
    assert res[2][0].page_type == "blank_or_graphic"
    assert res[2][0].route_channel == "bypass_clean"
    assert res[3][0].page_type == "out_of_range_bypass"

    res_all = run_pass1_preflight(str(ws.source_ref_path), target_pages=None)
    assert res_all[3][0].page_type == "native_mixed"
    assert res_all[3][0].route_channel == "native_vector"
    assert len(res_all[3][1]) == 1



def test_preflight_text_over_fullpage_bg_image_not_occluded(tmp_path: Path) -> None:
    """Visible text drawn AFTER (above) a full-page background image must route to native_vector."""
    import zlib

    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    # 1x1 RGB full-page background image drawn FIRST (z=0), then visible text drawn ON TOP (z=1)
    img_stream = pdf.make_stream(zlib.compress(b"\xff\xf8\xf0"))
    img_stream["/Type"] = pikepdf.Name("/XObject")
    img_stream["/Subtype"] = pikepdf.Name("/Image")
    img_stream["/Width"] = 1
    img_stream["/Height"] = 1
    img_stream["/BitsPerComponent"] = 8
    img_stream["/ColorSpace"] = pikepdf.Name("/DeviceRGB")
    img_stream["/Filter"] = pikepdf.Name("/FlateDecode")

    font = pikepdf.Dictionary({"/Type": pikepdf.Name("/Font"), "/Subtype": pikepdf.Name("/Type1"), "/BaseFont": pikepdf.Name("/Helvetica")})
    page["/Resources"] = pikepdf.Dictionary(
        {
            "/XObject": pikepdf.Dictionary({"/BgIm": img_stream}),
            "/Font": pikepdf.Dictionary({"/F1": font}),
        }
    )
    lines = ["q 595 0 0 842 0 0 cm /BgIm Do Q"]
    for idx in range(5):
        y = 750 - idx * 24
        lines.append(f"BT /F1 12 Tf 60 {y} Td (Native foreground line {idx} over template background) Tj ET")
    page.Contents = pdf.make_stream("\n".join(lines).encode("ascii"))

    src = tmp_path / "bg_template.pdf"
    pdf.save(src)
    ws = JobWorkspace(tmp_path / "ws_bg")
    run_pass0_gatekeeper(src, ws)
    res = run_pass1_preflight(str(ws.source_ref_path), target_pages=None)
    assert res[0][0].route_channel == "native_vector"
    assert res[0][0].metrics.occluded_by_bg_count == 0


def test_sparse_cover_with_40plus_visible_chars_stays_native_mixed(tmp_path: Path) -> None:
    """A 35% decoration image + >=40 crisp small chars must NOT be misread as scan_or_image."""
    import zlib

    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(595, 842))
    img = pdf.make_stream(zlib.compress(bytes([220, 230, 245] * 16)))
    img["/Type"] = pikepdf.Name("/XObject")
    img["/Subtype"] = pikepdf.Name("/Image")
    img["/Width"] = 4
    img["/Height"] = 4
    img["/ColorSpace"] = pikepdf.Name("/DeviceRGB")
    img["/BitsPerComponent"] = 8
    img["/Filter"] = pikepdf.Name("/FlateDecode")

    font = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
                "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
            }
        )
    )
    page["/Resources"] = pikepdf.Dictionary(
        {"/XObject": pikepdf.Dictionary({"/Deco": img}), "/Font": pikepdf.Dictionary({"/F1": font})}
    )
    # 35% area decoration image (420x420 on 595x842) parked at the page bottom.
    ops = ["q 420 0 0 420 80 30 cm /Deco Do Q"]
    for idx in range(5):
        ops.append(f"BT /F1 8 Tf 60 {760 - idx * 14} Td (Chapter {(idx + 1)} intro) Tj ET")
    page.Contents = pdf.make_stream(("\n".join(ops) + "\n").encode("ascii"))

    src = tmp_path / "sparse_cover.pdf"
    pdf.save(src)

    ws = JobWorkspace(tmp_path / "ws_sparse_cover")
    run_pass0_gatekeeper(src, ws)
    res = run_pass1_preflight(str(ws.source_ref_path), target_pages=None)
    pf = res[0][0]
    assert pf.metrics.visible_non_ws_chars >= 40
    assert pf.metrics.max_image_coverage >= 0.25
    assert pf.page_type == "native_mixed"
    assert pf.route_channel == "native_vector"


def test_pass0_outline_extract_error_records_warning(tmp_path: Path, make_sample_pdf, monkeypatch) -> None:
    """A failing /Outlines read must surface WARN_OUTLINE_EXTRACT_FAILED instead of silence."""
    from fidelpdf.errors import WARN_OUTLINE_EXTRACT_FAILED

    src = make_sample_pdf()

    def _boom(self):
        raise RuntimeError("simulated corrupt outline tree")

    monkeypatch.setattr(pikepdf.Pdf, "open_outline", _boom)
    ws = JobWorkspace(tmp_path / "ws_outline_fail")
    doc_pf, outlines, page_count = run_pass0_gatekeeper(src, ws)
    assert outlines == []
    assert page_count == 1
    assert WARN_OUTLINE_EXTRACT_FAILED in doc_pf.doc_warnings


def test_clipped_rect_text_counted_without_false_positive(tmp_path: Path) -> None:
    """Text whose center falls outside an active `re W n` clip box counts as clipped; in-box text stays native."""
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
                "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
            }
        )
    )
    page = pdf.add_blank_page(page_size=(595, 842))
    page["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
    # Clip box: x 72..300, y 640..760 (PDF user space). Line 1 sits inside it, line 2 is far below.
    ops = [
        "q 72 640 228 120 re W n",
        "BT /F1 12 Tf 80 700 Td (Inside the clip box visible body line) Tj ET",
        "BT /F1 12 Tf 80 400 Td (Far outside the clip box clipped away line) Tj ET",
        "Q",
    ]
    page.Contents = pdf.make_stream(("\n".join(ops) + "\n").encode("ascii"))
    src = tmp_path / "clipped_rect.pdf"
    pdf.save(src)

    ws = JobWorkspace(tmp_path / "ws_clipped")
    run_pass0_gatekeeper(src, ws)
    res = run_pass1_preflight(str(ws.source_ref_path), target_pages=None)
    pf = res[0][0]

    assert pf.metrics.clipped_count >= 1
    assert pf.metrics.visible_non_ws_chars < pf.metrics.total_non_ws_chars
    # The remaining in-box body text still routes through the native path (no false positive kill)
    assert pf.route_channel == "native_vector"
    assert pf.page_type in ("native", "native_mixed")


def test_no_rect_clip_page_reports_zero_clipped(tmp_path: Path, make_sample_pdf) -> None:
    """A page with no rectangular clip must never report clipped characters."""
    src = make_sample_pdf()
    ws = JobWorkspace(tmp_path / "ws_unclipped")
    run_pass0_gatekeeper(src, ws)
    res = run_pass1_preflight(str(ws.source_ref_path), target_pages=None)
    assert res[0][0].metrics.clipped_count == 0
