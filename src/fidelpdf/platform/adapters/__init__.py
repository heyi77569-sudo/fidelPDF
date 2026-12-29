"""Concrete platform infrastructure adapters implementing Protocols."""

from fidelpdf.platform.adapters.auth import JwtAuthProvider
from fidelpdf.platform.adapters.notifier import ResendNotifier
from fidelpdf.platform.adapters.payment_creem import CreemGateway
from fidelpdf.platform.adapters.pg_event_bus import CHANNEL_NAME, PostgresEventBus
from fidelpdf.platform.adapters.pg_queue import LocalLeaseWatchdog, PostgresQueueBackend
from fidelpdf.platform.adapters.pg_rate_limit import PostgresRateLimiter
from fidelpdf.platform.adapters.storage import (
    LocalStorageBackend,
    S3StorageBackend,
    normalize_storage_key,
    run_artifact_key,
)
from fidelpdf.platform.adapters.vision_client import HttpVisionProvider, LocalVisionProvider

__all__ = [
    "CHANNEL_NAME",
    "CreemGateway",
    "HttpVisionProvider",
    "JwtAuthProvider",
    "LocalLeaseWatchdog",
    "LocalStorageBackend",
    "LocalVisionProvider",
    "PostgresEventBus",
    "PostgresQueueBackend",
    "PostgresRateLimiter",
    "ResendNotifier",
    "S3StorageBackend",
    "normalize_storage_key",
    "run_artifact_key",
]
