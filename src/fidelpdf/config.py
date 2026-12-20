"""Runtime configuration and .env loader for FidelPDF."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class LayoutConfig:
    """Global type-scale solver knobs (docs/TYPE_SCALE_SOLVER.md §11).

    `engine="legacy"` keeps the historical per-block auto-fit; `"global"` additionally
    normalizes every style group onto one scale. Default stays legacy until A/B is clean.
    """

    engine: str = "legacy"
    font_scale_sync: str = "page"
    floor_ratio: float = 0.85
    floor_pt: float = 9.0
    tolerance: float = 0.10
    quantile: float = 0.9
    table_policy: str = "preserve"

    @classmethod
    def from_env(cls) -> "LayoutConfig":
        load_dotenv_file()

        def _float(name: str, default: float) -> float:
            try:
                return float(os.getenv(name, str(default)))
            except (TypeError, ValueError):
                return default

        engine = (os.getenv("FIDELPDF_LAYOUT_ENGINE", "legacy") or "legacy").strip().lower()
        if engine not in ("legacy", "global"):
            engine = "legacy"
        sync = (os.getenv("FIDELPDF_FONT_SCALE_SYNC", "page") or "page").strip().lower()
        if sync not in ("off", "page", "doc"):
            sync = "page"
        table_policy = (os.getenv("FIDELPDF_TABLE_SIZE_POLICY", "preserve") or "preserve").strip().lower()
        if table_policy not in ("preserve", "unify"):
            table_policy = "preserve"
        return cls(
            engine=engine,
            font_scale_sync=sync,
            floor_ratio=min(1.0, max(0.5, _float("FIDELPDF_READABLE_FLOOR_RATIO", 0.85))),
            floor_pt=max(4.0, _float("FIDELPDF_READABLE_FLOOR_PT", 9.0)),
            tolerance=min(0.5, max(0.0, _float("FIDELPDF_FONT_SCALE_TOLERANCE", 0.10))),
            quantile=min(1.0, max(0.0, _float("FIDELPDF_FONT_SCALE_QUANTILE", 0.9))),
            table_policy=table_policy,
        )


def load_dotenv_file(dotenv_path: Path | None = None) -> dict[str, str]:
    """Read key=value pairs from .env without overriding explicit process environment vars."""
    loaded: dict[str, str] = {}
    candidates = [dotenv_path] if dotenv_path else [Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"]
    for cand in candidates:
        if cand is None or not cand.is_file():
            continue
        for raw_line in cand.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                loaded[key] = val
                os.environ.setdefault(key, val)
        break
    return loaded


@dataclass
class LLMConfig:
    base_url: str = ""
    api_key: str = ""
    model: str = "deepseek-v4.1-flash"
    trust_env: bool = False
    timeout: float = 90.0
    max_concurrency: int = 8
    disable_thinking: bool = True

    @classmethod
    def from_env(cls, dotenv_path: Path | None = None) -> "LLMConfig":
        load_dotenv_file(dotenv_path)
        base_url = (
            os.getenv("FIDELPDF_BASE_URL")
            or os.getenv("OPENAI_BASE_URL")
            or "https://wincode.winning.com.cn/ai/v1"
        ).rstrip("/")
        api_key = os.getenv("FIDELPDF_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
        model = os.getenv("FIDELPDF_MODEL") or os.getenv("OPENAI_MODEL") or "deepseek-v4.1-flash"
        trust_env = os.getenv("FIDELPDF_TRUST_ENV", "0") == "1"
        timeout = float(os.getenv("FIDELPDF_LLM_TIMEOUT", "90"))
        max_conc = int(os.getenv("FIDELPDF_MAX_CONCURRENCY", "8"))
        disable_thinking = os.getenv("FIDELPDF_DISABLE_THINKING", "1") != "0"
        return cls(
            base_url=base_url,
            api_key=api_key,
            model=model,
            trust_env=trust_env,
            timeout=timeout,
            max_concurrency=max_conc,
            disable_thinking=disable_thinking,
        )



@dataclass
class TranslationConfig:
    """Persistent Translation Memory (TM) and cache mode settings."""

    tm_path: Optional[Path] = None
    cache_mode: str = "reuse"

    @classmethod
    def from_env(cls, dotenv_path: Path | None = None) -> "TranslationConfig":
        load_dotenv_file(dotenv_path)
        raw_tm = (os.getenv("FIDELPDF_TM_PATH") or "").strip()
        if not raw_tm or raw_tm.lower() in ("off", "0", "none"):
            tm_path: Optional[Path] = None
        else:
            tm_path = Path(raw_tm)
        cache_mode = (os.getenv("FIDELPDF_CACHE_MODE", "reuse") or "reuse").strip().lower()
        if cache_mode not in ("reuse", "replay", "strict"):
            cache_mode = "reuse"
        return cls(tm_path=tm_path, cache_mode=cache_mode)
