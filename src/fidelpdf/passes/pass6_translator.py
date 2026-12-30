"""Pass 6: ContextTranslator (OpenAI-compatible & mock providers, glossary pre-scan, validation)."""

from __future__ import annotations

import asyncio
from collections import Counter
import contextlib
import contextvars
import difflib
import hashlib
import json
import logging
import os
import re
import statistics
import threading
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, Protocol

import httpx

from fidelpdf.config import LLMConfig
from fidelpdf.errors import WARN_PAGE_TRANSLATE_FAILED, WARN_TERM_MISS, WARN_TRANSLATE_FALLBACK
from fidelpdf.ir.schema import IRDocument, OutlineNode
from fidelpdf.langs import detect_direction, is_cjk_target, is_rtl_lang, target_language_name
from fidelpdf.passes.pass4_guard import is_typeface_specimen
from fidelpdf.tm_cache import (
    CacheStats,
    ReplayCacheMissError,
    TranslationMemoryStore,
    block_glossary_hash,
    budget_bucket,
    is_mock_model,
)

_CURRENT_LLM_STAGE: contextvars.ContextVar[str] = contextvars.ContextVar("_CURRENT_LLM_STAGE", default="other")
logger = logging.getLogger(__name__)


@contextlib.contextmanager
def _llm_stage(stage: str) -> Iterator[None]:
    tok = _CURRENT_LLM_STAGE.set(stage)
    try:
        yield
    finally:
        _CURRENT_LLM_STAGE.reset(tok)

_KEEP_SPACE_RE = re.compile(r"\{\{\s*(KEEP_\d+)\s*\}\}")
_NUM_RE = re.compile(
    r"(?<![A-Za-z_\d.])\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:万|亿|兆|thousand|million|billion))?",
    re.IGNORECASE,
)

# Bump whenever any prompt literal below changes: the disk cache keys on it, so a
# prompt edit without a bump silently replays translations produced by the old one.
PROMPT_REV = "p10"

# Cache key for cached translations that must be re-validated on every hit. Old entries
# were written before the echo check existed, so a hit cannot be trusted as-is.
_ECHO_MIN_CHARS = 24
_ECHO_COPY_RATIO = 0.82

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_KANA_RE = re.compile(r"[\u3040-\u30ff\uff66-\uff9f]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
_ARABIC_RE = re.compile(r"[\u0600-\u06ff]")
_HEBREW_RE = re.compile(r"[\u0590-\u05ff]")
_THAI_RE = re.compile(r"[\u0e00-\u0e7f]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097f]")
_GREEK_RE = re.compile(r"[\u0370-\u03ff]")
_NON_LATIN_SCRIPT_RE = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af"
    r"\u0400-\u04ff\u0600-\u06ff\u0590-\u05ff\u0e00-\u0e7f"
    r"\u0900-\u097f\u0370-\u03ff\u1100-\u11ff\uf900-\ufaff\uff66-\uff9f]"
)
_CJK_KANA_HANGUL_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_OTHER_NON_CJK_SCRIPT_RE = re.compile(
    r"[\u3040-\u30ff\uac00-\ud7af\u0400-\u04ff\u0600-\u06ff\u0590-\u05ff\u0e00-\u0e7f\u0900-\u097f\u0370-\u03ff]"
)
_ACCENTED_LATIN_RE = re.compile(r"[À-ÖØ-öø-ÿ]")
_NON_LATIN_LANG_BASES = frozenset({"zh", "ja", "ko", "ru", "ar", "he", "th", "hi", "el"})
_LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\-]*")
_LOWER_LATIN_WORD_RE = re.compile(r"\b[A-Za-z]*[a-z][A-Za-z'\-]*\b")
_URL_EMAIL_RE = re.compile(r"(?:https?://\S+|www\.\S+|\S+@\S+\.\S+)", re.IGNORECASE)
# High-frequency Simplified-Chinese-only characters absent from JIS X 0208 (Shift_JIS),
# used to catch Chinese-trained LLMs slipping into Simplified Chinese when target_lang="ja".
_SIMPLIFIED_ZH_ONLY_RE = re.compile(
    r"[为这岛们仅产动发变对导层开归录户拥换损时显术极样检测满热爱现电确种稳简紧红约级纯线组经结给统维编缩联节获蓝视观规译试详语误说请调质购账货资转软较输过运还进远连选错键长门问间阅队际隐页顺须预颜风飞马验龙齐两块纹顶见带实]"
)


def _looks_like_simplified_chinese_for_ja(clean_dst: str) -> bool:
    """True when a Japanese translation leaked Simplified Chinese characters or pure-Hanzi prose."""
    if not clean_dst:
        return False
    if _SIMPLIFIED_ZH_ONLY_RE.search(clean_dst):
        return True
    if not _KANA_RE.search(clean_dst):
        cjk_n = len(_CJK_RE.findall(clean_dst))
        if cjk_n >= 12 or ("，" in clean_dst and cjk_n >= 4):
            return True
    return False

_PRESET_INSTRUCTIONS: dict[str, str] = {
    "general": "",
    "brochure_manual": (
        "Use concise, natural marketing/technical-manual phrasing appropriate for product "
        "brochures and spec sheets; keep model numbers, series names, and technical specs crisp."
    ),
    "academic": (
        "Use formal, precise academic phrasing; preserve standard scientific nomenclature, "
        "gene/chemical symbols, and citation conventions."
    ),
    "contract_finance": (
        "Use formal, unambiguous legal/financial terminology; preserve exact obligations, "
        "defined terms, dates, amounts, and clause references."
    ),
}

_TARGET_SCRIPT_PATTERNS: dict[str, re.Pattern[str]] = {
    "ko": _HANGUL_RE,
    "ja": _KANA_RE,
    "ru": _CYRILLIC_RE,
    "ar": _ARABIC_RE,
    "he": _HEBREW_RE,
    "th": _THAI_RE,
    "hi": _DEVANAGARI_RE,
    "el": _GREEK_RE,
}


def is_already_target_language(
    src_text: str,
    src_lang: Optional[str],
    target_lang: Optional[str],
) -> bool:
    """True when a block is already written exclusively in the target language script."""
    text = _KEEP_ANY_RE.sub(" ", src_text or "").strip()
    if not text:
        return False
    src_code = (src_lang or "").strip().lower()
    tgt_code = (target_lang or "").strip().lower()
    src_base = src_code.split("-")[0]
    tgt_base = tgt_code.split("-")[0]
    # Exact same-language passthrough (e.g. zh->zh, en->en, ja->ja, de->de), while still
    # permitting explicit Simplified<->Traditional Chinese (zh vs zh-tw/zh-hant) conversion
    # and translating genuine foreign prose paragraphs embedded inside a same-language PDF.
    _zh_trad = ("zh-tw", "zh-hk", "zh-mo", "zh-hant")
    if (
        src_base
        and tgt_base
        and src_base != "auto"
        and src_base == tgt_base
        and not (tgt_base == "zh" and (src_code in _zh_trad) != (tgt_code in _zh_trad))
    ):
        lower_latin_cnt = sum(1 for w in _LATIN_WORD_RE.findall(text) if len(w) >= 3 and w[0].islower())
        if tgt_base == "zh":
            return (
                bool(_CJK_RE.search(text))
                and not _OTHER_NON_CJK_SCRIPT_RE.search(text)
                and lower_latin_cnt < 3
            )
        if tgt_base == "ja":
            return (
                bool(_KANA_RE.search(text) or _CJK_RE.search(text))
                and not _HANGUL_RE.search(text)
                and not _CYRILLIC_RE.search(text)
                and not _ARABIC_RE.search(text)
                and lower_latin_cnt < 3
            )
        if tgt_base == "ko":
            return (
                bool(_HANGUL_RE.search(text))
                and not _KANA_RE.search(text)
                and not _CYRILLIC_RE.search(text)
                and lower_latin_cnt < 3
            )
        if tgt_base in _TARGET_SCRIPT_PATTERNS:
            return bool(_TARGET_SCRIPT_PATTERNS[tgt_base].search(text)) and lower_latin_cnt < 3
        return not _NON_LATIN_SCRIPT_RE.search(text) and bool(_LATIN_WORD_RE.search(text))
    if tgt_base == "en" and src_base in _NON_LATIN_LANG_BASES:
        return (
            not _NON_LATIN_SCRIPT_RE.search(text)
            and not _ACCENTED_LATIN_RE.search(text)
            and bool(_LATIN_WORD_RE.search(text))
        )
    if tgt_base == "zh" and src_base and src_base not in ("zh", "ja", "auto"):
        return (
            bool(_CJK_RE.search(text))
            and not any(len(w) >= 3 for w in _LATIN_WORD_RE.findall(text))
            and not _OTHER_NON_CJK_SCRIPT_RE.search(text)
        )
    if tgt_base == "ko" and src_base and src_base not in ("ko", "auto"):
        return (
            bool(_HANGUL_RE.search(text))
            and not _CJK_RE.search(text)
            and not _KANA_RE.search(text)
            and not _CYRILLIC_RE.search(text)
            and not any(len(w) >= 3 for w in _LATIN_WORD_RE.findall(text))
        )
    if tgt_base == "ja" and src_base and src_base not in ("ja", "zh", "auto"):
        return (
            bool(_KANA_RE.search(text))
            and not _HANGUL_RE.search(text)
            and not _CYRILLIC_RE.search(text)
            and not any(len(w) >= 3 for w in _LATIN_WORD_RE.findall(text))
        )
    if tgt_base in ("ru", "ar", "he", "th", "hi", "el") and src_base and src_base not in (tgt_base, "auto"):
        own_re = _TARGET_SCRIPT_PATTERNS[tgt_base]
        foreign_hit = any(
            pat.search(text) for code, pat in _TARGET_SCRIPT_PATTERNS.items() if code != tgt_base
        )
        return (
            bool(own_re.search(text))
            and not _CJK_RE.search(text)
            and not foreign_hit
            and not any(len(w) >= 3 for w in _LATIN_WORD_RE.findall(text))
        )
    return False


def _target_name(ir: IRDocument) -> str:
    """English display name of the target language -- the only language token a prompt gets."""
    return target_language_name(ir.doc_meta.target_lang)


def _cmp_form(text: str) -> str:
    """Normalise text for copy detection: keep order, drop spacing/case/placeholders."""
    out = _KEEP_ANY_RE.sub("\x00", text or "")
    return re.sub(r"[\s\u3000]+", "", out).casefold()


_NON_TRANSLATABLE_URL_RE = re.compile(
    r"^(?:https?://\S+|www\.[A-Za-z0-9.-]+\.[A-Za-z]{2,}\S*|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})$",
    re.IGNORECASE,
)
_NON_TRANSLATABLE_FINANCE_CODES = frozenset(
    {"IBAN", "BIC", "SWIFT", "SEPA", "EUR", "USD", "GBP", "CHF", "JPY", "CNY", "RMB", "AUD", "CAD", "HKD", "SGD"}
)
_NON_TRANSLATABLE_UNIT_RE = re.compile(
    r"^(?:"
    r"(?:x?10[E\^]?\d+|[munpµkM]?(?:mol|eq|osm|g|l|L|U|IU|kat|m|s|Pa|Hz|V|A|W|J|Gy|Sv|Bq))"
    r"(?:/(?:[munpµkMd]?(?:l|L|g|kg|m2|m\^?2|min|h|hr|s|d|24h|uL|µL|mL|dL)))?"
    r"|mmHg|cmH2O|bpm|fL|pg|sec\.?"
    r")$",
    re.IGNORECASE,
)


def _looks_translatable(src_text: str) -> bool:
    """False for cells whose content is a code, number, unit or single symbol.

    Table cells like `-`, `1`, `mg/kg`, `mmol/l`, `SN 0523-1996`, `{{KEEP_0}}0.05`
    legitimately come back unchanged; treating them as "untranslated" would burn two
    retries each and then raise a fallback warning that blocks the QA gate.
    Single-character non-Latin ideographs (e.g. `男`, `女`, `是`, `否`) ARE translatable.
    """
    text = _KEEP_ANY_RE.sub(" ", src_text or "").strip()
    if not text:
        return False
    if _NON_LATIN_SCRIPT_RE.search(text):
        return True
    # Symbols/digits/single ASCII letters only: nothing to translate.
    if len(text.replace(" ", "")) <= 1:
        return False
    if _NON_TRANSLATABLE_URL_RE.fullmatch(text):
        return False
    if text in _NON_TRANSLATABLE_FINANCE_CODES:
        return False
    if _NON_TRANSLATABLE_UNIT_RE.fullmatch(text):
        return False
    if is_typeface_specimen(text):
        return False
    # Latin script with no CJK: keep only prose. Unit strings and codes are made of very
    # short tokens (`mg`/`kg`, `SN`, `GB`, `b:0.05`), so any token of 3+ letters marks prose.
    words = _LATIN_WORD_RE.findall(text)
    if not words:
        return False
    return any(len(w) >= 3 for w in words)


def _alpha_cmp_form(text: str) -> str:
    """Normalise only alphabetic/script letters for fuzzy echo comparison.

    Strips digits, dates, punctuation, and placeholders so a translated short label
    next to a long date/ID (e.g. `Periodo: 01/10/2026 - 31/10/2026` ->
    `Period: 01/10/2026 - 31/10/2026`) is not falsely rejected as an echo.
    """
    out = _KEEP_ANY_RE.sub("", text or "")
    return "".join(ch for ch in out if ch.isalpha()).casefold()


def looks_like_untranslated_echo(src_text: str, dst_text: str) -> str:
    """Return a non-empty reason when the model returned the source instead of translating.

    Used by the validator (so an echo never reaches the cache or the page) and by the
    cache-hit path (so entries written before this check existed cannot be replayed).
    Short Latin strings and symbol-only cells are exempt: those are legitimately identical.
    """
    if not _looks_translatable(src_text):
        return ""
    source, out = _cmp_form(src_text), _cmp_form(dst_text)
    if not source or not out:
        return ""
    if source == out:
        return "untranslated echo: output is the source text"
    src_alpha, out_alpha = _alpha_cmp_form(src_text), _alpha_cmp_form(dst_text)
    if len(src_alpha) < _ECHO_MIN_CHARS:
        return ""
    # Only a copy that is no longer than the source counts as an echo. A *longer* output
    # that contains the source is the different "copy the source, then translate it" habit,
    # which a preamble/tag also matches; flagging it here would drown the real signal.
    if len(out_alpha) > len(src_alpha):
        return ""
    if difflib.SequenceMatcher(None, src_alpha, out_alpha).ratio() >= _ECHO_COPY_RATIO:
        return "untranslated echo: output copies the source text"
    return ""


def _glossary_clause(source_text: str, glossary: Optional[dict[str, str]] = None) -> str:
    """Inject only the glossary entries the text actually mentions.

    Dumping the whole table into every request was the single biggest dilutor: with a
    300-entry glossary, ~90% of the request tokens were terms unrelated to the sentence
    being translated, and the one instruction that mattered ("translate this") competed
    with all of them. Matching per request also keeps the prompt prefix stable, which is
    what provider-side prompt caching needs.
    """
    table = glossary if glossary is not None else {}
    haystack = (source_text or "").casefold()
    if not table or not haystack:
        return ""
    hits = {
        term: rendered
        for term, rendered in table.items()
        if term and _contains_term(str(term).casefold(), haystack)
    }
    if not hits:
        return ""
    return f"Glossary (use these renderings): {json.dumps(hits, ensure_ascii=False)}. "


class TranslatorProvider(Protocol):
    model_name: str

    async def complete(self, system_prompt: str, user_prompt: str) -> str: ...


class OpenAICompatibleProvider:
    """Async OpenAI-compatible chat completion client (pooled keep-alive + non-thinking fast mode)."""

    def __init__(self, config: LLMConfig) -> None:
        self.config = config
        self.model_name = config.model
        self._client: Optional[httpx.AsyncClient] = None
        self._thinking_supported: bool = bool(config.disable_thinking)
        self._usage_lock = threading.Lock()
        self._usage_by_stage: dict[str, dict[str, int]] = {}

    def reset_usage(self) -> None:
        with self._usage_lock:
            self._usage_by_stage.clear()

    def get_usage_summary(self) -> dict[str, dict[str, int]]:
        with self._usage_lock:
            return {stage: dict(vals) for stage, vals in self._usage_by_stage.items()}

    def _record_usage(self, data: dict[str, Any]) -> None:
        usage = data.get("usage") if isinstance(data, dict) else None
        stage = _CURRENT_LLM_STAGE.get()
        if not isinstance(usage, dict):
            usage = {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
        details = usage.get("prompt_tokens_details")
        cached_tokens = int(
            usage.get("prompt_cache_hit_tokens")
            or (details.get("cached_tokens") if isinstance(details, dict) else 0)
            or 0
        )
        with self._usage_lock:
            bucket = self._usage_by_stage.setdefault(
                stage,
                {
                    "calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "cached_tokens": 0,
                    "total_tokens": 0,
                },
            )
            bucket["calls"] += 1
            bucket["prompt_tokens"] += prompt_tokens
            bucket["completion_tokens"] += completion_tokens
            bucket["cached_tokens"] += cached_tokens
            bucket["total_tokens"] += total_tokens

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                trust_env=self.config.trust_env,
                timeout=self.config.timeout,
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=16),
            )
        return self._client

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        url = f"{self.config.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self.config.model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if self._thinking_supported:
            payload["enable_thinking"] = False
            payload["thinking"] = {"type": "disabled"}
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        client = self._get_client()
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code == 400 and self._thinking_supported:
            self._thinking_supported = False
            payload.pop("enable_thinking", None)
            payload.pop("thinking", None)
            payload.pop("chat_template_kwargs", None)
            resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        self._record_usage(data)
        return str(data["choices"][0]["message"]["content"])


