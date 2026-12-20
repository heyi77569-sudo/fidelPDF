"""Artwork-encoded (vector-outlined) copy detection, block-targeted erasure, and pixel gate.

Why this module exists (docs/GHOST_ROOT_CAUSE_OUTLINED_TEXT.md): Figma / Canva / Illustrator
exports and "print to PDF" writers paint body copy as filled bezier outlines and add a *separate,
non-painting* text layer (hollow Type3 charprocs, or text rendered with Tr 3/7) for search &
accessibility. Pass 5's per-glyph `TJ` surgery then deletes operators that contributed **zero
pixels**, so the original copy stays visible and Pass 9 stamps the translation on top of it.

Crucially the outlines usually live in a **Form XObject** the page paints with `Do`:
Impact Report p10 has 8 operators in its page stream and 3079 subpaths inside `/Fm0`.
A detector that only reads the page stream is blind to 55 of 64 native pages in that file.
The page graph is therefore walked here (with per-invocation CTMs), and the type3 hollow check
lives where the fonts actually are — the resource dictionaries of the forms.

Public API:
  * `inspect_page_ink(page, page_ir)`        -> InkScan (structural + font signals)
  * `erase_page_ink(pdf, page, page_ir, resolve_writable)` -> InkEraseStats
  * `ink_erase_gate_pages(source, clean, pages)` -> per-block pixel gate (opened once)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

import pikepdf

from fidelpdf.geometry import Matrix, pdf_to_visual_bbox
from fidelpdf.ir.schema import PageIR

log = logging.getLogger(__name__)

_CONSTRUCT_PATHS = frozenset({"l", "c", "v", "y"})
# Every path-painting operator, `n` included: `n` ends the path (used as `W n` clip and as the
# neutralised faux-bold paint). Leaving it out merged one path group into the next.
_PAINT_OPS = frozenset({"f", "F", "f*", "b", "B", "b*", "B*", "S", "s", "n"})
_CLIP_OPS = frozenset({"W", "W*"})
_SHOW_OPS = frozenset({"TJ", "Tj", "'", '"'})
_FONT_PAINT_TOKENS = frozenset({b"f", b"F", b"f*", b"S", b"s", b"B", b"B*", b"b", b"b*", b"Do", b"sh"})
_MAX_FORM_DEPTH = 4
MAX_STREAM_OPS = 400_000

# Detection: an outlined-copy page has far more subpaths than characters, and its text layer is
# non-painting (hollow Type3 font or Tr 3/7). Both halves are required; density alone would call
# any page with a complex vector chart "outlined".
MIN_GLYPH_SUBPATHS = 30
SUBPATH_PER_CHAR_RATIO = 0.5
_CHANGED_DELTA = 24  # grey levels: above antialiasing jitter, below a real glyph appearing/vanishing
_INK_DARK = 225
MIN_SOURCE_INK_PIXELS = 64  # at scale 2; below this a block cannot prove anything either way
MIN_BLOCK_CHANGED_RATIO = 0.01


def _num(args: list[Any], i: int) -> float:
    try:
        return float(args[i])  # type: ignore[arg-type]
    except Exception:
        return 0.0


def _points(op: str, args: list[Any]) -> list[tuple[float, float]]:
    if op in ("m", "l"):
        return [(_num(args, 0), _num(args, 1))]
    if op == "c":
        return [(_num(args, i), _num(args, i + 1)) for i in (0, 2, 4)]
    if op in ("v", "y"):
        return [(_num(args, 0), _num(args, 1)), (_num(args, 2), _num(args, 3))]
    return []


def count_glyph_subpaths(ops: list[Any]) -> int:
    """Count path subpaths in one stream. `re` is one complete subpath; `m` opens one."""
    return sum(1 for inst in ops if str(inst.operator) in ("m", "re"))


# --------------------------------------------------------------------------------------
# Fonts: hollow Type3 = metric-only CharProcs (draw nothing)
# --------------------------------------------------------------------------------------

def _as_dict(obj: Any) -> Optional[pikepdf.Dictionary]:
    try:
        if isinstance(obj, pikepdf.Dictionary):
            return obj
        return obj.get_object()
    except Exception:
        return None


def is_hollow_type3(font_obj: Any, cache: Optional[dict[tuple[int, int], bool]] = None) -> bool:
    d = _as_dict(font_obj)
    if not isinstance(d, pikepdf.Dictionary) or str(d.get("/Subtype", "")) != "/Type3":
        return False
    key = d.objgen
    if cache is not None and key != (0, 0) and key in cache:
        return cache[key]
    hollow = False
    cprocs = _as_dict(d.get("/CharProcs"))
    if isinstance(cprocs, pikepdf.Dictionary) and len(cprocs) >= 3:
        sampled = 0
        painted = False
        for stream in cprocs.values():
            if not isinstance(stream, pikepdf.Stream):
                continue
            sampled += 1
            try:
                if set(stream.read_bytes().split()) & _FONT_PAINT_TOKENS:
                    painted = True
                    break
            except Exception:
                continue
            if sampled >= 8:
                break
        hollow = sampled >= 3 and not painted
    if cache is not None and key != (0, 0):
        cache[key] = hollow
    return hollow


def _font_hollow_map(res: Any, cache: dict[tuple[int, int], bool]) -> dict[str, bool]:
    out: dict[str, bool] = {}
    if not isinstance(res, pikepdf.Dictionary):
        return out
    fonts = _as_dict(res.get("/Font"))
    if not isinstance(fonts, pikepdf.Dictionary):
        return out
    for key, fobj in fonts.items():
        try:
            out[str(key)] = is_hollow_type3(fobj, cache)
        except Exception:
            continue
    return out


def _show_profile(ops: list[Any], res: Any, cache: dict[tuple[int, int], bool]) -> tuple[int, int]:
    """(show-text ops, invisible show-text ops) for one stream under its effective resources.

    Invisible means: current font is hollow Type3, or text render mode 3 (invisible) / 7 (clip).
    Tracks Tf/Tr/q/Q so a page mixing real-font captions with outlined prose is counted honestly.
    """
    table = _font_hollow_map(res, cache)
    hollow, mode = False, 0
    stack: list[tuple[bool, int]] = []
    shown = invisible = 0
    for inst in ops:
        op = str(inst.operator)
        args = inst.operands
        if op == "q":
            stack.append((hollow, mode))
        elif op == "Q":
            if stack:
                hollow, mode = stack.pop()
        elif op == "Tf" and args:
            hollow = table.get(str(args[0]), False)
        elif op == "Tr" and args:
            try:
                mode = int(float(args[0]))
            except Exception:
                pass
        elif op in _SHOW_OPS:
            shown += 1
            if hollow or mode in (3, 7):
                invisible += 1
    return shown, invisible


# --------------------------------------------------------------------------------------
# Page stream graph: main + Form XObjects actually painted (with per-invocation CTM)
# --------------------------------------------------------------------------------------

@dataclass
class InkStream:
    """One painting stream in the page's Do-reachable graph."""

    path: str                       # "main" or "main/Fm0/Fm1" (names for Pass 5's CoW resolver)
    ops: list[Any]
    res: Any                        # effective /Resources (own, or inherited from the invoker)
    outers: list[Matrix]            # this stream's user space -> page space, one per invocation
    is_form: bool = False


