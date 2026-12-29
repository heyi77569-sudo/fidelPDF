"""L3 real PostgreSQL 16 concurrency & chaos tests (run by setting FIDELPDF_TEST_DATABASE_URL)."""

from __future__ import annotations

import asyncio
import os
import uuid
from typing import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text

from fidelpdf.platform.adapters.pg_event_bus import PostgresEventBus
from fidelpdf.platform.adapters.pg_queue import PostgresQueueBackend
from fidelpdf.platform.adapters.pg_rate_limit import PostgresRateLimiter
from fidelpdf.platform.config import _strip_asyncpg_scheme
from fidelpdf.platform.db.models import Base
from fidelpdf.platform.db.session import Database
from fidelpdf.platform.ids import new_uuid7
from fidelpdf.platform.protocols import (
    InsufficientCreditsError,
    LeaseLostError,
    RateLimitExceededError,
)
from fidelpdf.platform.services.ledger import CreditLedgerService

TEST_DB_URL = os.getenv("FIDELPDF_TEST_DATABASE_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not TEST_DB_URL,
    reason="Set FIDELPDF_TEST_DATABASE_URL=postgresql+asyncpg://... to run real-PG L3 concurrency tests",
)


@pytest_asyncio.fixture()
async def pg_db() -> AsyncIterator[Database]:
    db = Database(TEST_DB_URL, pool_size=12, max_overflow=12)
    await db.bootstrap_pg_extensions()
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield db
    finally:
        await db.close()


async def _seed_user_and_job(db: Database, *, balance: int, page_costs: list[int]) -> tuple[uuid.UUID, uuid.UUID]:
    uid = new_uuid7()
    jid = new_uuid7()
    async with db.session() as sess:
        async with sess.begin():
            await sess.execute(
                text("INSERT INTO users (id, email, credits_balance) VALUES (:id, :em, :bal)"),
                {"id": uid, "em": f"u_{uid.hex}@example.com", "bal": balance},
            )
            await sess.execute(
                text(
                    """
                    INSERT INTO jobs (id, owner_user_id, filename, file_sha256, file_size_bytes, dst_lang, workspace_relpath)
                    VALUES (:jid, :uid, 'doc.pdf', :sha, 1024, 'zh', :ws)
                    """
                ),
                {"jid": jid, "uid": uid, "sha": "a" * 64, "ws": f"job_{jid.hex}"},
            )
            for idx, cost in enumerate(page_costs):
                await sess.execute(
                    text(
                        """
                        INSERT INTO job_pages (job_id, page_index, route_channel, credit_cost)
                        VALUES (:jid, :idx, :ch, :cost)
                        """
                    ),
                    {"jid": jid, "idx": idx, "ch": "ocr_inpainted" if cost == 2 else "native_vector", "cost": cost},
                )
    return uid, jid


@pytest.mark.asyncio
async def test_pg_l3_20way_concurrent_unlock_prevents_oversell(pg_db: Database) -> None:
    """Balance=15, two 10-credit jobs attacked by 20 concurrent unlock calls -> strictly 1 succeeds."""
    uid, jid1 = await _seed_user_and_job(pg_db, balance=15, page_costs=[2, 2, 2, 2, 2])
    jid2 = new_uuid7()
    async with pg_db.session() as sess:
        async with sess.begin():
            await sess.execute(
                text(
                    """
                    INSERT INTO jobs (id, owner_user_id, filename, file_sha256, file_size_bytes, dst_lang, workspace_relpath)
                    VALUES (:jid, :uid, 'doc2.pdf', :sha, 1024, 'zh', :ws)
                    """
                ),
                {"jid": jid2, "uid": uid, "sha": "b" * 64, "ws": f"job_{jid2.hex}"},
            )
            for idx in range(5):
                await sess.execute(
                    text(
                        "INSERT INTO job_pages (job_id, page_index, route_channel, credit_cost) VALUES (:jid, :idx, 'ocr_inpainted', 2)"
                    ),
                    {"jid": jid2, "idx": idx},
                )

    ledger = CreditLedgerService(pg_db.session_factory)
    calls = [
        ledger.unlock_job_pages(user_id=uid, job_id=jid1 if i % 2 == 0 else jid2, dst_lang="zh", selected_pages=[0, 1, 2, 3, 4])
        for i in range(20)
    ]
    results = await asyncio.gather(*calls, return_exceptions=True)

    charged_calls = [r for r in results if not isinstance(r, BaseException) and r.charged_credits > 0]
    insufficient = [r for r in results if isinstance(r, InsufficientCreditsError)]
    assert len(charged_calls) == 1
    assert charged_calls[0].charged_credits == 10
    assert charged_calls[0].balance_after == 5
    assert len(insufficient) >= 1

    async with pg_db.session() as sess:
        bal = int((await sess.execute(text("SELECT credits_balance FROM users WHERE id = :u"), {"u": uid})).scalar_one())
        ledger_sum = int((await sess.execute(text("SELECT COALESCE(SUM(delta), 0) FROM credit_ledger WHERE user_id = :u"), {"u": uid})).scalar_one())
    assert bal == 5
    assert 15 + ledger_sum == bal


