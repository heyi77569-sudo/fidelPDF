"""FastAPI + SSE server implementing ENGINE_PRD_v1.md §7.2 API contract."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from fidelpdf.errors import ERR_JOB_NOT_FOUND, FidelPDFError
from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.pdfium_guard import render_page_png
from fidelpdf.pipeline import FidelPDFEngine, build_provider, serialize_ir_for_ui

_STATIC_INDEX = Path(__file__).parent / "static" / "index.html"


class PatchIRRequest(BaseModel):
    ir_revision: Optional[int] = None
    blocks: list[dict[str, Any]] = Field(default_factory=list)


class RetranslateBlockRequest(BaseModel):
    lang: str = "zh"
    instruction: str = ""
    provider: str = "openai"
    model: Optional[str] = None


class RetranslatePageRequest(BaseModel):
    lang: str = "zh"
    instruction: str = ""
    provider: str = "openai"
    model: Optional[str] = None


class GlossaryUpdateRequest(BaseModel):
    glossary: dict[str, str] = Field(default_factory=dict)


class ExportRequest(BaseModel):
    lang: str = "zh"
    mode: str = "mono"
    slice_only: bool = False


def create_app(workspace_root: Path | str = Path("./workspace")) -> FastAPI:
    ws_root = Path(workspace_root)
    ws_root.mkdir(parents=True, exist_ok=True)
    engine = FidelPDFEngine()
    app = FastAPI(title="FidelPDF Workbench API", version="1.2")

    # Per-job SSE event history + condition for replay + live in-memory IR cache
    event_logs: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    event_conds: dict[str, asyncio.Condition] = {}
    live_irs: dict[tuple[str, str], Any] = {}

    async def push_event(job_id: str, ev: str, data: dict[str, Any]) -> None:
        event_logs.setdefault(job_id, []).append((ev, data))
        cond = event_conds.get(job_id)
        if cond is not None:
            async with cond:
                cond.notify_all()

    @app.exception_handler(FidelPDFError)
    async def fidel_err_handler(_, exc: FidelPDFError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())

    def _get_ws(job_id: str) -> JobWorkspace:
        safe = Path(job_id).name
        p = ws_root / safe
        if not p.is_dir():
            raise FidelPDFError(ERR_JOB_NOT_FOUND, f"Job {job_id} not found", 404)
        return JobWorkspace(p)

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        if _STATIC_INDEX.is_file():
            return HTMLResponse(_STATIC_INDEX.read_text(encoding="utf-8"))
        return HTMLResponse("<h1>FidelPDF Workbench</h1>")

    @app.post("/api/v1/jobs")
    async def create_job(
        file: UploadFile = File(...),
        src_lang: str = Form("auto"),
        dst_lang: str = Form("zh"),
        preset: str = Form("general"),
        pages: Optional[str] = Form(None),
        glossary_json: Optional[str] = Form(None),
        provider: str = Form("openai"),
        model: Optional[str] = Form(None),
    ) -> dict[str, Any]:
        job_id = f"job_{uuid.uuid4().hex[:10]}"
        job_dir = ws_root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        input_path = job_dir / "upload.pdf"
        content = await file.read()
        input_path.write_bytes(content)

        user_gloss = json.loads(glossary_json) if glossary_json else None
        event_logs[job_id] = []
        event_conds[job_id] = asyncio.Condition()
        loop = asyncio.get_running_loop()

        def sync_emit(ev: str, data: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(lambda: asyncio.create_task(push_event(job_id, ev, data)))

        # Run Pass 0..5 synchronously first so page_count and invalid/encrypted errors return immediately
        base_ir = await asyncio.to_thread(
            engine.parse,
            input_path,
            job_dir,
            job_id=job_id,
            src_lang=src_lang,
            preset=preset,
            pages_spec=pages,
            on_event=sync_emit,
        )

        async def run_bg_translate() -> None:
            try:
                prov = build_provider(provider_name=provider, target_lang=dst_lang, model=model)
                await engine.translate_lang_async(
                    job_dir,
                    dst_lang,
                    prov,
                    user_glossary=user_gloss,
                    on_event=lambda ev, data: asyncio.create_task(push_event(job_id, ev, data)),
                    on_ir_init=lambda ir_obj: live_irs.__setitem__((job_id, dst_lang), ir_obj),
                )
                live_irs.pop((job_id, dst_lang), None)
                await push_event(job_id, "job_completed", {"job_id": job_id, "lang": dst_lang})
            except Exception as exc:
                live_irs.pop((job_id, dst_lang), None)
                await push_event(job_id, "error", {"message": str(exc)})

        asyncio.create_task(run_bg_translate())
        return {
            "job_id": job_id,
            "page_count": base_ir.doc_meta.page_count,
            "dst_lang": dst_lang,
            "pages_meta": [
                {
                    "page_index": p.page_index,
                    "width": p.width,
                    "height": p.height,
                    "page_type": p.preflight.page_type,
                }
                for p in base_ir.pages
            ],
        }


    @app.get("/api/v1/jobs/{job_id}/events")
    async def job_events(job_id: str, lang: Optional[str] = Query(None)) -> EventSourceResponse:
        _get_ws(job_id)

        async def gen():
            sent = 0
            cond = event_conds.setdefault(job_id, asyncio.Condition())
            while True:
                logs = event_logs.get(job_id, [])
                while sent < len(logs):
                    ev, data = logs[sent]
                    sent += 1
                    if lang and "lang" in data and data["lang"] != lang:
                        continue
                    yield {"event": ev, "data": json.dumps(data, ensure_ascii=False)}
                    if ev in ("job_completed", "error"):
                        return
                async with cond:
                    try:
                        await asyncio.wait_for(cond.wait(), timeout=15.0)
                    except asyncio.TimeoutError:
                        yield {"event": "ping", "data": "{}"}

        return EventSourceResponse(gen())

    @app.get("/api/v1/jobs/{job_id}/source-pdf")
    async def get_source_pdf(job_id: str) -> FileResponse:
        ws = _get_ws(job_id)
        if not ws.source_ref_path.is_file():
            raise HTTPException(status_code=404, detail="source_ref.pdf not found")
        return FileResponse(ws.source_ref_path, media_type="application/pdf", filename="source_ref.pdf")

    @app.get("/api/v1/jobs/{job_id}/base-pdf")
    async def get_base_pdf(job_id: str, lang: Optional[str] = Query(None)) -> FileResponse:
        ws = _get_ws(job_id)
        if lang and ws.lang_ir_path(lang).is_file():
            ir = ws.load_lang_ir(lang)
            path = ws.active_clean_base_path(ir)
        else:
            path = ws.shared_clean_base_path
        if not path.is_file():
            raise HTTPException(status_code=404, detail="clean_base.pdf not found")
        return FileResponse(path, media_type="application/pdf", filename=path.name)

    @app.get("/api/v1/jobs/{job_id}/pages/{page_index}/image")
    async def get_page_image(
        job_id: str,
        page_index: int,
        variant: str = Query("source"),
        lang: Optional[str] = Query(None),
        scale: float = Query(1.5, ge=0.5, le=3.0),
    ) -> Response:
        ws = _get_ws(job_id)
        if variant == "base":
            if lang and ws.lang_ir_path(lang).is_file():
                ir = ws.load_lang_ir(lang)
                pdf_path = ws.active_clean_base_path(ir)
            else:
                pdf_path = ws.shared_clean_base_path
        else:
            pdf_path = ws.source_ref_path
        if not pdf_path.is_file():
            raise HTTPException(status_code=404, detail="PDF file not found")

        try:
            png_bytes = await asyncio.to_thread(
                render_page_png,
                pdf_path,
                page_index,
                scale,
                ws.root / "_render_cache",
            )
        except IndexError as exc:
            raise HTTPException(status_code=404, detail="Page index out of range") from exc
        return Response(content=png_bytes, media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/jobs/{job_id}/ir")
    async def get_ir(job_id: str, lang: Optional[str] = Query(None)) -> dict[str, Any]:
        ws = _get_ws(job_id)
        if lang and (job_id, lang) in live_irs:
            return serialize_ir_for_ui(live_irs[(job_id, lang)])
        if lang and ws.lang_ir_path(lang).is_file():
            return serialize_ir_for_ui(ws.load_lang_ir(lang))
        return serialize_ir_for_ui(ws.load_base_ir())

    @app.patch("/api/v1/jobs/{job_id}/ir")
    async def patch_ir(
        job_id: str,
        body: PatchIRRequest,
        lang: str = Query("zh"),
    ) -> dict[str, Any]:
        ws = _get_ws(job_id)
        live_irs.pop((job_id, lang), None)
        return await asyncio.to_thread(
            engine.patch_ir,
            ws.root,
            lang,
            body.ir_revision,
            body.blocks,
        )

    @app.post("/api/v1/jobs/{job_id}/blocks/{block_id}/retranslate")
    async def retranslate_block(
        job_id: str,
        block_id: str,
        body: RetranslateBlockRequest,
    ) -> dict[str, Any]:
        ws = _get_ws(job_id)
        live_irs.pop((job_id, body.lang), None)
        prov = build_provider(provider_name=body.provider, target_lang=body.lang, model=body.model)
        return await engine.retranslate_block_async(
            ws.root,
            body.lang,
            block_id,
            body.instruction,
            prov,
        )

    @app.post("/api/v1/jobs/{job_id}/pages/{page_index}/retranslate")
    async def retranslate_page(
        job_id: str,
        page_index: int,
        body: RetranslatePageRequest,
    ) -> dict[str, Any]:
        ws = _get_ws(job_id)
        live_irs.pop((job_id, body.lang), None)
        prov = build_provider(provider_name=body.provider, target_lang=body.lang, model=body.model)
        return await engine.retranslate_page_async(
            ws.root,
            body.lang,
            page_index,
            prov,
            instruction=body.instruction,
        )

    @app.get("/api/v1/jobs/{job_id}/glossary")
    async def get_glossary(job_id: str, lang: str = Query("zh")) -> dict[str, Any]:
        ws = _get_ws(job_id)
        if ws.lang_ir_path(lang).is_file():
            ir = ws.load_lang_ir(lang)
        else:
            ir = ws.load_base_ir()
        return {"lang": lang, "glossary": ir.doc_meta.glossary, "ir_revision": ir.ir_revision}

    @app.put("/api/v1/jobs/{job_id}/glossary")
    async def put_glossary(
        job_id: str,
        body: GlossaryUpdateRequest,
        lang: str = Query("zh"),
    ) -> dict[str, Any]:
        ws = _get_ws(job_id)
        live_irs.pop((job_id, lang), None)
        return await asyncio.to_thread(engine.update_glossary, ws.root, lang, body.glossary)

    @app.post("/api/v1/jobs/{job_id}/export")
    async def export_pdf(job_id: str, body: ExportRequest) -> dict[str, Any]:
        ws = _get_ws(job_id)
        fname = f"output_{body.lang}_{body.mode}.pdf"
        out_path = ws.root / fname
        await asyncio.to_thread(
            engine.render,
            ws.root,
            body.lang,
            out_path,
            mode=body.mode,
            slice_only=body.slice_only,
        )
        return {
            "filename": fname,
            "download_url": f"/api/v1/jobs/{job_id}/downloads/{fname}",
        }

    @app.get("/api/v1/jobs/{job_id}/downloads/{filename}")
    async def download_output(job_id: str, filename: str) -> FileResponse:
        ws = _get_ws(job_id)
        safe_name = Path(filename).name
        target = ws.root / safe_name
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Output file not found")
        return FileResponse(target, media_type="application/pdf", filename=safe_name)

    return app