def _page_resources(page: Any) -> Any:
    try:
        r = page.get("/Resources")
    except Exception:
        return None
    return r if isinstance(r, pikepdf.Dictionary) else None


def _own_resources(stream: Any, inherited: Any) -> Any:
    r = _as_dict(stream.get("/Resources")) if hasattr(stream, "get") else None
    return r if isinstance(r, pikepdf.Dictionary) else inherited


def _xobject(res: Any, name: str) -> Any:
    if not isinstance(res, pikepdf.Dictionary):
        return None
    xobjs = _as_dict(res.get("/XObject"))
    if not isinstance(xobjs, pikepdf.Dictionary):
        return None
    try:
        return xobjs.get(pikepdf.Name("/" + name.lstrip("/")))
    except Exception:
        return None


def _ctm_dos(ops: list[Any]) -> list[tuple[str, Matrix]]:
    """Every `/Name Do` site with the CTM active there (q/Q/cm tracked)."""
    out: list[tuple[str, Matrix]] = []
    ctm = Matrix.identity()
    stack: list[Matrix] = []
    for inst in ops:
        op = str(inst.operator)
        args = inst.operands
        if op == "q":
            stack.append(ctm)
        elif op == "Q":
            if stack:
                ctm = stack.pop()
        elif op == "cm" and len(args) == 6:
            # Row-vector convention: the new matrix is applied before the CTM already in force.
            ctm = Matrix(*(_num(list(args), i) for i in range(6))).matmul(ctm)
        elif op == "Do" and args:
            out.append((str(args[0]).lstrip("/"), ctm))
    return out


