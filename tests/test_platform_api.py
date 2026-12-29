"""FastAPI integration unit tests for commercial API (zero external PG/Docker needed)."""

from __future__ import annotations

import contextlib
import io
import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image

from fidelpdf.platform.adapters.auth import JwtAuthProvider
from fidelpdf.platform.adapters.payment_creem import CreemGateway
from fidelpdf.platform.adapters.storage import LocalStorageBackend, run_artifact_key
from fidelpdf.platform.api.app import create_app
from fidelpdf.platform.api.routes_admin import _validate_seo_payload
from fidelpdf.platform.config import load_platform_settings
from fidelpdf.platform.ids import new_uuid7
from fidelpdf.platform.protocols import (
    AuthError,
    InsufficientCreditsError,
    PlatformError,
    RateLimitExceededError,
)
from fidelpdf.platform.services.auth_service import AuthenticatedSession
from fidelpdf.platform.services.ledger import LedgerGrantResult


class _StubDb:
    def __init__(self, *, healthy: bool = True, query_handler: Any = None) -> None:
        self.healthy = healthy
        self._qh = query_handler

    async def ping(self) -> bool:
        return self.healthy

    @contextlib.asynccontextmanager
    async def session(self):
        class _FakeResult:
            def __init__(self, val: Any) -> None:
                self._val = val

            def scalar_one(self) -> Any:
                return self._val

            def scalar_one_or_none(self) -> Any:
                return self._val

            def scalars(self) -> Any:
                v = self._val if isinstance(self._val, list) else []
                return type("_S", (), {"all": lambda _s: v})()

            def mappings(self) -> Any:
                v = self._val
                return type(
                    "_M",
                    (),
                    {
                        "first": lambda _s: v[0] if isinstance(v, list) and v else (v if isinstance(v, dict) else None),
                        "all": lambda _s: v if isinstance(v, list) else ([v] if isinstance(v, dict) else []),
                    },
                )()

        class _FakeSess:
            def __init__(self, qh: Any) -> None:
                self._qh = qh

            @contextlib.asynccontextmanager
            async def begin(self):
                yield

            async def execute(self, stmt: Any, params: Any = None) -> _FakeResult:
                if self._qh is not None:
                    return _FakeResult(self._qh(str(stmt), params or {}))
                return _FakeResult(None)

        yield _FakeSess(self._qh)


class _StubEventBus:
    def __init__(self, healthy: bool = True) -> None:
        self._healthy = healthy

    def is_healthy(self) -> bool:
        return self._healthy

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass


@dataclass
class _StubContainer:
    settings: Any
    db: Any
    storage: Any
    vision: Any
    queue: Any
    event_bus: Any
    payment: Any
    auth: Any
    rate_limiter: Any
    notifier: Any
    ledger: Any
    auth_service: Any


def _make_stub_container(tmp_path: Path, *, query_handler: Any = None, rate_block: bool = False) -> _StubContainer:
    settings = load_platform_settings(
        {
            "FIDELPDF_WORKSPACE_ROOT": str(tmp_path),
            "JWT_SECRET": "j" * 40,
            "PAYMENT_WEBHOOK_SECRET": "whsec_unit_test",
            "FIDELPDF_OPS_SECRET": "ops_unit_secret",
        }
    )
    auth = JwtAuthProvider(secret=settings.jwt_secret, access_ttl_minutes=20)
    gw = CreemGateway(api_key="k", webhook_secret="whsec_unit_test")
    store = LocalStorageBackend(tmp_path / "storage")

    class _StubLedger:
        def __init__(self) -> None:
            self.grants: list[tuple[uuid.UUID, str]] = []

        async def grant_purchase_credits(self, *, order_id: uuid.UUID, provider_order_id: str, **_kw: Any) -> LedgerGrantResult:
            already = any(p == provider_order_id for _, p in self.grants)
            if not already:
                self.grants.append((order_id, provider_order_id))
            return LedgerGrantResult(granted_credits=0 if already else 80, balance_after=80, already_processed=already)

        async def unlock_job_pages(self, **_kw: Any) -> Any:
            raise InsufficientCreditsError("Not enough credits")

    class _StubAuthSvc:
        OTP_TTL_MINUTES = 10

        async def send_email_otp(self, email: str, *, client_ip_key: str = "") -> None:
            _ = (email, client_ip_key)
            pass

        async def verify_email_otp(self, *, email: str, code: str, guest_id: Any = None) -> AuthenticatedSession:
            if code != "123456":
                raise AuthError("Invalid verification code", code="ERR_OTP_INVALID")
            uid = new_uuid7()
            tok = auth.issue_access_token(user_id=uid, email=email, role="user", token_version=1)
            return AuthenticatedSession(uid, email.lower(), "user", 1, 0, tok, "ref_raw", claimed_guest_jobs=2 if guest_id else 0)

        async def assert_admin_active(self, claims: Any) -> None:
            if claims.role != "admin":
                raise PlatformError("Admin privileges required", status_code=403, code="ERR_FORBIDDEN")

    class _StubRateLimiter:
        async def check_guest_preview_limit(self, **_kw: Any) -> int:
            if rate_block:
                raise RateLimitExceededError("Guest limit exceeded")
            return 0

    class _StubQueue:
        async def enqueue(self, **_kw: Any) -> int:
            return 42

    return _StubContainer(
        settings=settings,
        db=_StubDb(query_handler=query_handler),
        storage=store,
        vision=None,
        queue=_StubQueue(),
        event_bus=_StubEventBus(healthy=True),
        payment=gw,
        auth=auth,
        rate_limiter=_StubRateLimiter(),
        notifier=None,
        ledger=_StubLedger(),
        auth_service=_StubAuthSvc(),
    )


