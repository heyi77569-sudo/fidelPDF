"""Authentication & Guest-to-User Claim service (Google OAuth + 6-digit Email OTP + JWT)."""

from __future__ import annotations

import json
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any, Literal, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fidelpdf.platform.adapters.auth import JwtAuthProvider
from fidelpdf.platform.ids import new_uuid7
from fidelpdf.platform.protocols import AuthError, AuthTokenClaims, Notifier, PlatformError, RateLimitExceededError


@dataclass(frozen=True)
class AuthenticatedSession:
    user_id: uuid.UUID
    email: str
    role: Literal["user", "admin"]
    token_version: int
    credits_balance: int
    access_token: str
    refresh_token: str
    claimed_guest_jobs: int = 0


class AuthService:
    """Manages 6-digit OTP verification, Google OAuth user upsert, Guest Claim, and JWT rotation."""

    OTP_TTL_MINUTES = 10
    OTP_MAX_ATTEMPTS = 5

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        auth_provider: JwtAuthProvider,
        notifier: Notifier,
        admin_emails: tuple[str, ...] = (),
        refresh_ttl_days: int = 30,
        otp_cooldown_seconds: int = 60,
        otp_ip_hourly_limit: int = 10,
    ) -> None:
        self._sf = session_factory
        self._auth = auth_provider
        self._notifier = notifier
        self._admin_emails = frozenset(e.strip().lower() for e in admin_emails if e.strip())
        self._refresh_ttl_days = max(1, int(refresh_ttl_days))
        self._otp_cooldown_seconds = max(0, int(otp_cooldown_seconds))
        self._otp_ip_hourly_limit = max(1, int(otp_ip_hourly_limit))
        self._otp_ip_hits: dict[str, deque[float]] = defaultdict(deque)

    async def send_email_otp(self, email: str, *, client_ip_key: Optional[str] = None) -> None:
        clean_email = email.strip().lower()
        if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
            raise PlatformError("Invalid email address", status_code=400)
        if client_ip_key:
            now_m = time.monotonic()
            bucket = self._otp_ip_hits[client_ip_key]
            while bucket and (now_m - bucket[0]) > 3600.0:
                bucket.popleft()
            if len(bucket) >= self._otp_ip_hourly_limit:
                raise RateLimitExceededError(
                    "Too many verification code requests from this IP; retry later.",
                    code="ERR_OTP_IP_RATE_LIMIT",
                )
            bucket.append(now_m)

        code, code_hash = self._auth.generate_otp_code()
        async with self._sf() as sess:
            async with sess.begin():
                if self._otp_cooldown_seconds > 0:
                    recent = (
                        await sess.execute(
                            text(
                                """
                                SELECT 1 FROM email_otp_codes
                                WHERE email = :em AND created_at >= now() - (:cd * INTERVAL '1 second')
                                LIMIT 1
                                """
                            ),
                            {"em": clean_email, "cd": self._otp_cooldown_seconds},
                        )
                    ).scalar_one_or_none()
                    if recent is not None:
                        raise RateLimitExceededError(
                            f"Please wait {self._otp_cooldown_seconds}s before requesting another code.",
                            code="ERR_OTP_COOLDOWN",
                        )
                await sess.execute(
                    text(
                        """
                        INSERT INTO email_otp_codes (email, code_hash, expires_at)
                        VALUES (:em, :ch, now() + (:ttl * INTERVAL '1 minute'))
                        """
                    ),
                    {"em": clean_email, "ch": code_hash, "ttl": self.OTP_TTL_MINUTES},
                )
        await self._notifier.send_otp_email(to_email=clean_email, code=code, ttl_minutes=self.OTP_TTL_MINUTES)

    async def _upsert_user_and_issue_session(
        self,
        sess: AsyncSession,
        *,
        email: str,
        oauth_provider: str,
        oauth_sub: Optional[str],
        guest_id: Optional[uuid.UUID],
    ) -> AuthenticatedSession:
        clean_email = email.strip().lower()
        is_admin = clean_email in self._admin_emails
        default_role: Literal["user", "admin"] = "admin" if is_admin else "user"

        row = (
            await sess.execute(
                text(
                    """
                    SELECT id, email, role, token_version, credits_balance
                    FROM users WHERE email = :em FOR UPDATE
                    """
                ),
                {"em": clean_email},
            )
        ).mappings().first()

        if row is None:
            uid = new_uuid7()
            await sess.execute(
                text(
                    """
                    INSERT INTO users (id, email, oauth_provider, oauth_sub, role, credits_balance)
                    VALUES (:id, :em, :prov, :sub, :role, 0)
                    """
                ),
                {"id": uid, "em": clean_email, "prov": oauth_provider, "sub": oauth_sub, "role": default_role},
            )
            role: Literal["user", "admin"] = default_role
            token_version = 1
            balance = 0
        else:
            uid = row["id"]
            role = "admin" if (row["role"] == "admin" or is_admin) else "user"
            if is_admin and row["role"] != "admin":
                await sess.execute(text("UPDATE users SET role = 'admin', updated_at = now() WHERE id = :id"), {"id": uid})
            token_version = int(row["token_version"])
            balance = int(row["credits_balance"])

        claimed = 0
        if guest_id is not None:
            res = await sess.execute(
                text(
                    """
                    UPDATE jobs
                    SET owner_user_id = :uid, updated_at = now()
                    WHERE guest_id = :gid AND owner_user_id IS NULL AND purged_at IS NULL
                    """
                ),
                {"uid": uid, "gid": guest_id},
            )
            claimed = int(res.rowcount or 0)

        access_token = self._auth.issue_access_token(
            user_id=uid, email=clean_email, role=role, token_version=token_version
        )
        raw_refresh, refresh_hash = self._auth.generate_refresh_token()
        await sess.execute(
            text(
                """
                INSERT INTO refresh_tokens (id, user_id, token_hash, expires_at)
                VALUES (:id, :uid, :th, now() + (:days * INTERVAL '1 day'))
                """
            ),
            {"id": new_uuid7(), "uid": uid, "th": refresh_hash, "days": self._refresh_ttl_days},
        )
        return AuthenticatedSession(
            user_id=uid,
            email=clean_email,
            role=role,
            token_version=token_version,
            credits_balance=balance,
            access_token=access_token,
            refresh_token=raw_refresh,
            claimed_guest_jobs=claimed,
        )

    async def verify_email_otp(
        self, *, email: str, code: str, guest_id: Optional[uuid.UUID] = None
    ) -> AuthenticatedSession:
        clean_email = email.strip().lower()
        clean_code = code.strip()
        async with self._sf() as sess:
            async with sess.begin():
                otp = (
                    await sess.execute(
                        text(
                            """
                            SELECT id, code_hash, attempts
                            FROM email_otp_codes
                            WHERE email = :em AND consumed_at IS NULL AND expires_at > now()
                            ORDER BY created_at DESC
                            LIMIT 1
                            FOR UPDATE
                            """
                        ),
                        {"em": clean_email},
                    )
                ).mappings().first()
                if otp is None:
                    raise AuthError("Verification code expired or not found", code="ERR_OTP_INVALID")

                if int(otp["attempts"]) >= self.OTP_MAX_ATTEMPTS:
                    raise AuthError("Too many failed attempts; request a new code", code="ERR_OTP_LOCKED")

                if not self._auth.verify_otp_hash(clean_code, str(otp["code_hash"])):
                    await sess.execute(
                        text("UPDATE email_otp_codes SET attempts = attempts + 1 WHERE id = :id"),
                        {"id": otp["id"]},
                    )
                    wrong_code = True
                else:
                    wrong_code = False
                    await sess.execute(
                        text("UPDATE email_otp_codes SET consumed_at = now() WHERE id = :id"),
                        {"id": otp["id"]},
                    )
                    session_out = await self._upsert_user_and_issue_session(
                        sess, email=clean_email, oauth_provider="email_otp", oauth_sub=None, guest_id=guest_id
                    )
            if wrong_code:
                raise AuthError("Invalid verification code", code="ERR_OTP_INVALID")
            return session_out

    async def login_via_google_profile(
        self, *, email: str, oauth_sub: str, guest_id: Optional[uuid.UUID] = None
    ) -> AuthenticatedSession:
        async with self._sf() as sess:
            async with sess.begin():
                return await self._upsert_user_and_issue_session(
                    sess, email=email, oauth_provider="google", oauth_sub=oauth_sub, guest_id=guest_id
                )

    async def refresh_session(self, raw_refresh_token: str) -> AuthenticatedSession:
        if not raw_refresh_token:
            raise AuthError("Missing refresh token")
        token_hash = self._auth.hash_refresh_token(raw_refresh_token)
        async with self._sf() as sess:
            async with sess.begin():
                row = (
                    await sess.execute(
                        text(
                            """
                            SELECT rt.id AS rt_id, u.id AS user_id, u.email, u.role, u.token_version, u.credits_balance
                            FROM refresh_tokens rt
                            JOIN users u ON u.id = rt.user_id
                            WHERE rt.token_hash = :th AND rt.revoked_at IS NULL AND rt.expires_at > now()
                            FOR UPDATE OF rt
                            """
                        ),
                        {"th": token_hash},
                    )
                ).mappings().first()
                if row is None:
                    raise AuthError("Refresh token invalid or revoked", code="ERR_REFRESH_INVALID")

                await sess.execute(
                    text("UPDATE refresh_tokens SET revoked_at = now() WHERE id = :id"),
                    {"id": row["rt_id"]},
                )
                uid: uuid.UUID = row["user_id"]
                role: Literal["user", "admin"] = "admin" if row["role"] == "admin" else "user"
                access_token = self._auth.issue_access_token(
                    user_id=uid, email=str(row["email"]), role=role, token_version=int(row["token_version"])
                )
                new_raw, new_hash = self._auth.generate_refresh_token()
                await sess.execute(
                    text(
                        """
                        INSERT INTO refresh_tokens (id, user_id, token_hash, expires_at)
                        VALUES (:id, :uid, :th, now() + (:days * INTERVAL '1 day'))
                        """
                    ),
                    {"id": new_uuid7(), "uid": uid, "th": new_hash, "days": self._refresh_ttl_days},
                )
                return AuthenticatedSession(
                    user_id=uid,
                    email=str(row["email"]),
                    role=role,
                    token_version=int(row["token_version"]),
                    credits_balance=int(row["credits_balance"]),
                    access_token=access_token,
                    refresh_token=new_raw,
                )

    async def logout_refresh_token(self, raw_refresh_token: str) -> None:
        if not raw_refresh_token:
            return
        token_hash = self._auth.hash_refresh_token(raw_refresh_token)
        async with self._sf() as sess:
            async with sess.begin():
                await sess.execute(
                    text("UPDATE refresh_tokens SET revoked_at = now() WHERE token_hash = :th AND revoked_at IS NULL"),
                    {"th": token_hash},
                )

    async def revoke_user_sessions(self, *, actor_admin_id: uuid.UUID, target_user_id: uuid.UUID, reason: str) -> int:
        """Increment token_version + revoke all refresh tokens + write audit_logs."""
        async with self._sf() as sess:
            async with sess.begin():
                new_ver = int(
                    (
                        await sess.execute(
                            text(
                                """
                                UPDATE users SET token_version = token_version + 1, updated_at = now()
                                WHERE id = :uid RETURNING token_version
                                """
                            ),
                            {"uid": target_user_id},
                        )
                    ).scalar_one()
                )
                await sess.execute(
                    text("UPDATE refresh_tokens SET revoked_at = now() WHERE user_id = :uid AND revoked_at IS NULL"),
                    {"uid": target_user_id},
                )
                await sess.execute(
                    text(
                        """
                        INSERT INTO audit_logs (actor_user_id, action, target_id, meta)
                        VALUES (:actor, 'admin.user_revoke', :target, CAST(:meta AS jsonb))
                        """
                    ),
                    {
                        "actor": actor_admin_id,
                        "target": str(target_user_id),
                        "meta": json.dumps({"new_token_version": new_ver, "reason": reason.strip()}),
                    },
                )
                return new_ver

    async def assert_admin_active(self, claims: AuthTokenClaims) -> None:
        """Double-enforced admin guard: stateless JWT role=='admin' + live DB token_version check."""
        if claims.role != "admin":
            raise PlatformError("Admin privileges required", status_code=403, code="ERR_FORBIDDEN")
        async with self._sf() as sess:
            row = (
                await sess.execute(
                    text("SELECT role, token_version FROM users WHERE id = :uid"),
                    {"uid": claims.user_id},
                )
            ).mappings().first()
        if row is None or row["role"] != "admin" or int(row["token_version"]) != claims.token_version:
            raise AuthError("Admin session revoked or downgraded", code="ERR_ADMIN_REVOKED")
