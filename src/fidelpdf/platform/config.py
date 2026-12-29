"""Platform configuration driven by a single global deploy switch: FIDELPDF_DEPLOY_MODE."""

from __future__ import annotations

import os
import socket
from pathlib import Path
from typing import Literal, Mapping, Optional

from pydantic import BaseModel, Field

DeployMode = Literal["standalone", "cluster"]


class PlatformConfigError(ValueError):
    """Raised on invalid or incomplete platform startup configuration (fail-fast)."""


def _strip_asyncpg_scheme(url: str) -> str:
    if url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + url[len("postgresql+asyncpg://") :]
    return url


def _parse_csv_lower(raw: str) -> tuple[str, ...]:
    items = [part.strip().lower() for part in raw.split(",") if part.strip()]
    return tuple(dict.fromkeys(items))


class PlatformSettings(BaseModel):
    """Unified platform settings; infrastructure adapters derive solely from `deploy_mode`."""

    deploy_mode: DeployMode = "standalone"
    database_url: str = "postgresql+asyncpg://fidelpdf:fidelpdf@127.0.0.1:5432/fidelpdf"
    database_listen_url: str = ""
    workspace_root: Path = Field(default_factory=lambda: Path("./workspace"))
    workspace_ttl_hours: float = 24.0

    # Cluster object storage (required only when deploy_mode == 'cluster')
    s3_endpoint_url: str = ""
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_region: str = "auto"

    # Vision inference endpoint (required in cluster; optional in standalone)
    vision_endpoint: str = ""

    # Auth, Ops & Payment
    app_origin: str = "http://127.0.0.1:3000"
    jwt_secret: str = ""
    jwt_access_ttl_minutes: int = 20
    jwt_refresh_ttl_days: int = 30
    admin_emails: tuple[str, ...] = ()
    ops_secret: str = ""
    google_client_id: str = ""
    google_client_secret: str = ""
    resend_api_key: str = ""
    payment_provider: str = "creem"
    payment_api_key: str = ""
    payment_webhook_secret: str = ""

    # Worker leasing, fencing & admission controls
    worker_host_name: str = Field(default_factory=socket.gethostname)
    lease_seconds: int = 90
    local_watchdog_seconds: int = 80
    heartbeat_interval_seconds: int = 20
    listen_probe_interval_seconds: int = 20
    max_queue_depth: int = 50
    guest_daily_preview_limit: int = 3
    user_max_concurrent_jobs: int = 2
    max_upload_mb: int = 100
    upload_chunk_mb: int = 5
    upload_session_ttl_hours: int = 2
    max_pdf_pages: int = 500
    otp_cooldown_seconds: int = 60
    otp_ip_hourly_limit: int = 10
    db_retention_days: int = 7
    trusted_proxy_cidrs: tuple[str, ...] = (
        "127.0.0.1/32",
        "::1/128",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
    )

    # Production logging (time + size slicing, gzip archiving, scheduled retention)
    log_dir: Optional[Path] = Field(default_factory=lambda: Path("./logs"))
    log_level: str = "INFO"
    log_format: Literal["json", "text"] = "json"
    log_max_bytes_mb: int = 50
    log_retention_days: int = 14
    log_max_total_mb: int = 1024

    @property
    def storage_kind(self) -> Literal["local", "s3"]:
        return "s3" if self.deploy_mode == "cluster" else "local"

    @property
    def uses_presigned_urls(self) -> bool:
        return self.deploy_mode == "cluster"

    @property
    def effective_listen_url(self) -> str:
        return self.database_listen_url or _strip_asyncpg_scheme(self.database_url)

    def validate_for_runtime(self, *, require_secrets: bool = True) -> None:
        """Fail-fast startup validation enforcing mode invariants."""
        errors: list[str] = []
        if not self.database_url.strip():
            errors.append("DATABASE_URL is required")
        if self.local_watchdog_seconds >= self.lease_seconds:
            errors.append(
                f"local_watchdog_seconds ({self.local_watchdog_seconds}) must be < lease_seconds ({self.lease_seconds})"
            )
        if self.heartbeat_interval_seconds >= self.local_watchdog_seconds:
            errors.append("heartbeat_interval_seconds must be < local_watchdog_seconds")
        if self.deploy_mode == "cluster":
            for field_name, env_name in (
                ("s3_endpoint_url", "S3_ENDPOINT_URL"),
                ("s3_bucket", "S3_BUCKET"),
                ("s3_access_key_id", "S3_ACCESS_KEY_ID"),
                ("s3_secret_access_key", "S3_SECRET_ACCESS_KEY"),
                ("vision_endpoint", "FIDELPDF_VISION_ENDPOINT"),
            ):
                if not getattr(self, field_name).strip():
                    errors.append(f"{env_name} is required when FIDELPDF_DEPLOY_MODE=cluster")
        if require_secrets and len(self.jwt_secret.strip()) < 32:
            errors.append("JWT_SECRET must be at least 32 characters")
        if errors:
            raise PlatformConfigError("; ".join(errors))


