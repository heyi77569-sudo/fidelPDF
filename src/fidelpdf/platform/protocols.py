"""Hexagonal Protocol interfaces and domain errors for the FidelPDF SaaS platform layer.

Zero SaaS concrete SDK imports here: every external dependency (Storage, Vision, Queue,
EventBus, Payment, Auth, RateLimiter, Translator, FormatAdapter, Notifier) sits behind
a clean Protocol wired in one place by `container.py`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator, Literal, Optional, Protocol, Sequence, runtime_checkable

VisionPriority = Literal["high", "normal"]
QueueName = Literal["fast_preview", "full_job", "export"]
CapabilityName = Literal["cpu_fast", "cpu_heavy", "gpu_vision"]


# ---------------------------------------------------------------------------
# Domain Exceptions (HTTP / Worker status-mapped)
# ---------------------------------------------------------------------------

class PlatformError(Exception):
    status_code: int = 500
    code: str = "ERR_PLATFORM"

    def __init__(self, message: str, *, status_code: Optional[int] = None, code: Optional[str] = None) -> None:
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code
        if code is not None:
            self.code = code


class InsufficientCreditsError(PlatformError):
    status_code = 402
    code = "ERR_INSUFFICIENT_CREDITS"


class LeaseLostError(PlatformError):
    """Raised when DB fencing (`attempts == fence_token`) rejects a stale worker write."""

    status_code = 409
    code = "ERR_LEASE_LOST"


class ConflictVersionError(PlatformError):
    """Raised on optimistic lock mismatch (`jobs.ir_version`)."""

    status_code = 409
    code = "ERR_IR_VERSION_CONFLICT"


class RateLimitExceededError(PlatformError):
    status_code = 429
    code = "ERR_RATE_LIMIT"


class WebhookSignatureError(PlatformError):
    status_code = 401
    code = "ERR_WEBHOOK_SIGNATURE"


class AuthError(PlatformError):
    status_code = 401
    code = "ERR_UNAUTHORIZED"


# ---------------------------------------------------------------------------
# Shared Data Transfer Objects
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ClaimedTask:
    id: int
    queue_name: str
    required_capability: str
    job_id: uuid.UUID
    task_type: str
    fence_token: int  # Monotonic task_queue.attempts assigned on claim
    locked_by: str
    locked_until: datetime
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class JobEventMessage:
    seq: int
    job_id: uuid.UUID
    event_type: str
    payload: dict[str, Any]
    created_at: Optional[datetime] = None


@dataclass(frozen=True)
class AuthTokenClaims:
    user_id: uuid.UUID
    email: str
    role: Literal["user", "admin"]
    token_version: int
    expires_at: int


@dataclass(frozen=True)
class CheckoutSession:
    provider: str
    provider_session_id: str
    checkout_url: str


@dataclass(frozen=True)
class ParsedWebhookEvent:
    provider: str
    provider_order_id: str
    internal_order_id: Optional[uuid.UUID]
    event_type: Literal["paid", "refunded", "failed", "ignored"]
    amount_cents: int
    currency: str
    raw_payload: dict[str, Any]


# ---------------------------------------------------------------------------
# 10 Hexagonal Extension Point Protocols (docs/02_BACKEND_ARCHITECTURE.md §6.2)
# ---------------------------------------------------------------------------

@runtime_checkable
class StorageBackend(Protocol):
    """1. Object / local file storage abstraction (LocalStorage <-> S3Storage/R2)."""

    async def put_bytes(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> None: ...
    async def get_bytes(self, key: str) -> bytes: ...
    async def exists(self, key: str) -> bool: ...
    async def put_file(self, key: str, local_path: Path, *, content_type: str = "application/octet-stream") -> None: ...
    async def download_file(self, key: str, dest_path: Path) -> Path: ...
    async def presign_get(self, key: str, *, expires_seconds: int = 300) -> Optional[str]: ...
    async def presign_put(self, key: str, *, expires_seconds: int = 300, content_type: str = "application/pdf") -> Optional[str]: ...
    async def delete_prefix(self, prefix: str) -> int: ...


@runtime_checkable
class VisionProvider(Protocol):
    """2. Vision inference abstraction (LocalVision <-> HttpVision/vision-svc GPU)."""

    async def ocr_page(self, image_bytes: bytes, *, priority: VisionPriority = "normal") -> list[dict[str, Any]]: ...
    async def detect_layout(self, image_bytes: bytes, *, priority: VisionPriority = "normal") -> list[dict[str, Any]]: ...
    async def inpaint_mask(self, image_bytes: bytes, mask_bytes: bytes, *, priority: VisionPriority = "normal") -> bytes: ...


@runtime_checkable
class TaskQueueBackend(Protocol):
    """3. Distributed task queue with fencing token & lease recovery."""

    async def enqueue(
        self,
        *,
        queue_name: QueueName,
        job_id: uuid.UUID,
        task_type: str,
        required_capability: CapabilityName = "cpu_fast",
        priority: int = 10,
        payload: Optional[dict[str, Any]] = None,
    ) -> int: ...
    async def claim_next(
        self,
        *,
        worker_id: str,
        queues: Sequence[str],
        capabilities: Sequence[str],
        lease_seconds: int = 90,
    ) -> Optional[ClaimedTask]: ...
    async def heartbeat(self, task: ClaimedTask, *, lease_seconds: int = 90) -> bool: ...
    async def ack(self, task: ClaimedTask) -> None: ...
    async def nack(self, task: ClaimedTask, *, error: str, requeue_delay_seconds: int = 5, count_attempt: bool = True) -> None: ...
    async def reap_expired(self) -> tuple[int, list[uuid.UUID]]: ...


@runtime_checkable
class EventBus(Protocol):
    """4. Cross-process SSE fan-out & durable catch-up event bus."""

    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def publish(self, job_id: uuid.UUID, event_type: str, payload: dict[str, Any]) -> int: ...
    def subscribe(self, job_id: uuid.UUID, *, last_seq: int = 0) -> AsyncIterator[JobEventMessage]: ...
    def is_healthy(self) -> bool: ...


@runtime_checkable
class PaymentGateway(Protocol):
    """5. MoR / payment provider abstraction (V1.0 default: CreemGateway)."""

    provider_name: str

    async def create_checkout(
        self,
        *,
        order_id: uuid.UUID,
        sku: str,
        amount_cents: int,
        currency: str,
        customer_email: str,
        success_url: str,
        cancel_url: str,
        metadata: dict[str, str],
    ) -> CheckoutSession: ...
    def verify_and_parse_webhook(self, raw_body: bytes, headers: dict[str, str]) -> ParsedWebhookEvent: ...


@runtime_checkable
class AuthProvider(Protocol):
    """6. Stateless Access JWT + revocable Refresh Token auth abstraction."""

    def issue_access_token(self, *, user_id: uuid.UUID, email: str, role: Literal["user", "admin"], token_version: int) -> str: ...
    def verify_access_token(self, token: str) -> AuthTokenClaims: ...
    def generate_refresh_token(self) -> tuple[str, str]: ...  # (raw_token, sha256_hash)
    def generate_otp_code(self) -> tuple[str, str]: ...       # (6-digit code, sha256_hash)


@runtime_checkable
class RateLimiter(Protocol):
    """7. Multi-API consistent rate limiter (PG default <-> Redis)."""

    async def check_guest_preview_limit(
        self, *, guest_id: Optional[uuid.UUID], client_ip_hash: Optional[str], limit: int, window_hours: int = 24
    ) -> int: ...


@runtime_checkable
class DocumentFormatAdapter(Protocol):
    """9. V1.5 multi-format extension seam (V1.0: PdfFormatAdapter; V1.5: PPTX/DOCX/XLSX/EPUB)."""

    format_name: str
    supported_extensions: tuple[str, ...]

    def inspect_pages(self, source_path: Path) -> list[dict[str, Any]]: ...


@runtime_checkable
class Notifier(Protocol):
    """10. Transactional email & ops alert notifier (Resend / Webhook)."""

    async def send_otp_email(self, *, to_email: str, code: str, ttl_minutes: int = 10) -> None: ...
    async def send_ops_alert(self, *, title: str, detail: str, severity: Literal["warn", "critical"] = "warn") -> None: ...
