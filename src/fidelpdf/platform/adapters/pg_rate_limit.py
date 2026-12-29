"""Multi-API consistent PostgreSQL guest preview RateLimiter."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fidelpdf.platform.protocols import RateLimitExceededError


class PostgresRateLimiter:
    """Counts 24h guest preview jobs in PostgreSQL (shared across all API processes/nodes)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def check_guest_preview_limit(
        self,
        *,
        guest_id: Optional[uuid.UUID],
        client_ip_hash: Optional[str],
        limit: int = 3,
        window_hours: int = 24,
    ) -> int:
        if guest_id is None and not client_ip_hash:
            return 0
        predicates: list[str] = []
        params: dict[str, object] = {"win_h": int(window_hours)}
        if guest_id is not None:
            predicates.append("guest_id = :gid")
            params["gid"] = guest_id
        if client_ip_hash:
            predicates.append("client_ip_hash = :iph")
            params["iph"] = client_ip_hash
        where_match = " OR ".join(predicates)
        sql = text(
            f"""
            SELECT COUNT(*) FROM jobs
            WHERE owner_user_id IS NULL
              AND created_at >= now() - (:win_h * INTERVAL '1 hour')
              AND ({where_match})
            """
        )
        async with self._sf() as sess:
            count = int((await sess.execute(sql, params)).scalar_one())
        if count >= limit:
            raise RateLimitExceededError(
                f"Guest free preview limit reached ({count}/{limit} in {window_hours}h). Please sign in to continue."
            )
        return count