class MockTranslatorProvider:
    """Deterministic offline provider for CI tests and no-network verification.

    Output is ``[<lang>] <source>`` so a test can assert the translation path ran. For a
    *layout* A/B that prefix is noise: it inflates every block by 4 characters, which shows
    up as overflow on tight boxes and makes absolute overflow counts unreadable. Set
    ``FIDELPDF_MOCK_TAG=0`` to echo the source unchanged (length-neutral) when only the
    typesetter is under test.
    """

    def __init__(self, target_lang: str = "zh") -> None:
        self.target_lang = target_lang
        self.model_name = "mock-deterministic"
        self.tag_enabled = os.getenv("FIDELPDF_MOCK_TAG", "1").strip() != "0"

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        if "terminology extractor" in system_prompt.lower():
            return json.dumps({"doc_summary": "Technical Document", "glossary": {}}, ensure_ascii=False)
        if "shorten" in system_prompt.lower():
            m = re.search(r"TEXT:\s*(.*)", user_prompt, re.S)
            raw = (m.group(1).strip() if m else user_prompt).strip()
            keeps = re.findall(r"\{\{KEEP_\d+\}\}", raw)
            kept_str = " ".join(keeps)
            return f"Short: {kept_str}".strip()

        # Expect JSON object mapping block_id -> src_text inside user_prompt
        m = re.search(r"\{.*\}", user_prompt, re.S)
        if not m:
            return "{}"
        src_map: dict[str, str] = json.loads(m.group(0))
        out: dict[str, str] = {}
        tag = ""
        if self.tag_enabled:
            tag = "[译]" if self.target_lang.startswith("zh") else f"[{self.target_lang}]"
        for k, v in src_map.items():
            # Preserve all {{KEEP_n}} placeholders verbatim, and keep every <sN>...</sN> inline
            # style marker pair intact so the offline tests exercise the span write-back path.
            out[k] = f"{tag} {v}".strip() if tag else v
        return json.dumps(out, ensure_ascii=False)


def normalize_keep_tokens(text: str) -> str:
    return _KEEP_SPACE_RE.sub(r"{{\1}}", text)


_CJK_DIGITS: dict[str, int] = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "兩": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_EN_WORD_NUMS: dict[str, int] = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
}


def _parse_cjk_small_int(tok: str) -> Optional[float]:
    if not tok:
        return None
    if "百" not in tok and "十" not in tok:
        if len(tok) == 1 and tok in _CJK_DIGITS:
            return float(_CJK_DIGITS[tok])
        return None
    total = 0
    rest = tok
    if "百" in rest:
        left, rest = rest.split("百", 1)
        total += _CJK_DIGITS.get(left[-1], 1) * 100 if left else 100
    if "十" in rest:
        left, rest = rest.split("十", 1)
        clean_left = left.lstrip("零〇")
        tens = _CJK_DIGITS.get(clean_left[-1], 1) if clean_left else 1
        total += tens * 10
    clean_tail = rest.lstrip("零〇")
    if clean_tail and clean_tail[-1] in _CJK_DIGITS:
        total += _CJK_DIGITS[clean_tail[-1]]
    return float(total) if 0 <= total <= 999 else None


def _extract_spelled_numbers(text: str) -> list[float]:
    vals: list[float] = []
    for tok in re.findall(r"[零〇一二两兩三四五六七八九十百]+", text):
        v = _parse_cjk_small_int(tok)
        if v is not None:
            vals.append(v)
    for w in re.findall(r"\b[a-zA-Z]+\b", text):
        lw = w.lower()
        if lw in _EN_WORD_NUMS:
            vals.append(float(_EN_WORD_NUMS[lw]))
    return vals


def _extract_numeric_values(text: str, *, for_dst: bool = False) -> list[float]:
    cleaned = re.sub(r"\{\{KEEP_\d+\}\}", " ", text)
    if not for_dst:
        cleaned = re.sub(
            r"(?:(?<=^)|(?<=[\s(\[\"'“‘]))1(?=\s*(?:/\s*We\b|am\b|hereby\b|confirm\b|declare\b|understand\b|undertake\b))",
            " ",
            cleaned,
        )
    vals: list[float] = []
    for tok in _NUM_RE.findall(cleaned):
        low = tok.strip().lower()
        mult = 1.0
        for suf, m in (
            ("万", 1e4),
            ("亿", 1e8),
            ("兆", 1e12),
            ("thousand", 1e3),
            ("million", 1e6),
            ("billion", 1e9),
        ):
            if low.endswith(suf):
                mult = m
                low = low[: -len(suf)].strip()
                break
        try:
            vals.append(float(low.replace(",", "")) * mult)
        except ValueError:
            pass
    if for_dst:
        vals.extend(_extract_spelled_numbers(cleaned))
        for m in re.findall(r"(?<=[A-Za-z])\d+", cleaned):
            try:
                vals.append(float(m))
            except ValueError:
                pass
    return vals


def _token_literal(tok: Any) -> str:
    if tok is None:
        return ""
    if isinstance(tok, dict):
        return str(tok.get("text") or "")
    return str(getattr(tok, "text", "") or "")


_KEEP_ANY_RE = re.compile(r"\{\{KEEP_\d+\}\}")


def strip_unknown_keep_tokens(text: str, src_text: str) -> str:
    """Drop `{{KEEP_n}}` placeholders that the source never contained.

    LLMs (especially when asked to *shorten* a translation under a "preserve every {{KEEP_n}}"
    instruction) sometimes hallucinate a placeholder in a block that has none. Such a token has no
    protected-token mapping, so it would be printed literally on the page.
    """
    allowed = set(_KEEP_ANY_RE.findall(src_text or ""))
    if not text or "{{" not in text:
        return text
    out = _KEEP_ANY_RE.sub(lambda m: m.group(0) if m.group(0) in allowed else "", text)
    if out != text:
        out = re.sub(r"[ \t]{2,}", " ", out).strip()
    return out


def _contains_term(term: str, haystack: str) -> bool:
    """Substring for CJK, word-boundary for Latin (so `ion` does not match `action`)."""
    if not term or not haystack:
        return False
    if term.isascii() and any(ch.isalpha() for ch in term):
        return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", haystack) is not None
    return term in haystack


def _missing_glossary_terms(
    src_text: str, dst_text: str, glossary: Optional[dict[str, str]]
) -> list[str]:
    """Glossary pairs whose source term appears but whose target term is missing.

    The glossary is injected into every prompt, but a model can ignore it. Checking the
    output against the pairs that actually occur in the source block turns "please use these
    terms" into an enforceable contract; the caller retries once and then flags the block.
    """
    if not glossary:
        return []
    src_fold = (src_text or "").casefold()
    dst_fold = (dst_text or "").casefold()
    missing: list[str] = []
    for src_term, dst_term in glossary.items():
        s = str(src_term or "").strip()
        d = str(dst_term or "").strip()
        if not s or not d:
            continue
        # A single latin letter (a variable name) matches everywhere; only CJK single-char
        # terms are meaningful glossary entries.
        if len(s) == 1 and s.isascii():
            continue
        if _contains_term(s.casefold(), src_fold) and not _contains_term(d.casefold(), dst_fold):
            missing.append(f"{s}→{d}")
    return missing


def _strip_dnt_and_keeps(text: str, do_not_translate: Optional[list[str]]) -> str:
    """Strip {{KEEP_n}}, URLs/emails, and protected brand/model terms before script-leak checks."""
    out = _URL_EMAIL_RE.sub(" ", _KEEP_ANY_RE.sub(" ", text or ""))
    if do_not_translate:
        for term in sorted((t for t in do_not_translate if t), key=len, reverse=True):
            out = re.sub(re.escape(term), " ", out, flags=re.IGNORECASE)
    return out


def _missing_do_not_translate_terms(
    src_text: str,
    dst_text: str,
    do_not_translate: Optional[list[str]],
) -> list[str]:
    if not do_not_translate:
        return []
    src_cf = (src_text or "").casefold()
    dst_cf = (dst_text or "").casefold()
    missing: list[str] = []
    for term in do_not_translate:
        t = (term or "").strip()
        if len(t) < 2:
            continue
        t_cf = t.casefold()
        if _contains_term(t_cf, src_cf) and not _contains_term(t_cf, dst_cf):
            missing.append(t)
    return missing


def _has_partial_untranslated_english(src_text: str, dst_text: str) -> bool:
    """True when dst retains a contiguous >=6-word lowercase English phrase from src covering >=45% of dst."""
    if len(src_text or "") < 35:
        return False
    src_low = re.sub(r"\s+", " ", (src_text or "")).casefold()
    dst_nws = len(re.sub(r"\s+", "", dst_text or ""))
    if dst_nws <= 0:
        return False
    # Split on non-Latin script or sentence boundaries to isolate contiguous English runs.
    matches = list(_LOWER_LATIN_WORD_RE.finditer(dst_text or ""))
    if len(matches) < 6:
        return False
    runs: list[str] = []
    cur_start = matches[0].start()
    cur_end = matches[0].end()
    cur_cnt = 1
    for m in matches[1:]:
        between = dst_text[cur_end : m.start()]
        if re.fullmatch(r"[\s,;:\-/()'\"]+", between):
            cur_end = m.end()
            cur_cnt += 1
        else:
            if cur_cnt >= 6:
                runs.append(dst_text[cur_start:cur_end])
            cur_start, cur_end, cur_cnt = m.start(), m.end(), 1
    if cur_cnt >= 6:
        runs.append(dst_text[cur_start:cur_end])
    matched_nws = 0
    for run in runs:
        norm_run = re.sub(r"\s+", " ", run).strip(" ,;:-/()'\"").casefold()
        if norm_run and norm_run in src_low:
            matched_nws += len(re.sub(r"\s+", "", norm_run))
    return matched_nws > 0 and (matched_nws / dst_nws) >= 0.45


def validate_translation_detail(
    src_text: str,
    dst_text: str,
    protected_tokens: Optional[dict[str, Any]] = None,
    glossary: Optional[dict[str, str]] = None,
    target_lang: Optional[str] = None,
    do_not_translate: Optional[list[str]] = None,
) -> tuple[bool, str, str]:
    """Validate & self-heal {{KEEP_n}} preservation and numeric/CJK-magnitude equivalence."""
    norm_dst = normalize_keep_tokens(dst_text)
    req_keeps = re.findall(r"\{\{KEEP_\d+\}\}", src_text)

    if protected_tokens:
        for k in req_keeps:
            if k in norm_dst:
                continue
            lit = _token_literal(protected_tokens.get(k))
            if lit and lit in norm_dst:
                norm_dst = norm_dst.replace(lit, k, 1)
                continue
            # Also repair if LLM duplicated an identical-value sibling token (e.g. two {{KEEP_0}} instead of {{KEEP_1}})
            if lit:
                for k_other, tok_other in protected_tokens.items():
                    if k_other != k and _token_literal(tok_other) == lit and norm_dst.count(k_other) >= 2:
                        first_pos = norm_dst.find(k_other)
                        second_pos = norm_dst.find(k_other, first_pos + len(k_other))
                        if second_pos >= 0:
                            norm_dst = norm_dst[:second_pos] + k + norm_dst[second_pos + len(k_other) :]
                            break

    # Self-heal hallucinated placeholders that do not exist in the source block.
    norm_dst = strip_unknown_keep_tokens(norm_dst, src_text)

    missing = [k for k in req_keeps if k not in norm_dst]
    if missing:
        return False, norm_dst, f"missing placeholders {', '.join(missing)}"

    if target_lang:
        tgt_base = target_lang.split("-")[0].strip().lower()
        clean_dst = _strip_dnt_and_keeps(norm_dst, do_not_translate)
        clean_src = _strip_dnt_and_keeps(src_text, do_not_translate)
        if not is_cjk_target(target_lang):
            if _CJK_KANA_HANGUL_RE.search(clean_dst):
                return (
                    False,
                    norm_dst,
                    f"wrong target script: contains untranslated CJK characters for target {target_lang}",
                )
            if tgt_base in ("ru", "ar", "he", "th", "hi", "el") and _has_partial_untranslated_english(clean_src, clean_dst):
                return False, norm_dst, f"wrong target script: contains untranslated English phrase for target {target_lang}"
        elif tgt_base == "zh":
            foreign = (_KANA_RE, _HANGUL_RE, _CYRILLIC_RE, _ARABIC_RE, _HEBREW_RE, _THAI_RE, _DEVANAGARI_RE)
            if any(pat.search(clean_dst) for pat in foreign) or _has_partial_untranslated_english(clean_src, clean_dst):
                return False, norm_dst, f"wrong target script: contains untranslated foreign text for target {target_lang}"
        elif tgt_base == "ko":
            if len(_CJK_RE.findall(clean_dst)) >= 2 or _KANA_RE.search(clean_dst) or _CYRILLIC_RE.search(clean_dst) or _has_partial_untranslated_english(clean_src, clean_dst):
                return False, norm_dst, f"wrong target script: contains untranslated foreign text for target {target_lang}"
        elif tgt_base == "ja":
            if _HANGUL_RE.search(clean_dst) or _CYRILLIC_RE.search(clean_dst) or _ARABIC_RE.search(clean_dst) or _has_partial_untranslated_english(clean_src, clean_dst):
                return False, norm_dst, f"wrong target script: contains untranslated foreign text for target {target_lang}"
            if _looks_like_simplified_chinese_for_ja(clean_dst):
                return False, norm_dst, "wrong target script: contains Simplified Chinese instead of Japanese for target ja"

    # An echo is a *legal* placeholder/number match but not a translation. Checked after the
    # mechanical rules so a genuine placeholder error keeps its more specific reason, and
    # exempted for symbol/number/code cells that are legitimately identical in both languages.
    echo = looks_like_untranslated_echo(src_text, norm_dst)
    if echo:
        return False, norm_dst, echo

    src_nums = _extract_numeric_values(src_text, for_dst=False)
    if src_nums:
        dst_nums = _extract_numeric_values(norm_dst, for_dst=True)
        for sv in src_nums:
            if not any(abs(dv - sv) <= max(1e-3, abs(sv) * 1e-4) for dv in dst_nums):
                return False, norm_dst, f"missing numeric value {sv:g}"

    missing_dnt = _missing_do_not_translate_terms(src_text, norm_dst, do_not_translate)
    if missing_dnt:
        return False, norm_dst, f"missing protected brand/model term {', '.join(missing_dnt[:4])}"

    missing_terms = _missing_glossary_terms(src_text, norm_dst, glossary)
    if missing_terms:
        return False, norm_dst, f"missing glossary term {', '.join(missing_terms[:6])}"
    return True, norm_dst, ""


def validate_translation(
    src_text: str, dst_text: str, glossary: Optional[dict[str, str]] = None
) -> tuple[bool, str]:
    """Validate {{KEEP_n}} preservation and numeric/CJK-magnitude equivalence."""
    ok, norm, _ = validate_translation_detail(src_text, dst_text, glossary=glossary)
    return ok, norm


# ---------------------------------------------------------------------------
# W4-1 (G5): <sN> inline span markers
# ---------------------------------------------------------------------------

_SPAN_TAG_RE = re.compile(r"</?s(\d+)>")
_SPAN_PROMPT_HINT = (
    "Inline style markers <sN>...</sN> delimit bold/italic/coloured runs of the source. "
    "Keep each marker pair and apply it to the corresponding translated words; "
    "never drop, duplicate, reorder or nest them, and never translate the tag text itself."
)


def _span_ranges(blk: Any) -> list[tuple[int, int, int, bool]]:
    """Return usable (span_id, src_start, src_end, is_default) tuples ordered by position."""
    spans = getattr(blk, "spans", None) or []
    src = getattr(blk, "src_text", "") or ""
    out: list[tuple[int, int, int, bool]] = []
    for sp in spans:
        try:
            sid = int(sp.get("id"))
            s = max(0, min(int(sp.get("src_start")), len(src)))
            e = max(0, min(int(sp.get("src_end")), len(src)))
        except (TypeError, ValueError):
            continue
        if e <= s:
            continue
        out.append((sid, s, e, bool(sp.get("is_default", False))))
    out.sort(key=lambda t: (t[1], t[2]))
    return out


