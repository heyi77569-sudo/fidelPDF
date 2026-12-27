"""Commit phase: apply solved group scales back onto blocks.

Only this module mutates `TypesetResult`; `pass9_writer.py` is untouched because it already
consumes whatever the typesetter produced. Escape blocks keep the size they actually fitted
at (so nothing overflows) and are tagged so the pipeline can compress them and re-solve.
"""

from __future__ import annotations

from typing import Optional

from fidelpdf.config import LayoutConfig
from fidelpdf.errors import WARN_FONT_SCALE_ESCAPE, WARN_OVERFLOW
from fidelpdf.fonts.resolver import resolve_font
from fidelpdf.ir.schema import BlockIR, IRDocument, PageIR, TypesetResult
from fidelpdf.layout.groups import infer_groups
from fidelpdf.layout.measure import feasible_curve
from fidelpdf.layout.solve import build_plans
from fidelpdf.layout.types import ScaleReport, block_text
from fidelpdf.passes.pass7_typesetter import (
    _fits_box,
    _fits_height,
    _wrap_and_measure,
    expand_display_tokens,
)

# 硬地板：可读性下限（floor_ratio / floor_pt）挡不住时的绝对下限。宁可字号略小，也不能让
# 文字互相压字；击穿可读性下限会记 WARN_FONT_SCALE_ESCAPE 留痕。
_HARD_FLOOR_RATIO = 0.5


def _eligible(block: BlockIR) -> bool:
    if block.locked or getattr(block, "erased", False) or block.user_edited or block.custom_font_size:
        return False
    if block.block_type == "display_math":
        return False
    if block.writing_mode != "horizontal" or abs(block.rotation) > 1e-3:
        return False
    return bool(block_text(block).strip())


def _boxes(pages: list[PageIR]) -> dict[str, tuple[float, float, float]]:
    """Measurement box per block: the pre-fit intent, widened to a table cell's row height.

    Table cells may legally consume the whole row height (Pass 7's `clearance_h`), but their
    source bbox only covers one text line. Measuring against that tight box under-counts
    `m_b` and invents fake escapes, so the row box wins when it is taller.
    """
    out: dict[str, tuple[float, float, float]] = {}
    cell_blocks: dict[str, int] = {}
    for page in pages:
        for block in page.blocks:
            if block.table_cell_ref:
                cell_blocks[block.table_cell_ref] = cell_blocks.get(block.table_cell_ref, 0) + 1
    for page in pages:
        cell_h: dict[str, float] = {}
        for grid in page.table_grids:
            for cell in grid.cells:
                cell_h[cell.cell_id] = max(float(cell.bbox[3]) - float(cell.bbox[1]), 4.0)
        for block in page.blocks:
            if not _eligible(block):
                continue
            x0, y0, x1, y1 = (float(v) for v in (block.intent_bbox or block.layout_bbox)[:4])
            box_h = max(y1 - y0, 4.0)
            # Only a *single* block may spend the whole row height. A merged cell holding
            # several paragraphs would otherwise let every paragraph claim the full height and
            # overlap its neighbours.
            ref = block.table_cell_ref
            if ref and cell_blocks.get(ref, 0) == 1 and ref in cell_h:
                box_h = max(box_h, cell_h[ref] - 1.0)
            # 单行窄框：源码里的一行 bbox 是**字形框**（cap height），不是 em 框。Pass 7 的
            # fitter 因此会把 `box_h < fs*1.18` 的框抬到 `fs*1.25` 再判断（见 pass7 的
            # `box_h_raw < orig_fs * 1.18` 分支）。这里必须用同一套基准，否则 9pt 单行放进
            # 6.5pt 的字形框会被判成溢出，曲线给出的 `max_scale` 也随之失真。
            base_fs = max(float(block.style.font_size), 4.0)
            if ref is None and box_h < base_fs * 1.18:
                box_h = max(box_h, base_fs * 1.25)
            out[block.id] = (
                max(x1 - x0, 10.0),
                box_h,
                max(float(block.style.line_height), 1.05),
            )
    return out


