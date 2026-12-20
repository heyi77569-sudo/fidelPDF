"""Tests for FIX-038: shared clean_base.pdf across target languages and parse_key reuse."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from fidelpdf.pipeline import FidelPDFEngine
from fidelpdf.server.app import create_app


def _wait_lang_ready(client: TestClient, job_id: str, lang: str) -> dict:
    for _ in range(50):
        r = client.get(f"/api/v1/jobs/{job_id}/ir?lang={lang}")
        if r.status_code == 200:
            data = r.json()
            if data["pages"][0]["blocks"][0]["dst_text"] is not None:
                return data
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for job={job_id} lang={lang}")


def test_translate_existing_job_to_second_language_reuses_base_without_reparsing(
    tmp_path: Path, make_sample_pdf, monkeypatch
) -> None:
    src = make_sample_pdf()
    parse_calls = 0
    orig_parse = FidelPDFEngine.parse

    def spy_parse(self, *args, **kwargs):
        nonlocal parse_calls
        parse_calls += 1
        return orig_parse(self, *args, **kwargs)

    monkeypatch.setattr(FidelPDFEngine, "parse", spy_parse)

    ws_root = tmp_path / "shared_ws"
    app = create_app(workspace_root=ws_root)
    client = TestClient(app)

    with open(src, "rb") as f:
        r1 = client.post(
            "/api/v1/jobs",
            files={"file": ("sample.pdf", f, "application/pdf")},
            data={"src_lang": "en", "dst_lang": "zh", "preset": "general", "provider": "mock"},
        )
    assert r1.status_code == 200
    assert r1.json()["reused_base"] is False
    job_id = r1.json()["job_id"]
    _wait_lang_ready(client, job_id, "zh")
    assert parse_calls == 1

    # Calling /translate for a brand new language must NOT re-run Pass 0-5 parse.
    r2 = client.post(
        f"/api/v1/jobs/{job_id}/translate",
        json={"dst_lang": "es", "provider": "mock"},
    )
    assert r2.status_code == 200
    assert r2.json()["reused_base"] is True
    assert r2.json()["cached"] is False
    _wait_lang_ready(client, job_id, "es")
    assert parse_calls == 1

    # Both languages share the single clean_base.pdf and appear in job history.
    assert (ws_root / job_id / "clean_base.pdf").is_file()
    assert not (ws_root / job_id / "clean_base_es.pdf").exists()
    jobs = client.get("/api/v1/jobs").json()["jobs"]
    entry = next(j for j in jobs if j["job_id"] == job_id)
    assert sorted(entry["langs"]) == ["es", "zh"]

    # Requesting an already-translated language returns cached=True immediately.
    r3 = client.post(
        f"/api/v1/jobs/{job_id}/translate",
        json={"dst_lang": "zh", "provider": "mock"},
    )
    assert r3.status_code == 200
    assert r3.json()["cached"] is True
    assert parse_calls == 1


def test_reupload_same_pdf_reuses_parsed_base_and_keeps_independent_workspaces(
    tmp_path: Path, make_sample_pdf, monkeypatch
) -> None:
    src = make_sample_pdf()
    parse_calls = 0
    orig_parse = FidelPDFEngine.parse

    def spy_parse(self, *args, **kwargs):
        nonlocal parse_calls
        parse_calls += 1
        return orig_parse(self, *args, **kwargs)

    monkeypatch.setattr(FidelPDFEngine, "parse", spy_parse)

    ws_root = tmp_path / "reuse_ws"
    app = create_app(workspace_root=ws_root)
    client = TestClient(app)

    with open(src, "rb") as f:
        r1 = client.post(
            "/api/v1/jobs",
            files={"file": ("sample.pdf", f, "application/pdf")},
            data={"src_lang": "en", "dst_lang": "zh", "preset": "general", "provider": "mock"},
        )
    assert r1.status_code == 200 and r1.json()["reused_base"] is False
    job1 = r1.json()["job_id"]
    _wait_lang_ready(client, job1, "zh")
    assert parse_calls == 1

    with open(src, "rb") as f:
        r2 = client.post(
            "/api/v1/jobs",
            files={"file": ("sample.pdf", f, "application/pdf")},
            data={"src_lang": "en", "dst_lang": "es", "preset": "general", "provider": "mock"},
        )
    assert r2.status_code == 200 and r2.json()["reused_base"] is True
    job2 = r2.json()["job_id"]
    assert job2 != job1
    _wait_lang_ready(client, job2, "es")
    assert parse_calls == 1

    # Deleting job1 must leave job2 intact.
    assert client.delete(f"/api/v1/jobs/{job1}").status_code == 200
    assert (ws_root / job2 / "clean_base.pdf").is_file()

    # Changing translate_images=true misses parse_key cache and re-parses.
    with open(src, "rb") as f:
        r3 = client.post(
            "/api/v1/jobs",
            files={"file": ("sample.pdf", f, "application/pdf")},
            data={"src_lang": "en", "dst_lang": "fr", "preset": "general", "provider": "mock", "translate_images": "true"},
        )
    assert r3.status_code == 200 and r3.json()["reused_base"] is False
    assert parse_calls == 2


def test_index_html_exposes_shared_base_language_switch() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert 'id="btnSwitchLang"' in html
    assert "/translate" in html
    assert "job.reused_base" in html
