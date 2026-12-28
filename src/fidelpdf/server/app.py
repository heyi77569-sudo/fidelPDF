"""FastAPI + SSE server implementing ENGINE_PRD_v1.md §7.2 API contract."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from fidelpdf.canvas_ops import PageHistoryStore
from fidelpdf.errors import ERR_JOB_NOT_FOUND, FidelPDFError
from fidelpdf.fast_start import (
    build_placeholder_ir,
    inspect_source_pages_meta,
    run_fast_start_job_async,
)
from fidelpdf.ir.schema import PageIR
from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.passes.pass0_gatekeeper import run_pass0_gatekeeper
from fidelpdf.passes.pass9_writer import render_single_page_pdf
from fidelpdf.pdfium_guard import render_page_png
from fidelpdf.pipeline import (
    FidelPDFEngine,
    _extract_pdf_info,
    build_provider,
    parse_page_range,
    serialize_ir_for_ui,
)

_STATIC_DIR = Path(__file__).parent / "static"
_STATIC_INDEX = _STATIC_DIR / "index.html"
logger = logging.getLogger(__name__)

ENV_WORKSPACE_TTL_HOURS = "FIDELPDF_WORKSPACE_TTL_HOURS"
_DEFAULT_TTL_HOURS = 24.0
_TTL_SWEEP_INTERVAL_SECONDS = 3600.0


def _job_is_workspace(p: Path) -> bool:
    """A directory counts as a job when it holds a parsed IR or the uploaded PDF."""
    if not p.is_dir() or p.name.startswith("."):
        return False
    return (p / "base_ir.json").is_file() or (p / "upload.pdf").is_file()


def _job_langs(job_dir: Path) -> list[str]:
    """Languages that already have a derived `ir_{lang}.json` in this workspace."""
    out: list[str] = []
    for f in job_dir.glob("ir_*.json"):
        name = f.stem
        if name.startswith("ir_"):
            lang = name[3:]
            if lang and lang not in out:
                out.append(lang)
    return sorted(out)


def _job_meta(job_dir: Path) -> dict[str, Any]:
    """Summarize one workspace directory for the history sidebar."""
    page_count = 0
    src_lang = "auto"
    dst_lang: Optional[str] = None
    base_ir = job_dir / "base_ir.json"
    if base_ir.is_file():
        try:
            data = json.loads(base_ir.read_text(encoding="utf-8"))
            pages = data.get("pages") or []
            page_count = len(pages)
            meta = data.get("doc_meta") or {}
            src_lang = meta.get("source_lang") or "auto"
            dst_lang = meta.get("target_lang")
        except Exception:
            page_count = 0
    filename = "upload.pdf"
    upload = job_dir / "upload.pdf"
    if upload.is_file():
        filename = upload.name
    mtime = job_dir.stat().st_mtime
    return {
        "job_id": job_dir.name,
        "filename": filename,
        "page_count": page_count,
        "src_lang": src_lang,
        "dst_lang": dst_lang,
        "langs": _job_langs(job_dir),
        "created_at": round(mtime, 3),
        "updated_at": round(mtime, 3),
    }


def cleanup_expired_workspaces(ws_root: Path, ttl_hours: float) -> list[str]:
    """Physically delete job workspaces whose mtime is older than `ttl_hours`.

    Hidden entries and non-directories are always ignored, so the workspace root's own
    bookkeeping files survive. Returns the deleted job ids, sorted for deterministic logging.
    """
    root = Path(ws_root)
    if ttl_hours <= 0 or not root.is_dir():
        return []
    cutoff = time.time() - ttl_hours * 3600.0
    removed: list[str] = []
    for entry in sorted(root.iterdir()):
        if entry.name.startswith(".") or not entry.is_dir():
            continue
        try:
            mtime = entry.stat().st_mtime
        except OSError:
            continue
        if mtime >= cutoff:
            continue
        try:
            shutil.rmtree(entry)
            removed.append(entry.name)
        except OSError:
            continue
    return removed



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


class TranslateJobLangRequest(BaseModel):
    dst_lang: str = "zh"
    provider: str = "openai"
    model: Optional[str] = None
    glossary: Optional[dict[str, str]] = None
    force: bool = False


class SampleBgRequest(BaseModel):
    lang: str = "zh"
    apply: bool = True


class PageModeRequest(BaseModel):
    lang: str = "zh"
    bypass_original: bool = False


class MergeBlocksRequest(BaseModel):
    lang: str = "zh"
    block_ids: list[str] = Field(default_factory=list)
    retranslate: bool = True
    instruction: str = ""
    provider: str = "openai"
    model: Optional[str] = None


class SplitBlockRequest(BaseModel):
    lang: str = "zh"
    axis: str = "horizontal"
    split_pos_pt: Optional[float] = None
    cursor_index: Optional[int] = None
    retranslate: bool = False
    instruction: str = ""
    provider: str = "openai"
    model: Optional[str] = None


_PARSE_CACHE_VERSION = "v18"


def _compute_parse_key(
    pdf_bytes: bytes,
    src_lang: str,
    preset: str,
    pages: Optional[str],
    translate_images: bool,
) -> str:
    """Stable hash for reusing Pass 0-5 parsed artifacts across target languages."""
    h = hashlib.sha256()
    h.update(pdf_bytes)
    meta = json.dumps(
        [_PARSE_CACHE_VERSION, src_lang or "auto", preset or "general", pages or "", bool(translate_images)],
        separators=(",", ":"),
    ).encode("utf-8")
    h.update(b"\x00")
    h.update(meta)
    return h.hexdigest()[:24]


def _find_reusable_parse_workspace(
    ws_root: Path,
    parse_key: str,
    exclude_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Find newest existing workspace whose Pass 0-5 parse matches `parse_key`."""
    candidates: list[tuple[float, Path]] = []
    try:
        entries = list(ws_root.iterdir())
    except OSError:
        return None
    for entry in entries:
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if exclude_dir is not None and entry.resolve() == exclude_dir.resolve():
            continue
        meta_file = entry / "parse_meta.json"
        if not (
            meta_file.is_file()
            and (entry / "base_ir.json").is_file()
            and (entry / "clean_base.pdf").is_file()
            and (entry / "source_ref.pdf").is_file()
        ):
            continue
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            if meta.get("parse_key") == parse_key:
                candidates.append((entry.stat().st_mtime, entry))
        except Exception:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _clone_parsed_workspace(src_dir: Path, dst_dir: Path, new_job_id: str) -> Any:
    """Clone Pass 0-5 artifacts into a fresh job workspace so delete isolation is preserved."""
    for name in ("source_ref.pdf", "clean_base.pdf", "parse_meta.json"):
        sp = src_dir / name
        if sp.is_file():
            shutil.copy2(sp, dst_dir / name)
    for ov in src_dir.glob("seal_*.png"):
        shutil.copy2(ov, dst_dir / ov.name)
    src_ws = JobWorkspace(src_dir)
    base_ir = src_ws.load_base_ir()
    for p in base_ir.pages:
        for rel in p.foreground_overlays or []:
            sp = src_dir / rel
            if sp.is_file():
                dp = dst_dir / rel
                dp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(sp, dp)
    base_ir.job_id = new_job_id
    dst_ws = JobWorkspace(dst_dir)
    dst_ws.save_base_ir(base_ir)
    return base_ir


