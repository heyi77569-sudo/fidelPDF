"""Persistent SQLite Translation Memory (TM), replay guard, and LLM token telemetry."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

LLM_STAGES: tuple[str, ...] = (
    "prescan_glossary",
    "outlines",
    "translate_batch",
    "translate_retry",
    "flow_link",
    "shorten",
)

_WS_RE = re.compile(r"\s+")


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _sha256_hex(raw: str, length: int = 32) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:length]


def _empty_stage_usage() -> dict[str, int]:
    return {
        "calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "cached_tokens": 0,
        "total_tokens": 0,
    }


def _contains_term(term: str, haystack: str) -> bool:
    """Substring for CJK, word-boundary for Latin (matching pass6_translator._contains_term)."""
    if not term or not haystack:
        return False
    if term.isascii() and any(ch.isalpha() for ch in term):
        return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", haystack) is not None
    return term in haystack


def normalize_src_for_reuse(text: str) -> str:
    """Strip & collapse whitespace runs while preserving {{KEEP_n}} and <sN> markers."""
    return _WS_RE.sub(" ", (text or "").strip())


def budget_bucket(budget: Optional[int]) -> str:
    """Map an integer character budget into a coarse reuse bucket."""
    if budget is None:
        return "none"
    if budget <= 16:
        return "tight"
    if budget <= 48:
        return "medium"
    return "wide"


def block_glossary_hash(
    src_text: str,
    glossary: Optional[dict[str, str]],
    matcher: Any = None,
) -> str:
    """Hash ONLY glossary entries that actually match ``src_text`` (12 hex chars, or '')."""
    if not glossary:
        return ""
    haystack = (src_text or "").casefold()
    if not haystack:
        return ""
    contains = matcher if callable(matcher) else _contains_term
    hits: dict[str, str] = {}
    for term, rendered in sorted(glossary.items(), key=lambda kv: str(kv[0])):
        s = str(term or "").strip()
        if not s:
            continue
        if len(s) == 1 and s.isascii():
            continue
        if contains(s.casefold(), haystack):
            hits[s] = str(rendered)
    if not hits:
        return ""
    return _sha256_hex(json.dumps(hits, ensure_ascii=False, sort_keys=True), length=12)


def is_mock_model(model_name: str) -> bool:
    """True for deterministic/mock providers whose outputs must never enter persistent TM."""
    name = (model_name or "").strip().lower()
    return name == "mock-deterministic" or name.startswith("mock")


class ReplayCacheMissError(RuntimeError):
    """Raised in ``cache_mode='replay'`` when one or more required items miss the TM."""

    def __init__(self, missing_items: list[dict[str, Any]]) -> None:
        self.missing_items = list(missing_items)
        lines = [f"Replay cache miss: {len(self.missing_items)} item(s) not found in TM"]
        for item in self.missing_items[:20]:
            kind = item.get("kind", "block")
            p_idx = item.get("page_index", -1)
            bid = item.get("block_id", "")
            prev = str(item.get("src_preview", "")).replace("\n", " ")[:60]
            lines.append(f"  - [{kind}] p{p_idx} {bid}: {prev}")
        if len(self.missing_items) > 20:
            lines.append(f"  ... and {len(self.missing_items) - 20} more")
        super().__init__("\n".join(lines))


@dataclass
class CacheStats:
    """Per-translation-run cache hit counters and rolled-up LLM token telemetry."""

    blocks_total: int = 0
    passthrough_skipped: int = 0
    dedup_reused: int = 0
    l1_hits: int = 0
    l2_reuse_hits: int = 0
    llm_translated: int = 0
    llm_retries: int = 0
    llm_fallbacks: int = 0
    glossary_cached: int = 0
    outlines_cached: int = 0
    shorten_cached: int = 0
    shorten_llm_calls: int = 0
    last_error: Optional[str] = None
    circuit_broken: bool = False
    usage_by_stage: dict[str, dict[str, int]] = field(
        default_factory=lambda: {stage: _empty_stage_usage() for stage in LLM_STAGES}
    )

    def merge_usage(self, usage_by_stage: Optional[dict[str, dict[str, int]]]) -> None:
        if not usage_by_stage:
            return
        for stage, vals in usage_by_stage.items():
            if not isinstance(vals, dict):
                continue
            bucket = self.usage_by_stage.setdefault(stage, _empty_stage_usage())
            for k in ("calls", "prompt_tokens", "completion_tokens", "cached_tokens", "total_tokens"):
                bucket[k] = int(vals.get(k, 0) or 0)

    def to_dict(self) -> dict[str, Any]:
        stages: dict[str, dict[str, int]] = {}
        totals = _empty_stage_usage()
        for stage in LLM_STAGES:
            vals = dict(self.usage_by_stage.get(stage) or _empty_stage_usage())
            stages[stage] = vals
            for k in totals:
                totals[k] += int(vals.get(k, 0) or 0)
        for stage, vals in self.usage_by_stage.items():
            if stage in stages:
                continue
            clean = dict(vals or _empty_stage_usage())
            stages[stage] = clean
            for k in totals:
                totals[k] += int(clean.get(k, 0) or 0)
        out: dict[str, Any] = {
            "blocks_total": self.blocks_total,
            "passthrough_skipped": self.passthrough_skipped,
            "dedup_reused": self.dedup_reused,
            "l1_hits": self.l1_hits,
            "l2_reuse_hits": self.l2_reuse_hits,
            "llm_translated": self.llm_translated,
            "llm_retries": self.llm_retries,
            "llm_fallbacks": self.llm_fallbacks,
            "glossary_cached": self.glossary_cached,
            "outlines_cached": self.outlines_cached,
            "shorten_cached": self.shorten_cached,
            "shorten_llm_calls": self.shorten_llm_calls,
            "usage_by_stage": stages,
            "totals": totals,
        }
        if self.last_error:
            out["last_error"] = self.last_error
        if self.circuit_broken:
            out["circuit_broken"] = True
        return out


class TranslationMemoryStore:
    """Thread-safe persistent SQLite Translation Memory with WAL mode."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA busy_timeout=5000;")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS block_translations (
                    exact_key TEXT PRIMARY KEY,
                    model TEXT NOT NULL,
                    src_lang TEXT NOT NULL,
                    dst_lang TEXT NOT NULL,
                    preset TEXT NOT NULL,
                    prompt_rev TEXT NOT NULL,
                    budget_bucket TEXT NOT NULL,
                    has_spans INTEGER NOT NULL,
                    block_glossary_hash TEXT NOT NULL,
                    norm_src_hash TEXT NOT NULL,
                    src_text TEXT NOT NULL,
                    dst_text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    hit_count INTEGER DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_bt_reuse
                    ON block_translations(model, src_lang, dst_lang, has_spans, norm_src_hash);
                CREATE TABLE IF NOT EXISTS aux_cache (
                    kind TEXT NOT NULL,
                    cache_key TEXT NOT NULL,
                    model TEXT NOT NULL,
                    dst_lang TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (kind, cache_key)
                );
                """
            )
            self._conn.commit()

    @staticmethod
    def make_exact_key(
        prompt_rev: str,
        model: str,
        src_lang: str,
        dst_lang: str,
        preset: str,
        block_g_hash: str,
        b_bucket: str,
        has_spans: bool,
        src_text: str,
    ) -> str:
        raw = (
            f"{prompt_rev}|{model}|{src_lang}|{dst_lang}|{preset}|"
            f"{block_g_hash}|{b_bucket}|{int(bool(has_spans))}|{src_text}"
        )
        return _sha256_hex(raw, length=32)

    @staticmethod
    def make_norm_src_hash(src_text: str) -> str:
        return _sha256_hex(normalize_src_for_reuse(src_text), length=32)

    def get_exact(self, exact_key: str) -> Optional[str]:
        with self._lock:
            row = self._conn.execute(
                "SELECT dst_text FROM block_translations WHERE exact_key = ?",
                (exact_key,),
            ).fetchone()
            if row is None:
                return None
            self._conn.execute(
                "UPDATE block_translations SET hit_count = COALESCE(hit_count, 0) + 1 WHERE exact_key = ?",
                (exact_key,),
            )
            self._conn.commit()
            return str(row[0])

    def get_reuse(
        self,
        model: str,
        src_lang: str,
        dst_lang: str,
        has_spans: bool,
        src_text: str,
    ) -> Optional[str]:
        norm_hash = self.make_norm_src_hash(src_text)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT exact_key, dst_text FROM block_translations
                WHERE model = ? AND src_lang = ? AND dst_lang = ?
                  AND has_spans = ? AND norm_src_hash = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT 1
                """,
                (model, src_lang, dst_lang, int(bool(has_spans)), norm_hash),
            ).fetchone()
            if row is None:
                return None
            self._conn.execute(
                "UPDATE block_translations SET hit_count = COALESCE(hit_count, 0) + 1 WHERE exact_key = ?",
                (row[0],),
            )
            self._conn.commit()
            return str(row[1])


    def put_block(
        self,
        *,
        exact_key: str,
        model: str,
        src_lang: str,
        dst_lang: str,
        preset: str,
        prompt_rev: str,
        b_bucket: str,
        has_spans: bool,
        block_g_hash: str,
        src_text: str,
        dst_text: str,
    ) -> None:
        if is_mock_model(model):
            return
        norm_hash = self.make_norm_src_hash(src_text)
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO block_translations (
                    exact_key, model, src_lang, dst_lang, preset, prompt_rev,
                    budget_bucket, has_spans, block_glossary_hash, norm_src_hash,
                    src_text, dst_text, created_at, hit_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(exact_key) DO UPDATE SET
                    dst_text = excluded.dst_text,
                    created_at = excluded.created_at
                """,
                (
                    exact_key,
                    model,
                    src_lang,
                    dst_lang,
                    preset,
                    prompt_rev,
                    b_bucket,
                    int(bool(has_spans)),
                    block_g_hash,
                    norm_hash,
                    src_text,
                    dst_text,
                    now,
                ),
            )
            self._conn.commit()

    def get_aux(self, kind: str, cache_key: str) -> Any:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM aux_cache WHERE kind = ? AND cache_key = ?",
                (kind, cache_key),
            ).fetchone()
            if row is None:
                return None
            try:
                return json.loads(str(row[0]))
            except Exception:
                return None

    def put_aux(
        self,
        kind: str,
        cache_key: str,
        model: str,
        dst_lang: str,
        payload: Any,
    ) -> None:
        if is_mock_model(model):
            return
        payload_json = json.dumps(payload, ensure_ascii=False)
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO aux_cache (kind, cache_key, model, dst_lang, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(kind, cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    created_at = excluded.created_at
                """,
                (kind, cache_key, model, dst_lang, payload_json, now),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
