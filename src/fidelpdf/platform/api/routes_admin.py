"""5-Tab Admin Console APIs (double-enforced admin guard + immutable audit_logs)."""

from __future__ import annotations

import json
import uuid
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import text

from fidelpdf.platform.api.deps import get_container, require_admin
from fidelpdf.platform.protocols import AuthTokenClaims, PlatformError

router = APIRouter(tags=["admin"])


class AdminCreditAdjustRequest(BaseModel):
    delta: int
    reason: str
    idempotency_key: str


class AdminRevokeRequest(BaseModel):
    reason: str


class AdminFulfillRequest(BaseModel):
    provider_order_id: str
    reason: str = "Manual admin fulfillment"


class SeoScenarioUpsertRequest(BaseModel):
    payload: dict[str, Any]


def _validate_seo_payload(payload: dict[str, Any]) -> None:
    """Reject empty titles or missing locales before publishing live SEO HTML."""
    copy_map = payload.get("copy")
    if not isinstance(copy_map, dict):
        raise PlatformError("SEO payload must contain 'copy' dict for locales", status_code=400)
    for loc in ("en", "zh", "ja", "de"):
        loc_copy = copy_map.get(loc)
        if not isinstance(loc_copy, dict) or not str(loc_copy.get("metaTitle") or "").strip():
            raise PlatformError(f"SEO payload missing non-empty copy.{loc}.metaTitle", status_code=400)
        if not str(loc_copy.get("h1") or loc_copy.get("headline") or "").strip():
            raise PlatformError(f"SEO payload missing non-empty copy.{loc}.h1", status_code=400)


@router.get("/api/v1/admin/funnel")
async def admin_funnel(
    request: Request,
    days: int = 7,
    _admin: AuthTokenClaims = Depends(require_admin),
) -> dict[str, Any]:
    container = get_container(request)
    win = max(1, min(365, int(days)))
    async with container.db.session() as sess:
        by_slug = (
            await sess.execute(
                text(
                    """
                    SELECT COALESCE(j.source_slug, '(direct)') AS source_slug,
                           COUNT(j.id) AS uploads,
                           COUNT(j.unlocked_at) AS unlocked_jobs,
                           COALESCE(SUM(j.charged_credits), 0) AS credits_spent
                    FROM jobs j
                    WHERE j.created_at >= now() - (:win * INTERVAL '1 day')
                    GROUP BY 1
                    ORDER BY uploads DESC
                    """
                ),
                {"win": win},
            )
        ).mappings().all()
        rev = (
            await sess.execute(
                text(
                    """
                    SELECT COUNT(*) AS paid_orders, COALESCE(SUM(amount_cents), 0) AS revenue_cents
                    FROM payment_orders
                    WHERE status = 'paid' AND paid_at >= now() - (:win * INTERVAL '1 day')
                    """
                ),
                {"win": win},
            )
        ).mappings().first()
    return {
        "days": win,
        "paid_orders": int(rev["paid_orders"]) if rev else 0,
        "revenue_cents": int(rev["revenue_cents"]) if rev else 0,
        "by_source_slug": [dict(r) for r in by_slug],
    }


@router.get("/api/v1/admin/orders")
async def admin_list_orders(
    request: Request,
    status: Optional[str] = None,
    _admin: AuthTokenClaims = Depends(require_admin),
) -> dict[str, Any]:
    container = get_container(request)
    where_clause = "WHERE o.status = :st" if status else ""
    params: dict[str, Any] = {"st": status} if status else {}
    async with container.db.session() as sess:
        rows = (
            await sess.execute(
                text(
                    f"""
                    SELECT o.id, o.user_id, u.email, o.provider, o.provider_order_id, o.sku,
                           o.amount_cents, o.currency, o.credits_granted, o.status, o.paid_at, o.created_at
                    FROM payment_orders o JOIN users u ON u.id = o.user_id
                    {where_clause}
                    ORDER BY o.created_at DESC LIMIT 100
                    """
                ),
                params,
            )
        ).mappings().all()
    return {"orders": [dict(r) for r in rows]}


