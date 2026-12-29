"""Single-point AppContainer wiring all 10 Protocols strictly from FIDELPDF_DEPLOY_MODE."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from fidelpdf.platform.adapters.auth import JwtAuthProvider
from fidelpdf.platform.adapters.notifier import ResendNotifier
from fidelpdf.platform.adapters.payment_creem import CreemGateway
from fidelpdf.platform.adapters.pg_event_bus import PostgresEventBus
from fidelpdf.platform.adapters.pg_queue import PostgresQueueBackend
from fidelpdf.platform.adapters.pg_rate_limit import PostgresRateLimiter
from fidelpdf.platform.adapters.storage import LocalStorageBackend, S3StorageBackend
from fidelpdf.platform.adapters.vision_client import HttpVisionProvider, LocalVisionProvider
from fidelpdf.platform.config import PlatformSettings
from fidelpdf.platform.db.session import Database
from fidelpdf.platform.protocols import (
    AuthProvider,
    EventBus,
    Notifier,
    PaymentGateway,
    RateLimiter,
    StorageBackend,
    TaskQueueBackend,
    VisionProvider,
)
from fidelpdf.platform.services.auth_service import AuthService
from fidelpdf.platform.services.ledger import CreditLedgerService


@dataclass
class AppContainer:
    """Holds all wired Protocol instances; business services never inspect deploy_mode directly."""

    settings: PlatformSettings
    db: Database
    storage: StorageBackend
    vision: VisionProvider
    queue: TaskQueueBackend
    event_bus: EventBus
    payment: PaymentGateway
    auth: AuthProvider
    rate_limiter: RateLimiter
    notifier: Notifier
    ledger: CreditLedgerService
    auth_service: AuthService

    @classmethod
    def from_settings(
        cls,
        settings: PlatformSettings,
        *,
        require_secrets: bool = True,
        s3_client: Any = None,
    ) -> "AppContainer":
        settings.validate_for_runtime(require_secrets=require_secrets)

        db = Database(settings.database_url)

        storage: StorageBackend
        if settings.deploy_mode == "cluster":
            storage = S3StorageBackend(
                endpoint_url=settings.s3_endpoint_url,
                bucket=settings.s3_bucket,
                access_key_id=settings.s3_access_key_id,
                secret_access_key=settings.s3_secret_access_key,
                region=settings.s3_region,
                client=s3_client,
            )
            vision: VisionProvider = HttpVisionProvider(endpoint=settings.vision_endpoint)
        else:
            storage = LocalStorageBackend(settings.workspace_root)
            vision = (
                HttpVisionProvider(endpoint=settings.vision_endpoint)
                if settings.vision_endpoint
                else LocalVisionProvider()
            )

        jwt_secret = settings.jwt_secret or ("dev-insecure-local-secret-change-in-production-32ch")
        auth = JwtAuthProvider(
            secret=jwt_secret,
            access_ttl_minutes=settings.jwt_access_ttl_minutes,
        )
        queue = PostgresQueueBackend(db.session_factory)
        event_bus = PostgresEventBus(
            listen_dsn=settings.effective_listen_url,
            session_factory=db.session_factory,
            probe_interval_seconds=settings.listen_probe_interval_seconds,
        )
        payment = CreemGateway(
            api_key=settings.payment_api_key,
            webhook_secret=settings.payment_webhook_secret,
        )
        rate_limiter = PostgresRateLimiter(db.session_factory)
        notifier = ResendNotifier(api_key=settings.resend_api_key)
        ledger = CreditLedgerService(db.session_factory)
        auth_service = AuthService(
            session_factory=db.session_factory,
            auth_provider=auth,
            notifier=notifier,
            admin_emails=settings.admin_emails,
            refresh_ttl_days=settings.jwt_refresh_ttl_days,
            otp_cooldown_seconds=settings.otp_cooldown_seconds,
            otp_ip_hourly_limit=settings.otp_ip_hourly_limit,
        )

        return cls(
            settings=settings,
            db=db,
            storage=storage,
            vision=vision,
            queue=queue,
            event_bus=event_bus,
            payment=payment,
            auth=auth,
            rate_limiter=rate_limiter,
            notifier=notifier,
            ledger=ledger,
            auth_service=auth_service,
        )

    async def start(self) -> None:
        await self.event_bus.start()

    async def close(self) -> None:
        await self.event_bus.stop()
        await self.db.close()