def load_platform_settings(environ: Mapping[str, str] | None = None) -> PlatformSettings:
    """Load PlatformSettings from explicit mapping (test-safe) or process environment."""
    env = os.environ if environ is None else environ
    raw_mode = (env.get("FIDELPDF_DEPLOY_MODE") or "standalone").strip().lower()
    if raw_mode not in ("standalone", "cluster"):
        raise PlatformConfigError(
            f"Invalid FIDELPDF_DEPLOY_MODE={raw_mode!r}; expected 'standalone' or 'cluster'"
        )
    return PlatformSettings(
        deploy_mode=raw_mode,  # type: ignore[arg-type]
        database_url=env.get("DATABASE_URL") or PlatformSettings.model_fields["database_url"].default,
        database_listen_url=(env.get("DATABASE_LISTEN_URL") or "").strip(),
        workspace_root=Path(env.get("FIDELPDF_WORKSPACE_ROOT") or "./workspace"),
        workspace_ttl_hours=float(env.get("FIDELPDF_WORKSPACE_TTL_HOURS") or 24.0),
        s3_endpoint_url=(env.get("S3_ENDPOINT_URL") or "").strip(),
        s3_bucket=(env.get("S3_BUCKET") or "").strip(),
        s3_access_key_id=(env.get("S3_ACCESS_KEY_ID") or "").strip(),
        s3_secret_access_key=(env.get("S3_SECRET_ACCESS_KEY") or "").strip(),
        s3_region=(env.get("S3_REGION") or "auto").strip(),
        vision_endpoint=(env.get("FIDELPDF_VISION_ENDPOINT") or "").strip(),
        app_origin=(env.get("APP_ORIGIN") or "http://127.0.0.1:3000").strip(),
        jwt_secret=(env.get("JWT_SECRET") or "").strip(),
        jwt_access_ttl_minutes=int(env.get("JWT_ACCESS_TTL_MINUTES") or 20),
        jwt_refresh_ttl_days=int(env.get("JWT_REFRESH_TTL_DAYS") or 30),
        admin_emails=_parse_csv_lower(env.get("ADMIN_EMAILS") or ""),
        ops_secret=(env.get("FIDELPDF_OPS_SECRET") or "").strip(),
        google_client_id=(env.get("GOOGLE_CLIENT_ID") or "").strip(),
        google_client_secret=(env.get("GOOGLE_CLIENT_SECRET") or "").strip(),
        resend_api_key=(env.get("RESEND_API_KEY") or "").strip(),
        payment_provider=(env.get("PAYMENT_PROVIDER") or "creem").strip().lower(),
        payment_api_key=(env.get("PAYMENT_API_KEY") or "").strip(),
        payment_webhook_secret=(env.get("PAYMENT_WEBHOOK_SECRET") or "").strip(),
        worker_host_name=(env.get("WORKER_HOST_NAME") or socket.gethostname()).strip(),
        log_dir=Path(env["FIDELPDF_LOG_DIR"].strip()) if env.get("FIDELPDF_LOG_DIR", "").strip() else Path("./logs"),
        log_level=(env.get("FIDELPDF_LOG_LEVEL") or "INFO").strip().upper(),
        log_format="text" if (env.get("FIDELPDF_LOG_FORMAT") or "json").strip().lower() == "text" else "json",
        log_max_bytes_mb=max(1, int(env.get("FIDELPDF_LOG_MAX_MB") or 50)),
        log_retention_days=max(1, int(env.get("FIDELPDF_LOG_RETENTION_DAYS") or 14)),
        log_max_total_mb=max(10, int(env.get("FIDELPDF_LOG_MAX_TOTAL_MB") or 1024)),
        max_upload_mb=max(1, int(env.get("FIDELPDF_MAX_UPLOAD_MB") or 100)),
        upload_chunk_mb=max(1, min(20, int(env.get("FIDELPDF_UPLOAD_CHUNK_MB") or 5))),
        upload_session_ttl_hours=max(1, int(env.get("FIDELPDF_UPLOAD_SESSION_TTL_HOURS") or 2)),
        max_pdf_pages=max(1, int(env.get("FIDELPDF_MAX_PDF_PAGES") or 500)),
        max_queue_depth=max(1, int(env.get("FIDELPDF_MAX_QUEUE_DEPTH") or 50)),
        user_max_concurrent_jobs=max(1, int(env.get("FIDELPDF_USER_MAX_CONCURRENT_JOBS") or 2)),
        otp_cooldown_seconds=max(1, int(env.get("FIDELPDF_OTP_COOLDOWN_SECONDS") or 60)),
        otp_ip_hourly_limit=max(1, int(env.get("FIDELPDF_OTP_IP_HOURLY_LIMIT") or 10)),
        db_retention_days=max(1, int(env.get("FIDELPDF_DB_RETENTION_DAYS") or 7)),
    )
