"""24-hour physical file shredder (works identically for LocalStorage and S3/R2)."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fidelpdf.platform.protocols import StorageBackend

logger = logging.getLogger(__name__)


async def shred_job_artifacts(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    job_id: uuid.UUID,
    workspace_relpath: str,
) -> int:
    """Physically delete all stored files for one job and record purged_at in PostgreSQL."""
    deleted_files = await storage.delete_prefix(workspace_relpath)
    async with session_factory() as sess:
        async with sess.begin():
            await sess.execute(
                text(
                    """
                    UPDATE jobs
                    SET status = 'purged', purged_at = now(), updated_at = now()
                    WHERE id = :jid AND purged_at IS NULL
                    """
                ),
                {"jid": job_id},
            )
            await sess.execute(
                text(
                    """
                    UPDATE task_queue
                    SET status = 'dead', locked_until = NULL, last_error = 'job_purged', updated_at = now()
                    WHERE job_id = :jid AND status IN ('queued','running')
                    """
                ),
                {"jid": job_id},
            )
    return deleted_files


async def purge_expired_jobs(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    storage: StorageBackend,
    batch_limit: int = 100,
) -> list[uuid.UUID]:
    """Scan expired unpurged jobs, delete their storage prefixes, and mark status='purged'."""
    async with session_factory() as sess:
        rows = (
            await sess.execute(
                text(
                    """
                    SELECT id, workspace_relpath
                    FROM jobs
                    WHERE expires_at < now() AND purged_at IS NULL
                    ORDER BY expires_at ASC
                    LIMIT :lim
                    """
                ),
                {"lim": int(batch_limit)},
            )
        ).mappings().all()

    purged: list[uuid.UUID] = []
    for row in rows:
        jid: uuid.UUID = row["id"]
        relpath = str(row["workspace_relpath"])
        try:
            await shred_job_artifacts(
                session_factory=session_factory,
                storage=storage,
                job_id=jid,
                workspace_relpath=relpath,
            )
            purged.append(jid)
        except Exception as exc:
            logger.exception("Failed to shred expired job %s (%s): %s", jid, relpath, exc)
    return purged
