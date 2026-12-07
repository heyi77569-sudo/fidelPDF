"""Runtime configuration and .env loader for FidelPDF."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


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
