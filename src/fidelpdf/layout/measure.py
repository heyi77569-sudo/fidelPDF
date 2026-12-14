"""Feasibility curves: the largest scale at which a block still fits its box.

`m_b` is monotone in the scale (a smaller scale never needs more room), so a 12-step
bisection is exact to ~1e-3 and keeps the "measure -> solve" phase independent from the
per-block auto-fit ladder. Widths come from the same HarfBuzz shaping Pass 9 draws with,
so measured == painted.
"""

from __future__ import annotations

from typing import Optional

import threading

from fidelpdf.fonts.resolver import FontSpec, resolve_font
from fidelpdf.ir.schema import BlockIR
from fidelpdf.layout.types import BlockCurve, block_text
from fidelpdf.passes.pass7_typesetter import _fits_box, _wrap_and_measure, expand_display_tokens

_BISECT_STEPS = 12
_EPS = 1e-6
# Bounded: the workbench is a long-lived process, and a per-document cache keyed by block id
# would otherwise grow forever. 4096 curves is a few MB and covers a large book.
_CACHE_MAX = 4096
_CURVE_CACHE: dict[tuple[object, ...], BlockCurve] = {}
_CACHE_LOCK = threading.Lock()


def _cache_get(key: tuple[object, ...]) -> BlockCurve | None:
    with _CACHE_LOCK:
        return _CURVE_CACHE.get(key)


def _cache_put(key: tuple[object, ...], curve: BlockCurve) -> None:
    with _CACHE_LOCK:
        if len(_CURVE_CACHE) >= _CACHE_MAX:
            _CURVE_CACHE.clear()
        _CURVE_CACHE[key] = curve


def _spec_for(block: BlockIR) -> FontSpec:
    text = block_text(block)
    plain = "".join(v for k, v in expand_display_tokens(block, text) if k == "text")
    return resolve_font(block.style.font_family, block.style.is_bold, block.style.is_italic, plain or text)


def floor_scale_for(font_size: float, floor_ratio: float, floor_pt: float) -> float:
    """Scale floor for one block: never below `floor_ratio`, never below `floor_pt` points.

    A block whose source size is already under `floor_pt` must not be *upscaled*, so the
    result is capped at 1.0.
    """
    fs0 = max(float(font_size), 1e-6)
    return min(1.0, max(float(floor_ratio), float(floor_pt) / fs0))


def feasible_curve(
    block: BlockIR,
    box_w: float,
    box_h: float,
    floor_ratio: float,
    floor_pt: float,
    allow_word_break: bool = False,
) -> BlockCurve:
    """Return the largest feasible scale for `block` inside `(box_w, box_h)`."""
    fs0 = max(float(block.style.font_size), 4.0)
    lh = max(float(block.style.line_height), 1.05)
    text = block_text(block)
    if not text.strip():
        return BlockCurve(block.id, 1.0, ("",), (("",),), 0.0)

    key = (
        block.id,
        text,
        round(box_w, 3),
        round(box_h, 3),
        round(fs0, 3),
        round(lh, 3),
        block.style.font_family,
        bool(block.style.is_bold),
        bool(block.style.is_italic),
        round(floor_ratio, 4),
        round(floor_pt, 3),
        bool(allow_word_break),
        tuple(sorted(block.protected_tokens)),
        # Token *names* alone are not enough: two runs can share "{{KEEP_0}}" with different
        # text/size_ratio/bbox, and a cached curve would then be reused for the wrong glyphs.
        repr(sorted(((k, v.model_dump()) for k, v in block.protected_tokens.items()), key=lambda kv: kv[0])),
        repr(block.spans),
    )
    cached = _cache_get(key)
    if cached is not None:
        return cached

    spec = _spec_for(block)

    def evaluate(scale: float) -> tuple[list[str], list[list[str]], float, bool]:
        fs = max(fs0 * scale, 4.0)
        lines, tok_lines, max_lw = _wrap_and_measure(
            block, spec, text, fs, 0.0, box_w, allow_word_break=allow_word_break
        )
        return lines, tok_lines, max_lw, _fits_box(len(lines), max_lw, fs, lh, box_w, box_h)

    floor_scale = floor_scale_for(fs0, floor_ratio, floor_pt)
    lines, tok_lines, max_lw, ok = evaluate(1.0)
    if ok:
        curve = BlockCurve(block.id, 1.0, tuple(lines), tuple(tuple(t) for t in tok_lines), max_lw)
        _cache_put(key, curve)
        return curve

    lo, hi = floor_scale, 1.0
    best: Optional[tuple[float, list[str], list[list[str]], float]] = None
    for _ in range(_BISECT_STEPS):
        mid = (lo + hi) * 0.5
        lines, tok_lines, max_lw, ok = evaluate(mid)
        if ok:
            lo = mid
            best = (mid, lines, tok_lines, max_lw)
        else:
            hi = mid

    if best is None:
        # Even the floor overflows: report the floor wrap and let the engine warn.
        lines, tok_lines, max_lw, _ = evaluate(floor_scale)
        curve = BlockCurve(
            block.id, round(floor_scale, 3), tuple(lines), tuple(tuple(t) for t in tok_lines), max_lw
        )
    else:
        scale, lines, tok_lines, max_lw = best
        curve = BlockCurve(
            block.id, round(max(scale, floor_scale), 3), tuple(lines), tuple(tuple(t) for t in tok_lines), max_lw
        )
    _cache_put(key, curve)
    return curve


def clear_curve_cache() -> None:
    """Test helper: drop memoized curves between synthetic documents."""
    with _CACHE_LOCK:
        _CURVE_CACHE.clear()
