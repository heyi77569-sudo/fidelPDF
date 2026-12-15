"""HTML comparison report & per-page bbox debug overlay helpers for A/B benchmarks.

Report design goals (排查优先):
  * 顶部：汇总卡片 + 失败样本（不静默）+ 类别聚合（01~05 目录维度）。
  * 主表：文档级指标 A→B 差值，并标注该文档走过的通道（native_vector / ocr_inpainted / ...）。
  * 逐页：原稿 / Arm A / Arm B 三联图 + 该页指标 + 可折叠的 block 级 src→dst 明细。
  * 未纳入评测的页单独灰条显示，绝不伪装成“干净页”。
  * 纯离线、相对路径，整目录拷走即可打开（图片按 --images 策略导出）。
"""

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
            """Scale a PDF bbox into image space, normalising inverted axes.

            Pass 7/9 legitimately produce boxes whose y1 < y0 (flipped or degenerate after
            auto-fit). Pillow rejects those with "y1 must be greater than or equal to y0",
            which used to abort the whole debug bundle -- so normalise here.
            """
            x0, y0, x1, y1 = (bbox[0] * sx, bbox[1] * sy, bbox[2] * sx, bbox[3] * sy)
            return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

        def _drawable(rect: tuple[float, float, float, float]) -> bool:
            return (rect[2] - rect[0]) >= 0.0 and (rect[3] - rect[1]) >= 0.0

        for grid in page_ir.table_grids:
            for cell in grid.cells:
                if len(cell.bbox) >= 4:
                    r = _rect(cell.bbox)
                    if _drawable(r):
                        draw.rectangle(r, outline=(245, 158, 11, 200), width=1)
            if len(grid.bbox) >= 4:
                r = _rect(grid.bbox)
                if _drawable(r):
                    draw.rectangle(r, outline=(245, 158, 11, 240), width=2)

        for blk in page_ir.blocks:
            if len(blk.src_bbox) >= 4:
                r_src = _rect(blk.src_bbox)
                if _drawable(r_src):
                    draw.rectangle(r_src, outline=(56, 189, 248, 190), width=1)
            if len(blk.layout_bbox) >= 4:
                warn = bool(blk.warnings) or (
                    blk.typeset_result is not None and blk.typeset_result.escape is not None
                )
                color = (239, 68, 68, 220) if warn else (99, 102, 241, 210)
                fill = (239, 68, 68, 24) if warn else (99, 102, 241, 18)
                r = _rect(blk.layout_bbox)
                if not _drawable(r):
                    continue
                draw.rectangle(r, outline=color, fill=fill, width=2 if warn else 1)
                fs = f"{blk.typeset_result.fitted_font_size:.1f}" if blk.typeset_result else "-"
                esc = f"[{blk.typeset_result.escape}]" if blk.typeset_result and blk.typeset_result.escape else ""
                tag = f"{blk.id} {fs}pt{esc}"
                draw.text((r[0] + 2, max(0.0, r[1] - 11)), tag, fill=color)

        canvas.convert("RGB").save(out_png, format="PNG")


def _fmt_diff(
    a_val: float,
    b_val: float,
    lower_is_better: bool = True,
    prec: int = 0,
    unit: str = "",
) -> str:
    """Format `A -> B` cell with green/red highlight when B changes."""
    fmt = f"{{:.{prec}f}}" if prec > 0 else "{:.0f}"
    a_s, b_s = fmt.format(a_val), fmt.format(b_val)
    diff = b_val - a_val
    eps = 1e-4 if prec > 0 else 0.5
    if abs(diff) <= eps:
        return f'<td class="num">{a_s} → {b_s}{unit}</td>'
    improved = (diff < 0) if lower_is_better else (diff > 0)
    cls = "good" if improved else "bad"
    sign = "+" if diff > 0 else ""
    d_s = f"{sign}{fmt.format(diff)}"
    return f'<td class="num {cls}">{a_s} → {b_s}{unit} <small>({d_s})</small></td>'


