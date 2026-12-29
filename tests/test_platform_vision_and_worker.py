"""Unit tests for vision-svc priority preemption and Async+ProcessPool WorkerRunner."""

from __future__ import annotations

import asyncio
import base64
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest

from fidelpdf.platform.adapters.storage import LocalStorageBackend
from fidelpdf.platform.ids import new_uuid7
from fidelpdf.platform.protocols import ClaimedTask, LeaseLostError
from fidelpdf.platform.vision_svc.app import create_vision_app
from fidelpdf.platform.worker.runner import WorkerRunner


@pytest.mark.asyncio
async def test_vision_svc_high_priority_preempts_normal_queue_and_drains() -> None:
    execution_order: list[str] = []

    def _slow_ocr(raw: bytes) -> list[dict[str, Any]]:
        tag = raw.decode("utf-8")
        execution_order.append(tag)
        time.sleep(0.06)
        return [{"text": tag}]

    app = create_vision_app(max_concurrency=1, ocr_fn=_slow_ocr)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://vision.test") as client:
        assert (await client.get("/healthz")).status_code == 200

        def _req(tag: str, prio: str) -> Any:
            return client.post(
                "/v1/ocr",
                json={"image_b64": base64.b64encode(tag.encode()).decode()},
                headers={"X-Vision-Priority": prio},
            )

        # Saturate single slot with normal_0, then queue normal_1, normal_2, and high_fast
        t0 = asyncio.create_task(_req("normal_0", "normal"))
        await asyncio.sleep(0.015)
        t1 = asyncio.create_task(_req("normal_1", "normal"))
        t2 = asyncio.create_task(_req("normal_2", "normal"))
        t_hi = asyncio.create_task(_req("high_fast", "high"))
        responses = await asyncio.gather(t0, t1, t2, t_hi)
        assert all(r.status_code == 200 for r in responses)

        # high_fast MUST preempt normal_1 / normal_2 right after in-flight normal_0 finishes
        assert execution_order[0] == "normal_0"
        assert execution_order[1] == "high_fast"

        app.state.draining = True
        assert (await client.get("/healthz")).status_code == 503
        await app.state.executor.stop()


class _InMemoryFakeQueue:
    def __init__(self, tasks: list[ClaimedTask], *, heartbeat_ok: bool = True, fail_fence: bool = False) -> None:
        self._tasks = list(tasks)
        self.heartbeat_ok = heartbeat_ok
        self.fail_fence = fail_fence
        self.published: list[tuple[int, str]] = []
        self.nacked: list[tuple[int, bool]] = []
        self.worker_statuses: list[str] = []

    async def claim_next(self, **_kw: Any) -> ClaimedTask | None:
        return self._tasks.pop(0) if self._tasks else None

    async def heartbeat(self, _task: ClaimedTask, **_kw: Any) -> bool:
        return self.heartbeat_ok

    async def assert_fenced_and_publish_run(self, task: ClaimedTask, *, job_status: str = "ready") -> None:
        if self.fail_fence:
            raise LeaseLostError("stale fence token")
        self.published.append((task.id, job_status))

    async def ack(self, task: ClaimedTask) -> None:
        self.published.append((task.id, "ready"))

    async def nack(self, task: ClaimedTask, *, error: str, requeue_delay_seconds: int = 5, count_attempt: bool = True) -> None:
        self.nacked.append((task.id, count_attempt))

    async def upsert_worker_heartbeat(self, *, status: str, **_kw: Any) -> None:
        self.worker_statuses.append(status)


def _make_task(tid: int, token: int = 1) -> ClaimedTask:
    return ClaimedTask(
        id=tid,
        queue_name="fast_preview",
        required_capability="cpu_fast",
        job_id=new_uuid7(),
        task_type="preview_3p",
        fence_token=token,
        locked_by="w1",
        locked_until=datetime.now(timezone.utc) + timedelta(seconds=90),
        payload={},
    )


@pytest.mark.asyncio
async def test_worker_runner_concurrent_async_jobs_and_graceful_drain(tmp_path: Path) -> None:
    tasks = [_make_task(1), _make_task(2), _make_task(3)]
    fq = _InMemoryFakeQueue(tasks)
    peak_concurrent = 0
    active = 0

    async def _handler(_task: ClaimedTask, _pool: Any) -> str:
        nonlocal active, peak_concurrent
        active += 1
        peak_concurrent = max(peak_concurrent, active)
        await asyncio.sleep(0.08)
        active -= 1
        return "preview_ready"

    runner = WorkerRunner(
        worker_id="w1",
        host_name="node-01",
        queues=["fast_preview"],
        capabilities=["cpu_fast"],
        queue_backend=fq,
        storage=LocalStorageBackend(tmp_path),
        task_handler=_handler,
        max_async_jobs=4,
        cpu_procs=1,
        poll_interval_seconds=0.01,
        heartbeat_interval_seconds=0.5,
    )
    run_task = asyncio.create_task(runner.run_forever(drain_grace_seconds=2.0))
    await asyncio.sleep(0.06)
    runner.request_drain()  # SIGTERM graceful drain while tasks are in-flight
    await asyncio.wait_for(run_task, timeout=3.0)

    assert peak_concurrent >= 2  # Truly concurrent async execution (not serialized 1-by-1)
    assert runner.processed_count == 3
    assert len(fq.published) == 3
    assert "draining" in fq.worker_statuses


@pytest.mark.asyncio
async def test_worker_runner_cancels_on_watchdog_and_respects_fencing_loss(tmp_path: Path) -> None:
    # 1) Watchdog cancels partitioned task before peer takeover
    fq_part = _InMemoryFakeQueue([_make_task(10)], heartbeat_ok=False)
    cancelled_seen = False

    async def _hanging_handler(_task: ClaimedTask, _pool: Any) -> str:
        nonlocal cancelled_seen
        try:
            await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            cancelled_seen = True
            raise
        return "ready"

    runner1 = WorkerRunner(
        worker_id="w-part",
        host_name="node-01",
        queues=["fast_preview"],
        capabilities=["cpu_fast"],
        queue_backend=fq_part,
        storage=LocalStorageBackend(tmp_path / "s1"),
        task_handler=_hanging_handler,
        watchdog_seconds=0.10,
        heartbeat_interval_seconds=0.03,
        poll_interval_seconds=0.01,
    )
    t1 = asyncio.create_task(runner1.run_forever(drain_grace_seconds=1.0))
    await asyncio.sleep(0.22)
    runner1.request_drain()
    await asyncio.wait_for(t1, timeout=2.0)
    assert cancelled_seen is True
    assert fq_part.published == []

    # 2) Fencing loss rejects commit cleanly without counting as processed
    fq_fence = _InMemoryFakeQueue([_make_task(11)], fail_fence=True)

    async def _fast_handler(_task: ClaimedTask, _pool: Any) -> str:
        return "ready"

    runner2 = WorkerRunner(
        worker_id="w-stale",
        host_name="node-01",
        queues=["fast_preview"],
        capabilities=["cpu_fast"],
        queue_backend=fq_fence,
        storage=LocalStorageBackend(tmp_path / "s2"),
        task_handler=_fast_handler,
        poll_interval_seconds=0.01,
    )
    t2 = asyncio.create_task(runner2.run_forever(drain_grace_seconds=1.0))
    await asyncio.sleep(0.08)
    runner2.request_drain()
    await asyncio.wait_for(t2, timeout=2.0)
    assert runner2.processed_count == 0
    assert fq_fence.published == []