def wrap_inline_span_tags(blk: Any) -> str:
    """Wrap non-default styled source runs in `<sN>...</sN>` for the translation request.

    Returns the plain `src_text` untouched when the block has no deviations, when the spans overlap,
    or when a `{{KEEP_n}}` placeholder would be torn across a span boundary -- in those cases the
    safest behaviour is to translate the plain text and render it in the block's main style.
    """
    src = getattr(blk, "src_text", "") or ""
    ranges = _span_ranges(blk)
    if not src or not ranges:
        return src
    deviating = [r for r in ranges if not r[3]]
    if not deviating:
        return src
    for a, b in zip(ranges, ranges[1:]):
        if b[1] < a[2]:
            return src
    for m in re.finditer(r"\{\{KEEP_\d+\}\}", src):
        ks, ke = m.start(), m.end()
        for _sid, s, e, is_def in ranges:
            if is_def:
                continue
            if ks < s < ke or ks < e < ke:
                return src
    pieces: list[str] = []
    cursor = 0
    for sid, s, e, is_def in ranges:
        if s < cursor:
            return src
        pieces.append(src[cursor:s])
        seg = src[s:e]
        pieces.append(seg if is_def else f"<s{sid}>{seg}</s{sid}>")
        cursor = e
    pieces.append(src[cursor:])
    return "".join(pieces)


def strip_inline_span_tags(dst: str) -> tuple[str, list[tuple[int, int, int]]]:
    """Remove `<sN>` markers and report each span's accepted [start, end) range in the clean text.

    Markers are validated against a strict stack discipline. A malformed response -- unclosed tag,
    close without open, nested reopen, or interleaved `<s1>..<s2>..</s1>..</s2>` -- is rejected
    wholesale: the text is still cleaned of every literal `<sN>` token, but no ranges are reported,
    so the block degrades smoothly to its default main style.
    """
    clean_parts: list[str] = []
    stack: list[int] = []
    found: dict[int, tuple[int, int]] = {}
    opened_at: dict[int, int] = {}
    closed: set[int] = set()
    malformed = False
    cursor = 0
    emitted = 0
    for m in _SPAN_TAG_RE.finditer(dst):
        chunk = dst[cursor:m.start()]
        clean_parts.append(chunk)
        emitted += len(chunk)
        cursor = m.end()
        tag = m.group(0)
        sid = int(m.group(1))
        if tag.startswith("</"):
            if not stack or stack[-1] != sid:
                malformed = True
            else:
                stack.pop()
                closed.add(sid)
                found[sid] = (opened_at.get(sid, emitted), emitted)
            continue
        # Opening marker
        if sid in closed or sid in stack:
            malformed = True
        opened_at[sid] = emitted
        stack.append(sid)
    clean_parts.append(dst[cursor:])
    clean = "".join(clean_parts)
    # Belt-and-braces: never let a literal marker survive into dst_text.
    clean = _SPAN_TAG_RE.sub("", clean)
    if stack or malformed:
        return clean, []
    ranges = [(sid, s, e) for sid, (s, e) in found.items() if e > s]
    ranges.sort(key=lambda t: t[1])
    return clean, ranges


def apply_span_dst_ranges(blk: Any, dst: str) -> str:
    """Write parsed `dst_start`/`dst_end` back onto `blk.spans`; fall back to plain text on failure."""
    clean, ranges = strip_inline_span_tags(dst)
    spans = getattr(blk, "spans", None) or []
    if spans:
        spans = [dict(sp) for sp in spans]
    ok = bool(ranges) and bool(spans)
    if ok:
        prev_end = -1
        for _sid, s, e in ranges:
            if s < prev_end:
                ok = False
                break
            prev_end = e
    if ok:
        by_id = {sid: (s, e) for sid, s, e in ranges}
        missing = [int(sp["id"]) for sp in spans if not sp.get("is_default") and int(sp["id"]) not in by_id]
        if missing:
            ok = False
    if ok:
        for sp in spans:
            sid = int(sp["id"])
            if sid in by_id:
                sp["dst_start"], sp["dst_end"] = by_id[sid]
            else:
                sp["dst_start"] = None
                sp["dst_end"] = None
        blk.spans = spans
    elif spans:
        # Model dropped / mangled markers: keep the block as a clean single-style paragraph.
        for sp in spans:
            sp["dst_start"] = None
            sp["dst_end"] = None
        blk.spans = spans
    return clean


def _extract_json_object(raw: str) -> dict[str, str]:
    txt = raw.strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.S).strip()
    try:
        parsed = json.loads(txt)
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items()}
    except Exception:
        pass
    m = re.search(r"\{.*\}", txt, re.S)
    if m:
        parsed = json.loads(m.group(0))
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items()}
    raise ValueError("LLM response did not contain a valid JSON object")


def _visual_weight(ch: str) -> float:
    """Per-character visual width weight: CJK/full-width glyphs occupy ~1.8 latin advances."""
    code = ord(ch)
    if (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0x3040 <= code <= 0x30FF
        or 0xAC00 <= code <= 0xD7AF
        or 0xFF00 <= code <= 0xFF60
        or 0x3000 <= code <= 0x303F
        or 0xF900 <= code <= 0xFAFF
    ):
        return 1.8
    return 1.0


def _split_flow_translation(text: str, ratios: list[float]) -> list[str]:
    """Split merged flow_link translation at word/punctuation boundaries, never cutting {{KEEP_n}}.

    Cut points are chosen by cumulative *visual width* rather than raw character count so a
    mixed CJK/Latin sentence is divided evenly on the page, not evenly by codepoint index.
    """
    if len(ratios) <= 1:
        return [text]
    # Protect {{KEEP_n}} spans as atomic ranges
    protected = [(m.start(), m.end()) for m in re.finditer(r"\{\{KEEP_\d+\}\}", text)]

    def is_inside_protected(idx: int) -> bool:
        return any(s < idx < e for s, e in protected)

    total_len = len(text)
    if total_len == 0:
        return [""] * len(ratios)

    weights = [_visual_weight(ch) for ch in text]
    cum_w: list[float] = [0.0]
    for w in weights:
        cum_w.append(cum_w[-1] + w)
    total_w = cum_w[-1] or 1.0

    def index_at_weight(target_w: float) -> int:
        lo, hi = 0, total_len
        while lo < hi:
            mid = (lo + hi) // 2
            if cum_w[mid] < target_w:
                lo = mid + 1
            else:
                hi = mid
        return lo

    cuts: list[int] = [0]
    acc = 0.0
    for r in ratios[:-1]:
        acc += r
        target = max(cuts[-1], min(total_len, index_at_weight(acc * total_w)))
        # Search nearby whitespace or CJK boundary
        best = target
        for delta in range(0, min(40, total_len)):
            for cand in (target + delta, target - delta):
                if cuts[-1] < cand < total_len and not is_inside_protected(cand):
                    if text[cand - 1].isspace() or text[cand - 1] in ",.;:，。；：":
                        best = cand
                        break
            else:
                continue
            break
        while best < total_len and is_inside_protected(best):
            best += 1
        cuts.append(best)
    cuts.append(total_len)
    return [text[cuts[i] : cuts[i + 1]].strip() for i in range(len(ratios))]


def _merge_flow_span_src(members: list[tuple[int, Any]]) -> tuple[str, list[dict[int, int]], bool]:
    """Merge flow_link members while renumbering inline <sN> tags globally so styles survive splitting."""
    tagged_parts = [wrap_inline_span_tags(m[1]) for m in members]
    has_any = any(tp != (m[1].src_text or "") for tp, m in zip(tagged_parts, members))
    if not has_any:
        return " ".join(m[1].src_text for m in members), [{} for _ in members], False

    merged_parts: list[str] = []
    global_to_local: list[dict[int, int]] = []
    next_gid = 0
    for tp in tagged_parts:
        local_to_global: dict[int, int] = {}
        g2l: dict[int, int] = {}

        def _remap(m: re.Match[str]) -> str:
            nonlocal next_gid
            lid = int(m.group(1))
            if lid not in local_to_global:
                local_to_global[lid] = next_gid
                g2l[next_gid] = lid
                next_gid += 1
            gid = local_to_global[lid]
            return f"</s{gid}>" if m.group(0).startswith("</") else f"<s{gid}>"

        merged_parts.append(_SPAN_TAG_RE.sub(_remap, tp))
        global_to_local.append(g2l)
    return " ".join(merged_parts), global_to_local, True


def _split_flow_translation_with_spans(
    translated: str,
    ratios: list[float],
    member_maps: list[dict[int, int]],
) -> list[str]:
    """Split a merged flow translation with global <sG> tags back into per-member local <sL> strings."""
    if len(ratios) <= 1:
        g2l = member_maps[0] if member_maps else {}
        if not g2l or not _SPAN_TAG_RE.search(translated):
            return [translated]
        return [_SPAN_TAG_RE.sub(lambda m: (f"</s{g2l[int(m.group(1))]}>" if m.group(0).startswith("</") else f"<s{g2l[int(m.group(1))]}>") if int(m.group(1)) in g2l else "", translated)]
    if not _SPAN_TAG_RE.search(translated):
        return _split_flow_translation(translated, ratios)

    plain, ranges = strip_inline_span_tags(translated)
    if not ranges:
        return _split_flow_translation(plain, ratios)
    plain_parts = _split_flow_translation(plain, ratios)
    # Build character-level interval boundaries inside `plain` matching `plain_parts`.
    part_bounds: list[tuple[int, int]] = []
    cur = 0
    for pp in plain_parts:
        idx = plain.find(pp, cur) if pp else cur
        if idx < 0:
            idx = cur
        end = idx + len(pp)
        part_bounds.append((idx, end))
        cur = end

    out: list[str] = []
    for i, (ps, pe) in enumerate(part_bounds):
        g2l = member_maps[i] if i < len(member_maps) else {}
        sub = plain[ps:pe]
        # Attach global span tags that overlap this slice (mapped to local IDs for this member).
        events: list[tuple[int, int, str]] = []
        for gid, rs, re_end in ranges:
            if gid not in g2l:
                continue
            os_i, oe_i = max(rs, ps) - ps, min(re_end, pe) - ps
            if oe_i <= os_i:
                continue
            lid = g2l[gid]
            events.append((os_i, 1, f"<s{lid}>"))
            events.append((oe_i, 0, f"</s{lid}>"))
        if not events:
            out.append(sub)
            continue
        events.sort(key=lambda t: (t[0], t[1]))
        buf: list[str] = []
        pos = 0
        for off, _kind, tag in events:
            buf.append(sub[pos:off])
            buf.append(tag)
            pos = off
        buf.append(sub[pos:])
        out.append("".join(buf))
    return out


class _DiskCache:
    def __init__(self, path: Optional[Path]) -> None:
        self.path = path
        self.data: dict[str, str] = {}
        if path and path.is_file():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                self.data = {}

    @staticmethod
    def make_key(model: str, src: str, dst: str, preset: str, g_hash: str, text: str) -> str:
        # PROMPT_REV leads: editing a prompt without bumping it would silently replay
        # translations produced under the old prompt, making the edit impossible to measure.
        raw = f"{PROMPT_REV}|{model}|{src}|{dst}|{preset}|{g_hash}|{text}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def get(self, key: str) -> Optional[str]:
        return self.data.get(key)

    def put(self, key: str, val: str) -> None:
        self.data[key] = val

    def flush(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")


def _summarize_llm_error(exc: Exception) -> str:
    """Compact, secret-free error description for logs, IR stats, and UI status."""
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        code = exc.response.status_code
        reason = (exc.response.reason_phrase or "").strip()
        return f"HTTP {code} {reason}".strip()[:160]
    msg = " ".join(str(exc or "").split())
    name = type(exc).__name__
    return (f"{name}: {msg}" if msg else name)[:160]


def _is_fatal_provider_error(exc: Exception) -> bool:
    """Errors that will never succeed by splitting a batch into smaller chunks."""
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        return exc.response.status_code in (401, 403, 404)
    return isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, ConnectionError))


def _is_transport_error(exc: Exception) -> bool:
    """Provider/network/timeout/5xx failure rather than malformed model JSON."""
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        return exc.response.status_code in (401, 403, 404, 429) or exc.response.status_code >= 500
    return isinstance(exc, (httpx.HTTPError, TimeoutError, ConnectionError, OSError))


async def _call_with_backoff(fn: Callable[[], Any], retries: int = 3) -> Any:
    delays = [2.0, 5.0, 10.0]
    last_exc: Optional[Exception] = None
    for attempt in range(retries):
        try:
            return await fn()
        except Exception as exc:
            last_exc = exc
            if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None and exc.response.status_code in (401, 403, 404):
                raise
            if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)) and attempt >= 1:
                raise
            if attempt < retries - 1:
                await asyncio.sleep(delays[min(attempt, len(delays) - 1)])
    raise last_exc  # type: ignore[misc]


async def _call_stage_with_backoff(
    provider: TranslatorProvider,
    stage: str,
    sys_p: str,
    usr_p: str,
    retries: int = 2,
) -> str:
    async def _do() -> str:
        with _llm_stage(stage):
            return await provider.complete(sys_p, usr_p)

    return await _call_with_backoff(_do, retries=retries)


def _sanitize_extracted_glossary(raw_glossary: dict[str, str], target_lang: Optional[str]) -> dict[str, str]:
    """Drop bogus LLM-extracted glossary entries (e.g. English definitions instead of target terms)."""
    cjk_tgt = is_cjk_target(target_lang)
    cleaned: dict[str, str] = {}
    for k, v in raw_glossary.items():
        term = str(k).strip()
        val = str(v).strip()
        if not term or not val or term.casefold() == val.casefold():
            continue
        # Reject long dictionary-style definitions / explanations.
        if len(val) > max(int(len(term) * 3.5), 48) or len(val.split()) > 10:
            continue
        if len(val) > 24 and val.endswith((".", "。", "!", "?")):
            continue
        if cjk_tgt and not _CJK_RE.search(val):
            # Multi-word or >8 char non-CJK value for a CJK target is an untranslated phrase/definition.
            if " " in val or len(val) > 8:
                continue
        if not cjk_tgt and _CJK_RE.search(val):
            # CJK characters in a non-CJK target rendering mean the model kept/rephrased the source.
            continue
        cleaned[term] = val
    return cleaned


_DNT_STOP_WORDS = frozenset(
    {
        "the", "and", "for", "with", "from", "this", "that", "note", "page",
        "table", "figure", "section", "total", "date", "name", "type", "model",
        "status", "not available", "not applicable", "yes", "no", "all", "new",
    }
)


def _sanitize_do_not_translate(
    raw_items: Any,
    doc_text: str,
    user_glossary: Optional[dict[str, str]],
    target_lang: Optional[str] = None,
) -> list[str]:
    if not isinstance(raw_items, list):
        return []
    user_keys = {str(k).strip().casefold() for k in (user_glossary or {}) if k}
    doc_cf = (doc_text or "").casefold()
    latin_tgt = bool(target_lang) and not is_cjk_target(target_lang) and not is_rtl_lang(target_lang) and (target_lang or "").split("-")[0].lower() not in ("ru", "th", "hi", "el", "uk", "bg")
    seen: set[str] = set()
    out: list[str] = []
    for item in raw_items:
        if not isinstance(item, str):
            continue
        term = item.strip()
        if not (2 <= len(term) <= 32) or len(term.split()) > 4:
            continue
        if len(re.findall(r"[A-Za-z]", term)) < 2:
            continue
        # Never keep foreign-script phrases (e.g. 'SBIハイブリッド預金', 'NZドル') in DNT for non-CJK/Latin targets.
        if target_lang and not is_cjk_target(target_lang) and re.search(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]", term):
            continue
        if latin_tgt and _NON_LATIN_SCRIPT_RE.search(term):
            continue
        # For CJK targets, never lock translatable institutional/academic names (e.g. "Syracuse University",
        # "University Registrar") in DNT — otherwise transcripts mix raw English university titles into Chinese/Japanese.
        if target_lang and is_cjk_target(target_lang) and re.search(
            r"\b(?:university|college|registrar|hospital|ministry|department|faculty|school|transcript|office|court|committee|academy)\b",
            term,
            re.IGNORECASE,
        ):
            continue
        low = term.casefold()
        if low in _DNT_STOP_WORDS or low in user_keys or low in seen:
            continue
        if doc_cf and low not in doc_cf:
            continue
        seen.add(low)
        out.append(term)
        if len(out) >= 25:
            break
    return out


_ACRONYM_DEF_RE = re.compile(
    r"([A-Z][A-Za-z\-]+(?:\s+[A-Za-z][A-Za-z\-]+){1,5})\s*\(([A-Z][A-Z0-9\-/]{1,10})\)"
)
_TITLE_CASE_PHRASE_RE = re.compile(
    r"\b([A-Z][A-Za-z\-]+(?:\s+(?:(?:of|for|and|in|on|the|de|du|von|van)\s+)?[A-Z][A-Za-z\-]+){1,4})\b"
)
_CJK_TERM_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_LEADING_STOP_RE = re.compile(r"^(?:the|a|an|in|of|and|or|for|to|with|by|from|at|as|this|that)\s+", re.I)
_TERM_SKIP_WORDS = frozenset({
    "figure", "table", "page", "section", "chapter", "appendix", "note", "notes", "example",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
    "all rights", "table of contents", "revision date", "initial date", "page number",
})
_CJK_TERM_STOP = frozenset({
    "我们", "可以", "进行", "通过", "以及", "因为", "如果", "或者", "所有", "其他", "包括",
    "用于", "显示", "参考", "说明", "注意", "例如", "以上", "以下", "如下", "其中", "这些",
    "这个", "一个", "没有", "不能", "需要", "应该", "同时", "并且", "但是", "关于", "对于",
    "根据", "按照", "使用", "支持", "提供", "具有", "相关", "不同", "可能", "确保", "避免",
})


