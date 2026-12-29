"""Billing, Creem Checkout, 30s Order Polling, and HMAC-Verified Payment Webhook routes."""

from __future__ import annotations

import uuid
from dataclasses import asdict
from typing import Any, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import text

from fidelpdf.platform.api.deps import get_container, require_user
from fidelpdf.platform.ids import new_uuid7
from fidelpdf.platform.pricing import CREDIT_PACK_SKUS, get_sku, recommend_sku_for_deficit
from fidelpdf.platform.protocols import AuthTokenClaims, PlatformError

router = APIRouter(tags=["billing"])


class CheckoutRequest(BaseModel):
    sku: str
    ref_job_id: Optional[str] = None
    source_slug: Optional[str] = None
    page_range: Optional[str] = None


@router.get("/api/v1/billing/packs")
async def list_credit_packs(required_credits: int = 0, balance: int = 0) -> dict[str, Any]:
    recommended = recommend_sku_for_deficit(required_credits, balance) if required_credits > 0 else None
    return {
        "packs": [asdict(p) for p in CREDIT_PACK_SKUS],
        "recommended_sku": recommended.sku if recommended else "pack_pro_80",
    }


@router.get("/api/v1/billing/summary")
async def billing_summary(
    request: Request, claims: AuthTokenClaims = Depends(require_user)
) -> dict[str, Any]:
    container = get_container(request)
    async with container.db.session() as sess:
        bal = int(
            (
                await sess.execute(
                    text("SELECT credits_balance FROM users WHERE id = :uid"),
                    {"uid": claims.user_id},
                )
            ).scalar_one_or_none()
            or 0
        )
        ledger_rows = (
            await sess.execute(
                text(
                    """
                    SELECT id, delta, balance_after, tx_type, ref_job_id, reason, created_at
                    FROM credit_ledger
                    WHERE user_id = :uid
                    ORDER BY created_at DESC LIMIT 30
                    """
                ),
                {"uid": claims.user_id},
            )
        ).mappings().all()
        order_rows = (
            await sess.execute(
                text(
                    """
                    SELECT id, sku, amount_cents, currency, credits_granted, status, paid_at, created_at
                    FROM payment_orders
                    WHERE user_id = :uid
                    ORDER BY created_at DESC LIMIT 20
                    """
                ),
                {"uid": claims.user_id},
            )
        ).mappings().all()
    return {
        "credits_balance": bal,
        "packs": [asdict(p) for p in CREDIT_PACK_SKUS],
        "ledger": [dict(r) for r in ledger_rows],
        "orders": [dict(r) for r in order_rows],
    }


@router.post("/api/v1/billing/checkout")
async def create_checkout(
    body: CheckoutRequest, request: Request, claims: AuthTokenClaims = Depends(require_user)
) -> dict[str, Any]:
    container = get_container(request)
    try:
        pack = get_sku(body.sku)
    except ValueError as exc:
        raise PlatformError(str(exc), status_code=400) from exc

    ref_jid: Optional[uuid.UUID] = None
    if body.ref_job_id:
        try:
            ref_jid = uuid.UUID(body.ref_job_id)
        except ValueError as exc:
            raise PlatformError("Invalid ref_job_id", status_code=400) from exc

    order_id = new_uuid7()
    async with container.db.session() as sess:
        async with sess.begin():
            await sess.execute(
                text(
                    """
                    INSERT INTO payment_orders
                        (id, user_id, provider, sku, amount_cents, currency, credits_granted, source_slug, ref_job_id)
                    VALUES (:id, :uid, :prov, :sku, :amt, :cur, :cr, :slug, :jid)
                    """
                ),
                {
                    "id": order_id,
                    "uid": claims.user_id,
                    "prov": container.payment.provider_name,
                    "sku": pack.sku,
                    "amt": pack.amount_cents,
                    "cur": pack.currency,
                    "cr": pack.credits,
                    "slug": body.source_slug,
                    "jid": ref_jid,
                },
            )

    origin = container.settings.app_origin.rstrip("/")
    query = f"?checkout=success&order_id={order_id}"
    if ref_jid:
        query += f"&job={ref_jid}"
    if body.page_range:
        query += f"&pages={body.page_range}"

    session = await container.payment.create_checkout(
        order_id=order_id,
        sku=pack.sku,
        amount_cents=pack.amount_cents,
        currency=pack.currency,
        customer_email=claims.email,
        success_url=f"{origin}/app{query}",
        cancel_url=f"{origin}/pricing?checkout=cancelled",
        metadata={"source_slug": body.source_slug or "", "page_range": body.page_range or ""},
    )
    return {
        "order_id": str(order_id),
        "provider": session.provider,
        "checkout_url": session.checkout_url,
    }


@router.get("/api/v1/billing/orders/{order_id}")
async def get_order_status(
    order_id: str, request: Request, claims: AuthTokenClaims = Depends(require_user)
) -> dict[str, Any]:
    """Polled by frontend for up to 30s after returning from Creem checkout."""
    try:
        oid = uuid.UUID(order_id)
    except ValueError as exc:
        raise PlatformError("Invalid order_id", status_code=400) from exc
    container = get_container(request)
    async with container.db.session() as sess:
        row = (
            await sess.execute(
                text(
                    """
                    SELECT o.id, o.status, o.credits_granted, o.ref_job_id, o.paid_at, u.credits_balance
                    FROM payment_orders o JOIN users u ON u.id = o.user_id
                    WHERE o.id = :oid AND o.user_id = :uid
                    """
                ),
                {"oid": oid, "uid": claims.user_id},
            )
        ).mappings().first()
    if row is None:
        raise PlatformError("Order not found", status_code=404)
    return {
        "order_id": str(row["id"]),
        "status": str(row["status"]),
        "credits_granted": int(row["credits_granted"]),
        "credits_balance": int(row["credits_balance"]),
        "ref_job_id": str(row["ref_job_id"]) if row["ref_job_id"] else None,
        "paid_at": row["paid_at"].isoformat() if row["paid_at"] else None,
    }


@router.post("/api/v1/webhooks/payment")
async def payment_webhook(request: Request) -> dict[str, Any]:
    container = get_container(request)
    raw_body = await request.body()
    event = container.payment.verify_and_parse_webhook(raw_body, dict(request.headers))
    if event.event_type == "refunded":
        res = await container.ledger.process_order_refund(
            order_id=event.internal_order_id,
            provider_order_id=event.provider_order_id,
            reason=f"Creem refund webhook ({event.provider_order_id})",
        )
        return {
            "ok": True,
            "refunded": True,
            "already_processed": res.already_processed,
            "delta_credits": res.granted_credits,
            "balance_after": res.balance_after,
        }
    if event.event_type != "paid" or event.internal_order_id is None:
        return {"ok": True, "ignored": True, "event_type": event.event_type}

    res = await container.ledger.grant_purchase_credits(
        order_id=event.internal_order_id,
        provider_order_id=event.provider_order_id,
        webhook_payload=event.raw_payload,
    )
    return {
        "ok": True,
        "already_processed": res.already_processed,
        "granted_credits": res.granted_credits,
        "balance_after": res.balance_after,
    }
