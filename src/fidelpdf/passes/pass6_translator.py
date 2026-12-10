"""Pass 6: ContextTranslator (OpenAI-compatible & mock providers, glossary pre-scan, validation)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Optional, Protocol

import httpx

from fidelpdf.config import LLMConfig
from fidelpdf.errors import WARN_PAGE_TRANSLATE_FAILED, WARN_TRANSLATE_FALLBACK
from fidelpdf.ir.schema import IRDocument, OutlineNode
from fidelpdf.langs import is_cjk_target, target_language_name

_KEEP_SPACE_RE = re.compile(r"\{\{\s*(KEEP_\d+)\s*\}\}")
_NUM_RE = re.compile(
    r"(?<![A-Za-z_\d.])\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:万|亿|兆|thousand|million|billion))?",
    re.IGNORECASE,
)

# Bump whenever any prompt literal below changes: the disk cache keys on it, so a
# prompt edit without a bump silently replays translations produced by the old one.
PROMPT_REV = "p7"


def _target_name(ir: IRDocument) -> str:
    """English display name of the target language -- the only language token a prompt gets."""
    return target_language_name(ir.doc_meta.target_lang)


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
        if term and str(term).casefold() in haystack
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

        client = self._get_client()
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code == 400 and self._thinking_supported:
            self._thinking_supported = False
            payload.pop("enable_thinking", None)
            payload.pop("thinking", None)
            resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return str(data["choices"][0]["message"]["content"])


class MockTranslatorProvider:
    """Deterministic offline provider for CI tests and no-network verification."""

    def __init__(self, target_lang: str = "zh") -> None:
        self.target_lang = target_lang
        self.model_name = "mock-deterministic"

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
        tag = "[译]" if self.target_lang.startswith("zh") else f"[{self.target_lang}]"
        for k, v in src_map.items():
            # Preserve all {{KEEP_n}} placeholders verbatim, and keep every <sN>...</sN> inline
            # style marker pair intact so the offline tests exercise the span write-back path.
            out[k] = f"{tag} {v}"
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


def validate_translation_detail(
    src_text: str,
    dst_text: str,
    protected_tokens: Optional[dict[str, Any]] = None,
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

    src_nums = _extract_numeric_values(src_text, for_dst=False)
    if src_nums:
        dst_nums = _extract_numeric_values(norm_dst, for_dst=True)
        for sv in src_nums:
            if not any(abs(dv - sv) <= max(1e-3, abs(sv) * 1e-4) for dv in dst_nums):
                return False, norm_dst, f"missing numeric value {sv:g}"
    return True, norm_dst, ""


def validate_translation(src_text: str, dst_text: str) -> tuple[bool, str]:
    """Validate {{KEEP_n}} preservation and numeric/CJK-magnitude equivalence."""
    ok, norm, _ = validate_translation_detail(src_text, dst_text)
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


async def _prescan_glossary(
    ir: IRDocument,
    provider: TranslatorProvider,
    user_glossary: Optional[dict[str, str]],
) -> None:
    sample_lines: list[str] = [o.src_title for o in ir.outlines[:30]]
    for page in ir.pages[:3]:
        for blk in page.blocks[:15]:
            if not blk.locked and blk.src_text.strip():
                sample_lines.append(blk.src_text.strip())
    if sample_lines:
        sys_p = (
            "You are a terminology extractor. Return ONLY a JSON object with keys "
            "`doc_summary` (string) and `glossary` (object mapping 10-40 domain terms "
            f"to {_target_name(ir)}). Keep standard alphanumeric sensor, standard, or "
            "protocol codes (such as Pt100, HART, RS485) verbatim."
        )
        usr_p = "\n".join(sample_lines[:40])
        try:
            raw = await _call_with_backoff(lambda: provider.complete(sys_p, usr_p), retries=2)
            data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))  # type: ignore[union-attr]
            if isinstance(data.get("doc_summary"), str):
                ir.doc_meta.doc_summary = data["doc_summary"]
            if isinstance(data.get("glossary"), dict):
                merged = {str(k): str(v) for k, v in data["glossary"].items()}
                merged.update(ir.doc_meta.glossary)
                ir.doc_meta.glossary = merged
        except Exception:
            pass
    if user_glossary:
        ir.doc_meta.glossary.update(user_glossary)


async def _translate_outlines(ir: IRDocument, provider: TranslatorProvider) -> None:
    flat: list[OutlineNode] = []

    def collect(nodes: list[OutlineNode]) -> None:
        for n in nodes:
            flat.append(n)
            collect(n.children)

    collect(ir.outlines)
    if not flat:
        return
    src_map = {n.id: n.src_title for n in flat if n.src_title.strip()}
    if not src_map:
        return
    sys_p = (
        f"Translate PDF bookmark titles into {_target_name(ir)}. "
        f"{_glossary_clause(' '.join(src_map.values()), ir.doc_meta.glossary)}"
        "Return ONLY valid JSON mapping the exact same keys."
    )
    try:
        raw = await _call_with_backoff(lambda: provider.complete(sys_p, json.dumps(src_map, ensure_ascii=False)), retries=2)
        res = _extract_json_object(raw)
        for n in flat:
            n.dst_title = res.get(n.id, n.src_title)
    except Exception:
        for n in flat:
            n.dst_title = n.src_title


def _estimate_char_budget(blk: Any, target_lang: Optional[str]) -> Optional[int]:
    """Estimate character budget for tight containers (table cells, titles, headers/footers, single-line)."""
    src = (getattr(blk, "src_text", "") or "").strip()
    if len(src) <= 4:
        return None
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
    raw_cap = int((bw / max(avg_cw, 3.0)) * est_lines * 1.15)
    return max(raw_cap, 8)


async def shorten_text_with_llm(
    provider: TranslatorProvider,
    src_text: str,
    dst_text: str,
    target_lang: str,
    max_chars: int,
    protected_tokens: Optional[dict[str, Any]] = None,
) -> str:
    """Tier-4 overflow shortening while preserving all {{KEEP_n}} tokens."""
    keep_clause = (
        "Preserve ALL {{KEEP_n}} placeholders and numeric values verbatim."
        if "{{" in (src_text or "")
        else "Preserve numeric values verbatim and do NOT invent or output any {{KEEP_n}} placeholders."
    )
    sys_p = (
        f"Shorten this {target_language_name(target_lang)} text so it fits within {max_chars} characters. "
        f"{keep_clause} Keep it in {target_language_name(target_lang)}; do not switch language. "
        "Return ONLY the shortened text."
    )
    usr_p = f"SOURCE: {src_text}\nTEXT: {dst_text}"
    try:
        cand = await _call_with_backoff(lambda: provider.complete(sys_p, usr_p), retries=2)
        cand = strip_unknown_keep_tokens(cand.strip().strip('"'), src_text)
        ok, norm, _ = validate_translation_detail(src_text, cand, protected_tokens=protected_tokens)
        return norm if ok and norm and len(norm) < len(dst_text) else dst_text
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
    ok, norm = validate_translation(src_text, cand)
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
        ok, norm, _reason = (
            validate_translation_detail(blk.src_text, strip_inline_span_tags(cand)[0], blk.protected_tokens)
            if cand is not None
            else (False, "", "missing block ID in JSON output")
        )
        if ok and norm:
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


async def run_pass6_translate(
    ir: IRDocument,
    provider: TranslatorProvider,
    user_glossary: Optional[dict[str, str]] = None,
    cache_path: Optional[Path] = None,
    max_concurrency: int = 4,
    on_page_done: Optional[Callable[[int], Any]] = None,
    on_stage: Optional[Callable[[str, dict[str, Any]], Any]] = None,
) -> IRDocument:
    """Run Pass 6a (glossary), 6b (concurrent batch translation + flow_link), 6c (outlines)."""
    cache = _DiskCache(cache_path)
    if on_stage:
        on_stage("stage_changed", {"stage": "prescan_glossary", "lang": ir.doc_meta.target_lang})
    await _prescan_glossary(ir, provider, user_glossary)
    await _translate_outlines(ir, provider)

    # Only terms that actually occur in the document take part in the cache key: keying on
    # the whole table meant adding one unused entry invalidated every block in the job.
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
    glossary_json = json.dumps(used_glossary, ensure_ascii=False, sort_keys=True)
    g_hash = hashlib.sha256(glossary_json.encode("utf-8")).hexdigest()[:12]

    # Collect flow_link groups across pages
    flow_groups: dict[str, list[tuple[int, Any]]] = {}
    for page in ir.pages:
        if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
            continue
        for blk in page.blocks:
            if not blk.locked and blk.flow_link is not None:
                flow_groups.setdefault(blk.flow_link.group_id, []).append((page.page_index, blk))

    sem = asyncio.Semaphore(max(1, max_concurrency))
    flow_results: dict[str, list[str]] = {}

    async def translate_flow(gid: str, members: list[tuple[int, Any]]) -> None:
        members.sort(key=lambda t: t[1].flow_link.part_index)
        merged_src = " ".join(m[1].src_text for m in members)
        ratios = [m[1].flow_link.char_ratio for m in members]
        ckey = _DiskCache.make_key(provider.model_name, ir.doc_meta.source_lang, ir.doc_meta.target_lang or "en", ir.doc_meta.preset, g_hash, merged_src)
        cached = cache.get(ckey)
        if cached is not None:
            flow_results[gid] = _split_flow_translation(cached, ratios)
            return
        sys_p = (
            f"Translate the source paragraph into {_target_name(ir)}. "
            f"{_glossary_clause(merged_src, ir.doc_meta.glossary)}"
            "Never return the original text as the translation. "
            f"Preserve ALL {{{{KEEP_n}}}} placeholders and numbers verbatim. "
            'Return ONLY JSON {"flow": "..."}.'
        )
        translated = merged_src
        async with sem:
            for _ in range(3):
                try:
                    raw = await _call_with_backoff(lambda: provider.complete(sys_p, json.dumps({"flow": merged_src}, ensure_ascii=False)), retries=2)
                    cand = _extract_json_object(raw).get("flow", "")
                    ok, norm = validate_translation(merged_src, cand)
                    if ok and norm:
                        translated = norm
                        cache.put(ckey, translated)
                        break
                except Exception:
                    pass
        flow_results[gid] = _split_flow_translation(translated, ratios)

    if flow_groups:
        await asyncio.gather(*(translate_flow(gid, members) for gid, members in flow_groups.items()))

    if on_stage:
        on_stage("stage_changed", {"stage": "translating_pages", "lang": ir.doc_meta.target_lang})

    async def translate_page(page_idx: int) -> None:
        page = ir.pages[page_idx]
        if page.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
            if on_page_done:
                on_page_done(page_idx)
            return

        pending: list[Any] = []
        # G5: tagged source text per block (plain `src_text` when the block has no style deviation).
        span_src: dict[str, str] = {}
        for blk in page.blocks:
            if blk.locked or not blk.src_text.strip():
                continue
            span_src[blk.id] = wrap_inline_span_tags(blk)
            if blk.flow_link is not None:
                parts = flow_results.get(blk.flow_link.group_id, [])
                if blk.flow_link.part_index < len(parts):
                    blk.dst_text = apply_span_dst_ranges(blk, parts[blk.flow_link.part_index])
                else:
                    blk.dst_text = blk.src_text
                continue
            bud = _estimate_char_budget(blk, ir.doc_meta.target_lang)
            preset_key = f"{ir.doc_meta.preset}|b{bud}" if bud is not None else ir.doc_meta.preset
            # Span-tagged blocks must not reuse a plain-text cache entry: its translation carries no
            # markers, so colour/bold runs would be silently lost on a cache hit.
            if span_src[blk.id] != blk.src_text:
                preset_key = f"{preset_key}|sp"
            ckey = _DiskCache.make_key(provider.model_name, ir.doc_meta.source_lang, ir.doc_meta.target_lang or "en", preset_key, g_hash, blk.src_text)
            cached = cache.get(ckey)
            if cached is not None:
                # Older cache entries may carry hallucinated {{KEEP_n}} tokens; scrub on every hit.
                blk.dst_text = apply_span_dst_ranges(blk, strip_unknown_keep_tokens(cached, blk.src_text))
            else:
                pending.append(blk)

        # Translate paragraph-atomic char-budget batches concurrently with rolling context & split retry
        batches = _build_char_budget_batches(pending, max_chars=2200, max_blocks=10)

        async def run_batch(batch: list[Any], prev_tail: str = "") -> None:
            req_map = {b.id: span_src.get(b.id, b.src_text) for b in batch}
            req_text = "\n".join(req_map.values())
            has_tags = any(span_src.get(b.id, b.src_text) != b.src_text for b in batch)
            budgets: dict[str, int] = {}
            for b in batch:
                bud = _estimate_char_budget(b, ir.doc_meta.target_lang)
                if bud is not None:
                    budgets[b.id] = bud
            budget_hint = (
                f" Keep translations concise for tight boxes (max chars per block ID): {json.dumps(budgets, ensure_ascii=False)}."
                if budgets
                else ""
            )
            ctx_hint = (
                f" Preceding paragraph tail (READ-ONLY context for pronoun/terminology continuity, DO NOT translate or include in JSON): {prev_tail}."
                if prev_tail
                else ""
            )
            # The semantic instruction is exactly one sentence and comes first; every other
            # clause is a *format* constraint. Keeping the ratio of "translate this" to
            # "preserve that" high is the whole point: with 10 keys in one JSON the format
            # clauses used to drown the instruction out and short blocks came back verbatim.
            sys_p = (
                f"Translate every value in the user JSON into {_target_name(ir)}. "
                "Never return the original text as the translation: if a value genuinely "
                "needs no translation, omit it from the response instead. "
                "Preserve ALL {{KEEP_n}} placeholders and numeric values verbatim."
                f"{_SPAN_PROMPT_HINT if has_tags else ''}"
                f"{budget_hint}{ctx_hint} "
                f"{_glossary_clause(req_text, ir.doc_meta.glossary)}"
                "Return ONLY a valid JSON object mapping the EXACT same block IDs."
            )
            try:
                async with sem:
                    raw = await _call_with_backoff(
                        lambda: provider.complete(sys_p, json.dumps(req_map, ensure_ascii=False)),
                        retries=3,
                    )
                res_map = _extract_json_object(raw)
            except Exception:
                if len(batch) > 1:
                    mid = len(batch) // 2
                    await run_batch(batch[:mid], prev_tail)
                    mid_tail = (batch[mid - 1].src_text or "").strip()[-180:]
                    await run_batch(batch[mid:], mid_tail)
                    return
                if WARN_PAGE_TRANSLATE_FAILED not in page.runtime_warnings:
                    page.runtime_warnings.append(WARN_PAGE_TRANSLATE_FAILED)
                for b in batch:
                    b.dst_text = b.src_text
                    if WARN_TRANSLATE_FALLBACK not in b.warnings:
                        b.warnings.append(WARN_TRANSLATE_FALLBACK)
                return

            for b in batch:
                cand = res_map.get(b.id)
                ok, norm, reason = (
                    validate_translation_detail(b.src_text, strip_inline_span_tags(cand)[0], b.protected_tokens)
                    if cand is not None
                    else (False, "", "missing block ID in JSON output")
                )
                if not ok:
                    for _ in range(2):
                        try:
                            retry_sys = (
                                f"{sys_p} The previous response was rejected ({reason}). "
                                f"Return real {_target_name(ir)} text for every requested block, "
                                "keep every {{KEEP_n}} placeholder and numeric value exactly as given."
                            )
                            async with sem:
                                r_raw = await _call_with_backoff(
                                    lambda rs=retry_sys: provider.complete(rs, json.dumps({b.id: span_src.get(b.id, b.src_text)}, ensure_ascii=False)),
                                    retries=2,
                                )
                            r_map = _extract_json_object(r_raw)
                            r_cand = r_map.get(b.id, "")
                            ok, norm, reason = validate_translation_detail(
                                b.src_text, strip_inline_span_tags(r_cand)[0], b.protected_tokens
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
                if (ok or soft_numeric_ok) and norm:
                    # Strip <sN> markers into dst_text and record dst_start/dst_end on each span.
                    b.dst_text = apply_span_dst_ranges(b, cand or norm)
                    b_bud = budgets.get(b.id)
                    p_key = f"{ir.doc_meta.preset}|b{b_bud}" if b_bud is not None else ir.doc_meta.preset
                    if span_src.get(b.id, b.src_text) != b.src_text:
                        p_key = f"{p_key}|sp"
                    ckey = _DiskCache.make_key(provider.model_name, ir.doc_meta.source_lang, ir.doc_meta.target_lang or "en", p_key, g_hash, b.src_text)
                    cache.put(ckey, cand or norm)
                else:
                    b.dst_text = b.src_text
                    for sp in b.spans:
                        sp["dst_start"] = None
                        sp["dst_end"] = None
                    if WARN_TRANSLATE_FALLBACK not in b.warnings:
                        b.warnings.append(WARN_TRANSLATE_FALLBACK)

        if batches:
            batch_pairs = [
                (b, (batches[bi - 1][-1].src_text or "").strip()[-180:] if bi > 0 else "")
                for bi, b in enumerate(batches)
            ]
            await asyncio.gather(*(run_batch(b, pt) for b, pt in batch_pairs))
        if on_page_done:
            on_page_done(page_idx)

    await asyncio.gather(*(translate_page(i) for i in range(len(ir.pages))))
    cache.flush()
    return ir
