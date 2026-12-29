"""Production-grade structured logging: time+size slicing, gzip archiving, retention cleanup, secret masking."""

from __future__ import annotations

import contextvars
import gzip
import json
import logging
import os
import re
import shutil
import time
from datetime import datetime, timezone
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from typing import Any, Optional

REQUEST_ID_CTX: contextvars.ContextVar[str] = contextvars.ContextVar("fidel_request_id", default="")
JOB_ID_CTX: contextvars.ContextVar[str] = contextvars.ContextVar("fidel_job_id", default="")

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE), r"\1***"),
    (re.compile(r"(postgres(?:ql)?(?:\+asyncpg)?://[^:\s]+:)([^@\s]+)(@)", re.IGNORECASE), r"\1***\3"),
    (re.compile(r"\b(sk-[A-Za-z0-9_-]{8,})\b"), "sk-***"),
    (re.compile(r"(api[_-]?key\s*[=:]\s*)([A-Za-z0-9._-]{8,})", re.IGNORECASE), r"\1***"),
)


def mask_sensitive_text(text: str) -> str:
    """Redact credentials, Bearer tokens, and DB passwords before emitting log records."""
    out = text
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    return out


class SensitiveDataFilter(logging.Filter):
    """Injects service/pid/request_id/job_id context and redacts secrets on every record."""

    def __init__(self, service: str) -> None:
        super().__init__()
        self._service = service
        self._pid = os.getpid()

    def filter(self, record: logging.LogRecord) -> bool:
        record.service = self._service  # type: ignore[attr-defined]
        record.request_id = REQUEST_ID_CTX.get("")  # type: ignore[attr-defined]
        record.job_id = JOB_ID_CTX.get("")  # type: ignore[attr-defined]
        if isinstance(record.msg, str) and not record.args:
            record.msg = mask_sensitive_text(record.msg)
        elif record.args:
            try:
                rendered = record.getMessage()
                masked = mask_sensitive_text(rendered)
                if masked != rendered:
                    record.msg = masked
                    record.args = ()
            except Exception:
                pass
        return True


class JsonLogFormatter(logging.Formatter):
    """Single-line UTC ISO-8601 JSON formatter compatible with Loki/ELK/Datadog/grep."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": getattr(record, "service", "fidelpdf"),
            "pid": record.process,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        req_id = getattr(record, "request_id", "")
        if req_id:
            payload["request_id"] = req_id
        job_id = getattr(record, "job_id", "")
        if job_id:
            payload["job_id"] = job_id
        for extra_key in ("method", "path", "status_code", "duration_ms", "client_ip"):
            val = getattr(record, extra_key, None)
            if val is not None:
                payload[extra_key] = val
        if record.exc_info:
            payload["exc"] = mask_sensitive_text(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


class TextLogFormatter(logging.Formatter):
    """Readable single-line local dev formatter with request/job trace tags."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        svc = getattr(record, "service", "fidelpdf")
        req_id = getattr(record, "request_id", "")
        tag = f" req={req_id[:8]}" if req_id else ""
        base = f"{ts} {record.levelname:<5} [{svc}:{record.process}{tag}] {record.name}: {record.getMessage()}"
        if record.exc_info:
            base += "\n" + mask_sensitive_text(self.formatException(record.exc_info))
        return base


def _gzip_rotator(source: str, dest: str) -> None:
    """Atomically compress rolled log slice to .gz and remove uncompressed original."""
    gz_dest = dest if dest.endswith(".gz") else f"{dest}.gz"
    tmp_dest = f"{gz_dest}.tmp"
    with open(source, "rb") as f_in, gzip.open(tmp_dest, "wb", compresslevel=6) as f_out:
        shutil.copyfileobj(f_in, f_out)
    os.replace(tmp_dest, gz_dest)
    try:
        os.remove(source)
    except OSError:
        pass


class SizedTimedRotatingFileHandler(TimedRotatingFileHandler):
    """Dual-trigger log slicer: rotates daily at UTC midnight OR whenever file >= max_bytes.

    Also compresses rotated slices to .gz and enforces retention age + total directory disk cap.
    """

    def __init__(
        self,
        filename: Path | str,
        *,
        max_bytes: int = 50 * 1024 * 1024,
        retention_days: int = 14,
        max_total_bytes: int = 1024 * 1024 * 1024,
        compress: bool = True,
    ) -> None:
        self._max_bytes = max(0, int(max_bytes))
        self._retention_days = max(1, int(retention_days))
        self._max_total_bytes = max(0, int(max_total_bytes))
        self._compress = bool(compress)
        self._log_dir = Path(filename).parent
        self._log_dir.mkdir(parents=True, exist_ok=True)
        super().__init__(
            str(filename),
            when="midnight",
            interval=1,
            backupCount=0,  # Managed by age + total-disk purge_old_logs()
            encoding="utf-8",
            utc=True,
        )
        if self._compress:
            self.namer = lambda name: f"{name}.gz" if not name.endswith(".gz") else name
            self.rotator = _gzip_rotator

    def shouldRollover(self, record: logging.LogRecord) -> int:
        if super().shouldRollover(record):
            return 1
        if self._max_bytes > 0:
            if self.stream is None:
                self.stream = self._open()
            msg = f"{self.format(record)}\n"
            self.stream.seek(0, os.SEEK_END)
            if self.stream.tell() + len(msg.encode("utf-8")) >= self._max_bytes:
                return 1
        return 0

    def doRollover(self) -> None:
        if self.stream:
            self.stream.close()
            self.stream = None  # type: ignore[assignment]
        stamp = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d")
        base_target = f"{self.baseFilename}.{stamp}"
        candidate = base_target
        seq = 1
        while os.path.exists(candidate) or os.path.exists(f"{candidate}.gz"):
            candidate = f"{base_target}.{seq}"
            seq += 1
        dfn = self.rotation_filename(candidate)
        if os.path.exists(self.baseFilename):
            self.rotate(self.baseFilename, dfn)
        self.rolloverAt = self.computeRollover(int(time.time()))
        if not self.delay:
            self.stream = self._open()
        purge_old_logs(
            self._log_dir,
            retention_days=self._retention_days,
            max_total_bytes=self._max_total_bytes,
        )