_HTML_CSS = """
:root{--bg:#0b1120;--panel:#111827;--line:rgba(148,163,184,.18);--ink:#e2e8f0;--muted:#94a3b8;--good:#34d399;--bad:#f87171;--accent:#38bdf8;--warn:#fbbf24}
*{box-sizing:border-box}
body{margin:0;padding:24px;background:var(--bg);color:var(--ink);font:13px/1.55 Inter,"Segoe UI",system-ui,"PingFang SC",sans-serif}
h1,h2,h3{margin:0 0 10px}
.sub{color:var(--muted);margin-bottom:18px;font-size:12px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin-bottom:20px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card .k{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.05em}
.card .v{font-size:20px;font-weight:700;margin-top:4px}
.card .v.good{color:var(--good)}.card .v.bad{color:var(--bad)}.card .v.warn{color:var(--warn)}
.toolbar{display:flex;align-items:center;gap:12px;margin:16px 0;flex-wrap:wrap}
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
.badge.err{background:rgba(251,191,36,.16);color:var(--warn)}
.badge.na{background:rgba(148,163,184,.16);color:var(--muted)}
.panel-err{background:rgba(251,191,36,.06);border:1px solid rgba(251,191,36,.35);border-radius:10px;padding:14px;margin-bottom:22px}
.panel-err pre{margin:6px 0 0;white-space:pre-wrap;font-size:11px;color:#fde68a;max-height:220px;overflow:auto}
.page-card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px;margin-bottom:16px}
.page-card.issue{border-color:rgba(248,113,113,.45)}
.page-card.uneval{opacity:.55}
.page-head{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;gap:12px;flex-wrap:wrap}
.chip{display:inline-block;padding:1px 8px;border-radius:99px;background:#1e293b;border:1px solid var(--line);font-size:11px;color:var(--muted);margin-right:6px}
.chip.hot{color:#fca5a5;border-color:rgba(248,113,113,.4)}
.grid3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.col{background:#0f172a;border:1px solid var(--line);border-radius:8px;padding:8px}
.col .lbl{font-size:11px;color:var(--muted);margin-bottom:6px;display:flex;justify-content:space-between}
.col img{width:100%;height:auto;display:block;border-radius:4px;cursor:zoom-in;background:#fff}
.col .noimg{font-size:11px;color:var(--muted);padding:14px 4px;text-align:center}
details.blk{margin-top:10px;background:#0f172a;border:1px solid var(--line);border-radius:8px;padding:8px 10px}
details.blk summary{cursor:pointer;color:var(--accent);font-size:12px}
table.blk-tbl{margin-top:8px;font-size:11px}
table.blk-tbl td{white-space:normal;vertical-align:top}
table.blk-tbl td.txt{max-width:360px;word-break:break-word}
table.blk-tbl tr.warnrow td{background:rgba(248,113,113,.07)}
.hidden{display:none!important}
#modal{position:fixed;inset:0;background:rgba(2,6,23,.88);display:none;place-items:center;z-index:99;padding:24px;cursor:zoom-out}
#modal.open{display:grid}#modal img{max-width:95vw;max-height:92vh;background:#fff;border-radius:6px}
"""


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _render_errors(errors: list[dict[str, Any]]) -> str:
    if not errors:
        return ""
    rows = "".join(
        "<tr>"
        f"<td>{_esc(e.get('rel_path'))}</td>"
        f"<td>{_esc(e.get('stage'))}</td>"
        f"<td>{_esc(e.get('error_type'))}</td>"
        f"<td>{_esc(e.get('message'))}</td>"
        "</tr>"
        for e in errors
    )
    details = "".join(
        f"<p class='sub' style='margin:10px 0 0'><strong>{_esc(e.get('rel_path'))}</strong>"
        f" @ <code>{_esc(e.get('stage'))}</code></p><pre>{_esc(e.get('traceback_tail'))}</pre>"
        for e in errors
    )
    return (
        '<div class="panel-err"><h2 style="margin:0 0 8px">失败样本（已跳过，未计入 A/B 结论）</h2>'
        '<div class="tbl-wrap" style="margin:0"><table><thead><tr>'
        "<th>样本</th><th>阶段</th><th>异常类型</th><th>消息</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>{details}</div>"
    )


