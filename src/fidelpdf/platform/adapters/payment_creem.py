"""Creem MoR PaymentGateway implementation (V1.0 primary payment provider)."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from typing import Any, Mapping, Optional

import httpx

from fidelpdf.platform.protocols import (
    CheckoutSession,
    ParsedWebhookEvent,
    WebhookSignatureError,
)


class CreemGateway:
    """Implements PaymentGateway for Creem (https://docs.creem.io)."""

    provider_name = "creem"

    def __init__(
        self,
        *,
        api_key: str,
        webhook_secret: str,
        product_id_by_sku: Optional[Mapping[str, str]] = None,
        api_base: str = "https://api.creem.io/v1",
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self._api_key = api_key
        self._webhook_secret = webhook_secret
        self._product_id_by_sku = dict(product_id_by_sku or {})
        self._api_base = api_base.rstrip("/")
        self._http = http_client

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
    ) -> CheckoutSession:
        product_id = self._product_id_by_sku.get(sku) or sku
        body = {
            "product_id": product_id,
            "request_id": str(order_id),
            "success_url": success_url,
            "customer": {"email": customer_email},
            "metadata": {
                **metadata,
                "internal_order_id": str(order_id),
                "sku": sku,
                "expected_amount_cents": str(amount_cents),
                "currency": currency,
                "cancel_url": cancel_url,
            },
        }
        headers = {"x-api-key": self._api_key, "Content-Type": "application/json"}
        if self._http is not None:
            resp = await self._http.post(f"{self._api_base}/checkouts", json=body, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(f"{self._api_base}/checkouts", json=body, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        return CheckoutSession(
            provider=self.provider_name,
            provider_session_id=str(data["id"]),
            checkout_url=str(data["checkout_url"]),
        )

    def sign_payload(self, raw_body: bytes) -> str:
        """Compute Creem HMAC-SHA256 hex digest (also used in tests)."""
        return hmac.new(self._webhook_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()

    def verify_and_parse_webhook(self, raw_body: bytes, headers: dict[str, str]) -> ParsedWebhookEvent:
        if not self._webhook_secret:
            raise WebhookSignatureError("Creem webhook secret is not configured")
        lower_headers = {k.lower(): v for k, v in headers.items()}
        sig = (lower_headers.get("creem-signature") or "").strip()
        if not sig:
            raise WebhookSignatureError("Missing creem-signature header")
        expected = self.sign_payload(raw_body)
        if not hmac.compare_digest(sig.lower(), expected.lower()):
            raise WebhookSignatureError("Invalid Creem webhook signature")

        try:
            payload: dict[str, Any] = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise WebhookSignatureError(f"Malformed webhook JSON: {exc}", status_code=400) from exc

        ev_name = str(payload.get("eventType") or payload.get("event_type") or "").strip().lower()
        obj = payload.get("object") or payload.get("data") or {}
        order_obj = obj.get("order") if isinstance(obj.get("order"), dict) else obj
        meta = obj.get("metadata") if isinstance(obj.get("metadata"), dict) else {}

        provider_order_id = str(order_obj.get("id") or obj.get("id") or "").strip()
        if not provider_order_id:
            raise WebhookSignatureError("Missing provider order id in webhook", status_code=400)

        internal_raw = meta.get("internal_order_id") or obj.get("request_id")
        internal_oid: Optional[uuid.UUID] = None
        if internal_raw:
            try:
                internal_oid = uuid.UUID(str(internal_raw))
            except ValueError:
                internal_oid = None

        if ev_name in ("checkout.completed", "order.paid", "payment.succeeded"):
            mapped = "paid"
        elif ev_name in ("refund.created", "order.refunded", "chargeback.created", "dispute.created"):
            mapped = "refunded"
        elif ev_name in ("payment.failed", "checkout.expired"):
            mapped = "failed"
        else:
            mapped = "ignored"

        amount_cents = int(order_obj.get("amount") or obj.get("amount") or 0)
        currency = str(order_obj.get("currency") or obj.get("currency") or "USD").upper()
        return ParsedWebhookEvent(
            provider=self.provider_name,
            provider_order_id=provider_order_id,
            internal_order_id=internal_oid,
            event_type=mapped,  # type: ignore[arg-type]
            amount_cents=amount_cents,
            currency=currency,
            raw_payload=payload,
        )
