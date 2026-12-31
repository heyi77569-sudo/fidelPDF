"""Commercial Jobs API: upload admission, 24h dedup, page-range unlock, watermarked preview, SSE, shred."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel
from sqlalchemy import text
from sse_starlette.sse import EventSourceResponse

from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.pipeline import FidelPDFEngine, parse_page_range
from fidelpdf.platform.adapters.storage import run_artifact_key
from fidelpdf.platform.api.deps import (
    GUEST_COOKIE,
    client_ip_hash,
    get_container,
    get_optional_claims,
    parse_guest_id,
    require_user,
)
from fidelpdf.platform.ids import new_uuid7
from fidelpdf.platform.pricing import recommend_sku_for_deficit
from fidelpdf.platform.protocols import AuthTokenClaims, InsufficientCreditsError, PlatformError
from fidelpdf.platform.services.preview_render import (
    preinspect_local_pdf,
    render_live_page_png,
    slice_pdf_to_unlocked_pages,
)
from fidelpdf.platform.services.watermark import stamp_preview_watermark
from fidelpdf.platform.worker.shredder import shred_job_artifacts

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])
_EXPORT_ENGINE = FidelPDFEngine()

MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB hard cap (01_PRODUCT_DESIGN.md §2.3)


class UnlockRequest(BaseModel):
    page_range: Optional[str] = None


class ExportRequest(BaseModel):
    lang: Optional[str] = None
    mode: str = "mono"
    slice_only: bool = False


def _count_pdf_pages_fast(pdf_path: Path) -> int:
    try:
        import pikepdf

        with pikepdf.open(pdf_path) as pdf:
            return len(pdf.pages)
    except Exception:
        return 0


def _parse_job_uuid(job_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(job_id)
    except ValueError as exc:
        raise PlatformError("Invalid job_id", status_code=400) from exc


async def _load_owned_job(request: Request, job_id: uuid.UUID) -> dict[str, Any]:
    container = get_container(request)
    claims = get_optional_claims(request)
    guest_id = parse_guest_id(request)
    async with container.db.session() as sess:
        row = (
            await sess.execute(
                text("SELECT * FROM jobs WHERE id = :jid"),
                {"jid": job_id},
            )
        ).mappings().first()
    if row is None:
        raise PlatformError("Job not found", status_code=404)
    owner_uid = row["owner_user_id"]
    if owner_uid is not None:
        if claims is None or (claims.user_id != owner_uid and claims.role != "admin"):
            raise PlatformError("Forbidden", status_code=403)
    else:
        if guest_id is None or row["guest_id"] != guest_id:
            if claims is None or claims.role != "admin":
                raise PlatformError("Forbidden", status_code=403)
    return dict(row)


@router.get("")
async def list_jobs(request: Request) -> dict[str, Any]:
    """Lists user/guest jobs including greyed-out `status='purged'` rows for billing reconciliation."""
    container = get_container(request)
    claims = get_optional_claims(request)
    guest_id = parse_guest_id(request)
    if claims is None and guest_id is None:
        return {"jobs": []}

    async with container.db.session() as sess:
        if claims is not None:
            rows = (
                await sess.execute(
                    text(
                        """
                        SELECT id, filename, dst_lang, page_count, estimated_credits, charged_credits,
                               status, unlocked_at, expires_at, purged_at, created_at
                        FROM jobs WHERE owner_user_id = :uid
                        ORDER BY created_at DESC LIMIT 50
                        """
                    ),
                    {"uid": claims.user_id},
                )
            ).mappings().all()
        else:
            rows = (
                await sess.execute(
                    text(
                        """
                        SELECT id, filename, dst_lang, page_count, estimated_credits, charged_credits,
                               status, unlocked_at, expires_at, purged_at, created_at
                        FROM jobs WHERE owner_user_id IS NULL AND guest_id = :gid
                        ORDER BY created_at DESC LIMIT 20
                        """
                    ),
                    {"gid": guest_id},
                )
            ).mappings().all()
    jobs_out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["job_id"] = str(item["id"])
        item["src_lang"] = item.get("src_lang") or "auto"
        item["langs"] = [str(item["dst_lang"])] if item.get("dst_lang") else []
        created = item.get("created_at")
        item["updated_at"] = created.timestamp() if hasattr(created, "timestamp") else 0.0
        jobs_out.append(item)
    return {"jobs": jobs_out}


async def check_queue_admission(container: Any, claims: Optional[AuthTokenClaims]) -> None:
    """Enforce global queue backpressure (503) and per-user concurrent job cap (429)."""
    async with container.db.session() as sess:
        active_depth = int(
            (
                await sess.execute(
                    text("SELECT COUNT(*) FROM task_queue WHERE status IN ('queued','running')")
                )
            ).scalar_one_or_none()
            or 0
        )
        if active_depth >= container.settings.max_queue_depth:
            raise PlatformError(
                "Translation queue is currently busy; please retry shortly.",
                status_code=503,
                code="ERR_QUEUE_FULL",
            )
        if claims is not None and claims.role != "admin":
            user_active = int(
                (
                    await sess.execute(
                        text(
                            """
                            SELECT COUNT(*) FROM task_queue t
                            JOIN jobs j ON j.id = t.job_id
                            WHERE j.owner_user_id = :uid AND t.status IN ('queued','running')
                            """
                        ),
                        {"uid": claims.user_id},
                    )
                ).scalar_one_or_none()
                or 0
            )
            if user_active >= container.settings.user_max_concurrent_jobs:
                raise PlatformError(
                    f"Concurrent job limit reached ({container.settings.user_max_concurrent_jobs}). Wait for an active job to finish.",
                    status_code=429,
                    code="ERR_CONCURRENT_LIMIT",
                )


async def finalize_pdf_upload(
    *,
    container: Any,
    response: Response,
    claims: Optional[AuthTokenClaims],
    guest_id: Optional[uuid.UUID],
    ip_h: str,
    tmp_path: Path,
    filename: str,
    total_size: int,
    file_sha: str,
    dst_lang: str,
    src_lang: str,
    preset: str,
    translate_images: bool,
    source_slug: Optional[str],
) -> dict[str, Any]:
    """Shared finalizer for direct upload & chunked upload completion (rate limit, 24h dedup, page cap, DB + enqueue)."""
    if claims is None:
        if guest_id is None:
            guest_id = new_uuid7()
            response.set_cookie(GUEST_COOKIE, str(guest_id), httponly=True, samesite="lax", max_age=86400 * 7)
        await container.rate_limiter.check_guest_preview_limit(
            guest_id=guest_id,
            client_ip_hash=ip_h,
            limit=container.settings.guest_daily_preview_limit,
        )
    else:
        async with container.db.session() as sess:
            dup = (
                await sess.execute(
                    text(
                        """
                        SELECT id, status, page_count, charged_credits
                        FROM jobs
                        WHERE owner_user_id = :uid AND file_sha256 = :sha
                          AND dst_lang = :dst AND translate_images = :timg
                          AND unlocked_at IS NOT NULL AND purged_at IS NULL AND expires_at > now()
                        ORDER BY created_at DESC LIMIT 1
                        """
                    ),
                    {"uid": claims.user_id, "sha": file_sha, "dst": dst_lang, "timg": bool(translate_images)},
                )
            ).mappings().first()
        if dup is not None:
            return {
                "job_id": str(dup["id"]),
                "status": str(dup["status"]),
                "deduplicated": True,
                "message": "Already unlocked within 24h; redirected with 0 extra credits",
            }

    fast_pages = await asyncio.to_thread(_count_pdf_pages_fast, tmp_path)
    if fast_pages > container.settings.max_pdf_pages:
        raise PlatformError(
            f"PDF has {fast_pages} pages, exceeding the {container.settings.max_pdf_pages}-page limit",
            status_code=400,
            code="ERR_TOO_MANY_PAGES",
        )

    job_id = new_uuid7()
    ws_rel = f"job_{job_id.hex}"
    await container.storage.put_file(f"{ws_rel}/upload.pdf", tmp_path, content_type="application/pdf")

    ws_dir = container.settings.workspace_root / ws_rel
    pages_meta = (
        await asyncio.to_thread(
            preinspect_local_pdf, ws_dir, dst_lang=dst_lang, src_lang=src_lang, preset=preset
        )
        if ws_dir.is_dir()
        else []
    )
    page_count = len(pages_meta) or fast_pages
    if page_count > container.settings.max_pdf_pages:
        await container.storage.delete_prefix(ws_rel)
        raise PlatformError(
            f"PDF has {page_count} pages, exceeding the {container.settings.max_pdf_pages}-page limit",
            status_code=400,
            code="ERR_TOO_MANY_PAGES",
        )
    default_cost = 2 if translate_images else 1
    est_credits = page_count * default_cost

    async with container.db.session() as sess:
        async with sess.begin():
            await sess.execute(
                text(
                    """
                    INSERT INTO jobs
                        (id, owner_user_id, guest_id, client_ip_hash, source_slug, filename,
                         file_sha256, file_size_bytes, page_count, estimated_credits, src_lang, dst_lang, preset,
                         translate_images, workspace_relpath)
                    VALUES (:id, :uid, :gid, :iph, :slug, :fn, :sha, :sz, :pc, :ec, :src, :dst, :pr, :timg, :ws)
                    """
                ),
                {
                    "id": job_id,
                    "uid": claims.user_id if claims else None,
                    "gid": guest_id if claims is None else None,
                    "iph": ip_h,
                    "slug": source_slug,
                    "fn": (filename or "upload.pdf")[:255],
                    "sha": file_sha,
                    "sz": total_size,
                    "pc": page_count,
                    "ec": est_credits,
                    "src": src_lang,
                    "dst": dst_lang,
                    "pr": preset,
                    "timg": bool(translate_images),
                    "ws": ws_rel,
                },
            )
            for m in pages_meta:
                await sess.execute(
                    text(
                        """
                        INSERT INTO job_pages (job_id, page_index, route_channel, credit_cost, unlocked)
                        VALUES (:jid, :pidx, :ch, :cost, FALSE)
                        ON CONFLICT (job_id, page_index) DO NOTHING
                        """
                    ),
                    {
                        "jid": job_id,
                        "pidx": int(m["page_index"]),
                        "ch": "ocr_inpainted" if translate_images else "native_vector",
                        "cost": default_cost,
                    },
                )

    task_id = await container.queue.enqueue(
        queue_name="fast_preview",
        job_id=job_id,
        task_type="preview_3p",
        required_capability="cpu_fast",
        priority=100,
        payload={
            "workspace_relpath": ws_rel,
            "dst_lang": dst_lang,
            "src_lang": src_lang,
            "preset": preset,
            "translate_images": bool(translate_images),
        },
    )
    return {
        "job_id": str(job_id),
        "task_id": task_id,
        "status": "queued",
        "deduplicated": False,
        "page_count": page_count,
        "pages_meta": pages_meta,
        "fast_start": page_count > 3,
        "reused_base": False,
    }


@router.post("")
async def create_job(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    dst_lang: str = Form("zh"),
    src_lang: str = Form("auto"),
    preset: str = Form("general"),
    translate_images: bool = Form(False),
    source_slug: Optional[str] = Form(None),
) -> dict[str, Any]:
    container = get_container(request)
    max_bytes = max(1, int(container.settings.max_upload_mb)) * 1024 * 1024
    claims = get_optional_claims(request)
    guest_id = parse_guest_id(request)
    ip_h = client_ip_hash(request)

    await check_queue_admission(container, claims)

    # Stream upload in 1MB chunks to disk (O(1) RAM even for 200MB-500MB large PDFs)
    hasher = hashlib.sha256()
    total_size = 0
    header_buf = bytearray()
    tmp_fd, tmp_name = tempfile.mkstemp(prefix="fidel_up_", suffix=".pdf")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as out_fh:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > max_bytes:
                    raise PlatformError(
                        f"File exceeds {container.settings.max_upload_mb} MB limit",
                        status_code=413,
                        code="ERR_FILE_TOO_LARGE",
                    )
                if len(header_buf) < 1024:
                    header_buf.extend(chunk[: 1024 - len(header_buf)])
                hasher.update(chunk)
                out_fh.write(chunk)
        if total_size < 5 or not bytes(header_buf).lstrip().startswith(b"%PDF-"):
            raise PlatformError("Invalid PDF file header", status_code=400, code="ERR_INVALID_PDF")

        return await finalize_pdf_upload(
            container=container,
            response=response,
            claims=claims,
            guest_id=guest_id,
            ip_h=ip_h,
            tmp_path=tmp_path,
            filename=file.filename or "upload.pdf",
            total_size=total_size,
            file_sha=hasher.hexdigest(),
            dst_lang=dst_lang,
            src_lang=src_lang,
            preset=preset,
            translate_images=translate_images,
            source_slug=source_slug,
        )
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


@router.post("/{job_id}/unlock")
async def unlock_job(
    job_id: str,
    body: UnlockRequest,
    request: Request,
    claims: AuthTokenClaims = Depends(require_user),
) -> Response:
    jid = _parse_job_uuid(job_id)
    job = await _load_owned_job(request, jid)
    if job["purged_at"] is not None:
        raise PlatformError("Document has been physically shredded", status_code=410)
    page_count = int(job["page_count"] or 0)
    if page_count <= 0:
        raise PlatformError("Document is still parsing; retry shortly", status_code=409)

    if body.page_range and body.page_range.strip():
        selected = sorted(parse_page_range(body.page_range.strip(), page_count))
    else:
        selected = list(range(page_count))

    container = get_container(request)
    try:
        res = await container.ledger.unlock_job_pages(
            user_id=claims.user_id,
            job_id=jid,
            dst_lang=str(job["dst_lang"]),
            selected_pages=selected,
            enqueue_full_job=True,
        )
    except InsufficientCreditsError as exc:
        async with container.db.session() as sess:
            bal = int(
                (await sess.execute(text("SELECT credits_balance FROM users WHERE id = :u"), {"u": claims.user_id})).scalar_one()
            )
            req = int(
                (
                    await sess.execute(
                        text(
                            "SELECT COALESCE(SUM(credit_cost), 0) FROM job_pages WHERE job_id = :j AND page_index = ANY(:p) AND unlocked = FALSE"
                        ),
                        {"j": jid, "p": selected},
                    )
                ).scalar_one()
            )
        rec = recommend_sku_for_deficit(req, bal)
        return JSONResponse(
            status_code=402,
            content={
                "code": exc.code,
                "message": str(exc),
                "required_credits": req,
                "current_balance": bal,
                "recommended_sku": rec.sku,
            },
        )

    return JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "charged_credits": res.charged_credits,
            "balance_after": res.balance_after,
            "unlocked_pages": list(res.unlocked_page_indices),
            "already_unlocked": res.already_unlocked,
            "task_id": res.task_id,
        },
    )


@router.get("/{job_id}/pages/{page_index}/image")
async def get_page_preview_image(
    job_id: str,
    page_index: int,
    request: Request,
    variant: str = Query("translated"),
    lang: Optional[str] = Query(None),
    scale: float = Query(1.5, ge=0.5, le=3.0),
) -> Response:
    """Source images return clean; translated locked pages ALWAYS stamp watermark (anti-abuse)."""
    jid = _parse_job_uuid(job_id)
    job = await _load_owned_job(request, jid)
    if job["purged_at"] is not None:
        raise PlatformError("Document purged", status_code=410)
    container = get_container(request)
    ws_rel = str(job["workspace_relpath"])
    ws_dir = container.settings.workspace_root / ws_rel

    if variant in ("source", "base") and ws_dir.is_dir():
        raw_png = await asyncio.to_thread(
            render_live_page_png, ws_dir, page_index=page_index, variant=variant, lang=lang, scale=scale
        )
        if raw_png is not None:
            return Response(content=raw_png, media_type="image/png", headers={"Cache-Control": "no-store"})

    async with container.db.session() as sess:
        unlocked = bool(
            (
                await sess.execute(
                    text("SELECT unlocked FROM job_pages WHERE job_id = :j AND page_index = :p"),
                    {"j": jid, "p": int(page_index)},
                )
            ).scalar_one_or_none()
            or False
        )

    active_lang = lang or str(job.get("dst_lang") or "zh")
    live_attempted = False
    if ws_dir.is_dir() and JobWorkspace(ws_dir).lang_ir_path(active_lang).is_file():
        live_attempted = True
        live_png = await asyncio.to_thread(
            render_live_page_png,
            ws_dir,
            page_index=page_index,
            variant="translated",
            lang=active_lang,
            scale=scale,
        )
        if live_png is not None:
            data = live_png if unlocked else stamp_preview_watermark(live_png)
            return Response(
                content=data,
                media_type="image/png",
                headers={"X-FidelPDF-Watermarked": "0" if unlocked else "1", "Cache-Control": "no-store"},
            )

    run_tok = max(1, int(job["active_run_token"] or 1))
    art_variant = "clean" if unlocked else "wm"
    key = run_artifact_key(ws_rel, run_tok, f"page_{page_index}_{art_variant}.png")

    if container.settings.uses_presigned_urls and await container.storage.exists(key):
        url = await container.storage.presign_get(key, expires_seconds=300)
        if url:
            return RedirectResponse(url=url, status_code=302)

    if await container.storage.exists(key):
        data = await container.storage.get_bytes(key)
    else:
        clean_key = run_artifact_key(ws_rel, run_tok, f"page_{page_index}_clean.png")
        if await container.storage.exists(clean_key):
            clean_bytes = await container.storage.get_bytes(clean_key)
            data = clean_bytes if unlocked else stamp_preview_watermark(clean_bytes)
        elif not live_attempted and ws_dir.is_dir():
            live_png = await asyncio.to_thread(
                render_live_page_png,
                ws_dir,
                page_index=page_index,
                variant="translated",
                lang=active_lang,
                scale=scale,
            )
            if live_png is None:
                raise PlatformError("Preview image not ready", status_code=404)
            data = live_png if unlocked else stamp_preview_watermark(live_png)
        else:
            raise PlatformError("Preview image not ready", status_code=404)

    return Response(
        content=data,
        media_type="image/png",
        headers={"X-FidelPDF-Watermarked": "0" if unlocked else "1", "Cache-Control": "no-store"},
    )


@router.post("/{job_id}/export")
async def export_job(
    job_id: str, body: ExportRequest, request: Request, claims: AuthTokenClaims = Depends(require_user)
) -> dict[str, Any]:
    """Strictly requires unlocked pages (402 otherwise); exports ONLY unlocked=TRUE pages."""
    _ = claims
    jid = _parse_job_uuid(job_id)
    job = await _load_owned_job(request, jid)
    if job["purged_at"] is not None:
        raise PlatformError("Document purged", status_code=410)
    if body.mode not in ("mono", "dual_side", "dual_alt"):
        raise PlatformError("Invalid export mode", status_code=400)

    container = get_container(request)
    async with container.db.session() as sess:
        unlocked_rows = (
            await sess.execute(
                text("SELECT page_index FROM job_pages WHERE job_id = :j AND unlocked = TRUE ORDER BY page_index ASC"),
                {"j": jid},
            )
        ).scalars().all()
    if not unlocked_rows:
        raise InsufficientCreditsError("Unlock at least one page before exporting watermark-free PDF")

    unlocked_pages = [int(p) for p in unlocked_rows]
    target_lang = body.lang or str(job.get("dst_lang") or "zh")
    ws_dir = container.settings.workspace_root / str(job["workspace_relpath"])

    # Standalone fast path: render + strictly slice to ONLY unlocked pages (no duplicate worker burn!)
    if ws_dir.is_dir() and JobWorkspace(ws_dir).lang_ir_path(target_lang).is_file():
        fname = f"output_{target_lang}_{body.mode}.pdf"
        out_path = ws_dir / fname
        await asyncio.to_thread(
            _EXPORT_ENGINE.render,
            ws_dir,
            target_lang,
            out_path,
            mode=body.mode,
            slice_only=body.slice_only,
        )
        await asyncio.to_thread(slice_pdf_to_unlocked_pages, out_path, unlocked_pages, body.mode)
        return {
            "ok": True,
            "task_id": None,
            "mode": body.mode,
            "exported_pages": unlocked_pages,
            "filename": fname,
            "download_url": f"/api/v1/jobs/{jid}/downloads/{fname}",
        }

    task_id = await container.queue.enqueue(
        queue_name="export",
        job_id=jid,
        task_type=f"export_{body.mode}",
        required_capability="cpu_fast",
        priority=50,
        payload={
            "workspace_relpath": str(job["workspace_relpath"]),
            "dst_lang": target_lang,
            "mode": body.mode,
            "pages": unlocked_pages,
        },
    )
    return {"ok": True, "task_id": task_id, "mode": body.mode, "exported_pages": unlocked_pages}


@router.get("/{job_id}/events")
async def stream_job_events(
    job_id: str, request: Request, lang: Optional[str] = Query(None)
) -> EventSourceResponse:
    jid = _parse_job_uuid(job_id)
    await _load_owned_job(request, jid)
    container = get_container(request)
    raw_last = request.headers.get("last-event-id") or request.query_params.get("last_seq") or "0"
    last_seq = int(raw_last) if str(raw_last).isdigit() else 0

    async def _gen():
        stream = container.event_bus.subscribe(jid, last_seq=last_seq)
        next_task: Optional[asyncio.Task[Any]] = None
        try:
            while True:
                if getattr(request.app.state, "draining", False):
                    yield {"retry": 1000, "event": "reconnect", "data": json.dumps({"reason": "rolling_upgrade"})}
                    return
                if next_task is None:
                    next_task = asyncio.create_task(stream.__anext__())
                done, _ = await asyncio.wait({next_task}, timeout=15.0)
                if not done:
                    yield {"comment": "ping"}
                    continue
                task_done = next_task
                next_task = None
                try:
                    ev = task_done.result()
                except StopAsyncIteration:
                    return
                if lang:
                    ev_lang = ev.payload.get("lang") or ev.payload.get("dst_lang")
                    if ev_lang and str(ev_lang) != lang:
                        continue
                yield {"id": str(ev.seq), "event": ev.event_type, "data": json.dumps(ev.payload, ensure_ascii=False)}
        finally:
            if next_task is not None and not next_task.done():
                next_task.cancel()
                try:
                    await next_task
                except (asyncio.CancelledError, StopAsyncIteration):
                    pass
            await stream.aclose()

    return EventSourceResponse(_gen())


@router.delete("/{job_id}")
async def delete_job_now(job_id: str, request: Request) -> dict[str, Any]:
    jid = _parse_job_uuid(job_id)
    job = await _load_owned_job(request, jid)
    container = get_container(request)
    deleted = await shred_job_artifacts(
        session_factory=container.db.session_factory,
        storage=container.storage,
        job_id=jid,
        workspace_relpath=str(job["workspace_relpath"]),
    )
    return {"ok": True, "job_id": str(jid), "deleted_files": deleted, "status": "purged"}