@pytest.mark.asyncio
async def test_pg_l3_incremental_page_range_unlock_and_failed_refund(pg_db: Database) -> None:
    uid, jid = await _seed_user_and_job(pg_db, balance=30, page_costs=[1, 2, 1, 2])
    ledger = CreditLedgerService(pg_db.session_factory)

    r1 = await ledger.unlock_job_pages(user_id=uid, job_id=jid, dst_lang="zh", selected_pages=[0, 1])
    assert r1.charged_credits == 3 and r1.balance_after == 27 and r1.unlocked_page_indices == (0, 1)

    # Re-unlocking already unlocked pages charges 0
    r_dup = await ledger.unlock_job_pages(user_id=uid, job_id=jid, dst_lang="zh", selected_pages=[0, 1])
    assert r_dup.already_unlocked is True and r_dup.charged_credits == 0

    # Expanding range [0,1,2,3] charges ONLY pages 2 & 3 (1+2=3)
    r2 = await ledger.unlock_job_pages(user_id=uid, job_id=jid, dst_lang="zh", selected_pages=[0, 1, 2, 3])
    assert r2.charged_credits == 3 and r2.balance_after == 24 and r2.unlocked_page_indices == (2, 3)

    # Mark page 3 failed -> auto refund 2 credits idempotently
    async with pg_db.session() as sess:
        async with sess.begin():
            await sess.execute(
                text("UPDATE job_pages SET status = 'failed' WHERE job_id = :j AND page_index = 3"),
                {"j": jid},
            )
    ref1 = await ledger.refund_failed_pages(user_id=uid, job_id=jid)
    ref2 = await ledger.refund_failed_pages(user_id=uid, job_id=jid)
    assert ref1.granted_credits == 2 and ref1.balance_after == 26
    assert ref2.already_processed is True and ref2.granted_credits == 0


@pytest.mark.asyncio
async def test_pg_l3_10way_webhook_replay_idempotency(pg_db: Database) -> None:
    uid, _ = await _seed_user_and_job(pg_db, balance=0, page_costs=[1])
    oid = new_uuid7()
    async with pg_db.session() as sess:
        async with sess.begin():
            await sess.execute(
                text(
                    """
                    INSERT INTO payment_orders (id, user_id, provider, sku, amount_cents, credits_granted)
                    VALUES (:oid, :uid, 'creem', 'pack_pro_80', 1499, 80)
                    """
                ),
                {"oid": oid, "uid": uid},
            )
    ledger = CreditLedgerService(pg_db.session_factory)
    outs = await asyncio.gather(
        *[ledger.grant_purchase_credits(order_id=oid, provider_order_id="creem_ord_777") for _ in range(10)]
    )
    granted = [o for o in outs if o.granted_credits > 0]
    assert len(granted) == 1 and granted[0].granted_credits == 80 and granted[0].balance_after == 80