def _harvest_doc_term_candidates(ir: IRDocument, max_candidates: int = 40) -> list[str]:
    """0-Token full-document harvester for acronym defs, repeated proper nouns, and CJK terms."""
    acronyms: list[str] = []
    acronym_seen: set[str] = set()
    title_counts: Counter[str] = Counter()
    title_display: dict[str, str] = {}
    cjk_counts: Counter[str] = Counter()
    cjk_blocks: dict[str, set[str]] = {}

    for page in ir.pages:
        for blk in page.blocks:
            if getattr(blk, "locked", False):
                continue
            txt = (getattr(blk, "src_text", "") or "").strip()
            if not txt:
                continue
            # P1: Parenthetical acronym definitions across the whole document
            for m in _ACRONYM_DEF_RE.finditer(txt):
                full_name = _LEADING_STOP_RE.sub("", re.sub(r"\s+", " ", m.group(1)).strip())
                abbr = m.group(2).strip()
                if len(full_name) < 4 or len(full_name) > 80:
                    continue
                if full_name.casefold() in _TERM_SKIP_WORDS:
                    continue
                key = f"{full_name.casefold()}|{abbr.casefold()}"
                if key not in acronym_seen:
                    acronym_seen.add(key)
                    acronyms.append(f"{full_name} ({abbr})")
            # P2: Repeated Title-Case multi-word proper nouns / organizations
            for m in _TITLE_CASE_PHRASE_RE.finditer(txt):
                phrase = re.sub(r"\s+", " ", m.group(1)).strip()
                if len(phrase) < 5 or len(phrase) > 70:
                    continue
                cf = phrase.casefold()
                first_tok = cf.split()[0]
                if cf in _TERM_SKIP_WORDS or first_tok in _TERM_SKIP_WORDS:
                    continue
                if phrase.isupper() and len(phrase.split()) > 3:
                    continue
                title_counts[cf] += 1
                title_display.setdefault(cf, phrase)
            # P3: Repeated CJK 2-6 char n-gram terms across >=2 distinct blocks
            for run_m in _CJK_TERM_RE.finditer(txt):
                run = run_m.group(0)
                rlen = len(run)
                if rlen < 2:
                    continue
                if rlen <= 6 and run not in _CJK_TERM_STOP:
                    cjk_counts[run] += 1
                    cjk_blocks.setdefault(run, set()).add(blk.id)
                for n_sz in (4, 3, 2, 5, 6):
                    if n_sz >= rlen:
                        continue
                    for idx in range(rlen - n_sz + 1):
                        tok = run[idx : idx + n_sz]
                        if tok in _CJK_TERM_STOP:
                            continue
                        cjk_counts[tok] += 1
                        cjk_blocks.setdefault(tok, set()).add(blk.id)

    out: list[str] = []
    seen_out: set[str] = set()

    def _add(item: str) -> None:
        key = item.casefold()
        if key not in seen_out and len(out) < max_candidates:
            seen_out.add(key)
            out.append(item)

    for a in acronyms:
        _add(a)
    for cf, cnt in title_counts.most_common():
        if cnt < 2:
            break
        _add(title_display[cf])
    cjk_ranked = [
        (tok, cnt)
        for tok, cnt in cjk_counts.items()
        if cnt >= 3 and len(cjk_blocks.get(tok, ())) >= 2
    ]
    cjk_ranked.sort(key=lambda kv: (kv[1], len(kv[0])), reverse=True)
    kept_cjk: list[tuple[str, int]] = []
    for tok, cnt in cjk_ranked:
        if any(tok in prev and cnt <= prev_cnt for prev, prev_cnt in kept_cjk):
            continue
        kept_cjk.append((tok, cnt))
        _add(tok)
    return out


def _build_stratified_prescan_sample(ir: IRDocument, max_lines: int = 45, max_chars: int = 2800) -> str:
    n = len(ir.pages)
    if n == 0:
        return ""
    page_idxs = sorted({int(round(i * (n - 1) / 7)) for i in range(8)}) if n > 8 else list(range(n))
    lines: list[str] = [o.src_title.strip() for o in ir.outlines[:20] if (o.src_title or "").strip()]
    per_page_limit = max(4, (max_lines - min(len(lines), 12)) // max(len(page_idxs), 1))
    role_prio = {"title": 0, "table_cell": 1, "caption": 1, "list_item": 2, "paragraph": 2}
    for pi in page_idxs:
        pg = ir.pages[pi]
        cands = [
            b for b in pg.blocks
            if not b.locked and (b.src_text or "").strip() and b.block_type not in ("header", "footer")
        ]
        cands.sort(key=lambda b: (role_prio.get(b.block_type, 3), b.reading_order))
        taken = 0
        for b in cands:
            lines.append(b.src_text.strip())
            taken += 1
            if taken >= per_page_limit:
                break
    out: list[str] = []
    cur_len = 0
    seen: set[str] = set()
    for ln in lines:
        key = ln.casefold()
        if key in seen:
            continue
        seen.add(key)
        if cur_len + len(ln) > max_chars or len(out) >= max_lines:
            break
        out.append(ln)
        cur_len += len(ln) + 1
    candidates = _harvest_doc_term_candidates(ir)
    if candidates:
        cand_line = "CANDIDATE_TERMS (across all pages): " + ", ".join(candidates)
        out.append(cand_line[:600])
    return "\n".join(out)


async def _prescan_glossary(
    ir: IRDocument,
    provider: TranslatorProvider,
    user_glossary: Optional[dict[str, str]],
    *,
    tm_store: Optional[TranslationMemoryStore] = None,
    cache_mode: str = "reuse",
    stats: Optional[CacheStats] = None,
) -> None:
    skip_prescan = bool(user_glossary) and len(ir.pages) <= 2
    sample_text = _build_stratified_prescan_sample(ir)
    if sample_text and not skip_prescan:
        src_lang = ir.doc_meta.source_lang or "auto"
        dst_lang = ir.doc_meta.target_lang or "en"
        doc_text = "\n".join(
            b.src_text for p in ir.pages for b in p.blocks if not b.locked and (b.src_text or "").strip()
        )
        sample_hash = hashlib.sha256(sample_text.encode("utf-8")).hexdigest()[:24]
        legacy_key = hashlib.sha256(
            f"{provider.model_name}|{src_lang}|{dst_lang}|{sample_hash}".encode("utf-8")
        ).hexdigest()[:32]
        v2_key = hashlib.sha256(
            f"v2|{provider.model_name}|{src_lang}|{dst_lang}|{sample_hash}".encode("utf-8")
        ).hexdigest()[:32]
        g_key = hashlib.sha256(
            f"v3|{provider.model_name}|{src_lang}|{dst_lang}|{sample_hash}".encode("utf-8")
        ).hexdigest()[:32]
        cached = tm_store.get_aux("glossary", g_key) if tm_store is not None else None
        if cached is None and tm_store is not None and cache_mode == "replay":
            cached = tm_store.get_aux("glossary", v2_key) or tm_store.get_aux("glossary", legacy_key)
        if isinstance(cached, dict):
            if stats is not None:
                stats.glossary_cached += 1
            if isinstance(cached.get("doc_summary"), str):
                ir.doc_meta.doc_summary = cached["doc_summary"]
            if isinstance(cached.get("glossary"), dict):
                merged = _sanitize_extracted_glossary(cached["glossary"], dst_lang)
                merged.update(ir.doc_meta.glossary)
                ir.doc_meta.glossary = merged
            if isinstance(cached.get("do_not_translate"), list):
                ir.doc_meta.do_not_translate = _sanitize_do_not_translate(
                    cached["do_not_translate"], doc_text, user_glossary, target_lang=dst_lang
                )
        elif cache_mode != "replay":
            sys_p = (
                "You are a terminology extractor. Return ONLY a JSON object with keys "
                "`doc_summary` (string, concise 1-sentence document overview), `glossary` "
                f"(object mapping 10-40 domain terms to concise {_target_name(ir)} translations — "
                "NOT definitions or explanations), and `do_not_translate` (array of brand names, "
                "product series names, and model codes such as Forza 60B, Nanlite, Pt100, HART, "
                "RS485 that must stay verbatim and NEVER be translated). "
                "If a `CANDIDATE_TERMS` line is provided, prioritize assigning consistent translations "
                "for those full-document terms (putting brand/model/series codes in `do_not_translate`)."
            )
            try:
                raw = await _call_stage_with_backoff(provider, "prescan_glossary", sys_p, sample_text, retries=2)
                data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))  # type: ignore[union-attr]
                payload: dict[str, Any] = {}
                if isinstance(data.get("doc_summary"), str):
                    ir.doc_meta.doc_summary = data["doc_summary"]
                    payload["doc_summary"] = data["doc_summary"]
                if isinstance(data.get("glossary"), dict):
                    merged = _sanitize_extracted_glossary(data["glossary"], dst_lang)
                    payload["glossary"] = dict(merged)
                    merged.update(ir.doc_meta.glossary)
                    ir.doc_meta.glossary = merged
                if isinstance(data.get("do_not_translate"), list):
                    dnt = _sanitize_do_not_translate(data["do_not_translate"], doc_text, user_glossary, target_lang=dst_lang)
                    ir.doc_meta.do_not_translate = dnt
                    payload["do_not_translate"] = dnt
                if tm_store is not None and payload:
                    tm_store.put_aux("glossary", g_key, provider.model_name, dst_lang, payload)
            except Exception:
                pass
    if user_glossary:
        ir.doc_meta.glossary.update(user_glossary)


async def _translate_outlines(
    ir: IRDocument,
    provider: TranslatorProvider,
    *,
    tm_store: Optional[TranslationMemoryStore] = None,
    cache_mode: str = "reuse",
    stats: Optional[CacheStats] = None,
    missing_items: Optional[list[dict[str, Any]]] = None,
) -> None:
    flat: list[OutlineNode] = []

    def collect(nodes: list[OutlineNode]) -> None:
        for n in nodes:
            flat.append(n)
            collect(n.children)

    collect(ir.outlines)
    if not flat:
        return
    dst_lang = ir.doc_meta.target_lang or "en"
    node_keys: dict[str, str] = {}
    uncached: dict[str, str] = {}
    uncached_nodes: list[OutlineNode] = []
    for n in flat:
        if not n.src_title.strip():
            continue
        o_key = hashlib.sha256(f"{provider.model_name}|{dst_lang}|{n.src_title}".encode("utf-8")).hexdigest()[:32]
        node_keys[n.id] = o_key
        cached = tm_store.get_aux("outline", o_key) if tm_store is not None else None
        if isinstance(cached, str) and cached.strip():
            n.dst_title = cached
            if stats is not None:
                stats.outlines_cached += 1
        else:
            uncached[n.id] = n.src_title
            uncached_nodes.append(n)
    if not uncached:
        return
    if cache_mode == "replay":
        if missing_items is not None:
            for n in uncached_nodes:
                missing_items.append(
                    {
                        "kind": "outline",
                        "page_index": -1,
                        "block_id": n.id,
                        "src_preview": n.src_title[:60],
                    }
                )
        return
    sys_p = (
        f"Translate PDF bookmark titles into {_target_name(ir)}. "
        f"{_glossary_clause(' '.join(uncached.values()), ir.doc_meta.glossary)}"
        "Return ONLY valid JSON mapping the exact same keys."
    )
    try:
        raw = await _call_stage_with_backoff(
            provider, "outlines", sys_p, json.dumps(uncached, ensure_ascii=False), retries=2
        )
        res = _extract_json_object(raw)
        for n in uncached_nodes:
            translated = res.get(n.id)
            if isinstance(translated, str) and translated.strip():
                n.dst_title = translated
                if tm_store is not None:
                    tm_store.put_aux("outline", node_keys[n.id], provider.model_name, dst_lang, translated)
            else:
                n.dst_title = n.src_title
    except Exception:
        for n in uncached_nodes:
            n.dst_title = n.src_title


def _reconcile_short_phrase_consistency(ir: IRDocument) -> set[int]:
    """0-Token Pass 6d: unify inconsistent translations of repeated short titles/headers/cells."""
    glossary_cf = {
        re.sub(r"\s+", " ", k.strip()).casefold(): v.strip()
        for k, v in (ir.doc_meta.glossary or {}).items()
        if k and v and k.strip() and v.strip()
    }
    groups: dict[str, list[tuple[int, Any]]] = {}
    for page in ir.pages:
        if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
            continue
        for blk in page.blocks:
            if getattr(blk, "locked", False) or getattr(blk, "llm_compressed", False):
                continue
            if getattr(blk, "spans", None):
                continue
            warns = getattr(blk, "warnings", None) or []
            if WARN_TRANSLATE_FALLBACK in warns:
                continue
            is_short_slot = (
                getattr(blk, "table_cell_ref", None) is not None
                or getattr(blk, "block_type", "") in ("title", "header", "footer", "table_cell")
            )
            if not is_short_slot:
                continue
            src = (getattr(blk, "src_text", "") or "").strip()
            dst = (getattr(blk, "dst_text", "") or "").strip()
            if not src or not dst or dst == src or len(src) > 60:
                continue
            norm_key = re.sub(r"\s+", " ", src).casefold()
            groups.setdefault(norm_key, []).append((page.page_index, blk))

    touched: set[int] = set()
    for norm_key, items in groups.items():
        if len(items) < 2:
            continue
        dst_counts: Counter[str] = Counter()
        for _pi, b in items:
            dst_counts[(b.dst_text or "").strip()] += 1
        if len(dst_counts) < 2:
            continue
        winner = glossary_cf.get(norm_key)
        if not winner:
            winner = dst_counts.most_common(1)[0][0]
        if not winner:
            continue
        for p_idx, b in items:
            cur = (b.dst_text or "").strip()
            if cur == winner:
                continue
            if len(winner) > max(len(cur) * 1.35, 16):
                continue
            b.dst_text = winner
            touched.add(p_idx)
    return touched


async def _reconcile_term_consistency(
    ir: IRDocument,
    provider: TranslatorProvider,
    *,
    sem: asyncio.Semaphore,
    tm_store: Optional[TranslationMemoryStore] = None,
    cache_mode: str = "reuse",
    stats: Optional[CacheStats] = None,
) -> set[int]:
    """Pass 6d: 0-token short-phrase unification + targeted repair of up to 12 WARN_TERM_MISS blocks."""
    touched = _reconcile_short_phrase_consistency(ir)
    glossary = ir.doc_meta.glossary or {}
    if is_mock_model(provider.model_name) or cache_mode == "replay" or not glossary:
        return touched

    targets: list[tuple[int, Any]] = []
    for page in ir.pages:
        if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
            continue
        for blk in page.blocks:
            if getattr(blk, "locked", False) or getattr(blk, "spans", None):
                continue
            if WARN_TERM_MISS not in (getattr(blk, "warnings", None) or []):
                continue
            if not (blk.src_text or "").strip() or not (blk.dst_text or "").strip():
                continue
            targets.append((page.page_index, blk))
            if len(targets) >= 12:
                break
        if len(targets) >= 12:
            break

    if not targets:
        return touched

    src_lang = ir.doc_meta.source_lang or "auto"
    dst_lang = ir.doc_meta.target_lang or "en"
    preset = ir.doc_meta.preset
    dnt_terms = ir.doc_meta.do_not_translate or []
    tgt_name = _target_name(ir)

    # Max 6 items per call, max 2 calls (12 items total)
    for start in range(0, len(targets), 6):
        chunk = targets[start : start + 6]
        req_payload = {b.id: {"src": b.src_text, "dst": b.dst_text} for _pi, b in chunk}
        req_text = "\n".join(b.src_text for _pi, b in chunk)
        g_clause = _glossary_clause(req_text, glossary).strip()
        dnt_hint = _dnt_clause(req_text, dnt_terms)
        sys_p = (
            f"Revise each draft translation `dst` into {tgt_name} ONLY enough to fix glossary/brand "
            "consistency while preserving meaning, tone, ALL {{KEEP_n}} placeholders, numbers, and "
            "approximate length. Return ONLY a JSON object mapping each block ID to its revised string. "
            f"{g_clause} {dnt_hint}"
        ).strip()
        try:
            async with sem:
                raw = await _call_stage_with_backoff(
                    provider,
                    "consistency_repair",
                    sys_p,
                    json.dumps(req_payload, ensure_ascii=False),
                    retries=2,
                )
            res_map = _extract_json_object(raw)
        except Exception:
            continue
        for p_idx, b in chunk:
            cand = res_map.get(b.id)
            if not isinstance(cand, str) or not cand.strip():
                continue
            ok, norm, _reason = validate_translation_detail(
                b.src_text,
                cand,
                b.protected_tokens,
                glossary=glossary,
                target_lang=dst_lang,
                do_not_translate=dnt_terms,
            )
            if ok and norm:
                b.dst_text = norm
                b.warnings = [w for w in b.warnings if w != WARN_TERM_MISS]
                touched.add(p_idx)
                if tm_store is not None:
                    bud = _estimate_char_budget(b, dst_lang)
                    b_buck = budget_bucket(bud)
                    blk_g_hash = block_glossary_hash(b.src_text, glossary, matcher=_contains_term)
                    exact_key = TranslationMemoryStore.make_exact_key(
                        PROMPT_REV, provider.model_name, src_lang, dst_lang, preset, blk_g_hash, b_buck, False, b.src_text
                    )
                    tm_store.put_block(
                        exact_key=exact_key,
                        model=provider.model_name,
                        src_lang=src_lang,
                        dst_lang=dst_lang,
                        preset=preset,
                        prompt_rev=PROMPT_REV,
                        b_bucket=b_buck,
                        has_spans=False,
                        block_g_hash=blk_g_hash,
                        src_text=b.src_text,
                        dst_text=norm,
                    )
                if stats is not None:
                    stats.llm_translated += 1
    return touched