def _matrix_of(stream: Any) -> Matrix:
    raw = _as_dict(stream.get("/Matrix")) if hasattr(stream, "get") else None
    if isinstance(raw, pikepdf.Array) and len(raw) == 6:
        return Matrix(*(_num(list(raw), i) for i in range(6)))
    return Matrix.identity()


def _key_of(m: Matrix) -> tuple[float, ...]:
    return tuple(round(v, 3) for v in (m.a, m.b, m.c, m.d, m.e, m.f))


def collect_streams(page: Any, page_ops: Optional[list[Any]] = None) -> list[InkStream]:
    """Walk main + every Form XObject reachable through `Do`, accumulating invocation CTMs.

    Only Form XObjects are opened: images are not content streams. Forms invoked from several
    sites keep the union of their CTMs so "inside a block on some call" never erases shared art.
    """
    res0 = _page_resources(page)
    main_ops = page_ops if page_ops is not None else list(pikepdf.parse_content_stream(page))
    streams: list[InkStream] = [InkStream("main", main_ops, res0, [Matrix.identity()])]
    forms: dict[tuple[int, int], InkStream] = {}
    queue: list[tuple[str, InkStream]] = [("main", streams[0])]

    while queue:
        parent_path, st = queue.pop(0)
        depth = st.path.count("/") - 1
        if depth >= _MAX_FORM_DEPTH:
            continue
        for name, ctm_at_do in _ctm_dos(st.ops):
            xobj = _xobject(st.res, name)
            if not isinstance(xobj, pikepdf.Stream) or str(xobj.get("/Subtype", "")) != "/Form":
                continue
            try:
                child_ops = list(pikepdf.parse_content_stream(xobj))
            except Exception:
                continue
            if not child_ops or len(child_ops) > MAX_STREAM_OPS:
                continue
            child_path = f"{parent_path}/{name}"
            mat = _matrix_of(xobj)
            new_outers = [mat.matmul(ctm_at_do.matmul(o)) for o in st.outers]
            og = xobj.objgen
            entry = forms.get(og)
            if entry is None:
                entry = InkStream(child_path, child_ops, _own_resources(xobj, st.res), [], is_form=True)
                forms[og] = entry
                streams.append(entry)
                grew = True
            else:
                grew = False
            have = {_key_of(m) for m in entry.outers}
            for m in new_outers:
                k = _key_of(m)
                if k not in have:
                    have.add(k)
                    entry.outers.append(m)
                    grew = True
            if grew:
                queue.append((entry.path, entry))
    return streams


@dataclass
class InkScan:
    candidate: bool = False
    subpaths: int = 0
    show_ops: int = 0
    invisible_show_ops: int = 0
    streams: int = 0
    chars: int = 0
    hollow_used: bool = False
    error: Optional[str] = None


def inspect_page_ink(page: Any, page_ir: PageIR, use_base_locked: bool = True) -> InkScan:
    """Font + structure signals across the whole Do-reachable stream graph."""
    chars = sum(
        len(b.src_text or "")
        for b in page_ir.blocks
        if not (b.base_locked if use_base_locked else b.locked)
    )
    scan = InkScan(chars=chars)
    if chars < 1:
        return scan
    cache: dict[tuple[int, int], bool] = {}
    try:
        streams = collect_streams(page)
    except Exception as exc:
        scan.error = f"{type(exc).__name__}: {exc}"
        log.warning("outlined-ink scan failed for page %s: %s", page_ir.page_index, exc)
        return scan

    for st in streams:
        scan.streams += 1
        sub = count_glyph_subpaths(st.ops)
        scan.subpaths += sub
        shown, invisible = _show_profile(st.ops, st.res, cache)
        scan.show_ops += shown
        scan.invisible_show_ops += invisible
        if invisible:
            scan.hollow_used = True
    # Both signals required: non-painting text layer *and* glyph-density path outlines.
    scan.candidate = (
        scan.invisible_show_ops >= 1
        and scan.subpaths >= MIN_GLYPH_SUBPATHS
        and scan.subpaths >= SUBPATH_PER_CHAR_RATIO * chars
    )
    return scan