def _render_category_table(results: list[dict[str, Any]]) -> str:
    """Aggregate per top-level corpus folder (01_..05_) so a whole layout class can be judged."""
    buckets: dict[str, dict[str, Any]] = {}
    for r in results:
        cat = r["rel_path"].split("/")[0] if "/" in r["rel_path"] else "(root)"
        b = buckets.setdefault(cat, {"docs": 0, "pages": 0, "regressed": 0, "improved": 0, "ghost": 0, "rencol": 0, "oob": 0})
        b["docs"] += 1
        b["pages"] += int(r["b"].get("pages_evaluated", 0))
        b["regressed"] += 1 if r.get("regressed") else 0
        b["improved"] += 1 if r.get("improved") else 0
        b["ghost"] += int(r["b"].get("total_ghost_chars", 0))
        b["rencol"] += int(r["b"].get("total_rendered_collisions", 0))
        b["oob"] += int(r["b"].get("total_width_oob", 0))
    rows = "".join(
        "<tr>"
        f"<td>{_esc(cat)}</td><td class='num'>{v['docs']}</td><td class='num'>{v['pages']}</td>"
        f"<td class='num'>{v['regressed']}</td><td class='num'>{v['improved']}</td>"
        f"<td class='num'>{v['ghost']}</td><td class='num'>{v['rencol']}</td><td class='num'>{v['oob']}</td>"
        "</tr>"
        for cat, v in sorted(buckets.items())
    )
    return (
        '<h2 style="margin-top:0">按类别聚合（Arm B 绝对值 / 退化计数）</h2>'
        '<div class="tbl-wrap"><table><thead><tr>'
        "<th>类别目录</th><th>文档</th><th>页</th><th>退化</th><th>改善</th>"
        "<th>Ghosts</th><th>RenCol</th><th>WidthOOB</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
    )


def _render_block_table(blocks: list[dict[str, Any]]) -> str:
    if not blocks:
        return ""
    rows: list[str] = []
    for blk in blocks:
        warn = bool(blk.get("warnings")) or blk.get("escape")
        cls = " class='warnrow'" if warn else ""
        bbox = blk.get("src_bbox") or []
        bbox_s = ", ".join(f"{float(v):.0f}" for v in bbox) if len(bbox) >= 4 else "-"
        fs = blk.get("font_size")
        fs_s = f"{float(fs):.1f}" if isinstance(fs, (int, float)) else "-"
        rows.append(
            f"<tr{cls}>"
            f"<td>{_esc(blk.get('id'))}</td>"
            f"<td>{_esc(blk.get('type'))}</td>"
            f"<td>{_esc(blk.get('order'))}</td>"
            f'<td class="txt">{_esc(blk.get("src_text"))}</td>'
            f'<td class="txt">{_esc(blk.get("dst_text"))}</td>'
            f"<td>{_esc(bbox_s)}</td>"
            f"<td class='num'>{_esc(fs_s)}</td>"
            f"<td>{_esc(blk.get('escape') or '')} {_esc(';'.join(blk.get('warnings') or []))}</td>"
            "</tr>"
        )
    return (
        f'<details class="blk"><summary>block 级文本 / 尺寸明细（{len(blocks)} 个 block，红底=有告警或逃逸）</summary>'
        '<div class="tbl-wrap" style="margin:8px 0 0"><table class="blk-tbl"><thead><tr>'
        "<th>id</th><th>类型</th><th>序</th><th>原文 src_text</th><th>译文 dst_text</th>"
        "<th>src_bbox (x0,y0,x1,y1)</th><th>字号</th><th>告警</th>"
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div></details>"
    )


def _render_page_card(rel_path: str, page: dict[str, Any], meta: dict[str, Any]) -> str:
    evaluated = page.get("evaluated", True)
    is_issue = bool(page.get("issue"))
    if not evaluated:
        return (
            '<div class="page-card uneval" data-issue="0" data-uneval="1">'
            f'<div class="page-head"><strong>{_esc(rel_path)} · 第 {page["page_index"] + 1} 页</strong>'
            '<span class="badge na">未纳入评测</span></div>'
            f'<div class="sub" style="margin:0">{_esc(page.get("note", ""))}</div></div>'
        )
    cls = "page-card issue" if is_issue else "page-card clean"
    chips = [f'<span class="chip">{_esc(page.get("route_channel") or "-")}</span>']
    metrics = page.get("metrics") or {}
    if metrics:
        for key, label in (
            ("ghost_chars", "ghost"),
            ("rendered_glyph_collisions", "col"),
            ("width_oob_blocks", "oob"),
            ("overflow_blocks", "ov"),
            ("fallback_blocks", "fb"),
        ):
            val = int(metrics.get(key, 0) or 0)
            if val:
                chips.append(f'<span class="chip hot">{label}={val}</span>')
        if metrics.get("min_font_scale") is not None:
            chips.append(f'<span class="chip">min_s={float(metrics["min_font_scale"]):.2f}</span>')

    def _img(name: str | None, label: str) -> str:
        if not name:
            return f'<div class="col"><div class="lbl"><span>{label}</span></div><div class="noimg">未导出（--images 策略）</div></div>'
        return (
            f'<div class="col"><div class="lbl"><span>{label}</span></div>'
            f'<img src="{_esc(name)}" onclick="zoom(this.src)" loading="lazy" /></div>'
        )

    return (
        f'<div class="{cls}" data-issue="{"1" if is_issue else "0"}" data-uneval="0">'
        f'<div class="page-head"><strong>{_esc(rel_path)} · 第 {page["page_index"] + 1} 页</strong>'
        f'<span>{"".join(chips)}</span></div>'
        '<div class="grid3">'
        + _img(page.get("src_png"), "原稿")
        + _img(page.get("a_png"), f'Arm A ({_esc(meta["arm_a_label"])})')
        + _img(page.get("b_png"), f'Arm B ({_esc(meta["arm_b_label"])})')
        + "</div>"
        + _render_block_table(page.get("block_details") or [])
        + "</div>"
    )


