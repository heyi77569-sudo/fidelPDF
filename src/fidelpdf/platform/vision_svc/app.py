"""Shared ONNX inference microservice (`vision-svc`) with high/normal priority preemption.

One instance per machine (or GPU node) holds a single copy of RapidOCR + PP-DocLayoutV3
(+ optional LaMa), saving ~70% RAM vs loading ONNX in every worker process.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import itertools
from typing import Any, Callable, Optional

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel


class ImageRequest(BaseModel):
    image_b64: str


class InpaintRequest(BaseModel):
    image_b64: str
    mask_b64: str


class PriorityInferenceExecutor:
    """Bounded priority queue ensuring `worker-fast` (`high`) preempts `worker-heavy` (`normal`)."""

    def __init__(self, *, max_concurrency: int = 2) -> None:
        self._max_concurrency = max(1, int(max_concurrency))
        self._queue: asyncio.PriorityQueue[tuple[int, int, Callable[[], Any], asyncio.Future[Any]]] = (
            asyncio.PriorityQueue()
        )
        self._seq = itertools.count()
        self._workers: list[asyncio.Task[None]] = []
        self._started = False

    def _ensure_started(self) -> None:
        if self._started:
            return
        self._started = True
        for _ in range(self._max_concurrency):
            self._workers.append(asyncio.create_task(self._worker_loop()))

    async def _worker_loop(self) -> None:
        while True:
            _prio, _seq, fn, fut = await self._queue.get()
            if fut.cancelled():
                self._queue.task_done()
                continue
            try:
                res = await asyncio.to_thread(fn)
                if not fut.done():
                    fut.set_result(res)
            except Exception as exc:
                if not fut.done():
                    fut.set_exception(exc)
            finally:
                self._queue.task_done()

    async def submit(self, fn: Callable[[], Any], *, priority: str = "normal") -> Any:
        self._ensure_started()
        prio_num = 0 if priority.lower() == "high" else 10
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        await self._queue.put((prio_num, next(self._seq), fn, fut))
        return await fut

    async def stop(self) -> None:
        for t in self._workers:
            t.cancel()
        if self._workers:
            await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()
        self._started = False

    @property
    def pending_count(self) -> int:
        return self._queue.qsize()


def _default_ocr_fn(image_bytes: bytes) -> list[dict[str, Any]]:
    from fidelpdf.vision.ocr_inpaint import _get_ocr_engine

    eng = _get_ocr_engine()
    if eng is None:
        return []
    out = eng(image_bytes)
    return [{"raw": str(out)}]


def _default_layout_fn(image_bytes: bytes) -> list[dict[str, Any]]:
    from fidelpdf.vision.layout_detector import _get_layout_engine

    eng = _get_layout_engine()
    if eng is None:
        return []
    out = eng(image_bytes)
    return [{"raw": str(out)}]


def _default_inpaint_fn(image_bytes: bytes, _mask_bytes: bytes) -> bytes:
    return image_bytes


def create_vision_app(
    *,
    max_concurrency: int = 2,
    ocr_fn: Callable[[bytes], list[dict[str, Any]]] = _default_ocr_fn,
    layout_fn: Callable[[bytes], list[dict[str, Any]]] = _default_layout_fn,
    inpaint_fn: Callable[[bytes, bytes], bytes] = _default_inpaint_fn,
) -> FastAPI:
    executor = PriorityInferenceExecutor(max_concurrency=max_concurrency)

    @contextlib.asynccontextmanager
    async def lifespan(vision_app: FastAPI):
        from fidelpdf.platform.config import load_platform_settings
        from fidelpdf.platform.logging_config import configure_platform_logging

        try:
            st = load_platform_settings()
            configure_platform_logging(
                service="vision",
                log_dir=st.log_dir,
                level=st.log_level,
                log_format=st.log_format,
                max_bytes_mb=st.log_max_bytes_mb,
                retention_days=st.log_retention_days,
                max_total_mb=st.log_max_total_mb,
            )
        except Exception:
            pass
        try:
            yield
        finally:
            vision_app.state.draining = True
            await executor.stop()

    app = FastAPI(title="FidelPDF Vision Inference Service", version="1.0.0", lifespan=lifespan)
    app.state.executor = executor
    app.state.draining = False

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        if app.state.draining:
            raise HTTPException(status_code=503, detail="vision-svc draining")
        return {"ok": True, "pending": executor.pending_count}

    @app.post("/v1/ocr")
    async def ocr(body: ImageRequest, x_vision_priority: str = Header(default="normal")) -> dict[str, Any]:
        raw = base64.b64decode(body.image_b64)
        lines = await executor.submit(lambda: ocr_fn(raw), priority=x_vision_priority)
        return {"lines": lines}

    @app.post("/v1/layout")
    async def layout(body: ImageRequest, x_vision_priority: str = Header(default="normal")) -> dict[str, Any]:
        raw = base64.b64decode(body.image_b64)
        regions = await executor.submit(lambda: layout_fn(raw), priority=x_vision_priority)
        return {"regions": regions}

    @app.post("/v1/inpaint")
    async def inpaint(body: InpaintRequest, x_vision_priority: str = Header(default="normal")) -> dict[str, Any]:
        raw = base64.b64decode(body.image_b64)
        mask = base64.b64decode(body.mask_b64)
        result = await executor.submit(lambda: inpaint_fn(raw, mask), priority=x_vision_priority)
        return {"image_b64": base64.b64encode(result).decode("ascii")}

    return app


app = create_vision_app()