# --------------------------------------------------------------------------------------
# Erasure
# --------------------------------------------------------------------------------------

def _block_targets(
    page_ir: PageIR, use_base_locked: bool = True
) -> list[tuple[float, float, float, float, float]]:
    """(x0, y0, x1, y1, font_size) for every block Pass 5 is allowed to strip (same lock semantics)."""
    out: list[tuple[float, float, float, float, float]] = []
    for b in page_ir.blocks:
        if b.base_locked if use_base_locked else b.locked:
            continue
        x0, y0, x1, y1 = b.src_bbox
        if x1 <= x0 or y1 <= y0:
            continue
        out.append((x0, y0, x1, y1, max(float(b.style.font_size or 0.0), 1.0)))
    return out


@dataclass
class InkEraseStats:
    streams: int = 0
    subpaths: int = 0
    dropped: int = 0
    kept: int = 0
    mixed_paths: int = 0
    kept_rect: int = 0
    kept_clip: int = 0
    candidate: bool = False

    @property
    def dropped_ratio(self) -> float:
        return self.dropped / self.subpaths if self.subpaths else 0.0

    def absorb(self, other: "InkEraseStats") -> None:
        self.streams += other.streams
        self.subpaths += other.subpaths
        self.dropped += other.dropped
        self.kept += other.kept
        self.mixed_paths += other.mixed_paths
        self.kept_rect += other.kept_rect
        self.kept_clip += other.kept_clip


def _translate(out: list[Any], op_name: str, args: list[Any]) -> int:
    out.append(([a for a in args], pikepdf.Operator(op_name)))
    return len(out) - 1


