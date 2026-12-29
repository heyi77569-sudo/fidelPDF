"""Unit tests for production backend hardening (upload streaming/caps, queue backpressure, IP anti-spoofing, slicing, refunds, OTP limits)."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pikepdf
import pytest

from fidelpdf.platform.adapters.payment_creem import CreemGateway
from fidelpdf.platform.api.app import create_app
from fidelpdf.platform.api.deps import resolve_client_ip
from fidelpdf.platform.config import load_platform_settings
from fidelpdf.platform.db.session import Database
from fidelpdf.platform.ids import new_uuid7
from fidelpdf.platform.protocols import RateLimitExceededError
from fidelpdf.platform.services.auth_service import AuthService
from fidelpdf.platform.services.ledger import LedgerGrantResult
from fidelpdf.platform.services.preview_render import slice_pdf_to_unlocked_pages
from tests.load.locustfile import build_synthetic_pdf_bytes
from tests.test_platform_api import _make_stub_container


def _fake_request(peer_ip: str, headers: dict[str, str], trusted: tuple[str, ...] = ("127.0.0.1/32", "172.16.0.0/12", "10.0.0.0/8")) -> Any:
    settings = SimpleNamespace(trusted_proxy_cidrs=trusted)
    container = SimpleNamespace(settings=settings)
    app = SimpleNamespace(state=SimpleNamespace(container=container))
    return SimpleNamespace(
        app=app,
        client=SimpleNamespace(host=peer_ip),
        headers={k.lower(): v for k, v in headers.items()},
    )


def test_trusted_proxy_ip_anti_spoofing() -> None:
    # Direct untrusted internet client spoofing headers -> headers MUST be ignored
    req_spoof = _fake_request(
        "203.0.113.9",
        {"x-forwarded-for": "1.2.3.4", "x-real-ip": "5.6.7.8"},
    )
    assert resolve_client_ip(req_spoof) == "203.0.113.9"

    # Trusted Docker bridge proxy forwarding X-Real-IP -> honored
    req_real = _fake_request("172.18.0.2", {"x-real-ip": "198.51.100.42"})
    assert resolve_client_ip(req_real) == "198.51.100.42"

    # Trusted proxy with multi-hop XFF -> picks rightmost untrusted hop (blocks client prepended spoof)
    req_xff = _fake_request("172.18.0.2", {"x-forwarded-for": "9.9.9.9, 198.51.100.77, 10.0.0.5"})
    assert resolve_client_ip(req_xff) == "198.51.100.77"


def test_slice_pdf_to_unlocked_pages_mono_and_dual_alt(tmp_path: Path) -> None:
    # 5-page mono PDF -> keep only pages 1 and 3 (0-based) => strictly 2 pages
    mono_pdf = tmp_path / "out_mono.pdf"
    mono_pdf.write_bytes(build_synthetic_pdf_bytes(num_pages=5))
    kept_mono = slice_pdf_to_unlocked_pages(mono_pdf, [1, 3], mode="mono")
    assert kept_mono == 2
    with pikepdf.open(mono_pdf) as pdf:
        assert len(pdf.pages) == 2

    # 10-page dual_alt PDF (5 source+translated pairs) -> keep pages 0 and 4 => strictly 4 pages
    alt_pdf = tmp_path / "out_dual_alt.pdf"
    alt_pdf.write_bytes(build_synthetic_pdf_bytes(num_pages=10))
    kept_alt = slice_pdf_to_unlocked_pages(alt_pdf, [0, 4], mode="dual_alt")
    assert kept_alt == 4
    with pikepdf.open(alt_pdf) as pdf:
        assert len(pdf.pages) == 4


def test_creem_refund_and_chargeback_webhook_parsing() -> None:
    gw = CreemGateway(api_key="k", webhook_secret="whsec_ref_test")
    oid = new_uuid7()
    for ev_name in ("refund.created", "chargeback.created", "dispute.created"):
        body = json.dumps(
            {
                "eventType": ev_name,
                "object": {
                    "order": {"id": f"ord_{ev_name}", "amount": 1499},
                    "metadata": {"internal_order_id": str(oid)},
                },
            }
        ).encode("utf-8")
        sig = gw.sign_payload(body)
        parsed = gw.verify_and_parse_webhook(raw_body=body, headers={"creem-signature": sig})
        assert parsed.event_type == "refunded"
        assert parsed.provider_order_id == f"ord_{ev_name}"
        assert parsed.internal_order_id == oid


def test_db_pool_and_pg_timeout_settings() -> None:
    db = Database("postgresql+asyncpg://u:p@127.0.0.1:5432/db", pool_recycle=1800, pool_timeout=10)
    try:
        pool = db.engine.pool
        assert getattr(pool, "_recycle", None) == 1800
        assert getattr(pool, "_timeout", None) == 10
    finally:
        db.engine.sync_engine.dispose()


@pytest.mark.asyncio
async def test_streaming_upload_size_cap_page_cap_queue_503_and_user_429(tmp_path: Path) -> None:
    state = {"queue_depth": 0, "user_active": 0}

    def _qh(sql: str, _params: dict[str, Any]) -> Any:
        if "JOIN jobs j ON j.id = t.job_id" in sql:
            return state["user_active"]
        if "FROM task_queue WHERE status IN" in sql:
            return state["queue_depth"]
        return None

    ctr = _make_stub_container(tmp_path, query_handler=_qh)
    ctr.settings = load_platform_settings(
        {
            "FIDELPDF_WORKSPACE_ROOT": str(tmp_path / "ws"),
            "JWT_SECRET": "j" * 40,
            "FIDELPDF_MAX_UPLOAD_MB": "1",
            "FIDELPDF_MAX_PDF_PAGES": "5",
            "FIDELPDF_MAX_QUEUE_DEPTH": "10",
            "FIDELPDF_USER_MAX_CONCURRENT_JOBS": "2",
        }
    )
    app = create_app(container=ctr, start_background=False)  # type: ignore[arg-type]
    uid = new_uuid7()
    user_jwt = ctr.auth.issue_access_token(user_id=uid, email="u@test.com", role="user", token_version=1)
    headers = {"Authorization": f"Bearer {user_jwt}"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api.test") as client:
        # 1) Global queue backpressure -> 503 ERR_QUEUE_FULL
        state["queue_depth"] = 10
        r503 = await client.post("/api/v1/jobs", files={"file": ("a.pdf", b"%PDF-1.7 x", "application/pdf")}, headers=headers)
        assert r503.status_code == 503 and r503.json()["code"] == "ERR_QUEUE_FULL"
        state["queue_depth"] = 0

        # 2) Per-user concurrent cap -> 429 ERR_CONCURRENT_LIMIT
        state["user_active"] = 2
        r429 = await client.post("/api/v1/jobs", files={"file": ("a.pdf", b"%PDF-1.7 x", "application/pdf")}, headers=headers)
        assert r429.status_code == 429 and r429.json()["code"] == "ERR_CONCURRENT_LIMIT"
        state["user_active"] = 0

        # 3) Streaming upload exceeding 1MB cap -> 413 ERR_FILE_TOO_LARGE
        oversized = b"%PDF-1.7\n" + (b"0" * (1024 * 1024 + 128))
        r413 = await client.post("/api/v1/jobs", files={"file": ("big.pdf", oversized, "application/pdf")}, headers=headers)
        assert r413.status_code == 413 and r413.json()["code"] == "ERR_FILE_TOO_LARGE"

        # 4) Page-bomb PDF exceeding max_pdf_pages=5 -> 400 ERR_TOO_MANY_PAGES
        six_page_pdf = build_synthetic_pdf_bytes(num_pages=6)
        r400 = await client.post("/api/v1/jobs", files={"file": ("6p.pdf", six_page_pdf, "application/pdf")}, headers=headers)
        assert r400.status_code == 400 and r400.json()["code"] == "ERR_TOO_MANY_PAGES"

        # 5) Happy-path streaming upload (2-page valid PDF) -> 200 OK & persisted via storage.put_file()
        two_page_pdf = build_synthetic_pdf_bytes(num_pages=2)
        r200 = await client.post("/api/v1/jobs", files={"file": ("ok.pdf", two_page_pdf, "application/pdf")}, headers=headers)
        assert r200.status_code == 200
        body200 = r200.json()
        assert body200["page_count"] == 2 and body200["status"] == "queued"
        jid_hex = body200["job_id"].replace("-", "")
        assert await ctr.storage.exists(f"job_{jid_hex}/upload.pdf") is True


@pytest.mark.asyncio
async def test_otp_per_ip_hourly_rate_limit() -> None:
    sent: list[str] = []

    class _FakeSess:
        @contextlib.asynccontextmanager
        async def begin(self):
            yield

        async def execute(self, _stmt: Any, _params: Any = None) -> Any:
            return SimpleNamespace(scalar_one=lambda: 0, scalar_one_or_none=lambda: None)

    @contextlib.asynccontextmanager
    async def _sf():
        yield _FakeSess()

    class _CapNotifier:
        async def send_otp_email(self, *, to_email: str, code: str, ttl_minutes: int) -> None:
            _ = (code, ttl_minutes)
            sent.append(to_email)

    svc = AuthService(
        session_factory=_sf,  # type: ignore[arg-type]
        auth_provider=SimpleNamespace(generate_otp_code=lambda: ("123456", "h")),  # type: ignore[arg-type]
        notifier=_CapNotifier(),  # type: ignore[arg-type]
        otp_cooldown_seconds=60,
        otp_ip_hourly_limit=3,
    )
    for i in range(3):
        await svc.send_email_otp(f"u{i}@example.com", client_ip_key="iphash_abc")
    assert len(sent) == 3

    with pytest.raises(RateLimitExceededError) as exc:
        await svc.send_email_otp("u4@example.com", client_ip_key="iphash_abc")
    assert exc.value.code == "ERR_OTP_IP_RATE_LIMIT"


@pytest.mark.asyncio
async def test_webhook_route_dispatches_refund_to_ledger(tmp_path: Path) -> None:
    ctr = _make_stub_container(tmp_path)
    refunds: list[str] = []

    async def _process_refund(*, order_id: Any, provider_order_id: str, reason: str = "") -> LedgerGrantResult:
        _ = (order_id, reason)
        dup = provider_order_id in refunds
        if not dup:
            refunds.append(provider_order_id)
        return LedgerGrantResult(granted_credits=0 if dup else -15, balance_after=0, already_processed=dup)

    ctr.ledger.process_order_refund = _process_refund
    app = create_app(container=ctr, start_background=False)  # type: ignore[arg-type]
    oid = new_uuid7()
    body = json.dumps(
        {
            "eventType": "chargeback.created",
            "object": {"order": {"id": "ord_cb_1", "amount": 499}, "metadata": {"internal_order_id": str(oid)}},
        }
    ).encode("utf-8")
    sig = ctr.payment.sign_payload(body)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api.test") as client:
        r1 = await client.post("/api/v1/webhooks/payment", content=body, headers={"creem-signature": sig})
        r2 = await client.post("/api/v1/webhooks/payment", content=body, headers={"creem-signature": sig})
    assert r1.status_code == 200 and r1.json()["refunded"] is True and r1.json()["delta_credits"] == -15 and r1.json()["already_processed"] is False
    assert r2.status_code == 200 and r2.json()["refunded"] is True and r2.json()["delta_credits"] == 0 and r2.json()["already_processed"] is True
