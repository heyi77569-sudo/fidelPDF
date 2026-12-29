"""Stateless Access JWT + revocable Refresh Token + 6-digit Email OTP AuthProvider."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
import uuid
from typing import Literal

import jwt

from fidelpdf.platform.protocols import AuthError, AuthTokenClaims


def sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def hash_secret_with_pepper(raw: str, pepper: str) -> str:
    """Domain-separated HMAC-SHA256 hash for OTP codes, refresh tokens, and client IPs."""
    return hmac.new(pepper.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256).hexdigest()


class JwtAuthProvider:
    """Zero-DB-hit HS256 Access JWT + PG-revocable Refresh Token & 6-digit OTP helper."""

    ALGORITHM = "HS256"

    def __init__(
        self,
        *,
        secret: str,
        access_ttl_minutes: int = 20,
        issuer: str = "fidelpdf",
    ) -> None:
        if len(secret) < 16:
            raise ValueError("JWT secret must be at least 16 characters")
        self._secret = secret
        self._access_ttl_seconds = max(60, int(access_ttl_minutes) * 60)
        self._issuer = issuer

    def issue_access_token(
        self,
        *,
        user_id: uuid.UUID,
        email: str,
        role: Literal["user", "admin"],
        token_version: int,
        now_ts: int | None = None,
    ) -> str:
        iat = int(time.time()) if now_ts is None else int(now_ts)
        exp = iat + self._access_ttl_seconds
        payload = {
            "iss": self._issuer,
            "sub": str(user_id),
            "email": email.strip().lower(),
            "role": role,
            "ver": int(token_version),
            "iat": iat,
            "exp": exp,
        }
        return jwt.encode(payload, self._secret, algorithm=self.ALGORITHM)

    def verify_access_token(self, token: str) -> AuthTokenClaims:
        if not token:
            raise AuthError("Missing access token")
        try:
            decoded = jwt.decode(
                token,
                self._secret,
                algorithms=[self.ALGORITHM],
                issuer=self._issuer,
                options={"require": ["sub", "email", "role", "ver", "exp"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthError("Access token expired", code="ERR_TOKEN_EXPIRED") from exc
        except jwt.InvalidTokenError as exc:
            raise AuthError(f"Invalid access token: {exc}", code="ERR_TOKEN_INVALID") from exc

        role = decoded.get("role")
        if role not in ("user", "admin"):
            raise AuthError("Invalid token role", code="ERR_TOKEN_INVALID")
        try:
            uid = uuid.UUID(str(decoded["sub"]))
        except ValueError as exc:
            raise AuthError("Invalid token subject", code="ERR_TOKEN_INVALID") from exc

        return AuthTokenClaims(
            user_id=uid,
            email=str(decoded["email"]),
            role=role,
            token_version=int(decoded["ver"]),
            expires_at=int(decoded["exp"]),
        )

    def generate_refresh_token(self) -> tuple[str, str]:
        raw = secrets.token_urlsafe(48)
        return raw, self.hash_refresh_token(raw)

    def hash_refresh_token(self, raw_token: str) -> str:
        return hash_secret_with_pepper(f"refresh:{raw_token}", self._secret)

    def generate_otp_code(self) -> tuple[str, str]:
        code = f"{secrets.randbelow(1_000_000):06d}"
        return code, self.hash_otp_code(code)

    def hash_otp_code(self, code: str) -> str:
        return hash_secret_with_pepper(f"otp:{code.strip()}", self._secret)

    def verify_otp_hash(self, code: str, expected_hash: str) -> bool:
        return hmac.compare_digest(self.hash_otp_code(code), expected_hash)

    def hash_client_ip(self, ip: str) -> str:
        return hash_secret_with_pepper(f"ip:{ip.strip()}", self._secret)
