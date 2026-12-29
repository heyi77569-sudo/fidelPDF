"""Contract & resilience unit tests for Storage, Auth, Creem, Watchdog, EventBus, Watermark, Vision."""

from __future__ import annotations

import asyncio
import io
import json
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image

from fidelpdf.platform.adapters.auth import JwtAuthProvider
from fidelpdf.platform.adapters.payment_creem import CreemGateway
from fidelpdf.platform.adapters.pg_event_bus import CHANNEL_NAME, PostgresEventBus
from fidelpdf.platform.adapters.pg_queue import LocalLeaseWatchdog
from fidelpdf.platform.adapters.storage import (
    LocalStorageBackend,
    S3StorageBackend,
    run_artifact_key,
)
from fidelpdf.platform.adapters.vision_client import HttpVisionProvider
from fidelpdf.platform.ids import new_uuid7
from fidelpdf.platform.protocols import AuthError, JobEventMessage, WebhookSignatureError
from fidelpdf.platform.services.watermark import stamp_preview_watermark


class _FakeS3Client:
    """In-memory S3 client validating S3StorageBackend parity with LocalStorageBackend."""

    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str = "") -> None:
        self.objects[(Bucket, Key)] = bytes(Body)

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if (Bucket, Key) not in self.objects:
            err = RuntimeError("NoSuchKey")
            err.response = {"Error": {"Code": "NoSuchKey"}}  # type: ignore[attr-defined]
            raise err
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        if (Bucket, Key) not in self.objects:
            err = RuntimeError("404")
            err.response = {"Error": {"Code": "404"}}  # type: ignore[attr-defined]
            raise err
        return {}

    def upload_file(self, filename: str, bucket: str, key: str, ExtraArgs: Any = None) -> None:
        self.objects[(bucket, key)] = Path(filename).read_bytes()

    def download_file(self, bucket: str, key: str, filename: str) -> None:
        Path(filename).write_bytes(self.objects[(bucket, key)])

    def generate_presigned_url(self, op: str, *, Params: dict[str, str], ExpiresIn: int) -> str:
        return f"https://r2.test/{Params['Bucket']}/{Params['Key']}?op={op}&exp={ExpiresIn}"

    def list_objects_v2(self, *, Bucket: str, Prefix: str, ContinuationToken: Any = None) -> dict[str, Any]:
        keys = sorted(k for (b, k) in self.objects if b == Bucket and k.startswith(Prefix))
        return {"Contents": [{"Key": k} for k in keys], "IsTruncated": False}

    def delete_objects(self, *, Bucket: str, Delete: dict[str, Any]) -> None:
        for obj in Delete["Objects"]:
            self.objects.pop((Bucket, obj["Key"]), None)


@pytest.mark.asyncio
@pytest.mark.parametrize("backend_kind", ["local", "s3"])
async def test_storage_backend_contract_parity(tmp_path: Path, backend_kind: str) -> None:
    if backend_kind == "local":
        store: Any = LocalStorageBackend(tmp_path / "store")
    else:
        store = S3StorageBackend(
            endpoint_url="https://r2.test",
            bucket="fidelpdf-test",
            access_key_id="k",
            secret_access_key="s",
            client=_FakeS3Client(),
        )

    key1 = run_artifact_key("job_abc", 1, "ir_zh.json")
    key2 = run_artifact_key("job_abc", 2, "ir_zh.json")
    assert key1 == "job_abc/runs/1/ir_zh.json"
    assert key2 == "job_abc/runs/2/ir_zh.json"

    await store.put_bytes(key1, b'{"v":1}')
    await store.put_bytes(key2, b'{"v":2}')
    assert await store.exists(key1) is True
    assert await store.get_bytes(key1) == b'{"v":1}'
    assert await store.get_bytes(key2) == b'{"v":2}'

    src_file = tmp_path / "src.bin"
    src_file.write_bytes(b"%PDF-1.7 test")
    await store.put_file("job_abc/upload.pdf", src_file)
    dst_file = tmp_path / "downloaded.pdf"
    await store.download_file("job_abc/upload.pdf", dst_file)
    assert dst_file.read_bytes() == b"%PDF-1.7 test"

    presigned = await store.presign_get("job_abc/upload.pdf", expires_seconds=300)
    if backend_kind == "local":
        assert presigned is None
    else:
        assert presigned is not None and "exp=300" in presigned

    with pytest.raises(ValueError, match="Unsafe storage key"):
        await store.put_bytes("../escape.txt", b"bad")

    deleted = await store.delete_prefix("job_abc")
    assert deleted == 3
    assert await store.exists(key1) is False
    with pytest.raises(FileNotFoundError):
        await store.get_bytes(key1)