def _sync_outlines_with_headings(ir: IRDocument) -> None:
    """Align bookmark titles with translated page headings when src_title matches verbatim."""
    if not ir.outlines:
        return
    by_page: dict[tuple[int, str], str] = {}
    by_global: dict[str, str] = {}
    ambiguous: set[str] = set()
    for page in ir.pages:
        for blk in page.blocks:
            if blk.locked or blk.block_type not in ("title", "paragraph", "header"):
                continue
            src = (blk.src_text or "").strip()
            dst = (blk.dst_text or "").strip()
            if not src or not dst or len(src) > 160 or dst == src or WARN_TRANSLATE_FALLBACK in (blk.warnings or []):
                continue
            key = re.sub(r"\s+", " ", src).casefold()
            by_page[(page.page_index, key)] = dst
            if key in by_global and by_global[key] != dst:
                ambiguous.add(key)
            else:
                by_global[key] = dst

    def _walk(nodes: list[OutlineNode]) -> None:
        for n in nodes:
            key = re.sub(r"\s+", " ", (n.src_title or "").strip()).casefold()
            if key:
                matched = by_page.get((n.target_page, key))
                if matched is None and key not in ambiguous:
                    matched = by_global.get(key)
                if matched:
                    n.dst_title = matched
            _walk(n.children)

    _walk(ir.outlines)


async def _translate_pdf_info(
    ir: IRDocument,
    provider: TranslatorProvider,
    *,
    tm_store: Optional[TranslationMemoryStore] = None,
    cache_mode: str = "reuse",
) -> None:
    """Translate PDF /Info fields (Title, Subject, Keywords), reusing page-0 headings when possible."""
    raw_info = ir.doc_meta.pdf_info or {}
    if not raw_info:
        return
    src_lang = ir.doc_meta.source_lang or "auto"
    dst_lang = ir.doc_meta.target_lang or "en"
    out: dict[str, str] = {}
    uncached: dict[str, str] = {}
    # Reuse translated page headings if /Title or /Subject matches one verbatim.
    heading_map: dict[str, str] = {}
    for page in ir.pages[:2]:
        for blk in page.blocks:
            if not blk.locked and blk.src_text and blk.dst_text and blk.dst_text != blk.src_text:
                heading_map[re.sub(r"\s+", " ", blk.src_text.strip()).casefold()] = blk.dst_text.strip()
    for k in ("Title", "Subject", "Keywords"):
        val = (raw_info.get(k) or "").strip()
        if not val:
            continue
        norm_v = re.sub(r"\s+", " ", val).casefold()
        if norm_v in heading_map:
            out[k] = heading_map[norm_v]
        elif not is_mock_model(provider.model_name) and (not _looks_translatable(val) or is_already_target_language(val, src_lang, dst_lang)):
            out[k] = val
        else:
            uncached[k] = val
    if uncached:
        i_key = hashlib.sha256(
            f"{provider.model_name}|{dst_lang}|{json.dumps(uncached, ensure_ascii=False, sort_keys=True)}".encode("utf-8")
        ).hexdigest()[:32]
        cached = tm_store.get_aux("pdf_info", i_key) if tm_store is not None else None
        if isinstance(cached, dict):
            for k, v in cached.items():
                if isinstance(v, str) and v.strip():
                    out[k] = v.strip()
        elif cache_mode == "replay":
            for k, v in uncached.items():
                out[k] = v
        else:
            sys_p = (
                f"Translate these PDF metadata fields into {_target_name(ir)}. "
                f"{_dnt_clause(' '.join(uncached.values()), ir.doc_meta.do_not_translate)} "
                f"{_glossary_clause(' '.join(uncached.values()), ir.doc_meta.glossary)}"
                "Return ONLY valid JSON mapping the exact same keys."
            )
            try:
                raw = await _call_stage_with_backoff(
                    provider, "pdf_info", sys_p, json.dumps(uncached, ensure_ascii=False), retries=1
                )
                res = _extract_json_object(raw)
                to_cache: dict[str, str] = {}
                for k, v in uncached.items():
                    cand = res.get(k)
                    if isinstance(cand, str) and cand.strip():
                        out[k] = cand.strip()
                        to_cache[k] = cand.strip()
                    else:
                        out[k] = v
                if tm_store is not None and to_cache:
                    tm_store.put_aux("pdf_info", i_key, provider.model_name, dst_lang, to_cache)
            except Exception:
                for k, v in uncached.items():
                    out[k] = v
    ir.doc_meta.dst_pdf_info = out


def _estimate_char_budget(blk: Any, target_lang: Optional[str]) -> Optional[int]:
    """Estimate character budget for tight containers (table cells, titles, headers/footers, single-line)."""
    src = (getattr(blk, "src_text", "") or "").strip()
    bbox = getattr(blk, "layout_bbox", None)
    style = getattr(blk, "style", None)
    if not bbox or len(bbox) < 4 or style is None:
        return None
    bw = max(float(bbox[2]) - float(bbox[0]), 10.0)
    bh = max(float(bbox[3]) - float(bbox[1]), 8.0)
    fs = max(float(getattr(style, "font_size", 10.0)), 6.0)
    role = str(getattr(blk, "block_type", "paragraph"))
    if role not in ("table_cell", "title", "header", "footer") and bh >= max(fs * 2.4, 18.0):
        return None
    est_lines = 1 if bh < fs * 1.9 else max(1, int(bh / (fs * 1.15)))
    cjk = is_cjk_target(target_lang)
    if cjk:
        avg_cw = fs * 0.95
    else:
        family = str(getattr(style, "font_family", "sans") or "sans").lower()
        latin_factor = 0.60 if family == "mono" else (0.48 if family == "serif" else 0.52)
        avg_cw = fs * latin_factor
    # A short label is exactly where the target language expands most: `学分` -> "Credits"
    # is 3.5x wider, and a 24pt column cannot hold it. Skipping the budget for short cells
    # (the old `len(src) <= 4: return None`) is what left those columns squeezed to 6pt.
    raw_cap = int((bw / max(avg_cw, 3.0)) * est_lines * 1.15)
    return max(raw_cap, 4 if role == "table_cell" else 8)


def _is_over_abbreviated(
    src_text: str,
    dst_text: str,
    cand: str,
    target_lang: str,
    max_chars: int,
) -> bool:
    """Reject cryptic mid-word dot truncations (e.g. 'Безопасн.') or extreme loss relative to source."""
    src_c = _KEEP_ANY_RE.sub("", src_text or "").strip()
    dst_c = _KEEP_ANY_RE.sub("", dst_text or "").strip()
    cand_c = _KEEP_ANY_RE.sub("", cand or "").strip()
    if not cand_c:
        return True
    # Cryptic single-word dot truncation (e.g. "Safe handling" -> "Безопасн.").
    if (
        max_chars >= 10
        and len(cand_c.split()) == 1
        and cand_c.endswith(".")
        and not src_c.endswith(".")
        and len(src_c.split()) >= 2
        and len(cand_c) < len(dst_c) * 0.65
    ):
        return True
    # Floor relative to *source* length (not bloated dst_text so stripping filler stays legal).
    if is_cjk_target(target_lang):
        if len(src_c) >= 16 and len(cand_c) < 2:
            return True
    elif max_chars >= 10 and len(src_c) >= 12 and len(cand_c) < max(4, int(len(src_c) * 0.35)):
        return True
    return False


async def shorten_text_with_llm(
    provider: TranslatorProvider,
    src_text: str,
    dst_text: str,
    target_lang: str,
    max_chars: int,
    protected_tokens: Optional[dict[str, Any]] = None,
    *,
    box_w: Optional[float] = None,
    box_h: Optional[float] = None,
    font_size: Optional[float] = None,
    glossary: Optional[dict[str, str]] = None,
    do_not_translate: Optional[list[str]] = None,
    tm_store: Optional[TranslationMemoryStore] = None,
    cache_mode: str = "reuse",
    stats: Optional[CacheStats] = None,
) -> str:
    """Tier-4 overflow shortening while preserving every {{KEEP_n}} token, glossary term, and readability."""
    g_h = block_glossary_hash(src_text, glossary, matcher=_contains_term)
    b_b = budget_bucket(max_chars)
    s_key = hashlib.sha256(
        f"{provider.model_name}|{target_lang}|{b_b}|{g_h}|{src_text}|{dst_text}".encode("utf-8")
    ).hexdigest()[:32]
    if tm_store is not None:
        cached = tm_store.get_aux("shorten", s_key)
        if isinstance(cached, dict) and isinstance(cached.get("text"), str):
            cand_c = strip_unknown_keep_tokens(cached["text"], src_text)
            ok_c, norm_c, _ = validate_translation_detail(
                src_text,
                cand_c,
                protected_tokens=protected_tokens,
                glossary=glossary,
                target_lang=target_lang,
                do_not_translate=do_not_translate,
            )
            if (
                ok_c
                and norm_c
                and len(norm_c) < len(dst_text)
                and not _is_over_abbreviated(src_text, dst_text, norm_c, target_lang, max_chars)
            ):
                if stats is not None:
                    stats.shorten_cached += 1
                return norm_c
        if cache_mode == "replay":
            return dst_text

    keep_clause = (
        "Preserve ALL {{KEEP_n}} placeholders and numeric values verbatim."
        if "{{" in (src_text or "")
        else "Preserve numeric values verbatim and do NOT invent or output any {{KEEP_n}} placeholders."
    )
    box_clause = (
        f"The text must fit a {box_w:.0f}pt wide x {box_h:.0f}pt high box at "
        f"{font_size:.1f}pt font. "
        if box_w and box_h and font_size
        else ""
    )
    glossary_clause = _glossary_clause(src_text, glossary)
    dnt_clause = _dnt_clause(src_text, do_not_translate)
    sys_p = (
        f"Shorten this {target_language_name(target_lang)} text so it fits within {max_chars} characters. "
        f"{box_clause}{keep_clause} {dnt_clause} {glossary_clause}"
        f"Keep it in {target_language_name(target_lang)}; do not switch language. "
        "Do not add or remove facts, names, numbers, or units. Keep entity names and product "
        "model codes exactly as written. Never truncate words mid-word into cryptic dot-abbreviations "
        "(e.g. 'Saf.' or 'Безопасн.'). Return ONLY the shortened text."
    )
    usr_p = f"SOURCE: {src_text}\nTEXT: {dst_text}"
    try:
        if stats is not None:
            stats.shorten_llm_calls += 1
        cand = await _call_stage_with_backoff(provider, "shorten", sys_p, usr_p, retries=2)
        cand = strip_unknown_keep_tokens(cand.strip().strip('"'), src_text)
        ok, norm, _ = validate_translation_detail(
            src_text,
            cand,
            protected_tokens=protected_tokens,
            glossary=glossary,
            target_lang=target_lang,
            do_not_translate=do_not_translate,
        )
        if (
            ok
            and norm
            and len(norm) < len(dst_text)
            and not _is_over_abbreviated(src_text, dst_text, norm, target_lang, max_chars)
        ):
            if tm_store is not None:
                tm_store.put_aux("shorten", s_key, provider.model_name, target_lang, {"text": norm})
            return norm
        return dst_text
    except Exception:
        return dst_text


def _writeback_retranslated_tm(
    tm_store: Optional[TranslationMemoryStore],
    provider: TranslatorProvider,
    ir: IRDocument,
    src_text: str,
    dst_text: str,
    *,
    has_spans: bool = False,
    instruction: str = "",
) -> None:
    if tm_store is None or instruction or is_mock_model(provider.model_name):
        return
    src_lang = ir.doc_meta.source_lang or "auto"
    dst_lang = ir.doc_meta.target_lang or "en"
    preset = ir.doc_meta.preset or "general"
    g_hash = block_glossary_hash(src_text, ir.doc_meta.glossary, matcher=_contains_term)
    exact_key = TranslationMemoryStore.make_exact_key(
        PROMPT_REV, provider.model_name, src_lang, dst_lang, preset, g_hash, "none", has_spans, src_text
    )
    tm_store.put_block(
        exact_key=exact_key,
        model=provider.model_name,
        src_lang=src_lang,
        dst_lang=dst_lang,
        preset=preset,
        prompt_rev=PROMPT_REV,
        b_bucket="none",
        has_spans=has_spans,
        block_g_hash=g_hash,
        src_text=src_text,
        dst_text=dst_text,
    )


async def retranslate_block_text(
    provider: TranslatorProvider,
    ir: IRDocument,
    src_text: str,
    instruction: str = "",
    *,
    protected_tokens: Optional[dict[str, Any]] = None,
    tm_store: Optional[TranslationMemoryStore] = None,
    block_id: str = "b",
    block_role: Optional[str] = None,
) -> str:
    """Retranslate one block with validation, up to 2 targeted retries, and clean TM writeback."""
    key = block_id or "b"
    keep_clause = (
        "Preserve ALL {{KEEP_n}} placeholders and numbers verbatim."
        if "{{" in (src_text or "")
        else "Preserve numbers verbatim and do NOT output any {{KEEP_n}} placeholders."
    )
    sys_p = (
        f"Translate the source text into {_target_name(ir)}. "
        "Never return the original text as the translation. "
        f"{_PRESET_INSTRUCTIONS.get((ir.doc_meta.preset or 'general').strip().lower(), '')} "
        f"{_dnt_clause(src_text, ir.doc_meta.do_not_translate)} "
        f"{_glossary_clause(src_text, ir.doc_meta.glossary)}"
        f"{keep_clause} Return ONLY JSON {{\"{key}\": \"...\"}}."
    )
    if instruction:
        sys_p += f" Style instruction: {instruction}."
    raw = await _call_with_backoff(
        lambda: provider.complete(sys_p, json.dumps({key: src_text}, ensure_ascii=False)),
        retries=2,
    )
    parsed = _extract_json_object(raw)
    cand = strip_unknown_keep_tokens(str(parsed.get(key, parsed.get("b", ""))), src_text) if parsed else ""
    ok, norm, reason = (
        validate_translation_detail(
            src_text,
            cand,
            protected_tokens=protected_tokens,
            glossary=ir.doc_meta.glossary,
            target_lang=ir.doc_meta.target_lang,
            do_not_translate=ir.doc_meta.do_not_translate,
        )
        if cand
        else (False, "", "missing block ID in JSON output")
    )
    for _ in range(2):
        if ok:
            break
        retry_sys = _build_retry_system_prompt(
            _target_name(ir),
            key,
            src_text,
            has_tags=False,
            bud=None,
            glossary=ir.doc_meta.glossary,
            cand=cand or None,
            reason=reason,
            target_lang=ir.doc_meta.target_lang,
            preset=ir.doc_meta.preset or "general",
            doc_summary=ir.doc_meta.doc_summary,
            do_not_translate=ir.doc_meta.do_not_translate,
            block_role=block_role,
        )
        if instruction:
            retry_sys += f" Style instruction: {instruction}."
        try:
            r_raw = await _call_with_backoff(
                lambda: provider.complete(retry_sys, json.dumps({key: src_text}, ensure_ascii=False)),
                retries=1,
            )
            r_parsed = _extract_json_object(r_raw)
            r_cand = strip_unknown_keep_tokens(str(r_parsed.get(key, r_parsed.get("b", ""))), src_text) if r_parsed else ""
            if r_cand:
                ok, norm, reason = validate_translation_detail(
                    src_text,
                    r_cand,
                    protected_tokens=protected_tokens,
                    glossary=ir.doc_meta.glossary,
                    target_lang=ir.doc_meta.target_lang,
                    do_not_translate=ir.doc_meta.do_not_translate,
                )
                cand = r_cand
        except Exception:
            break
    if ok and norm:
        _writeback_retranslated_tm(tm_store, provider, ir, src_text, norm, has_spans=False, instruction=instruction)
        return norm
    has_keeps = all(k in (norm or "") for k in re.findall(r"\{\{KEEP_\d+\}\}", src_text or ""))
    if norm and norm.strip() != (src_text or "").strip() and has_keeps and reason.startswith(
        ("missing numeric value", "missing glossary term", "missing protected brand/model term")
    ):
        return norm
    return src_text


