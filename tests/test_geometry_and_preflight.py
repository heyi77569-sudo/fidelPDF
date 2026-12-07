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
