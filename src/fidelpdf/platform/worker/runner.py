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
from fidelpdf.platform.logging_config import JOB_ID_CTX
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
        workspace_root: Optional[Path] = None,
        session_factory: Optional[Any] = None,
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
        self._workspace_root = workspace_root
        self._session_factory = session_factory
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
        """Runs untouched minimal core translation engine + emits live SSE events via PostgresEventBus."""
        from sqlalchemy import text as sql_text

        from fidelpdf.fast_start import inspect_source_pages_meta, run_fast_start_job_async
        from fidelpdf.ir.workspace import JobWorkspace
        from fidelpdf.passes.pass0_gatekeeper import run_pass0_gatekeeper
        from fidelpdf.pipeline import FidelPDFEngine, build_provider
        from fidelpdf.platform.pricing import compute_page_credit_cost

        _ = pool
        ws_rel = str(task.payload.get("workspace_relpath") or f"job_{task.job_id.hex}")
        dst_lang = str(task.payload.get("dst_lang") or "zh")
        src_lang = str(task.payload.get("src_lang") or "auto")
        preset = str(task.payload.get("preset") or "general")
        translate_images = bool(task.payload.get("translate_images", False))

        ws_dir = (self._workspace_root / ws_rel) if self._workspace_root else Path(tempfile.mkdtemp(prefix="fidel_"))
        ws_dir.mkdir(parents=True, exist_ok=True)

        # Dedicated export handler: renders + strictly slices ONLY unlocked pages (never re-runs LLM!)
        if task.task_type.startswith("export_"):
            from fidelpdf.platform.services.preview_render import slice_pdf_to_unlocked_pages

            mode = str(task.payload.get("mode") or "mono")
            pages = [int(p) for p in (task.payload.get("pages") or [])]
            fname = f"output_{dst_lang}_{mode}.pdf"
            out_path = ws_dir / fname
            await asyncio.to_thread(FidelPDFEngine().render, ws_dir, dst_lang, out_path, mode=mode)
            if pages:
                await asyncio.to_thread(slice_pdf_to_unlocked_pages, out_path, pages, mode)
            await self._storage.put_file(f"{ws_rel}/{fname}", out_path, content_type="application/pdf")
            return "ready"

        local_pdf = ws_dir / "upload.pdf"
        if not local_pdf.is_file():
            await self._storage.download_file(f"{ws_rel}/upload.pdf", local_pdf)

        ws = JobWorkspace(ws_dir)
        if ws.source_ref_path.is_file() and ws.base_ir_path.is_file():
            # Reuse immutable source_ref.pdf prepared by API pre-inspection to avoid
            # Windows file-lock collisions ([WinError 5]) with concurrent preview renders.
            base_ir = await asyncio.to_thread(ws.load_base_ir)
            doc_preflight = base_ir.doc_meta.preflight
            outlines = list(base_ir.outlines or [])
            _, skeleton_pages = await asyncio.to_thread(inspect_source_pages_meta, ws.source_ref_path)
            page_count = len(skeleton_pages)
        else:
            doc_preflight, outlines, page_count = await asyncio.to_thread(run_pass0_gatekeeper, local_pdf, ws)
            _, skeleton_pages = await asyncio.to_thread(inspect_source_pages_meta, ws.source_ref_path)

        pages_spec: Optional[str] = None
        if (task.task_type == "preview_3p" or task.task_type.startswith("translate_lang:")) and page_count > 3:
            pages_spec = "1-3"
        elif isinstance(task.payload.get("pages"), list) and task.payload["pages"]:
            pages_spec = ",".join(str(int(p) + 1) for p in task.payload["pages"])

        loop = asyncio.get_running_loop()
        event_queue: asyncio.Queue[Optional[tuple[str, dict[str, Any]]]] = asyncio.Queue()
        preview_only_indices: Optional[set[int]] = None
        if pages_spec == "1-3":
            preview_only_indices = {0, 1, 2}

        async def _drain_events() -> None:
            if self._event_bus is None:
                return
            last_stage_key: Optional[tuple[Any, ...]] = None
            last_stage_ts = 0.0
            while True:
                item = await event_queue.get()
                if item is None:
                    return
                ev_name, ev_data = item
                # Skip untranslated empty skeleton pages during 3-page preview bursts (e.g. 375p books)
                if ev_name == "page_ready" and preview_only_indices is not None:
                    pg = ev_data.get("page") if isinstance(ev_data, dict) else None
                    pidx = pg.get("page_index") if isinstance(pg, dict) else ev_data.get("page_index")
                    blocks = pg.get("blocks") if isinstance(pg, dict) else None
                    if pidx is not None and int(pidx) not in preview_only_indices and not blocks:
                        continue
                # Throttle rapid identical stage_changed bursts to 1 write / 300ms (always flush transitions & done==total)
                if ev_name == "stage_changed" and isinstance(ev_data, dict):
                    s_key = (ev_data.get("stage"), ev_data.get("step"), ev_data.get("status"))
                    done_v = ev_data.get("done")
                    tot_v = ev_data.get("total")
                    now_t = loop.time()
                    is_final = done_v is not None and tot_v is not None and done_v >= tot_v
                    if s_key == last_stage_key and not is_final and (now_t - last_stage_ts) < 0.30:
                        continue
                    last_stage_key = s_key
                    last_stage_ts = now_t
                try:
                    await self._event_bus.publish(task.job_id, ev_name, ev_data)
                except Exception as exc:
                    logger.warning("Event publish dropped for job %s (%s): %s", task.job_id, ev_name, exc)

        drain_task = asyncio.create_task(_drain_events())

        def _on_event(ev_name: str, ev_data: dict[str, Any]) -> None:
            if self._event_bus is None:
                return
            try:
                loop.call_soon_threadsafe(event_queue.put_nowait, (ev_name, ev_data))
            except Exception:
                pass

        try:
            provider = build_provider(provider_name="openai", target_lang=dst_lang)
        except Exception:
            logger.warning("No LLM API key in env; falling back to mock provider for job %s", task.job_id)
            provider = build_provider(provider_name="mock", target_lang=dst_lang)

        engine = FidelPDFEngine()
        try:
            ir_doc = await run_fast_start_job_async(
                engine,
                ws,
                job_id=str(task.job_id),
                src_lang=src_lang,
                dst_lang=dst_lang,
                preset=preset,
                pages_spec=pages_spec,
                provider=provider,
                doc_preflight=doc_preflight,
                outlines=outlines,
                skeleton_pages=skeleton_pages,
                translate_images=translate_images,
                reused_base=ws.base_ir_path.is_file() and ws.shared_clean_base_path.is_file(),
                fast_first_pages=3,
                on_event=_on_event,
            )
        finally:
            try:
                event_queue.put_nowait(None)
            except Exception:
                pass
            await drain_task

        if self._session_factory is not None:
            total_est = 0
            async with self._session_factory() as sess:
                async with sess.begin():
                    for p in ir_doc.pages:
                        ch = str(p.preflight.route_channel)
                        has_tx = any(not b.locked for b in p.blocks)
                        cost = compute_page_credit_cost(
                            ch, has_translatable_blocks=has_tx, translate_images=translate_images
                        )
                        total_est += cost
                        page_st = (
                            "previewed"
                            if (preview_only_indices is not None and int(p.page_index) in preview_only_indices)
                            else ("pending" if preview_only_indices is not None else "translated")
                        )
                        await sess.execute(
                            sql_text(
                                """
                                INSERT INTO job_pages (job_id, page_index, route_channel, credit_cost, status)
                                VALUES (:jid, :pidx, :ch, :cost, :pst)
                                ON CONFLICT (job_id, page_index) DO UPDATE SET
                                    route_channel = EXCLUDED.route_channel,
                                    credit_cost = EXCLUDED.credit_cost,
                                    status = CASE
                                        WHEN job_pages.status = 'translated' THEN 'translated'
                                        ELSE EXCLUDED.status
                                    END,
                                    updated_at = now()
                                """
                            ),
                            {"jid": task.job_id, "pidx": int(p.page_index), "ch": ch, "cost": cost, "pst": page_st},
                        )
                    await sess.execute(
                        sql_text("UPDATE jobs SET page_count = :pc, estimated_credits = :ec, updated_at = now() WHERE id = :jid"),
                        {"jid": task.job_id, "pc": len(ir_doc.pages), "ec": total_est},
                    )

        if self._event_bus is not None:
            await self._event_bus.publish(
                task.job_id,
                "job_completed",
                {"job_id": str(task.job_id), "dst_lang": dst_lang, "page_count": len(ir_doc.pages)},
            )
        return "preview_ready" if task.task_type == "preview_3p" else "ready"

    async def _execute_claimed_task(self, task: ClaimedTask) -> None:
        job_tok = JOB_ID_CTX.set(str(task.job_id))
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
            if self._event_bus is not None:
                try:
                    await self._event_bus.publish(
                        task.job_id,
                        "error",
                        {"message": str(exc)[:500], "dst_lang": str(task.payload.get("dst_lang") or "")},
                    )
                except Exception:
                    pass
            try:
                await self._queue.nack(task, error=str(exc), requeue_delay_seconds=5, count_attempt=True)
            except LeaseLostError:
                pass
        finally:
            await watchdog.stop()
            JOB_ID_CTX.reset(job_tok)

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
                try:
                    now = asyncio.get_running_loop().time()
                    if now - last_hb >= self._hb_interval:
                        await self._report_worker_heartbeat()
                        last_hb = now
                    claimed = await self.poll_and_spawn_once()
                    if not claimed:
                        await asyncio.sleep(self._poll_interval)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception("Worker poll loop error (retrying in 2s): %s", exc)
                    await asyncio.sleep(2.0)

            try:
                await self._report_worker_heartbeat()
            except Exception:
                pass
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
