"""Commercial Auth routes: 6-digit Email OTP, Google OAuth, stateless JWT refresh, Guest Claim."""

from __future__ import annotations

import secrets
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from fidelpdf.platform.api.deps import (
    REFRESH_COOKIE,
    clear_auth_cookies,
    client_ip_hash,
    get_container,
    parse_guest_id,
    require_user,
    set_auth_cookies,
)
from fidelpdf.platform.protocols import AuthError, AuthTokenClaims, PlatformError

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
OAUTH_STATE_COOKIE = "fidel_oauth_state"


class OtpSendRequest(BaseModel):
    email: str


class OtpVerifyRequest(BaseModel):
    email: str
    code: str


def _is_secure_origin(origin: str) -> bool:
    return origin.lower().startswith("https://")


@router.post("/otp/send")
async def send_otp(body: OtpSendRequest, request: Request) -> dict[str, Any]:
    container = get_container(request)
    await container.auth_service.send_email_otp(body.email, client_ip_key=client_ip_hash(request))
    return {"ok": True, "ttl_minutes": container.auth_service.OTP_TTL_MINUTES}


@router.post("/otp/verify")
async def verify_otp(body: OtpVerifyRequest, request: Request, response: Response) -> dict[str, Any]:
    container = get_container(request)
    guest_id = parse_guest_id(request)
    sess = await container.auth_service.verify_email_otp(
        email=body.email, code=body.code, guest_id=guest_id
    )
    set_auth_cookies(
        response,
        access_token=sess.access_token,
        refresh_token=sess.refresh_token,
        access_ttl_minutes=container.settings.jwt_access_ttl_minutes,
        refresh_ttl_days=container.settings.jwt_refresh_ttl_days,
        secure=_is_secure_origin(container.settings.app_origin),
    )
    return {
        "user": {
            "id": str(sess.user_id),
            "email": sess.email,
            "role": sess.role,
            "credits_balance": sess.credits_balance,
        },
        "claimed_guest_jobs": sess.claimed_guest_jobs,
    }


@router.get("/google/start")
async def google_start(request: Request, next_path: str = Query(default="/app")) -> RedirectResponse:
    settings = get_container(request).settings
    if not settings.google_client_id:
        raise PlatformError("Google OAuth is not configured", status_code=503)
    state = secrets.token_urlsafe(24)
    redirect_uri = f"{settings.app_origin.rstrip('/')}/api/v1/auth/google/callback"
    params = urlencode(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": f"{state}|{next_path}",
            "prompt": "select_account",
        }
    )
    resp = RedirectResponse(url=f"https://accounts.google.com/o/oauth2/v2/auth?{params}", status_code=302)
    resp.set_cookie(OAUTH_STATE_COOKIE, state, httponly=True, samesite="lax", max_age=600)
    return resp


@router.get("/google/callback")
async def google_callback(
    request: Request,
    code: str = Query(...),
    state: str = Query(...),
) -> RedirectResponse:
    container = get_container(request)
    settings = container.settings
    expected_state = request.cookies.get(OAUTH_STATE_COOKIE) or ""
    parts = state.split("|", 1)
    if not expected_state or parts[0] != expected_state:
        raise AuthError("Invalid OAuth state")
    next_path = parts[1] if len(parts) > 1 and parts[1].startswith("/") else "/app"
    redirect_uri = f"{settings.app_origin.rstrip('/')}/api/v1/auth/google/callback"

    async with httpx.AsyncClient(timeout=15.0) as client:
        tok_resp = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        tok_resp.raise_for_status()
        access_tok = tok_resp.json()["access_token"]
        info_resp = await client.get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_tok}"},
        )
        info_resp.raise_for_status()
        profile = info_resp.json()

    sess = await container.auth_service.login_via_google_profile(
        email=str(profile["email"]),
        oauth_sub=str(profile["sub"]),
        guest_id=parse_guest_id(request),
    )
    resp = RedirectResponse(url=f"{settings.app_origin.rstrip('/')}{next_path}", status_code=302)
    resp.delete_cookie(OAUTH_STATE_COOKIE)
    set_auth_cookies(
        resp,
        access_token=sess.access_token,
        refresh_token=sess.refresh_token,
        access_ttl_minutes=settings.jwt_access_ttl_minutes,
        refresh_ttl_days=settings.jwt_refresh_ttl_days,
        secure=_is_secure_origin(settings.app_origin),
    )
    return resp


@router.post("/refresh")
async def refresh_token(request: Request, response: Response) -> dict[str, Any]:
    container = get_container(request)
    raw_ref = request.cookies.get(REFRESH_COOKIE) or ""
    sess = await container.auth_service.refresh_session(raw_ref)
    set_auth_cookies(
        response,
        access_token=sess.access_token,
        refresh_token=sess.refresh_token,
        access_ttl_minutes=container.settings.jwt_access_ttl_minutes,
        refresh_ttl_days=container.settings.jwt_refresh_ttl_days,
        secure=_is_secure_origin(container.settings.app_origin),
    )
    return {"ok": True, "credits_balance": sess.credits_balance}


@router.get("/me")
async def get_me(claims: AuthTokenClaims = Depends(require_user)) -> dict[str, Any]:
    return {
        "id": str(claims.user_id),
        "email": claims.email,
        "role": claims.role,
        "token_version": claims.token_version,
    }


@router.post("/logout")
async def logout(request: Request, response: Response) -> dict[str, Any]:
    container = get_container(request)
    raw_ref = request.cookies.get(REFRESH_COOKIE) or ""
    if raw_ref:
        await container.auth_service.logout_refresh_token(raw_ref)
    clear_auth_cookies(response)
    return {"ok": True}
