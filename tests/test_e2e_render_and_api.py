"""End-to-end tests for Pass 7/8/9 rendering modes, encryption, and FastAPI workbench API."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pikepdf
import pypdfium2 as pdfium
from fastapi.testclient import TestClient

from fidelpdf.pdfium_guard import render_page_png
from fidelpdf.pipeline import FidelPDFEngine
from fidelpdf.server.app import create_app


def test_e2e_export_modes_and_encryption(tmp_path: Path, make_sample_pdf) -> None:
    src = make_sample_pdf()
    ws_dir = tmp_path / "ws_e2e"
    engine = FidelPDFEngine()

    out_mono = tmp_path / "out_mono.pdf"
    engine.translate_pdf(src, out_mono, ws_dir, dst_lang="zh", mode="mono", provider_name="mock")

    # Verify clean_base.pdf stripped 100% of original glyphs (zero ghost text)
    doc_cb = pdfium.PdfDocument(str(ws_dir / "clean_base.pdf"))
    assert doc_cb[0].get_textpage().get_text_range().strip() == ""
    doc_cb.close()

    doc_m = pdfium.PdfDocument(str(out_mono))
    txt_m = doc_m[0].get_textpage().get_text_range()
    doc_m.close()
    assert "[译] XR-900 Industrial Manual" in txt_m
    assert "$1,250.50" in txt_m
    assert "https://example.com" in txt_m

    out_side = tmp_path / "out_side.pdf"
    engine.render(ws_dir, "zh", out_side, mode="dual_side")
    with pikepdf.open(out_side) as p_side:
        assert len(p_side.pages) == 1
        assert float(p_side.pages[0].mediabox[2]) > 1100  # 2x width

    out_alt = tmp_path / "out_alt.pdf"
    engine.render(
        ws_dir,
        "zh",
        out_alt,
        mode="dual_alt",
        encryption={"owner_password": "own", "user_password": "usr", "allow_extract": True},
    )
    with pikepdf.open(out_alt, password="usr") as p_alt:
        assert len(p_alt.pages) == 2


def test_fastapi_workbench_full_workflow(tmp_path: Path, make_sample_pdf) -> None:
    src = make_sample_pdf()
    app = create_app(workspace_root=tmp_path / "api_ws")
    client = TestClient(app)

    with open(src, "rb") as f:
        resp = client.post(
            "/api/v1/jobs",
            files={"file": ("sample.pdf", f, "application/pdf")},
            data={"src_lang": "en", "dst_lang": "zh", "preset": "general", "provider": "mock"},
        )
    assert resp.status_code == 200
    job = resp.json()
    job_id = job["job_id"]
    assert job["page_count"] == 1
    assert len(job["pages_meta"]) == 1

    # Wait briefly for background mock translation task
    ir_data = None
    for _ in range(30):
        r = client.get(f"/api/v1/jobs/{job_id}/ir?lang=zh")
        if r.status_code == 200:
            cand = r.json()
            if cand["pages"][0]["blocks"][0]["dst_text"] is not None:
                ir_data = cand
                break
        time.sleep(0.1)
    assert ir_data is not None
    assert "stream_op_refs" not in ir_data["pages"][0]["blocks"][0]

    assert client.get(f"/api/v1/jobs/{job_id}/source-pdf").status_code == 200
    assert client.get(f"/api/v1/jobs/{job_id}/base-pdf?lang=zh").status_code == 200
    img_src = client.get(f"/api/v1/jobs/{job_id}/pages/0/image?variant=source")
    img_base = client.get(f"/api/v1/jobs/{job_id}/pages/0/image?variant=base&lang=zh")
    assert img_src.status_code == 200 and img_src.content.startswith(b"\x89PNG")
    assert img_base.status_code == 200 and img_base.content.startswith(b"\x89PNG")

    bid = ir_data["pages"][0]["blocks"][0]["id"]
    rev = ir_data["ir_revision"]

    # Optimistic lock conflict test (wrong revision -> 409)
    r_409 = client.patch(
        f"/api/v1/jobs/{job_id}/ir?lang=zh",
        json={"ir_revision": rev + 99, "blocks": [{"id": bid, "dst_text": "X"}]},
    )
    assert r_409.status_code == 409

    # Valid edit + lock toggle -> base_pdf_updated=True
    r_ok = client.patch(
        f"/api/v1/jobs/{job_id}/ir?lang=zh",
        json={"ir_revision": rev, "blocks": [{"id": bid, "locked": True}]},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["base_pdf_updated"] is True

    # Export & download
    r_exp = client.post(f"/api/v1/jobs/{job_id}/export", json={"lang": "zh", "mode": "mono"})
    assert r_exp.status_code == 200
    dl = client.get(r_exp.json()["download_url"])
    assert dl.status_code == 200 and dl.content.startswith(b"%PDF-")



def test_concurrent_pdfium_page_image_renders_no_segfault(tmp_path: Path, make_sample_pdf) -> None:
    src = make_sample_pdf()

    # 1. Direct multi-threaded render WITHOUT cache (forces 24 concurrent libpdfium renders across 8 threads)
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [
            pool.submit(render_page_png, src, 0, 1.0 + (i % 5) * 0.25, None)
            for i in range(24)
        ]
        results = [f.result() for f in futures]
    assert len(results) == 24
    assert all(b.startswith(b"\x89PNG\r\n\x1a\n") and len(b) > 200 for b in results)

    # 2. Concurrent FastAPI endpoint calls hitting _render_cache + uncached scale variants
    app = create_app(workspace_root=tmp_path / "api_concurrent_ws")
    client = TestClient(app)
    with open(src, "rb") as f:
        resp = client.post(
            "/api/v1/jobs",
            files={"file": ("sample.pdf", f, "application/pdf")},
            data={"src_lang": "en", "dst_lang": "zh", "preset": "general", "provider": "mock"},
        )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]

    scales = [1.0, 1.25, 1.5, 1.75, 2.0, 1.0, 1.25, 1.5] * 2
    with ThreadPoolExecutor(max_workers=8) as pool:
        api_futures = [
            pool.submit(
                client.get,
                f"/api/v1/jobs/{job_id}/pages/0/image?variant=source&scale={sc}",
            )
            for sc in scales
        ]
        api_resps = [f.result() for f in api_futures]
    assert len(api_resps) == 16
    assert all(
        r.status_code == 200 and r.content.startswith(b"\x89PNG\r\n\x1a\n")
        for r in api_resps
    )



def test_workbench_html_and_patch_align_endpoint(tmp_path: Path, make_sample_pdf) -> None:
    src = make_sample_pdf()
    app = create_app(workspace_root=tmp_path / "api_ui_ws")
    client = TestClient(app)

    home = client.get("/")
    assert home.status_code == 200
    assert 'id="insText"' in home.text and 'id="zoomSelect"' in home.text and 'id="chkBoxes"' in home.text

    with open(src, "rb") as f:
        resp = client.post(
            "/api/v1/jobs",
            files={"file": ("sample.pdf", f, "application/pdf")},
            data={"src_lang": "en", "dst_lang": "de", "preset": "general", "provider": "mock"},
        )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]

    ir_data = None
    for _ in range(30):
        r = client.get(f"/api/v1/jobs/{job_id}/ir?lang=de")
        if r.status_code == 200:
            cand = r.json()
            if cand["pages"][0]["blocks"][0]["dst_text"] is not None:
                ir_data = cand
                break
        time.sleep(0.1)
    assert ir_data is not None

    bid = ir_data["pages"][0]["blocks"][0]["id"]
    rev = ir_data["ir_revision"]
    r_align = client.patch(
        f"/api/v1/jobs/{job_id}/ir?lang=de",
        json={"ir_revision": rev, "blocks": [{"id": bid, "align": "right"}]},
    )
    assert r_align.status_code == 200
    assert r_align.json()["updated_pages"][0]["blocks"][0]["style"]["align"] == "right"