def _curves(pages: list[PageIR], cfg: LayoutConfig, boxes: dict[str, tuple[float, float, float]]):
    curves = {}
    for page in pages:
        for block in page.blocks:
            box = boxes.get(block.id)
            if box is None:
                continue
            box_w, box_h, _lh = box
            allow_break = box_h >= max(float(block.style.font_size), 4.0) * 1.9
            curves[block.id] = feasible_curve(
                block, box_w, box_h, cfg.floor_ratio, cfg.floor_pt, allow_word_break=allow_break
            )
    return curves


def _rewrap(block: BlockIR, scale: float, cfg: LayoutConfig, box_w: float, box_h: float) -> TypesetResult:
    """Commit at `scale` inside the **same** box the curve was measured in."""
    text = block_text(block)
    plain = "".join(v for k, v in expand_display_tokens(block, text) if k == "text")
    spec = resolve_font(block.style.font_family, block.style.is_bold, block.style.is_italic, plain or text)
    fs = max(float(block.style.font_size) * scale, 4.0)
    lh = max(float(block.style.line_height), 1.05)
    allow_break = box_h >= max(float(block.style.font_size), 4.0) * 1.9
    lines, tok_lines, max_lw = _wrap_and_measure(
        block, spec, text, fs, 0.0, box_w, allow_word_break=allow_break
    )
    warn = None if _fits_box(len(lines), max_lw, fs, lh, box_w, box_h) else WARN_OVERFLOW
    return TypesetResult(
        fitted_font_size=round(fs, 3),
        fitted_line_height=round(lh, 3),
        letter_spacing=0.0,
        lines=lines,
        line_tokens=tok_lines,
        warning=warn,
    )


def _apply_page(page: PageIR, gm, plans, curves, boxes, cfg: LayoutConfig) -> tuple[int, int]:
    normalized = 0
    escapes = 0
    for block in page.blocks:
        gid = gm.assignment.get(block.id)
        if gid is None:
            continue
        plan = plans.get(gid)
        curve = curves.get(block.id)
        box = boxes.get(block.id)
        if plan is None or curve is None or box is None:
            continue
        tr = block.typeset_result
        if tr is None:
            # A block the legacy fitter never touched is not ours to normalize.
            continue
        tr.group_id = gid
        tr.group_scale = plan.scale
        if gid.startswith("pass:"):
            tr.target_scale = 1.0
            continue
        escape = plan.escapes.get(block.id)
        if escape is not None:
            tr.target_scale = round(curve.max_scale, 4)
            tr.escape = escape
            if WARN_FONT_SCALE_ESCAPE not in block.warnings:
                block.warnings.append(WARN_FONT_SCALE_ESCAPE)
            escapes += 1
            continue
        target = round(min(plan.scale, curve.max_scale), 4)
        tr.target_scale = target
        tr.escape = None
        if WARN_FONT_SCALE_ESCAPE in block.warnings:
            block.warnings = [w for w in block.warnings if w != WARN_FONT_SCALE_ESCAPE]
        current = tr.fitted_font_size / max(float(block.style.font_size), 1e-6)
        if abs(current - target) <= 1e-3:
            continue
        # 单行「行内标签」框（如 `Received: 2026-03-23` 这类同排元数据）：框高不足两行，Pass 7 的
        # fitter 是靠向左右邻块借白（`is_inline_row_label` / borrow 分支）才放下的。重新换行
        # 只会把它拆成多行并压到邻居上，所以这类块保持 fitter 的提交结果不动。
        if _is_inline_label(block, box[1] if box else 0.0):
            continue
        box_w, box_h, _lh = box
        new_tr = _rewrap(block, target, cfg, box_w, box_h)
        new_tr.group_id = gid
        new_tr.target_scale = target
        new_tr.group_scale = plan.scale
        block.typeset_result = new_tr
        if new_tr.warning == WARN_OVERFLOW and WARN_OVERFLOW not in block.warnings:
            block.warnings.append(WARN_OVERFLOW)
        normalized += 1
    return normalized, escapes


