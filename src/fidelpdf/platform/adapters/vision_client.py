"""VisionProvider implementations: HttpVisionProvider (vision-svc) & LocalVisionProvider (dev/tests)."""

from __future__ import annotations

import asyncio
import base64
from typing import Any, Optional

import httpx

from fidelpdf.platform.protocols import VisionPriority


class HttpVisionProvider:
    """Calls shared `vision-svc` container over internal HTTP with `X-Vision-Priority` preemption."""

    def __init__(
        self,
        *,
        endpoint: str,
        timeout_seconds: float = 45.0,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self._endpoint = endpoint.rstrip("/")
        self._timeout = float(timeout_seconds)
        self._http = http_client

    async def _post(self, path: str, payload: dict[str, Any], *, priority: VisionPriority) -> dict[str, Any]:
        headers = {"X-Vision-Priority": priority}
        url = f"{self._endpoint}{path}"
        if self._http is not None:
            resp = await self._http.post(url, json=payload, headers=headers, timeout=self._timeout)
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        return dict(resp.json())

    async def ocr_page(self, image_bytes: bytes, *, priority: VisionPriority = "normal") -> list[dict[str, Any]]:
        data = await self._post(
            "/v1/ocr",
            {"image_b64": base64.b64encode(image_bytes).decode("ascii")},
            priority=priority,
        )
        return list(data.get("lines") or [])

    async def detect_layout(self, image_bytes: bytes, *, priority: VisionPriority = "normal") -> list[dict[str, Any]]:
        data = await self._post(
            "/v1/layout",
            {"image_b64": base64.b64encode(image_bytes).decode("ascii")},
            priority=priority,
        )
        return list(data.get("regions") or [])

    async def inpaint_mask(
        self, image_bytes: bytes, mask_bytes: bytes, *, priority: VisionPriority = "normal"
    ) -> bytes:
        data = await self._post(
            "/v1/inpaint",
            {
                "image_b64": base64.b64encode(image_bytes).decode("ascii"),
                "mask_b64": base64.b64encode(mask_bytes).decode("ascii"),
            },
            priority=priority,
        )
        return base64.b64decode(str(data["image_b64"]))


class LocalVisionProvider:
    """In-process fallback for local standalone development when FIDELPDF_VISION_ENDPOINT is unset."""

    async def ocr_page(self, image_bytes: bytes, *, priority: VisionPriority = "normal") -> list[dict[str, Any]]:
        from fidelpdf.vision.ocr_inpaint import _get_ocr_engine

        def _run() -> list[dict[str, Any]]:
            eng = _get_ocr_engine()
            if eng is None:
                return []
            res = eng(image_bytes)
            return [{"raw": str(res)}]

        return await asyncio.to_thread(_run)

    async def detect_layout(self, image_bytes: bytes, *, priority: VisionPriority = "normal") -> list[dict[str, Any]]:
        from fidelpdf.vision.layout_detector import _get_layout_engine

        def _run() -> list[dict[str, Any]]:
            eng = _get_layout_engine()
            if eng is None:
                return []
            res = eng(image_bytes)
            return [{"raw": str(res)}]

        return await asyncio.to_thread(_run)

    async def inpaint_mask(
        self, image_bytes: bytes, mask_bytes: bytes, *, priority: VisionPriority = "normal"
    ) -> bytes:
        return image_bytes
