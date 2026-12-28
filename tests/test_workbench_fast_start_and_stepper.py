"""Tests for Fast-Start 2-phase async parsing, 8-step SSE progress, Review Queue, and 4-lang UI UX."""

from __future__ import annotations

import json
from pathlib import Path

import pikepdf
import pypdfium2 as pdfium
from fastapi.testclient import TestClient

from fidelpdf.server.app import create_app


def _make_multipage_pdf(path: Path, n_pages: int) -> Path:
    pdf = pikepdf.new()
    font = pikepdf.Dictionary(
        {"/Type": pikepdf.Name("/Font"), "/Subtype": pikepdf.Name("/Type1"), "/BaseFont": pikepdf.Name("/Helvetica")}
    )
    for i in range(n_pages):
        page = pdf.add_blank_page(page_size=(595, 842))
        page["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
        body = (
            f"BT /F1 14 Tf 60 760 Td (Chapter {i + 1}: Industrial Overview) Tj ET\n"
            f"BT /F1 11 Tf 60 720 Td (Page {i + 1} paragraph describes system reliability and layout.) Tj ET\n"
        )
        page.Contents = pdf.make_stream(body.encode("latin-1"))
    pdf.save(path)
    return path


def _collect_sse_events(client: TestClient, url: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    cur_ev = ""
    with client.stream("GET", url) as resp:
        assert resp.status_code == 200
        for raw_line in resp.iter_lines():
            line = raw_line.strip()
            if line.startswith("event:"):
                cur_ev = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                payload = json.loads(line.split(":", 1)[1].strip())
                events.append((cur_ev, payload))
                if cur_ev in ("job_completed", "error"):
                    break
    return events


def test_async_parse_fast_start_long_doc_streams_first_pages_and_completes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("FIDELPDF_VISION_LAYOUT", "0")
    monkeypatch.setenv("FIDELPDF_VISION_OCR", "0")
    src = _make_multipage_pdf(tmp_path / "five_pages.pdf", 5)
    app = create_app(workspace_root=tmp_path / "ws_fast")
    with TestClient(app) as client:
        with open(src, "rb") as f:
            resp = client.post(
                "/api/v1/jobs",
                files={"file": ("five_pages.pdf", f, "application/pdf")},
                data={
                    "src_lang": "en",
                    "dst_lang": "zh",
                    "preset": "general",
                    "provider": "mock",
                    "async_parse": "true",
                    "fast_first_pages": "2",
                },
            )
        assert resp.status_code == 200
        job = resp.json()
        job_id = job["job_id"]
        assert job["async_parse"] is True
        assert job["fast_start"] is True
        assert job["page_count"] == 5
        assert len(job["pages_meta"]) == 5

        events = _collect_sse_events(client, f"/api/v1/jobs/{job_id}/events?lang=zh")
        ev_names = [e for e, _ in events]
        assert "error" not in ev_names, f"Unexpected error event: {events[-1]}"
        assert "job_completed" in ev_names

        steps_seen = {d.get("step") for e, d in events if e == "stage_changed" and d.get("step")}
        for expected in ("parse_layout", "pre_analyze", "parse_rest", "ai_translate", "redraw_images", "build_pdf"):
            assert expected in steps_seen

        ready_order = [d["page_index"] for e, d in events if e == "page_ready"]
        assert sorted(set(ready_order)) == [0, 1, 2, 3, 4]
        # Phase A pages (0, 1) must arrive before Phase B pages (2, 3, 4).
        assert max(ready_order.index(0), ready_order.index(1)) < min(
            ready_order.index(2), ready_order.index(3), ready_order.index(4)
        )

        # Verify clean_base.pdf stripped all 5 pages with zero ghost text.
        cb_path = tmp_path / "ws_fast" / job_id / "clean_base.pdf"
        assert cb_path.is_file()
        doc_cb = pdfium.PdfDocument(str(cb_path))
        try:
            for idx in range(5):
                assert doc_cb[idx].get_textpage().get_text_range().strip() == ""
        finally:
            doc_cb.close()

        # Export works across all 5 pages and second async upload hits reused_base cache.
        r_exp = client.post(f"/api/v1/jobs/{job_id}/export", json={"lang": "zh", "mode": "mono"})
        assert r_exp.status_code == 200
        with open(src, "rb") as f:
            r2 = client.post(
                "/api/v1/jobs",
                files={"file": ("five_pages.pdf", f, "application/pdf")},
                data={"src_lang": "en", "dst_lang": "de", "provider": "mock", "async_parse": "true"},
            )
        assert r2.status_code == 200
        j2 = r2.json()
        assert j2["reused_base"] is True
        assert j2["fast_start"] is False
        ev2 = _collect_sse_events(client, f"/api/v1/jobs/{j2['job_id']}/events?lang=de")
        assert any(e == "job_completed" for e, _ in ev2)


def test_async_parse_short_doc_skips_rest_steps(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("FIDELPDF_VISION_LAYOUT", "0")
    monkeypatch.setenv("FIDELPDF_VISION_OCR", "0")
    src = _make_multipage_pdf(tmp_path / "two_pages.pdf", 2)
    app = create_app(workspace_root=tmp_path / "ws_short")
    with TestClient(app) as client:
        with open(src, "rb") as f:
            resp = client.post(
                "/api/v1/jobs",
                files={"file": ("two_pages.pdf", f, "application/pdf")},
                data={"src_lang": "en", "dst_lang": "zh", "provider": "mock", "async_parse": "true", "fast_first_pages": "3"},
            )
        assert resp.status_code == 200
        job = resp.json()
        assert job["fast_start"] is False
        events = _collect_sse_events(client, f"/api/v1/jobs/{job['job_id']}/events?lang=zh")
        skipped = {d.get("step") for e, d in events if e == "stage_changed" and d.get("status") == "skipped"}
        assert "parse_rest" in skipped
        assert "ocr_rest" in skipped
        assert any(e == "job_completed" for e, _ in events)


def test_workbench_stepper_review_queue_and_i18n_contracts(tmp_path: Path) -> None:
    app = create_app(workspace_root=tmp_path / "ws_ui")
    client = TestClient(app)
    assert client.get("/static/workbench_ux.css").status_code == 200
    r_js = client.get("/static/workbench_ux.js")
    assert r_js.status_code == 200
    js = r_js.text
    for key in ("parse_layout", "ocr_images", "pre_analyze", "parse_rest", "ocr_rest", "ai_translate", "redraw_images", "build_pdf"):
        assert key in js
    for loc in ("zh:", "en:", "ja:", "de:"):
        assert loc in js

    html = client.get("/").text
    for marker in (
        "/static/workbench_ux.css",
        "/static/workbench_ux.js",
        "reviewGuideBar",
        "stepperPopover",
        "uiLangSelect",
        'fd.append("async_parse", "true")',
    ):
        assert marker in html


def test_concurrent_preview_render_and_phase_b_clean_base_replace_no_winerror5(tmp_path: Path) -> None:
    """Concurrent Pass 9 single-page preview renders must never trigger WinError 5 on clean_base replace."""
    from concurrent.futures import ThreadPoolExecutor

    from fidelpdf.ir.schema import PageIR, PagePreflight
    from fidelpdf.passes.pass5_clean_base import run_pass5_clean_base
    from fidelpdf.passes.pass9_writer import render_single_page_pdf

    src = _make_multipage_pdf(tmp_path / "conc.pdf", 4)
    cb = tmp_path / "clean_base.pdf"
    pages = [
        PageIR(
            page_index=i,
            width=595.0,
            height=842.0,
            media_box=[0.0, 0.0, 595.0, 842.0],
            crop_box=[0.0, 0.0, 595.0, 842.0],
            preflight=PagePreflight(page_type="native", route_channel="native_vector"),
            blocks=[],
        )
        for i in range(4)
    ]
    run_pass5_clean_base(src, cb, pages[:2])

    errors: list[Exception] = []

    def _reader_loop() -> None:
        try:
            for k in range(12):
                render_single_page_pdf(cb, pages[0], tmp_path / f"prev_{k % 3}.pdf")
        except Exception as exc:
            errors.append(exc)

    def _writer_loop() -> None:
        try:
            for _ in range(8):
                run_pass5_clean_base(src, cb, pages[2:], base_pdf_path=cb)
        except Exception as exc:
            errors.append(exc)

    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [pool.submit(_reader_loop), pool.submit(_reader_loop), pool.submit(_writer_loop)]
        for f in futs:
            f.result()
    assert not errors, f"Concurrent Windows replace errors: {errors}"


def test_fix079_same_language_passthrough_and_parallel_retries(monkeypatch, tmp_path: Path) -> None:
    import asyncio
    import json
    import time

    from fidelpdf.ir.schema import BlockIR, DocMeta, IRDocument, PageIR
    from fidelpdf.passes.pass6_translator import is_already_target_language, run_pass6_translate

    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    monkeypatch.setattr("fidelpdf.config.load_dotenv_file", lambda *a, **kw: None)

    assert is_already_target_language("两款石材岛台", "zh", "zh") is True
    assert is_already_target_language("透光石材 · 参考画面：Yushi Stone，2026 年", "zh", "zh") is True
    assert is_already_target_language("Please submit all signed copies before Friday.", "zh", "zh") is False
    assert is_already_target_language("两款石材岛台", "zh", "zh-TW") is False
    assert is_already_target_language("Hard alloy powder specification", "en", "en") is True
    assert is_already_target_language("硬质合金工艺简介", "ja", "zh") is False
    assert is_already_target_language("Bonjour tout le monde", "fr", "en") is False

    # Same-language document should skip pure target blocks with 0 LLM calls.
    calls: list[str] = []

    class _ZeroOrRetryProvider:
        model_name = "test-fix079-model"

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            if "terminology extractor" in system_prompt.lower():
                return json.dumps({"doc_summary": "Doc", "glossary": {}})
            req = json.loads(user_prompt)
            calls.extend(req.keys())
            if len(req) > 1:
                # Force echo validation failure on all 4 blocks to exercise concurrent retries.
                return json.dumps({k: v for k, v in req.items()}, ensure_ascii=False)
            await asyncio.sleep(0.15)
            return json.dumps({k: f"中文译文-{k}" for k in req}, ensure_ascii=False)

    p_same = PageIR(
        page_index=0,
        width=600.0,
        height=800.0,
        media_box=[0.0, 0.0, 600.0, 800.0],
        crop_box=[0.0, 0.0, 600.0, 800.0],
        blocks=[
            BlockIR(id="p0_b1", src_bbox=[10, 10, 200, 26], layout_bbox=[10, 10, 200, 26], raw_src_text="岛台 01 · 固定式", src_text="岛台 01 · 固定式"),
            BlockIR(id="p0_b2", src_bbox=[10, 30, 200, 46], layout_bbox=[10, 30, 200, 46], raw_src_text="透光石材 · Yushi Stone", src_text="透光石材 · Yushi Stone"),
        ],
    )
    ir_same = IRDocument(job_id="same_zh", doc_meta=DocMeta(source_lang="zh", target_lang="zh"), pages=[p_same])
    asyncio.run(run_pass6_translate(ir_same, _ZeroOrRetryProvider(), cache_path=tmp_path / "c1.json", max_concurrency=4))
    assert calls == []
    assert p_same.blocks[0].dst_text == "岛台 01 · 固定式"

    # Cross-language batch with 4 failing blocks should retry them concurrently (< 0.45s instead of >= 0.6s).
    p_en = PageIR(
        page_index=0,
        width=600.0,
        height=800.0,
        media_box=[0.0, 0.0, 600.0, 800.0],
        crop_box=[0.0, 0.0, 600.0, 800.0],
        blocks=[
            BlockIR(id=f"b{i}", src_bbox=[10, 10 + i * 20, 250, 26 + i * 20], layout_bbox=[10, 10 + i * 20, 250, 26 + i * 20], raw_src_text=f"English sentence number {i} for parallel retry test.", src_text=f"English sentence number {i} for parallel retry test.")
            for i in range(4)
        ],
    )
    ir_en = IRDocument(job_id="par_retry", doc_meta=DocMeta(source_lang="en", target_lang="zh"), pages=[p_en])
    t0 = time.monotonic()
    asyncio.run(run_pass6_translate(ir_en, _ZeroOrRetryProvider(), cache_path=tmp_path / "c2.json", max_concurrency=4))
    elapsed = time.monotonic() - t0
    assert elapsed < 0.48, f"Expected parallel per-block retries (<0.48s), got {elapsed:.2f}s"
    assert all((b.dst_text or "").startswith("中文译文-") for b in p_en.blocks)


def test_fix080_unigb_ucs2_cid_widths_and_decode() -> None:
    import pikepdf

    from fidelpdf.passes.pass2_parser import _parse_font_info

    cid_font = pikepdf.Dictionary(
        Type=pikepdf.Name("/Font"),
        Subtype=pikepdf.Name("/CIDFontType0"),
        BaseFont=pikepdf.Name("/STSong-Light"),
        DW=1000,
        W=pikepdf.Array(
            [
                1,
                pikepdf.Array([207]),  # CID 1 -> space (0x20)
                18,
                26,
                462,  # CID 18..26 -> '1'..'9'
                68,
                pikepdf.Array([427, 529, 415]),  # CID 68..70 -> 'c','d','e'
                86,
                pikepdf.Array([517]),  # CID 86 -> 'u'
            ]
        ),
    )
    type0 = pikepdf.Dictionary(
        Type=pikepdf.Name("/Font"),
        Subtype=pikepdf.Name("/Type0"),
        BaseFont=pikepdf.Name("/STSong-Light"),
        Encoding=pikepdf.Name("/UniGB-UCS2-H"),
        DescendantFonts=pikepdf.Array([cid_font]),
    )
    info = _parse_font_info("/F2", type0)
    assert info.is_unicode_cjk_cmap is True
    assert info.bytes_per_char == 2
    assert info.get_width_raw(ord(" ")) == 207.0
    assert info.get_width_raw(ord("1")) == 462.0
    assert info.get_width_raw(ord("u")) == 517.0
    assert info.get_width_raw(ord("c")) == 427.0
    assert info.get_width_raw(ord("厨")) == 1000.0
    assert info.decode_code(ord("厨")) == "厨"
    assert info.decode_code(ord("u")) == "u"
