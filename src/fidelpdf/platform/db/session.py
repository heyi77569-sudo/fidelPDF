"""Async SQLAlchemy 2.0 PostgreSQL engine & session factory + PG16 UUIDv7 bootstrap SQL."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

PG_BOOTSTRAP_SQL: tuple[str, ...] = (
    "CREATE EXTENSION IF NOT EXISTS citext",
    """
    CREATE OR REPLACE FUNCTION uuid_generate_v7() RETURNS uuid AS $$
    DECLARE
      v_time BIGINT := (extract(epoch FROM clock_timestamp()) * 1000)::BIGINT;
      v_bytes BYTEA := decode(lpad(to_hex(v_time), 12, '0'), 'hex')
                       || substring(uuid_send(gen_random_uuid()) FROM 7 FOR 10);
    BEGIN
      v_bytes := set_byte(v_bytes, 6, (get_byte(v_bytes, 6) & 15) | 112);
      v_bytes := set_byte(v_bytes, 8, (get_byte(v_bytes, 8) & 63) | 128);
      RETURN encode(v_bytes, 'hex')::uuid;
    END;
    $$ LANGUAGE plpgsql VOLATILE
    """.strip(),
)


class Database:
    """Thin async DB lifecycle wrapper owning an AsyncEngine and session factory."""

    def __init__(
        self,
        database_url: str,
        *,
        pool_size: int = 10,
        max_overflow: int = 10,
        pool_recycle: int = 1800,
        pool_timeout: int = 10,
        statement_timeout_ms: int = 30_000,
        idle_in_transaction_timeout_ms: int = 60_000,
        echo: bool = False,
    ) -> None:
        self.database_url = database_url
        connect_args: dict[str, object] = {}
        if database_url.startswith("postgresql+asyncpg://"):
            connect_args["server_settings"] = {
                "application_name": "fidelpdf",
                "statement_timeout": str(int(statement_timeout_ms)),
                "idle_in_transaction_session_timeout": str(int(idle_in_transaction_timeout_ms)),
            }
        self.engine: AsyncEngine = create_async_engine(
            database_url,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_recycle=pool_recycle,
            pool_timeout=pool_timeout,
            pool_pre_ping=True,
            connect_args=connect_args,
            echo=echo,
        )
        self.session_factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
            self.engine,
            expire_on_commit=False,
            autoflush=False,
        )

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.session_factory() as sess:
            yield sess

    async def ping(self) -> bool:
        async with self.engine.connect() as conn:
            res = await conn.execute(text("SELECT 1"))
            return res.scalar_one() == 1

    async def bootstrap_pg_extensions(self) -> None:
        async with self.engine.begin() as conn:
            for stmt in PG_BOOTSTRAP_SQL:
                await conn.execute(text(stmt))

    async def close(self) -> None:
        await self.engine.dispose()