def _drawn_height(n_lines: int, fs: float, lh: float) -> float:
    """Vertical extent Pass 9 actually paints for `n_lines` at `fs`.

    One line spans `ascent + descent` (Pass 9 anchors on the real hhea ascent and lets the
    descent hang below the baseline), so the painted height is
    `fs*(ascent+descent) + (n-1)*fs*lh`; with the 0.85/0.20 metrics Pass 9 uses that is
    `1.05*fs + (n-1)*fs*lh`. Line count and size are discrete, so this is the only honest
    "does it fit" measure -- a percentage tolerance on the box silently grows with the box.
    """
    if n_lines <= 0:
        return 0.0
    return 1.05 * fs + (n_lines - 1) * fs * lh


def _is_inline_label(block: BlockIR, box_h: float) -> bool:
    """True for a single-line block whose box is shorter than two lines of its own text.

    Pass 7 only fits these by borrowing horizontal whitespace from neighbouring blocks; a
    re-wrap (which has no borrow channel) necessarily overflows into them.
    """
    tr = block.typeset_result
    if tr is None or len(tr.lines) > 1:
        return False
    # 只用于**非表格**的行内标签：表格单元格的高度是行高，由表格行高共享约束，
    # 放不下就是表格本身需要扩行高（见 docs/TYPE_SCALE_SOLVER.md §4），
    # 不能被这个豁免掩盖成"已放下"。
    if block.table_cell_ref is not None:
        return False
    return box_h < max(float(block.style.font_size), 4.0) * 1.9


def _clamp_same_cell_stacking(page: PageIR) -> int:
    """Stop sibling blocks inside one merged table cell from stacking on each other.

    `_resolve_block_overlaps` deliberately leaves same-cell pairs alone: clamping them by x
    would cut a merged cell's word in half (`检|验`). But a merged cell can hold several line
    groups, and each group's bbox is grown downward by clearance, so the groups end up drawn
    on top of each other -- observed on `organoids_..._scientometrics_en.pdf` pages 23-30
    (6-7 overlapping pairs per page, 177 collisions).

    Within a cell the fix is vertical, not horizontal: clamp each group's bottom to the next
    group's top. Must run **after** Pass 7 (it is Pass 7's clearance that grows the boxes),
    and before `_enforce_fit`, which then re-wraps to whatever actually fits.
    """
    by_cell: dict[str, list[BlockIR]] = {}
    for blk in page.blocks:
        ref = blk.table_cell_ref
        if ref and not blk.locked and not getattr(blk, "erased", False) and blk.typeset_result is not None:
            by_cell.setdefault(ref, []).append(blk)
    clamped = 0
    for group in by_cell.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda b: (float(b.layout_bbox[1]), float(b.layout_bbox[0])))
        for cur, nxt in zip(group, group[1:]):
            # 两个块的**起点**几乎同高 = 它们本来就画在同一行（合并单元格的左右两半，
            # 或同一行的不同片段）。压它们的下边界只会把文字压扁，交给上层逐个处理。
            if abs(float(cur.layout_bbox[1]) - float(nxt.layout_bbox[1])) <= 1.5:
                continue
            top, bottom = float(cur.layout_bbox[1]), float(cur.layout_bbox[3])
            nxt_top = float(nxt.layout_bbox[1])
            if bottom <= nxt_top - 0.5:
                continue
            floor_h = max(float(cur.style.font_size), 4.0) * 0.9
            new_bottom = max(top + floor_h, nxt_top - 1.0)
            if new_bottom >= bottom:
                continue
            cur.layout_bbox[3] = round(new_bottom, 2)
            clamped += 1
    return clamped