def _rewrite_stream(
    ops: list[Any],
    outer_ctms: list[Matrix],
    targets: list[tuple[float, float, float, float, float]],
    cbox: tuple[float, float, float, float],
    rotation: int,
) -> tuple[list[Any], InkEraseStats]:
    """Rewrite one stream: erase glyph subpaths inside unlocked blocks, touch nothing else.

    PDF path-object state machine (ISO 32000-1 §8.5):
      * `m` starts a new subpath (an open subpath is closed first);
      * `re` is a *complete* subpath of its own — it never merges into a preceding open one;
      * `l/c/v/y` extend the current subpath; `h` closes it (a following construct starts fresh);
      * `W/W*` apply to the **entire current path**, i.e. every subpath accumulated so far;
      * every paint op **including `n`** consumes (ends) the current path and clears pending state;
      * colour / ExtGState / text operators are state changes only: they neither end nor belong to
        the path, so they are never deleted and never split a path group.

    When a subpath is dropped only its own geometry operators (`m/l/c/v/y/h/re`) are voided; paint
    operators and any state operators interleaved among the geometry stay byte-for-byte, so colour,
    alpha, clip chains and fake-bold `n` neutralisations are preserved.
    """
    stats = InkEraseStats()
    out: list[Any] = []
    pending: list[dict[str, Any]] = []
    cur: Optional[dict[str, Any]] = None
    ctm = Matrix.identity()
    stack: list[Matrix] = []
    clip_all = False

    def close_sub() -> None:
        nonlocal cur
        if cur is None:
            return
        pts = cur["pts"]
        if pts:
            boxes = []
            for o in outer_ctms:
                base = ctm.matmul(o)
                xs: list[float] = []
                ys: list[float] = []
                for x, y in pts:
                    px, py = base.transform_point(x, y)
                    xs.append(px)
                    ys.append(py)
                boxes.append(pdf_to_visual_bbox((min(xs), min(ys), max(xs), max(ys)), cbox, rotation))
            cur["boxes"] = boxes
            cur["clip"] = cur["clip"] or clip_all
            pending.append(cur)
        cur = None

    def flush_paint(op_name: str, args: list[Any]) -> None:
        nonlocal clip_all
        close_sub()
        if pending:
            stats.subpaths += len(pending)
            doomed = 0
            kept_group = 0
            for s in pending:
                if s["clip"]:
                    stats.kept_clip += 1
                    stats.kept += 1
                    kept_group += 1
                    continue
                if s["rect_only"]:
                    # `re` rectangles are backgrounds, rules and table cells, never glyph outlines.
                    stats.kept_rect += 1
                    stats.kept += 1
                    kept_group += 1
                    continue
                if all(_inside_any(vb, targets) for vb in s["boxes"]):
                    for i in s["indices"]:
                        out[i] = None
                    stats.dropped += 1
                    doomed += 1
                else:
                    stats.kept += 1
                    kept_group += 1
            if doomed and kept_group:
                stats.mixed_paths += 1
            pending.clear()
        clip_all = False
        _translate(out, op_name, args)

    for inst in ops:
        op = str(inst.operator)
        args = list(inst.operands)
        if op == "q":
            close_sub()
            stack.append(ctm)
            _translate(out, op, args)
        elif op == "Q":
            close_sub()
            if stack:
                ctm = stack.pop()
            _translate(out, op, args)
        elif op == "cm":
            close_sub()
            if len(args) == 6:
                ctm = Matrix(*(_num(args, i) for i in range(6))).matmul(ctm)
            _translate(out, op, args)
        elif op == "Do":
            close_sub()
            _translate(out, op, args)
        elif op in _CLIP_OPS:
            close_sub()
            # The clip path is the whole current path: every subpath accumulated so far, plus any
            # later subpath before the paint op, becomes clip geometry that must survive.
            for s in pending:
                s["clip"] = True
            clip_all = True
            _translate(out, op, args)
        elif op == "m":
            close_sub()
            cur = {"indices": [_translate(out, op, args)], "pts": [(_num(args, 0), _num(args, 1))],
                   "rect_only": False, "clip": False}
        elif op == "re":
            close_sub()
            cur = {"indices": [_translate(out, op, args)], "pts": [], "rect_only": True,
                   "clip": False}
            x, y, w, h = (_num(args, i) for i in range(4))
            cur["pts"] = [(x, y), (x + w, y), (x, y + h), (x + w, y + h)]
            close_sub()  # `re` is a complete subpath
        elif op in _CONSTRUCT_PATHS:
            if cur is None:
                cur = {"indices": [], "pts": [], "rect_only": False, "clip": False}
            cur["indices"].append(_translate(out, op, args))
            cur["pts"].extend(_points(op, args))
        elif op == "h":
            if cur is not None:
                cur["indices"].append(_translate(out, op, args))
                close_sub()
            else:
                _translate(out, op, args)
        elif op in _PAINT_OPS:
            flush_paint(op, args)
        else:
            # State / colour / alpha / text / marked content: never ends the open path, never removed.
            _translate(out, op, args)

    close_sub()
    return [o for o in out if o is not None], stats


# An outlined *glyph* is at most a couple of em-boxes in each direction (complex CJK / accented
# capitals can be a little over 1 em wide, ligatures and decorations rarely exceed 2 em). A subpath
# larger than this is artwork or a background shape that merely *contains* unlocked text: the page
# number / quote text sits on top of full-page colour panels, and centre-in-block alone erased the
# panels on Impact Report p13 / p25 / p37 / p49. Keep them.
# Widened to 3.5 em after measuring the widest real glyph ink on the Impact Report: most glyphs
# are < 9pt because leading whitespace is part of the curve, the widest legitimate ones ~41pt
# (2.2-2.6 em for 16pt drop caps).
GLYPH_MAX_EM = 3.5


def _is_glyph_sized(vb: tuple[float, float, float, float], fs: float) -> bool:
    return (vb[2] - vb[0]) <= fs * GLYPH_MAX_EM and (vb[3] - vb[1]) <= fs * GLYPH_MAX_EM


def _inside_any(
    vb: tuple[float, float, float, float],
    targets: list[tuple[float, float, float, float, float]],
) -> bool:
    """Centre-in-block test *and* glyph-scale gate.

    The centre must fall inside an unlocked block (padded by its own font size), but a subpath
    that is far larger than a glyph is background/artwork even when its centre happens to lie
    under text — e.g. the full-page colour panels behind the pull quotes on Impact Report p13.
    """
    cx, cy = (vb[0] + vb[2]) * 0.5, (vb[1] + vb[3]) * 0.5
    for x0, y0, x1, y1, fs in targets:
        pad = max(1.0, fs * 0.35)
        if (x0 - pad) <= cx <= (x1 + pad) and (y0 - pad) <= cy <= (y1 + pad):
            return _is_glyph_sized(vb, fs)
    return False


