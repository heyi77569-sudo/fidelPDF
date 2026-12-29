"""Async I/O + bounded CPU ProcessPool WorkerRunner wrapping the minimal core PDF engine."""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import uuid
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any, Callable, Coroutine, Optional, Sequence

from fidelpdf.platform.adapters.pg_queue import LocalLeaseWatchdog
from fidelpdf.platform.adapters.storage import run_artifact_key
from fidelpdf.platform.protocols import ClaimedTask, EventBus, LeaseLostError, StorageBackend
from fidelpdf.platform.services.watermark import stamp_preview_watermark

logger = logging.getLogger(__name__)

TaskHandler = Callable[[ClaimedTask, ProcessPoolExecutor], Coroutine[Any, Any, str]]


def _default_cpu_preview_sync(pdf_path_str: str, max_pages: int = 3) -> dict[str, Any]:
    """Runs inside an isolated ProcessPool child process (zero PDFIUM_LOCK contention).

    Calls the untouched minimal core engine (`pass0_gatekeeper` + `pdfium_guard`).
    """
    from fidelpdf.fast_start import inspect_source_pages_meta
    from fidelpdf.ir.workspace import JobWorkspace
    from fidelpdf.passes.pass0_gatekeeper import run_pass0_gatekeeper
    from fidelpdf.pdfium_guard import render_page_png

    pdf_path = Path(pdf_path_str)
    ws = JobWorkspace(pdf_path.parent)
    run_pass0_gatekeeper(pdf_path, ws)
    pages_meta = inspect_source_pages_meta(ws.source_ref_path)
    previews: dict[int, tuple[bytes, bytes]] = {}
    for p_idx in range(min(max_pages, len(pages_meta))):
        clean_png = render_page_png(ws.source_ref_path, p_idx, scale=1.5)
        wm_png = stamp_preview_watermark(clean_png)
        previews[p_idx] = (clean_png, wm_png)
    return {"page_count": len(pages_meta), "pages_meta": pages_meta, "previews": previews}