@router.post("/api/v1/admin/orders/{order_id}/fulfill")
async def admin_manual_fulfill(
    order_id: str,
    body: AdminFulfillRequest,
    request: Request,
    admin: AuthTokenClaims = Depends(require_admin),
) -> dict[str, Any]:
    oid = uuid.UUID(order_id)
    container = get_container(request)
    res = await container.ledger.grant_purchase_credits(
        order_id=oid,
        provider_order_id=body.provider_order_id,
        webhook_payload={"manual_admin_fulfill": True, "reason": body.reason},
    )
    async with container.db.session() as sess:
        async with sess.begin():
            await sess.execute(
                text(
                    """
                    INSERT INTO audit_logs (actor_user_id, action, target_id, meta)
                    VALUES (:a, 'admin.order_manual_fulfill', :t, CAST(:m AS jsonb))
                    """
                ),
                {"a": admin.user_id, "t": str(oid), "m": json.dumps({"reason": body.reason, "granted": res.granted_credits})},
            )
    return {"ok": True, "granted_credits": res.granted_credits, "balance_after": res.balance_after}


@router.post("/api/v1/admin/users/{user_id}/credits")
async def admin_adjust_user_credits(
    user_id: str,
    body: AdminCreditAdjustRequest,
    request: Request,
    admin: AuthTokenClaims = Depends(require_admin),
) -> dict[str, Any]:
    res = await get_container(request).ledger.admin_adjust_credits(
        actor_admin_id=admin.user_id,
        target_user_id=uuid.UUID(user_id),
        delta=body.delta,
        reason=body.reason,
        idempotency_key=body.idempotency_key,
    )
    return {"ok": True, "delta": res.granted_credits, "balance_after": res.balance_after, "already_processed": res.already_processed}


@router.post("/api/v1/admin/users/{user_id}/revoke")
async def admin_revoke_user(
    user_id: str,
    body: AdminRevokeRequest,
    request: Request,
    admin: AuthTokenClaims = Depends(require_admin),
) -> dict[str, Any]:
    new_ver = await get_container(request).auth_service.revoke_user_sessions(
        actor_admin_id=admin.user_id, target_user_id=uuid.UUID(user_id), reason=body.reason
    )
    return {"ok": True, "new_token_version": new_ver}


@router.get("/api/v1/admin/workers")
async def admin_workers(request: Request, _admin: AuthTokenClaims = Depends(require_admin)) -> dict[str, Any]:
    container = get_container(request)
    async with container.db.session() as sess:
        workers = (
            await sess.execute(text("SELECT * FROM worker_heartbeats ORDER BY last_seen_at DESC"))
        ).mappings().all()
        depths = (
            await sess.execute(
                text(
                    """
                    SELECT queue_name, status, COUNT(*) AS cnt
                    FROM task_queue WHERE status IN ('queued','running','dead')
                    GROUP BY queue_name, status
                    """
                )
            )
        ).mappings().all()
    return {"workers": [dict(w) for w in workers], "queue_depths": [dict(d) for d in depths]}


@router.post("/api/v1/admin/jobs/{job_id}/requeue")
async def admin_requeue_job(
    job_id: str, request: Request, admin: AuthTokenClaims = Depends(require_admin)
) -> dict[str, Any]:
    jid = uuid.UUID(job_id)
    container = get_container(request)
    async with container.db.session() as sess:
        async with sess.begin():
            res = await sess.execute(
                text(
                    """
                    UPDATE task_queue
                    SET status = 'queued', attempts = 0, locked_by = NULL, locked_until = NULL,
                        run_after = now(), last_error = NULL, updated_at = now()
                    WHERE job_id = :jid AND status IN ('dead','failed')
                    RETURNING id
                    """
                ),
                {"jid": jid},
            )
            ids = [int(r[0]) for r in res.all()]
            await sess.execute(
                text(
                    """
                    INSERT INTO audit_logs (actor_user_id, action, target_id, meta)
                    VALUES (:a, 'admin.job_requeue', :t, CAST(:m AS jsonb))
                    """
                ),
                {"a": admin.user_id, "t": str(jid), "m": json.dumps({"requeued_task_ids": ids})},
            )
    return {"ok": True, "requeued_task_ids": ids}


