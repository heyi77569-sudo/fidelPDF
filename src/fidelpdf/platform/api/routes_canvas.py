"""Authenticated live-canvas editing routes bridging Workbench UI to the minimal core engine."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from fidelpdf.canvas_ops import PageHistoryStore
from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.pipeline import FidelPDFEngine, build_provider, serialize_ir_for_ui
from fidelpdf.platform.api.deps import get_container
from fidelpdf.platform.api.routes_jobs import _load_owned_job, _parse_job_uuid
from fidelpdf.platform.protocols import PlatformError

router = APIRouter(prefix="/api/v1/jobs", tags=["canvas"])
_ENGINE = FidelPDFEngine()


class PatchIRRequest(BaseModel):
    ir_revision: int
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


class SampleBgRequest(BaseModel):
    lang: str = "zh"
    apply: bool = True


class GlossaryUpdateRequest(BaseModel):
    glossary: dict[str, str] = Field(default_factory=dict)


class TranslateLangRequest(BaseModel):
    dst_lang: str = "zh"
    provider: str = "openai"
    model: Optional[str] = None


async def _resolve_workspace(request: Request, job_id: str) -> tuple[dict[str, Any], JobWorkspace]:
    jid = _parse_job_uuid(job_id)
    job = await _load_owned_job(request, jid)
    if job["purged_at"] is not None:
        raise PlatformError("Document has been physically shredded", status_code=410)
    ws_root = get_container(request).settings.workspace_root / str(job["workspace_relpath"])
    ws_root.mkdir(parents=True, exist_ok=True)
    return job, JobWorkspace(ws_root)


@router.get("/{job_id}/ir")
async def get_job_ir(job_id: str, request: Request, lang: Optional[str] = Query(None)) -> dict[str, Any]:
    job, ws = await _resolve_workspace(request, job_id)
    target_lang = lang or str(job.get("dst_lang") or "zh")
    if ws.lang_ir_path(target_lang).is_file():
        out = serialize_ir_for_ui(ws.load_lang_ir(target_lang))
        out["history"] = PageHistoryStore(ws, target_lang).meta()
        return out
    if ws.base_ir_path.is_file():
        return serialize_ir_for_ui(ws.load_base_ir())
    raise PlatformError("IR not ready yet", status_code=404)


@router.patch("/{job_id}/ir")
async def patch_job_ir(
    job_id: str, body: PatchIRRequest, request: Request, lang: str = Query("zh")
) -> dict[str, Any]:
    _, ws = await _resolve_workspace(request, job_id)
    if not ws.lang_ir_path(lang).is_file():
        raise PlatformError("Translation still in progress; retry shortly", status_code=409)
    return await asyncio.to_thread(_ENGINE.patch_ir, ws.root, lang, body.ir_revision, body.blocks)


@router.post("/{job_id}/history/undo")
async def undo_job_history(job_id: str, request: Request, lang: str = Query("zh")) -> dict[str, Any]:
    _, ws = await _resolve_workspace(request, job_id)
    return await asyncio.to_thread(_ENGINE.history_step, ws.root, lang, "undo")


@router.post("/{job_id}/history/redo")
async def redo_job_history(job_id: str, request: Request, lang: str = Query("zh")) -> dict[str, Any]:
    _, ws = await _resolve_workspace(request, job_id)
    return await asyncio.to_thread(_ENGINE.history_step, ws.root, lang, "redo")


@router.post("/{job_id}/blocks/{block_id}/sample-bg")
async def sample_job_block_bg(
    job_id: str, block_id: str, body: SampleBgRequest, request: Request
) -> dict[str, Any]:
    _, ws = await _resolve_workspace(request, job_id)
    return await asyncio.to_thread(_ENGINE.sample_block_bg, ws.root, body.lang, block_id, body.apply)


@router.post("/{job_id}/blocks/{block_id}/retranslate")
async def retranslate_job_block(
    job_id: str, block_id: str, body: RetranslateBlockRequest, request: Request
) -> dict[str, Any]:
    _, ws = await _resolve_workspace(request, job_id)
    if not ws.lang_ir_path(body.lang).is_file():
        raise PlatformError(f"Language '{body.lang}' is still translating; please retry once ready", status_code=409)
    prov = build_provider(provider_name=body.provider, target_lang=body.lang, model=body.model)
    return await _ENGINE.retranslate_block_async(ws.root, body.lang, block_id, body.instruction, prov)


@router.post("/{job_id}/pages/{page_index}/retranslate")
async def retranslate_job_page(
    job_id: str, page_index: int, body: RetranslatePageRequest, request: Request
) -> dict[str, Any]:
    _, ws = await _resolve_workspace(request, job_id)
    if not ws.lang_ir_path(body.lang).is_file():
        raise PlatformError(f"Language '{body.lang}' is still translating; please retry once ready", status_code=409)
    prov = build_provider(provider_name=body.provider, target_lang=body.lang, model=body.model)
    return await _ENGINE.retranslate_page_async(ws.root, body.lang, page_index, prov, instruction=body.instruction)


@router.get("/{job_id}/glossary")
async def get_job_glossary(job_id: str, request: Request, lang: str = Query("zh")) -> dict[str, Any]:
    _, ws = await _resolve_workspace(request, job_id)
    if ws.lang_ir_path(lang).is_file():
        ir = ws.load_lang_ir(lang)
    elif ws.base_ir_path.is_file():
        ir = ws.load_base_ir()
    else:
        return {"lang": lang, "glossary": {}, "ir_revision": 0}
    return {"lang": lang, "glossary": ir.doc_meta.glossary, "ir_revision": ir.ir_revision}


@router.put("/{job_id}/glossary")
async def put_job_glossary(
    job_id: str, body: GlossaryUpdateRequest, request: Request, lang: str = Query("zh")
) -> dict[str, Any]:
    _, ws = await _resolve_workspace(request, job_id)
    return await asyncio.to_thread(_ENGINE.update_glossary, ws.root, lang, body.glossary)


@router.post("/{job_id}/translate")
async def translate_job_other_lang(
    job_id: str, body: TranslateLangRequest, request: Request
) -> dict[str, Any]:
    job, ws = await _resolve_workspace(request, job_id)
    jid = _parse_job_uuid(job_id)
    if ws.lang_ir_path(body.dst_lang).is_file():
        return {"job_id": str(jid), "cached": True, "page_count": int(job.get("page_count") or 0)}
    container = get_container(request)
    task_id = await container.queue.enqueue(
        queue_name="fast_preview",
        job_id=jid,
        task_type=f"translate_lang:{body.dst_lang}",
        required_capability="cpu_fast",
        priority=100,
        payload={
            "workspace_relpath": str(job["workspace_relpath"]),
            "dst_lang": body.dst_lang,
            "src_lang": str(job.get("src_lang") or "auto"),
            "preset": str(job.get("preset") or "general"),
            "translate_images": bool(job.get("translate_images")),
        },
    )
    return {"job_id": str(jid), "task_id": task_id, "cached": False, "page_count": int(job.get("page_count") or 1)}


@router.get("/{job_id}/downloads/{filename}")
async def download_job_pdf(job_id: str, filename: str, request: Request) -> FileResponse:
    _, ws = await _resolve_workspace(request, job_id)
    safe_name = Path(filename).name
    target = ws.root / safe_name
    if not target.is_file():
        raise PlatformError("Exported PDF not found", status_code=404)
    return FileResponse(target, media_type="application/pdf", filename=safe_name)
