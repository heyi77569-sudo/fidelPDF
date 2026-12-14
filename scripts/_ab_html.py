"""HTML comparison report & per-page bbox debug overlay helpers for A/B benchmarks."""

from __future__ import annotations

import html
import io
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from fidelpdf.ir.schema import PageIR


def render_debug_overlay(page_png: bytes, page_ir: PageIR, out_png: Path) -> None:
    """Draw table_grids (amber), src_bbox (cyan), and layout_bbox (indigo/red) onto a page PNG."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(io.BytesIO(page_png)) as im:
        canvas = im.convert("RGBA")
        draw = ImageDraw.Draw(canvas, "RGBA")
        sx = canvas.width / max(float(page_ir.width), 1.0)
        sy = canvas.height / max(float(page_ir.height), 1.0)

        def _rect(bbox: list[float]) -> tuple[float, float, float, float]:
            return (bbox[0] * sx, bbox[1] * sy, bbox[2] * sx, bbox[3] * sy)

        for grid in page_ir.table_grids:
            for cell in grid.cells:
                if len(cell.bbox) >= 4:
                    draw.rectangle(_rect(cell.bbox), outline=(245, 158, 11, 200), width=1)
            if len(grid.bbox) >= 4:
                draw.rectangle(_rect(grid.bbox), outline=(245, 158, 11, 240), width=2)

        for blk in page_ir.blocks:
            if len(blk.src_bbox) >= 4:
                draw.rectangle(_rect(blk.src_bbox), outline=(56, 189, 248, 190), width=1)
            if len(blk.layout_bbox) >= 4:
                warn = bool(blk.warnings) or (
                    blk.typeset_result is not None and blk.typeset_result.escape is not None
                )
                color = (239, 68, 68, 220) if warn else (99, 102, 241, 210)
                fill = (239, 68, 68, 24) if warn else (99, 102, 241, 18)
                r = _rect(blk.layout_bbox)
                draw.rectangle(r, outline=color, fill=fill, width=2 if warn else 1)
                fs = f"{blk.typeset_result.fitted_font_size:.1f}" if blk.typeset_result else "-"
                esc = f"[{blk.typeset_result.escape}]" if blk.typeset_result and blk.typeset_result.escape else ""
                tag = f"{blk.id} {fs}pt{esc}"
                draw.text((r[0] + 2, max(0.0, r[1] - 11)), tag, fill=color)

        canvas.convert("RGB").save(out_png, format="PNG")


def _fmt_diff(a_val: float, b_val: float, lower_is_better: bool = True, prec: int = 0) -> str:
    """Format `A -> B` cell with green/red highlight when B changes."""
    fmt = f"{{:.{prec}f}}" if prec > 0 else "{:.0f}"
    a_s, b_s = fmt.format(a_val), fmt.format(b_val)
    diff = b_val - a_val
    eps = 1e-4 if prec > 0 else 0.5
    if abs(diff) <= eps:
        return f'<td class="num">{a_s} → {b_s}</td>'
    improved = (diff < 0) if lower_is_better else (diff > 0)
    cls = "good" if improved else "bad"
    sign = "+" if diff > 0 else ""
    d_s = f"{sign}{fmt.format(diff)}"
    return f'<td class="num {cls}">{a_s} → {b_s} <small>({d_s})</small></td>'


_HTML_CSS = """
:root{--bg:#0b1120;--panel:#111827;--line:rgba(148,163,184,.18);--ink:#e2e8f0;--muted:#94a3b8;--good:#34d399;--bad:#f87171;--accent:#38bdf8}
*{box-sizing:border-box}
body{margin:0;padding:24px;background:var(--bg);color:var(--ink);font:13px/1.55 Inter,"Segoe UI",system-ui,"PingFang SC",sans-serif}
h1,h2,h3{margin:0 0 10px}
.sub{color:var(--muted);margin-bottom:18px;font-size:12px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-bottom:20px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card .k{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.05em}
.card .v{font-size:20px;font-weight:700;margin-top:4px}
.card .v.good{color:var(--good)}.card .v.bad{color:var(--bad)}
.toolbar{display:flex;align-items:center;gap:12px;margin:16px 0}
.btn{background:#1e293b;color:var(--ink);border:1px solid var(--line);border-radius:8px;padding:6px 12px;cursor:pointer;font-size:12px}
.btn.active{border-color:var(--accent);color:var(--accent)}
.tbl-wrap{overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:10px;margin-bottom:24px}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap;text-align:left}
th{background:#0f172a;color:var(--muted);font-weight:600;position:sticky;top:0}
td.num{text-align:right;font-variant-numeric:tabular-nums}
td.good{color:var(--good);background:rgba(52,211,153,.08)}
td.bad{color:var(--bad);background:rgba(248,113,113,.09)}
.badge{padding:2px 7px;border-radius:99px;font-size:11px;font-weight:600}
.badge.ok{background:rgba(52,211,153,.14);color:var(--good)}
.badge.reg{background:rgba(248,113,113,.16);color:var(--bad)}
.badge.imp{background:rgba(56,189,248,.16);color:var(--accent)}
.page-card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px;margin-bottom:16px}
.page-head{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;gap:12px;flex-wrap:wrap}
.grid3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.col{background:#0f172a;border:1px solid var(--line);border-radius:8px;padding:8px}
.col .lbl{font-size:11px;color:var(--muted);margin-bottom:6px;display:flex;justify-content:space-between}
.col img{width:100%;height:auto;display:block;border-radius:4px;cursor:zoom-in;background:#fff}
.hidden{display:none!important}
#modal{position:fixed;inset:0;background:rgba(2,6,23,.88);display:none;place-items:center;z-index:99;padding:24px;cursor:zoom-out}
#modal.open{display:grid}#modal img{max-width:95vw;max-height:92vh;background:#fff;border-radius:6px}
"""


def build_ab_html_report(results: list[dict[str, Any]], meta: dict[str, Any], out_html: Path) -> None:
    """Write a self-contained offline HTML report with metric diffs & side-by-side page views."""
    out_html.parent.mkdir(parents=True, exist_ok=True)
    total_pages = sum(r["a"]["pages_evaluated"] for r in results)
    pass_a = sum(1 for r in results if r["a"]["passed"])
    pass_b = sum(1 for r in results if r["b"]["passed"])
    reg_cnt = sum(1 for r in results if r.get("regressed"))
    imp_cnt = sum(1 for r in results if r.get("improved"))

    rows_html: list[str] = []
    pages_html: list[str] = []
    for r in results:
        a, b = r["a"], r["b"]
        badge = (
            '<span class="badge reg">退化</span>'
            if r.get("regressed")
            else ('<span class="badge imp">改善</span>' if r.get("improved") else '<span class="badge ok">持平</span>')
        )
        rows_html.append(
            "<tr>"
            f"<td>{html.escape(r['rel_path'])}</td>"
            f"<td>{html.escape(r['lang'])}</td>"
            f'<td class="num">{a["pages_evaluated"]}</td>'
            + _fmt_diff(a["total_ghost_chars"], b["total_ghost_chars"])
            + _fmt_diff(a["total_layout_overlaps"], b["total_layout_overlaps"])
            + _fmt_diff(a["total_rendered_collisions"], b["total_rendered_collisions"])
            + _fmt_diff(a["total_width_oob"], b["total_width_oob"])
            + _fmt_diff(a["total_overflow_blocks"], b["total_overflow_blocks"])
            + _fmt_diff(a["total_fallback_blocks"], b["total_fallback_blocks"])
            + _fmt_diff(a["min_font_scale"], b["min_font_scale"], lower_is_better=False, prec=2)
            + f'<td class="num">{a["scale_groups"]} → {b["scale_groups"]}</td>'
            + _fmt_diff(a["group_scale_variance"], b["group_scale_variance"], prec=4)
            + f'<td class="num">{a["escape_compress_blocks"]} → {b["escape_compress_blocks"]}</td>'
            + _fmt_diff(a["size_ratio"], b["size_ratio"], prec=3)
            + f'<td class="num">{r["render_sec_a"]:.2f}s → {r["render_sec_b"]:.2f}s</td>'
            + f"<td>{badge}</td></tr>"
        )
        for p in r.get("page_views", []):
            is_issue = p.get("issue", False) or r.get("regressed", False)
            cls = "page-card issue" if is_issue else "page-card clean"
            src_img = html.escape(p["src_png"])
            a_img = html.escape(p["a_png"])
            b_img = html.escape(p["b_png"])
            pages_html.append(
                f'<div class="{cls}" data-issue="{"1" if is_issue else "0"}">'
                f'<div class="page-head"><strong>{html.escape(r["rel_path"])} · 第 {p["page_index"] + 1} 页</strong>'
                f'<span class="sub" style="margin:0">{html.escape(p.get("note", ""))}</span></div>'
                f'<div class="grid3">'
                f'<div class="col"><div class="lbl"><span>原稿</span></div><img src="{src_img}" onclick="zoom(this.src)" /></div>'
                f'<div class="col"><div class="lbl"><span>Arm A ({html.escape(meta["arm_a_label"])})</span></div><img src="{a_img}" onclick="zoom(this.src)" /></div>'
                f'<div class="col"><div class="lbl"><span>Arm B ({html.escape(meta["arm_b_label"])})</span></div><img src="{b_img}" onclick="zoom(this.src)" /></div>'
                f"</div></div>"
            )

    doc = (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8" />'
        "<title>FidelPDF A/B 对比评测报告</title>"
        f"<style>{_HTML_CSS}</style></head><body>"
        f'<h1>FidelPDF A/B 对比评测报告</h1>'
        f'<div class="sub">Arm A: <code>{html.escape(meta["arm_a_label"])}</code> vs Arm B: <code>{html.escape(meta["arm_b_label"])}</code> · Provider: <code>{html.escape(meta["provider"])}</code> · 生成时间: {html.escape(meta["generated_at"])}</div>'
        '<div class="cards">'
        f'<div class="card"><div class="k">样本数 / 页数</div><div class="v">{len(results)} / {total_pages}</div></div>'
        f'<div class="card"><div class="k">QA 通过 (A → B)</div><div class="v">{pass_a} → {pass_b}</div></div>'
        f'<div class="card"><div class="k">改善文档</div><div class="v good">{imp_cnt}</div></div>'
        f'<div class="card"><div class="k">退化文档</div><div class="v {"bad" if reg_cnt else "good"}">{reg_cnt}</div></div>'
        "</div>"
        '<div class="tbl-wrap"><table><thead><tr>'
        "<th>样本</th><th>语种</th><th>页数</th><th>Ghosts</th><th>BoxOv</th><th>RenCol</th>"
        "<th>WidthOOB</th><th>Overflow</th><th>Fallback</th><th>MinScale</th>"
        "<th>Groups</th><th>GrpVar</th><th>EscComp</th><th>SizeRatio</th><th>Render耗时</th><th>结论</th>"
        f'</tr></thead><tbody>{"".join(rows_html)}</tbody></table></div>'
        '<div class="toolbar"><h2 style="margin:0">逐页视觉对比</h2>'
        '<button class="btn active" id="btnAll" onclick="filterPages(false)">全部页面</button>'
        '<button class="btn" id="btnIss" onclick="filterPages(true)">仅看退化或异常页</button></div>'
        f'{"".join(pages_html)}'
        '<div id="modal" onclick="this.classList.remove(\'open\')"><img id="modalImg" src="" /></div>'
        "<script>"
        "function zoom(s){document.getElementById('modalImg').src=s;document.getElementById('modal').classList.add('open');}"
        "function filterPages(only){document.getElementById('btnAll').classList.toggle('active',!only);"
        "document.getElementById('btnIss').classList.toggle('active',only);"
        "document.querySelectorAll('.page-card').forEach(el=>el.classList.toggle('hidden',only && el.dataset.issue!=='1'));}"
        "</script></body></html>"
    )
    out_html.write_text(doc, encoding="utf-8")
