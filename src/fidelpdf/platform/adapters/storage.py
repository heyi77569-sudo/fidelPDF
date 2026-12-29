"""StorageBackend implementations: LocalStorageBackend (standalone) & S3StorageBackend (cluster/R2)."""

from __future__ import annotations

import asyncio
import os
import shutil
import uuid
from pathlib import Path
from typing import Any, Optional


def normalize_storage_key(key: str) -> str:
    """Reject traversal and return a clean POSIX relative object key."""
    cleaned = key.replace("\\", "/").lstrip("/")
    parts = [p for p in cleaned.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise ValueError(f"Unsafe storage key: {key!r}")
    return "/".join(parts)


def run_artifact_key(workspace_relpath: str, fence_token: int, filename: str) -> str:
    """Build an immutable fenced artifact path: `{job_prefix}/runs/{fence_token}/{filename}`."""
    if fence_token < 1:
        raise ValueError(f"fence_token must be >= 1, got {fence_token}")
    return normalize_storage_key(f"{workspace_relpath}/runs/{fence_token}/{filename}")


class LocalStorageBackend:
    """Single-VPS NVMe shared-volume StorageBackend (default for FIDELPDF_DEPLOY_MODE=standalone)."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        rel = normalize_storage_key(key)
        target = (self.root / rel).resolve()
        try:
            target.relative_to(self.root)
        except ValueError as exc:
            raise ValueError(f"Path escapes storage root: {key!r}") from exc
        return target

    def _write_atomic(self, target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.parent / f".{target.name}.{uuid.uuid4().hex}.tmp"
        tmp.write_bytes(data)
        try:
            os.replace(tmp, target)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    async def put_bytes(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> None:
        target = self._resolve(key)
        await asyncio.to_thread(self._write_atomic, target, data)

    async def get_bytes(self, key: str) -> bytes:
        target = self._resolve(key)
        if not target.is_file():
            raise FileNotFoundError(f"Storage object not found: {key}")
        return await asyncio.to_thread(target.read_bytes)

    async def exists(self, key: str) -> bool:
        return self._resolve(key).is_file()

    async def put_file(self, key: str, local_path: Path, *, content_type: str = "application/octet-stream") -> None:
        target = self._resolve(key)
        src = Path(local_path)

        def _copy_atomic() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.parent / f".{target.name}.{uuid.uuid4().hex}.tmp"
            shutil.copyfile(src, tmp)
            try:
                os.replace(tmp, target)
            except Exception:
                tmp.unlink(missing_ok=True)
                raise

        await asyncio.to_thread(_copy_atomic)

    async def download_file(self, key: str, dest_path: Path) -> Path:
        target = self._resolve(key)
        if not target.is_file():
            raise FileNotFoundError(f"Storage object not found: {key}")
        dest = Path(dest_path)

        def _copy() -> Path:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if target != dest.resolve():
                shutil.copyfile(target, dest)
            return dest

        return await asyncio.to_thread(_copy)

    async def presign_get(self, key: str, *, expires_seconds: int = 300) -> Optional[str]:
        return None  # Standalone mode streams via API FileResponse

    async def presign_put(
        self, key: str, *, expires_seconds: int = 300, content_type: str = "application/pdf"
    ) -> Optional[str]:
        return None

    async def delete_prefix(self, prefix: str) -> int:
        target = self._resolve(prefix)

        def _rm() -> int:
            if target.is_file():
                target.unlink(missing_ok=True)
                return 1
            if target.is_dir():
                count = sum(1 for p in target.rglob("*") if p.is_file())
                shutil.rmtree(target, ignore_errors=False)
                return count
            return 0

        return await asyncio.to_thread(_rm)


class S3StorageBackend:
    """S3-compatible StorageBackend (Cloudflare R2 / MinIO / S3) for FIDELPDF_DEPLOY_MODE=cluster."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        region: str = "auto",
        client: Any = None,
    ) -> None:
        self.bucket = bucket
        self.endpoint_url = endpoint_url
        if client is not None:
            self._client = client
        else:
            import boto3
            from botocore.config import Config

            self._client = boto3.client(
                "s3",
                endpoint_url=endpoint_url,
                aws_access_key_id=access_key_id,
                aws_secret_access_key=secret_access_key,
                region_name=region,
                config=Config(signature_version="s3v4"),
            )

    async def put_bytes(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> None:
        norm = normalize_storage_key(key)
        await asyncio.to_thread(
            self._client.put_object, Bucket=self.bucket, Key=norm, Body=data, ContentType=content_type
        )

    async def get_bytes(self, key: str) -> bytes:
        norm = normalize_storage_key(key)

        def _fetch() -> bytes:
            try:
                resp = self._client.get_object(Bucket=self.bucket, Key=norm)
            except Exception as exc:
                code = getattr(exc, "response", {}).get("Error", {}).get("Code")
                if code in ("NoSuchKey", "404", "NotFound"):
                    raise FileNotFoundError(f"S3 object not found: {norm}") from exc
                raise
            return bytes(resp["Body"].read())

        return await asyncio.to_thread(_fetch)

    async def exists(self, key: str) -> bool:
        norm = normalize_storage_key(key)

        def _head() -> bool:
            try:
                self._client.head_object(Bucket=self.bucket, Key=norm)
                return True
            except Exception as exc:
                code = getattr(exc, "response", {}).get("Error", {}).get("Code")
                if code in ("404", "NoSuchKey", "NotFound"):
                    return False
                raise

        return await asyncio.to_thread(_head)

    async def put_file(self, key: str, local_path: Path, *, content_type: str = "application/octet-stream") -> None:
        norm = normalize_storage_key(key)
        await asyncio.to_thread(
            self._client.upload_file,
            str(local_path),
            self.bucket,
            norm,
            ExtraArgs={"ContentType": content_type},
        )

    async def download_file(self, key: str, dest_path: Path) -> Path:
        norm = normalize_storage_key(key)
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(self._client.download_file, self.bucket, norm, str(dest))
        return dest

    async def presign_get(self, key: str, *, expires_seconds: int = 300) -> Optional[str]:
        norm = normalize_storage_key(key)
        return await asyncio.to_thread(
            self._client.generate_presigned_url,
            "get_object",
            Params={"Bucket": self.bucket, "Key": norm},
            ExpiresIn=expires_seconds,
        )

    async def presign_put(
        self, key: str, *, expires_seconds: int = 300, content_type: str = "application/pdf"
    ) -> Optional[str]:
        norm = normalize_storage_key(key)
        return await asyncio.to_thread(
            self._client.generate_presigned_url,
            "put_object",
            Params={"Bucket": self.bucket, "Key": norm, "ContentType": content_type},
            ExpiresIn=expires_seconds,
        )

    async def delete_prefix(self, prefix: str) -> int:
        norm = normalize_storage_key(prefix).rstrip("/") + "/"

        def _delete_all() -> int:
            deleted = 0
            token: Optional[str] = None
            while True:
                kwargs: dict[str, Any] = {"Bucket": self.bucket, "Prefix": norm}
                if token:
                    kwargs["ContinuationToken"] = token
                page = self._client.list_objects_v2(**kwargs)
                contents = page.get("Contents") or []
                if contents:
                    objs = [{"Key": item["Key"]} for item in contents]
                    self._client.delete_objects(Bucket=self.bucket, Delete={"Objects": objs})
                    deleted += len(objs)
                if not page.get("IsTruncated"):
                    break
                token = page.get("NextContinuationToken")
            return deleted

        return await asyncio.to_thread(_delete_all)