@router.put("/api/v1/admin/seo/{slug}")
async def admin_save_seo_draft(
    slug: str,
    body: SeoScenarioUpsertRequest,
    request: Request,
    admin: AuthTokenClaims = Depends(require_admin),
) -> dict[str, Any]:
    clean_slug = slug.strip().lower()
    if not clean_slug or "/" in clean_slug:
        raise PlatformError("Invalid SEO slug", status_code=400)
    container = get_container(request)
    async with container.db.session() as sess:
        async with sess.begin():
            ver = int(
                (
                    await sess.execute(
                        text(
                            """
                            INSERT INTO seo_scenarios (slug, status, payload, updated_by, updated_at)
                            VALUES (:s, 'draft', CAST(:pl AS jsonb), :u, now())
                            ON CONFLICT (slug) DO UPDATE SET
                                payload = EXCLUDED.payload,
                                version = seo_scenarios.version + 1,
                                updated_by = EXCLUDED.updated_by,
                                updated_at = now()
                            RETURNING version
                            """
                        ),
                        {"s": clean_slug, "pl": json.dumps(body.payload, ensure_ascii=False), "u": admin.user_id},
                    )
                ).scalar_one()
            )
    return {"ok": True, "slug": clean_slug, "status": "draft", "version": ver}


@router.post("/api/v1/admin/seo/{slug}/publish")
async def admin_publish_seo_scenario(
    slug: str,
    request: Request,
    admin: AuthTokenClaims = Depends(require_admin),
) -> dict[str, Any]:
    """Option B publish: validate schema -> mark published -> write audit -> trigger Next.js ISR."""
    clean_slug = slug.strip().lower()
    container = get_container(request)
    async with container.db.session() as sess:
        async with sess.begin():
            row = (
                await sess.execute(
                    text("SELECT payload, version FROM seo_scenarios WHERE slug = :s FOR UPDATE"),
                    {"s": clean_slug},
                )
            ).mappings().first()
            if row is None:
                raise PlatformError(f"SEO draft not found: {clean_slug}", status_code=404)
            _validate_seo_payload(dict(row["payload"]))
            await sess.execute(
                text("UPDATE seo_scenarios SET status = 'published', published_at = now(), updated_at = now() WHERE slug = :s"),
                {"s": clean_slug},
            )
            await sess.execute(
                text(
                    """
                    INSERT INTO audit_logs (actor_user_id, action, target_id, meta)
                    VALUES (:a, 'admin.seo_publish', :t, CAST(:m AS jsonb))
                    """
                ),
                {"a": admin.user_id, "t": clean_slug, "m": json.dumps({"version": int(row["version"])})},
            )

    revalidate_ok = False
    ops_secret = container.settings.ops_secret
    revalidate_fn = getattr(request.app.state, "revalidate_fn", None)
    if revalidate_fn is not None:
        revalidate_ok = bool(await revalidate_fn(clean_slug))
    elif ops_secret:
        web_base = container.settings.app_origin.rstrip("/")
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(
                f"{web_base}/api/ops/revalidate",
                json={"slug": clean_slug},
                headers={"Authorization": f"Bearer {ops_secret}"},
            )
            revalidate_ok = r.status_code == 200
    return {"ok": True, "slug": clean_slug, "status": "published", "revalidated": revalidate_ok}


@router.get("/api/v1/public/seo/scenarios")
async def public_published_seo_scenarios(request: Request) -> dict[str, Any]:
    """Read by Next.js Server Component contentStore.ts (100% SSR/ISR, never client-fetched)."""
    container = get_container(request)
    async with container.db.session() as sess:
        rows = (
            await sess.execute(
                text("SELECT slug, payload, version, published_at FROM seo_scenarios WHERE status = 'published' ORDER BY slug")
            )
        ).mappings().all()
    return {"scenarios": [dict(r) for r in rows]}


@router.get("/api/v1/admin/audit-logs")
async def admin_audit_logs(
    request: Request,
    action: Optional[str] = None,
    target_id: Optional[str] = None,
    _admin: AuthTokenClaims = Depends(require_admin),
) -> dict[str, Any]:
    container = get_container(request)
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if action:
        clauses.append("action = :act")
        params["act"] = action
    if target_id:
        clauses.append("target_id = :tid")
        params["tid"] = target_id
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    async with container.db.session() as sess:
        rows = (
            await sess.execute(
                text(
                    f"""
                    SELECT id, actor_user_id, action, target_id, meta, created_at
                    FROM audit_logs
                    {where_sql}
                    ORDER BY created_at DESC LIMIT 100
                    """
                ),
                params,
            )
        ).mappings().all()
    return {"logs": [dict(r) for r in rows]}
