"""Target-language identity: codes stay codes, prompts get English names.

Two consumers, deliberately kept apart:

* the prompt receives an English *name* -- a lone `es` anchors the model far less
  than `Spanish`, and the name is the only language token left in the request now
  that the source language is gone from every prompt;
* everything else (IR `target_lang`, disk-cache key, `ir_{lang}.json`,
  `clean_base_{lang}.pdf`, HTTP `?lang=`, the CJK character-budget branch) keeps
  using the ISO code.

That split is why this table still exists even though the UI already shows English
labels: a display name is not a safe identity. `Chinese (Simplified)` contains a
space and parentheses (illegal-ish in filenames, needs escaping in URLs) and gets
renamed whenever product copy changes, which would silently invalidate every disk
cache entry if it were the key.
"""

from __future__ import annotations

import re

# Ordered as the workbench dropdown lists them; the single source of truth for codes.
TARGET_LANG_NAMES: dict[str, str] = {
    "zh": "Chinese (Simplified)",
    "en": "English",
    "de": "German",
    "ja": "Japanese",
    "ko": "Korean",
    "fr": "French",
    "es": "Spanish",
    "ru": "Russian",
    "ar": "Arabic",
    "pt": "Portuguese",
    "it": "Italian",
    "nl": "Dutch",
    "pl": "Polish",
    "tr": "Turkish",
    "vi": "Vietnamese",
    "th": "Thai",
    "id": "Indonesian",
    "hi": "Hindi",
    "zh-TW": "Chinese (Traditional)",
}

# Matches the workbench dropdown's first entry and the CLI `--dst` default.
DEFAULT_TARGET_LANG = "zh"

_CJK_BASES = frozenset({"zh", "ja", "ko"})


def _base_code(code: str | None) -> str:
    return (code or "").strip().split("-")[0].lower()


def target_language_name(code: str | None) -> str:
    """English display name for a target language code, for the prompt only.

    Unknown codes pass through unchanged so a caller can still use a BCP-47
    variant without losing it; an empty code falls back to English.
    """
    raw = (code or "").strip()
    if not raw:
        return TARGET_LANG_NAMES[DEFAULT_TARGET_LANG]
    if raw in TARGET_LANG_NAMES:
        return TARGET_LANG_NAMES[raw]
    base = _base_code(raw)
    if base in TARGET_LANG_NAMES:
        return TARGET_LANG_NAMES[base]
    return raw


def is_cjk_target(code: str | None) -> bool:
    """True when the target script is CJK (drives the character-budget estimate).

    Must read the code, never the display name: `"chinese (simplified)".startswith("zh")`
    is False, so a label-keyed check would silently disable the tight-box budget for
    every Chinese job.
    """
    return _base_code(code) in _CJK_BASES


def same_language(a: str | None, b: str | None) -> bool:
    """True when two codes name the same language (zh vs zh-CN counts).

    `auto` is never the same as anything: an unresolved source language must not
    short-circuit a translation job.
    """
    left, right = (a or "").strip().lower(), (b or "").strip().lower()
    if not left or not right or left == "auto":
        return False
    return _base_code(left) == _base_code(right)


# --- source language: "auto" is resolved to a code, never sent to a prompt -----

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
_ARABIC_RE = re.compile(r"[\u0600-\u06ff]")

# Below this many letters a sample carries no usable language signal.
_LANG_MIN_LETTERS = 12


def _script_counts(text: str) -> dict[str, int]:
    return {
        "cjk": len(_CJK_RE.findall(text)),
        "kana": len(_KANA_RE.findall(text)),
        "hangul": len(_HANGUL_RE.findall(text)),
        "cyrillic": len(_CYRILLIC_RE.findall(text)),
        "arabic": len(_ARABIC_RE.findall(text)),
        "latin": len(re.findall(r"[A-Za-z\u00c0-\u00ff]", text)),
        "letters": sum(1 for ch in text if ch.isalpha()),
    }


