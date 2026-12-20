"""Tests for FIX-032: true single-page Pass 9 PDF preview and transparent hotspot UI."""

from __future__ import annotations

import time
from pathlib import Path

import pypdfium2 as pdfium
from fastapi.testclient import TestClient

from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.passes.pass9_writer import render_single_page_pdf
from fidelpdf.pipeline import FidelPDFEngine
from fidelpdf.server.app import create_app


def test_render_single_page_pdf_matches_full_export_text(tmp_path: Path, make_sample_pdf) -> None:
    src = make_sample_pdf()
    ws_dir = tmp_path / "ws_single"
    out_full = tmp_path / "out_full.pdf"
    out_single = tmp_path / "out_single.pdf"

    engine = FidelPDFEngine()
    engine.translate_pdf(src, out_full, ws_dir, dst_lang="zh", mode="mono", provider_name="mock")

    ws = JobWorkspace(ws_dir)
    ir = ws.load_lang_ir("zh")
    render_single_page_pdf(ws.active_clean_base_path(ir), ir.pages[0], out_single)

    doc_full = pdfium.PdfDocument(str(out_full))
    doc_single = pdfium.PdfDocument(str(out_single))
    try:
        assert len(doc_single) == 1
        txt_full = doc_full[0].get_textpage().get_text_range()
        txt_single = doc_single[0].get_textpage().get_text_range()
        assert txt_single == txt_full
        assert "[译] XR-900 Industrial Manual" in txt_single
        assert "$1,250.50" in txt_single
        assert "https://example.com" in txt_single
    finally:
        doc_full.close()
        doc_single.close()


def test_api_translated_page_image_reflects_edits_and_lock_toggle(tmp_path: Path, make_sample_pdf) -> None:
    src = make_sample_pdf()
    app = create_app(workspace_root=tmp_path / "api_preview_ws")
    client = TestClient(app)

    with open(src, "rb") as f:
        resp = client.post(
            "/api/v1/jobs",
            files={"file": ("sample.pdf", f, "application/pdf")},
            data={"src_lang": "en", "dst_lang": "zh", "preset": "general", "provider": "mock"},
        )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]

    ir_data = None
    for _ in range(40):
        r = client.get(f"/api/v1/jobs/{job_id}/ir?lang=zh")
        if r.status_code == 200:
            cand = r.json()
            if cand["pages"][0]["blocks"][0]["dst_text"] is not None:
                ir_data = cand
                break
        time.sleep(0.1)
    assert ir_data is not None

    base_png = client.get(f"/api/v1/jobs/{job_id}/pages/0/image?variant=base&lang=zh&scale=1.0")
    tr_png_1 = client.get(f"/api/v1/jobs/{job_id}/pages/0/image?variant=translated&lang=zh&scale=1.0")
    assert base_png.status_code == 200 and base_png.content.startswith(b"\x89PNG")
    assert tr_png_1.status_code == 200 and tr_png_1.content.startswith(b"\x89PNG")
    assert tr_png_1.content != base_png.content

    bid = ir_data["pages"][0]["blocks"][0]["id"]
    rev = ir_data["ir_revision"]
    r_edit = client.patch(
        f"/api/v1/jobs/{job_id}/ir?lang=zh",
        json={"ir_revision": rev, "blocks": [{"id": bid, "dst_text": "已手动修改为全新译文测试"}]},
    )
    assert r_edit.status_code == 200
    tr_png_2 = client.get(f"/api/v1/jobs/{job_id}/pages/0/image?variant=translated&lang=zh&scale=1.0")
    assert tr_png_2.status_code == 200 and tr_png_2.content.startswith(b"\x89PNG")
    assert tr_png_2.content != tr_png_1.content

    rev2 = r_edit.json()["ir_revision"]
    r_lock = client.patch(
        f"/api/v1/jobs/{job_id}/ir?lang=zh",
        json={"ir_revision": rev2, "blocks": [{"id": bid, "locked": True}]},
    )
    assert r_lock.status_code == 200
    assert r_lock.json()["base_pdf_updated"] is True
    tr_png_3 = client.get(f"/api/v1/jobs/{job_id}/pages/0/image?variant=translated&lang=zh&scale=1.0")
    assert tr_png_3.status_code == 200 and tr_png_3.content.startswith(b"\x89PNG")
    assert tr_png_3.content != tr_png_2.content


def test_index_html_enables_true_pdf_preview_by_default() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert 'id="chkTruePdfRight" checked' in html
    assert "true-pdf-right" in html
    assert 'return truePdfRightEnabled() ? "translated" : "base";' in html
    assert "function refreshRightPageImage(" in html
    assert "refreshAllRightPageImages()" in html
    assert 'el.classList.add("dragging")' in html


def test_index_html_hides_handles_unless_selected_and_clears_default_boxes() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert ".handle{display:none;" in html
    assert ".dst-box.selected:not(.locked)>.handle{display:block}" in html
    assert ".src-box{position:absolute;border:1px solid transparent;background:transparent;" in html
    assert ".show-boxes .src-box{" in html
    assert "if (selectedBlock && selectedBlock.id === b.id && !b.locked)" in html
    assert 'e.key === "Escape" && selectedBlock' in html


def test_index_html_defaults_left_pane_to_pdfium_and_configures_pdfjs_cmaps() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert 'id="chkVectorLeft"' in html
    assert 'id="chkVectorLeft" checked' not in html
    assert "pdfjsBaseUrl" in html
    assert "cMapUrl" in html
    assert "cMapPacked = true" in html or "cMapPacked: true" in html
    assert "standardFontDataUrl" in html