@pytest.mark.asyncio
async def test_pg_l3_split_brain_fencing_and_unique_active_queue(pg_db: Database) -> None:
    _, jid = await _seed_user_and_job(pg_db, balance=0, page_costs=[1])
    q = PostgresQueueBackend(pg_db.session_factory)
    tid1 = await q.enqueue(queue_name="fast_preview", job_id=jid, task_type="preview_3p", priority=100)
    tid2 = await q.enqueue(queue_name="fast_preview", job_id=jid, task_type="preview_3p", priority=100)
    assert tid1 == tid2  # uniq_active_task_per_job deduplicates active enqueue

    t_a = await q.claim_next(worker_id="worker-a", queues=["fast_preview"], capabilities=["cpu_fast"], lease_seconds=90)
    assert t_a is not None and t_a.fence_token == 1

    # Simulate Worker A lease expiry -> reap -> Worker B takes over with fence_token=2
    async with pg_db.session() as sess:
        async with sess.begin():
            await sess.execute(
                text("UPDATE task_queue SET locked_until = now() - INTERVAL '5 seconds' WHERE id = :id"),
                {"id": t_a.id},
            )
    requeued, dead = await q.reap_expired()
    assert requeued == 1 and dead == []
    async with pg_db.session() as sess:
        async with sess.begin():
            await sess.execute(text("UPDATE task_queue SET run_after = now() - INTERVAL '1 second' WHERE id = :id"), {"id": t_a.id})

    t_b = await q.claim_next(worker_id="worker-b", queues=["fast_preview"], capabilities=["cpu_fast"], lease_seconds=90)
    assert t_b is not None and t_b.fence_token == 2
    await q.assert_fenced_and_publish_run(t_b, job_status="preview_ready")

    # Stale Worker A wakes up -> fencing check rejects with LeaseLostError
    with pytest.raises(LeaseLostError):
        await q.assert_fenced_and_publish_run(t_a, job_status="preview_ready")


@pytest.mark.asyncio
async def test_pg_l3_live_listen_terminate_reconnect_and_guest_rate_limit(pg_db: Database) -> None:
    _, jid = await _seed_user_and_job(pg_db, balance=0, page_costs=[1])
    bus = PostgresEventBus(
        listen_dsn=_strip_asyncpg_scheme(TEST_DB_URL),
        session_factory=pg_db.session_factory,
        probe_interval_seconds=0.3,
        backoff_schedule=(0.1,),
    )
    await bus.start()
    await asyncio.sleep(0.15)
    assert bus.is_healthy()

    got: list[int] = []

    async def _reader() -> None:
        async for ev in bus.subscribe(jid, last_seq=0):
            got.append(ev.seq)
            if len(got) >= 5:
                return

    r_task = asyncio.create_task(_reader())
    await asyncio.sleep(0.05)

    # Terminate LISTEN backend directly in PostgreSQL, then publish 5 events
    async with pg_db.session() as sess:
        await sess.execute(
            text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE query ILIKE '%LISTEN%' AND pid <> pg_backend_pid()")
        )
    seqs = [await bus.publish(jid, "page_done", {"p": i}) for i in range(5)]
    await asyncio.wait_for(r_task, timeout=3.0)
    await bus.stop()
    assert got == seqs

    # Guest multi-API PG rate limit (4th preview rejected with 429)
    gid = new_uuid7()
    rl = PostgresRateLimiter(pg_db.session_factory)
    async with pg_db.session() as sess:
        async with sess.begin():
            for i in range(3):
                await sess.execute(
                    text(
                        """
                        INSERT INTO jobs (id, guest_id, client_ip_hash, filename, file_sha256, file_size_bytes, dst_lang, workspace_relpath)
                        VALUES (:id, :gid, :ip, 'g.pdf', :sha, 100, 'zh', :ws)
                        """
                    ),
                    {"id": new_uuid7(), "gid": gid, "ip": "f" * 64, "sha": "c" * 64, "ws": f"g_{i}"},
                )
    with pytest.raises(RateLimitExceededError):
        await rl.check_guest_preview_limit(guest_id=gid, client_ip_hash="f" * 64, limit=3)