def build_ab_html_report(
    results: list[dict[str, Any]],
    meta: dict[str, Any],
    out_html: Path,
    errors: list[dict[str, Any]] | None = None,
) -> None:
    """Write a self-contained offline HTML report with metric diffs & side-by-side page views."""
    out_html.parent.mkdir(parents=True, exist_ok=True)
    errors = errors or []
    total_pages = sum(r["a"].get("pages_evaluated", 0) for r in results)
    pass_a = sum(1 for r in results if r["a"].get("passed"))
    pass_b = sum(1 for r in results if r["b"].get("passed"))
    reg_cnt = sum(1 for r in results if r.get("regressed"))
    imp_cnt = sum(1 for r in results if r.get("improved"))
    issue_pages = sum(1 for r in results for p in r.get("page_views", []) if p.get("issue"))
    uneval_pages = sum(1 for r in results for p in r.get("page_views", []) if not p.get("evaluated", True))

    rows_html: list[str] = []
    pages_html: list[str] = []
    for r in results:
        a, b = r["a"], r["b"]
        badge = (
            '<span class="badge reg">退化</span>'
            if r.get("regressed")
            else ('<span class="badge imp">改善</span>' if r.get("improved") else '<span class="badge ok">持平</span>')
        )
        channels = sorted({str(p.get("route_channel") or "-") for p in b.get("pages", [])})
        rows_html.append(
            "<tr>"
            f"<td>{html.escape(r['rel_path'])}</td>"
            f"<td>{html.escape(r.get('lang', ''))}</td>"
            f"<td>{html.escape(', '.join(channels))}</td>"
            f'<td class="num">{a.get("pages_evaluated", 0)}</td>'
            + _fmt_diff(a.get("total_ghost_chars", 0), b.get("total_ghost_chars", 0))
            + _fmt_diff(a.get("total_layout_overlaps", 0), b.get("total_layout_overlaps", 0))
            + _fmt_diff(
                max(int(a.get("total_rendered_collisions", 0)) - int(a.get("source_rendered_collisions", 0)), 0),
                max(int(b.get("total_rendered_collisions", 0)) - int(b.get("source_rendered_collisions", 0)), 0),
            )
            + _fmt_diff(
                max(int(a.get("total_width_oob", 0)) - int(a.get("source_width_oob", 0)), 0),
                max(int(b.get("total_width_oob", 0)) - int(b.get("source_width_oob", 0)), 0),
            )
            + _fmt_diff(a.get("total_overflow_blocks", 0), b.get("total_overflow_blocks", 0))
            + _fmt_diff(a.get("total_fallback_blocks", 0), b.get("total_fallback_blocks", 0))
            + _fmt_diff(a.get("min_font_scale", 1.0), b.get("min_font_scale", 1.0), lower_is_better=False, prec=2)
            + f'<td class="num">{a.get("scale_groups", 0)} → {b.get("scale_groups", 0)}</td>'
            + _fmt_diff(a.get("group_scale_variance", 0.0), b.get("group_scale_variance", 0.0), prec=4)
            + f'<td class="num">{a.get("escape_compress_blocks", 0)} → {b.get("escape_compress_blocks", 0)}</td>'
            + _fmt_diff(a.get("size_ratio", 0.0), b.get("size_ratio", 0.0), prec=3)
            + f'<td class="num">{r.get("render_sec_a", 0):.2f}s → {r.get("render_sec_b", 0):.2f}s</td>'
            + f"<td>{badge}</td></tr>"
        )
        for p in r.get("page_views", []):
            pages_html.append(_render_page_card(r["rel_path"], p, meta))

    doc = (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8" />'
        "<title>FidelPDF A/B 对比评测报告</title>"
        f"<style>{_HTML_CSS}</style></head><body>"
        "<h1>FidelPDF A/B 对比评测报告</h1>"
        f'<div class="sub">Arm A: <code>{_esc(meta.get("arm_a_label"))}</code> vs Arm B: <code>{_esc(meta.get("arm_b_label"))}</code>'
        f' · Provider: <code>{_esc(meta.get("provider"))}</code>'
        f' · 页范围: <code>{_esc(meta.get("pages_spec") or "全部")}</code>'
        f' · 图片: <code>{_esc(meta.get("images") or "all")}</code>'
        f' · 生成时间: {_esc(meta.get("generated_at"))}'
        f' · git: <code>{_esc(meta.get("git_rev") or "-")}</code></div>'
        '<div class="cards">'
        f'<div class="card"><div class="k">样本数 / 页数</div><div class="v">{len(results)} / {total_pages}</div></div>'
        f'<div class="card"><div class="k">QA 通过 (A → B)</div><div class="v">{pass_a} → {pass_b}</div></div>'
        f'<div class="card"><div class="k">改善文档</div><div class="v good">{imp_cnt}</div></div>'
        f'<div class="card"><div class="k">退化文档</div><div class="v {"bad" if reg_cnt else "good"}">{reg_cnt}</div></div>'
        f'<div class="card"><div class="k">异常页 / 未评测页</div><div class="v {"warn" if issue_pages else ""}">{issue_pages} / {uneval_pages}</div></div>'
        f'<div class="card"><div class="k">失败样本</div><div class="v {"warn" if errors else "good"}">{len(errors)}</div></div>'
        "</div>"
        + _render_errors(errors)
        + _render_category_table(results)
        + '<h2>文档级指标（A → B）</h2>'
        '<div class="tbl-wrap"><table><thead><tr>'
        "<th>样本</th><th>语种</th><th>通道</th><th>页数</th><th>Ghosts</th><th>BoxOv</th><th>RenCol</th>"
        "<th>WidthOOB*</th><th>Overflow</th><th>Fallback</th><th>MinScale</th>"
        "<th>Groups</th><th>GrpVar</th><th>EscComp</th><th>SizeRatio</th><th>Render耗时</th><th>结论</th>"
        f'</tr></thead><tbody>{"".join(rows_html)}</tbody></table></div>'
        '<div class="sub" style="margin:-12px 0 18px">* RenCol / WidthOOB 为**净增**值（已扣除源稿自身缺陷）：源稿本身排版已重叠的文档，不会因为我们重译而重复计分。</div>'
        '<div class="toolbar"><h2 style="margin:0">逐页视觉对比</h2>'
        '<button class="btn active" id="btnAll" onclick="filterPages(\'all\')">全部页面</button>'
        '<button class="btn" id="btnIss" onclick="filterPages(\'issue\')">仅看异常页</button>'
        '<button class="btn" id="btnNoIssue" onclick="filterPages(\'clean\')">仅看干净页</button></div>'
        f'{"".join(pages_html)}'
        '<div id="modal" onclick="this.classList.remove(\'open\')"><img id="modalImg" src="" /></div>'
        "<script>"
        "function zoom(s){document.getElementById('modalImg').src=s;document.getElementById('modal').classList.add('open');}"
        "function filterPages(mode){"
        "['btnAll','btnIss','btnNoIssue'].forEach(id=>document.getElementById(id).classList.remove('active'));"
        "document.getElementById(mode==='all'?'btnAll':mode==='issue'?'btnIss':'btnNoIssue').classList.add('active');"
        "document.querySelectorAll('.page-card').forEach(el=>{"
        "const iss=el.dataset.issue==='1';const un=el.dataset.uneval==='1';"
        "const show=mode==='all'?true:(mode==='issue'?iss:(!iss&&!un));"
        "el.classList.toggle('hidden',!show);});}"
        "</script></body></html>"
    )
    out_html.write_text(doc, encoding="utf-8")
