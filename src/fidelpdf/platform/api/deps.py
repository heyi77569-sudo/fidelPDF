"""FastAPI dependencies for stateless JWT auth, double-checked admin guard, and guest cookies."""

from __future__ import annotations

import ipaddress
import uuid
from typing import Optional, Sequence

from fastapi import Request, Response

from fidelpdf.platform.container import AppContainer
from fidelpdf.platform.protocols import AuthError, AuthTokenClaims

ACCESS_COOKIE = "fidel_access"
REFRESH_COOKIE = "fidel_refresh"
GUEST_COOKIE = "fidel_guest_id"


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


def _extract_access_token(request: Request) -> Optional[str]:
    cookie_val = request.cookies.get(ACCESS_COOKIE)
    if cookie_val:
        return cookie_val.strip()
    auth_hdr = request.headers.get("authorization") or ""
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return None


def get_optional_claims(request: Request) -> Optional[AuthTokenClaims]:
    """Zero-DB stateless Access JWT verification (returns None for guests)."""
    token = _extract_access_token(request)
    if not token:
        return None
    container = get_container(request)
    try:
        return container.auth.verify_access_token(token)
    except AuthError:
        return None


def require_user(request: Request) -> AuthTokenClaims:
    """Stateless JWT auth guard (0 DB hits on hot path)."""
    token = _extract_access_token(request)
    if not token:
        raise AuthError("Authentication required")
    return get_container(request).auth.verify_access_token(token)


async def require_admin(request: Request) -> AuthTokenClaims:
    """Double-enforced admin guard: stateless JWT role=='admin' + live DB token_version check."""
    claims = require_user(request)
    await get_container(request).auth_service.assert_admin_active(claims)
    return claims


def parse_guest_id(request: Request) -> Optional[uuid.UUID]:
    raw = request.cookies.get(GUEST_COOKIE) or request.headers.get("x-fidel-guest-id")
    if not raw:
        return None
    try:
        return uuid.UUID(raw.strip())
    except ValueError:
        return None


def _is_trusted_proxy(peer_ip: str, cidrs: Sequence[str]) -> bool:
    if not peer_ip:
        return False
    if peer_ip in ("testclient", "localhost"):
        return True
    try:
        addr = ipaddress.ip_address(peer_ip)
    except ValueError:
        return False
    for cidr in cidrs:
        try:
            if addr in ipaddress.ip_network(cidr, strict=False):
                return True
        except ValueError:
            continue
    return False


def resolve_client_ip(request: Request) -> str:
    """Anti-spoofing client IP extraction: trust proxy headers ONLY from trusted reverse proxies."""
    peer = (request.client.host if request.client else "").strip()
    cidrs = get_container(request).settings.trusted_proxy_cidrs
    if _is_trusted_proxy(peer, cidrs):
        real_ip = (request.headers.get("x-real-ip") or "").strip()
        if real_ip:
            return real_ip
        xff = request.headers.get("x-forwarded-for") or ""
        if xff:
            # Pick rightmost non-proxy hop so attacker-prepended XFF entries are ignored
            hops = [h.strip() for h in xff.split(",") if h.strip()]
            for hop in reversed(hops):
                if not _is_trusted_proxy(hop, cidrs):
                    return hop
            if hops:
                return hops[0]
    return peer


def client_ip_hash(request: Request) -> Optional[str]:
    ip = resolve_client_ip(request)
    if not ip:
        return None
    auth = get_container(request).auth
    if hasattr(auth, "hash_client_ip"):
        return str(auth.hash_client_ip(ip))
    return None


def set_auth_cookies(
    response: Response,
    *,
    access_token: str,
    refresh_token: str,
    access_ttl_minutes: int = 20,
    refresh_ttl_days: int = 30,
    secure: bool = False,
) -> None:
    response.set_cookie(
        key=ACCESS_COOKIE,
        value=access_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=access_ttl_minutes * 60,
        path="/",
    )
    response.set_cookie(
        key=REFRESH_COOKIE,
        value=refresh_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        max_age=refresh_ttl_days * 86400,
        path="/api/v1/auth",
    )


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE, path="/")
    response.delete_cookie(REFRESH_COOKIE, path="/api/v1/auth")