@pytest.mark.asyncio
async def test_pg_l3_auth_otp_5attempt_lockout_guest_claim_refresh_and_revoke(pg_db: Database) -> None:
    from fidelpdf.platform.adapters.auth import JwtAuthProvider
    from fidelpdf.platform.protocols import AuthError
    from fidelpdf.platform.services.auth_service import AuthService

    sent_codes: list[str] = []

    class _CaptureNotifier:
        async def send_otp_email(self, *, to_email: str, code: str, ttl_minutes: int = 10) -> None:
            sent_codes.append(code)

        async def send_ops_alert(self, **_kw: object) -> None:
            pass

    auth_prov = JwtAuthProvider(secret="p" * 40, access_ttl_minutes=20)
    svc = AuthService(
        session_factory=pg_db.session_factory,
        auth_provider=auth_prov,
        notifier=_CaptureNotifier(),  # type: ignore[arg-type]
        admin_emails=("boss@fidelpdf.com",),
    )

    # 1) 5 failed guesses lock out the OTP code
    await svc.send_email_otp("boss@fidelpdf.com")
    first_code = sent_codes[-1]
    wrong = "000000" if first_code != "000000" else "999999"
    for _ in range(5):
        with pytest.raises(AuthError) as exc:
            await svc.verify_email_otp(email="boss@fidelpdf.com", code=wrong)
        assert exc.value.code == "ERR_OTP_INVALID"
    with pytest.raises(AuthError) as locked_exc:
        await svc.verify_email_otp(email="boss@fidelpdf.com", code=first_code)
    assert locked_exc.value.code == "ERR_OTP_LOCKED"

    # 2) Seed 2 guest jobs, request fresh OTP, verify -> 0 free credits, auto-admin, 2 guest jobs claimed
    gid = new_uuid7()
    async with pg_db.session() as sess:
        async with sess.begin():
            for i in range(2):
                await sess.execute(
                    text(
                        """
                        INSERT INTO jobs (id, guest_id, filename, file_sha256, file_size_bytes, dst_lang, workspace_relpath)
                        VALUES (:id, :gid, 'guest.pdf', :sha, 256, 'zh', :ws)
                        """
                    ),
                    {"id": new_uuid7(), "gid": gid, "sha": "e" * 64, "ws": f"guest_{i}"},
                )
    # Immediate repeat OTP within 60s MUST be blocked by cooldown
    with pytest.raises(RateLimitExceededError) as cool_exc:
        await svc.send_email_otp("boss@fidelpdf.com")
    assert cool_exc.value.code == "ERR_OTP_COOLDOWN"

    # Backdate previous OTP past cooldown window, then request fresh OTP
    async with pg_db.session() as sess:
        async with sess.begin():
            await sess.execute(text("UPDATE email_otp_codes SET created_at = now() - INTERVAL '2 minutes'"))
    await svc.send_email_otp("boss@fidelpdf.com")
    fresh_code = sent_codes[-1]
    sess_out = await svc.verify_email_otp(email="BOSS@FidelPDF.com", code=fresh_code, guest_id=gid)
    assert sess_out.role == "admin"
    assert sess_out.credits_balance == 0
    assert sess_out.claimed_guest_jobs == 2

    # 3) Refresh rotation invalidates old refresh token
    rotated = await svc.refresh_session(sess_out.refresh_token)
    assert rotated.refresh_token != sess_out.refresh_token
    with pytest.raises(AuthError):
        await svc.refresh_session(sess_out.refresh_token)

    # 4) Admin revoke increments token_version and invalidates active JWT claims
    old_claims = auth_prov.verify_access_token(rotated.access_token)
    await svc.assert_admin_active(old_claims)
    new_ver = await svc.revoke_user_sessions(
        actor_admin_id=sess_out.user_id, target_user_id=sess_out.user_id, reason="security test"
    )
    assert new_ver == 2
    with pytest.raises(AuthError) as rev_exc:
        await svc.assert_admin_active(old_claims)
    assert rev_exc.value.code == "ERR_ADMIN_REVOKED"


