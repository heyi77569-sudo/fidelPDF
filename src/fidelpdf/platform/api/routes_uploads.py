"""Resumable chunked PDF upload API (init / chunk PUT / status GET / streaming complete / orphan cleanup).

Works across BOTH `standalone` (LocalStorageBackend NVMe) and `cluster` (S3/R2 multi-API) by storing
temporary chunks under `_uploads/{upload_id}/` via `container.storage`, keeping memory usage O(1)
and bypassing Cloudflare 100 MB single-request body caps with 5 MB chunks.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from fidelpdf.platform.adapters.storage import LocalStorageBackend
from fidelpdf.platform.api.deps import (
    GUEST_COOKIE,
    client_ip_hash,
    get_container,
    get_optional_claims,
    parse_guest_id,
)
from fidelpdf.platform.api.routes_jobs import check_queue_admission, finalize_pdf_upload
from fidelpdf.platform.ids import new_uuid7
from fidelpdf.platform.protocols import AuthTokenClaims, PlatformError

router = APIRouter(prefix="/api/v1/uploads", tags=["uploads"])

_UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_MIN_CHUNK_BYTES = 64 * 1024
_MAX_TOTAL_CHUNKS = 500


class UploadInitRequest(BaseModel):
    filename: str = "upload.pdf"
    file_size: int
    dst_lang: str = "zh"
    src_lang: str = "auto"
    preset: str = "general"
    translate_images: bool = False
    source_slug: Optional[str] = None
    chunk_size: Optional[int] = None


def _validate_upload_id(upload_id: str) -> str:
    clean = (upload_id or "").strip().lower()
    if not _UPLOAD_ID_RE.match(clean):
        raise PlatformError("Invalid upload_id", status_code=400, code="ERR_INVALID_UPLOAD_ID")
    return clean


def _meta_key(upload_id: str) -> str:
    return f"_uploads/{upload_id}/meta.json"


def _chunk_key(upload_id: str, chunk_index: int) -> str:
    return f"_uploads/{upload_id}/chunk_{chunk_index:05d}.part"


async def _load_owned_meta(
    request: Request,
    upload_id: str,
    claims: Optional[AuthTokenClaims],
    guest_id: Optional[uuid.UUID],
) -> dict[str, Any]:
    container = get_container(request)
    uid_clean = _validate_upload_id(upload_id)
    key = _meta_key(uid_clean)
    if not await container.storage.exists(key):
        raise PlatformError("Upload session not found or expired", status_code=404, code="ERR_UPLOAD_NOT_FOUND")
    raw = await container.storage.get_bytes(key)
    meta = json.loads(raw.decode("utf-8"))
    owner_uid = meta.get("owner_user_id")
    owner_gid = meta.get("guest_id")
    if claims is not None and claims.role == "admin":
        return meta
    if owner_uid:
        if claims is None or str(claims.user_id) != str(owner_uid):
            raise PlatformError("Forbidden", status_code=403, code="ERR_FORBIDDEN")
    else:
        if guest_id is None or str(guest_id) != str(owner_gid):
            raise PlatformError("Forbidden", status_code=403, code="ERR_FORBIDDEN")
    return meta


async def _list_uploaded_chunks(storage: Any, upload_id: str, total_chunks: int) -> list[int]:
    if isinstance(storage, LocalStorageBackend):
        up_dir = storage._resolve(f"_uploads/{upload_id}")
        if not up_dir.is_dir():
            return []

        def _scan() -> list[int]:
            found: list[int] = []
            for entry in os.scandir(up_dir):
                if entry.is_file() and entry.name.startswith("chunk_") and entry.name.endswith(".part"):
                    num = entry.name[6:-5]
                    if num.isdigit():
                        idx = int(num)
                        if 0 <= idx < total_chunks:
                            found.append(idx)
            found.sort()
            return found

        return await asyncio.to_thread(_scan)

    checks = await asyncio.gather(
        *(storage.exists(_chunk_key(upload_id, i)) for i in range(total_chunks))
    )
    return [i for i, ok in enumerate(checks) if ok]


@router.post("/init")
async def init_chunked_upload(
    body: UploadInitRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    container = get_container(request)
    claims = get_optional_claims(request)
    guest_id = parse_guest_id(request)
    max_bytes = max(1, int(container.settings.max_upload_mb)) * 1024 * 1024
    if body.file_size <= 0:
        raise PlatformError("Empty file upload", status_code=400, code="ERR_INVALID_PDF")
    if body.file_size > max_bytes:
        raise PlatformError(
            f"File exceeds {container.settings.max_upload_mb} MB limit",
            status_code=413,
            code="ERR_FILE_TOO_LARGE",
        )

    await check_queue_admission(container, claims)
    if claims is None:
        if guest_id is None:
            guest_id = new_uuid7()
            response.set_cookie(GUEST_COOKIE, str(guest_id), httponly=True, samesite="lax", max_age=86400 * 7)
        await container.rate_limiter.check_guest_preview_limit(
            guest_id=guest_id,
            client_ip_hash=client_ip_hash(request),
            limit=container.settings.guest_daily_preview_limit,
        )

    default_chunk = max(1, min(20, int(container.settings.upload_chunk_mb))) * 1024 * 1024
    chunk_size = default_chunk
    if body.chunk_size is not None:
        chunk_size = max(_MIN_CHUNK_BYTES, min(default_chunk, int(body.chunk_size)))
    total_chunks = int(math.ceil(body.file_size / chunk_size))
    if total_chunks > _MAX_TOTAL_CHUNKS:
        chunk_size = int(math.ceil(body.file_size / _MAX_TOTAL_CHUNKS))
        total_chunks = int(math.ceil(body.file_size / chunk_size))

    upload_id = new_uuid7().hex
    meta = {
        "upload_id": upload_id,
        "owner_user_id": str(claims.user_id) if claims else None,
        "guest_id": str(guest_id) if claims is None else None,
        "filename": (body.filename or "upload.pdf")[:255],
        "file_size": int(body.file_size),
        "chunk_size": int(chunk_size),
        "total_chunks": total_chunks,
        "dst_lang": body.dst_lang,
        "src_lang": body.src_lang,
        "preset": body.preset,
        "translate_images": bool(body.translate_images),
        "source_slug": body.source_slug,
        "created_at": time.time(),
    }
    await container.storage.put_bytes(
        _meta_key(upload_id),
        json.dumps(meta, ensure_ascii=False).encode("utf-8"),
        content_type="application/json",
    )
    return {
        "upload_id": upload_id,
        "chunk_size": chunk_size,
        "total_chunks": total_chunks,
        "uploaded_chunks": [],
        "max_upload_mb": container.settings.max_upload_mb,
    }


@router.get("/{upload_id}")
async def get_upload_status(upload_id: str, request: Request) -> dict[str, Any]:
    claims = get_optional_claims(request)
    guest_id = parse_guest_id(request)
    meta = await _load_owned_meta(request, upload_id, claims, guest_id)
    container = get_container(request)
    uploaded = await _list_uploaded_chunks(container.storage, meta["upload_id"], int(meta["total_chunks"]))
    return {
        "upload_id": meta["upload_id"],
        "filename": meta["filename"],
        "file_size": int(meta["file_size"]),
        "chunk_size": int(meta["chunk_size"]),
        "total_chunks": int(meta["total_chunks"]),
        "uploaded_chunks": uploaded,
    }


@router.put("/{upload_id}/chunks/{chunk_index}")
async def upload_chunk(upload_id: str, chunk_index: int, request: Request) -> dict[str, Any]:
    claims = get_optional_claims(request)
    guest_id = parse_guest_id(request)
    meta = await _load_owned_meta(request, upload_id, claims, guest_id)
    total_chunks = int(meta["total_chunks"])
    chunk_size = int(meta["chunk_size"])
    file_size = int(meta["file_size"])
    if chunk_index < 0 or chunk_index >= total_chunks:
        raise PlatformError("Invalid chunk_index", status_code=400, code="ERR_INVALID_CHUNK_INDEX")
    expected_len = chunk_size if chunk_index < total_chunks - 1 else (file_size - chunk_index * chunk_size)
    expected_sha = (request.headers.get("x-chunk-sha256") or "").strip().lower()

    hasher = hashlib.sha256()
    received = 0
    tmp_fd, tmp_name = tempfile.mkstemp(prefix="fidel_chk_", suffix=".part")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as out_fh:
            async for piece in request.stream():
                if not piece:
                    continue
                received += len(piece)
                if received > expected_len:
                    raise PlatformError("Chunk exceeds expected size", status_code=413, code="ERR_CHUNK_TOO_LARGE")
                hasher.update(piece)
                out_fh.write(piece)
        if received != expected_len:
            raise PlatformError(
                f"Chunk {chunk_index} size mismatch: got {received}, expected {expected_len}",
                status_code=400,
                code="ERR_CHUNK_SIZE_MISMATCH",
            )
        actual_sha = hasher.hexdigest()
        if expected_sha and actual_sha != expected_sha:
            raise PlatformError("Chunk checksum mismatch", status_code=400, code="ERR_CHUNK_CHECKSUM")
        container = get_container(request)
        await container.storage.put_file(
            _chunk_key(meta["upload_id"], chunk_index),
            tmp_path,
            content_type="application/octet-stream",
        )
        return {"ok": True, "upload_id": meta["upload_id"], "chunk_index": chunk_index, "size": received, "sha256": actual_sha}
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _assemble_local_chunks(chunk_paths: list[Path], out_path: Path) -> tuple[int, str, bytes]:
    """Stream-merge local chunk files in O(1) RAM, returning (total_size, sha256, header_bytes)."""
    hasher = hashlib.sha256()
    total_size = 0
    header_buf = bytearray()
    with out_path.open("wb") as dst:
        for cp in chunk_paths:
            with cp.open("rb") as src:
                while True:
                    buf = src.read(1024 * 1024)
                    if not buf:
                        break
                    total_size += len(buf)
                    if len(header_buf) < 1024:
                        header_buf.extend(buf[: 1024 - len(header_buf)])
                    hasher.update(buf)
                    dst.write(buf)
    return total_size, hasher.hexdigest(), bytes(header_buf)


@router.post("/{upload_id}/complete")
async def complete_chunked_upload(
    upload_id: str,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    container = get_container(request)
    claims = get_optional_claims(request)
    guest_id = parse_guest_id(request)
    ip_h = client_ip_hash(request)
    meta = await _load_owned_meta(request, upload_id, claims, guest_id)
    uid_clean = meta["upload_id"]
    total_chunks = int(meta["total_chunks"])
    expected_size = int(meta["file_size"])

    await check_queue_admission(container, claims)

    uploaded = set(await _list_uploaded_chunks(container.storage, uid_clean, total_chunks))
    missing = [i for i in range(total_chunks) if i not in uploaded]
    if missing:
        raise PlatformError(
            f"Missing {len(missing)} chunk(s): {missing[:10]}",
            status_code=400,
            code="ERR_MISSING_CHUNKS",
        )

    tmp_fd, tmp_name = tempfile.mkstemp(prefix="fidel_merge_", suffix=".pdf")
    os.close(tmp_fd)
    merged_path = Path(tmp_name)
    should_cleanup_session = False
    try:
        if isinstance(container.storage, LocalStorageBackend):
            chunk_paths = [container.storage._resolve(_chunk_key(uid_clean, i)) for i in range(total_chunks)]
            total_size, file_sha, header_bytes = await asyncio.to_thread(
                _assemble_local_chunks, chunk_paths, merged_path
            )
        else:
            hasher = hashlib.sha256()
            total_size = 0
            header_buf = bytearray()
            with merged_path.open("wb") as dst:
                for i in range(total_chunks):
                    c_fd, c_name = tempfile.mkstemp(prefix="fidel_dlchk_", suffix=".part")
                    os.close(c_fd)
                    c_path = Path(c_name)
                    try:
                        await container.storage.download_file(_chunk_key(uid_clean, i), c_path)
                        with c_path.open("rb") as src:
                            while True:
                                buf = src.read(1024 * 1024)
                                if not buf:
                                    break
                                total_size += len(buf)
                                if len(header_buf) < 1024:
                                    header_buf.extend(buf[: 1024 - len(header_buf)])
                                hasher.update(buf)
                                dst.write(buf)
                    finally:
                        c_path.unlink(missing_ok=True)
            file_sha = hasher.hexdigest()
            header_bytes = bytes(header_buf)

        if total_size != expected_size:
            raise PlatformError(
                f"Reassembled size mismatch: got {total_size}, expected {expected_size}",
                status_code=400,
                code="ERR_UPLOAD_SIZE_MISMATCH",
            )
        if total_size < 5 or not header_bytes.lstrip().startswith(b"%PDF-"):
            should_cleanup_session = True
            raise PlatformError("Invalid PDF file header", status_code=400, code="ERR_INVALID_PDF")

        effective_gid = uuid.UUID(meta["guest_id"]) if (claims is None and meta.get("guest_id")) else guest_id
        should_cleanup_session = True
        return await finalize_pdf_upload(
            container=container,
            response=response,
            claims=claims,
            guest_id=effective_gid,
            ip_h=ip_h,
            tmp_path=merged_path,
            filename=str(meta.get("filename") or "upload.pdf"),
            total_size=total_size,
            file_sha=file_sha,
            dst_lang=str(meta.get("dst_lang") or "zh"),
            src_lang=str(meta.get("src_lang") or "auto"),
            preset=str(meta.get("preset") or "general"),
            translate_images=bool(meta.get("translate_images", False)),
            source_slug=meta.get("source_slug"),
        )
    finally:
        merged_path.unlink(missing_ok=True)
        if should_cleanup_session:
            try:
                await container.storage.delete_prefix(f"_uploads/{uid_clean}")
            except Exception:
                pass


@router.delete("/{upload_id}")
async def cancel_chunked_upload(upload_id: str, request: Request) -> dict[str, Any]:
    claims = get_optional_claims(request)
    guest_id = parse_guest_id(request)
    meta = await _load_owned_meta(request, upload_id, claims, guest_id)
    deleted = await get_container(request).storage.delete_prefix(f"_uploads/{meta['upload_id']}")
    return {"ok": True, "upload_id": meta["upload_id"], "deleted_files": deleted}


def purge_stale_upload_sessions(
    workspace_root: Path,
    *,
    max_age_hours: float = 2.0,
    now_ts: Optional[float] = None,
) -> int:
    """Delete abandoned `_uploads/{upload_id}` chunk directories older than `max_age_hours`."""
    up_root = Path(workspace_root) / "_uploads"
    if not up_root.is_dir():
        return 0
    now = time.time() if now_ts is None else float(now_ts)
    cutoff = now - max(0.05, float(max_age_hours)) * 3600.0
    removed = 0
    for entry in up_root.iterdir():
        if not entry.is_dir():
            continue
        try:
            newest_mtime = entry.stat().st_mtime
            for child in entry.iterdir():
                try:
                    newest_mtime = max(newest_mtime, child.stat().st_mtime)
                except OSError:
                    pass
            if newest_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        except OSError:
            pass
    return removed