async def retranslate_page_blocks(
    ir: IRDocument,
    page: Any,
    provider: TranslatorProvider,
    instruction: str = "",
    max_concurrency: int = 8,
    *,
    tm_store: Optional[TranslationMemoryStore] = None,
) -> None:
    """Concurrently re-translate every unlocked, non-empty block of a single page.

    Deliberately bypasses the on-disk cache: the whole point of a single-page retry is to
    escape a previously cached failure. Failed validations get one targeted retry before
    falling back; clean translations are written back to ``tm_store``.
    """
    targets = [
        blk
        for blk in getattr(page, "blocks", [])
        if not blk.locked and not getattr(blk, "erased", False) and (blk.src_text or "").strip()
    ]
    if not targets:
        return

    sem = asyncio.Semaphore(max(1, max_concurrency))

    def _sys_prompt(src_text: str, with_tags: bool = False) -> str:
        base = (
            f"Translate the value in the user JSON into {_target_name(ir)}. "
            "Never return the original text as the translation. "
            f"{_PRESET_INSTRUCTIONS.get((ir.doc_meta.preset or 'general').strip().lower(), '')} "
            f"{_dnt_clause(src_text, ir.doc_meta.do_not_translate)} "
            f"{_glossary_clause(src_text, ir.doc_meta.glossary)}"
            "Preserve ALL {{KEEP_n}} placeholders and numeric values verbatim."
        )
        if with_tags:
            base += f" {_SPAN_PROMPT_HINT}"
        base += " Return ONLY a valid JSON object mapping the EXACT same block IDs."
        if instruction:
            base += f" Style instruction: {instruction}."
        return base

    async def _one(blk: Any) -> None:
        tagged = wrap_inline_span_tags(blk)
        has_sp = tagged != blk.src_text
        async with sem:
            try:
                raw = await _call_with_backoff(
                    lambda: provider.complete(
                        _sys_prompt(blk.src_text, with_tags=has_sp),
                        json.dumps({blk.id: tagged}, ensure_ascii=False),
                    ),
                    retries=2,
                )
                res = _extract_json_object(raw)
            except Exception:
                if WARN_PAGE_TRANSLATE_FAILED not in page.runtime_warnings:
                    page.runtime_warnings.append(WARN_PAGE_TRANSLATE_FAILED)
                if WARN_TRANSLATE_FALLBACK not in blk.warnings:
                    blk.warnings.append(WARN_TRANSLATE_FALLBACK)
                blk.dst_text = blk.src_text
                return
        cand = res.get(blk.id)
        ok, norm, reason = (
            validate_translation_detail(
                blk.src_text,
                strip_inline_span_tags(cand)[0],
                blk.protected_tokens,
                glossary=ir.doc_meta.glossary,
                target_lang=ir.doc_meta.target_lang,
                do_not_translate=ir.doc_meta.do_not_translate,
            )
            if cand is not None
            else (False, "", "missing block ID in JSON output")
        )
        if not ok:
            retry_sys = _build_retry_system_prompt(
                _target_name(ir),
                blk.id,
                blk.src_text,
                has_tags=has_sp,
                bud=None,
                glossary=ir.doc_meta.glossary,
                cand=cand,
                reason=reason,
                target_lang=ir.doc_meta.target_lang,
                preset=ir.doc_meta.preset or "general",
                doc_summary=ir.doc_meta.doc_summary,
                do_not_translate=ir.doc_meta.do_not_translate,
                block_role=blk.block_type,
            )
            if instruction:
                retry_sys += f" Style instruction: {instruction}."
            async with sem:
                try:
                    r_raw = await _call_with_backoff(
                        lambda: provider.complete(retry_sys, json.dumps({blk.id: tagged}, ensure_ascii=False)),
                        retries=1,
                    )
                    r_cand = _extract_json_object(r_raw).get(blk.id)
                    if r_cand is not None:
                        ok, norm, reason = validate_translation_detail(
                            blk.src_text,
                            strip_inline_span_tags(r_cand)[0],
                            blk.protected_tokens,
                            glossary=ir.doc_meta.glossary,
                            target_lang=ir.doc_meta.target_lang,
                            do_not_translate=ir.doc_meta.do_not_translate,
                        )
                        cand = r_cand
                except Exception:
                    pass
        soft_term_ok = (
            not ok
            and bool(norm.strip())
            and norm.strip() != blk.src_text.strip()
            and all(k in norm for k in re.findall(r"\{\{KEEP_\d+\}\}", blk.src_text))
            and reason.startswith(("missing glossary term", "missing protected brand/model term"))
        )
        if (ok or soft_term_ok) and norm:
            raw_dst = cand or norm
            if soft_term_ok and WARN_TERM_MISS not in blk.warnings:
                blk.warnings.append(WARN_TERM_MISS)
            elif ok:
                blk.warnings = [w for w in blk.warnings if w != WARN_TERM_MISS]
                _writeback_retranslated_tm(
                    tm_store, provider, ir, blk.src_text, raw_dst, has_spans=has_sp, instruction=instruction
                )
            blk.dst_text = apply_span_dst_ranges(blk, raw_dst)
            blk.warnings = [w for w in blk.warnings if w != WARN_TRANSLATE_FALLBACK]
        else:
            blk.dst_text = blk.src_text
            for sp in blk.spans:
                sp["dst_start"] = None
                sp["dst_end"] = None
            if WARN_TRANSLATE_FALLBACK not in blk.warnings:
                blk.warnings.append(WARN_TRANSLATE_FALLBACK)

    await asyncio.gather(*(_one(b) for b in targets))


def _build_char_budget_batches(
    pending: list[Any],
    max_chars: int = 2200,
    max_blocks: int = 10,
) -> list[list[Any]]:
    """Group atomic paragraphs into batches bounded by total char budget without ever splitting a block."""
    batches: list[list[Any]] = []
    cur: list[Any] = []
    cur_chars = 0
    for blk in pending:
        b_len = len(blk.src_text or "")
        if cur and (len(cur) >= max_blocks or cur_chars + b_len > max_chars):
            batches.append(cur)
            cur = [blk]
            cur_chars = b_len
        else:
            cur.append(blk)
            cur_chars += b_len
    if cur:
        batches.append(cur)
    return batches


def _lookup_cached_translation(
    *,
    src_text: str,
    protected_tokens: Optional[dict[str, Any]],
    glossary: Optional[dict[str, str]],
    tm_store: Optional[TranslationMemoryStore],
    exact_key: str,
    disk_cache: _DiskCache,
    disk_key: str,
    cache_mode: str,
    model: str,
    src_lang: str,
    dst_lang: str,
    has_spans: bool,
    do_not_translate: Optional[list[str]] = None,
) -> tuple[Optional[str], str]:
    """Check L1 (TM exact + DiskCache) then L2 (TM reuse), always re-validating hits."""

    def _valid(cand: Optional[str]) -> Optional[str]:
        if cand is None:
            return None
        cleaned = strip_unknown_keep_tokens(cand, src_text)
        ok, _, _ = validate_translation_detail(
            src_text,
            cleaned,
            protected_tokens,
            glossary=glossary,
            target_lang=dst_lang,
            do_not_translate=do_not_translate,
        )
        return cleaned if ok else None

    if tm_store is not None:
        hit = _valid(tm_store.get_exact(exact_key))
        if hit is not None:
            return hit, "l1"
    hit = _valid(disk_cache.get(disk_key))
    if hit is not None:
        return hit, "l1"
    if tm_store is not None and cache_mode in ("reuse", "replay"):
        hit = _valid(tm_store.get_reuse(model, src_lang, dst_lang, has_spans, src_text))
        if hit is not None:
            return hit, "l2"
    return None, ""


def _dnt_clause(req_text: str, do_not_translate: Optional[list[str]]) -> str:
    if not do_not_translate:
        return ""
    req_cf = (req_text or "").casefold()
    hits = [t for t in do_not_translate if t and _contains_term(t.strip().casefold(), req_cf)]
    if not hits:
        return ""
    return f"Keep these brand/model/proper terms verbatim (DO NOT translate): {', '.join(hits[:12])}."


def _find_same_column_prev_context(
    page_blocks: list[Any],
    target_blk: Any,
    *,
    prev_page: Optional[Any] = None,
) -> tuple[str, str]:
    """Return (src_tail, dst_tail) from closest preceding same-column block, falling back to p-1."""
    if getattr(target_blk, "table_cell_ref", None) is not None:
        return "", ""
    if getattr(target_blk, "block_type", "") not in ("paragraph", "list_item"):
        return "", ""
    tx0, ty0, tx1, _ty1 = target_blk.src_bbox[:4]
    tw = max(tx1 - tx0, 1.0)
    t_ord = getattr(target_blk, "reading_order", 0)
    best: Any = None
    best_key: tuple[float, int] = (-1.0, -1)
    for b in page_blocks:
        if b.id == target_blk.id or getattr(b, "locked", False):
            continue
        if getattr(b, "table_cell_ref", None) is not None:
            continue
        if getattr(b, "block_type", "") not in ("paragraph", "list_item", "title"):
            continue
        if not (b.src_text or "").strip() or len(b.src_bbox) < 4:
            continue
        bx0, _by0, bx1, by1 = b.src_bbox[:4]
        bw = max(bx1 - bx0, 1.0)
        ov_x = min(bx1, tx1) - max(bx0, tx0)
        if ov_x < 0.40 * min(bw, tw):
            continue
        if by1 > ty0 + 4.0:
            continue
        cand_key = (by1, getattr(b, "reading_order", 0))
        if getattr(b, "reading_order", 0) <= t_ord and cand_key > best_key:
            best = b
            best_key = cand_key
    if best is None and prev_page is not None:
        pf = getattr(prev_page, "preflight", None)
        route_ok = pf is None or getattr(pf, "route_channel", "") in ("native_vector", "ocr_inpainted")
        has_earlier_on_page = any(
            b.id != target_blk.id
            and not getattr(b, "locked", False)
            and getattr(b, "table_cell_ref", None) is None
            and getattr(b, "block_type", "") in ("paragraph", "list_item", "title")
            and bool((b.src_text or "").strip())
            and getattr(b, "reading_order", 0) < t_ord
            for b in page_blocks
        )
        if route_ok and not has_earlier_on_page:
            prev_cands = [
                b for b in getattr(prev_page, "blocks", ())
                if not getattr(b, "locked", False)
                and getattr(b, "table_cell_ref", None) is None
                and getattr(b, "block_type", "") in ("paragraph", "list_item")
                and bool((b.src_text or "").strip())
                and len(getattr(b, "src_bbox", ())) >= 4
            ]
            if prev_cands:
                cand = max(prev_cands, key=lambda b: (getattr(b, "reading_order", 0), b.src_bbox[3]))
                c_fs = getattr(getattr(cand, "style", None), "font_size", None)
                t_fs = getattr(getattr(target_blk, "style", None), "font_size", None)
                fs_ok = c_fs is None or t_fs is None or abs(c_fs - t_fs) <= 1.5
                bx0, _by0, bx1, by1 = cand.src_bbox[:4]
                bw = max(bx1 - bx0, 1.0)
                ov_x = min(bx1, tx1) - max(bx0, tx0)
                prev_h = max(float(getattr(prev_page, "height", 0.0) or 0.0), 1.0)
                pos_ok = (by1 >= prev_h * 0.45) or (ov_x >= 0.40 * min(bw, tw))
                if fs_ok and pos_ok:
                    best = cand
    if best is None:
        return "", ""
    src_full = (best.src_text or "").strip()
    dst_full = (getattr(best, "dst_text", None) or "").strip()
    dst_tail = dst_full[-180:] if dst_full and dst_full != src_full else ""
    return src_full[-180:], dst_tail


def _find_same_column_prev_tail(page_blocks: list[Any], target_blk: Any) -> str:
    """Return trailing source context from the closest preceding unlocked prose block in the same column."""
    return _find_same_column_prev_context(page_blocks, target_blk)[0]


def _build_cont_table_col_headers(ir: IRDocument) -> dict[tuple[int, str], str]:
    """Map (page_index, cell_id) -> inherited column header for headerless continuation tables."""
    out: dict[tuple[int, str], str] = {}
    for page in ir.pages:
        for grid in getattr(page, "table_grids", None) or ():
            if not getattr(grid, "continued_from_grid_id", None):
                continue
            if getattr(grid, "has_repeated_header", False):
                continue
            headers = getattr(grid, "inherited_headers", None) or []
            if not headers:
                continue
            for cell in grid.cells:
                if 0 <= cell.col < len(headers):
                    hdr = (headers[cell.col] or "").strip()
                    if hdr:
                        out[(page.page_index, cell.cell_id)] = hdr
    return out


def _build_batch_system_prompt(
    target_name: str,
    *,
    has_tags: bool,
    budgets: dict[str, int],
    prev_tail: str,
    req_text: str,
    glossary: Optional[dict[str, str]],
    target_lang: Optional[str] = None,
    preset: str = "general",
    doc_summary: Optional[str] = None,
    do_not_translate: Optional[list[str]] = None,
    block_roles: Optional[dict[str, str]] = None,
    prev_dst_tail: str = "",
) -> str:
    """Prefix-cache-friendly prompt: 100% static core instructions first, doc-stable next, dynamic last."""
    static_prefix = (
        f"Translate every value in the user JSON into {target_name}. "
        "Answer every block ID in the request: the response must contain all of them, "
        "each with its translation, and no value may repeat the source text unchanged. "
        "Preserve ALL {{KEEP_n}} placeholders and numeric values verbatim. "
        "Respect per-cell character limits if provided. "
        "Return ONLY a valid JSON object mapping the EXACT same block IDs."
    )
    dynamic: list[str] = []
    # Document-stable clauses come first so batch KV-prefix caches hit across the entire doc.
    preset_hint = _PRESET_INSTRUCTIONS.get((preset or "general").strip().lower(), "")
    if preset_hint:
        dynamic.append(preset_hint)
    if doc_summary and doc_summary.strip():
        dynamic.append(f"Document context (READ-ONLY): {doc_summary.strip()[:260]}.")
    if has_tags:
        dynamic.append(_SPAN_PROMPT_HINT)
    if budgets:
        dynamic.append(
            "Respect these per-cell character limits — a translation that exceeds its "
            f"cell shrinks the whole table: {json.dumps(budgets, ensure_ascii=False)}."
        )
        if target_lang and not is_cjk_target(target_lang) and any(v <= 12 for v in budgets.values()):
            dynamic.append(
                "For very narrow cells (limit <= 12), use concise standard words or space-separated "
                "abbreviations (e.g. 'Gen. Req.', 'Core', 'Cr.'); never invent unspaced CamelCase words."
            )
    if block_roles:
        dynamic.append(
            f"Block structural roles (adapt conciseness and tone accordingly): {json.dumps(block_roles, ensure_ascii=False)}."
        )
    if prev_tail:
        if prev_dst_tail:
            dynamic.append(
                "Preceding paragraph tail (READ-ONLY context for pronoun/terminology continuity, "
                f"DO NOT translate or include in JSON): SRC={prev_tail} | DST={prev_dst_tail}."
            )
        else:
            dynamic.append(
                "Preceding paragraph tail (READ-ONLY context for pronoun/terminology continuity, "
                f"DO NOT translate or include in JSON): {prev_tail}."
            )
    dnt_hint = _dnt_clause(req_text, do_not_translate)
    if dnt_hint:
        dynamic.append(dnt_hint)
    g_clause = _glossary_clause(req_text, glossary).strip()
    if g_clause:
        dynamic.append(g_clause)
    return static_prefix if not dynamic else f"{static_prefix} {' '.join(dynamic)}"


