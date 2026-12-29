"""Entry point: `python -m fidelpdf.platform.worker --queues ... --caps ...`."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
from typing import Any, Sequence

from fidelpdf.platform.api.routes_uploads import purge_stale_upload_sessions
from fidelpdf.platform.config import load_platform_settings
from fidelpdf.platform.container import AppContainer
from fidelpdf.platform.logging_config import configure_platform_logging, purge_old_logs
from fidelpdf.platform.worker.runner import WorkerRunner
from fidelpdf.platform.worker.shredder import purge_expired_jobs

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="FidelPDF Platform Async+CPU Worker")
    p.add_argument("--queues", default="fast_preview,full_job,export", help="Comma-separated queue names")
    p.add_argument("--caps", default="cpu_fast,cpu_heavy", help="Comma-separated capability tags")
    p.add_argument("--async-jobs", type=int, default=12, help="Max concurrent async in-flight jobs")
    p.add_argument("--cpu-procs", type=int, default=2, help="ProcessPool size for PDFium/CPU stages")
    p.add_argument("--max-tasks", type=int, default=25, help="ProcessPool max_tasks_per_child memory recycle")
    p.add_argument("--enable-maintenance", action="store_true", help="Run periodic lease reaper + 24h shredder")
    return p


async def _refund_dead_letter_jobs(container: AppContainer, dead_jobs: list[Any]) -> int:
    """Idempotently refund unlocked pages for jobs that exhausted all retries (dead-lettered)."""
    from sqlalchemy import text

    refunded_count = 0
    for dead_jid in dead_jobs:
        try:
            async with container.db.session() as sess:
                async with sess.begin():
                    owner_uid = (
                        await sess.execute(
                            text("SELECT owner_user_id FROM jobs WHERE id = :jid"),
                            {"jid": dead_jid},
                        )
                    ).scalar_one_or_none()
                    if owner_uid is None:
                        continue
                    await sess.execute(
                        text(
                            """
                            UPDATE job_pages SET status = 'failed', updated_at = now()
                            WHERE job_id = :jid AND unlocked = TRUE AND status != 'translated'
                            """
                        ),
                        {"jid": dead_jid},
                    )
            res = await container.ledger.refund_failed_pages(user_id=owner_uid, job_id=dead_jid)
            if res.granted_credits > 0:
                refunded_count += 1
                logger.info("Auto-refunded %d credits for dead job %s", res.granted_credits, dead_jid)
        except Exception as exc:
            logger.exception("Failed auto-refund for dead job %s: %s", dead_jid, exc)
    return refunded_count


async def _purge_db_bloat(container: AppContainer, retention_days: int) -> dict[str, int]:
    """Delete expired high-write rows (job_events, finished tasks, expired OTPs/refresh tokens)."""
    from sqlalchemy import text

    days = max(1, int(retention_days))
    counts: dict[str, int] = {}
    queries = (
        ("job_events", "DELETE FROM job_events WHERE created_at < now() - (:d * INTERVAL '1 day')"),
        ("task_queue", "DELETE FROM task_queue WHERE status IN ('succeeded','dead') AND updated_at < now() - (:d * INTERVAL '1 day')"),
        ("email_otp_codes", "DELETE FROM email_otp_codes WHERE expires_at < now() - INTERVAL '1 day'"),
        ("refresh_tokens", "DELETE FROM refresh_tokens WHERE (revoked_at IS NOT NULL OR expires_at < now()) AND created_at < now() - (:d * INTERVAL '1 day')"),
    )
    async with container.db.session() as sess:
        async with sess.begin():
            for name, sql in queries:
                res = await sess.execute(text(sql), {"d": days})
                counts[name] = int(res.rowcount or 0)
    return counts


async def _maintenance_loop(container: AppContainer, runner: WorkerRunner) -> None:
    """Periodic lease reaper + dead-letter auto-refund (60s), 24h shredder + DB/log cleanup (30m)."""
    tick = 0
    while not runner.draining:
        try:
            requeued, dead_jobs = await container.queue.reap_expired()
            if requeued or dead_jobs:
                logger.info("Reaper: requeued=%d dead_jobs=%d", requeued, len(dead_jobs))
            if dead_jobs:
                await _refund_dead_letter_jobs(container, dead_jobs)
            if tick % 30 == 0:
                purged = await purge_expired_jobs(
                    session_factory=container.db.session_factory,
                    storage=container.storage,
                )
                if purged:
                    logger.info("24h shredder purged %d expired job(s)", len(purged))
                bloat = await _purge_db_bloat(container, container.settings.db_retention_days)
                if any(bloat.values()):
                    logger.info("DB retention cleanup: %s", bloat)
                stale_uploads = purge_stale_upload_sessions(
                    container.settings.workspace_root,
                    max_age_hours=container.settings.upload_session_ttl_hours,
                )
                if stale_uploads:
                    logger.info("Orphan upload cleanup removed %d stale session(s)", stale_uploads)
                if container.settings.log_dir:
                    removed_logs = purge_old_logs(
                        container.settings.log_dir,
                        retention_days=container.settings.log_retention_days,
                        max_total_bytes=container.settings.log_max_total_mb * 1024 * 1024,
                    )
                    if removed_logs:
                        logger.info("Log retention purged %d archive(s)", len(removed_logs))
        except Exception as exc:
            logger.exception("Maintenance loop error: %s", exc)
        tick += 1
        await asyncio.sleep(60.0)


async def _run(argv: Sequence[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    settings = load_platform_settings()
    configure_platform_logging(
        service="worker",
        log_dir=settings.log_dir,
        level=settings.log_level,
        log_format=settings.log_format,
        max_bytes_mb=settings.log_max_bytes_mb,
        retention_days=settings.log_retention_days,
        max_total_mb=settings.log_max_total_mb,
    )
    container = AppContainer.from_settings(settings, require_secrets=False)
    queues = [q.strip() for q in args.queues.split(",") if q.strip()]
    caps = [c.strip() for c in args.caps.split(",") if c.strip()]
    worker_id = f"{settings.worker_host_name}:{queues[0]}:pid{os.getpid()}"

    runner = WorkerRunner(
        worker_id=worker_id,
        host_name=settings.worker_host_name,
        queues=queues,
        capabilities=caps,
        queue_backend=container.queue,
        storage=container.storage,
        event_bus=container.event_bus,
        workspace_root=settings.workspace_root,
        session_factory=container.db.session_factory,
        max_async_jobs=args.async_jobs,
        cpu_procs=args.cpu_procs,
        max_tasks_per_child=args.max_tasks,
        lease_seconds=settings.lease_seconds,
        watchdog_seconds=settings.local_watchdog_seconds,
        heartbeat_interval_seconds=settings.heartbeat_interval_seconds,
    )

    loop = asyncio.get_running_loop()
    for sig_name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                loop.add_signal_handler(sig, runner.request_drain)
            except NotImplementedError:
                signal.signal(sig, lambda *_a: runner.request_drain())

    maint_task = (
        asyncio.create_task(_maintenance_loop(container, runner))
        if (args.enable_maintenance or "fast_preview" in queues)
        else None
    )
    try:
        await runner.run_forever()
    finally:
        if maint_task is not None:
            maint_task.cancel()
            try:
                await maint_task
            except asyncio.CancelledError:
                pass
        await container.close()


if __name__ == "__main__":
    asyncio.run(_run())
