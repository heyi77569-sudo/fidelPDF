"""Cross-platform TrueType (glyf) font resolver with CJK/Latin/RTL fallback."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

from fontTools.ttLib import TTCollection, TTFont


@dataclass(frozen=True)
class FontSpec:
    path: str
    font_number: int = 0
    ps_name: str = "FidelFallback"


_CANDIDATES: dict[tuple[str, bool, bool, str], list[tuple[str, int]]] = {
    # script: "latin" | "cjk" | "rtl"
    ("sans", False, False, "latin"): [
        ("/System/Library/Fonts/Supplemental/Arial.ttf", 0),
        ("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", 0),
        ("/Library/Fonts/Arial Unicode.ttf", 0),
        ("C:/Windows/Fonts/arial.ttf", 0),
        ("C:/Windows/Fonts/segoeui.ttf", 0),
    ],
    ("sans", True, False, "latin"): [
        ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
        ("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Arial.ttf", 0),
        ("C:/Windows/Fonts/arialbd.ttf", 0),
    ],
    ("sans", False, True, "latin"): [
        ("/System/Library/Fonts/Supplemental/Arial Italic.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Arial.ttf", 0),
        ("C:/Windows/Fonts/ariali.ttf", 0),
    ],
    ("sans", True, True, "latin"): [
        ("/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0),
        ("C:/Windows/Fonts/arialbi.ttf", 0),
    ],
    ("serif", False, False, "latin"): [
        ("/System/Library/Fonts/Supplemental/Times New Roman.ttf", 0),
        ("/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Arial.ttf", 0),
        ("C:/Windows/Fonts/times.ttf", 0),
    ],
    ("serif", True, False, "latin"): [
        ("/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Times New Roman.ttf", 0),
        ("C:/Windows/Fonts/timesbd.ttf", 0),
    ],
    ("serif", False, True, "latin"): [
        ("/System/Library/Fonts/Supplemental/Times New Roman Italic.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Times New Roman.ttf", 0),
        ("C:/Windows/Fonts/timesi.ttf", 0),
    ],
    ("serif", True, True, "latin"): [
        ("/System/Library/Fonts/Supplemental/Times New Roman Bold Italic.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf", 0),
        ("C:/Windows/Fonts/timesbi.ttf", 0),
    ],
    ("mono", False, False, "latin"): [
        ("/System/Library/Fonts/Supplemental/Courier New.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Andale Mono.ttf", 0),
        ("C:/Windows/Fonts/cour.ttf", 0),
    ],
    ("mono", True, False, "latin"): [
        ("/System/Library/Fonts/Supplemental/Courier New Bold.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Courier New.ttf", 0),
        ("C:/Windows/Fonts/courbd.ttf", 0),
    ],
    ("mono", False, True, "latin"): [
        ("/System/Library/Fonts/Supplemental/Courier New Italic.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Courier New.ttf", 0),
        ("C:/Windows/Fonts/couri.ttf", 0),
    ],
    ("mono", True, True, "latin"): [
        ("/System/Library/Fonts/Supplemental/Courier New Bold Italic.ttf", 0),
        ("/System/Library/Fonts/Supplemental/Courier New.ttf", 0),
        ("C:/Windows/Fonts/courbi.ttf", 0),
    ],
    ("sans", False, False, "cjk"): [
        ("/System/Library/Fonts/STHeiti Light.ttc", 0),
        ("/System/Library/Fonts/STHeiti Medium.ttc", 0),
        ("/Library/Fonts/Arial Unicode.ttf", 0),
        ("C:/Windows/Fonts/msyh.ttc", 0),
        ("C:/Windows/Fonts/simhei.ttf", 0),
    ],
    ("sans", True, False, "cjk"): [
        ("/System/Library/Fonts/STHeiti Medium.ttc", 0),
        ("/Library/Fonts/Arial Unicode.ttf", 0),
        ("C:/Windows/Fonts/msyhbd.ttc", 0),
        ("C:/Windows/Fonts/msyh.ttc", 0),
    ],
    ("serif", False, False, "cjk"): [
        ("/System/Library/Fonts/Supplemental/Songti.ttc", 0),
        ("/System/Library/Fonts/STHeiti Light.ttc", 0),
        ("/Library/Fonts/Arial Unicode.ttf", 0),
        ("C:/Windows/Fonts/simsun.ttc", 0),
        ("C:/Windows/Fonts/msyh.ttc", 0),
    ],
    ("serif", True, False, "cjk"): [
        ("/System/Library/Fonts/Supplemental/Songti.ttc", 0),
        ("/System/Library/Fonts/STHeiti Medium.ttc", 0),
        ("/Library/Fonts/Arial Unicode.ttf", 0),
        ("C:/Windows/Fonts/simsun.ttc", 0),
        ("C:/Windows/Fonts/msyhbd.ttc", 0),
    ],
    ("sans", False, False, "rtl"): [
        ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", 0),
        ("/Library/Fonts/Arial Unicode.ttf", 0),
        ("/System/Library/Fonts/GeezaPro.ttc", 0),
        ("C:/Windows/Fonts/arial.ttf", 0),
        ("C:/Windows/Fonts/segoeui.ttf", 0),
    ],
}

_CONDENSED_CANDIDATES: dict[tuple[bool, bool], list[tuple[str, int]]] = {
    (False, False): [
        ("/System/Library/Fonts/Supplemental/Arial Narrow.ttf", 0),
        ("/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Regular.ttf", 0),
        ("/usr/share/fonts/truetype/roboto/RobotoCondensed-Regular.ttf", 0),
        ("/usr/share/fonts/truetype/noto/NotoSansCondensed-Regular.ttf", 0),
        ("C:/Windows/Fonts/ARIALN.TTF", 0),
    ],
    (True, False): [
        ("/System/Library/Fonts/Supplemental/Arial Narrow Bold.ttf", 0),
        ("/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Bold.ttf", 0),
        ("/usr/share/fonts/truetype/roboto/RobotoCondensed-Bold.ttf", 0),
        ("C:/Windows/Fonts/ARIALNB.TTF", 0),
    ],
    (False, True): [
        ("/System/Library/Fonts/Supplemental/Arial Narrow Italic.ttf", 0),
        ("/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Italic.ttf", 0),
        ("C:/Windows/Fonts/ARIALNI.TTF", 0),
    ],
    (True, True): [
        ("/System/Library/Fonts/Supplemental/Arial Narrow Bold Italic.ttf", 0),
        ("/usr/share/fonts/truetype/liberation/LiberationSansNarrow-BoldItalic.ttf", 0),
        ("C:/Windows/Fonts/ARIALNBI.TTF", 0),
    ],
}

_UNIVERSAL_FALLBACKS = [
    ("/Library/Fonts/Arial Unicode.ttf", 0),
    ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", 0),
    ("/System/Library/Fonts/STHeiti Medium.ttc", 0),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", 0),
    ("C:/Windows/Fonts/msyh.ttc", 0),
    ("C:/Windows/Fonts/simsun.ttc", 0),
    ("C:/Windows/Fonts/arial.ttf", 0),
]


@lru_cache(maxsize=64)
def _verify_glyf_font(path: str, font_number: int) -> Optional[tuple[str, frozenset[int]]]:
    fp = Path(path)
    if not fp.is_file():
        return None
    try:
        if fp.suffix.lower() == ".ttc":
            ttc = TTCollection(str(fp), lazy=True)
            if font_number >= len(ttc.fonts):
                return None
            tt = ttc.fonts[font_number]
        else:
            tt = TTFont(str(fp), lazy=True)
        if "glyf" not in tt:
            return None
        cmap = tt.getBestCmap() or {}
        ps = ""
        if "name" in tt:
            ps = tt["name"].getDebugName(6) or fp.stem
        return (ps.replace(" ", ""), frozenset(cmap.keys()))
    except Exception:
        return None


def detect_script(text: str) -> str:
    for ch in text:
        cp = ord(ch)
        if (0x0600 <= cp <= 0x06FF) or (0x0590 <= cp <= 0x05FF):
            return "rtl"
        if (0x4E00 <= cp <= 0x9FFF) or (0x3040 <= cp <= 0x30FF) or (0xAC00 <= cp <= 0xD7AF):
            return "cjk"
    return "latin"


def resolve_font(
    font_family: str = "sans",
    is_bold: bool = False,
    is_italic: bool = False,
    text: str = "",
    extra_dirs: Optional[list[Path]] = None,
    condensed: bool = False,
) -> FontSpec:
    """Resolve a verified glyf TrueType font covering characters in `text`."""
    script = detect_script(text)
    fam = font_family if font_family in ("sans", "serif", "mono") else "sans"
    req_cps = {ord(ch) for ch in text if not ch.isspace()}

    candidates: list[tuple[str, int]] = []
    if extra_dirs:
        for d in extra_dirs:
            if d.is_dir():
                for fp in sorted(d.glob("*.ttf")) + sorted(d.glob("*.ttc")):
                    candidates.append((str(fp), 0))
    if condensed and script == "latin":
        for ckey in ((is_bold, is_italic), (is_bold, False), (False, False)):
            candidates.extend(_CONDENSED_CANDIDATES.get(ckey, ()))
    for key in [
        (fam, is_bold, is_italic, script),
        (fam, is_bold, False, script),
        (fam, False, False, script),
        ("sans", is_bold, False, script),
        ("sans", False, False, script),
    ]:
        candidates.extend(_CANDIDATES.get(key, ()))
    candidates.extend(_UNIVERSAL_FALLBACKS)

    best_partial: Optional[FontSpec] = None
    best_missing = 10**9
    seen: set[tuple[str, int]] = set()
    for path, fnum in candidates:
        if (path, fnum) in seen:
            continue
        seen.add((path, fnum))
        verified = _verify_glyf_font(path, fnum)
        if verified is None:
            continue
        ps_name, cmap_cps = verified
        missing = len(req_cps - cmap_cps) if req_cps else 0
        if missing == 0:
            return FontSpec(path=path, font_number=fnum, ps_name=ps_name)
        if missing < best_missing:
            best_missing = missing
            best_partial = FontSpec(path=path, font_number=fnum, ps_name=ps_name)

    if best_partial is not None:
        return best_partial
    raise RuntimeError("No usable TrueType (glyf) font found on system.")
