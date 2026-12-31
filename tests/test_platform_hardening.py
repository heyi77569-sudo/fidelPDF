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


@pytest.mark.asyncio
async def test_chunked_upload_init_resume_verify_complete_and_orphan_purge(tmp_path: Path) -> None:
    import hashlib
    import os
    import time

    from fidelpdf.platform.api.routes_uploads import purge_stale_upload_sessions

    ctr = _make_stub_container(tmp_path)
    ctr.settings = load_platform_settings(
        {
            "FIDELPDF_WORKSPACE_ROOT": str(tmp_path / "storage"),
            "JWT_SECRET": "j" * 40,
            "FIDELPDF_MAX_UPLOAD_MB": "5",
            "FIDELPDF_UPLOAD_CHUNK_MB": "1",
        }
    )
    app = create_app(container=ctr, start_background=False)  # type: ignore[arg-type]
    uid1 = new_uuid7()
    uid2 = new_uuid7()
    h1 = {"Authorization": f"Bearer {ctr.auth.issue_access_token(user_id=uid1, email='u1@t.com', role='user', token_version=1)}"}
    h2 = {"Authorization": f"Bearer {ctr.auth.issue_access_token(user_id=uid2, email='u2@t.com', role='user', token_version=1)}"}

    # Build a valid 3-page PDF padded past 150 KB so 64 KB chunks split cleanly into 3 chunks
    raw_pdf = build_synthetic_pdf_bytes(num_pages=3) + (b"\n%" + b"A" * (140 * 1024))
    chunk_sz = 64 * 1024

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api.test") as client:
        # 1) Oversized file rejected immediately at /init (413)
        r_big = await client.post("/api/v1/uploads/init", json={"filename": "huge.pdf", "file_size": 6 * 1024 * 1024}, headers=h1)
        assert r_big.status_code == 413 and r_big.json()["code"] == "ERR_FILE_TOO_LARGE"

        # 2) Init valid 3-chunk upload
        r_init = await client.post(
            "/api/v1/uploads/init",
            json={"filename": "manual.pdf", "file_size": len(raw_pdf), "chunk_size": chunk_sz, "dst_lang": "zh"},
            headers=h1,
        )
        assert r_init.status_code == 200
        up_id = r_init.json()["upload_id"]
        total_chunks = r_init.json()["total_chunks"]
        assert total_chunks == 3

        # 3) Another user MUST be blocked with 403
        assert (await client.get(f"/api/v1/uploads/{up_id}", headers=h2)).status_code == 403

        # 4) Upload chunk 2 (last chunk) out-of-order + test checksum & size validation
        c2 = raw_pdf[2 * chunk_sz :]
        bad_sha = await client.put(
            f"/api/v1/uploads/{up_id}/chunks/2",
            content=c2,
            headers={**h1, "X-Chunk-SHA256": "0" * 64},
        )
        assert bad_sha.status_code == 400 and bad_sha.json()["code"] == "ERR_CHUNK_CHECKSUM"
        ok2 = await client.put(
            f"/api/v1/uploads/{up_id}/chunks/2",
            content=c2,
            headers={**h1, "X-Chunk-SHA256": hashlib.sha256(c2).hexdigest()},
        )
        assert ok2.status_code == 200

        # 5) Resume status shows chunk [2], and premature complete fails with ERR_MISSING_CHUNKS
        st = await client.get(f"/api/v1/uploads/{up_id}", headers=h1)
        assert st.status_code == 200 and st.json()["uploaded_chunks"] == [2]
        premature = await client.post(f"/api/v1/uploads/{up_id}/complete", headers=h1)
        assert premature.status_code == 400 and premature.json()["code"] == "ERR_MISSING_CHUNKS"

        # 6) Upload remaining chunks 0 and 1, then complete -> 200 OK + exact PDF preserved + temp cleaned
        for idx in (0, 1):
            piece = raw_pdf[idx * chunk_sz : (idx + 1) * chunk_sz]
            res_c = await client.put(f"/api/v1/uploads/{up_id}/chunks/{idx}", content=piece, headers=h1)
            assert res_c.status_code == 200

        done = await client.post(f"/api/v1/uploads/{up_id}/complete", headers=h1)
        assert done.status_code == 200
        body = done.json()
        assert body["page_count"] == 3 and body["status"] == "queued"
        jid_hex = body["job_id"].replace("-", "")
        stored = await ctr.storage.get_bytes(f"job_{jid_hex}/upload.pdf")
        assert stored == raw_pdf
        assert await ctr.storage.exists(f"_uploads/{up_id}/meta.json") is False

    # 7) Orphan upload cleanup removes >2h directories while keeping fresh ones
    up_root = tmp_path / "storage" / "_uploads"
    old_dir = up_root / ("a" * 32)
    new_dir = up_root / ("b" * 32)
    old_dir.mkdir(parents=True, exist_ok=True)
    new_dir.mkdir(parents=True, exist_ok=True)
    old_file = old_dir / "chunk_00000.part"
    old_file.write_bytes(b"stale")
    now = time.time()
    os.utime(old_file, (now - 3 * 3600, now - 3 * 3600))
    os.utime(old_dir, (now - 3 * 3600, now - 3 * 3600))
    (new_dir / "chunk_00000.part").write_bytes(b"fresh")

    removed = purge_stale_upload_sessions(tmp_path / "storage", max_age_hours=2.0, now_ts=now)
    assert removed == 1
    assert old_dir.exists() is False and new_dir.exists() is True


