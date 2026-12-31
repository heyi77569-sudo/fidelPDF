"""Workspace persistence manager for source_ref, clean_base, base_ir, and ir_{lang}."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Optional

from fidelpdf.errors import ERR_IR_CONFLICT, ERR_JOB_NOT_FOUND, FidelPDFError
from fidelpdf.ir.schema import IRDocument


class JobWorkspace:
    """Manages artifacts under workspace/{job_id}/ with atomic writes and CoW base isolation."""

    def __init__(self, root_dir: Path | str) -> None:
        self.root = Path(root_dir)
        self.root.mkdir(parents=True, exist_ok=True)

    @property
    def source_ref_path(self) -> Path:
        return self.root / "source_ref.pdf"

    @property
    def shared_clean_base_path(self) -> Path:
        return self.root / "clean_base.pdf"

    @property
    def base_ir_path(self) -> Path:
        return self.root / "base_ir.json"

    def lang_ir_path(self, lang: str) -> Path:
        safe = lang.replace("/", "_").replace("..", "_")
        return self.root / f"ir_{safe}.json"

    def lang_clean_base_path(self, lang: str) -> Path:
        safe = lang.replace("/", "_").replace("..", "_")
        return self.root / f"clean_base_{safe}.pdf"

    def active_clean_base_path(self, ir: IRDocument) -> Path:
        name = ir.doc_meta.clean_base_pdf or "clean_base.pdf"
        path = self.root / name
        if path.exists():
            return path
        return self.shared_clean_base_path

    def ensure_lang_clean_base(self, lang: str, ir: IRDocument) -> Path:
        """Copy-on-Write: create clean_base_{lang}.pdf from shared clean_base.pdf if needed."""
        lang_path = self.lang_clean_base_path(lang)
        if not lang_path.exists():
            shutil.copy2(self.shared_clean_base_path, lang_path)
        ir.doc_meta.clean_base_pdf = lang_path.name
        return lang_path

    def revert_lang_clean_base_if_clean(self, lang: str, ir: IRDocument) -> None:
        """If no page has custom lock override, point ir back to shared clean_base.pdf."""
        if not any(p.has_custom_lock_override for p in ir.pages):
            ir.doc_meta.clean_base_pdf = "clean_base.pdf"

    @staticmethod
    def _atomic_write_text(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=path.suffix)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            for attempt in range(6):
                try:
                    os.replace(tmp, path)
                    return
                except PermissionError:
                    if attempt == 5:
                        raise
                    time.sleep(min(0.15, 0.015 * (2**attempt)))
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    @staticmethod
    def _read_text_with_retry(path: Path) -> str:
        for attempt in range(6):
            try:
                return path.read_text(encoding="utf-8")
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(min(0.15, 0.015 * (2**attempt)))
        return path.read_text(encoding="utf-8")

    def save_base_ir(self, ir: IRDocument) -> Path:
        self._atomic_write_text(self.base_ir_path, ir.model_dump_json())
        return self.base_ir_path

    def load_base_ir(self) -> IRDocument:
        if not self.base_ir_path.exists():
            raise FidelPDFError(ERR_JOB_NOT_FOUND, f"base_ir.json not found in {self.root}", 404)
        return IRDocument.model_validate_json(self._read_text_with_retry(self.base_ir_path))

    def save_lang_ir(
        self,
        lang: str,
        ir: IRDocument,
        expected_revision: Optional[int] = None,
    ) -> Path:
        path = self.lang_ir_path(lang)
        if expected_revision is not None and path.exists():
            current = json.loads(self._read_text_with_retry(path)).get("ir_revision", 1)
            if current != expected_revision:
                raise FidelPDFError(
                    ERR_IR_CONFLICT,
                    f"IR revision conflict: expected {expected_revision}, got {current}",
                    409,
                )
            ir.ir_revision = current + 1
        self._atomic_write_text(path, ir.model_dump_json())
        return path

    def load_lang_ir(self, lang: str) -> IRDocument:
        path = self.lang_ir_path(lang)
        if not path.exists():
            raise FidelPDFError(ERR_JOB_NOT_FOUND, f"ir_{lang}.json not found in {self.root}", 404)
        return IRDocument.model_validate_json(self._read_text_with_retry(path))
