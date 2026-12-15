"""Private-use (PUA) code point normalization for PDF text extraction.

Symbol/Wingdings/Dingbats fonts map their glyphs into the Private Use Area
(``U+F020``-``U+F0FF`` for Adobe Symbol, ``U+F000``-``U+F0FF`` for the common
"Dingbats-as-PUA" encodings). A PUA code point is **not** a character: it renders as
.notdef (a tofu square) in every normal text font, and it survives translation verbatim
because the LLM correctly treats it as a non-word symbol.

Observed in the corpus: `spirit_island_rules_reference_v1_2_en.pdf` uses Symbol bullets
(``U+F0B7``), and the overlay painted a tofu square on top of the surrounding text on
three pages.

Normalizing at the extraction boundary turns the PUA code point into the real character
(``U+F0B7`` -> ``U+2022`` BULLET), which every CJK/Latin fallback font already covers.
"""

from __future__ import annotations

# Adobe Symbol encoding: code -> Unicode. Only the entries a document realistically emits
# are listed; anything missing keeps the generic PUA fallback below.
_SYMBOL: dict[int, str] = {
    0x20: " ", 0x21: "!", 0x22: "\u2200", 0x23: "#", 0x24: "\u2203", 0x25: "%", 0x26: "&",
    0x27: "\u220b", 0x28: "(", 0x29: ")", 0x2A: "\u2217", 0x2B: "+", 0x2C: ",", 0x2D: "\u2212",
    0x2E: ".", 0x2F: "/", 0x3A: ":", 0x3B: ";", 0x3C: "<", 0x3D: "=", 0x3E: ">", 0x3F: "?",
    0x40: "\u2245", 0x41: "\u0391", 0x42: "\u0392", 0x43: "\u03a7", 0x44: "\u0394", 0x45: "\u0395",
    0x46: "\u03a6", 0x47: "\u0393", 0x48: "\u0397", 0x49: "\u0399", 0x4A: "\u03d1", 0x4B: "\u039a",
    0x4C: "\u039b", 0x4D: "\u039c", 0x4E: "\u039d", 0x4F: "\u039f", 0x50: "\u03a0", 0x51: "\u0398",
    0x52: "\u03a1", 0x53: "\u03a3", 0x54: "\u03a4", 0x55: "\u03a5", 0x56: "\u03c2", 0x57: "\u03a9",
    0x58: "\u039e", 0x59: "\u03a8", 0x5A: "\u0396", 0x5B: "[", 0x5C: "\u2234", 0x5D: "]",
    0x5E: "\u22a5", 0x5F: "_", 0x60: "\u203e", 0x61: "\u03b1", 0x62: "\u03b2", 0x63: "\u03c7",
    0x64: "\u03b4", 0x65: "\u03b5", 0x66: "\u03c6", 0x67: "\u03b3", 0x68: "\u03b7", 0x69: "\u03b9",
    0x6A: "\u03d5", 0x6B: "\u03ba", 0x6C: "\u03bb", 0x6D: "\u03bc", 0x6E: "\u03bd", 0x6F: "\u03bf",
    0x70: "\u03c0", 0x71: "\u03b8", 0x72: "\u03c1", 0x73: "\u03c3", 0x74: "\u03c4", 0x75: "\u03c5",
    0x76: "\u03d6", 0x77: "\u03c9", 0x78: "\u03be", 0x79: "\u03c8", 0x7A: "\u03b6", 0x7B: "{",
    0x7C: "|", 0x7D: "}", 0x7E: "\u223c",
    0xA0: "\u20ac", 0xA1: "\u03d2", 0xA2: "\u2032", 0xA3: "\u2264", 0xA4: "\u2044", 0xA5: "\u221e",
    0xA6: "\u0192", 0xA7: "\u2663", 0xA8: "\u2666", 0xA9: "\u2665", 0xAA: "\u2660", 0xAB: "\u2194",
    0xAC: "\u2190", 0xAD: "\u2191", 0xAE: "\u2192", 0xAF: "\u2193",
    0xB0: "\u00b0", 0xB1: "\u00b1", 0xB2: "\u2033", 0xB3: "\u2265", 0xB4: "\u00d7", 0xB5: "\u221d",
    0xB6: "\u2202", 0xB7: "\u2022", 0xB8: "\u00f7", 0xB9: "\u2260", 0xBA: "\u2261", 0xBB: "\u2248",
    0xBC: "\u2026", 0xBD: "\u23d0", 0xBE: "\u23af", 0xBF: "\u21b5",
    0xC0: "\u2135", 0xC1: "\u2111", 0xC2: "\u211c", 0xC3: "\u2118", 0xC4: "\u2297", 0xC5: "\u2295",
    0xC6: "\u2205", 0xC7: "\u2229", 0xC8: "\u222a", 0xC9: "\u2283", 0xCA: "\u2287", 0xCB: "\u2284",
    0xCC: "\u2282", 0xCD: "\u2286", 0xCE: "\u2208", 0xCF: "\u2209",
    0xD0: "\u2220", 0xD1: "\u2207", 0xD2: "\u00ae", 0xD3: "\u00a9", 0xD4: "\u2122", 0xD5: "\u220f",
    0xD6: "\u221a", 0xD7: "\u22c5", 0xD8: "\u00ac", 0xD9: "\u2227", 0xDA: "\u2228", 0xDB: "\u21d4",
    0xDC: "\u21d0", 0xDD: "\u21d1", 0xDE: "\u21d2", 0xDF: "\u21d3",
    0xE0: "\u25ca", 0xE1: "\u2329", 0xE5: "\u2211", 0xF1: "\u232a", 0xF2: "\u222b",
}

# Wingdings-style bullets that show up as list markers in the wild. The exact glyph does not
# matter semantically -- what matters is that it is *a* bullet, not a tofu square.
_WINGDINGS_BULLETS = frozenset({0xFC, 0xD8, 0x9F, 0xA7, 0x6C, 0x6E, 0x71, 0x75, 0x77, 0xFB})

# Common Symbol/Wingdings PUA windows.
_PUA_START = 0xF000
_PUA_END = 0xF8FF
# Only the `F020-F0FF` (Symbol) and `F000-F0FF` (Dingbats) windows can be decoded; the rest of
# the PUA is application-private and has no standard meaning.
_DECODABLE_LO = 0xF020
_DECODABLE_HI = 0xF0FF


def normalize_pua(text: str, replacement: str = "\u2022") -> str:
    """Replace decodable PUA code points with the real character they stand for.

    * ``U+F020``-``U+F0FF`` -> Adobe Symbol mapping when known, else `replacement`;
    * any other PUA code point -> `replacement` (a tofu square is worse than a bullet).

    Non-PUA text is returned unchanged (and untouched strings are returned as-is, so the
    caller can cheaply check identity).
    """
    if not text:
        return text
    hit = False
    for ch in text:
        if _PUA_START <= ord(ch) <= _PUA_END:
            hit = True
            break
    if not hit:
        return text

    out: list[str] = []
    for ch in text:
        cp = ord(ch)
        if not (_PUA_START <= cp <= _PUA_END):
            out.append(ch)
            continue
        low = cp - _PUA_START
        if _DECODABLE_LO - _PUA_START <= low <= _DECODABLE_HI - _PUA_START:
            mapped = _SYMBOL.get(low)
            if mapped is not None:
                out.append(mapped)
                continue
            if low in _WINGDINGS_BULLETS:
                out.append(replacement)
                continue
        out.append(replacement)
    return "".join(out)


__all__ = ["normalize_pua"]