@pytest.mark.asyncio
async def test_pg_l3_24h_shredder_and_admin_credit_adjust_audit(pg_db: Database, tmp_path) -> None:
    from fidelpdf.platform.adapters.storage import LocalStorageBackend
    from fidelpdf.platform.worker.shredder import purge_expired_jobs

    uid, jid_expired = await _seed_user_and_job(pg_db, balance=10, page_costs=[1])
    _, jid_fresh = await _seed_user_and_job(pg_db, balance=0, page_costs=[1])

    store = LocalStorageBackend(tmp_path / "ws")
    await store.put_bytes(f"job_{jid_expired.hex}/upload.pdf", b"%PDF-expired")
    await store.put_bytes(f"job_{jid_fresh.hex}/upload.pdf", b"%PDF-fresh")

    async with pg_db.session() as sess:
        async with sess.begin():
            await sess.execute(
                text("UPDATE jobs SET expires_at = now() - INTERVAL '1 hour' WHERE id = :j"),
                {"j": jid_expired},
            )

    purged = await purge_expired_jobs(session_factory=pg_db.session_factory, storage=store)
    assert purged == [jid_expired]
    assert await store.exists(f"job_{jid_expired.hex}/upload.pdf") is False
    assert await store.exists(f"job_{jid_fresh.hex}/upload.pdf") is True

    # Admin credit adjust writes both credit_ledger and audit_logs atomically
    ledger = CreditLedgerService(pg_db.session_factory)
    adj = await ledger.admin_adjust_credits(
        actor_admin_id=uid, target_user_id=uid, delta=25, reason="B2B trial grant", idempotency_key="adm:trial:1"
    )
    assert adj.granted_credits == 25 and adj.balance_after == 35
    async with pg_db.session() as sess:
        audit_cnt = int(
            (await sess.execute(text("SELECT COUNT(*) FROM audit_logs WHERE action = 'admin.credit_adjust'"))).scalar_one()
        )
    assert audit_cnt == 1