def test_jwt_auth_provider_tokens_otp_and_expiration() -> None:
    auth = JwtAuthProvider(secret="s" * 40, access_ttl_minutes=20)
    uid = new_uuid7()
    token = auth.issue_access_token(user_id=uid, email="Alice@Example.com", role="admin", token_version=3)
    claims = auth.verify_access_token(token)
    assert claims.user_id == uid
    assert claims.email == "alice@example.com"
    assert claims.role == "admin"
    assert claims.token_version == 3

    expired = auth.issue_access_token(
        user_id=uid, email="a@b.com", role="user", token_version=1, now_ts=int(time.time()) - 3600
    )
    with pytest.raises(AuthError) as exc_info:
        auth.verify_access_token(expired)
    assert exc_info.value.code == "ERR_TOKEN_EXPIRED"

    raw_ref, ref_hash = auth.generate_refresh_token()
    assert len(ref_hash) == 64 and ref_hash == auth.hash_refresh_token(raw_ref)

    code, otp_hash = auth.generate_otp_code()
    assert len(code) == 6 and code.isdigit()
    assert auth.verify_otp_hash(code, otp_hash) is True
    assert auth.verify_otp_hash("000000" if code != "000000" else "999999", otp_hash) is False
    assert auth.hash_client_ip("1.2.3.4") == auth.hash_client_ip(" 1.2.3.4 ")


@pytest.mark.asyncio
async def test_creem_gateway_checkout_and_hmac_webhook() -> None:
    captured: dict[str, Any] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content.decode("utf-8"))
        captured["api_key"] = request.headers.get("x-api-key")
        return httpx.Response(200, json={"id": "chk_123", "checkout_url": "https://creem.io/pay/chk_123"})

    order_id = new_uuid7()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        gw = CreemGateway(
            api_key="creem_live_key",
            webhook_secret="whsec_super_secret",
            product_id_by_sku={"pack_pro_80": "prod_pro_80"},
            http_client=client,
        )
        session = await gw.create_checkout(
            order_id=order_id,
            sku="pack_pro_80",
            amount_cents=1499,
            currency="USD",
            customer_email="buyer@example.com",
            success_url="https://fidelpdf.com/app?checkout=success",
            cancel_url="https://fidelpdf.com/pricing",
            metadata={"source_slug": "translate-legal-document"},
        )
    assert session.checkout_url == "https://creem.io/pay/chk_123"
    assert captured["api_key"] == "creem_live_key"
    assert captured["body"]["product_id"] == "prod_pro_80"

    raw_webhook = json.dumps(
        {
            "eventType": "checkout.completed",
            "object": {
                "order": {"id": "ord_creem_999", "amount": 1499, "currency": "USD"},
                "metadata": {"internal_order_id": str(order_id)},
            },
        }
    ).encode("utf-8")
    valid_sig = gw.sign_payload(raw_webhook)
    parsed = gw.verify_and_parse_webhook(raw_webhook, {"Creem-Signature": valid_sig})
    assert parsed.event_type == "paid"
    assert parsed.provider_order_id == "ord_creem_999"
    assert parsed.internal_order_id == order_id

    with pytest.raises(WebhookSignatureError):
        gw.verify_and_parse_webhook(raw_webhook, {"Creem-Signature": "deadbeef"})


@pytest.mark.asyncio
async def test_local_lease_watchdog_cancels_partitioned_worker() -> None:
    expired_flag = asyncio.Event()

    async def _failing_hb() -> bool:
        return False

    wd = LocalLeaseWatchdog(
        heartbeat_fn=_failing_hb,
        on_expire=expired_flag.set,
        watchdog_seconds=0.12,
        heartbeat_interval_seconds=0.04,
    )
    wd.start()
    await asyncio.wait_for(expired_flag.wait(), timeout=1.0)
    await wd.stop()
    assert wd.expired is True


