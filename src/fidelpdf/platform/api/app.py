"""Production commercial FastAPI app factory (`fidelpdf.platform.api.app:create_app`).

Zero ONNX loading; single PG LISTEN connection per uvicorn process; SIGTERM flips /healthz -> 503
so Caddy drains cleanly during single-VPS zero-downtime rolling upgrades.
"""

from __future__ import annotations

import contextlib
import signal
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from fidelpdf.errors import FidelPDFError
from fidelpdf.platform.api.routes_admin import router as admin_router
from fidelpdf.platform.api.routes_auth import router as auth_router
from fidelpdf.platform.api.routes_billing import router as billing_router
from fidelpdf.platform.api.routes_canvas import router as canvas_router
from fidelpdf.platform.api.routes_jobs import router as jobs_router
from fidelpdf.platform.config import load_platform_settings
from fidelpdf.platform.container import AppContainer
from fidelpdf.platform.protocols import PlatformError


def create_app(
    *,
    container: Optional[AppContainer] = None,
    start_background: bool = True,
) -> FastAPI:
    """Create the commercial FastAPI app; accepts an injected AppContainer for isolated testing."""

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        if app.state.container is None:
            settings = load_platform_settings()
            app.state.container = AppContainer.from_settings(settings)

        def _mark_draining(*_args: Any) -> None:
            app.state.draining = True

        for sig_name in ("SIGTERM",):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                try:
                    signal.signal(sig, _mark_draining)
                except (ValueError, OSError):
                    pass

        if start_background:
            await app.state.container.start()
        try:
            yield
        finally:
            app.state.draining = True
            if start_background and app.state.container is not None:
                await app.state.container.close()

    app = FastAPI(title="FidelPDF Commercial API", version="1.0.0", lifespan=lifespan)
    app.state.container = container
    app.state.draining = False

    @app.exception_handler(PlatformError)
    async def handle_platform_error(_request: Request, exc: PlatformError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": str(exc)},
        )

    @app.exception_handler(FidelPDFError)
    async def handle_core_error(_request: Request, exc: FidelPDFError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status,
            content={"code": exc.code, "message": exc.message, "detail": exc.message},
        )

    @app.get("/api/v1/healthz")
    async def healthz(request: Request) -> JSONResponse:
        """Deep readiness probe: draining=503, PG ping, LISTEN alive, storage probe."""
        if getattr(request.app.state, "draining", False):
            return JSONResponse(status_code=503, content={"ok": False, "reason": "draining"})

        ctr: AppContainer = request.app.state.container
        checks: dict[str, bool] = {}
        try:
            checks["postgres"] = bool(await ctr.db.ping())
        except Exception:
            checks["postgres"] = False

        checks["event_bus"] = bool(ctr.event_bus.is_healthy()) if start_background else True

        try:
            await ctr.storage.put_bytes("_healthcheck/probe.txt", b"ok", content_type="text/plain")
            checks["storage"] = await ctr.storage.exists("_healthcheck/probe.txt")
        except Exception:
            checks["storage"] = False

        all_ok = all(checks.values())
        return JSONResponse(
            status_code=200 if all_ok else 503,
            content={"ok": all_ok, "deploy_mode": ctr.settings.deploy_mode, "checks": checks},
        )

    app.include_router(auth_router)
    app.include_router(billing_router)
    app.include_router(jobs_router)
    app.include_router(canvas_router)
    app.include_router(admin_router)
    return app