class WorkerRunner:
    """Async event-loop scheduler holding N in-flight LLM jobs while sharing a bounded CPU pool."""

    def __init__(
        self,
        *,
        worker_id: str,
        host_name: str,
        queues: Sequence[str],
        capabilities: Sequence[str],
        queue_backend: Any,
        storage: StorageBackend,
        event_bus: Optional[EventBus] = None,
        task_handler: Optional[TaskHandler] = None,
        max_async_jobs: int = 12,
        cpu_procs: int = 2,
        max_tasks_per_child: int = 25,
        lease_seconds: int = 90,
        watchdog_seconds: float = 80.0,
        heartbeat_interval_seconds: float = 20.0,
        poll_interval_seconds: float = 0.25,
    ) -> None:
        self.worker_id = worker_id
        self.host_name = host_name
        self.queues = tuple(queues)
        self.capabilities = tuple(capabilities)
        self._queue = queue_backend
        self._storage = storage
        self._event_bus = event_bus
        self._custom_handler = task_handler
        self._max_async_jobs = max(1, int(max_async_jobs))
        self._cpu_procs = max(1, int(cpu_procs))
        self._max_tasks_per_child = max(1, int(max_tasks_per_child))
        self._lease_seconds = int(lease_seconds)
        self._watchdog_seconds = float(watchdog_seconds)
        self._hb_interval = float(heartbeat_interval_seconds)
        self._poll_interval = float(poll_interval_seconds)

        self.draining = False
        self._in_flight: set[asyncio.Task[None]] = set()
        self._pool: Optional[ProcessPoolExecutor] = None
        self.processed_count = 0

    def _ensure_pool(self) -> ProcessPoolExecutor:
        if self._pool is None:
            self._pool = ProcessPoolExecutor(
                max_workers=self._cpu_procs,
                max_tasks_per_child=self._max_tasks_per_child,
            )
        return self._pool

    def request_drain(self) -> None:
        """SIGTERM handler: stop claiming new tasks and finish active tasks gracefully."""
        self.draining = True
        logger.info("Worker %s entering draining state (in_flight=%d)", self.worker_id, len(self._in_flight))

    async def _report_worker_heartbeat(self) -> None:
        if hasattr(self._queue, "upsert_worker_heartbeat"):
            await self._queue.upsert_worker_heartbeat(
                worker_id=self.worker_id,
                host_name=self.host_name,
                queues=self.queues,
                capabilities=self.capabilities,
                active_tasks=len(self._in_flight),
                rss_mb=0,
                status="draining" if self.draining else "online",
            )

    async def _default_task_handler(self, task: ClaimedTask, pool: ProcessPoolExecutor) -> str:
        """Default production handler: downloads upload.pdf -> runs minimal core engine -> uploads runs/{token}/."""
        ws_rel = str(task.payload.get("workspace_relpath") or f"job_{task.job_id.hex[:10]}")
        src_key = f"{ws_rel}/upload.pdf"
        loop = asyncio.get_running_loop()

        with tempfile.TemporaryDirectory(prefix=f"fidel_{task.job_id.hex[:8]}_") as tmp_str:
            local_pdf = Path(tmp_str) / "upload.pdf"
            await self._storage.download_file(src_key, local_pdf)
            res = await loop.run_in_executor(pool, _default_cpu_preview_sync, str(local_pdf), 3)

            for p_idx, (clean_png, wm_png) in res["previews"].items():
                await self._storage.put_bytes(
                    run_artifact_key(ws_rel, task.fence_token, f"page_{p_idx}_clean.png"),
                    clean_png,
                    content_type="image/png",
                )
                await self._storage.put_bytes(
                    run_artifact_key(ws_rel, task.fence_token, f"page_{p_idx}_wm.png"),
                    wm_png,
                    content_type="image/png",
                )
                if self._event_bus is not None:
                    await self._event_bus.publish(
                        task.job_id,
                        "page_preview_ready",
                        {"page_index": p_idx, "fence_token": task.fence_token},
                    )
        return "preview_ready" if task.task_type == "preview_3p" else "ready"

    async def _execute_claimed_task(self, task: ClaimedTask) -> None:
        pool = self._ensure_pool()
        handler = self._custom_handler or self._default_task_handler
        work_task = asyncio.create_task(handler(task, pool))

        def _on_watchdog_expire() -> None:
            logger.error("LocalLeaseWatchdog expired for task %s (token=%d); cancelling", task.id, task.fence_token)
            if not work_task.done():
                work_task.cancel()

        watchdog = LocalLeaseWatchdog(
            heartbeat_fn=lambda: self._queue.heartbeat(task, lease_seconds=self._lease_seconds),
            on_expire=_on_watchdog_expire,
            watchdog_seconds=self._watchdog_seconds,
            heartbeat_interval_seconds=self._hb_interval,
        )
        watchdog.start()
        try:
            job_status = await work_task
            if hasattr(self._queue, "assert_fenced_and_publish_run"):
                await self._queue.assert_fenced_and_publish_run(task, job_status=job_status)
            else:
                await self._queue.ack(task)
            self.processed_count += 1
            if self._event_bus is not None:
                await self._event_bus.publish(
                    task.job_id, "job_status", {"status": job_status, "fence_token": task.fence_token}
                )
        except LeaseLostError as exc:
            logger.warning("Task %s lost fencing lease: %s", task.id, exc)
        except asyncio.CancelledError:
            if watchdog.expired:
                logger.warning("Task %s cancelled by local watchdog before peer takeover", task.id)
            elif self.draining:
                try:
                    await self._queue.nack(
                        task, error="worker graceful drain", requeue_delay_seconds=0, count_attempt=False
                    )
                except LeaseLostError:
                    pass
            else:
                raise
        except Exception as exc:
            logger.exception("Task %s failed: %s", task.id, exc)
            try:
                await self._queue.nack(task, error=str(exc), requeue_delay_seconds=5, count_attempt=True)
            except LeaseLostError:
                pass
        finally:
            await watchdog.stop()

    async def poll_and_spawn_once(self) -> bool:
        """Attempt to claim one task if capacity allows and not draining."""
        if self.draining or len(self._in_flight) >= self._max_async_jobs:
            return False
        task = await self._queue.claim_next(
            worker_id=self.worker_id,
            queues=self.queues,
            capabilities=self.capabilities,
            lease_seconds=self._lease_seconds,
        )
        if task is None:
            return False
        t = asyncio.create_task(self._execute_claimed_task(task))
        self._in_flight.add(t)
        t.add_done_callback(self._in_flight.discard)
        return True

    async def run_forever(self, *, drain_grace_seconds: float = 60.0) -> None:
        """Main poll loop; exits cleanly after draining in-flight tasks on SIGTERM."""
        last_hb = 0.0
        try:
            while not self.draining:
                now = asyncio.get_running_loop().time()
                if now - last_hb >= self._hb_interval:
                    await self._report_worker_heartbeat()
                    last_hb = now
                claimed = await self.poll_and_spawn_once()
                if not claimed:
                    await asyncio.sleep(self._poll_interval)

            await self._report_worker_heartbeat()
            if self._in_flight:
                done, pending = await asyncio.wait(self._in_flight, timeout=drain_grace_seconds)
                for p in pending:
                    p.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                _ = done
        finally:
            if self._pool is not None:
                self._pool.shutdown(wait=True, cancel_futures=False)
                self._pool = None