def _build_retry_system_prompt(
    target_name: str,
    blk_id: str,
    src_text: str,
    *,
    has_tags: bool,
    bud: Optional[int],
    glossary: Optional[dict[str, str]],
    cand: Optional[str],
    reason: str,
    target_lang: Optional[str] = None,
    preset: str = "general",
    doc_summary: Optional[str] = None,
    do_not_translate: Optional[list[str]] = None,
    block_role: Optional[str] = None,
) -> str:
    """Slim single-block retry prompt carrying only this block's budget and hit glossary."""
    base = _build_batch_system_prompt(
        target_name,
        has_tags=has_tags,
        budgets={blk_id: bud} if bud is not None else {},
        prev_tail="",
        req_text=src_text,
        glossary=glossary,
        target_lang=target_lang,
        preset=preset,
        doc_summary=doc_summary,
        do_not_translate=do_not_translate,
        block_roles={blk_id: block_role} if block_role else None,
    )
    if cand is None:
        return (
            f"{base} The previous response omitted {blk_id}. "
            f"The response must contain that exact key with its {target_name} translation; "
            "do not leave any requested key out."
        )
    if reason.startswith("wrong target script"):
        return (
            f"{base} The previous response was rejected ({reason}). "
            f"Write the entire translation strictly in {target_name} with no CJK or source-language "
            "characters, and keep every {{KEEP_n}} placeholder and numeric value exactly as given."
        )
    if reason.startswith("missing protected brand/model term"):
        return (
            f"{base} The previous response was rejected ({reason}). "
            "Keep every listed brand name, product series, or model code verbatim in the output."
        )
    if reason.startswith("missing glossary term"):
        return (
            f"{base} The previous response was rejected ({reason}). "
            f"Use the document glossary translation for every listed term; return real {target_name} "
            "text for every requested block and keep every {{KEEP_n}} placeholder exactly as given."
        )
    return (
        f"{base} The previous response was rejected ({reason}). "
        f"Return real {target_name} text for every requested block, "
        "keep every {{KEEP_n}} placeholder and numeric value exactly as given."
    )


def _build_doc_spacing_canonical_map(ir: IRDocument) -> dict[str, str]:
    """Unify short blocks split by spurious PDF text-layer spaces (e.g. `A TM Cash Deposit` -> `ATM Cash Deposit`).

    Groups short unlocked blocks by their whitespace-stripped lowercase form; when a group
    contains both an unsplit canonical phrasing and variants with 1-2 extra intra-word spaces,
    maps the fragmented variants to the canonical phrasing for cache lookup, dedup, and LLM input.
    """
    buckets: dict[str, Counter[str]] = {}
    for page in ir.pages:
        if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
            continue
        for blk in page.blocks:
            if blk.locked or blk.flow_link is not None:
                continue
            raw = (blk.src_text or "").strip()
            if not raw or len(raw) > 64 or "{{KEEP_" in raw:
                continue
            norm = re.sub(r"\s+", " ", raw)
            compact = re.sub(r"\s+", "", norm).casefold()
            if len(compact) < 4:
                continue
            buckets.setdefault(compact, Counter())[norm] += 1

    canon_map: dict[str, str] = {}
    for _compact, counts in buckets.items():
        if len(counts) < 2:
            continue
        # Prefer fewest whitespace-delimited tokens (unsplit words), then highest frequency.
        best = min(counts.keys(), key=lambda s: (len(s.split()), -counts[s], s))
        best_n = len(best.split())
        for variant in counts:
            if variant == best:
                continue
            var_tokens = variant.split()
            diff = len(var_tokens) - best_n
            if diff <= 0 or diff > 2:
                continue
            # For 1-word canonicals (e.g. "ATM" vs "A TM"), guard against merging distinct
            # two-word phrases like "in to" -> "into" unless a fragment is uppercase/digits.
            if best_n == 1 and not any(
                (len(t) <= 2 and (t.isupper() or t.isdigit())) for t in var_tokens
            ):
                continue
            canon_map[variant] = best
    return canon_map


