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
from fidelpdf.qa_gate import DocQAReport, evaluate_rendered_pdf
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


def test_dual_side_export_nonzero_mediabox_origin(tmp_path: Path) -> None:
    """dual_side must size pages from the CropBox extent, not blindly from a zero origin."""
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
    page.obj["/MediaBox"] = pikepdf.Array([20, 30, 615, 872])
    page.obj["/CropBox"] = pikepdf.Array([20, 30, 615, 872])
    page["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
    page.Contents = pdf.make_stream(b"BT /F1 12 Tf 60 700 Td (Nonzero origin page body) Tj ET\n")
    src = tmp_path / "nonzero_origin.pdf"
    pdf.save(src)

    ws_dir = tmp_path / "ws_dual_nonzero"
    engine = FidelPDFEngine()
    out = tmp_path / "nonzero_dual_side.pdf"
    engine.translate_pdf(
        src,
        out,
        ws_dir,
        dst_lang="zh",
        mode="dual_side",
        provider_name="mock",
    )

    exp_w = 2.0 * (615 - 20)
    exp_h = 872 - 30
    with pikepdf.open(out) as res:
        assert len(res.pages) == 1
        mb = [float(v) for v in res.pages[0].mediabox]
        assert abs((mb[2] - mb[0]) - exp_w) < 0.5, f"width {mb[2] - mb[0]} != {exp_w}"
        assert abs((mb[3] - mb[1]) - exp_h) < 0.5, f"height {mb[3] - mb[1]} != {exp_h}"

    doc = pdfium.PdfDocument(str(out))
    try:
        text = doc[0].get_textpage().get_text_range()
        assert len(text.strip()) > 0
    finally:
        doc.close()


def _build_two_page_link_pdf(tmp_path: Path) -> Path:
    """2-page PDF: page 0 has an internal /GoTo link to page 1 plus an external https /URI link."""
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
    p0 = pdf.add_blank_page(page_size=(595, 842))
    p0["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
    p0.Contents = pdf.make_stream(
        b"BT /F1 14 Tf 60 780 Td (Chapter One Title Page) Tj ET\n"
        b"BT /F1 11 Tf 60 720 Td (Body paragraph about sensors and calibration.) Tj ET\n"
    )
    p1 = pdf.add_blank_page(page_size=(595, 842))
    p1["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
    p1.Contents = pdf.make_stream(b"BT /F1 14 Tf 60 780 Td (Chapter Two Title Page) Tj ET\n")

    goto = pikepdf.Dictionary(
        {
            "/S": pikepdf.Name("/GoTo"),
            "/D": pikepdf.Array([p1.obj, pikepdf.Name("/XYZ"), 0, 842, 0]),
        }
    )
    uri = pikepdf.Dictionary(
        {"/S": pikepdf.Name("/URI"), "/URI": pikepdf.String("https://example.com")}
    )
    p0.obj["/Annots"] = pikepdf.Array(
        [
            pdf.make_indirect(
                pikepdf.Dictionary(
                    {
                        "/Type": pikepdf.Name("/Annot"),
                        "/Subtype": pikepdf.Name("/Link"),
                        "/Rect": pikepdf.Array([60, 700, 260, 726]),
                        "/Border": pikepdf.Array([0, 0, 0]),
                        "/A": goto,
                    }
                )
            ),
            pdf.make_indirect(
                pikepdf.Dictionary(
                    {
                        "/Type": pikepdf.Name("/Annot"),
                        "/Subtype": pikepdf.Name("/Link"),
                        "/Rect": pikepdf.Array([60, 640, 260, 666]),
                        "/Border": pikepdf.Array([0, 0, 0]),
                        "/A": uri,
                    }
                )
            ),
        ]
    )
    src = tmp_path / "two_page_links.pdf"
    pdf.save(src)
    return src


def _page_index_of(pdf: pikepdf.Pdf, target_obj) -> int | None:
    for idx, page in enumerate(pdf.pages):
        if page.objgen == getattr(target_obj, "objgen", None):
            return idx
    return None


def _link_entries(pdf: pikepdf.Pdf, page_index: int) -> list[tuple[list[float], object, str]]:
    """Return (rect, resolved_target_page_index, uri_or_empty) for each /Link annotation."""
    page = pdf.pages[page_index]
    annots = page.obj.get("/Annots")
    out: list[tuple[list[float], object, str]] = []
    if annots is None:
        return out
    for a in annots:
        if str(a.get("/Subtype", "")) != "/Link":
            continue
        rect = [float(v) for v in a["/Rect"]]
        action = a.get("/A")
        dest = a.get("/Dest")
        uri = ""
        target = None
        if isinstance(action, pikepdf.Dictionary):
            kind = str(action.get("/S", ""))
            if kind == "/URI":
                uri = str(action.get("/URI", ""))
            elif kind == "/GoTo":
                d = action.get("/D")
                if isinstance(d, pikepdf.Array) and len(d) > 0:
                    target = _page_index_of(pdf, d[0])
        elif isinstance(dest, pikepdf.Array) and len(dest) > 0:
            target = _page_index_of(pdf, dest[0])
        out.append((rect, target, uri))
    return out


def test_dual_side_and_dual_alt_remap_link_annotations(tmp_path: Path) -> None:
    """dual_side shifts right-column link /Rect by vw; dual_alt rewrites internal /GoTo page refs."""
    src = _build_two_page_link_pdf(tmp_path)
    ws_dir = tmp_path / "ws_links"
    engine = FidelPDFEngine()
    engine.translate_pdf(src, tmp_path / "mono_links.pdf", ws_dir, dst_lang="zh", mode="mono", provider_name="mock")

    with pikepdf.open(ws_dir / "source_ref.pdf") as sp:
        src_w = float(sp.pages[0].mediabox[2]) - float(sp.pages[0].mediabox[0])

    # ---------- dual_side ----------
    out_side = tmp_path / "side_links.pdf"
    engine.render(ws_dir, "zh", out_side, mode="dual_side")
    with pikepdf.open(out_side) as p_side:
        assert len(p_side.pages) == 2
        entries = _link_entries(p_side, 0)
        # Left column (source page) + right column (translated page) both carry 2 links.
        assert len(entries) == 4, entries

        left_col = [e for e in entries if e[0][0] < src_w - 1.0]
        right_col = [e for e in entries if e[0][0] > src_w - 1.0]
        assert len(left_col) == 2, left_col
        assert len(right_col) == 2, right_col

        # Left column keeps original coordinates; its internal /GoTo lands on output page 1 (page 1 exists)
        goto_left = next(e for e in left_col if e[2] == "")
        assert goto_left[1] is not None
        assert abs(goto_left[0][0] - 60.0) < 0.5, goto_left

        # Right (translated) column links are shifted right by exactly the visual page width vw
        for rect, _target, _uri in right_col:
            assert abs(rect[0] - (60.0 + src_w)) < 0.5, rect
            assert abs(rect[2] - (260.0 + src_w)) < 0.5, rect
            assert abs(rect[1] - 700.0) < 0.5 or abs(rect[1] - 640.0) < 0.5, rect

        # Internal jumps were remapped onto real output page objects (not dangling source refs)
        for rect, target, uri in entries:
            if uri:
                assert uri == "https://example.com", uri
            else:
                assert target is not None, f"unresolved internal link at {rect}"

    # ---------- dual_alt ----------
    out_alt = tmp_path / "alt_links.pdf"
    engine.render(ws_dir, "zh", out_alt, mode="dual_alt")
    with pikepdf.open(out_alt) as p_alt:
        assert len(p_alt.pages) == 4
        # Output page 0 = source page 0 -> its GoTo must point at output page 2 (translated page 1)
        alt0 = _link_entries(p_alt, 0)
        assert len(alt0) == 1 + 1 or len(alt0) == 2
        goto0 = next(e for e in alt0 if e[2] == "")
        assert goto0[1] == 2, f"dual_alt source page link -> {goto0[1]}, expected 2"
        # Output page 1 = translated page 0 -> its GoTo must point at output page 3
        alt1 = _link_entries(p_alt, 1)
        goto1 = next(e for e in alt1 if e[2] == "")
        assert goto1[1] == 3, f"dual_alt translated page link -> {goto1[1]}, expected 3"

        for page_idx in (0, 1):
            uris = [e[2] for e in _link_entries(p_alt, page_idx) if e[2]]
            assert uris and all(u == "https://example.com" for u in uris), uris


def test_api_retranslate_page_and_glossary_crud(tmp_path: Path, make_sample_pdf, monkeypatch) -> None:
    """GET/PUT glossary bumps ir_revision and persists; POST page retranslate clears stale warnings."""
    from fidelpdf.errors import WARN_PAGE_TRANSLATE_FAILED, WARN_TRANSLATE_FALLBACK
    from fidelpdf.ir.workspace import JobWorkspace

    src = make_sample_pdf()
    app = create_app(workspace_root=tmp_path / "api_rl_ws")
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
    rev_before = ir_data["ir_revision"]

    # ---- GET glossary (initially empty) ----
    r_get = client.get(f"/api/v1/jobs/{job_id}/glossary?lang=zh")
    assert r_get.status_code == 200
    assert r_get.json()["glossary"] == {}

    # ---- PUT glossary -> revision increments and new term is persisted on disk ----
    r_put = client.put(
        f"/api/v1/jobs/{job_id}/glossary?lang=zh",
        json={"glossary": {"XR-900": "XR-900 型", "  ": "dropped", "Calibration": "标定"}},
    )
    assert r_put.status_code == 200
    put_body = r_put.json()
    assert put_body["ir_revision"] == rev_before + 1
    assert put_body["glossary"] == {"XR-900": "XR-900 型", "Calibration": "标定"}  # blank key dropped

    ws = JobWorkspace(tmp_path / "api_rl_ws" / job_id)
    ir_on_disk = ws.load_lang_ir("zh")
    assert ir_on_disk.doc_meta.glossary["Calibration"] == "标定"
    assert "" not in ir_on_disk.doc_meta.glossary

    r_get2 = client.get(f"/api/v1/jobs/{job_id}/glossary?lang=zh")
    assert r_get2.json()["glossary"]["XR-900"] == "XR-900 型"

    # ---- Seed a stale failure so retranslate has something to clear ----
    ir_on_disk.pages[0].runtime_warnings.append(WARN_PAGE_TRANSLATE_FAILED)
    ir_on_disk.pages[0].blocks[0].warnings.append(WARN_TRANSLATE_FALLBACK)
    ir_on_disk.pages[0].blocks[0].dst_text = "STALE FALLBACK TEXT"
    ws.save_lang_ir("zh", ir_on_disk)

    # ---- POST page retranslate ----
    r_rt = client.post(
        f"/api/v1/jobs/{job_id}/pages/0/retranslate",
        json={"lang": "zh", "instruction": "", "provider": "mock"},
    )
    assert r_rt.status_code == 200, r_rt.text
    body = r_rt.json()
    assert body["ir_revision"] == ir_on_disk.ir_revision + 1
    page = body["page"]
    assert page["page_index"] == 0
    assert "blocks" in page and page["blocks"], page
    assert "stream_op_refs" not in page["blocks"][0]  # UI serialization contract
    assert WARN_PAGE_TRANSLATE_FAILED not in page["runtime_warnings"]
    blk0 = page["blocks"][0]
    assert WARN_TRANSLATE_FALLBACK not in blk0["warnings"]
    assert blk0["dst_text"] and blk0["dst_text"] != "STALE FALLBACK TEXT"
    assert blk0["typeset_result"] is not None  # typeset_page re-ran

    # ---- Out-of-range page -> 404 ----
    r_404 = client.post(
        f"/api/v1/jobs/{job_id}/pages/99/retranslate",
        json={"lang": "zh", "instruction": "", "provider": "mock"},
    )
    assert r_404.status_code == 404, r_404.text


def test_chunked_execution_batches_and_gc(tmp_path: Path, make_sample_pdf, monkeypatch) -> None:
    """25-page parse with chunked_execution=True runs 2 batches of 20 and keeps page/IR order intact."""
    import fidelpdf.pipeline as pl
    from fidelpdf.passes.pass0_gatekeeper import DocPreflight, run_pass0_gatekeeper as real_gatekeeper

    monkeypatch.setenv("FIDELPDF_VISION_LAYOUT", "0")
    page_count = 25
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
    for i in range(page_count):
        p = pdf.add_blank_page(page_size=(595, 842))
        p["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
        p.Contents = pdf.make_stream(
            f"BT /F1 12 Tf 60 760 Td (Page {i} heading line) Tj ET\n"
            f"BT /F1 10 Tf 60 730 Td (Body text for page {i} with trailing words,) Tj ET\n".encode("ascii")
        )
    src = tmp_path / "chunked25.pdf"
    pdf.save(src)

    def _chunked_gatekeeper(*args, **kwargs):
        doc_pf, outlines, count = real_gatekeeper(*args, **kwargs)
        doc_pf.chunked_execution = True
        return doc_pf, outlines, count

    monkeypatch.setattr(pl, "run_pass0_gatekeeper", _chunked_gatekeeper)
    gc_calls = {"n": 0}
    real_gc = pl.gc.collect

    def _counting_gc(*a, **kw):
        gc_calls["n"] += 1
        return real_gc(*a, **kw)

    monkeypatch.setattr(pl.gc, "collect", _counting_gc)

    ws_dir = tmp_path / "ws_chunked"
    ir = FidelPDFEngine().parse(src, ws_dir)

    assert len(ir.pages) == page_count
    assert [p.page_index for p in ir.pages] == list(range(page_count))
    assert ir.doc_meta.preflight.chunked_execution is True
    # 25 pages / batch_size 20 -> 2 batches -> exactly 2 mid/batch-end collections
    assert gc_calls["n"] == 2, gc_calls

    # Every page kept its own blocks (no cross-batch loss) and page indices stay aligned
    for p in ir.pages:
        assert p.blocks, f"page {p.page_index} lost its blocks"
        assert any(
            f"page {p.page_index}" in b.raw_src_text or f"Page {p.page_index}" in b.raw_src_text
            for b in p.blocks
        ), f"page {p.page_index} content mismatch: {[b.raw_src_text for b in p.blocks]}"

    # flow_link groups are internally consistent (part_index unique, total_parts matches)
    groups: dict[str, list] = {}
    for p in ir.pages:
        for b in p.blocks:
            if b.flow_link is not None:
                groups.setdefault(b.flow_link.group_id, []).append(b)
    for gid, members in groups.items():
        assert len(members) == members[0].flow_link.total_parts, gid
        assert sorted(m.flow_link.part_index for m in members) == list(range(len(members))), gid
        assert all(m.flow_link.group_id == gid for m in members)


def test_qa_gate_records_size_ratio_and_parse_timing(tmp_path: Path, make_sample_pdf) -> None:
    """evaluate_rendered_pdf and `fidelpdf qa` both report byte sizes, size_ratio and parse timing."""
    import json

    from typer.testing import CliRunner

    from fidelpdf.cli import app
    from fidelpdf.ir.workspace import JobWorkspace
    from fidelpdf.passes.pass6_translator import MockTranslatorProvider

    src = make_sample_pdf()
    ws_dir = tmp_path / "ws_qa_budget"
    engine = FidelPDFEngine()
    engine.parse(src, ws_dir, src_lang="en")
    ir = engine.translate_lang(ws_dir, "zh", MockTranslatorProvider("zh"))
    out_pdf = tmp_path / "qa_budget.pdf"
    engine.render(ws_dir, "zh", out_pdf, mode="mono")

    ws = JobWorkspace(ws_dir)
    rep = evaluate_rendered_pdf(src, ws.active_clean_base_path(ir), out_pdf, ir)
    src_bytes = src.stat().st_size
    out_bytes = out_pdf.stat().st_size
    assert rep.source_size_bytes == src_bytes > 0
    assert rep.output_size_bytes == out_bytes > 0
    assert rep.size_ratio == round(out_bytes / max(src_bytes, 1), 3) > 0.0
    # parse_seconds is a CLI-level measurement, so the library call leaves the default in place.
    assert rep.parse_seconds == 0.0 and rep.parse_sec_per_page == 0.0
    assert rep.passed is True

    # Old JSON consumers must keep loading a report that predates the new fields.
    legacy = {k: v for k, v in rep.model_dump().items() if k not in {"source_size_bytes", "output_size_bytes", "size_ratio", "parse_seconds", "parse_sec_per_page"}}
    assert DocQAReport.model_validate(legacy).size_ratio == 0.0

    # ---- CLI `qa` fills the timing fields and prints both budget columns ----
    runner = CliRunner()
    json_out = tmp_path / "qa_budget.json"
    res = runner.invoke(
        app,
        [
            "qa",
            str(src),
            "--langs",
            "zh",
            "--max-pages",
            "1",
            "--provider",
            "mock",
            "--json-out",
            str(json_out),
            "--strict",
            "--max-size-ratio",
            "20.0",
            "--max-parse-sec-per-page",
            "60.0",
        ],
        env={"COLUMNS": "240"},
    )
    assert res.exit_code == 0, res.output
    row = json.loads(json_out.read_text(encoding="utf-8"))[0]
    assert row["source_size_bytes"] > 0
    assert row["output_size_bytes"] > 0
    assert row["size_ratio"] > 0.0
    assert row["parse_seconds"] > 0.0
    assert row["parse_sec_per_page"] == round(row["parse_seconds"] / max(row["pages_evaluated"], 1), 4)
    assert "SizeRatio" in res.output and "Parse/p" in res.output, res.output[:400]

    # ---- Zero (default) budgets disable the checks; a tight one trips exit code 1 ----
    res_off = runner.invoke(app, ["qa", str(src), "--langs", "zh", "--max-pages", "1", "--provider", "mock", "--strict"])
    assert res_off.exit_code == 0, res_off.output
    res_tight = runner.invoke(
        app,
        [
            "qa",
            str(src),
            "--langs",
            "zh",
            "--max-pages",
            "1",
            "--provider",
            "mock",
            "--strict",
            "--max-size-ratio",
            "0.0001",
        ],
    )
    assert res_tight.exit_code == 1, res_tight.output


def test_workbench_html_includes_pdfjs_vector_renderer_and_fallback() -> None:
    """Workbench HTML wires the PDF.js vector renderer, keeps the PNG fallback, spans preview,
    dropzone, progress bar, and every legacy DOM id the API/UI contract depends on."""
    from fidelpdf.server.app import _STATIC_INDEX

    html = _STATIC_INDEX.read_text(encoding="utf-8")

    # ---- Section 0 / contract red line: every core DOM id survives the visual rewrite ----
    required_ids = [
        "pdfFile", "dstLang", "preset", "pagesSpec", "btnStart", "zoomSelect", "chkBoxes",
        "chkVectorLeft", "btnWarn", "warnCount", "btnGlossary", "exportMode", "btnExport",
        "status", "workspaceMain", "leftPane", "rightPane", "warnPanel", "warnList",
        "glossaryDrawer", "glossaryRows", "glossaryStatus", "inspector", "insId", "insMeta",
        "insSrc", "insText",
    ]
    missing = [i for i in required_ids if f'id="{i}"' not in html]
    assert not missing, f"missing DOM ids: {missing}"

    # ---- Task W4-3A: PDF.js progressive vector rendering + offline PNG fallback ----
    assert 'id="chkVectorLeft"' in html and "原稿矢量渲染" in html
    assert "/source-pdf" in html, "vector renderer must load the source PDF for the left pane"
    assert "pdf.mjs" in html, "must attempt the local PDF.js module first"
    assert "cdn.jsdelivr.net/npm/pdfjs-dist" in html, "CDN is the documented second candidate"
    assert "page-canvas" in html, "vector pages must render into <canvas class=page-canvas>"
    assert "devicePixelRatio" in html, "canvas must be sized by devicePixelRatio * viewScale"
    assert "async function applyZoom" in html or "function applyZoom" in html
    # Zoom changes must repaint the vector layer, and every failure path restores the PNG <img>.
    assert "syncVectorViews" in html
    assert "img.style.display = \"block\"" in html, "must fall back to the PNG base image"
    # Overlay coordinate system + selection boxes are untouched by the vector swap.
    assert "left-ov-${p.page_index}" in html
    assert ".overlay-layer" in html and ".src-box" in html

    # ---- Task W4-1 UI: spans-aware .dst-text-preview rendering ----
    assert "dst-text-preview" in html
    assert "function spanRuns" in html and "buildStyledPreview" in html
    assert "dst_start" in html and "dst_end" in html
    assert "sp-b" in html and "sp-i" in html, "bold/italic span classes must exist"

    # ---- Task W4-3B: professional visual system ----
    assert "--bg: #0b1120" in html
    assert "--surface: #111827" in html
    assert "--elevated: #1e293b" in html
    assert "rgba(148,163,184,0.16)" in html or "rgba(148, 163, 184, 0.16)" in html
    assert "linear-gradient(135deg, #6366f1 0%, #38bdf8 100%)" in html
    assert "radial-gradient(rgba(148,163,184,0.13) 1px, transparent 1px)" in html, "dot-grid canvas texture"
    assert "::-webkit-scrollbar-thumb" in html, "thin dark custom scrollbars"
    assert ".tb-sep" in html, "top bar grouping separators"
    assert 'id="filePill"' in html and "has-file" in html, "styled file capsule hiding the native input"
    assert 'id="dropzone"' in html and "dragover" in html, "empty-state dropzone"
    assert 'id="progressFill"' in html and 'id="statusCapsule"' in html, "3px progress bar + status lamp"
    assert "animation: breathe" in html and "@keyframes breathe" in html, "breathing status lamp animation"
    assert "backdrop-filter: blur(" in html, "frosted warning/glossary drawers"
    assert ".pane-head" in html and "原稿视图" in html and "译文活画布" in html, "sticky pane headers"
    assert ".page-badge" in html, "P1/P2 page badges"
    assert "border-radius: 50%" in html, "round white-bordered handles"
    assert ".ins-tools .tgroup" in html, "grouped inspector tool rows"

    # ---- No new runtime dependency beyond the browser-side PDF.js ----
    assert "unpkg.com" not in html
    assert html.count("cdn.jsdelivr.net") == 1


def test_api_jobs_list_delete_and_ttl_reaper(tmp_path: Path, make_sample_pdf) -> None:
    """GET lists workspaces newest-first, DELETE shreds one (404 for unknown), TTL reaper only expires old ones."""
    import os
    import time as _time

    from fidelpdf.server.app import cleanup_expired_workspaces

    ws_root = tmp_path / "hist_ws"
    app = create_app(workspace_root=ws_root)
    client = TestClient(app)

    created: list[str] = []
    for i in range(2):
        with open(make_sample_pdf(), "rb") as f:
            resp = client.post(
                "/api/v1/jobs",
                files={"file": (f"sample{i}.pdf", f, "application/pdf")},
                data={"src_lang": "en", "dst_lang": "zh", "preset": "general", "provider": "mock"},
            )
        assert resp.status_code == 200, resp.text
        created.append(resp.json()["job_id"])

    # ---- GET /api/v1/jobs ----
    r_list = client.get("/api/v1/jobs")
    assert r_list.status_code == 200, r_list.text
    jobs = r_list.json()["jobs"]
    listed_ids = [j["job_id"] for j in jobs]
    assert set(created).issubset(set(listed_ids)), (created, listed_ids)
    for j in jobs:
        assert j["filename"] == "upload.pdf"
        assert isinstance(j["page_count"], int)
        assert isinstance(j["langs"], list)
        assert j["updated_at"] >= j["created_at"] - 1e-6
    # Newest activity first.
    stamps = [j["updated_at"] for j in jobs]
    assert stamps == sorted(stamps, reverse=True), stamps

    # ---- DELETE 404 for an unknown job ----
    r_404 = client.delete("/api/v1/jobs/job_does_not_exist")
    assert r_404.status_code == 404, r_404.text

    # ---- DELETE physically removes the workspace ----
    target = created[0]
    target_dir = ws_root / target
    assert target_dir.is_dir()
    r_del = client.delete(f"/api/v1/jobs/{target}")
    assert r_del.status_code == 200, r_del.text
    assert r_del.json()["deleted"] == target
    assert not target_dir.exists(), "workspace directory was not shredded"
    assert target not in [j["job_id"] for j in client.get("/api/v1/jobs").json()["jobs"]]
    # The surviving job is untouched.
    assert (ws_root / created[1]).is_dir()

    # ---- TTL reaper: only stale directories go ----
    reap_root = tmp_path / "reap_ws"
    stale = reap_root / "job_stale"
    fresh = reap_root / "job_fresh"
    hidden = reap_root / ".cache"
    plain_file = reap_root / "notes.txt"
    for d in (stale, fresh, hidden):
        d.mkdir(parents=True)
        (d / "base_ir.json").write_text("{}", encoding="utf-8")
    plain_file.write_text("keep me", encoding="utf-8")

    old = _time.time() - 30 * 3600
    os.utime(stale, (old, old))
    os.utime(hidden, (old, old))

    removed = cleanup_expired_workspaces(reap_root, 24.0)
    assert removed == ["job_stale"], removed
    assert not stale.exists()
    assert fresh.is_dir(), "unexpired workspace must survive"
    assert hidden.is_dir(), "hidden directories must be ignored"
    assert plain_file.is_file(), "non-directory entries must be ignored"

    # ttl <= 0 disables the sweep entirely.
    os.utime(fresh, (old, old))
    assert cleanup_expired_workspaces(reap_root, 0.0) == []
    assert cleanup_expired_workspaces(reap_root, -5.0) == []
    assert fresh.is_dir()
    # A non-existent root is a no-op, not an exception.
    assert cleanup_expired_workspaces(tmp_path / "nope", 24.0) == []


def test_workbench_html_includes_history_drawer_and_restore() -> None:
    """History drawer, DELETE wiring, localStorage restore, and every legacy DOM id survive."""
    from fidelpdf.server.app import _STATIC_INDEX

    html = _STATIC_INDEX.read_text(encoding="utf-8")

    required_ids = [
        "pdfFile", "dstLang", "preset", "pagesSpec", "btnStart", "zoomSelect", "chkBoxes",
        "chkVectorLeft", "btnWarn", "warnCount", "btnGlossary", "exportMode", "btnExport",
        "status", "workspaceMain", "leftPane", "rightPane", "warnPanel", "warnList",
        "glossaryDrawer", "glossaryRows", "glossaryStatus", "inspector", "insId", "insMeta",
        "insSrc", "insText",
        # W5-3 additions
        "btnHistory", "historyDrawer", "historyList",
    ]
    missing = [i for i in required_ids if f'id="{i}"' not in html]
    assert not missing, f"missing DOM ids: {missing}"

    # History drawer wiring
    assert "历史任务" in html
    assert "openHistory" in html and "loadHistory" in html and "closeHistory" in html
    assert "deleteJob" in html and "粉碎删除" in html
    assert 'method: "DELETE"' in html, "must call DELETE for shredding"
    assert "/api/v1/jobs`" in html or '"/api/v1/jobs"' in html, "must list jobs from the API"

    # Refresh restore contract
    assert "localStorage" in html
    assert "fidelpdf.lastJob" in html
    assert "restoreLastJob" in html
    assert "rememberJob" in html and "forgetJob" in html
    assert "resetToEmptyState" in html, "404 restore must fall back to the dropzone"
    assert "openJob" in html

    # Existing Wave 4 contract still intact
    assert "page-canvas" in html and "syncVectorViews" in html
    assert "function spanRuns" in html and "buildStyledPreview" in html
    assert 'id="dropzone"' in html and 'id="progressFill"' in html
    assert "backdrop-filter: blur(" in html



