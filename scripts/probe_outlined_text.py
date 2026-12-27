"""Detect + erase artwork-encoded (vector-outlined) text that Pass 5's TJ surgery cannot remove.

Diagnosis behind this probe: docs/GHOST_ROOT_CAUSE_OUTLINED_TEXT.md

Usage:
    python scripts/probe_outlined_text.py <source_ref.pdf> <out.pdf> <base_ir.json> <page_index>
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pikepdf

from fidelpdf.geometry import Matrix, pdf_to_visual_bbox
from fidelpdf.ir.schema import IRDocument

CONSTRUCT = {"m", "l", "c", "v", "y", "re"}
CLOSED = {"h"}
PAINT = {"f", "F", "f*", "b", "B", "b*", "B*", "S", "s", "n"}
SHOW_TEXT = {"TJ", "Tj", "'", '"'}


def _num(args: list, i: int) -> float:
    try:
        return float(args[i])
    except Exception:
        return 0.0


def _points(op: str, args: list) -> list[tuple[float, float]]:
    if op == "re":
        x, y, w, h = (_num(args, i) for i in range(4))
        return [(x, y), (x + w, y + h)]
    if op in ("m", "l"):
        return [(_num(args, 0), _num(args, 1))]
    if op == "c":
        return [(_num(args, i), _num(args, i + 1)) for i in (0, 2, 4)]
    return [(_num(args, 0), _num(args, 1)), (_num(args, 2), _num(args, 3))]


def hollow_type3(page: pikepdf.Page) -> list[str]:
    """Type3 fonts whose CharProcs carry metrics only: their text layer paints nothing."""
    paint = {b"f", b"F", b"f*", b"S", b"s", b"B", b"B*", b"b", b"b*", b"Do", b"sh"}
    res = page.get("/Resources")
    fonts = res.get("/Font") if isinstance(res, pikepdf.Dictionary) else None
    out: list[str] = []
    if not isinstance(fonts, pikepdf.Dictionary):
        return out
    for name, fobj in fonts.items():
        d = fobj if isinstance(fobj, pikepdf.Dictionary) else fobj.get_object()
        if str(d.get("/Subtype", "")) != "/Type3":
            continue
        cprocs = d.get("/CharProcs")
        if not isinstance(cprocs, pikepdf.Dictionary) or len(cprocs) < 3:
            continue
        painted = any(
            set(s.read_bytes().split()) & paint
            for s in list(cprocs.values())[:8]
            if isinstance(s, pikepdf.Stream)
        )
        if not painted:
            out.append(str(name))
    return out


def erase_outlined_ink(
    pdf_path: str,
    out_path: str,
    ir_path: str,
    page_index: int,
    pad: float = 1.0,
    drop_text: bool = True,
) -> dict[str, int]:
    """Delete glyph subpaths whose centre falls inside an unlocked block; keep photos/rules/locked text."""
    ir = IRDocument.model_validate_json(Path(ir_path).read_text(encoding="utf-8"))
    pir = next(p for p in ir.pages if p.page_index == page_index)
    cbox, rot = tuple(pir.crop_box), int(pir.page_rotation or 0)
    boxes = [b.src_bbox for b in pir.blocks if not b.locked]

    pdf = pikepdf.open(pdf_path)
    page = pdf.pages[page_index]
    ops = list(pikepdf.parse_content_stream(page))
    text_ops = sum(1 for _, o in ops if str(o) in SHOW_TEXT)

    ctm, stack = Matrix.identity(), []
    subs: list[tuple[tuple[float, float, float, float], list[tuple[str, list]]]] = []
    cur_ops: list[tuple[str, list]] = []
    cur_pts: list[tuple[float, float]] = []
    out: list[tuple[list, pikepdf.Operator]] = []
    stats = {"kept": 0, "dropped": 0, "mixed_paths": 0}

    def close_sub() -> None:
        nonlocal cur_ops, cur_pts
        if not cur_pts:
            cur_ops = []
            return
        pts = [ctm.transform_point(x, y) for x, y in cur_pts]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        subs.append((pdf_to_visual_bbox((min(xs), min(ys), max(xs), max(ys)), cbox, rot), list(cur_ops)))
        cur_ops, cur_pts = [], []

    def in_block(vb: tuple[float, float, float, float]) -> bool:
        cx, cy = (vb[0] + vb[2]) / 2, (vb[1] + vb[3]) / 2
        return any((b[0] - pad) <= cx <= (b[2] + pad) and (b[1] - pad) <= cy <= (b[3] + pad) for b in boxes)

    def emit(olist: list[tuple[str, list]]) -> None:
        for o2, a2 in olist:
            out.append((list(a2), pikepdf.Operator(o2)))

    def flush_paint(op: str, args: list) -> None:
        if not subs:
            out.append((list(args), pikepdf.Operator(op)))
            return
        keep = [not in_block(vb) for vb, _ in subs]
        if all(keep):
            for _, olist in subs:
                emit(olist)
            out.append((list(args), pikepdf.Operator(op)))
            stats["kept"] += len(subs)
        elif not any(keep):
            out.append(([], pikepdf.Operator("n")))
            stats["dropped"] += len(subs)
        else:
            stats["mixed_paths"] += 1
            for k, (_, olist) in zip(keep, subs):
                if k:
                    emit(olist)
                    stats["kept"] += 1
                else:
                    stats["dropped"] += 1
            out.append((list(args), pikepdf.Operator(op)))
        subs.clear()

    for operands, operator in ops:
        op, args = str(operator), list(operands)
        if op == "q":
            stack.append(ctm)
        elif op == "Q":
            ctm = stack.pop() if stack else Matrix.identity()
        elif op == "cm":
            ctm = ctm.matmul(Matrix(*(_num(args, i) for i in range(6))))
        elif op in CONSTRUCT:
            if not cur_pts:
                cur_ops = []
            cur_pts.extend(_points(op, args))
            cur_ops.append((op, args))
            continue
        elif op in CLOSED:
            cur_ops.append((op, args))
            close_sub()
            continue
        if op in PAINT:
            close_sub()
            flush_paint(op, args)
            continue
        if cur_pts:  # non-path op interrupts a path group: preserve it verbatim
            close_sub()
            for _, olist in subs:
                emit(olist)
            subs.clear()
        if not (drop_text and op in SHOW_TEXT):
            out.append((args, operator))

    page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(out))
    pdf.save(out_path)
    stats["text_ops_dropped"] = text_ops if drop_text else 0
    stats["subpaths_total"] = stats["kept"] + stats["dropped"]
    return stats


def main(argv: list[str]) -> int:
    if len(argv) != 5:
        print(__doc__)
        return 2
    src, out, ir, idx = argv[1], argv[2], argv[3], int(argv[4])
    with pikepdf.open(src) as probe:
        hollow = hollow_type3(probe.pages[idx])
        n = sum(1 for _, o in pikepdf.parse_content_stream(probe.pages[idx]) if str(o) in SHOW_TEXT)
    print(f"page {idx + 1}: hollow Type3 fonts = {hollow or '[]'}, text-showing ops = {n}")
    st = erase_outlined_ink(src, out, ir, idx)
    ratio = st["subpaths_total"]
    print(f"subpaths total={ratio} kept={st['kept']} dropped={st['dropped']} "
          f"mixed_compound_paths={st['mixed_paths']} text_ops_dropped={st['text_ops_dropped']}")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
