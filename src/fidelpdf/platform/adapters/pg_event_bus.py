"""PostgreSQL single-connection multiplexed LISTEN/NOTIFY EventBus with auto-reconnect & catch-up."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections import defaultdict
from typing import Any, AsyncIterator, Callable, Coroutine, Optional

import asyncpg
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fidelpdf.platform.protocols import JobEventMessage

logger = logging.getLogger(__name__)

CHANNEL_NAME = "fidel_job_events"
_CATCHUP_SENTINEL = object()
_STOP_SENTINEL = object()


class PostgresEventBus:
    """One dedicated PG LISTEN connection per API worker process fanning out to all SSE streams.

    Guarantees (docs/02_BACKEND_ARCHITECTURE.md §2.3):
      1. `< 200B` lightweight NOTIFY payload (`{"job_id","seq"}`), never hitting PG 8KB limit.
      2. Subscribe-before-query + `seq <= last_sent_seq` dedup -> 0 missed, 0 duplicate events.
      3. 20s `SELECT 1` probe (5s timeout) defeats NAT/VPC silent TCP half-open drops.
      4. Exponential backoff reconnect broadcasts `_CATCHUP_SENTINEL` to every active stream.
    """

    def __init__(
        self,
        *,
        listen_dsn: str,
        session_factory: async_sessionmaker[AsyncSession],
        probe_interval_seconds: float = 20.0,
        probe_timeout_seconds: float = 5.0,
        backoff_schedule: tuple[float, ...] = (0.5, 1.0, 2.0, 5.0),
        connect_fn: Optional[Callable[[str], Coroutine[Any, Any, Any]]] = None,
        fetch_events_fn: Optional[Callable[[uuid.UUID, int], Coroutine[Any, Any, list[JobEventMessage]]]] = None,
    ) -> None:
        self._listen_dsn = listen_dsn
        self._sf = session_factory
        self._probe_interval = float(probe_interval_seconds)
        self._probe_timeout = float(probe_timeout_seconds)
        self._backoff = backoff_schedule or (0.5, 1.0, 2.0, 5.0)
        self._connect_fn = connect_fn or (lambda dsn: asyncpg.connect(dsn))
        self._fetch_events_fn = fetch_events_fn

        self._subs: dict[uuid.UUID, set[asyncio.Queue[Any]]] = defaultdict(set)
        self._runner_task: Optional[asyncio.Task[None]] = None
        self._stop_event = asyncio.Event()
        self._connected = False
        self._reconnect_count = 0
        self._publish_sem = asyncio.Semaphore(4)

    @property
    def reconnect_count(self) -> int:
        return self._reconnect_count

    def is_healthy(self) -> bool:
        return self._connected and self._runner_task is not None and not self._runner_task.done()

    async def start(self) -> None:
        if self._runner_task is not None and not self._runner_task.done():
            return
        self._stop_event.clear()
        self._runner_task = asyncio.create_task(self._listen_supervisor())

    async def stop(self) -> None:
        self._stop_event.set()
        self._connected = False
        if self._runner_task is not None and not self._runner_task.done():
            self._runner_task.cancel()
            try:
                await self._runner_task
            except asyncio.CancelledError:
                pass
        for queues in list(self._subs.values()):
            for q in list(queues):
                self._enqueue_nonblocking(q, _STOP_SENTINEL)

    def _enqueue_nonblocking(self, q: asyncio.Queue[Any], item: Any) -> None:
        try:
            q.put_nowait(item)
        except asyncio.QueueFull:
            # Drop stale signal and push a catch-up sentinel so client fetches cleanly from DB.
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                q.put_nowait(_CATCHUP_SENTINEL)
            except asyncio.QueueFull:
                pass

    def _broadcast_catchup(self) -> None:
        for queues in list(self._subs.values()):
            for q in list(queues):
                self._enqueue_nonblocking(q, _CATCHUP_SENTINEL)

    def _on_pg_notify(self, _conn: Any, _pid: int, _channel: str, raw_payload: str) -> None:
        try:
            data = json.loads(raw_payload)
            jid = uuid.UUID(str(data["job_id"]))
            seq = int(data["seq"])
        except Exception:
            logger.warning("Ignoring malformed pg_notify payload: %r", raw_payload[:120])
            return
        queues = self._subs.get(jid)
        if not queues:
            return
        for q in list(queues):
            self._enqueue_nonblocking(q, seq)

    async def _listen_supervisor(self) -> None:
        backoff_idx = 0
        has_ever_connected = False
        while not self._stop_event.is_set():
            conn: Any = None
            try:
                conn = await self._connect_fn(self._listen_dsn)
                await conn.add_listener(CHANNEL_NAME, self._on_pg_notify)
                self._connected = True
                backoff_idx = 0
                if has_ever_connected:
                    self._reconnect_count += 1
                    logger.info("PostgresEventBus reconnected (#%d); broadcasting _CATCHUP", self._reconnect_count)
                    self._broadcast_catchup()
                has_ever_connected = True

                while not self._stop_event.is_set():
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=self._probe_interval)
                        break
                    except asyncio.TimeoutError:
                        # 20s SELECT 1 probe with 5s timeout catches silent NAT/TCP half-open drops.
                        await asyncio.wait_for(conn.fetchval("SELECT 1"), timeout=self._probe_timeout)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._connected = False
                delay = self._backoff[min(backoff_idx, len(self._backoff) - 1)]
                backoff_idx += 1
                logger.warning("PostgresEventBus LISTEN dropped (%s); reconnecting in %.2fs", exc, delay)
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=delay)
                    break
                except asyncio.TimeoutError:
                    pass
            finally:
                self._connected = False
                if conn is not None:
                    try:
                        await conn.remove_listener(CHANNEL_NAME, self._on_pg_notify)
                    except Exception:
                        pass
                    try:
                        await conn.close()
                    except Exception:
                        pass

    async def publish(self, job_id: uuid.UUID, event_type: str, payload: dict[str, Any]) -> int:
        """Persist event in job_events and emit `< 200B` lightweight pg_notify in the same txn."""
        async with self._publish_sem:
            async with self._sf() as sess:
                res = await sess.execute(
                    text(
                        """
                        INSERT INTO job_events (job_id, event_type, payload)
                        VALUES (:jid, :etype, CAST(:pl AS jsonb))
                        RETURNING seq
                        """
                    ),
                    {"jid": job_id, "etype": event_type, "pl": json.dumps(payload, ensure_ascii=False)},
                )
                seq = int(res.scalar_one())
                signal = json.dumps({"job_id": str(job_id), "seq": seq}, separators=(",", ":"))
                await sess.execute(
                    text("SELECT pg_notify(:ch, :sig)"),
                    {"ch": CHANNEL_NAME, "sig": signal},
                )
                await sess.commit()
                return seq

    async def _fetch_after(self, job_id: uuid.UUID, last_seq: int) -> list[JobEventMessage]:
        if self._fetch_events_fn is not None:
            return await self._fetch_events_fn(job_id, last_seq)
        async with self._sf() as sess:
            res = await sess.execute(
                text(
                    """
                    SELECT seq, job_id, event_type, payload, created_at
                    FROM job_events
                    WHERE job_id = :jid AND seq > :last_seq
                    ORDER BY seq ASC
                    """
                ),
                {"jid": job_id, "last_seq": int(last_seq)},
            )
            rows = res.mappings().all()
        return [
            JobEventMessage(
                seq=int(r["seq"]),
                job_id=r["job_id"],
                event_type=str(r["event_type"]),
                payload=dict(r["payload"] or {}),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def subscribe(self, job_id: uuid.UUID, *, last_seq: int = 0) -> AsyncIterator[JobEventMessage]:
        """Zero-gap stream: 1) register queue FIRST, 2) fetch DB catch-up, 3) deduplicate by seq."""
        q: asyncio.Queue[Any] = asyncio.Queue(maxsize=256)
        self._subs[job_id].add(q)
        last_sent = int(last_seq)
        try:
            # Step 2: initial catch-up AFTER queue registration so live signals are buffered.
            for ev in await self._fetch_after(job_id, last_sent):
                if ev.seq > last_sent:
                    last_sent = ev.seq
                    yield ev

            # Step 3: consume live notifications and _CATCHUP sentinels with strict seq dedup.
            while True:
                item = await q.get()
                if item is _STOP_SENTINEL:
                    return
                if isinstance(item, int) and item <= last_sent:
                    continue
                for ev in await self._fetch_after(job_id, last_sent):
                    if ev.seq > last_sent:
                        last_sent = ev.seq
                        yield ev
        finally:
            bucket = self._subs.get(job_id)
            if bucket is not None:
                bucket.discard(q)
                if not bucket:
                    self._subs.pop(job_id, None)
