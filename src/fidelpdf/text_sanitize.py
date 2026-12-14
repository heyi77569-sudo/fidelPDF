"""Text sanitization shared by the parse and write paths.

PDF text extraction has two independent ways to produce **lone UTF-16 surrogates**:

* a ``/ToUnicode`` CMap whose destination is a single code unit inside ``D800-DFFF``
  (common in math/symbol fonts, e.g. ``<01> <D835>`` ``<02> <DF0F>``);
* a content stream that splits an astral character's surrogate pair across two show
  operations, which extraction then observes in visual order (``\\udf0f\\ud835``).

A lone surrogate is not a character: it renders as a notdef box and it makes every later
``json.dumps`` / ``model_dump_json`` fail with *"surrogates not allowed"*, taking the whole
document down at IR-save time. Sanitizing once, at the point where block text is assembled,
keeps the IR JSON-serializable no matter what the PDF contains.
"""

from __future__ import annotations

REPLACEMENT = "\ufffd"

_SURROGATE_LO = 0xD800
_SURROGATE_HI = 0xDFFF


def has_lone_surrogate(text: str) -> bool:
    """True when `text` contains a code unit in the UTF-16 surrogate block."""
    return any(_SURROGATE_LO <= ord(ch) <= _SURROGATE_HI for ch in text or "")


def _combine(hi: int, lo: int) -> str:
    return chr(0x10000 + ((hi - _SURROGATE_LO) << 10) + (lo - 0xDC00))


def sanitize_text(text: str, *, replacement: str = REPLACEMENT) -> str:
    """Return `text` with surrogate pairs combined and lone surrogates replaced.

    A high-then-low pair is combined normally. A low-then-high pair is *also* combined --
    extraction that walked a right-to-left content stream reports the pair reversed, and
    ``\\udf0f\\ud835`` is the same astral character as ``\\ud835\\udf0f``. Anything still
    unpaired becomes `replacement` so the result is always valid UTF-8.
    """
    if not text or not has_lone_surrogate(text):
        return text
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        cp = ord(text[i])
        if _SURROGATE_LO <= cp <= 0xDBFF and i + 1 < n:
            nxt = ord(text[i + 1])
            if 0xDC00 <= nxt <= _SURROGATE_HI:
                out.append(_combine(cp, nxt))
                i += 2
                continue
        if 0xDC00 <= cp <= _SURROGATE_HI and i + 1 < n:
            nxt = ord(text[i + 1])
            if _SURROGATE_LO <= nxt <= 0xDBFF:
                out.append(_combine(nxt, cp))
                i += 2
                continue
        out.append(replacement if _SURROGATE_LO <= cp <= _SURROGATE_HI else text[i])
        i += 1
    return "".join(out)


__all__ = ["has_lone_surrogate", "sanitize_text"]