@pytest.mark.asyncio
async def test_pg_l3_admin_filtered_queries_and_graceful_nack(pg_db: Database, tmp_path) -> None:
    """Exercises real-PG asyncpg paths for routes_admin dynamic WHERE filters & graceful SIGTERM nack."""
    from types import SimpleNamespace

    from httpx import ASGITransport, AsyncClient

    from fidelpdf.platform.adapters.auth import JwtAuthProvider
    from fidelpdf.platform.adapters.notifier import ResendNotifier
    from fidelpdf.platform.adapters.payment_creem import CreemGateway
    from fidelpdf.platform.adapters.storage import LocalStorageBackend
    from fidelpdf.platform.api.app import create_app
    from fidelpdf.platform.config import PlatformSettings
    from fidelpdf.platform.container import AppContainer
    from fidelpdf.platform.services.auth_service import AuthService

    uid, jid = await _seed_user_and_job(pg_db, balance=0, page_costs=[1])
    # 1) Verify graceful SIGTERM nack(count_attempt=False) rolls attempts back cleanly on real PG16
    q = PostgresQueueBackend(pg_db.session_factory)
    await q.enqueue(queue_name="fast_preview", job_id=jid, task_type="preview_3p")
    claimed = await q.claim_next(worker_id="w-drain", queues=["fast_preview"], capabilities=["cpu_fast"])
    assert claimed is not None and claimed.fence_token == 1
    await q.nack(claimed, error="graceful_drain", requeue_delay_seconds=0, count_attempt=False)
    reclaimed = await q.claim_next(worker_id="w-next", queues=["fast_preview"], capabilities=["cpu_fast"])
    assert reclaimed is not None and reclaimed.fence_token == 1

    # 2) Exercise real FastAPI admin_list_orders & admin_audit_logs (None vs filtered) against live asyncpg
    async with pg_db.session() as sess:
        async with sess.begin():
            await sess.execute(text("UPDATE users SET role = 'admin' WHERE id = :u"), {"u": uid})
            await sess.execute(
                text(
                    """
                    INSERT INTO payment_orders (id, user_id, provider, sku, amount_cents, currency, credits_granted, status)
                    VALUES (:oid, :u, 'creem', 'pack_starter_15', 499, 'USD', 15, 'paid')
                    """
                ),
                {"oid": new_uuid7(), "u": uid},
            )
            await sess.execute(
                text(
                    "INSERT INTO audit_logs (actor_user_id, action, target_id, meta) VALUES (:u, 'admin.credit_adjust', :t, '{}'::jsonb)"
                ),
                {"u": uid, "t": str(uid)},
            )

    settings = PlatformSettings(
        deploy_mode="standalone",
        database_url=TEST_DB_URL,
        jwt_secret="pg-l3-secret-key-min-32-chars-ok!!",
        admin_emails=(f"u_{uid.hex}@example.com",),
    )
    jwt_auth = JwtAuthProvider(secret=settings.jwt_secret)
    container = AppContainer(
        settings=settings,
        db=pg_db,
        storage=LocalStorageBackend(tmp_path / "ws"),
        queue=q,
        event_bus=SimpleNamespace(start=lambda: None, stop=lambda: None, is_healthy=lambda: True),  # type: ignore[arg-type]
        auth=jwt_auth,
        auth_service=AuthService(
            session_factory=pg_db.session_factory,
            auth_provider=jwt_auth,
            notifier=ResendNotifier(api_key=""),
            admin_emails=settings.admin_emails,
        ),
        payment=CreemGateway(api_key="k", webhook_secret="s"),
        rate_limiter=PostgresRateLimiter(pg_db.session_factory),
        vision=None,
        notifier=ResendNotifier(api_key=""),
        ledger=CreditLedgerService(pg_db.session_factory),
    )
    app = create_app(container=container, start_background=False)
    tok = jwt_auth.issue_access_token(user_id=uid, email=f"u_{uid.hex}@example.com", role="admin", token_version=1)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_hz = await client.get("/api/v1/healthz")
        client.cookies.set("fidel_access", tok)
        r_fun = await client.get("/api/v1/admin/funnel?days=7")
        r_wrk = await client.get("/api/v1/admin/workers")
        r_all_ord = await client.get("/api/v1/admin/orders")
        r_paid_ord = await client.get("/api/v1/admin/orders?status=paid")
        r_all_aud = await client.get("/api/v1/admin/audit-logs")
        r_flt_aud = await client.get(f"/api/v1/admin/audit-logs?action=admin.credit_adjust&target_id={uid}")
    assert r_hz.status_code == 200 and r_hz.json()["ok"] is True
    assert r_fun.status_code == 200
    assert r_wrk.status_code == 200
    assert r_all_ord.status_code == 200 and len(r_all_ord.json()["orders"]) == 1
    assert r_paid_ord.status_code == 200 and len(r_paid_ord.json()["orders"]) == 1
    assert r_all_aud.status_code == 200 and len(r_all_aud.json()["logs"]) == 1
    assert r_flt_aud.status_code == 200 and len(r_flt_aud.json()["logs"]) == 1


