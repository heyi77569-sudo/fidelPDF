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
from fidelpdf.passes.pass7_typesetter import _fits_box, _wrap_and_measure, expand_display_tokens


def _eligible(block: BlockIR) -> bool:
    if block.locked or block.user_edited or block.custom_font_size:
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