def _enforce_fit(
    page: PageIR, cfg: LayoutConfig, boxes: Optional[dict[str, tuple[float, float, float]]] = None
) -> tuple[int, int]:
    """Safety net: never commit a typeset result that cannot fit its rendered box.

    `feasible_curve` measures against the *intent* box, but Pass 7 legitimately grows
    `layout_bbox` (borrowed gutter width, clearance-driven downward growth). A block whose
    curve says "scale 1.0 is feasible" can therefore still be committed with more lines than
    its rendered box holds -- the text then spills into the next block and every downstream
    page shows rendered-glyph collisions (observed: 13k -> 19k collisions corpus-wide,
    overflow 1.5k -> 3.5k, 27/28 documents).

    Rather than trusting the curve, verify the *committed* result against the *rendered* box
    and binary-search a scale that actually fits. Only the global engine runs this, so the
    legacy arm stays byte-identical.
    """
    shrunk = 0
    still_overflow = 0
    cleared = [0]
    for block in page.blocks:
        if not _eligible(block):
            continue
        tr = block.typeset_result
        if tr is None or not tr.lines:
            continue
        # 逃逸块（escape=compress/overflow）由 Tier-4 压缩阶段接管：重排会把逃逸标记
        # 抹掉，让「先压缩再求解」的契约失效。所以这里只做**复核**——放得下就撤掉
        # 溢出告警（fitter 的启发式常误报），确实放不下则原样留给压缩阶段。
        escaped = tr.escape is not None
        # 必须用 **layout_bbox**（真正画进去的盒子）而不是 _boxes() 的 intent 盒：
        # 表格单元格的 intent 高度是整行高（14pt），而实际渲染盒只有一行（9pt），
        # 用 intent 判断会把「两行塞进一行高的格子」判成放得下。
        x0, y0, x1, y1 = (float(v) for v in block.layout_bbox[:4])
        box_w = max(x1 - x0, 10.0)
        box_h = max(y1 - y0, 4.0)
        # 单行「行内标签」框的高度只是字形框（cap height），不是 em 框 —— 与 fitter 的
        # `box_h_raw < orig_fs * 1.18` 分支同源，不能按 em 高度判溢出。
        if _is_inline_label(block, box_h):
            continue
        # 用**真实绘制高度**判断，而不是 fitter 的 5% 相对容差。
        # Pass 9 一行实际占 fs*(ascent+descent) = 1.05*fs，最后一行还要算 descent：
        #   drawn = fs*1.05 + (n-1)*fs*lh
        # 而 `_fits_height` 用 `fs + (n-1)*fs*lh <= box_h*1.05`，容差随盒高线性放大
        # （337pt 的盒子放出 16.9pt），多行段落的下半部分就会压到下一个块上
        # （实测 oxazine 第 6 页 p5_b5 越界 17.2pt，压住 p5_b6 的首行）。
        if _drawn_height(len(tr.lines), tr.fitted_font_size, tr.fitted_line_height) <= box_h + 0.75:
            # 本函数已用**真实绘制高度**复核过，比 fitter 的启发式更准；复核通过就撤掉
            # fitter 留下的溢出告警，否则 QA 会把「已经放下」的块继续计入溢出
            # （实测 jike 检验报告第 3 页 63/315 个 11pt 单元格被误计）。
            # QA 同时读 `block.warnings` 和 `typeset_result.warning`，两处都要撤。
            dirty = False
            if WARN_OVERFLOW in block.warnings:
                block.warnings = [w for w in block.warnings if w != WARN_OVERFLOW]
                dirty = True
            if tr.warning == WARN_OVERFLOW:
                tr.warning = None
                dirty = True
            if dirty:
                cleared[0] += 1
            continue
        if escaped:
            # 确实放不下且已被判为逃逸：交给压缩阶段，这里不重排。
            still_overflow += 1
            continue
        base = max(float(block.style.font_size), 1e-6)
        current = tr.fitted_font_size / base

        def _search(lo: float, hi: float) -> Optional[TypesetResult]:
            best: Optional[TypesetResult] = None
            for _ in range(14):
                if hi - lo <= 5e-4:
                    break
                mid = (lo + hi) * 0.5
                cand = _rewrap(block, mid, cfg, box_w, box_h)
                if _drawn_height(
                    len(cand.lines), cand.fitted_font_size, cand.fitted_line_height
                ) > box_h + 0.75:
                    hi = mid
                else:
                    best = cand
                    lo = mid
            return best

        # 一阶：在可读性下限之上找。二阶：下限挡不住时（长 URL / 化学名 / 30pt 表格单元格）
        # 继续向下探到硬地板 —— 因为「文字互相压字」比「字号偏小」严重得多，此时可读性下限
        # 让位于可排下（与 TYPE_SCALE_SOLVER §2.4 的「缩到可读下限以下」高代价项一致）。
        preferred_floor = max(min(cfg.floor_ratio, current), _HARD_FLOOR_RATIO)
        best = _search(preferred_floor, current)
        if best is None and preferred_floor > _HARD_FLOOR_RATIO:
            best = _search(_HARD_FLOOR_RATIO, preferred_floor)
        if best is None:
            if WARN_OVERFLOW not in block.warnings:
                block.warnings.append(WARN_OVERFLOW)
            still_overflow += 1
            continue
        best.group_id = tr.group_id
        best.group_scale = tr.group_scale
        best.target_scale = round(best.fitted_font_size / base, 4)
        block.typeset_result = best
        if WARN_OVERFLOW in block.warnings:
            block.warnings = [w for w in block.warnings if w != WARN_OVERFLOW]
        if (
            best.fitted_font_size < float(cfg.floor_pt) - 1e-6
            and WARN_FONT_SCALE_ESCAPE not in block.warnings
        ):
            # 击穿绝对可读性下限（floor_pt）属于逃逸，必须留痕，否则「整本统一字号」的承诺
            # 会静默失真；调用方据此走压缩/重排，而不是悄悄交付小字。
            block.warnings.append(WARN_FONT_SCALE_ESCAPE)
        shrunk += 1
    return shrunk, still_overflow


