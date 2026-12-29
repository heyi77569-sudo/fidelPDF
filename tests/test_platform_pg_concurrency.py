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
                {"id": uid, "em": f"u_{uid.hex[:8]}@example.com", "bal": balance},
            )
            await sess.execute(
                text(
                    """
                    INSERT INTO jobs (id, owner_user_id, filename, file_sha256, file_size_bytes, dst_lang, workspace_relpath)
                    VALUES (:jid, :uid, 'doc.pdf', :sha, 1024, 'zh', :ws)
                    """
                ),
                {"jid": jid, "uid": uid, "sha": "a" * 64, "ws": f"job_{jid.hex[:10]}"},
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
                {"jid": jid2, "uid": uid, "sha": "b" * 64, "ws": f"job_{jid2.hex[:10]}"},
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