@pytest.mark.asyncio
async def test_postgres_event_bus_probe_timeout_reconnect_and_zero_gap_catchup() -> None:
    """Simulates silent TCP half-open drop -> SELECT 1 timeout -> auto-reconnect -> _CATCHUP."""
    job_id = new_uuid7()
    db_events: list[JobEventMessage] = [
        JobEventMessage(seq=1, job_id=job_id, event_type="stage", payload={"s": "init"}),
    ]
    conn_seq = 0
    listeners: list[Any] = []

    class _FakeAsyncpgConn:
        def __init__(self, idx: int) -> None:
            self.idx = idx
            self.closed = False

        async def add_listener(self, ch: str, cb: Any) -> None:
            assert ch == CHANNEL_NAME
            listeners.append((self, cb))

        async def remove_listener(self, ch: str, cb: Any) -> None:
            pass

        async def fetchval(self, sql: str) -> int:
            if self.idx == 1:
                # Simulate silent NAT/TCP half-open freeze on first connection's SELECT 1 probe
                await asyncio.sleep(1.0)
            return 1

        async def close(self) -> None:
            self.closed = True

    async def _fake_connect(_dsn: str) -> _FakeAsyncpgConn:
        nonlocal conn_seq
        conn_seq += 1
        return _FakeAsyncpgConn(conn_seq)

    async def _fake_fetch(jid: uuid.UUID, last_seq: int) -> list[JobEventMessage]:
        return [e for e in db_events if e.job_id == jid and e.seq > last_seq]

    bus = PostgresEventBus(
        listen_dsn="postgresql://fake",
        session_factory=None,  # type: ignore[arg-type]
        probe_interval_seconds=0.05,
        probe_timeout_seconds=0.04,
        backoff_schedule=(0.02,),
        connect_fn=_fake_connect,
        fetch_events_fn=_fake_fetch,
    )
    await bus.start()
    await asyncio.sleep(0.02)

    received_a: list[int] = []
    received_b: list[int] = []

    async def _consume(target: list[int], expected_count: int) -> None:
        async for ev in bus.subscribe(job_id, last_seq=0):
            target.append(ev.seq)
            if len(target) >= expected_count:
                return

    task_a = asyncio.create_task(_consume(received_a, 6))
    task_b = asyncio.create_task(_consume(received_b, 6))
    await asyncio.sleep(0.03)

    # Append 5 events during connection #1's silent half-open freeze (NO pg_notify delivered!)
    for s in range(2, 7):
        db_events.append(JobEventMessage(seq=s, job_id=job_id, event_type="page_done", payload={"p": s}))

    # Bus must detect probe timeout, reconnect (#2), broadcast _CATCHUP, and deliver all 5 events
    await asyncio.wait_for(asyncio.gather(task_a, task_b), timeout=2.0)
    await bus.stop()

    assert bus.reconnect_count >= 1
    assert received_a == [1, 2, 3, 4, 5, 6]
    assert received_b == [1, 2, 3, 4, 5, 6]


def test_watermark_stamper_modifies_preview_png_preserving_dimensions() -> None:
    img = Image.new("RGB", (600, 800), (255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    clean_bytes = buf.getvalue()

    marked = stamp_preview_watermark(clean_bytes)
    assert marked != clean_bytes
    with Image.open(io.BytesIO(marked)) as out:
        assert out.size == (600, 800)


@pytest.mark.asyncio
async def test_http_vision_provider_forwards_priority_header() -> None:
    seen_priorities: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_priorities.append(request.headers.get("x-vision-priority", ""))
        return httpx.Response(200, json={"lines": [{"text": "OK"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        vp = HttpVisionProvider(endpoint="http://vision-svc:8001", http_client=client)
        res_hi = await vp.ocr_page(b"png", priority="high")
        res_lo = await vp.ocr_page(b"png", priority="normal")
    assert res_hi == [{"text": "OK"}] and res_lo == [{"text": "OK"}]
    assert seen_priorities == ["high", "normal"]