def _run(pages: list[PageIR], cfg: LayoutConfig, scope: str) -> ScaleReport:
    gm = infer_groups(pages, cfg)
    boxes = _boxes(pages)
    curves = _curves(pages, cfg, boxes)
    blocks_by_id: dict[str, BlockIR] = {b.id: b for page in pages for b in page.blocks}
    plans = build_plans(gm, curves, blocks_by_id, cfg)
    normalized = 0
    escapes = 0
    for page in pages:
        n, e = _apply_page(page, gm, plans, curves, boxes, cfg)
        normalized += n
        escapes += e
    # 曲线按 intent 盒测量，而 Pass 7 会合法地把 layout_bbox 撑大；提交前必须用真实渲染盒
    # 再校验一次，否则会提交放不下的行数（表现为整页文字互相压字）。
    for page in pages:
        _clamp_same_cell_stacking(page)
        _enforce_fit(page, cfg, boxes)
    groups = sorted((p for p in plans.values() if p.rank >= 0), key=lambda p: (p.rank, p.role))
    passthrough = [p for p in plans.values() if p.rank < 0]
    return ScaleReport(
        scope=scope,
        groups=groups + passthrough,
        normalized_blocks=normalized,
        escape_blocks=escapes,
    )


def normalize_document(ir: IRDocument, cfg: Optional[LayoutConfig] = None) -> ScaleReport:
    """Document-scope normalization: every page of the book shares one scale per group."""
    return _run(ir.pages, cfg or LayoutConfig.from_env(), scope="doc")


def normalize_page(page: PageIR, cfg: Optional[LayoutConfig] = None) -> ScaleReport:
    """Page-scope normalization: consistent within a page (used by the live preview)."""
    return _run([page], cfg or LayoutConfig.from_env(), scope="page")
