"""Pass 6: ContextTranslator (OpenAI-compatible & mock providers, glossary pre-scan, validation)."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import difflib
import hashlib
import json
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
from fidelpdf.tm_cache import (
    CacheStats,
    ReplayCacheMissError,
    TranslationMemoryStore,
    block_glossary_hash,
    budget_bucket,
    is_mock_model,
)

_CURRENT_LLM_STAGE: contextvars.ContextVar[str] = contextvars.ContextVar("_CURRENT_LLM_STAGE", default="other")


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
PROMPT_REV = "p9"

# Cache key for cached translations that must be re-validated on every hit. Old entries
# were written before the echo check existed, so a hit cannot be trusted as-is.
_ECHO_MIN_CHARS = 24
_ECHO_COPY_RATIO = 0.82

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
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


def is_already_target_language(
    src_text: str,
    src_lang: Optional[str],
    target_lang: Optional[str],
) -> bool:
    """True when a block is already written exclusively in the target language script."""
    text = _KEEP_ANY_RE.sub(" ", src_text or "").strip()
    if not text:
        return False
    src_base = (src_lang or "").split("-")[0].strip().lower()
    tgt_base = (target_lang or "").split("-")[0].strip().lower()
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
    return False


def _target_name(ir: IRDocument) -> str:
    """English display name of the target language -- the only language token a prompt gets."""
    return target_language_name(ir.doc_meta.target_lang)


def _cmp_form(text: str) -> str:
    """Normalise text for copy detection: keep order, drop spacing/case/placeholders."""
    out = _KEEP_ANY_RE.sub("\x00", text or "")
    return re.sub(r"[\s\u3000]+", "", out).casefold()


def _looks_translatable(src_text: str) -> bool:
    """False for cells whose content is a code, number, unit or single symbol.

    Table cells like `-`, `1`, `mg/kg`, `SN 0523-1996`, `{{KEEP_0}}0.05` legitimately come
    back unchanged; treating them as "untranslated" would burn two retries each and then
    raise a fallback warning that blocks the QA gate.
    """
    text = _KEEP_ANY_RE.sub(" ", src_text or "").strip()
    if not text:
        return False
    # Symbols/digits only: nothing to translate.
    if len(text.replace(" ", "")) <= 1:
        return False
    if _NON_LATIN_SCRIPT_RE.search(text):
        return True
    # Latin script with no CJK: keep only prose. Unit strings and codes are made of very
    # short tokens (`mg`/`kg`, `SN`, `GB`, `b:0.05`), so any token of 3+ letters marks prose.
    words = _LATIN_WORD_RE.findall(text)
    if not words:
        return False
    return any(len(w) >= 3 for w in words)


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
    if len(source) < _ECHO_MIN_CHARS:
        return ""
    # Only a copy that is no longer than the source counts as an echo. A *longer* output
    # that contains the source is the different "copy the source, then translate it" habit,
    # which a preamble/tag also matches; flagging it here would drown the real signal.
    if len(out) > len(source):
        return ""
    if difflib.SequenceMatcher(None, source, out).ratio() >= _ECHO_COPY_RATIO:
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


def validate_translation_detail(
    src_text: str,
    dst_text: str,
    protected_tokens: Optional[dict[str, Any]] = None,
    glossary: Optional[dict[str, str]] = None,
    target_lang: Optional[str] = None,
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

    if target_lang and not is_cjk_target(target_lang):
        clean_dst = _KEEP_ANY_RE.sub(" ", norm_dst)
        if _CJK_KANA_HANGUL_RE.search(clean_dst):
            return (
                False,
                norm_dst,
                f"wrong target script: contains untranslated CJK characters for target {target_lang}",
            )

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


async def _call_with_backoff(fn: Callable[[], Any], retries: int = 3) -> Any:
    delays = [2.0, 5.0, 10.0]
    last_exc: Optional[Exception] = None
    for attempt in range(retries):
        try:
            return await fn()
        except Exception as exc:
            last_exc = exc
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
    sample_lines: list[str] = [o.src_title for o in ir.outlines[:30]]
    for page in ir.pages[:3]:
        for blk in page.blocks[:15]:
            if not blk.locked and blk.src_text.strip():
                sample_lines.append(blk.src_text.strip())
    if sample_lines and not skip_prescan:
        src_lang = ir.doc_meta.source_lang or "auto"
        dst_lang = ir.doc_meta.target_lang or "en"
        sample_text = "\n".join(sample_lines[:40])
        sample_hash = hashlib.sha256(sample_text.encode("utf-8")).hexdigest()[:24]
        g_key = hashlib.sha256(
            f"{provider.model_name}|{src_lang}|{dst_lang}|{sample_hash}".encode("utf-8")
        ).hexdigest()[:32]
        cached = tm_store.get_aux("glossary", g_key) if tm_store is not None else None
        if isinstance(cached, dict):
            if stats is not None:
                stats.glossary_cached += 1
            if isinstance(cached.get("doc_summary"), str):
                ir.doc_meta.doc_summary = cached["doc_summary"]
            if isinstance(cached.get("glossary"), dict):
                merged = _sanitize_extracted_glossary(cached["glossary"], dst_lang)
                merged.update(ir.doc_meta.glossary)
                ir.doc_meta.glossary = merged
        elif cache_mode != "replay":
            sys_p = (
                "You are a terminology extractor. Return ONLY a JSON object with keys "
                "`doc_summary` (string) and `glossary` (object mapping 10-40 domain terms "
                f"to concise {_target_name(ir)} translations — NOT definitions or explanations). "
                "Keep standard alphanumeric sensor, standard, or protocol codes (such as Pt100, HART, RS485) verbatim."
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
    tm_store: Optional[TranslationMemoryStore] = None,
    cache_mode: str = "reuse",
    stats: Optional[CacheStats] = None,
) -> str:
    """Tier-4 overflow shortening while preserving every {{KEEP_n}} token and glossary term."""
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
                src_text, cand_c, protected_tokens=protected_tokens, glossary=glossary, target_lang=target_lang
            )
            if ok_c and norm_c and len(norm_c) < len(dst_text):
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
    sys_p = (
        f"Shorten this {target_language_name(target_lang)} text so it fits within {max_chars} characters. "
        f"{box_clause}{keep_clause} {glossary_clause}"
        f"Keep it in {target_language_name(target_lang)}; do not switch language. "
        "Do not add or remove facts, names, numbers, or units. Keep entity names and product "
        "model codes exactly as written. Return ONLY the shortened text."
    )
    usr_p = f"SOURCE: {src_text}\nTEXT: {dst_text}"
    try:
        if stats is not None:
            stats.shorten_llm_calls += 1
        cand = await _call_stage_with_backoff(provider, "shorten", sys_p, usr_p, retries=2)
        cand = strip_unknown_keep_tokens(cand.strip().strip('"'), src_text)
        ok, norm, _ = validate_translation_detail(
            src_text, cand, protected_tokens=protected_tokens, glossary=glossary, target_lang=target_lang
        )
        if ok and norm and len(norm) < len(dst_text):
            if tm_store is not None:
                tm_store.put_aux("shorten", s_key, provider.model_name, target_lang, {"text": norm})
            return norm
        return dst_text
    except Exception:
        return dst_text


async def retranslate_block_text(
    provider: TranslatorProvider,
    ir: IRDocument,
    src_text: str,
    instruction: str = "",
) -> str:
    keep_clause = (
        "Preserve ALL {{KEEP_n}} placeholders and numbers verbatim."
        if "{{" in (src_text or "")
        else "Preserve numbers verbatim and do NOT output any {{KEEP_n}} placeholders."
    )
    sys_p = (
        f"Translate the source text into {_target_name(ir)}. "
        "Never return the original text as the translation. "
        f"{_glossary_clause(src_text, ir.doc_meta.glossary)}"
        f"{keep_clause} Return ONLY JSON {{\"b\": \"...\"}}."
    )
    if instruction:
        sys_p += f" Style instruction: {instruction}."
    raw = await _call_with_backoff(
        lambda: provider.complete(sys_p, json.dumps({"b": src_text}, ensure_ascii=False)),
        retries=2,
    )
    parsed = _extract_json_object(raw)
    cand = strip_unknown_keep_tokens(parsed.get("b", src_text), src_text)
    ok, norm = validate_translation(src_text, cand, glossary=ir.doc_meta.glossary)
    return norm if ok else cand


async def retranslate_page_blocks(
    ir: IRDocument,
    page: Any,
    provider: TranslatorProvider,
    instruction: str = "",
    max_concurrency: int = 8,
) -> None:
    """Concurrently re-translate every unlocked, non-empty block of a single page.

    Deliberately bypasses the on-disk cache: the whole point of a single-page retry is to
    escape a previously cached failure. Glossary, ``{{KEEP_n}}`` and numeric equivalence are
    still enforced; any per-block exception degrades to the source text plus a fallback
    warning instead of aborting the whole page.
    """
    targets = [
        blk
        for blk in getattr(page, "blocks", [])
        if not blk.locked and (blk.src_text or "").strip()
    ]
    if not targets:
        return

    sem = asyncio.Semaphore(max(1, max_concurrency))

    def _sys_prompt(src_text: str, with_tags: bool = False) -> str:
        base = (
            f"Translate the value in the user JSON into {_target_name(ir)}. "
            "Never return the original text as the translation. "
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
        async with sem:
            try:
                raw = await _call_with_backoff(
                    lambda: provider.complete(
                        _sys_prompt(blk.src_text, with_tags=tagged != blk.src_text),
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
            )
            if cand is not None
            else (False, "", "missing block ID in JSON output")
        )
        # A missed glossary term is a quality defect, not a reason to print the source
        # language: soft-accept it and surface WARN_TERM_MISS (same contract as Pass 6b).
        soft_term_ok = (
            not ok
            and bool(norm.strip())
            and norm.strip() != blk.src_text.strip()
            and all(k in norm for k in re.findall(r"\{\{KEEP_\d+\}\}", blk.src_text))
            and reason.startswith("missing glossary term")
        )
        if (ok or soft_term_ok) and norm:
            if soft_term_ok and WARN_TERM_MISS not in blk.warnings:
                blk.warnings.append(WARN_TERM_MISS)
            blk.dst_text = apply_span_dst_ranges(blk, cand or norm)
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
) -> tuple[Optional[str], str]:
    """Check L1 (TM exact + DiskCache) then L2 (TM reuse), always re-validating hits."""

    def _valid(cand: Optional[str]) -> Optional[str]:
        if cand is None:
            return None
        cleaned = strip_unknown_keep_tokens(cand, src_text)
        ok, _, _ = validate_translation_detail(
            src_text, cleaned, protected_tokens, glossary=glossary, target_lang=dst_lang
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


def _build_batch_system_prompt(
    target_name: str,
    *,
    has_tags: bool,
    budgets: dict[str, int],
    prev_tail: str,
    req_text: str,
    glossary: Optional[dict[str, str]],
    target_lang: Optional[str] = None,
) -> str:
    """Prefix-cache-friendly prompt: 100% static core instructions first, dynamic clauses last."""
    static_prefix = (
        f"Translate every value in the user JSON into {target_name}. "
        "Answer every block ID in the request: the response must contain all of them, "
        "each with its translation, and no value may repeat the source text unchanged. "
        "Preserve ALL {{KEEP_n}} placeholders and numeric values verbatim. "
        "Respect per-cell character limits if provided. "
        "Return ONLY a valid JSON object mapping the EXACT same block IDs."
    )
    dynamic: list[str] = []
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
    if prev_tail:
        dynamic.append(
            f"Preceding paragraph tail (READ-ONLY context for pronoun/terminology continuity, "
            f"DO NOT translate or include in JSON): {prev_tail}."
        )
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
        if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
            continue
        for blk in page.blocks:
            if not blk.locked and blk.flow_link is not None:
                flow_groups.setdefault(blk.flow_link.group_id, []).append((page.page_index, blk))

    flow_results: dict[str, list[str]] = {}
    pending_flows: list[tuple[str, list[tuple[int, Any]], str, list[float], str, str, str]] = []
    mock_provider = is_mock_model(model_name)
    for gid, members in flow_groups.items():
        members.sort(key=lambda t: t[1].flow_link.part_index)
        merged_src = " ".join(m[1].src_text for m in members)
        if not mock_provider and is_already_target_language(merged_src, src_lang, dst_lang):
            flow_results[gid] = [m[1].src_text for m in members]
            continue
        ratios = [m[1].flow_link.char_ratio for m in members]
        fg_hash = block_glossary_hash(merged_src, ir.doc_meta.glossary, matcher=_contains_term)
        f_exact = TranslationMemoryStore.make_exact_key(
            PROMPT_REV, model_name, src_lang, dst_lang, preset, fg_hash, "none", False, merged_src
        )
        ckey = _DiskCache.make_key(model_name, src_lang, dst_lang, preset, g_hash, merged_src)
        hit, hit_kind = _lookup_cached_translation(
            src_text=merged_src,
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
            has_spans=False,
        )
        if hit is not None:
            if hit_kind == "l2":
                run_stats.l2_reuse_hits += 1
            else:
                run_stats.l1_hits += 1
            flow_results[gid] = _split_flow_translation(hit, ratios)
        elif eff_mode == "replay":
            replay_misses.append(
                {"kind": "flow_link", "page_index": members[0][0], "block_id": gid, "src_preview": merged_src[:60]}
            )
        else:
            pending_flows.append((gid, members, merged_src, ratios, fg_hash, f_exact, ckey))
    # Collect & cache-check every non-flow block across all pages BEFORE issuing any LLM call.
    span_src: dict[str, str] = {}
    blk_meta: dict[str, tuple[int, Any, Optional[int], str, bool, str, str, str]] = {}
    flow_blocks: list[tuple[Any, Any]] = []
    all_pending: list[Any] = []

    for page in ir.pages:
        if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
            continue
        for blk in page.blocks:
            if blk.locked or not blk.src_text.strip():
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
            ):
                blk.dst_text = blk.src_text
                run_stats.passthrough_skipped += 1
                continue
            bud = _estimate_char_budget(blk, ir.doc_meta.target_lang)
            b_buck = budget_bucket(bud)
            has_spans = tagged != blk.src_text
            blk_g_hash = block_glossary_hash(blk.src_text, ir.doc_meta.glossary, matcher=_contains_term)
            preset_key = f"{preset}|b{bud}" if bud is not None else preset
            if has_spans:
                preset_key = f"{preset_key}|sp"
            ckey = _DiskCache.make_key(model_name, src_lang, dst_lang, preset_key, g_hash, blk.src_text)
            exact_key = TranslationMemoryStore.make_exact_key(
                PROMPT_REV, model_name, src_lang, dst_lang, preset, blk_g_hash, b_buck, has_spans, blk.src_text
            )
            hit, hit_kind = _lookup_cached_translation(
                src_text=blk.src_text,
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
        fg_hash: str,
        f_exact: str,
        ckey: str,
    ) -> None:
        merged_tokens: dict[str, Any] = {}
        for _pi, mblk in members:
            for tk, tv in (getattr(mblk, "protected_tokens", None) or {}).items():
                merged_tokens.setdefault(tk, tv)
        sys_p = (
            f"Translate the source paragraph into {tgt_name}. "
            f"{_glossary_clause(merged_src, ir.doc_meta.glossary)}"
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
                    ok, norm, reason = validate_translation_detail(
                        merged_src,
                        cand,
                        protected_tokens=merged_tokens,
                        glossary=ir.doc_meta.glossary,
                        target_lang=dst_lang,
                    )
                    has_all_keeps = all(k in norm for k in re.findall(r"\{\{KEEP_\d+\}\}", merged_src))
                    soft_numeric_ok = (
                        not ok
                        and bool(norm.strip())
                        and norm.strip() != merged_src.strip()
                        and has_all_keeps
                        and reason.startswith("missing numeric value")
                    )
                    soft_term_ok = (
                        not ok
                        and bool(norm.strip())
                        and norm.strip() != merged_src.strip()
                        and has_all_keeps
                        and reason.startswith("missing glossary term")
                    )
                    if (ok or soft_numeric_ok) and norm:
                        translated = norm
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
                                has_spans=False,
                                block_g_hash=fg_hash,
                                src_text=merged_src,
                                dst_text=translated,
                            )
                        run_stats.llm_translated += 1
                        got_ok = True
                        break
                    if soft_term_ok and soft_fallback is None:
                        soft_fallback = norm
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
        flow_results[gid] = _split_flow_translation(translated, ratios)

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

    # Cross-page deduplication: translate identical (span_src, budget_bucket, blk_g_hash) once.
    rep_pending: list[Any] = []
    dup_groups: dict[tuple[str, str, str], list[Any]] = {}
    rep_raw_results: dict[str, tuple[Optional[str], bool, bool]] = {}
    for blk in all_pending:
        _pi, _pg, _bud, b_buck, _has_sp, blk_g_hash, _ex, _ck = blk_meta[blk.id]
        dkey = (span_src.get(blk.id, blk.src_text), b_buck, blk_g_hash)
        if dkey not in dup_groups:
            dup_groups[dkey] = []
            rep_pending.append(blk)
        else:
            dup_groups[dkey].append(blk)
            run_stats.dedup_reused += 1

    # Adaptive batch sizing: pack short cells tightly, keep prose batches moderate.
    med_len = statistics.median([len(b.src_text or "") for b in rep_pending]) if rep_pending else 0
    max_blocks = 28 if med_len <= 40 else 10
    batches = _build_char_budget_batches(rep_pending, max_chars=2200, max_blocks=max_blocks)

    async def run_batch(batch: list[Any], prev_tail: str = "") -> None:
        req_map = {b.id: span_src.get(b.id, b.src_text) for b in batch}
        req_text = "\n".join(req_map.values())
        has_tags = any(span_src.get(b.id, b.src_text) != b.src_text for b in batch)
        budgets: dict[str, int] = {}
        for b in batch:
            bud = blk_meta[b.id][2]
            if bud is not None:
                budgets[b.id] = bud
        sys_p = _build_batch_system_prompt(
            tgt_name,
            has_tags=has_tags,
            budgets=budgets,
            prev_tail=prev_tail,
            req_text=req_text,
            glossary=ir.doc_meta.glossary,
            target_lang=ir.doc_meta.target_lang,
        )
        try:
            async with sem:
                raw = await _call_stage_with_backoff(
                    provider, "translate_batch", sys_p, json.dumps(req_map, ensure_ascii=False), retries=3
                )
            res_map = _extract_json_object(raw)
        except Exception:
            if len(batch) > 1:
                mid = len(batch) // 2
                await run_batch(batch[:mid], prev_tail)
                mid_tail = (batch[mid - 1].src_text or "").strip()[-180:]
                await run_batch(batch[mid:], mid_tail)
                return
            for b in batch:
                p_obj = blk_meta[b.id][1]
                if WARN_PAGE_TRANSLATE_FAILED not in p_obj.runtime_warnings:
                    p_obj.runtime_warnings.append(WARN_PAGE_TRANSLATE_FAILED)
                b.dst_text = b.src_text
                if WARN_TRANSLATE_FALLBACK not in b.warnings:
                    b.warnings.append(WARN_TRANSLATE_FALLBACK)
                rep_raw_results[b.id] = (None, False, True)
                run_stats.llm_fallbacks += 1
            return

        for b in batch:
            _pi, _pg, b_bud, b_buck, has_sp, blk_g_hash, exact_key, ckey = blk_meta[b.id]
            cand = res_map.get(b.id)
            ok, norm, reason = (
                validate_translation_detail(
                    b.src_text,
                    strip_inline_span_tags(cand)[0],
                    b.protected_tokens,
                    glossary=ir.doc_meta.glossary,
                    target_lang=dst_lang,
                )
                if cand is not None
                else (False, "", "missing block ID in JSON output")
            )
            if not ok:
                for _ in range(2):
                    try:
                        run_stats.llm_retries += 1
                        retry_sys = _build_retry_system_prompt(
                            tgt_name,
                            b.id,
                            b.src_text,
                            has_tags=has_sp,
                            bud=b_bud,
                            glossary=ir.doc_meta.glossary,
                            cand=cand,
                            reason=reason,
                            target_lang=ir.doc_meta.target_lang,
                        )
                        async with sem:
                            r_raw = await _call_stage_with_backoff(
                                provider,
                                "translate_retry",
                                retry_sys,
                                json.dumps({b.id: span_src.get(b.id, b.src_text)}, ensure_ascii=False),
                                retries=2,
                            )
                        r_map = _extract_json_object(r_raw)
                        r_cand = r_map.get(b.id, "")
                        ok, norm, reason = validate_translation_detail(
                            b.src_text,
                            strip_inline_span_tags(r_cand)[0],
                            b.protected_tokens,
                            glossary=ir.doc_meta.glossary,
                            target_lang=dst_lang,
                        )
                        if ok and norm:
                            cand = r_cand
                            break
                    except Exception:
                        pass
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
                and reason.startswith("missing glossary term")
            )
            if (ok or soft_numeric_ok or soft_term_ok) and norm:
                raw_dst = cand or norm
                if soft_term_ok and WARN_TERM_MISS not in b.warnings:
                    b.warnings.append(WARN_TERM_MISS)
                b.dst_text = apply_span_dst_ranges(b, raw_dst)
                rep_raw_results[b.id] = (raw_dst, soft_term_ok, False)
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
            else:
                b.dst_text = b.src_text
                for sp in b.spans:
                    sp["dst_start"] = None
                    sp["dst_end"] = None
                if WARN_TRANSLATE_FALLBACK not in b.warnings:
                    b.warnings.append(WARN_TRANSLATE_FALLBACK)
                rep_raw_results[b.id] = (None, False, True)
                run_stats.llm_fallbacks += 1

    if batches:
        batch_pairs = [
            (b, (batches[bi - 1][-1].src_text or "").strip()[-180:] if bi > 0 else "")
            for bi, b in enumerate(batches)
        ]
        await asyncio.gather(*(run_batch(b, pt) for b, pt in batch_pairs))

    # Fan out representative translations to cross-page duplicate blocks safely.
    for rep in rep_pending:
        _pi, _pg, _bud, b_buck, _has_sp, blk_g_hash, _ex, _ck = blk_meta[rep.id]
        dups = dup_groups.get((span_src.get(rep.id, rep.src_text), b_buck, blk_g_hash), [])
        if not dups:
            continue
        raw_dst, soft_term, is_fallback = rep_raw_results.get(rep.id, (None, False, True))
        for dup in dups:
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

    if on_page_done:
        for p_idx in range(len(ir.pages)):
            on_page_done(p_idx)
    _apply_paragraph_direction(ir)
    cache.flush()
    get_usage = getattr(provider, "get_usage_summary", None)
    if callable(get_usage):
        run_stats.merge_usage(get_usage())
    ir.doc_meta.translation_stats = run_stats.to_dict()
    return ir


def _apply_paragraph_direction(ir: IRDocument) -> None:
    """Resolve paragraph direction and RTL alignment mirroring (roadmap Q12).

    Arabic/Hebrew paragraphs are written right-to-left, so a source `left`/`justify`
    paragraph must be mirrored to `right` in the output, and bracket pairs must be
    mirrored with it. Blocks that already carry an explicit direction keep it, and a
    non-RTL target never changes alignment -- LTR output stays byte-identical.
    """
    rtl_target = is_rtl_lang(ir.doc_meta.target_lang)
    for page in ir.pages:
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
        for page in ir.pages:
            page.runtime_warnings = page.runtime_warnings or []
    return None
