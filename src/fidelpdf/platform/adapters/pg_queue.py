"""PostgreSQL 16 TaskQueueBackend with 4-layer split-brain fencing & local monotonic watchdog."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any, Callable, Coroutine, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fidelpdf.platform.protocols import CapabilityName, ClaimedTask, LeaseLostError, QueueName


class LocalLeaseWatchdog:
    """Layer-2 split-brain defense: cancels local work before server lease expires.

    Uses `time.monotonic()` with a safety margin (e.g. 80s local deadline < 90s server lease)
    so a network-partitioned worker stops burning LLM tokens before any peer can claim the job.
    """

    def __init__(
        self,
        *,
        heartbeat_fn: Callable[[], Coroutine[Any, Any, bool]],
        on_expire: Callable[[], None],
        watchdog_seconds: float = 80.0,
        heartbeat_interval_seconds: float = 20.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if heartbeat_interval_seconds <= 0 or watchdog_seconds <= 0:
            raise ValueError("Watchdog and heartbeat intervals must be positive")
        self._heartbeat_fn = heartbeat_fn
        self._on_expire = on_expire
        self._watchdog_seconds = float(watchdog_seconds)
        self._interval = float(heartbeat_interval_seconds)
        self._clock = clock
        self._deadline = self._clock() + self._watchdog_seconds
        self._task: Optional[asyncio.Task[None]] = None
        self.expired = False

    def start(self) -> None:
        self._deadline = self._clock() + self._watchdog_seconds
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _loop(self) -> None:
        while True:
            remaining = self._deadline - self._clock()
            if remaining <= 0:
                self.expired = True
                self._on_expire()
                return
            await asyncio.sleep(min(self._interval, remaining))
            if self._clock() >= self._deadline:
                self.expired = True
                self._on_expire()
                return
            try:
                ok = await self._heartbeat_fn()
            except Exception:
                ok = False
            if ok:
                self._deadline = self._clock() + self._watchdog_seconds
            elif self._clock() >= self._deadline:
                self.expired = True
                self._on_expire()
                return


class PostgresQueueBackend:
    """PG 16 native queue implementing `FOR UPDATE SKIP LOCKED` + DB fencing checks."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def enqueue(
        self,
        *,
        queue_name: QueueName,
        job_id: uuid.UUID,
        task_type: str,
        required_capability: CapabilityName = "cpu_fast",
        priority: int = 10,
        payload: Optional[dict[str, Any]] = None,
    ) -> int:
        """Enqueue a task; if an active (job_id, task_type) already exists, return its id."""
        sql = text(
            """
            INSERT INTO task_queue (queue_name, required_capability, job_id, task_type, priority, payload)
            VALUES (:q, :cap, :jid, :tt, :prio, CAST(:pl AS jsonb))
            RETURNING id
            """
        )
        async with self._sf() as sess:
            try:
                res = await sess.execute(
                    sql,
                    {
                        "q": queue_name,
                        "cap": required_capability,
                        "jid": job_id,
                        "tt": task_type,
                        "prio": priority,
                        "pl": json.dumps(payload or {}),
                    },
                )
                task_id = int(res.scalar_one())
                await sess.commit()
                return task_id
            except IntegrityError:
                await sess.rollback()
                existing = await sess.execute(
                    text(
                        """
                        SELECT id FROM task_queue
                        WHERE job_id = :jid AND task_type = :tt AND status IN ('queued','running')
                        LIMIT 1
                        """
                    ),
                    {"jid": job_id, "tt": task_type},
                )
                found = existing.scalar_one_or_none()
                if found is not None:
                    return int(found)
                raise

    async def claim_next(
        self,
        *,
        worker_id: str,
        queues: Sequence[str],
        capabilities: Sequence[str],
        lease_seconds: int = 90,
    ) -> Optional[ClaimedTask]:
        sql = text(
            """
            WITH next_task AS (
                SELECT id FROM task_queue
                WHERE queue_name = ANY(:queues)
                  AND required_capability = ANY(:caps)
                  AND status = 'queued'
                  AND run_after <= now()
                ORDER BY priority DESC, id ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            UPDATE task_queue t
            SET status = 'running',
                attempts = attempts + 1,
                locked_by = :wid,
                locked_until = now() + (:lease_s * INTERVAL '1 second'),
                updated_at = now()
            FROM next_task
            WHERE t.id = next_task.id
            RETURNING t.id, t.queue_name, t.required_capability, t.job_id,
                      t.task_type, t.attempts, t.locked_by, t.locked_until, t.payload
            """
        )
        async with self._sf() as sess:
            res = await sess.execute(
                sql,
                {
                    "queues": list(queues),
                    "caps": list(capabilities),
                    "wid": worker_id,
                    "lease_s": int(lease_seconds),
                },
            )
            row = res.mappings().first()
            await sess.commit()
        if row is None:
            return None
        return ClaimedTask(
            id=int(row["id"]),
            queue_name=str(row["queue_name"]),
            required_capability=str(row["required_capability"]),
            job_id=row["job_id"],
            task_type=str(row["task_type"]),
            fence_token=int(row["attempts"]),
            locked_by=str(row["locked_by"]),
            locked_until=row["locked_until"],
            payload=dict(row["payload"] or {}),
        )

    async def heartbeat(self, task: ClaimedTask, *, lease_seconds: int = 90) -> bool:
        sql = text(
            """
            UPDATE task_queue
            SET locked_until = now() + (:lease_s * INTERVAL '1 second'), updated_at = now()
            WHERE id = :tid AND locked_by = :wid AND attempts = :tok AND status = 'running'
            """
        )
        async with self._sf() as sess:
            res = await sess.execute(
                sql,
                {"tid": task.id, "wid": task.locked_by, "tok": task.fence_token, "lease_s": int(lease_seconds)},
            )
            await sess.commit()
            return (res.rowcount or 0) == 1

    async def assert_fenced_and_publish_run(self, task: ClaimedTask, *, job_status: str = "ready") -> None:
        """Atomically verify fencing token, advance jobs.active_run_token, and ack task."""
        async with self._sf() as sess:
            res = await sess.execute(
                text(
                    """
                    UPDATE task_queue
                    SET status = 'succeeded', locked_until = NULL, updated_at = now()
                    WHERE id = :tid AND locked_by = :wid AND attempts = :tok AND status = 'running'
                    """
                ),
                {"tid": task.id, "wid": task.locked_by, "tok": task.fence_token},
            )
            if (res.rowcount or 0) != 1:
                await sess.rollback()
                raise LeaseLostError(
                    f"Fencing check failed for task {task.id} (worker={task.locked_by}, token={task.fence_token})"
                )
            await sess.execute(
                text(
                    """
                    UPDATE jobs
                    SET active_run_token = :tok, status = :st, updated_at = now()
                    WHERE id = :jid AND active_run_token < :tok
                    """
                ),
                {"jid": task.job_id, "tok": task.fence_token, "st": job_status},
            )
            await sess.commit()

    async def ack(self, task: ClaimedTask) -> None:
        sql = text(
            """
            UPDATE task_queue
            SET status = 'succeeded', locked_until = NULL, updated_at = now()
            WHERE id = :tid AND locked_by = :wid AND attempts = :tok AND status = 'running'
            """
        )
        async with self._sf() as sess:
            res = await sess.execute(
                sql, {"tid": task.id, "wid": task.locked_by, "tok": task.fence_token}
            )
            if (res.rowcount or 0) != 1:
                await sess.rollback()
                raise LeaseLostError(f"Task {task.id} lease lost before ack (token={task.fence_token})")
            await sess.commit()

    async def nack(
        self,
        task: ClaimedTask,
        *,
        error: str,
        requeue_delay_seconds: int = 5,
        count_attempt: bool = True,
    ) -> None:
        """Release a running task: graceful SIGTERM drain uses count_attempt=False."""
        sql = text(
            """
            UPDATE task_queue
            SET status = CASE WHEN (:count_att AND attempts >= max_attempts) THEN 'dead' ELSE 'queued' END,
                attempts = CASE WHEN :count_att THEN attempts ELSE GREATEST(attempts - 1, 0) END,
                locked_by = NULL,
                locked_until = NULL,
                run_after = now() + (:delay_s * INTERVAL '1 second'),
                last_error = :err,
                updated_at = now()
            WHERE id = :tid AND locked_by = :wid AND attempts = :tok AND status = 'running'
            """
        )
        async with self._sf() as sess:
            res = await sess.execute(
                sql,
                {
                    "tid": task.id,
                    "wid": task.locked_by,
                    "tok": task.fence_token,
                    "err": error[:2000],
                    "delay_s": int(requeue_delay_seconds),
                    "count_att": bool(count_attempt),
                },
            )
            if (res.rowcount or 0) != 1:
                await sess.rollback()
                raise LeaseLostError(f"Task {task.id} lease lost before nack (token={task.fence_token})")
            await sess.commit()

    async def reap_expired(self) -> tuple[int, list[uuid.UUID]]:
        """Requeue timed-out running tasks; dead-letter poison pills and return their job_ids."""
        async with self._sf() as sess:
            requeued = await sess.execute(
                text(
                    """
                    UPDATE task_queue
                    SET status = 'queued', locked_by = NULL, locked_until = NULL,
                        run_after = now() + INTERVAL '2 seconds',
                        last_error = COALESCE(last_error, 'worker lease expired'),
                        updated_at = now()
                    WHERE status = 'running' AND locked_until < now() AND attempts < max_attempts
                    """
                )
            )
            dead_res = await sess.execute(
                text(
                    """
                    UPDATE task_queue
                    SET status = 'dead', locked_by = NULL, locked_until = NULL,
                        last_error = COALESCE(last_error, 'max attempts exhausted after lease expiry'),
                        updated_at = now()
                    WHERE status = 'running' AND locked_until < now() AND attempts >= max_attempts
                    RETURNING job_id
                    """
                )
            )
            dead_job_ids = [row[0] for row in dead_res.all()]
            if dead_job_ids:
                await sess.execute(
                    text("UPDATE jobs SET status = 'failed', updated_at = now() WHERE id = ANY(:jids)"),
                    {"jids": dead_job_ids},
                )
            await sess.commit()
            return int(requeued.rowcount or 0), dead_job_ids

    async def upsert_worker_heartbeat(
        self,
        *,
        worker_id: str,
        host_name: str,
        queues: Sequence[str],
        capabilities: Sequence[str],
        active_tasks: int,
        rss_mb: int,
        status: str = "online",
    ) -> None:
        sql = text(
            """
            INSERT INTO worker_heartbeats
                (worker_id, host_name, queues, capabilities, active_tasks, rss_mb, status, last_seen_at)
            VALUES (:wid, :host, :queues, :caps, :active, :rss, :st, now())
            ON CONFLICT (worker_id) DO UPDATE SET
                host_name = EXCLUDED.host_name,
                queues = EXCLUDED.queues,
                capabilities = EXCLUDED.capabilities,
                active_tasks = EXCLUDED.active_tasks,
                rss_mb = EXCLUDED.rss_mb,
                status = EXCLUDED.status,
                last_seen_at = now()
            """
        )
        async with self._sf() as sess:
            await sess.execute(
                sql,
                {
                    "wid": worker_id,
                    "host": host_name,
                    "queues": list(queues),
                    "caps": list(capabilities),
                    "active": int(active_tasks),
                    "rss": int(rss_mb),
                    "st": status,
                },
            )
            await sess.commit()
