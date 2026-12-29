"""Unit tests for production logging: JSON format, secret redaction, size+time slicing, gzip, retention."""

from __future__ import annotations

import gzip
import json
import logging
import os
import time
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from fidelpdf.platform.logging_config import (
    JOB_ID_CTX,
    REQUEST_ID_CTX,
    JsonLogFormatter,
    SensitiveDataFilter,
    SizedTimedRotatingFileHandler,
    configure_platform_logging,
    mask_sensitive_text,
    purge_old_logs,
)


def test_secret_masking_and_json_context_injection() -> None:
    masked = mask_sensitive_text(
        "Bearer eyJhbGciOiJIUzI1NiJ9.secret postgresql+asyncpg://fidelpdf:super_pw@db:5432/fidelpdf sk-abc123456789 api_key=my_secret_99"
    )
    assert "super_pw" not in masked
    assert "eyJhbGci" not in masked
    assert "sk-abc123456789" not in masked
    assert "my_secret_99" not in masked

    flt = SensitiveDataFilter("api")
    fmt = JsonLogFormatter()
    tok_r = REQUEST_ID_CTX.set("req-trace-42")
    tok_j = JOB_ID_CTX.set("job-uuid-99")
    try:
        rec = logging.LogRecord("test.logger", logging.INFO, __file__, 10, "Connecting %s", ("postgresql://u:pw123@h/db",), None)
        assert flt.filter(rec) is True
        line = fmt.format(rec)
    finally:
        REQUEST_ID_CTX.reset(tok_r)
        JOB_ID_CTX.reset(tok_j)

    data = json.loads(line)
    assert data["service"] == "api"
    assert data["request_id"] == "req-trace-42"
    assert data["job_id"] == "job-uuid-99"
    assert "pw123" not in data["msg"]
    assert data["ts"].endswith("+00:00")


def test_sized_timed_handler_slices_by_size_and_compresses_gzip(tmp_path: Path) -> None:
    log_file = tmp_path / "api_p100.log"
    handler = SizedTimedRotatingFileHandler(
        log_file,
        max_bytes=256,
        retention_days=14,
        max_total_bytes=10 * 1024 * 1024,
        compress=True,
    )
    handler.setFormatter(JsonLogFormatter())
    lg = logging.getLogger("fidelpdf.test.slicer")
    lg.handlers = [handler]
    lg.setLevel(logging.INFO)
    lg.propagate = False
    try:
        for i in range(12):
            lg.info("payload-slice-%d %s", i, "x" * 60)
    finally:
        handler.close()
        lg.handlers = []

    gz_files = sorted(tmp_path.glob("api_p100.log.*.gz"))
    assert len(gz_files) >= 2, f"Expected multiple gzipped slices, got {list(tmp_path.iterdir())}"
    with gzip.open(gz_files[0], "rt", encoding="utf-8") as fh:
        first_line = fh.readline()
    parsed = json.loads(first_line)
    assert parsed["logger"] == "fidelpdf.test.slicer"


def test_purge_old_logs_enforces_age_and_total_disk_cap_without_touching_active_log(tmp_path: Path) -> None:
    now = time.time()
    active = tmp_path / "worker_p99.log"
    active.write_bytes(b"active-stream" * 100)
    old_gz = tmp_path / "worker_p99.log.2026-01-01.gz"
    old_gz.write_bytes(b"old-data")
    os.utime(old_gz, (now - 20 * 86400, now - 20 * 86400))

    recent_a = tmp_path / "worker_p99.log.2026-12-27.gz"
    recent_a.write_bytes(b"a" * 600)
    os.utime(recent_a, (now - 2 * 86400, now - 2 * 86400))

    recent_b = tmp_path / "worker_p99.log.2026-12-28.gz"
    recent_b.write_bytes(b"b" * 600)
    os.utime(recent_b, (now - 1 * 86400, now - 1 * 86400))

    # Cap at 700 bytes -> must delete 20d-old file AND oldest recent_a (600B), keeping recent_b (600B) & active .log
    deleted = purge_old_logs(tmp_path, retention_days=14, max_total_bytes=700, now_ts=now)
    assert old_gz.name in deleted
    assert recent_a.name in deleted
    assert recent_b.exists() is True
    assert active.exists() is True


@pytest.mark.asyncio
async def test_api_propagates_request_id_and_writes_json_log_file(tmp_path: Path) -> None:
    from fidelpdf.platform.api.app import create_app

    active = configure_platform_logging(service="api-test", log_dir=tmp_path, level="INFO", log_format="json")
    assert active is not None and active.exists()
    try:
        app = create_app(container=None, start_background=False)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r1 = await client.get("/api/v1/billing/packs", headers={"X-Request-ID": "trace-custom-123"})
            r2 = await client.get("/api/v1/billing/packs")

        assert r1.status_code == 200
        assert r1.headers.get("x-request-id") == "trace-custom-123"
        assert r2.status_code == 200
        assert len(r2.headers.get("x-request-id") or "") >= 16

        for h in list(logging.getLogger().handlers):
            h.flush()
        lines = [json.loads(ln) for ln in active.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert any(ln.get("request_id") == "trace-custom-123" and ln.get("path") == "/api/v1/billing/packs" for ln in lines)
    finally:
        root = logging.getLogger()
        for h in list(root.handlers):
            root.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass
