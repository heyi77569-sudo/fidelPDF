"""Atomic PostgreSQL CreditLedgerService (row-locked, idempotent, zero overselling)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fidelpdf.platform.protocols import InsufficientCreditsError, PlatformError


def canonical_pages_key(page_indices: Sequence[int]) -> str:
    """Stable canonical representation of selected 0-based page indices for idempotency keys."""
    uniq = sorted({int(p) for p in page_indices})
    if not uniq:
        raise ValueError("selected page_indices cannot be empty")
    return ",".join(str(p) for p in uniq)


@dataclass(frozen=True)
class UnlockResult:
    charged_credits: int
    balance_after: int
    unlocked_page_indices: tuple[int, ...]
    already_unlocked: bool
    task_id: Optional[int]


@dataclass(frozen=True)
class LedgerGrantResult:
    granted_credits: int
    balance_after: int
    already_processed: bool


class CreditLedgerService:
    """All credit balance mutations go through here; every delta writes immutable credit_ledger."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def grant_purchase_credits(
        self,
        *,
        order_id: uuid.UUID,
        provider_order_id: str,
        webhook_payload: Optional[dict[str, Any]] = None,
    ) -> LedgerGrantResult:
        """Idempotently mark payment_orders='paid' and credit users.credits_balance atomically."""
        idem_key = f"order:{provider_order_id}"
        async with self._sf() as sess:
            async with sess.begin():
                ord_row = (
                    await sess.execute(
                        text(
                            """
                            SELECT id, user_id, credits_granted, status
                            FROM payment_orders
                            WHERE id = :oid
                            FOR UPDATE
                            """
                        ),
                        {"oid": order_id},
                    )
                ).mappings().first()
                if ord_row is None:
                    raise PlatformError(f"Payment order not found: {order_id}", status_code=404)

                user_id: uuid.UUID = ord_row["user_id"]
                credits_granted = int(ord_row["credits_granted"])

                # Idempotency short-circuit on duplicate webhook replay
                if ord_row["status"] == "paid":
                    bal = int(
                        (
                            await sess.execute(
                                text("SELECT credits_balance FROM users WHERE id = :uid"),
                                {"uid": user_id},
                            )
                        ).scalar_one()
                    )
                    return LedgerGrantResult(
                        granted_credits=0, balance_after=bal, already_processed=True
                    )

                existing = (
                    await sess.execute(
                        text("SELECT balance_after FROM credit_ledger WHERE idempotency_key = :ik"),
                        {"ik": idem_key},
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    return LedgerGrantResult(
                        granted_credits=0, balance_after=int(existing), already_processed=True
                    )

                new_balance = int(
                    (
                        await sess.execute(
                            text(
                                """
                                UPDATE users
                                SET credits_balance = credits_balance + :delta, updated_at = now()
                                WHERE id = :uid
                                RETURNING credits_balance
                                """
                            ),
                            {"delta": credits_granted, "uid": user_id},
                        )
                    ).scalar_one()
                )
                await sess.execute(
                    text(
                        """
                        INSERT INTO credit_ledger
                            (user_id, delta, balance_after, tx_type, idempotency_key, ref_order_id, reason)
                        VALUES (:uid, :delta, :bal, 'purchase', :ik, :oid, 'Creem purchase')
                        """
                    ),
                    {
                        "uid": user_id,
                        "delta": credits_granted,
                        "bal": new_balance,
                        "ik": idem_key,
                        "oid": order_id,
                    },
                )
                await sess.execute(
                    text(
                        """
                        UPDATE payment_orders
                        SET status = 'paid',
                            provider_order_id = COALESCE(provider_order_id, :poid),
                            webhook_payload = COALESCE(CAST(:pl AS jsonb), webhook_payload),
                            paid_at = now()
                        WHERE id = :oid
                        """
                    ),
                    {
                        "oid": order_id,
                        "poid": provider_order_id,
                        "pl": json.dumps(webhook_payload) if webhook_payload is not None else None,
                    },
                )
            return LedgerGrantResult(
                granted_credits=credits_granted,
                balance_after=new_balance,
                already_processed=False,
            )

    async def unlock_job_pages(
        self,
        *,
        user_id: uuid.UUID,
        job_id: uuid.UUID,
        dst_lang: str,
        selected_pages: Sequence[int],
        enqueue_full_job: bool = True,
    ) -> UnlockResult:
        """Atomically lock user row + target job_pages, deduct only not-yet-unlocked pages, and enqueue."""
        pages = sorted({int(p) for p in selected_pages})
        if not pages:
            raise PlatformError("No pages selected for unlock", status_code=400)
        idem_key = f"unlock:{job_id}:{dst_lang}:{canonical_pages_key(pages)}"

        async with self._sf() as sess:
            async with sess.begin():
                # 1) Lock user balance row first (consistent lock ordering prevents deadlocks)
                bal_row = (
                    await sess.execute(
                        text("SELECT credits_balance FROM users WHERE id = :uid FOR UPDATE"),
                        {"uid": user_id},
                    )
                ).scalar_one_or_none()
                if bal_row is None:
                    raise PlatformError(f"User not found: {user_id}", status_code=404)
                balance = int(bal_row)

                # 2) Lock selected pages not yet unlocked
                page_rows = (
                    await sess.execute(
                        text(
                            """
                            SELECT page_index, credit_cost
                            FROM job_pages
                            WHERE job_id = :jid AND page_index = ANY(:pages) AND unlocked = FALSE
                            ORDER BY page_index ASC
                            FOR UPDATE
                            """
                        ),
                        {"jid": job_id, "pages": pages},
                    )
                ).mappings().all()

                if not page_rows:
                    return UnlockResult(
                        charged_credits=0,
                        balance_after=balance,
                        unlocked_page_indices=(),
                        already_unlocked=True,
                        task_id=None,
                    )

                cost = sum(int(r["credit_cost"]) for r in page_rows)
                newly_unlocked = tuple(int(r["page_index"]) for r in page_rows)
                if balance < cost:
                    raise InsufficientCreditsError(
                        f"Need {cost} credits to unlock {len(newly_unlocked)} page(s), balance is {balance}"
                    )

                new_balance = balance - cost
                if cost > 0:
                    await sess.execute(
                        text("UPDATE users SET credits_balance = :bal, updated_at = now() WHERE id = :uid"),
                        {"bal": new_balance, "uid": user_id},
                    )
                    await sess.execute(
                        text(
                            """
                            INSERT INTO credit_ledger
                                (user_id, delta, balance_after, tx_type, idempotency_key, ref_job_id, reason)
                            VALUES (:uid, :delta, :bal, 'unlock_deduct', :ik, :jid, :reason)
                            """
                        ),
                        {
                            "uid": user_id,
                            "delta": -cost,
                            "bal": new_balance,
                            "ik": idem_key,
                            "jid": job_id,
                            "reason": f"Unlock pages {canonical_pages_key(newly_unlocked)} ({dst_lang})",
                        },
                    )

                await sess.execute(
                    text(
                        """
                        UPDATE job_pages
                        SET unlocked = TRUE, updated_at = now()
                        WHERE job_id = :jid AND page_index = ANY(:pages)
                        """
                    ),
                    {"jid": job_id, "pages": list(newly_unlocked)},
                )
                await sess.execute(
                    text(
                        """
                        UPDATE jobs
                        SET unlocked_at = COALESCE(unlocked_at, now()),
                            charged_credits = charged_credits + :cost,
                            status = CASE WHEN :enq THEN 'translating' ELSE status END,
                            updated_at = now()
                        WHERE id = :jid
                        """
                    ),
                    {"jid": job_id, "cost": cost, "enq": enqueue_full_job},
                )

                task_id: Optional[int] = None
                if enqueue_full_job:
                    task_res = await sess.execute(
                        text(
                            """
                            INSERT INTO task_queue (queue_name, required_capability, job_id, task_type, priority, payload)
                            VALUES ('full_job', 'cpu_heavy', :jid, 'translate_full', 10, CAST(:pl AS jsonb))
                            ON CONFLICT (job_id, task_type) WHERE status IN ('queued','running') DO NOTHING
                            RETURNING id
                            """
                        ),
                        {"jid": job_id, "pl": json.dumps({"dst_lang": dst_lang, "pages": list(newly_unlocked)})},
                    )
                    tid = task_res.scalar_one_or_none()
                    task_id = int(tid) if tid is not None else None

            return UnlockResult(
                charged_credits=cost,
                balance_after=new_balance,
                unlocked_page_indices=newly_unlocked,
                already_unlocked=False,
                task_id=task_id,
            )

    async def refund_failed_pages(
        self,
        *,
        user_id: uuid.UUID,
        job_id: uuid.UUID,
        failed_page_indices: Optional[Sequence[int]] = None,
    ) -> LedgerGrantResult:
        """Idempotently refund credits for unlocked pages that ended in status='failed'."""
        async with self._sf() as sess:
            async with sess.begin():
                bal = int(
                    (
                        await sess.execute(
                            text("SELECT credits_balance FROM users WHERE id = :uid FOR UPDATE"),
                            {"uid": user_id},
                        )
                    ).scalar_one()
                )
                if failed_page_indices is not None:
                    rows = (
                        await sess.execute(
                            text(
                                """
                                SELECT page_index, credit_cost FROM job_pages
                                WHERE job_id = :jid AND unlocked = TRUE AND page_index = ANY(:pages)
                                """
                            ),
                            {"jid": job_id, "pages": sorted({int(p) for p in failed_page_indices})},
                        )
                    ).mappings().all()
                else:
                    rows = (
                        await sess.execute(
                            text(
                                """
                                SELECT page_index, credit_cost FROM job_pages
                                WHERE job_id = :jid AND unlocked = TRUE AND status = 'failed'
                                """
                            ),
                            {"jid": job_id},
                        )
                    ).mappings().all()

                refund_pages = sorted(int(r["page_index"]) for r in rows if int(r["credit_cost"]) > 0)
                refund_amount = sum(int(r["credit_cost"]) for r in rows)
                if refund_amount <= 0 or not refund_pages:
                    return LedgerGrantResult(granted_credits=0, balance_after=bal, already_processed=True)

                idem_key = f"refund_failed:{job_id}:{canonical_pages_key(refund_pages)}"
                existing = (
                    await sess.execute(
                        text("SELECT balance_after FROM credit_ledger WHERE idempotency_key = :ik"),
                        {"ik": idem_key},
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    return LedgerGrantResult(granted_credits=0, balance_after=int(existing), already_processed=True)

                new_bal = bal + refund_amount
                await sess.execute(
                    text("UPDATE users SET credits_balance = :bal, updated_at = now() WHERE id = :uid"),
                    {"bal": new_bal, "uid": user_id},
                )
                await sess.execute(
                    text(
                        """
                        INSERT INTO credit_ledger
                            (user_id, delta, balance_after, tx_type, idempotency_key, ref_job_id, reason)
                        VALUES (:uid, :delta, :bal, 'refund_failed_pages', :ik, :jid, :reason)
                        """
                    ),
                    {
                        "uid": user_id,
                        "delta": refund_amount,
                        "bal": new_bal,
                        "ik": idem_key,
                        "jid": job_id,
                        "reason": f"Auto refund failed pages {canonical_pages_key(refund_pages)}",
                    },
                )
            return LedgerGrantResult(granted_credits=refund_amount, balance_after=new_bal, already_processed=False)

    async def admin_adjust_credits(
        self,
        *,
        actor_admin_id: uuid.UUID,
        target_user_id: uuid.UUID,
        delta: int,
        reason: str,
        idempotency_key: str,
    ) -> LedgerGrantResult:
        """Manual admin credit grant/deduction with mandatory reason + immutable audit_logs."""
        clean_reason = reason.strip()
        if not clean_reason:
            raise PlatformError("Admin credit adjustment requires a non-empty reason", status_code=400)
        if delta == 0:
            raise PlatformError("Credit adjustment delta cannot be 0", status_code=400)

        async with self._sf() as sess:
            async with sess.begin():
                bal = int(
                    (
                        await sess.execute(
                            text("SELECT credits_balance FROM users WHERE id = :uid FOR UPDATE"),
                            {"uid": target_user_id},
                        )
                    ).scalar_one()
                )
                existing = (
                    await sess.execute(
                        text("SELECT balance_after FROM credit_ledger WHERE idempotency_key = :ik"),
                        {"ik": idempotency_key},
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    return LedgerGrantResult(granted_credits=0, balance_after=int(existing), already_processed=True)

                new_bal = bal + int(delta)
                if new_bal < 0:
                    raise InsufficientCreditsError(f"Adjustment would result in negative balance ({new_bal})")

                await sess.execute(
                    text("UPDATE users SET credits_balance = :bal, updated_at = now() WHERE id = :uid"),
                    {"bal": new_bal, "uid": target_user_id},
                )
                await sess.execute(
                    text(
                        """
                        INSERT INTO credit_ledger
                            (user_id, delta, balance_after, tx_type, idempotency_key, reason)
                        VALUES (:uid, :delta, :bal, 'admin_adjust', :ik, :reason)
                        """
                    ),
                    {
                        "uid": target_user_id,
                        "delta": int(delta),
                        "bal": new_bal,
                        "ik": idempotency_key,
                        "reason": clean_reason,
                    },
                )
                await sess.execute(
                    text(
                        """
                        INSERT INTO audit_logs (actor_user_id, action, target_id, meta)
                        VALUES (:actor, 'admin.credit_adjust', :target, CAST(:meta AS jsonb))
                        """
                    ),
                    {
                        "actor": actor_admin_id,
                        "target": str(target_user_id),
                        "meta": json.dumps({"delta": int(delta), "balance_after": new_bal, "reason": clean_reason}),
                    },
                )
            return LedgerGrantResult(granted_credits=int(delta), balance_after=new_bal, already_processed=False)


    async def process_order_refund(
        self,
        *,
        order_id: Optional[uuid.UUID],
        provider_order_id: str,
        reason: str = "Creem refund/chargeback webhook",
    ) -> LedgerGrantResult:
        """Idempotently mark payment_orders='refunded' and claw back unspent credits (clamped at 0)."""
        idem_key = f"refund_order:{provider_order_id}"
        async with self._sf() as sess:
            async with sess.begin():
                if order_id is not None:
                    ord_row = (
                        await sess.execute(
                            text(
                                "SELECT id, user_id, credits_granted, status FROM payment_orders WHERE id = :oid FOR UPDATE"
                            ),
                            {"oid": order_id},
                        )
                    ).mappings().first()
                else:
                    ord_row = (
                        await sess.execute(
                            text(
                                "SELECT id, user_id, credits_granted, status FROM payment_orders WHERE provider_order_id = :poid FOR UPDATE"
                            ),
                            {"poid": provider_order_id},
                        )
                    ).mappings().first()
                if ord_row is None:
                    raise PlatformError(f"Payment order not found for refund: {provider_order_id}", status_code=404)

                oid: uuid.UUID = ord_row["id"]
                user_id: uuid.UUID = ord_row["user_id"]
                credits_granted = int(ord_row["credits_granted"])
                bal = int(
                    (
                        await sess.execute(
                            text("SELECT credits_balance FROM users WHERE id = :uid FOR UPDATE"),
                            {"uid": user_id},
                        )
                    ).scalar_one()
                )
                if ord_row["status"] == "refunded":
                    return LedgerGrantResult(granted_credits=0, balance_after=bal, already_processed=True)

                existing = (
                    await sess.execute(
                        text("SELECT balance_after FROM credit_ledger WHERE idempotency_key = :ik"),
                        {"ik": idem_key},
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    return LedgerGrantResult(granted_credits=0, balance_after=int(existing), already_processed=True)

                clawback = min(bal, max(0, credits_granted)) if ord_row["status"] == "paid" else 0
                new_bal = bal - clawback
                if clawback > 0:
                    await sess.execute(
                        text("UPDATE users SET credits_balance = :bal, updated_at = now() WHERE id = :uid"),
                        {"bal": new_bal, "uid": user_id},
                    )
                    await sess.execute(
                        text(
                            """
                            INSERT INTO credit_ledger
                                (user_id, delta, balance_after, tx_type, idempotency_key, ref_order_id, reason)
                            VALUES (:uid, :delta, :bal, 'refund_order', :ik, :oid, :reason)
                            """
                        ),
                        {
                            "uid": user_id,
                            "delta": -clawback,
                            "bal": new_bal,
                            "ik": idem_key,
                            "oid": oid,
                            "reason": reason[:250],
                        },
                    )
                else:
                    await sess.execute(
                        text(
                            """
                            INSERT INTO audit_logs (actor_user_id, action, target_id, meta)
                            VALUES (:uid, 'billing.refund_zero_clawback', :target, CAST(:meta AS jsonb))
                            """
                        ),
                        {
                            "uid": user_id,
                            "target": str(oid),
                            "meta": json.dumps(
                                {
                                    "provider_order_id": provider_order_id,
                                    "prior_status": str(ord_row["status"]),
                                    "balance": bal,
                                    "reason": reason[:250],
                                }
                            ),
                        },
                    )
                await sess.execute(
                    text("UPDATE payment_orders SET status = 'refunded' WHERE id = :oid"),
                    {"oid": oid},
                )
            return LedgerGrantResult(granted_credits=-clawback, balance_after=new_bal, already_processed=False)