def erase_page_ink(
    pdf: pikepdf.Pdf,
    page: Any,
    page_ir: PageIR,
    resolve_writable: Any,
    use_base_locked: bool = True,
) -> InkEraseStats:
    """Remove outlined glyph ink for unlocked blocks across main stream and every reachable Form.

    `resolve_writable(path)` maps "main/Fm0/Fm1" to a stream this page may mutate. It is only called
    for Form XObjects (never images) **and only after** the rewrite proved it drops something, so a
    clean page costs no copy-on-write clone.
    """
    agg = InkEraseStats()
    targets = _block_targets(page_ir, use_base_locked)
    if not targets:
        return agg
    cbox = (page_ir.crop_box[0], page_ir.crop_box[1], page_ir.crop_box[2], page_ir.crop_box[3])
    rotation = int(page_ir.page_rotation or 0)
    try:
        streams = collect_streams(page)
    except Exception as exc:
        log.warning("outlined-ink stream walk failed for page %s: %s", page_ir.page_index, exc)
        return agg

    for st in streams:
        try:
            new_ops, s = _rewrite_stream(st.ops, st.outers, targets, cbox, rotation)
        except Exception as exc:
            log.warning("outlined-ink rewrite failed (%s, page %s): %s", st.path, page_ir.page_index, exc)
            continue
        if not s.subpaths:
            continue
        if not s.dropped:
            agg.absorb(s)
            agg.streams += 1
            continue
        if not st.is_form:
            page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(new_ops))
            agg.absorb(s)
            agg.streams += 1
            continue
        try:
            writable = resolve_writable(st.path)
        except Exception as exc:
            log.warning("outlined-ink CoW resolve failed (%s, page %s): %s", st.path, page_ir.page_index, exc)
            writable = None
        if not isinstance(writable, pikepdf.Stream):
            log.warning("outlined-ink could not resolve writable Form %s on page %s", st.path, page_ir.page_index)
            continue
        writable.write(pikepdf.unparse_content_stream(new_ops))
        agg.absorb(s)
        agg.streams += 1
    return agg


# --------------------------------------------------------------------------------------
# Pixel gate — per block, per page
# --------------------------------------------------------------------------------------

def _box_px(bbox: list[float] | tuple[float, ...], scale: float, w: int, h: int) -> tuple[int, int, int, int]:
    return (
        max(0, int(round(bbox[0] * scale))),
        max(0, int(round(bbox[1] * scale))),
        min(w, int(round(bbox[2] * scale))),
        min(h, int(round(bbox[3] * scale))),
    )


def _measure_blocks(src_img: Any, cln_img: Any, diff_img: Any, targets: list[Any], scale: float) -> dict[str, Any]:
    from PIL import ImageStat

    w, h = src_img.size
    blocks: list[dict[str, Any]] = []
    tot_area = tot_changed = tot_src_ink = tot_cln_ink = 0
    stalled: list[str] = []
    evaluated = 0
    for bid, x0, y0, x1, y1 in targets:
        box = _box_px((x0, y0, x1, y1), scale, w, h)
        if box[2] - box[0] < 2 or box[3] - box[1] < 2:
            continue
        px = (box[2] - box[0]) * (box[3] - box[1])
        d = diff_img.crop(box)
        s = src_img.crop(box)
        c = cln_img.crop(box)
        changed = int(ImageStat.Stat(d.point(lambda v: 255 if v > _CHANGED_DELTA else 0)).sum[0] / 255)
        ink_src = int(ImageStat.Stat(s.point(lambda v: 255 if v < _INK_DARK else 0)).sum[0] / 255)
        ink_cln = int(ImageStat.Stat(c.point(lambda v: 255 if v < _INK_DARK else 0)).sum[0] / 255)
        cr = changed / px
        measurable = ink_src >= MIN_SOURCE_INK_PIXELS
        stalled_here = bool(measurable and cr < MIN_BLOCK_CHANGED_RATIO)
        if measurable:
            evaluated += 1
            if stalled_here:
                stalled.append(bid)
        blocks.append({
            "block_id": bid,
            "changed_ratio": round(cr, 4),
            "residual_ratio": round(ink_cln / ink_src, 4) if ink_src > 0 else -1.0,
            "source_ink": ink_src,
            "stalled": stalled_here,
        })
        tot_area += px
        tot_changed += changed
        tot_src_ink += ink_src
        tot_cln_ink += ink_cln
    n_text = len(targets)
    return {
        "changed_ratio": round(tot_changed / tot_area, 4) if tot_area else 0.0,
        "residual_ratio": round(tot_cln_ink / tot_src_ink, 4) if tot_src_ink > 64 else -1.0,
        "block_area": float(tot_area),
        "blocks": blocks,
        "blocks_total": n_text,
        "blocks_evaluated": evaluated,
        "stalled_blocks": stalled,
        "stalled_share": round(len(stalled) / evaluated, 4) if evaluated else 0.0,
    }