@pytest.mark.asyncio
async def test_pg_l3_refund_clawback_dead_letter_refund_and_db_bloat_purge(pg_db: Database) -> None:
    """Real PG16 verification of order refund clawback (incl. 0-balance), dead-letter refund, and DB retention purge."""
    from types import SimpleNamespace

    from fidelpdf.platform.worker.__main__ import _purge_db_bloat, _refund_dead_letter_jobs

    uid, jid = await _seed_user_and_job(pg_db, balance=10, page_costs=[2, 2, 1])
    ledger = CreditLedgerService(pg_db.session_factory)

    # 1) Paid order of 15 credits when user only has 10 remaining -> claws back 10 (clamped at 0), idempotent replay
    oid1 = new_uuid7()
    oid2 = new_uuid7()
    async with pg_db.session() as sess:
        async with sess.begin():
            for oid, poid in ((oid1, "ord_ref_1"), (oid2, "ord_ref_2")):
                await sess.execute(
                    text(
                        """
                        INSERT INTO payment_orders (id, user_id, provider, provider_order_id, sku, amount_cents, currency, credits_granted, status)
                        VALUES (:oid, :u, 'creem', :poid, 'pack_starter_15', 499, 'USD', 15, 'paid')
                        """
                    ),
                    {"oid": oid, "u": uid, "poid": poid},
                )
    r1 = await ledger.process_order_refund(order_id=oid1, provider_order_id="ord_ref_1")
    assert r1.granted_credits == -10 and r1.balance_after == 0 and r1.already_processed is False
    r1_dup = await ledger.process_order_refund(order_id=oid1, provider_order_id="ord_ref_1")
    assert r1_dup.granted_credits == 0 and r1_dup.balance_after == 0 and r1_dup.already_processed is True

    # 2) Second refund when user balance is ALREADY 0 -> must NOT violate ck_ledger_delta_nonzero (delta <> 0)
    r2 = await ledger.process_order_refund(order_id=oid2, provider_order_id="ord_ref_2")
    assert r2.granted_credits == 0 and r2.balance_after == 0 and r2.already_processed is False

    # 3) Dead-letter auto-refund: unlock pages 0 & 1 (cost=4), mark page 0 translated & page 1 pending -> refunds 2 pts
    await ledger.admin_adjust_credits(
        actor_admin_id=uid, target_user_id=uid, delta=10, reason="seed", idempotency_key="seed:dl:1"
    )
    await ledger.unlock_job_pages(user_id=uid, job_id=jid, selected_pages=[0, 1], dst_lang="zh", enqueue_full_job=False)
    async with pg_db.session() as sess:
        async with sess.begin():
            await sess.execute(
                text("UPDATE job_pages SET status = 'translated' WHERE job_id = :j AND page_index = 0"),
                {"j": jid},
            )
    fake_ctr = SimpleNamespace(db=pg_db, ledger=ledger)
    refunded_jobs = await _refund_dead_letter_jobs(fake_ctr, [jid])  # type: ignore[arg-type]
    assert refunded_jobs == 1
    assert await _refund_dead_letter_jobs(fake_ctr, [jid]) == 0  # idempotent!
    async with pg_db.session() as sess:
        bal = int((await sess.execute(text("SELECT credits_balance FROM users WHERE id = :u"), {"u": uid})).scalar_one())
    assert bal == 8  # 10 - 4 + 2 = 8

    # 4) DB retention bloat purge: deletes >7d job_events, succeeded/dead tasks, expired OTPs & revoked refresh tokens
    async with pg_db.session() as sess:
        async with sess.begin():
            await sess.execute(
                text(
                    "INSERT INTO job_events (job_id, seq, event_type, payload, created_at) VALUES (:j, 1, 'old', '{}'::jsonb, now() - INTERVAL '10 days'), (:j, 2, 'new', '{}'::jsonb, now())"
                ),
                {"j": jid},
            )
            await sess.execute(
                text(
                    "INSERT INTO task_queue (queue_name, required_capability, job_id, task_type, status, updated_at) VALUES ('fast_preview', 'cpu_fast', :j, 't_old', 'succeeded', now() - INTERVAL '10 days'), ('fast_preview', 'cpu_fast', :j, 't_live', 'queued', now() - INTERVAL '10 days')"
                ),
                {"j": jid},
            )
            await sess.execute(
                text(
                    "INSERT INTO email_otp_codes (email, code_hash, expires_at) VALUES ('old@x.com', 'h1', now() - INTERVAL '2 days'), ('new@x.com', 'h2', now() + INTERVAL '5 minutes')"
                )
            )
            await sess.execute(
                text(
                    "INSERT INTO refresh_tokens (user_id, token_hash, expires_at, revoked_at, created_at) VALUES (:u, 'r1', now() + INTERVAL '10 days', now(), now() - INTERVAL '10 days'), (:u, 'r2', now() + INTERVAL '10 days', NULL, now())"
                ),
                {"u": uid},
            )
    purged = await _purge_db_bloat(fake_ctr, retention_days=7)  # type: ignore[arg-type]
    assert purged == {"job_events": 1, "task_queue": 1, "email_otp_codes": 1, "refresh_tokens": 1}