@pytest.mark.asyncio
async def test_api_healthz_draining_and_public_packs(tmp_path: Path) -> None:
    ctr = _make_stub_container(tmp_path)
    app = create_app(container=ctr, start_background=False)  # type: ignore[arg-type]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api.test") as client:
        r = await client.get("/api/v1/healthz")
        assert r.status_code == 200 and r.json()["ok"] is True

        app.state.draining = True
        r503 = await client.get("/api/v1/healthz")
        assert r503.status_code == 503 and r503.json()["reason"] == "draining"

        packs = await client.get("/api/v1/billing/packs", params={"required_credits": 25, "balance": 5})
        assert packs.status_code == 200
        assert packs.json()["recommended_sku"] == "pack_pro_80"
        assert len(packs.json()["packs"]) == 3


@pytest.mark.asyncio
async def test_api_otp_auth_cookies_guest_claim_and_creem_webhook(tmp_path: Path) -> None:
    ctr = _make_stub_container(tmp_path)
    app = create_app(container=ctr, start_background=False)  # type: ignore[arg-type]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api.test") as client:
        assert (await client.get("/api/v1/auth/me")).status_code == 401

        gid = str(new_uuid7())
        bad = await client.post("/api/v1/auth/otp/verify", json={"email": "u@test.com", "code": "999999"})
        assert bad.status_code == 401

        client.cookies.set("fidel_guest_id", gid)
        ok = await client.post(
            "/api/v1/auth/otp/verify",
            json={"email": "u@test.com", "code": "123456"},
        )
        assert ok.status_code == 200
        assert ok.json()["claimed_guest_jobs"] == 2
        assert "fidel_access" in ok.cookies

        me = await client.get("/api/v1/auth/me")
        assert me.status_code == 200 and me.json()["email"] == "u@test.com"

        # Creem webhook HMAC check + duplicate replay idempotency
        oid = new_uuid7()
        body = json.dumps(
            {
                "eventType": "checkout.completed",
                "object": {"order": {"id": "ord_live_1", "amount": 1499}, "metadata": {"internal_order_id": str(oid)}},
            }
        ).encode("utf-8")
        assert (await client.post("/api/v1/webhooks/payment", content=body, headers={"creem-signature": "bad"})).status_code == 401

        sig = ctr.payment.sign_payload(body)
        w1 = await client.post("/api/v1/webhooks/payment", content=body, headers={"creem-signature": sig})
        w2 = await client.post("/api/v1/webhooks/payment", content=body, headers={"creem-signature": sig})
        assert w1.status_code == 200 and w1.json()["granted_credits"] == 80 and w1.json()["already_processed"] is False
        assert w2.status_code == 200 and w2.json()["granted_credits"] == 0 and w2.json()["already_processed"] is True