async def run_pass6_translate(
    ir: IRDocument,
    provider: TranslatorProvider,
    user_glossary: Optional[dict[str, str]] = None,
    cache_path: Optional[Path] = None,
    max_concurrency: int = 4,
    on_page_done: Optional[Callable[[int], Any]] = None,
    on_stage: Optional[Callable[[str, dict[str, Any]], Any]] = None,
    tm_store: Optional[TranslationMemoryStore] = None,
    cache_mode: str = "reuse",
    stats: Optional[CacheStats] = None,
    page_indices: Optional[set[int]] = None,
    skip_prescan: bool = False,
    run_post_finalize: bool = True,
) -> IRDocument:
    """Run Pass 6a (glossary), 6b (concurrent batch translation + flow_link), 6c (outlines)."""
    cache = _DiskCache(cache_path)
    eff_mode = (cache_mode or "reuse").strip().lower()
    if eff_mode not in ("reuse", "replay", "strict"):
        eff_mode = "reuse"
    run_stats = stats if stats is not None else CacheStats()
    replay_misses: list[dict[str, Any]] = []
    src_lang = ir.doc_meta.source_lang or "auto"
    dst_lang = ir.doc_meta.target_lang or "en"
    preset = ir.doc_meta.preset
    model_name = provider.model_name
    tgt_name = _target_name(ir)
    active_pages = (
        {p.page_index for p in ir.pages if p.page_index in page_indices}
        if page_indices is not None
        else {p.page_index for p in ir.pages}
    )

    if not skip_prescan:
        if on_stage:
            on_stage("stage_changed", {"stage": "prescan_glossary", "lang": ir.doc_meta.target_lang})
        await _prescan_glossary(ir, provider, user_glossary, tm_store=tm_store, cache_mode=eff_mode, stats=run_stats)
        await _translate_outlines(
            ir, provider, tm_store=tm_store, cache_mode=eff_mode, stats=run_stats, missing_items=replay_misses
        )

    # Document-level used glossary hash stays solely for legacy _DiskCache (.json) compatibility.
    used_glossary = {
        term: rendered
        for term, rendered in ir.doc_meta.glossary.items()
        if term
        and any(
            str(term).casefold() in (blk.src_text or "").casefold()
            for page in ir.pages
            for blk in page.blocks
            if blk.src_text
        )
    }
    g_hash = hashlib.sha256(json.dumps(used_glossary, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]

    # Collect flow_link groups and check caches before issuing any LLM call.
    flow_groups: dict[str, list[tuple[int, Any]]] = {}
    for page in ir.pages:
        if page.page_index not in active_pages:
            continue
        if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
            continue
        for blk in page.blocks:
            if not blk.locked and blk.flow_link is not None:
                flow_groups.setdefault(blk.flow_link.group_id, []).append((page.page_index, blk))

    flow_results: dict[str, list[str]] = {}
    pending_flows: list[tuple[str, list[tuple[int, Any]], str, list[float], list[dict[int, int]], bool, str, str, str]] = []
    mock_provider = is_mock_model(model_name)
    dnt_terms = ir.doc_meta.do_not_translate or []
    dnt_exact_set = {t.strip().casefold() for t in dnt_terms if t and t.strip()}
    spacing_canon = {} if mock_provider else _build_doc_spacing_canonical_map(ir)
    doc_summary = ir.doc_meta.doc_summary
    # Deterministic mock providers emit "[译] <source>" verbatim; bypass script-leak checks for them.
    val_lang = None if mock_provider else dst_lang
    for gid, members in flow_groups.items():
        members.sort(key=lambda t: t[1].flow_link.part_index)
        merged_plain = " ".join(m[1].src_text for m in members)
        merged_src, member_maps, has_flow_spans = _merge_flow_span_src(members)
        if not mock_provider and is_already_target_language(merged_plain, src_lang, dst_lang):
            flow_results[gid] = [m[1].src_text for m in members]
            continue
        ratios = [m[1].flow_link.char_ratio for m in members]
        fg_hash = block_glossary_hash(merged_plain, ir.doc_meta.glossary, matcher=_contains_term)
        f_exact = TranslationMemoryStore.make_exact_key(
            PROMPT_REV, model_name, src_lang, dst_lang, preset, fg_hash, "none", has_flow_spans, merged_src
        )
        ckey = _DiskCache.make_key(model_name, src_lang, dst_lang, f"{preset}|sp" if has_flow_spans else preset, g_hash, merged_src)
        hit, hit_kind = _lookup_cached_translation(
            src_text=merged_plain,
            protected_tokens=None,
            glossary=ir.doc_meta.glossary,
            tm_store=tm_store,
            exact_key=f_exact,
            disk_cache=cache,
            disk_key=ckey,
            cache_mode=eff_mode,
            model=model_name,
            src_lang=src_lang,
            dst_lang=dst_lang,
            has_spans=has_flow_spans,
            do_not_translate=dnt_terms,
        )
        if hit is not None:
            if hit_kind == "l2":
                run_stats.l2_reuse_hits += 1
            else:
                run_stats.l1_hits += 1
            flow_results[gid] = (
                _split_flow_translation_with_spans(hit, ratios, member_maps)
                if has_flow_spans
                else _split_flow_translation(hit, ratios)
            )
        elif eff_mode == "replay":
            replay_misses.append(
                {"kind": "flow_link", "page_index": members[0][0], "block_id": gid, "src_preview": merged_plain[:60]}
            )
        else:
            pending_flows.append((gid, members, merged_src, ratios, member_maps, has_flow_spans, fg_hash, f_exact, ckey))
    # Collect & cache-check every non-flow block across all pages BEFORE issuing any LLM call.
    span_src: dict[str, str] = {}
    blk_meta: dict[str, tuple[int, Any, Optional[int], str, bool, str, str, str]] = {}
    flow_blocks: list[tuple[Any, Any]] = []
    all_pending: list[Any] = []

    for page in ir.pages:
        if page.page_index not in active_pages:
            continue
        if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
            continue
        for blk in page.blocks:
            if blk.locked or getattr(blk, "erased", False) or not blk.src_text.strip():
                continue
            run_stats.blocks_total += 1
            tagged = wrap_inline_span_tags(blk)
            span_src[blk.id] = tagged
            if blk.flow_link is not None:
                flow_blocks.append((page, blk))
                continue
            if not mock_provider and (
                not _looks_translatable(blk.src_text)
                or is_already_target_language(blk.src_text, src_lang, dst_lang)
                or (blk.src_text or "").strip().casefold() in dnt_exact_set
            ):
                blk.dst_text = blk.src_text
                run_stats.passthrough_skipped += 1
                continue
            bud = _estimate_char_budget(blk, ir.doc_meta.target_lang)
            b_buck = budget_bucket(bud)
            has_spans = tagged != blk.src_text
            eff_src = (
                spacing_canon.get(re.sub(r"\s+", " ", (blk.src_text or "").strip()), blk.src_text)
                if not has_spans
                else blk.src_text
            )
            if not has_spans and eff_src != blk.src_text:
                span_src[blk.id] = eff_src
            blk_g_hash = block_glossary_hash(eff_src, ir.doc_meta.glossary, matcher=_contains_term)
            preset_key = f"{preset}|b{bud}" if bud is not None else preset
            if has_spans:
                preset_key = f"{preset_key}|sp"
            ckey = _DiskCache.make_key(model_name, src_lang, dst_lang, preset_key, g_hash, eff_src)
            exact_key = TranslationMemoryStore.make_exact_key(
                PROMPT_REV, model_name, src_lang, dst_lang, preset, blk_g_hash, b_buck, has_spans, eff_src
            )
            hit, hit_kind = _lookup_cached_translation(
                src_text=eff_src,
                protected_tokens=blk.protected_tokens,
                glossary=ir.doc_meta.glossary,
                tm_store=tm_store,
                exact_key=exact_key,
                disk_cache=cache,
                disk_key=ckey,
                cache_mode=eff_mode,
                model=model_name,
                src_lang=src_lang,
                dst_lang=dst_lang,
                has_spans=has_spans,
                do_not_translate=dnt_terms,
            )
            if hit is not None:
                blk.dst_text = apply_span_dst_ranges(blk, hit)
                if hit_kind == "l2":
                    run_stats.l2_reuse_hits += 1
                else:
                    run_stats.l1_hits += 1
                continue
            blk_meta[blk.id] = (page.page_index, page, bud, b_buck, has_spans, blk_g_hash, exact_key, ckey)
            all_pending.append(blk)
            if eff_mode == "replay":
                replay_misses.append(
                    {
                        "kind": "block",
                        "page_index": page.page_index,
                        "block_id": blk.id,
                        "src_preview": blk.src_text[:60],
                    }
                )

    if eff_mode == "replay" and replay_misses:
        raise ReplayCacheMissError(replay_misses)

    sem = asyncio.Semaphore(max(1, max_concurrency))
    failed_flow_gids: set[str] = set()

    async def translate_flow(
        gid: str,
        members: list[tuple[int, Any]],
        merged_src: str,
        ratios: list[float],
        member_maps: list[dict[int, int]],
        has_flow_spans: bool,
        fg_hash: str,
        f_exact: str,
        ckey: str,
    ) -> None:
        merged_plain = " ".join(m[1].src_text for m in members)
        merged_tokens: dict[str, Any] = {}
        for _pi, mblk in members:
            for tk, tv in (getattr(mblk, "protected_tokens", None) or {}).items():
                merged_tokens.setdefault(tk, tv)
        preset_hint = _PRESET_INSTRUCTIONS.get((preset or "general").strip().lower(), "")
        ctx_hint = f"Document context (READ-ONLY): {doc_summary.strip()[:260]}." if doc_summary and doc_summary.strip() else ""
        span_hint = _SPAN_PROMPT_HINT if has_flow_spans else ""
        sys_p = (
            f"Translate the source paragraph into {tgt_name}. "
            f"{preset_hint} {ctx_hint} {span_hint} "
            f"{_dnt_clause(merged_plain, dnt_terms)} "
            f"{_glossary_clause(merged_plain, ir.doc_meta.glossary)}"
            "Never return the original text as the translation. "
            "Preserve ALL {{KEEP_n}} placeholders and numbers verbatim. "
            'Return ONLY JSON {"flow": "..."}.'
        )
        translated = merged_src
        soft_fallback: Optional[str] = None
        got_ok = False
        async with sem:
            for _ in range(3):
                try:
                    raw = await _call_stage_with_backoff(
                        provider, "flow_link", sys_p, json.dumps({"flow": merged_src}, ensure_ascii=False), retries=2
                    )
                    cand = _extract_json_object(raw).get("flow", "")
                    cand_plain = strip_inline_span_tags(cand)[0] if has_flow_spans else cand
                    ok, norm, reason = validate_translation_detail(
                        merged_plain,
                        cand_plain,
                        protected_tokens=merged_tokens,
                        glossary=ir.doc_meta.glossary,
                        target_lang=val_lang,
                        do_not_translate=dnt_terms,
                    )
                    has_all_keeps = all(k in norm for k in re.findall(r"\{\{KEEP_\d+\}\}", merged_plain))
                    soft_numeric_ok = (
                        not ok
                        and bool(norm.strip())
                        and norm.strip() != merged_plain.strip()
                        and has_all_keeps
                        and reason.startswith("missing numeric value")
                    )
                    soft_term_ok = (
                        not ok
                        and bool(norm.strip())
                        and norm.strip() != merged_plain.strip()
                        and has_all_keeps
                        and reason.startswith(("missing glossary term", "missing protected brand/model term"))
                    )
                    if (ok or soft_numeric_ok) and norm:
                        translated = cand if has_flow_spans else norm
                        cache.put(ckey, translated)
                        if tm_store is not None:
                            tm_store.put_block(
                                exact_key=f_exact,
                                model=model_name,
                                src_lang=src_lang,
                                dst_lang=dst_lang,
                                preset=preset,
                                prompt_rev=PROMPT_REV,
                                b_bucket="none",
                                has_spans=has_flow_spans,
                                block_g_hash=fg_hash,
                                src_text=merged_src,
                                dst_text=translated,
                            )
                        run_stats.llm_translated += 1
                        got_ok = True
                        break
                    if soft_term_ok and soft_fallback is None:
                        soft_fallback = cand if has_flow_spans else norm
                except Exception:
                    pass
        if not got_ok and soft_fallback:
            translated = soft_fallback
            for _p_idx, member_blk in members:
                if WARN_TERM_MISS not in member_blk.warnings:
                    member_blk.warnings.append(WARN_TERM_MISS)
        elif not got_ok:
            # Degrade to per-member batch translation instead of silently leaving English source.
            failed_flow_gids.add(gid)
            return
        flow_results[gid] = (
            _split_flow_translation_with_spans(translated, ratios, member_maps)
            if has_flow_spans
            else _split_flow_translation(translated, ratios)
        )

    if pending_flows:
        await asyncio.gather(*(translate_flow(*item) for item in pending_flows))

    for flow_page, blk in flow_blocks:
        gid = blk.flow_link.group_id
        if gid in failed_flow_gids:
            bud = _estimate_char_budget(blk, ir.doc_meta.target_lang)
            b_buck = budget_bucket(bud)
            has_sp = span_src.get(blk.id, blk.src_text) != blk.src_text
            blk_g_hash = block_glossary_hash(blk.src_text, ir.doc_meta.glossary, matcher=_contains_term)
            p_key = f"{preset}|b{bud}" if bud is not None else preset
            if has_sp:
                p_key = f"{p_key}|sp"
            ckey = _DiskCache.make_key(model_name, src_lang, dst_lang, p_key, g_hash, blk.src_text)
            exact = TranslationMemoryStore.make_exact_key(
                PROMPT_REV, model_name, src_lang, dst_lang, preset, blk_g_hash, b_buck, has_sp, blk.src_text
            )
            all_pending.append(blk)
            blk_meta[blk.id] = (flow_page.page_index, flow_page, bud, b_buck, has_sp, blk_g_hash, exact, ckey)
            continue
        parts = flow_results.get(gid, [])
        if blk.flow_link.part_index < len(parts):
            blk.dst_text = apply_span_dst_ranges(blk, parts[blk.flow_link.part_index])
        else:
            blk.dst_text = blk.src_text

    if on_stage:
        on_stage("stage_changed", {"stage": "translating_pages", "lang": ir.doc_meta.target_lang})

    # Cross-page deduplication:
    # - Short, unconstrained, span-free phrases (e.g. "Not Available" / "NOT AVAILABLE") unify
    #   on a normalized key so differently sized wide columns get the exact same wording.
    # - Everything else keys strictly on (span_src, budget_bucket, blk_g_hash).
    def _dedup_key(blk: Any) -> tuple[Any, ...]:
        _pi, _pg, bud, b_buck, has_sp, blk_g_hash, _ex, _ck = blk_meta[blk.id]
        eff_text = span_src.get(blk.id, blk.src_text) if not has_sp else blk.src_text
        norm_short = re.sub(r"\s+", " ", (eff_text or "").strip()).casefold()
        if norm_short and len(norm_short) <= 40 and not has_sp and not (bud is not None and bud <= 12):
            return ("short", norm_short, blk_g_hash)
        return ("exact", span_src.get(blk.id, blk.src_text), b_buck, blk_g_hash)

    rep_pending: list[Any] = []
    dup_groups: dict[tuple[Any, ...], list[Any]] = {}
    rep_index: dict[tuple[Any, ...], int] = {}
    blk_dkey: dict[str, tuple[Any, ...]] = {}
    for blk in all_pending:
        dkey = _dedup_key(blk)
        blk_dkey[blk.id] = dkey
        if dkey not in dup_groups:
            dup_groups[dkey] = []
            rep_index[dkey] = len(rep_pending)
            rep_pending.append(blk)
        else:
            # Prefer widest/unconstrained block as representative for unified short phrases.
            idx = rep_index[dkey]
            cur_rep = rep_pending[idx]
            cur_bud = blk_meta[cur_rep.id][2]
            new_bud = blk_meta[blk.id][2]
            if dkey[0] == "short" and cur_bud is not None and (new_bud is None or new_bud > cur_bud):
                dup_groups[dkey].append(cur_rep)
                rep_pending[idx] = blk
            else:
                dup_groups[dkey].append(blk)
            run_stats.dedup_reused += 1

    # Incremental per-page completion tracking for true streaming `on_page_done`.
    rtl_target = is_rtl_lang(ir.doc_meta.target_lang)
    page_remaining: dict[int, int] = {i: 0 for i in sorted(active_pages)}
    for blk in all_pending:
        page_remaining[blk_meta[blk.id][0]] += 1
    emitted_pages: set[int] = set()

    def _finish_block_on_page(p_idx: int) -> None:
        if p_idx in emitted_pages:
            return
        page_remaining[p_idx] = max(0, page_remaining.get(p_idx, 0) - 1)
        if page_remaining[p_idx] == 0:
            emitted_pages.add(p_idx)
            _apply_paragraph_direction_page(ir.pages[p_idx], rtl_target)
            if on_page_done:
                on_page_done(p_idx)

    def _fan_out_rep(rep: Any, raw_dst: Optional[str], soft_term: bool, is_fallback: bool) -> None:
        _finish_block_on_page(blk_meta[rep.id][0])
        for dup in dup_groups.get(blk_dkey[rep.id], []):
            if not is_fallback and raw_dst:
                if soft_term and WARN_TERM_MISS not in dup.warnings:
                    dup.warnings.append(WARN_TERM_MISS)
                dup.dst_text = apply_span_dst_ranges(dup, raw_dst)
            else:
                dup.dst_text = dup.src_text
                for sp in dup.spans:
                    sp["dst_start"] = None
                    sp["dst_end"] = None
                if WARN_TRANSLATE_FALLBACK not in dup.warnings:
                    dup.warnings.append(WARN_TRANSLATE_FALLBACK)
            _finish_block_on_page(blk_meta[dup.id][0])

    # Emit pages that are already complete (fully cached / bypass / flow-only) before batch LLM calls.
    for p_idx in sorted(active_pages):
        if page_remaining[p_idx] == 0 and p_idx not in emitted_pages:
            emitted_pages.add(p_idx)
            _apply_paragraph_direction_page(ir.pages[p_idx], rtl_target)
            if on_page_done:
                on_page_done(p_idx)

    # Adaptive batch sizing: pack short cells tightly, keep prose batches moderate.
    # When streaming (`on_page_done` is set), keep batches page-scoped so fast pages render immediately.
    med_len = statistics.median([len(b.src_text or "") for b in rep_pending]) if rep_pending else 0
    max_blocks = 28 if med_len <= 40 else 10
    if on_page_done is not None and len(rep_pending) > 1:
        by_page: dict[int, list[Any]] = {}
        for blk in rep_pending:
            by_page.setdefault(blk_meta[blk.id][0], []).append(blk)
        batches: list[list[Any]] = []
        for p_idx in sorted(by_page.keys()):
            batches.extend(_build_char_budget_batches(by_page[p_idx], max_chars=2200, max_blocks=max_blocks))
    else:
        batches = _build_char_budget_batches(rep_pending, max_chars=2200, max_blocks=max_blocks)

    cont_col_headers = _build_cont_table_col_headers(ir)
    circuit_open = False
    consecutive_transport_errors = 0
    _CIRCUIT_ERROR_THRESHOLD = 3

    def _fallback_batch(batch: list[Any]) -> None:
        for b in batch:
            p_obj = blk_meta[b.id][1]
            if WARN_PAGE_TRANSLATE_FAILED not in p_obj.runtime_warnings:
                p_obj.runtime_warnings.append(WARN_PAGE_TRANSLATE_FAILED)
            b.dst_text = b.src_text
            for sp in b.spans:
                sp["dst_start"] = None
                sp["dst_end"] = None
            if WARN_TRANSLATE_FALLBACK not in b.warnings:
                b.warnings.append(WARN_TRANSLATE_FALLBACK)
            run_stats.llm_fallbacks += 1
            _fan_out_rep(b, None, False, True)

    async def run_batch(batch: list[Any], prev_tail: str = "", prev_dst_tail: str = "") -> None:
        nonlocal circuit_open, consecutive_transport_errors
        if circuit_open:
            _fallback_batch(batch)
            return
        req_map = {b.id: span_src.get(b.id, b.src_text) for b in batch}
        req_text = "\n".join(req_map.values())
        has_tags = any(span_src.get(b.id, b.src_text) != b.src_text for b in batch)
        budgets: dict[str, int] = {}
        block_roles: dict[str, str] = {}
        for b in batch:
            bud = blk_meta[b.id][2]
            if bud is not None:
                budgets[b.id] = bud
            if b.block_type in ("title", "table_cell", "caption", "header", "footer", "list_item"):
                if b.table_cell_ref and (blk_meta[b.id][0], b.table_cell_ref) in cont_col_headers:
                    hdr = cont_col_headers[(blk_meta[b.id][0], b.table_cell_ref)][:40]
                    block_roles[b.id] = f"table_cell (col: {hdr})"
                else:
                    block_roles[b.id] = b.block_type
        sys_p = _build_batch_system_prompt(
            tgt_name,
            has_tags=has_tags,
            budgets=budgets,
            prev_tail=prev_tail,
            prev_dst_tail=prev_dst_tail,
            req_text=req_text,
            glossary=ir.doc_meta.glossary,
            target_lang=ir.doc_meta.target_lang,
            preset=preset,
            doc_summary=doc_summary,
            do_not_translate=dnt_terms,
            block_roles=block_roles,
        )
        try:
            async with sem:
                raw = await _call_stage_with_backoff(
                    provider, "translate_batch", sys_p, json.dumps(req_map, ensure_ascii=False), retries=3
                )
            res_map = _extract_json_object(raw)
            consecutive_transport_errors = 0
        except Exception as exc:
            err_summary = _summarize_llm_error(exc)
            run_stats.last_error = err_summary
            logger.warning("Pass 6 batch translation failed (%d blocks): %s", len(batch), err_summary)
            if _is_fatal_provider_error(exc):
                circuit_open = True
                run_stats.circuit_broken = True
            elif _is_transport_error(exc):
                consecutive_transport_errors += 1
                if consecutive_transport_errors >= _CIRCUIT_ERROR_THRESHOLD:
                    circuit_open = True
                    run_stats.circuit_broken = True
            if len(batch) > 1 and not circuit_open:
                mid = len(batch) // 2
                await run_batch(batch[:mid], prev_tail, prev_dst_tail)
                mid_pi, mid_pg = blk_meta[batch[mid].id][0], blk_meta[batch[mid].id][1]
                mid_prev_pg = ir.pages[mid_pi - 1] if mid_pi > 0 else None
                mid_tail, mid_dst_tail = _find_same_column_prev_context(mid_pg.blocks, batch[mid], prev_page=mid_prev_pg)
                await run_batch(batch[mid:], mid_tail, mid_dst_tail)
                return
            _fallback_batch(batch)
            return

        evaluated: list[list[Any]] = []
        retry_indices: list[int] = []
        for idx, b in enumerate(batch):
            cand = res_map.get(b.id)
            ok, norm, reason = (
                validate_translation_detail(
                    b.src_text,
                    strip_inline_span_tags(cand)[0],
                    b.protected_tokens,
                    glossary=ir.doc_meta.glossary,
                    target_lang=val_lang,
                    do_not_translate=dnt_terms,
                )
                if cand is not None
                else (False, "", "missing block ID in JSON output")
            )
            evaluated.append([b, cand, ok, norm, reason])
            if not ok:
                retry_indices.append(idx)

        async def _retry_one(ev_idx: int) -> None:
            nonlocal circuit_open, consecutive_transport_errors
            b_obj, cand_cur, _ok_cur, norm_cur, reason_cur = evaluated[ev_idx]
            _pi, _pg, b_bud, _b_buck, has_sp, _blk_g_hash, _exact_key, _ckey = blk_meta[b_obj.id]
            for _ in range(2):
                if circuit_open:
                    break
                try:
                    run_stats.llm_retries += 1
                    retry_sys = _build_retry_system_prompt(
                        tgt_name,
                        b_obj.id,
                        b_obj.src_text,
                        has_tags=has_sp,
                        bud=b_bud,
                        glossary=ir.doc_meta.glossary,
                        cand=cand_cur,
                        reason=reason_cur,
                        target_lang=ir.doc_meta.target_lang,
                        preset=preset,
                        doc_summary=doc_summary,
                        do_not_translate=dnt_terms,
                        block_role=block_roles.get(b_obj.id),
                    )
                    async with sem:
                        r_raw = await _call_stage_with_backoff(
                            provider,
                            "translate_retry",
                            retry_sys,
                            json.dumps({b_obj.id: span_src.get(b_obj.id, b_obj.src_text)}, ensure_ascii=False),
                            retries=2,
                        )
                    r_map = _extract_json_object(r_raw)
                    r_cand = r_map.get(b_obj.id, "")
                    ok_new, norm_new, reason_new = validate_translation_detail(
                        b_obj.src_text,
                        strip_inline_span_tags(r_cand)[0],
                        b_obj.protected_tokens,
                        glossary=ir.doc_meta.glossary,
                        target_lang=val_lang,
                        do_not_translate=dnt_terms,
                    )
                    evaluated[ev_idx][2] = ok_new
                    evaluated[ev_idx][3] = norm_new
                    evaluated[ev_idx][4] = reason_new
                    reason_cur = reason_new
                    if ok_new and norm_new:
                        evaluated[ev_idx][1] = r_cand
                        break
                    if norm_new:
                        cand_cur = r_cand
                        evaluated[ev_idx][1] = r_cand
                except Exception as exc:
                    run_stats.last_error = _summarize_llm_error(exc)
                    if _is_fatal_provider_error(exc):
                        circuit_open = True
                        run_stats.circuit_broken = True
                        break
                    if _is_transport_error(exc):
                        consecutive_transport_errors += 1
                        if consecutive_transport_errors >= _CIRCUIT_ERROR_THRESHOLD:
                            circuit_open = True
                            run_stats.circuit_broken = True
                            break

        if retry_indices and not circuit_open:
            await asyncio.gather(*(_retry_one(i) for i in retry_indices))

        for b, cand, ok, norm, reason in evaluated:
            _pi, _pg, b_bud, b_buck, has_sp, blk_g_hash, exact_key, ckey = blk_meta[b.id]
            has_all_keeps = all(k in norm for k in re.findall(r"\{\{KEEP_\d+\}\}", b.src_text))
            soft_numeric_ok = (
                not ok
                and bool(norm.strip())
                and norm.strip() != b.src_text.strip()
                and has_all_keeps
                and reason.startswith("missing numeric value")
            )
            soft_term_ok = (
                not ok
                and bool(norm.strip())
                and norm.strip() != b.src_text.strip()
                and has_all_keeps
                and reason.startswith(("missing glossary term", "missing protected brand/model term"))
            )
            if (ok or soft_numeric_ok or soft_term_ok) and norm:
                raw_dst = cand or norm
                if soft_term_ok and WARN_TERM_MISS not in b.warnings:
                    b.warnings.append(WARN_TERM_MISS)
                b.dst_text = apply_span_dst_ranges(b, raw_dst)
                run_stats.llm_translated += 1
                if not soft_term_ok:
                    cache.put(ckey, raw_dst)
                    if tm_store is not None:
                        tm_store.put_block(
                            exact_key=exact_key,
                            model=model_name,
                            src_lang=src_lang,
                            dst_lang=dst_lang,
                            preset=preset,
                            prompt_rev=PROMPT_REV,
                            b_bucket=b_buck,
                            has_spans=has_sp,
                            block_g_hash=blk_g_hash,
                            src_text=b.src_text,
                            dst_text=raw_dst,
                        )
                _fan_out_rep(b, raw_dst, soft_term_ok, False)
            else:
                b.dst_text = b.src_text
                for sp in b.spans:
                    sp["dst_start"] = None
                    sp["dst_end"] = None
                if WARN_TRANSLATE_FALLBACK not in b.warnings:
                    b.warnings.append(WARN_TRANSLATE_FALLBACK)
                run_stats.llm_fallbacks += 1
                _fan_out_rep(b, None, False, True)

    if batches:
        # Run distinct pages concurrently while executing batches within the same page
        # sequentially so earlier batches' real DST flows into later batches' context.
        page_batch_groups: dict[int, list[list[Any]]] = {}
        for b in batches:
            page_batch_groups.setdefault(blk_meta[b[0].id][0], []).append(b)

        async def _run_page_batches(p_batches: list[list[Any]]) -> None:
            for b in p_batches:
                p_idx, pg = blk_meta[b[0].id][0], blk_meta[b[0].id][1]
                prev_pg = ir.pages[p_idx - 1] if p_idx > 0 else None
                pt, pdt = _find_same_column_prev_context(pg.blocks, b[0], prev_page=prev_pg)
                await run_batch(b, pt, pdt)

        await asyncio.gather(*(_run_page_batches(pb) for pb in page_batch_groups.values()))

    if run_post_finalize and not circuit_open:
        reconciled_pages = await _reconcile_term_consistency(
            ir, provider, sem=sem, tm_store=tm_store, cache_mode=eff_mode, stats=run_stats
        )
        for p_idx in sorted(reconciled_pages):
            _apply_paragraph_direction_page(ir.pages[p_idx], rtl_target)
            if on_page_done and p_idx in emitted_pages:
                on_page_done(p_idx)

    # Safety sweep: emit any page not yet flushed (e.g. edge cases with empty pending maps).
    for p_idx in sorted(active_pages):
        if p_idx not in emitted_pages:
            emitted_pages.add(p_idx)
            _apply_paragraph_direction_page(ir.pages[p_idx], rtl_target)
            if on_page_done:
                on_page_done(p_idx)
    if run_post_finalize:
        _sync_outlines_with_headings(ir)
        if not circuit_open:
            await _translate_pdf_info(ir, provider, tm_store=tm_store, cache_mode=eff_mode)
    cache.flush()
    get_usage = getattr(provider, "get_usage_summary", None)
    if callable(get_usage):
        run_stats.merge_usage(get_usage())
    ir.doc_meta.translation_stats = run_stats.to_dict()
    return ir


def _apply_paragraph_direction_page(page: Any, rtl_target: bool) -> None:
    """Resolve paragraph direction and RTL alignment mirroring for a single page."""
    for blk in page.blocks:
        text = blk.dst_text or ""
        if blk.direction == "auto":
            blk.direction = detect_direction(text) if text.strip() else "ltr"
        if blk.direction != "rtl":
            continue
        if blk.style.align in ("left", "justify"):
            blk.style.align = "right"
        elif blk.style.align == "center":
            pass  # centered text has no side to mirror
    if rtl_target:
        page.runtime_warnings = page.runtime_warnings or []


def _apply_paragraph_direction(ir: IRDocument) -> None:
    """Resolve paragraph direction and RTL alignment mirroring (roadmap Q12)."""
    rtl_target = is_rtl_lang(ir.doc_meta.target_lang)
    for page in ir.pages:
        _apply_paragraph_direction_page(page, rtl_target)
    return None