def purge_old_logs(
    log_dir: Path | str,
    *,
    retention_days: int = 14,
    max_total_bytes: int = 1024 * 1024 * 1024,
    now_ts: Optional[float] = None,
) -> list[str]:
    """Delete rotated log archives older than retention_days OR exceeding max_total_bytes.

    Active live `*.log` files are NEVER deleted; only rotated slices (`*.log.*` / `*.gz`) are purged.
    """
    root = Path(log_dir)
    if not root.is_dir():
        return []
    now = time.time() if now_ts is None else float(now_ts)
    cutoff = now - max(1, int(retention_days)) * 86400.0
    deleted: list[str] = []
    survivors: list[tuple[float, int, Path]] = []

    for p in root.iterdir():
        if not p.is_file():
            continue
        # Only rotated slices (.log.YYYY-MM-DD, .log.YYYY-MM-DD.1, .gz), never active *.log
        if p.name.endswith(".log") or p.name.endswith(".tmp"):
            continue
        if ".log." not in p.name and not p.name.endswith(".gz"):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        if st.st_mtime < cutoff:
            try:
                p.unlink()
                deleted.append(p.name)
            except OSError:
                pass
        else:
            survivors.append((st.st_mtime, st.st_size, p))

    if max_total_bytes > 0:
        survivors.sort(key=lambda item: item[0])  # oldest first
        total = sum(sz for _, sz, _ in survivors)
        for _, sz, p in survivors:
            if total <= max_total_bytes:
                break
            try:
                p.unlink()
                deleted.append(p.name)
                total -= sz
            except OSError:
                pass
    return deleted


def configure_platform_logging(
    *,
    service: str,
    log_dir: Optional[Path | str] = None,
    level: str = "INFO",
    log_format: str = "json",
    max_bytes_mb: int = 50,
    retention_days: int = 14,
    max_total_mb: int = 1024,
) -> Optional[Path]:
    """Configure root logger with stdout + process-isolated rotating/gzipped file handler."""
    numeric_level = getattr(logging, level.strip().upper(), logging.INFO)
    fmt: logging.Formatter = JsonLogFormatter() if log_format.strip().lower() == "json" else TextLogFormatter()
    ctx_filter = SensitiveDataFilter(service=service)

    root = logging.getLogger()
    root.setLevel(numeric_level)
    for existing in list(root.handlers):
        root.removeHandler(existing)
        try:
            existing.close()
        except Exception:
            pass

    stdout_handler = logging.StreamHandler()
    stdout_handler.setLevel(numeric_level)
    stdout_handler.setFormatter(fmt)
    stdout_handler.addFilter(ctx_filter)
    root.addHandler(stdout_handler)

    active_file: Optional[Path] = None
    if log_dir:
        d = Path(log_dir)
        d.mkdir(parents=True, exist_ok=True)
        # PID-isolated filename prevents multi-worker Windows/Linux rotation lock races
        active_file = d / f"{service}_p{os.getpid()}.log"
        file_handler = SizedTimedRotatingFileHandler(
            active_file,
            max_bytes=max(1, int(max_bytes_mb)) * 1024 * 1024,
            retention_days=retention_days,
            max_total_bytes=max(1, int(max_total_mb)) * 1024 * 1024,
            compress=True,
        )
        file_handler.setLevel(numeric_level)
        file_handler.setFormatter(fmt)
        file_handler.addFilter(ctx_filter)
        root.addHandler(file_handler)
        purge_old_logs(d, retention_days=retention_days, max_total_bytes=max(1, int(max_total_mb)) * 1024 * 1024)

    # Re-enable fidelpdf loggers in case Alembic/uvicorn fileConfig ran with disable_existing_loggers=True
    for name, lg in list(logging.Logger.manager.loggerDict.items()):
        if isinstance(lg, logging.Logger) and (name == "fidelpdf" or name.startswith("fidelpdf.")):
            lg.disabled = False

    # Quiet chatty third-party HTTP debug/info noise while keeping warnings/errors visible
    for noisy in ("httpx", "httpcore", "botocore", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return active_file
