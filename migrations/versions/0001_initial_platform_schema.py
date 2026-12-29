"""Initial V1.0 FidelPDF platform schema (13 PG16 tables + UUIDv7 + Fencing indexes).

Revision ID: 0001_initial_platform
Revises: None
Create Date: 2026-12-29
"""

from __future__ import annotations

from alembic import op

revision = "0001_initial_platform"
down_revision = None
branch_labels = None
depends_on = None

_DDL_STATEMENTS_PART1: tuple[str, ...] = (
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
    """,
    """
    CREATE TABLE users (
        id              UUID PRIMARY KEY DEFAULT uuid_generate_v7(),
        email           CITEXT NOT NULL UNIQUE,
        oauth_provider  VARCHAR(24),
        oauth_sub       VARCHAR(128),
        role            VARCHAR(16) NOT NULL DEFAULT 'user' CHECK (role IN ('user','admin')),
        token_version   INTEGER NOT NULL DEFAULT 1,
        credits_balance INTEGER NOT NULL DEFAULT 0 CHECK (credits_balance >= 0),
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (oauth_provider, oauth_sub)
    )
    """,
    """
    CREATE TABLE refresh_tokens (
        id              UUID PRIMARY KEY DEFAULT uuid_generate_v7(),
        user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        token_hash      CHAR(64) NOT NULL UNIQUE,
        expires_at      TIMESTAMPTZ NOT NULL,
        revoked_at      TIMESTAMPTZ,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX idx_refresh_user ON refresh_tokens(user_id) WHERE revoked_at IS NULL",
    """
    CREATE TABLE email_otp_codes (
        id              BIGSERIAL PRIMARY KEY,
        email           CITEXT NOT NULL,
        code_hash       CHAR(64) NOT NULL,
        attempts        SMALLINT NOT NULL DEFAULT 0 CHECK (attempts <= 5),
        expires_at      TIMESTAMPTZ NOT NULL,
        consumed_at     TIMESTAMPTZ,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX idx_otp_email_active ON email_otp_codes(email, created_at DESC) WHERE consumed_at IS NULL",
    """
    CREATE TABLE payment_orders (
        id                UUID PRIMARY KEY DEFAULT uuid_generate_v7(),
        user_id           UUID NOT NULL REFERENCES users(id),
        provider          VARCHAR(24) NOT NULL,
        provider_order_id VARCHAR(128) UNIQUE,
        sku               VARCHAR(32) NOT NULL,
        amount_cents      INTEGER NOT NULL CHECK (amount_cents > 0),
        currency          CHAR(3) NOT NULL DEFAULT 'USD',
        credits_granted   INTEGER NOT NULL CHECK (credits_granted > 0),
        status            VARCHAR(20) NOT NULL DEFAULT 'pending'
                          CHECK (status IN ('pending','paid','refunded','failed')),
        source_slug       VARCHAR(80),
        ref_job_id        UUID,
        webhook_payload   JSONB,
        paid_at           TIMESTAMPTZ,
        created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX idx_orders_user_status ON payment_orders(user_id, status, created_at DESC)",
    """
    CREATE TABLE credit_ledger (
        id              BIGSERIAL PRIMARY KEY,
        user_id         UUID NOT NULL REFERENCES users(id),
        delta           INTEGER NOT NULL CHECK (delta <> 0),
        balance_after   INTEGER NOT NULL CHECK (balance_after >= 0),
        tx_type         VARCHAR(32) NOT NULL CHECK (tx_type IN (
                          'purchase','unlock_deduct','retranslate_deduct',
                          'refund_failed_pages','refund_order','admin_adjust')),
        idempotency_key VARCHAR(128) NOT NULL UNIQUE,
        ref_order_id    UUID REFERENCES payment_orders(id),
        ref_job_id      UUID,
        reason          TEXT,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX idx_ledger_user_time ON credit_ledger(user_id, created_at DESC)",
)

_DDL_STATEMENTS_PART2: tuple[str, ...] = (
    """
    CREATE TABLE jobs (
        id                UUID PRIMARY KEY DEFAULT uuid_generate_v7(),
        owner_user_id     UUID REFERENCES users(id),
        guest_id          UUID,
        client_ip_hash    CHAR(64),
        source_slug       VARCHAR(80),
        filename          VARCHAR(255) NOT NULL,
        file_sha256       CHAR(64) NOT NULL,
        file_size_bytes   BIGINT NOT NULL,
        src_lang          VARCHAR(16) NOT NULL DEFAULT 'auto',
        dst_lang          VARCHAR(16) NOT NULL,
        preset            VARCHAR(32) NOT NULL DEFAULT 'general',
        translate_images  BOOLEAN NOT NULL DEFAULT FALSE,
        page_count        INTEGER NOT NULL DEFAULT 0,
        estimated_credits INTEGER NOT NULL DEFAULT 0,
        charged_credits   INTEGER NOT NULL DEFAULT 0,
        status            VARCHAR(24) NOT NULL DEFAULT 'queued' CHECK (status IN (
                            'queued','parsing','preview_ready','unlocking',
                            'translating','ready','failed','purged')),
        unlocked_at       TIMESTAMPTZ,
        ir_version        INTEGER NOT NULL DEFAULT 1,
        active_run_token  INTEGER NOT NULL DEFAULT 0,
        workspace_relpath VARCHAR(128) NOT NULL,
        expires_at        TIMESTAMPTZ NOT NULL DEFAULT (now() + INTERVAL '24 hours'),
        purged_at         TIMESTAMPTZ,
        created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX idx_jobs_owner ON jobs(owner_user_id, created_at DESC) WHERE purged_at IS NULL",
    "CREATE INDEX idx_jobs_guest ON jobs(guest_id, created_at DESC) WHERE owner_user_id IS NULL",
    "CREATE INDEX idx_jobs_ip_24h ON jobs(client_ip_hash, created_at DESC) WHERE owner_user_id IS NULL",
    "CREATE INDEX idx_jobs_expire ON jobs(expires_at) WHERE purged_at IS NULL",
    """
    CREATE TABLE job_pages (
        job_id          UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        page_index      INTEGER NOT NULL,
        route_channel   VARCHAR(24) NOT NULL,
        credit_cost     SMALLINT NOT NULL CHECK (credit_cost IN (0, 1, 2)),
        unlocked        BOOLEAN NOT NULL DEFAULT FALSE,
        status          VARCHAR(20) NOT NULL DEFAULT 'pending'
                        CHECK (status IN ('pending','previewed','translated','failed')),
        qa_metrics      JSONB,
        updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (job_id, page_index)
    )
    """,
    """
    CREATE TABLE task_queue (
        id                  BIGSERIAL PRIMARY KEY,
        queue_name          VARCHAR(24) NOT NULL CHECK (queue_name IN ('fast_preview','full_job','export')),
        required_capability VARCHAR(24) NOT NULL DEFAULT 'cpu_fast'
                            CHECK (required_capability IN ('cpu_fast','cpu_heavy','gpu_vision')),
        job_id              UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        task_type           VARCHAR(32) NOT NULL,
        priority            SMALLINT NOT NULL DEFAULT 10,
        status              VARCHAR(16) NOT NULL DEFAULT 'queued'
                            CHECK (status IN ('queued','running','succeeded','failed','dead')),
        attempts            SMALLINT NOT NULL DEFAULT 0,
        max_attempts        SMALLINT NOT NULL DEFAULT 3,
        locked_by           VARCHAR(64),
        locked_until        TIMESTAMPTZ,
        run_after           TIMESTAMPTZ NOT NULL DEFAULT now(),
        payload             JSONB NOT NULL DEFAULT '{}'::jsonb,
        last_error          TEXT,
        created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at          TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE UNIQUE INDEX uniq_active_task_per_job ON task_queue(job_id, task_type) WHERE status IN ('queued','running')",
    "CREATE INDEX idx_queue_pop ON task_queue(queue_name, required_capability, priority DESC, id ASC) WHERE status = 'queued'",
    "CREATE INDEX idx_queue_lease ON task_queue(locked_until) WHERE status = 'running'",
    """
    CREATE TABLE job_events (
        seq             BIGSERIAL PRIMARY KEY,
        job_id          UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        event_type      VARCHAR(32) NOT NULL,
        payload         JSONB NOT NULL,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX idx_job_events_lookup ON job_events(job_id, seq)",
    """
    CREATE TABLE glossaries (
        id              UUID PRIMARY KEY DEFAULT uuid_generate_v7(),
        user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name            VARCHAR(80) NOT NULL DEFAULT 'default',
        entries         JSONB NOT NULL DEFAULT '[]'::jsonb,
        updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE audit_logs (
        id              BIGSERIAL PRIMARY KEY,
        actor_user_id   UUID REFERENCES users(id),
        action          VARCHAR(64) NOT NULL,
        target_id       VARCHAR(128),
        meta            JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX idx_audit_time ON audit_logs(created_at DESC)",
    "CREATE INDEX idx_audit_action_target ON audit_logs(action, target_id)",
    """
    CREATE TABLE worker_heartbeats (
        worker_id       VARCHAR(64) PRIMARY KEY,
        host_name       VARCHAR(64) NOT NULL,
        queues          TEXT[] NOT NULL,
        capabilities    TEXT[] NOT NULL,
        active_tasks    SMALLINT NOT NULL DEFAULT 0,
        rss_mb          INTEGER NOT NULL DEFAULT 0,
        status          VARCHAR(16) NOT NULL DEFAULT 'online' CHECK (status IN ('online','draining','offline')),
        last_seen_at    TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE seo_scenarios (
        slug            VARCHAR(80) PRIMARY KEY,
        status          VARCHAR(16) NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','archived')),
        payload         JSONB NOT NULL,
        version         INTEGER NOT NULL DEFAULT 1,
        updated_by      UUID REFERENCES users(id),
        published_at    TIMESTAMPTZ,
        updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX idx_seo_published ON seo_scenarios(status) WHERE status = 'published'",
)


def upgrade() -> None:
    for stmt in (*_DDL_STATEMENTS_PART1, *_DDL_STATEMENTS_PART2):
        op.execute(stmt.strip())


def downgrade() -> None:
    for tbl in (
        "seo_scenarios", "worker_heartbeats", "audit_logs", "glossaries",
        "job_events", "task_queue", "job_pages", "jobs",
        "credit_ledger", "payment_orders", "email_otp_codes", "refresh_tokens", "users",
    ):
        op.execute(f"DROP TABLE IF EXISTS {tbl} CASCADE")
    op.execute("DROP FUNCTION IF EXISTS uuid_generate_v7()")