def _page_preview_signature(page_ir: PageIR, clean_base_path: Path) -> str:
    """Short content signature for caching a single-page true-PDF preview."""
    try:
        base_mtime = clean_base_path.stat().st_mtime_ns
    except OSError:
        base_mtime = 0
    payload = {
        "base_mtime": base_mtime,
        "bypass_orig": bool(getattr(page_ir, "page_bypass_original", False)),
        "fg": list(page_ir.foreground_overlays or []),
        "blocks": [
            [
                b.id,
                bool(b.locked),
                bool(getattr(b, "erased", False)),
                list(b.layout_bbox),
                b.dst_text,
                b.style.font_family,
                bool(b.style.is_bold),
                bool(b.style.is_italic),
                bool(getattr(b.style, "is_underline", False)),
                b.style.font_size,
                b.style.line_height,
                b.style.align,
                b.style.valign,
                list(b.style.color_rgb),
                list(b.style.bg_color_rgb) if b.style.bg_color_rgb else None,
                b.spans or [],
                bool(b.user_edited),
                b.rotation,
                b.typeset_result.fitted_font_size if b.typeset_result else None,
                b.typeset_result.fitted_line_height if b.typeset_result else None,
                b.typeset_result.horiz_scale if b.typeset_result else None,
                b.typeset_result.use_condensed if b.typeset_result else None,
                list(b.typeset_result.lines) if b.typeset_result else None,
            ]
            for b in page_ir.blocks
        ],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:16]