def detect_source_lang(texts: list[str] | tuple[str, ...], *, sample_chars: int = 20000) -> str | None:
    """Best-effort source language code from raw block text, or None when unsure.

    Script detection only: it separates Chinese/Japanese/Korean/Cyrillic/Arabic from
    Latin-script languages and calls every Latin-script document `en`. That is enough
    for what the code is still used for (labelling the job, choosing the glossary
    direction, spotting blocks already in the target language) and it is deliberately
    not used to steer the translation itself.
    """
    buf: list[str] = []
    used = 0
    for text in texts:
        if not text:
            continue
        chunk = text[: max(0, sample_chars - used)]
        buf.append(chunk)
        used += len(chunk)
        if used >= sample_chars:
            break
    sample = " ".join(buf)
    if not sample.strip():
        return None
    counts = _script_counts(sample)
    if counts["letters"] < _LANG_MIN_LETTERS:
        return None
    # Japanese first: it always mixes kana with Han characters.
    if counts["kana"] >= 8 or (counts["kana"] > 0 and counts["kana"] * 4 >= counts["cjk"]):
        return "ja"
    if counts["hangul"] >= 8:
        return "ko"
    if counts["cjk"] >= max(8, counts["latin"]):
        return "zh"
    if counts["cyrillic"] >= max(8, counts["latin"] // 2):
        return "ru"
    if counts["arabic"] >= max(8, counts["latin"] // 2):
        return "ar"
    if counts["latin"] >= max(8, counts["cjk"] * 2):
        return "en"
    return None


def resolve_source_lang(declared: str | None, texts: list[str] | tuple[str, ...]) -> str:
    """Turn a caller-supplied source language into a concrete code (never `auto`).

    An explicit non-`auto` value always wins. Otherwise we detect from the document
    text and fall back to `en`, which is the default the cache key already assumed.
    """
    raw = (declared or "").strip()
    if raw and raw.lower() != "auto":
        return raw
    return detect_source_lang(texts) or "en"


# --- paragraph direction (RTL / bidi, roadmap Q12) -----------------------------

# RTL languages whose paragraphs default to right alignment.
RTL_LANGS: frozenset[str] = frozenset({"ar", "he", "fa", "ur", "yi", "dv", "ps"})

# UBA mirroring pairs (Unicode BidiMirroring.txt): a neutral bracket inside an RTL run is
# rendered as its mirror image. Only the pairs that reach a translated paragraph matter.
_RTL_MIRROR: dict[str, str] = {
    "(": ")",
    ")": "(",
    "[": "]",
    "]": "[",
    "{": "}",
    "}": "{",
    "<": ">",
    ">": "<",
    "«": "»",
    "»": "«",
    "‹": "›",
    "›": "‹",
    "\u2039": "\u203a",
    "\u203a": "\u2039",
}

_RTL_STRONG_RE = re.compile(
    "[\u0590-\u05ff\u0600-\u06ff\u0700-\u074f\u0750-\u077f\u0780-\u07bf"
    "\u07c0-\u07ff\u0800-\u083f\u0840-\u085f\u08a0-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]"
)
# Strong left-to-right letters (script-bearing, not digits). Digits are weak/EN and must not
# flip a paragraph's base direction, which is why they are excluded here.
_LTR_STRONG_RE = re.compile(
    "[\u0041-\u005a\u0061-\u007a\u00c0-\u024f\u0370-\u03ff\u0400-\u04ff"
    "\u0530-\u058f\u10a0-\u10ff\u1e00-\u1eff\u2c60-\u2c7f\ua720-\ua7ff]"
    "|[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uff66-\uff9f]"
)


def is_rtl_lang(code: str | None) -> bool:
    """True when the target language is written right-to-left."""
    return _base_code(code) in RTL_LANGS


def detect_direction(text: str) -> str:
    """Paragraph base direction for `text`: ``"rtl"`` or ``"ltr"``.

    Follows UBA rule P2/P3 -- the first *strong* character decides. Digits, whitespace and
    punctuation are skipped so a paragraph opening with a number or a quote still gets the
    direction of its letters. Text with no strong character at all is LTR (P3 default).
    """
    for ch in text or "":
        if _RTL_STRONG_RE.match(ch):
            return "rtl"
        if _LTR_STRONG_RE.match(ch) or (ch.isalpha() and ord(ch) > 0x2FF):
            return "ltr"
    return "ltr"


def mirror_rtl_punctuation(text: str) -> str:
    """Mirror bracket characters for an RTL run (UBA mirroring, no nesting analysis)."""
    if not text:
        return text
    return "".join(_RTL_MIRROR.get(ch, ch) for ch in text)


def has_ltr_strong(text: str) -> bool:
    """True when `text` contains a strong LTR letter (so its brackets are not mirrored).

    Digits are deliberately excluded: ``"2.0"`` is weak/EN in UBA terms and must not stop
    the surrounding RTL run from mirroring its own brackets.
    """
    return bool(_LTR_STRONG_RE.search(text or ""))


__all__ = [
    "DEFAULT_TARGET_LANG",
    "RTL_LANGS",
    "TARGET_LANG_NAMES",
    "detect_direction",
    "detect_source_lang",
    "has_ltr_strong",
    "is_cjk_target",
    "is_rtl_lang",
    "mirror_rtl_punctuation",
    "resolve_source_lang",
    "same_language",
    "target_language_name",
]
