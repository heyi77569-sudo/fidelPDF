"""单份 PDF 排版缺陷定位：逐页/逐块列出碰撞、溢出、越界、重影的来源。

用途：A/B 报告只给出「哪份文档、哪一页」，本脚本进一步回答「哪个 block、为什么」。

用法：
    .venv/bin/python scripts/diagnose_pdf.py corpus/xx.pdf [--pages 1-5] [--lang zh] [--top 20]

输出：
  * 页级汇总（碰撞 / 溢出 / 越界 / 重影）
  * 块级明细（字号、行数、盒尺寸、是否溢出、逃逸标记、告警）
  * 框级重叠对（block 之间 layout_bbox 相交 = 必然压字）
  * 字符级重叠对（渲染后真实字形相交，含坐标）
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Optional

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from rich.console import Console  # noqa: E402
from rich.table import Table  # noqa: E402

from fidelpdf.ir.workspace import JobWorkspace  # noqa: E402
from fidelpdf.layout.measure import clear_curve_cache  # noqa: E402
from fidelpdf.passes.pass7_typesetter import _fits_height  # noqa: E402
from fidelpdf.pipeline import FidelPDFEngine, build_provider  # noqa: E402
from fidelpdf.qa_gate import _extract_charboxes, evaluate_rendered_pdf  # noqa: E402


def _char_pairs(chars: list[tuple[float, float, float, float, str, int]], top: int) -> list[tuple[str, str, float, float]]:
    cs = [(x0, y0, x1, y1, ch) for x0, y0, x1, y1, ch, _ in chars if (x1 - x0) >= 1.5 and (y1 - y0) >= 2.0]
    cs.sort(key=lambda t: t[1])
    out: list[tuple[str, str, float, float]] = []
    n = len(cs)
    for i in range(n):
        ax0, ay0, ax1, ay1, ac = cs[i]
        for j in range(i + 1, n):
            bx0, by0, bx1, by1, bc = cs[j]
            if by0 >= ay1:
                break
            ow = min(ax1, bx1) - max(ax0, bx0)
            oh = min(ay1, by1) - max(ay0, by0)
            if ow >= 1.5 and oh >= 2.0:
                out.append((ac, bc, round(ax0, 1), round(ay0, 1)))
                if len(out) >= top:
                    return out
    return out


def _box_pairs(blocks: list[Any], top: int) -> list[tuple[str, str, float, float]]:
    out: list[tuple[str, str, float, float]] = []
    live = [b for b in blocks if not b.locked and b.typeset_result is not None]
    for i in range(len(live)):
        for j in range(i + 1, len(live)):
            a, b = live[i].layout_bbox, live[j].layout_bbox
            ow = min(a[2], b[2]) - max(a[0], b[0])
            oh = min(a[3], b[3]) - max(a[1], b[1])
            if ow > 2.0 and oh > 2.0:
                out.append((live[i].id, live[j].id, round(ow, 1), round(oh, 1)))
                if len(out) >= top:
                    return out
    return out


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="单份 PDF 排版缺陷定位")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--pages", default=None, help="如 1-5 或 3,7；默认整本")
    ap.add_argument("--lang", default="zh")
    ap.add_argument("--provider", choices=("mock", "openai"), default="mock")
    ap.add_argument("--engine", default="global", choices=("legacy", "global"))
    ap.add_argument("--sync", default="doc", choices=("off", "page", "doc"))
    ap.add_argument("--top", type=int, default=12)
    ap.add_argument("--keep", type=Path, default=None, help="保留 workspace 到指定目录")
    args = ap.parse_args(argv)

    os.environ["FIDELPDF_LAYOUT_ENGINE"] = args.engine
    os.environ["FIDELPDF_FONT_SCALE_SYNC"] = args.sync
    clear_curve_cache()

    console = Console()
    with tempfile.TemporaryDirectory() as td:
        ws = (args.keep / "ws") if args.keep else Path(td) / "ws"
        engine = FidelPDFEngine()
        engine.parse(args.pdf, ws, src_lang="auto", preset="general", pages_spec=args.pages)
        prov = build_provider(provider_name=args.provider, target_lang=args.lang)
        engine.translate_lang(ws, args.lang, prov)
        out_pdf = (args.keep / "out.pdf") if args.keep else Path(td) / "out.pdf"
        engine.render(ws, args.lang, out_pdf, mode="mono")

        job_ws = JobWorkspace(ws)
        ir = job_ws.load_lang_ir(args.lang)
        rep = evaluate_rendered_pdf(args.pdf, job_ws.active_clean_base_path(ir), out_pdf, ir)
        crop_rot = {p.page_index: (tuple(p.crop_box), p.page_rotation) for p in ir.pages}
        chars = _extract_charboxes(out_pdf, crop_rot)

        console.print(
            f"[bold]{args.pdf.name}[/bold]  engine={args.engine}/{args.sync}  lang={args.lang}  "
            f"pages={rep.pages_evaluated}  col={rep.total_rendered_collisions}  "
            f"ov={rep.total_overflow_blocks}  oob={rep.total_width_oob}  ghost={rep.total_ghost_chars}"
        )

        bad = [m for m in rep.pages if m.rendered_glyph_collisions or m.overflow_blocks or m.width_oob_blocks]
        tbl = Table(title="缺陷页汇总")
        for col in ("页", "通道", "碰撞", "溢出", "越界", "块", "最小字号"):
            tbl.add_column(col, justify="right" if col not in ("通道",) else "left")
        for m in bad[:40]:
            tbl.add_row(
                str(m.page_index + 1),
                m.route_channel,
                str(m.rendered_glyph_collisions),
                str(m.overflow_blocks),
                str(m.width_oob_blocks),
                str(m.blocks_total),
                f"{m.min_font_scale:.2f}",
            )
        console.print(tbl)
        console.print(f"缺陷页 {len(bad)} / {rep.pages_evaluated}")

        # 逐页块级明细（只看缺陷页）
        for m in bad[:8]:
            pg = next(p for p in ir.pages if p.page_index == m.page_index)
            console.print(f"\n[bold cyan]── 第 {m.page_index + 1} 页 ──[/bold cyan]")
            rows = []
            for b in pg.blocks:
                tr = b.typeset_result
                if tr is None:
                    continue
                x0, y0, x1, y1 = b.layout_bbox
                h = y1 - y0
                fits = _fits_height(len(tr.lines), tr.fitted_font_size, tr.fitted_line_height, h)
                rows.append((b, tr, h, fits))
            rows.sort(key=lambda r: (not r[3], -r[1].fitted_font_size))
            btbl = Table(show_header=True, header_style="bold")
            for col in ("block", "类型", "字号", "行", "盒", "放下", "逃逸", "告警", "文本"):
                btbl.add_column(col)
            for b, tr, h, fits in rows[: args.top]:
                btbl.add_row(
                    b.id,
                    b.block_type,
                    f"{tr.fitted_font_size:.2f}",
                    str(len(tr.lines)),
                    f"{b.layout_bbox[2] - b.layout_bbox[0]:.0f}x{h:.0f}",
                    "[green]Y[/green]" if fits else "[red]N[/red]",
                    tr.escape or "-",
                    ",".join(w.replace("WARN_", "") for w in (b.warnings or [])) or "-",
                    (b.dst_text or "")[:26].replace("\n", " "),
                )
            console.print(btbl)

            bp = _box_pairs(pg.blocks, 8)
            if bp:
                console.print(f"  框重叠: {bp}")
            cp = _char_pairs(chars.get(m.page_index, []), args.top)
            if cp:
                console.print(f"  字形重叠: {cp[:8]}")

        # 全局统计
        esc = Counter()
        for p in ir.pages:
            for b in p.blocks:
                tr = b.typeset_result
                if tr is not None and tr.escape:
                    esc[tr.escape] += 1
                for w in b.warnings or []:
                    esc[w] += 1
        console.print(f"\n告警/逃逸统计: {dict(esc)}")
        if args.keep:
            console.print(f"workspace: {ws}  产物: {out_pdf}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