def _render_translated_preview_png(
    ws: JobWorkspace,
    clean_base_path: Path,
    page_copy: PageIR,
    lang: str,
    sig: str,
    scale: float,
) -> bytes:
    cache_dir = ws.root / "_render_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_lang = re.sub(r"[^A-Za-z0-9_-]+", "_", lang or "zh")
    preview_pdf = cache_dir / f"tr_{safe_lang}_p{page_copy.page_index}_{sig}.pdf"
    if not preview_pdf.is_file():
        render_single_page_pdf(clean_base_path, page_copy, preview_pdf)
        for old in cache_dir.glob(f"tr_{safe_lang}_p{page_copy.page_index}_*.pdf"):
            if old != preview_pdf:
                try:
                    old.unlink()
                except OSError:
                    pass
    return render_page_png(preview_pdf, 0, scale, cache_dir)


def create_app(workspace_root: Path | str = Path("./workspace")) -> FastAPI:
    ws_root = Path(workspace_root)
    ws_root.mkdir(parents=True, exist_ok=True)
    engine = FidelPDFEngine()

    # Per-(job_id, lang) SSE event history + condition for replay + live in-memory IR cache
    event_logs: dict[tuple[str, str], list[tuple[str, dict[str, Any]]]] = {}
    event_conds: dict[tuple[str, str], asyncio.Condition] = {}
    latest_job_lang: dict[str, str] = {}
    live_irs: dict[tuple[str, str], Any] = {}

    def _ttl_hours() -> float:
        raw = os.getenv(ENV_WORKSPACE_TTL_HOURS, str(_DEFAULT_TTL_HOURS))
        try:
            return float(raw)
        except (TypeError, ValueError):
            return _DEFAULT_TTL_HOURS

    def _reap_expired() -> list[str]:
        return cleanup_expired_workspaces(ws_root, _ttl_hours())

    @contextlib.asynccontextmanager
    async def _lifespan(_app: FastAPI):
        """Hourly 24h-TTL sweep of stale workspaces; `FIDELPDF_WORKSPACE_TTL_HOURS<=0` disables it."""
        stop = asyncio.Event()

        async def _sweeper() -> None:
            while not stop.is_set():
                try:
                    await asyncio.to_thread(_reap_expired)
                except Exception:
                    pass
                try:
                    await asyncio.wait_for(stop.wait(), timeout=_TTL_SWEEP_INTERVAL_SECONDS)
                except asyncio.TimeoutError:
                    continue

        task = asyncio.create_task(_sweeper()) if _ttl_hours() > 0 else None
        try:
            yield
        finally:
            stop.set()
            if task is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(task, timeout=5.0)

    app = FastAPI(title="FidelPDF Workbench API", version="1.2", lifespan=_lifespan)

    async def _notify_event(key: tuple[str, str]) -> None:
        cond = event_conds.get(key)
        if cond is not None:
            async with cond:
                cond.notify_all()

    def emit_event_now(job_id: str, lang: str, ev: str, data: dict[str, Any]) -> None:
        key = (job_id, lang)
        event_logs.setdefault(key, []).append((ev, data))
        asyncio.create_task(_notify_event(key))

    async def push_event(job_id: str, lang: str, ev: str, data: dict[str, Any]) -> None:
        key = (job_id, lang)
        event_logs.setdefault(key, []).append((ev, data))
        await _notify_event(key)

    def _start_bg_translate(
        job_id: str,
        job_dir: Path,
        dst_lang: str,
        provider_name: str,
        model: Optional[str],
        user_gloss: Optional[dict[str, str]],
    ) -> None:
        key = (job_id, dst_lang)
        event_logs[key] = []
        event_conds[key] = asyncio.Condition()
        latest_job_lang[job_id] = dst_lang

        async def _run() -> None:
            try:
                prov = build_provider(provider_name=provider_name, target_lang=dst_lang, model=model)
                await engine.translate_lang_async(
                    job_dir,
                    dst_lang,
                    prov,
                    user_glossary=user_gloss,
                    on_event=lambda ev, data: emit_event_now(job_id, dst_lang, ev, data),
                    on_ir_init=lambda ir_obj: live_irs.__setitem__(key, ir_obj),
                )
                live_irs.pop(key, None)
                await push_event(job_id, dst_lang, "job_completed", {"job_id": job_id, "lang": dst_lang})
            except Exception as exc:
                logger.exception("Background translate failed for %s (%s)", job_id, dst_lang)
                live_irs.pop(key, None)
                await push_event(job_id, dst_lang, "error", {"message": str(exc), "lang": dst_lang})

        asyncio.create_task(_run())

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

    @app.get("/static/{asset_path:path}")
    async def static_asset(asset_path: str) -> FileResponse:
        root_resolved = _STATIC_DIR.resolve()
        candidate = (root_resolved / asset_path).resolve()
        if not str(candidate).startswith(str(root_resolved)) or not candidate.is_file():
            raise HTTPException(status_code=404, detail="Static asset not found")
        return FileResponse(candidate, headers={"Cache-Control": "no-cache"})

    @app.get("/api/v1/jobs")
    async def list_jobs() -> dict[str, Any]:
        """List historical job workspaces, newest activity first."""
        jobs: list[dict[str, Any]] = []
        try:
            for entry in ws_root.iterdir():
                if not _job_is_workspace(entry):
                    continue
                jobs.append(_job_meta(entry))
        except OSError:
            jobs = []
        jobs.sort(key=lambda j: j["updated_at"], reverse=True)
        return {"jobs": jobs}

    @app.delete("/api/v1/jobs/{job_id}")
    async def delete_job(job_id: str) -> dict[str, Any]:
        """Shred one workspace directory and purge every in-memory trace of it."""
        ws = _get_ws(job_id)
        target = ws.root
        if not target.is_dir():
            raise FidelPDFError(ERR_JOB_NOT_FOUND, f"Job {job_id} not found", 404)
        await asyncio.to_thread(shutil.rmtree, target, True)
        for key in [k for k in event_logs if k[0] == job_id]:
            event_logs.pop(key, None)
        for key in [k for k in event_conds if k[0] == job_id]:
            event_conds.pop(key, None)
        for key in [k for k in live_irs if k[0] == job_id]:
            live_irs.pop(key, None)
        latest_job_lang.pop(job_id, None)
        return {"deleted": job_id, "existed": True}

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
        translate_images: bool = Form(False),
        force_reparse: bool = Form(False),
        async_parse: bool = Form(False),
        fast_first_pages: int = Form(3),
    ) -> dict[str, Any]:
        job_id = f"job_{uuid.uuid4().hex[:10]}"
        job_dir = ws_root / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        input_path = job_dir / "upload.pdf"
        content = await file.read()
        input_path.write_bytes(content)

        user_gloss = json.loads(glossary_json) if glossary_json else None
        key = (job_id, dst_lang)
        event_logs[key] = []
        event_conds[key] = asyncio.Condition()
        latest_job_lang[job_id] = dst_lang
        loop = asyncio.get_running_loop()

        def sync_emit(ev: str, data: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(lambda: asyncio.create_task(push_event(job_id, dst_lang, ev, data)))

        parse_key = _compute_parse_key(content, src_lang, preset, pages, translate_images)
        reused_src = None if force_reparse else _find_reusable_parse_workspace(ws_root, parse_key, exclude_dir=job_dir)
        reused_base = False
        if async_parse:
            ws_obj = JobWorkspace(job_dir)
            if reused_src is not None:
                base_ir = await asyncio.to_thread(_clone_parsed_workspace, reused_src, job_dir, job_id)
                reused_base = True
                page_count = base_ir.doc_meta.page_count
                pages_meta = [
                    {
                        "page_index": p.page_index,
                        "width": p.width,
                        "height": p.height,
                        "page_type": p.preflight.page_type,
                    }
                    for p in base_ir.pages
                ]
                doc_preflight = base_ir.doc_meta.preflight
                outlines = base_ir.outlines
                skeleton_pages = [p.model_copy(deep=True) for p in base_ir.pages]
                will_fast_start = False
            else:
                doc_preflight, outlines, page_count = await asyncio.to_thread(
                    run_pass0_gatekeeper, input_path, ws_obj
                )
                pages_meta, skeleton_pages = await asyncio.to_thread(
                    inspect_source_pages_meta, ws_obj.source_ref_path
                )
                pdf_info = await asyncio.to_thread(_extract_pdf_info, ws_obj.source_ref_path)
                live_irs[key] = build_placeholder_ir(
                    job_id,
                    src_lang,
                    dst_lang,
                    preset,
                    doc_preflight,
                    outlines,
                    [p.model_copy(deep=True) for p in skeleton_pages],
                    pdf_info,
                    user_gloss,
                )
                t_pages = parse_page_range(pages, page_count)
                active_cnt = len(t_pages) if t_pages is not None else page_count
                will_fast_start = fast_first_pages > 0 and active_cnt > fast_first_pages

            async def _run_async_pipeline() -> None:
                try:
                    prov = build_provider(provider_name=provider, target_lang=dst_lang, model=model)
                    await run_fast_start_job_async(
                        engine,
                        ws_obj,
                        job_id=job_id,
                        src_lang=src_lang,
                        dst_lang=dst_lang,
                        preset=preset,
                        pages_spec=pages,
                        provider=prov,
                        doc_preflight=doc_preflight,
                        outlines=outlines,
                        skeleton_pages=skeleton_pages,
                        user_glossary=user_gloss,
                        translate_images=translate_images,
                        reused_base=reused_base,
                        fast_first_pages=fast_first_pages,
                        parse_key=parse_key,
                        original_filename=file.filename or "upload.pdf",
                        on_event=lambda ev, data: emit_event_now(job_id, dst_lang, ev, data),
                        on_ir_init=lambda ir_obj: live_irs.__setitem__(key, ir_obj),
                    )
                    live_irs.pop(key, None)
                    await push_event(job_id, dst_lang, "job_completed", {"job_id": job_id, "lang": dst_lang})
                except Exception as exc:
                    logger.exception("Async fast-start pipeline failed for %s (%s)", job_id, dst_lang)
                    live_irs.pop(key, None)
                    await push_event(job_id, dst_lang, "error", {"message": str(exc), "lang": dst_lang})

            asyncio.create_task(_run_async_pipeline())
            return {
                "job_id": job_id,
                "page_count": page_count,
                "dst_lang": dst_lang,
                "reused_base": reused_base,
                "async_parse": True,
                "fast_start": will_fast_start,
                "pages_meta": pages_meta,
            }

        if reused_src is not None:
            base_ir = await asyncio.to_thread(_clone_parsed_workspace, reused_src, job_dir, job_id)
            reused_base = True
        else:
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
                translate_images=translate_images,
            )
            meta_payload = {
                "parse_key": parse_key,
                "original_filename": file.filename or "upload.pdf",
                "translate_images": bool(translate_images),
            }
            (job_dir / "parse_meta.json").write_text(
                json.dumps(meta_payload, ensure_ascii=False), encoding="utf-8"
            )

        _start_bg_translate(job_id, job_dir, dst_lang, provider, model, user_gloss)
        return {
            "job_id": job_id,
            "page_count": base_ir.doc_meta.page_count,
            "dst_lang": dst_lang,
            "reused_base": reused_base,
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

    @app.post("/api/v1/jobs/{job_id}/translate")
    async def translate_job_lang(job_id: str, body: TranslateJobLangRequest) -> dict[str, Any]:
        """Translate an already-parsed job into another language without re-running Pass 0-5."""
        ws = _get_ws(job_id)
        if not ws.base_ir_path.is_file() or not ws.shared_clean_base_path.is_file():
            raise HTTPException(status_code=404, detail="Parsed base_ir.json or clean_base.pdf not found")
        base_ir = ws.load_base_ir()
        pages_meta = [
            {
                "page_index": p.page_index,
                "width": p.width,
                "height": p.height,
                "page_type": p.preflight.page_type,
            }
            for p in base_ir.pages
        ]
        if not body.force and ws.lang_ir_path(body.dst_lang).is_file():
            return {
                "job_id": job_id,
                "dst_lang": body.dst_lang,
                "cached": True,
                "reused_base": True,
                "page_count": base_ir.doc_meta.page_count,
                "pages_meta": pages_meta,
            }
        _start_bg_translate(job_id, ws.root, body.dst_lang, body.provider, body.model, body.glossary)
        return {
            "job_id": job_id,
            "dst_lang": body.dst_lang,
            "cached": False,
            "reused_base": True,
            "page_count": base_ir.doc_meta.page_count,
            "pages_meta": pages_meta,
        }

    @app.get("/api/v1/jobs/{job_id}/events")
    async def job_events(job_id: str, lang: Optional[str] = Query(None)) -> EventSourceResponse:
        _get_ws(job_id)
        use_lang = lang or latest_job_lang.get(job_id) or "zh"
        ev_key = (job_id, use_lang)

        async def gen():
            sent = 0
            cond = event_conds.setdefault(ev_key, asyncio.Condition())
            while True:
                logs = event_logs.get(ev_key, [])
                while sent < len(logs):
                    ev, data = logs[sent]
                    sent += 1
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
        if variant == "translated":
            active_lang = lang or "zh"
            ir = None
            if (job_id, active_lang) in live_irs:
                ir = live_irs[(job_id, active_lang)]
            elif ws.lang_ir_path(active_lang).is_file():
                ir = ws.load_lang_ir(active_lang)
            if ir is None:
                pdf_path = ws.shared_clean_base_path
                if not pdf_path.is_file():
                    raise HTTPException(status_code=404, detail="PDF file not found")
            else:
                page_ir = next((p for p in ir.pages if p.page_index == page_index), None)
                if page_ir is None:
                    raise HTTPException(status_code=404, detail="Page index out of range")
                if getattr(page_ir, "page_bypass_original", False):
                    pdf_path = ws.source_ref_path
                else:
                    clean_base_path = ws.active_clean_base_path(ir)
                    if not clean_base_path.is_file():
                        clean_base_path = ws.shared_clean_base_path
                    if not clean_base_path.is_file():
                        if (job_id, active_lang) in live_irs and ws.source_ref_path.is_file():
                            pdf_path = ws.source_ref_path
                            has_content = False
                        else:
                            raise HTTPException(status_code=404, detail="PDF file not found")
                    else:
                        has_content = any(
                            (not b.locked and not getattr(b, "erased", False) and b.typeset_result is not None)
                            for b in page_ir.blocks
                        ) or bool(page_ir.foreground_overlays)
                    if has_content and page_ir.preflight.route_channel in ("native_vector", "ocr_inpainted"):
                        page_copy = page_ir.model_copy(deep=True)
                        sig = _page_preview_signature(page_copy, clean_base_path)
                        try:
                            png_bytes = await asyncio.to_thread(
                                _render_translated_preview_png,
                                ws,
                                clean_base_path,
                                page_copy,
                                active_lang,
                                sig,
                                scale,
                            )
                        except IndexError as exc:
                            raise HTTPException(status_code=404, detail="Page index out of range") from exc
                        return Response(content=png_bytes, media_type="image/png", headers={"Cache-Control": "no-store"})
                    if clean_base_path.is_file():
                        pdf_path = clean_base_path
        elif variant == "base":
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
            out = serialize_ir_for_ui(live_irs[(job_id, lang)])
            out["history"] = PageHistoryStore(ws, lang).meta()
            return out
        if lang and ws.lang_ir_path(lang).is_file():
            out = serialize_ir_for_ui(ws.load_lang_ir(lang))
            out["history"] = PageHistoryStore(ws, lang).meta()
            return out
        return serialize_ir_for_ui(ws.load_base_ir())

    @app.post("/api/v1/jobs/{job_id}/history/undo")
    async def history_undo(job_id: str, lang: str = Query("zh")) -> dict[str, Any]:
        ws = _get_ws(job_id)
        live_irs.pop((job_id, lang), None)
        return await asyncio.to_thread(engine.history_step, ws.root, lang, "undo")

    @app.post("/api/v1/jobs/{job_id}/history/redo")
    async def history_redo(job_id: str, lang: str = Query("zh")) -> dict[str, Any]:
        ws = _get_ws(job_id)
        live_irs.pop((job_id, lang), None)
        return await asyncio.to_thread(engine.history_step, ws.root, lang, "redo")

    @app.post("/api/v1/jobs/{job_id}/blocks/{block_id}/sample-bg")
    async def sample_block_bg(job_id: str, block_id: str, body: SampleBgRequest) -> dict[str, Any]:
        ws = _get_ws(job_id)
        live_irs.pop((job_id, body.lang), None)
        return await asyncio.to_thread(engine.sample_block_bg, ws.root, body.lang, block_id, body.apply)

    @app.post("/api/v1/jobs/{job_id}/pages/{page_index}/mode")
    async def set_page_mode(job_id: str, page_index: int, body: PageModeRequest) -> dict[str, Any]:
        ws = _get_ws(job_id)
        live_irs.pop((job_id, body.lang), None)
        return await asyncio.to_thread(engine.set_page_mode, ws.root, body.lang, page_index, body.bypass_original)

    @app.post("/api/v1/jobs/{job_id}/pages/{page_index}/blocks/merge")
    async def merge_blocks(job_id: str, page_index: int, body: MergeBlocksRequest) -> dict[str, Any]:
        ws = _get_ws(job_id)
        live_irs.pop((job_id, body.lang), None)
        prov = build_provider(provider_name=body.provider, target_lang=body.lang, model=body.model) if body.retranslate else None
        return await engine.merge_blocks_async(
            ws.root,
            body.lang,
            page_index,
            body.block_ids,
            retranslate=body.retranslate,
            instruction=body.instruction,
            provider=prov,
        )

    @app.post("/api/v1/jobs/{job_id}/blocks/{block_id}/split")
    async def split_block(job_id: str, block_id: str, body: SplitBlockRequest) -> dict[str, Any]:
        ws = _get_ws(job_id)
        live_irs.pop((job_id, body.lang), None)
        prov = build_provider(provider_name=body.provider, target_lang=body.lang, model=body.model) if body.retranslate else None
        return await engine.split_block_async(
            ws.root,
            body.lang,
            block_id,
            axis=body.axis,
            split_pos_pt=body.split_pos_pt,
            cursor_index=body.cursor_index,
            retranslate=body.retranslate,
            instruction=body.instruction,
            provider=prov,
        )

    @app.patch("/api/v1/jobs/{job_id}/ir")
    async def patch_ir(
        job_id: str,
        body: PatchIRRequest,
        lang: str = Query("zh"),
    ) -> dict[str, Any]:
        ws = _get_ws(job_id)
        if not ws.lang_ir_path(lang).is_file() and (job_id, lang) in live_irs:
            raise FidelPDFError("ERR_JOB_IN_PROGRESS", "Remaining pages are still being finalized; retry shortly", 409)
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
