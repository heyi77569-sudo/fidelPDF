"""Transactional OTP email (Resend) & ops webhook Notifier implementation."""

from __future__ import annotations

import logging
from typing import Literal, Optional

import httpx

logger = logging.getLogger(__name__)


class ResendNotifier:
    """Sends 6-digit login OTP emails via Resend HTTP API and ops alerts via webhook."""

    def __init__(
        self,
        *,
        api_key: str,
        from_email: str = "FidelPDF <no-reply@fidelpdf.com>",
        ops_webhook_url: str = "",
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self._api_key = api_key
        self._from_email = from_email
        self._ops_webhook_url = ops_webhook_url
        self._http = http_client

    async def send_otp_email(self, *, to_email: str, code: str, ttl_minutes: int = 10) -> None:
        if not self._api_key:
            logger.info("[DRY-RUN OTP] to=%s code=%s ttl=%dm", to_email, code, ttl_minutes)
            return
        body = {
            "from": self._from_email,
            "to": [to_email],
            "subject": f"Your FidelPDF verification code: {code}",
            "html": (
                f"<p>Your FidelPDF login code is <strong>{code}</strong>.</p>"
                f"<p>This code expires in {ttl_minutes} minutes. If you didn't request it, ignore this email.</p>"
            ),
        }
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        if self._http is not None:
            resp = await self._http.post("https://api.resend.com/emails", json=body, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post("https://api.resend.com/emails", json=body, headers=headers)
        resp.raise_for_status()

    async def send_ops_alert(
        self, *, title: str, detail: str, severity: Literal["warn", "critical"] = "warn"
    ) -> None:
        if not self._ops_webhook_url:
            logger.warning("[OPS ALERT][%s] %s: %s", severity.upper(), title, detail)
            return
        payload = {"severity": severity, "title": title, "detail": detail}
        if self._http is not None:
            resp = await self._http.post(self._ops_webhook_url, json=payload)
        else:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(self._ops_webhook_url, json=payload)
        resp.raise_for_status()