@pytest.mark.asyncio
async def test_event_bus_publish_concurrency_bounded_and_worker_loop_survives_db_error(tmp_path: Path) -> None:
    import asyncio

    from fidelpdf.platform.adapters.pg_event_bus import PostgresEventBus
    from fidelpdf.platform.adapters.storage import LocalStorageBackend
    from fidelpdf.platform.worker.runner import WorkerRunner

    active = 0
    max_active = 0

    class _SlowSess:
        async def execute(self, _stmt: Any, _params: Any = None) -> Any:
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.01)
            active -= 1
            return SimpleNamespace(scalar_one=lambda: 1)

        async def commit(self) -> None:
            pass

    @contextlib.asynccontextmanager
    async def _sf():
        yield _SlowSess()

    bus = PostgresEventBus(listen_dsn="postgresql://x", session_factory=_sf)  # type: ignore[arg-type]
    jid = new_uuid7()
    await asyncio.gather(*(bus.publish(jid, "stage_changed", {"i": i}) for i in range(25)))
    assert max_active <= 4  # Bounded by semaphore -> never exhausts 20-conn QueuePool!

    # WorkerRunner.run_forever() must survive transient DB errors without crashing
    calls = 0

    class _FlakyQueue:
        async def claim_next(self, **_kw: Any) -> Any:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("transient QueuePool timeout")
            runner.request_drain()
            return None

    runner = WorkerRunner(
        worker_id="w-resilient",
        host_name="h",
        queues=("fast_preview",),
        capabilities=("cpu_fast",),
        queue_backend=_FlakyQueue(),  # type: ignore[arg-type]
        storage=LocalStorageBackend(tmp_path / "ws"),
        poll_interval_seconds=0.01,
    )
    # Monkey-patch sleep to keep test instant
    orig_sleep = asyncio.sleep
    async def _fast_sleep(_t: float) -> None:
        await orig_sleep(0.005)
    old = asyncio.sleep
    asyncio.sleep = _fast_sleep  # type: ignore[assignment]
    try:
        await runner.run_forever(drain_grace_seconds=1.0)
    finally:
        asyncio.sleep = old  # type: ignore[assignment]
    assert calls >= 2


@pytest.mark.asyncio
async def test_page_ready_persists_lang_ir_and_preview_never_flashes_untranslated_source(tmp_path: Path) -> None:
    import pikepdf

    from fidelpdf.ir.schema import PagePreflight
    from fidelpdf.ir.workspace import JobWorkspace
    from fidelpdf.pipeline import FidelPDFEngine, build_provider
    from fidelpdf.platform.services.preview_render import render_live_page_png

    # Build a 2-page synthetic English PDF
    pdf_path = tmp_path / "en_two_page.pdf"
    pdf = pikepdf.Pdf.new()
    for pno in range(2):
        page = pdf.add_blank_page(page_size=(595, 842))
        font = pikepdf.Dictionary(Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica)
        page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=pdf.make_indirect(font)))
        page.Contents = pdf.make_stream(
            f"BT /F1 16 Tf 72 720 Td (Hello World Page {pno + 1} Contract Summary) Tj ET".encode("ascii")
        )
    pdf.save(pdf_path)

    ws_dir = tmp_path / "ws"
    engine = FidelPDFEngine()
    base_ir = engine.parse(pdf_path, ws_dir, src_lang="en")
    ws = JobWorkspace(ws_dir)

    # 1) Before ir_zh.json exists: source works, translated MUST return None (never English fallback)
    src_png = render_live_page_png(ws_dir, page_index=0, variant="source", lang="zh", scale=1.0)
    assert src_png is not None and src_png.startswith(b"\x89PNG")
    assert render_live_page_png(ws_dir, page_index=0, variant="translated", lang="zh", scale=1.0) is None

    # 2) Untranslated ir_zh.json (typeset_result=None) MUST still return None
    untranslated = base_ir.derive_for_language("zh")
    ws.save_lang_ir("zh", untranslated)
    assert render_live_page_png(ws_dir, page_index=0, variant="translated", lang="zh", scale=1.0) is None

    # 3) Skeleton pending_parse page MUST return None even with 0 blocks
    skel_ir = untranslated.model_copy(deep=True)
    skel_ir.pages[1].blocks = []
    skel_ir.pages[1].preflight = PagePreflight(
        page_type="native", route_channel="bypass_clean", warnings=["pending_parse"]
    )
    ws.save_lang_ir("zh", skel_ir)
    assert render_live_page_png(ws_dir, page_index=1, variant="translated", lang="zh", scale=1.0) is None

    # 4) During translate_lang_async: the moment page_ready fires, ir_zh.json on disk MUST already
    #    have typeset_result and render_live_page_png MUST immediately return a translated PNG != source!
    seen_ready: list[int] = []

    def _on_ev(ev_name: str, ev_data: dict[str, Any]) -> None:
        if ev_name == "page_ready":
            pidx = int(ev_data["page_index"])
            seen_ready.append(pidx)
            on_disk = ws.load_lang_ir("zh").pages[pidx]
            assert any(b.typeset_result is not None for b in on_disk.blocks)
            tr_png = render_live_page_png(ws_dir, page_index=pidx, variant="translated", lang="zh", scale=1.0)
            assert tr_png is not None and tr_png.startswith(b"\x89PNG")
            p_src = render_live_page_png(ws_dir, page_index=pidx, variant="source", lang="zh", scale=1.0)
            assert tr_png != p_src

    prov = build_provider(provider_name="mock", target_lang="zh")
    await engine.translate_lang_async(ws_dir, "zh", prov, on_event=_on_ev)
    assert sorted(seen_ready) == [0, 1]
