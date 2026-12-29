"""SQLAlchemy 2.0 ORM models for all 13 FidelPDF PostgreSQL 16 production tables.

Schema strictly matches docs/02_BACKEND_ARCHITECTURE.md §3:
  - Entity primary keys: RFC 9562 time-ordered UUIDv7 (app-generated + PG fallback)
  - High-write tables (ledger, queue, events, audit, otp): BIGINT (BIGSERIAL)
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from fidelpdf.platform.ids import new_uuid7


class CITEXT(UserDefinedType):
    """PostgreSQL CITEXT column type (requires `CREATE EXTENSION IF NOT EXISTS citext`)."""

    cache_ok = True

    def get_col_spec(self, **kw: Any) -> str:
        return "CITEXT"


class Base(DeclarativeBase):
    pass


PG_UUIDV7_SERVER_DEFAULT = text("uuid_generate_v7()")


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('user','admin')", name="ck_users_role"),
        CheckConstraint("credits_balance >= 0", name="ck_users_credits_nonneg"),
        UniqueConstraint("oauth_provider", "oauth_sub", name="uq_users_oauth"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=new_uuid7, server_default=PG_UUIDV7_SERVER_DEFAULT
    )
    email: Mapped[str] = mapped_column(CITEXT(), nullable=False, unique=True)
    oauth_provider: Mapped[Optional[str]] = mapped_column(String(24))
    oauth_sub: Mapped[Optional[str]] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="user", server_default="user")
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    credits_balance: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class RefreshToken(Base):
    __tablename__ = "refresh_tokens"
    __table_args__ = (
        Index("idx_refresh_user", "user_id", postgresql_where=text("revoked_at IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=new_uuid7, server_default=PG_UUIDV7_SERVER_DEFAULT
    )
    user_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class EmailOtpCode(Base):
    __tablename__ = "email_otp_codes"
    __table_args__ = (
        CheckConstraint("attempts <= 5", name="ck_otp_max_attempts"),
        Index("idx_otp_email_active", "email", text("created_at DESC"), postgresql_where=text("consumed_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(CITEXT(), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0, server_default="0")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class PaymentOrder(Base):
    __tablename__ = "payment_orders"
    __table_args__ = (
        CheckConstraint("amount_cents > 0", name="ck_orders_amount_pos"),
        CheckConstraint("credits_granted > 0", name="ck_orders_credits_pos"),
        CheckConstraint("status IN ('pending','paid','refunded','failed')", name="ck_orders_status"),
        Index("idx_orders_user_status", "user_id", "status", text("created_at DESC")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=new_uuid7, server_default=PG_UUIDV7_SERVER_DEFAULT
    )
    user_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    provider_order_id: Mapped[Optional[str]] = mapped_column(String(128), unique=True)
    sku: Mapped[str] = mapped_column(String(32), nullable=False)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD", server_default="USD")
    credits_granted: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending")
    source_slug: Mapped[Optional[str]] = mapped_column(String(80))
    ref_job_id: Mapped[Optional[uuid.UUID]] = mapped_column(PG_UUID(as_uuid=True))
    webhook_payload: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class CreditLedger(Base):
    __tablename__ = "credit_ledger"
    __table_args__ = (
        CheckConstraint("delta <> 0", name="ck_ledger_delta_nonzero"),
        CheckConstraint("balance_after >= 0", name="ck_ledger_balance_nonneg"),
        CheckConstraint(
            "tx_type IN ('purchase','unlock_deduct','retranslate_deduct','refund_failed_pages','refund_order','admin_adjust')",
            name="ck_ledger_tx_type",
        ),
        Index("idx_ledger_user_time", "user_id", text("created_at DESC")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    delta: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False)
    tx_type: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    ref_order_id: Mapped[Optional[uuid.UUID]] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("payment_orders.id"))
    ref_job_id: Mapped[Optional[uuid.UUID]] = mapped_column(PG_UUID(as_uuid=True))
    reason: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','parsing','preview_ready','unlocking','translating','ready','failed','purged')",
            name="ck_jobs_status",
        ),
        Index("idx_jobs_owner", "owner_user_id", text("created_at DESC"), postgresql_where=text("purged_at IS NULL")),
        Index("idx_jobs_guest", "guest_id", text("created_at DESC"), postgresql_where=text("owner_user_id IS NULL")),
        Index("idx_jobs_ip_24h", "client_ip_hash", text("created_at DESC"), postgresql_where=text("owner_user_id IS NULL")),
        Index("idx_jobs_expire", "expires_at", postgresql_where=text("purged_at IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=new_uuid7, server_default=PG_UUIDV7_SERVER_DEFAULT
    )
    owner_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("users.id"))
    guest_id: Mapped[Optional[uuid.UUID]] = mapped_column(PG_UUID(as_uuid=True))
    client_ip_hash: Mapped[Optional[str]] = mapped_column(String(64))
    source_slug: Mapped[Optional[str]] = mapped_column(String(80))
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    src_lang: Mapped[str] = mapped_column(String(16), nullable=False, default="auto", server_default="auto")
    dst_lang: Mapped[str] = mapped_column(String(16), nullable=False)
    preset: Mapped[str] = mapped_column(String(32), nullable=False, default="general", server_default="general")
    translate_images: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("FALSE"))
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    estimated_credits: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    charged_credits: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="queued", server_default="queued")
    unlocked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ir_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    active_run_token: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    workspace_relpath: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now() + INTERVAL '24 hours'")
    )
    purged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class JobPage(Base):
    __tablename__ = "job_pages"
    __table_args__ = (
        CheckConstraint("credit_cost IN (0, 1, 2)", name="ck_job_pages_cost"),
        CheckConstraint("status IN ('pending','previewed','translated','failed')", name="ck_job_pages_status"),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
    )
    page_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    route_channel: Mapped[str] = mapped_column(String(24), nullable=False)
    credit_cost: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    unlocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("FALSE"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending")
    qa_metrics: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class TaskQueue(Base):
    __tablename__ = "task_queue"
    __table_args__ = (
        CheckConstraint("queue_name IN ('fast_preview','full_job','export')", name="ck_queue_name"),
        CheckConstraint("required_capability IN ('cpu_fast','cpu_heavy','gpu_vision')", name="ck_queue_cap"),
        CheckConstraint("status IN ('queued','running','succeeded','failed','dead')", name="ck_queue_status"),
        Index(
            "uniq_active_task_per_job",
            "job_id",
            "task_type",
            unique=True,
            postgresql_where=text("status IN ('queued','running')"),
        ),
        Index(
            "idx_queue_pop",
            "queue_name",
            "required_capability",
            text("priority DESC"),
            "id",
            postgresql_where=text("status = 'queued'"),
        ),
        Index("idx_queue_lease", "locked_until", postgresql_where=text("status = 'running'")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    queue_name: Mapped[str] = mapped_column(String(24), nullable=False)
    required_capability: Mapped[str] = mapped_column(String(24), nullable=False, default="cpu_fast", server_default="cpu_fast")
    job_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    task_type: Mapped[str] = mapped_column(String(32), nullable=False)
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=10, server_default="10")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued", server_default="queued")
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=3, server_default="3")
    locked_by: Mapped[Optional[str]] = mapped_column(String(64))
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class JobEvent(Base):
    __tablename__ = "job_events"
    __table_args__ = (Index("idx_job_events_lookup", "job_id", "seq"),)

    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Glossary(Base):
    __tablename__ = "glossaries"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=new_uuid7, server_default=PG_UUIDV7_SERVER_DEFAULT
    )
    user_id: Mapped[uuid.UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False, default="default", server_default="default")
    entries: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("idx_audit_time", text("created_at DESC")),
        Index("idx_audit_action_target", "action", "target_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[Optional[str]] = mapped_column(String(128))
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"
    __table_args__ = (CheckConstraint("status IN ('online','draining','offline')", name="ck_worker_status"),)

    worker_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    host_name: Mapped[str] = mapped_column(String(64), nullable=False)
    queues: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    capabilities: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    active_tasks: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0, server_default="0")
    rss_mb: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="online", server_default="online")
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class SeoScenario(Base):
    __tablename__ = "seo_scenarios"
    __table_args__ = (
        CheckConstraint("status IN ('draft','published','archived')", name="ck_seo_status"),
        Index("idx_seo_published", "status", postgresql_where=text("status = 'published'")),
    )

    slug: Mapped[str] = mapped_column(String(80), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft", server_default="draft")
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("users.id"))
    published_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