def _gate_targets(page_ir: PageIR, use_base_locked: bool) -> list[tuple[str, float, float, float, float]]:
    out = []
    for b in page_ir.blocks:
        if b.base_locked if use_base_locked else b.locked:
            continue
        x0, y0, x1, y1 = b.src_bbox
        if x1 > x0 and y1 > y0:
            out.append((b.id, float(x0), float(y0), float(x1), float(y1)))
    return out


def _render_gray(doc: Any, page_index: int, scale: float) -> Any:
    page = doc[page_index]
    try:
        return page.render(scale=scale).to_pil().convert("L")
    finally:
        page.close()


def ink_erase_gate_pages(
    source_pdf: Any,
    clean_pdf: Any,
    pages_ir: list[PageIR],
    scale: float = 2.0,
    use_base_locked: bool = True,
) -> dict[int, Optional[dict[str, Any]]]:
    """Per-block pixel gate for a set of pages; source/clean documents are opened once.

    A page passes only when **no measurable block** stayed visually untouched. A page-wide average
    is not used: a mixed page whose real-font heading was stripped (large changed area) would
    otherwise mask every outlined body block still sitting un-erased. `residual_ratio` is reported
    for information only — white copy over a photo gets *darker* when correctly removed, so a
    dark-ink ratio cannot be a pass/fail criterion on its own.
    """
    from PIL import ImageChops

    from fidelpdf.pdfium_guard import PDFIUM_LOCK

    out: dict[int, Optional[dict[str, Any]]] = {}
    targets_by_page = {p.page_index: _gate_targets(p, use_base_locked) for p in pages_ir}
    if not any(targets_by_page.values()):
        return {p.page_index: None for p in pages_ir}
    import pypdfium2 as pdfium

    with PDFIUM_LOCK:
        src_doc = pdfium.PdfDocument(str(source_pdf))
        try:
            cln_doc = pdfium.PdfDocument(str(clean_pdf))
            try:
                for p in pages_ir:
                    tg = targets_by_page.get(p.page_index) or []
                    if not tg:
                        out[p.page_index] = None
                        continue
                    try:
                        src_img = _render_gray(src_doc, p.page_index, scale)
                        cln_img = _render_gray(cln_doc, p.page_index, scale)
                        if src_img.size != cln_img.size:
                            out[p.page_index] = None
                            continue
                        diff = ImageChops.difference(src_img, cln_img)
                        res = _measure_blocks(
                            src_img, cln_img, diff,
                            [(bid, x0, y0, x1, y1) for bid, x0, y0, x1, y1 in tg], scale,
                        )
                    except Exception as exc:
                        log.warning("outlined-ink pixel gate failed for page %s: %s", p.page_index, exc)
                        out[p.page_index] = None
                        continue
                    out[p.page_index] = res if res["block_area"] > 0 else None
            finally:
                cln_doc.close()
        finally:
            src_doc.close()
    return out


def ink_erase_effect(
    source_pdf: Any,
    clean_pdf: Any,
    page_ir: PageIR,
    scale: float = 2.0,
    use_base_locked: bool = True,
) -> Optional[dict[str, Any]]:
    """Single-page convenience wrapper around `ink_erase_gate_pages`."""
    return ink_erase_gate_pages(source_pdf, clean_pdf, [page_ir], scale=scale, use_base_locked=use_base_locked).get(
        page_ir.page_index
    )