@pytest.mark.asyncio
async def test_api_upload_validation_guest_rate_limit_watermark_and_402_export(tmp_path: Path) -> None:
    uid = new_uuid7()
    jid = new_uuid7()
    unlocked_state = {"page0": False}

    def _qh(sql: str, _params: dict[str, Any]) -> Any:
        if "FROM jobs WHERE id" in sql:
            return {
                "id": jid,
                "owner_user_id": uid,
                "guest_id": None,
                "dst_lang": "zh",
                "page_count": 4,
                "active_run_token": 1,
                "workspace_relpath": "job_demo",
                "purged_at": None,
            }
        if "SELECT unlocked FROM job_pages" in sql:
            return unlocked_state["page0"]
        if "SELECT page_index FROM job_pages" in sql:
            return [0] if unlocked_state["page0"] else []
        if "SELECT credits_balance FROM users" in sql:
            return 2
        if "SELECT COALESCE(SUM(credit_cost)" in sql:
            return 8
        return None

    ctr = _make_stub_container(tmp_path, query_handler=_qh, rate_block=True)
    # Seed a clean preview PNG into storage under runs/1/
    img_buf = io.BytesIO()
    Image.new("RGB", (200, 300), (255, 255, 255)).save(img_buf, format="PNG")
    await ctr.storage.put_bytes(run_artifact_key("job_demo", 1, "page_0_clean.png"), img_buf.getvalue())

    app = create_app(container=ctr, start_background=False)  # type: ignore[arg-type]
    user_jwt = ctr.auth.issue_access_token(user_id=uid, email="u@test.com", role="user", token_version=1)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api.test") as client:
        # Invalid PDF header rejected 400
        r_bad = await client.post("/api/v1/jobs", files={"file": ("x.pdf", b"NOT_A_PDF", "application/pdf")})
        assert r_bad.status_code == 400

        # Guest 4th preview blocked 429
        r_429 = await client.post("/api/v1/jobs", files={"file": ("ok.pdf", b"%PDF-1.7 body", "application/pdf")})
        assert r_429.status_code == 429

        # Locked page preview MUST return watermarked PNG
        headers = {"Authorization": f"Bearer {user_jwt}"}
        p_wm = await client.get(f"/api/v1/jobs/{jid}/pages/0/image", headers=headers)
        assert p_wm.status_code == 200 and p_wm.headers["x-fidelpdf-watermarked"] == "1"
        assert p_wm.content != img_buf.getvalue()

        # Locked export MUST fail with 402; unlock with insufficient balance returns 402 + recommended_sku
        exp_402 = await client.post(f"/api/v1/jobs/{jid}/export", json={"mode": "mono"}, headers=headers)
        assert exp_402.status_code == 402
        unl_402 = await client.post(f"/api/v1/jobs/{jid}/unlock", json={"page_range": "1-4"}, headers=headers)
        assert unl_402.status_code == 402 and unl_402.json()["recommended_sku"] == "pack_starter_15"

        # Once unlocked, preview returns clean PNG and export succeeds
        unlocked_state["page0"] = True
        p_clean = await client.get(f"/api/v1/jobs/{jid}/pages/0/image", headers=headers)
        assert p_clean.status_code == 200 and p_clean.headers["x-fidelpdf-watermarked"] == "0"
        assert p_clean.content == img_buf.getvalue()
        exp_ok = await client.post(f"/api/v1/jobs/{jid}/export", json={"mode": "mono"}, headers=headers)
        assert exp_ok.status_code == 200 and exp_ok.json()["exported_pages"] == [0]


@pytest.mark.asyncio
async def test_api_admin_guard_and_seo_option_b_publish_revalidate(tmp_path: Path) -> None:
    valid_payload = {
        "copy": {
            loc: {"metaTitle": f"Title {loc}", "h1": f"H1 {loc}"}
            for loc in ("en", "zh", "ja", "de")
        }
    }
    with pytest.raises(PlatformError, match="copy.de.h1"):
        _validate_seo_payload({"copy": {"en": {"metaTitle": "a", "h1": "b"}, "zh": {"metaTitle": "a", "h1": "b"}, "ja": {"metaTitle": "a", "h1": "b"}, "de": {"metaTitle": "a"}}})

    def _qh(sql: str, _params: dict[str, Any]) -> Any:
        if "FROM seo_scenarios WHERE slug" in sql:
            return {"payload": valid_payload, "version": 3}
        return None

    ctr = _make_stub_container(tmp_path, query_handler=_qh)
    app = create_app(container=ctr, start_background=False)  # type: ignore[arg-type]
    revalidated_slugs: list[str] = []

    async def _fake_revalidate(slug: str) -> bool:
        revalidated_slugs.append(slug)
        return True

    app.state.revalidate_fn = _fake_revalidate

    user_tok = ctr.auth.issue_access_token(user_id=new_uuid7(), email="u@test.com", role="user", token_version=1)
    admin_tok = ctr.auth.issue_access_token(user_id=new_uuid7(), email="admin@test.com", role="admin", token_version=1)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api.test") as client:
        r_403 = await client.post(
            "/api/v1/admin/seo/translate-contract/publish",
            headers={"Authorization": f"Bearer {user_tok}"},
        )
        assert r_403.status_code == 403

        r_ok = await client.post(
            "/api/v1/admin/seo/translate-contract/publish",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["revalidated"] is True
        assert revalidated_slugs == ["translate-contract"]
