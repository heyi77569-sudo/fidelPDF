"""0-Token Golden Set regression gate using TM cache replay and extended QA fidelity detectors.

Usage:
    # Run L2 Golden Set against committed baseline (0 network / 0 token)
    .venv/bin/python scripts/golden_gate.py --mode tm --baseline corpus/golden_baseline.json

    # Refresh baseline after verified improvements
    .venv/bin/python scripts/golden_gate.py --mode tm --update-baseline

    # Filter to matching documents
    .venv/bin/python scripts/golden_gate.py --mode tm --only nanlite
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import html
import json
import re
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import pypdfium2 as pdfium  # noqa: E402
from rich.console import Console  # noqa: E402
from rich.table import Table  # noqa: E402

from fidelpdf.config import LLMConfig  # noqa: E402
from fidelpdf.passes.pass6_translator import MockTranslatorProvider, OpenAICompatibleProvider  # noqa: E402
from fidelpdf.pipeline import FidelPDFEngine  # noqa: E402
from fidelpdf.qa_gate import DocQAReport, evaluate_rendered_pdf  # noqa: E402

HARD_MAX_ERASED_RULE_RATIO = 0.02
HARD_MAX_SCAN_LUMA_DRIFT = 8.0
RULE_RATIO_TOL = 0.01
LUMA_DRIFT_TOL = 1.5


def _detect_tm_model(tm_path: Path, explicit: Optional[str] = None) -> str:
    if explicit:
        return explicit
    try:
        cfg_model = LLMConfig.from_env().model
    except Exception:
        cfg_model = ""
    if tm_path.is_file():
        try:
            con = sqlite3.connect(str(tm_path))
            row = con.execute(
                "SELECT model, COUNT(*) AS c FROM block_translations "
                "WHERE model NOT LIKE 'mock%' GROUP BY model ORDER BY c DESC LIMIT 1"
            ).fetchone()
            con.close()
            if row and row[0]:
                return str(row[0])
        except Exception:
            pass
    return cfg_model or "deepseek-v4.1-flash"


class TMFallbackProvider:
    """Zero-network provider paired with SQLite TM reuse; echoes source on cache miss."""

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self.miss_calls = 0

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        low = system_prompt.lower()
        if "terminology extractor" in low:
            return json.dumps({"doc_summary": "Golden Set Document", "glossary": {}}, ensure_ascii=False)
        if "bookmark" in low:
            return "{}"
        if "shorten" in low:
            m = re.search(r"TEXT:\s*(.*)", user_prompt, re.S)
            return (m.group(1).strip() if m else user_prompt).strip()
        self.miss_calls += 1
        m = re.search(r"\{.*\}", user_prompt, re.S)
        if not m:
            return "{}"
        try:
            src_map = json.loads(m.group(0))
        except Exception:
            return "{}"
        return json.dumps({k: str(v) for k, v in src_map.items()}, ensure_ascii=False)


def _extract_doc_metrics(rep: DocQAReport) -> dict[str, Any]:
    return {
        "pages_evaluated": int(rep.pages_evaluated),
        "net_collisions": max(int(rep.total_rendered_collisions) - int(rep.source_rendered_collisions), 0),
        "net_oob": max(int(rep.total_width_oob) - int(rep.source_width_oob), 0),
        "layout_overlaps": int(rep.total_layout_overlaps),
        "inverted_boxes": int(rep.total_inverted_boxes),
        "overflow": int(rep.total_overflow_blocks),
        "ghost": int(rep.total_ghost_chars),
        "ink_stalled": int(rep.total_ink_stalled_blocks),
        "tofu": int(rep.total_tofu_glyphs),
        "wrong_script": int(rep.total_wrong_script_blocks),
        "ghost_underscores": int(rep.total_ghost_underscore_blocks),
        "locked_translatable": int(rep.total_locked_translatable_blocks),
        "duplicate_block_ids": int(rep.total_duplicate_block_ids),
        "erased_rule_ratio": round(float(rep.max_erased_rule_ratio), 4),
        "scan_luma_drift": round(float(rep.max_scan_luma_drift), 2),
    }


def _compare_golden_baseline(
    current_docs: dict[str, dict[str, Any]],
    baseline_docs: dict[str, dict[str, Any]],
    mode: str = "tm",
) -> list[str]:
    """Return failure messages for hard redlines or baseline regressions."""
    fails: list[str] = []
    int_keys = (
        ("net_collisions", "净增碰撞"),
        ("net_oob", "净增越界"),
        ("layout_overlaps", "框重叠"),
        ("inverted_boxes", "反转框"),
        ("overflow", "溢出块"),
        ("ghost", "残影字符"),
        ("ink_stalled", "未擦轮廓块"),
        ("tofu", "缺字豆腐块"),
        ("ghost_underscores", "假下划线"),
        ("locked_translatable", "误锁可译块"),
        ("duplicate_block_ids", "重复块ID"),
    )
    for rel, cur in current_docs.items():
        if cur.get("duplicate_block_ids", 0) > 0:
            fails.append(f"{rel}: [REDLINE] 重复块ID {cur['duplicate_block_ids']} > 0")
        if cur.get("inverted_boxes", 0) > 0:
            fails.append(f"{rel}: [REDLINE] 反转框 {cur['inverted_boxes']} > 0")
        if cur.get("tofu", 0) > 0:
            fails.append(f"{rel}: [REDLINE] 缺字豆腐块 {cur['tofu']} > 0")
        if cur.get("ink_stalled", 0) > 0:
            fails.append(f"{rel}: [REDLINE] 未擦轮廓块 {cur['ink_stalled']} > 0")
        if float(cur.get("erased_rule_ratio", 0.0)) > HARD_MAX_ERASED_RULE_RATIO:
            fails.append(f"{rel}: [REDLINE] 表格线擦断率 {cur['erased_rule_ratio']:.4f} > {HARD_MAX_ERASED_RULE_RATIO}")
        if float(cur.get("scan_luma_drift", 0.0)) > HARD_MAX_SCAN_LUMA_DRIFT:
            fails.append(f"{rel}: [REDLINE] 扫描页亮度漂移 {cur['scan_luma_drift']:.2f} > {HARD_MAX_SCAN_LUMA_DRIFT}")
        if mode in ("tm", "live") and cur.get("wrong_script", 0) > 0:
            fails.append(f"{rel}: [REDLINE] 目标语混字 {cur['wrong_script']} > 0")

        prev = baseline_docs.get(rel)
        if not prev:
            continue
        for key, label in int_keys:
            if int(cur.get(key, 0)) > int(prev.get(key, 0)):
                fails.append(f"{rel}: {label} {prev.get(key, 0)} -> {cur.get(key, 0)}")
        if mode in ("tm", "live") and int(cur.get("wrong_script", 0)) > int(prev.get("wrong_script", 0)):
            fails.append(f"{rel}: 目标语混字 {prev.get('wrong_script', 0)} -> {cur.get('wrong_script', 0)}")
        if float(cur.get("erased_rule_ratio", 0.0)) > float(prev.get("erased_rule_ratio", 0.0)) + RULE_RATIO_TOL:
            fails.append(
                f"{rel}: 表格线擦断率 {prev.get('erased_rule_ratio', 0.0):.4f} -> {cur.get('erased_rule_ratio', 0.0):.4f}"
            )
        if float(cur.get("scan_luma_drift", 0.0)) > float(prev.get("scan_luma_drift", 0.0)) + LUMA_DRIFT_TOL:
            fails.append(
                f"{rel}: 扫描页亮度漂移 {prev.get('scan_luma_drift', 0.0):.2f} -> {cur.get('scan_luma_drift', 0.0):.2f}"
            )
    return fails


def _render_pdf_page_png(pdf_path: Path, page_index: int, out_png: Path, scale: float = 1.0) -> bool:
    try:
        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            if page_index < 0 or page_index >= len(doc):
                return False
            bmp = doc[page_index].render(scale=scale)
            try:
                bmp.to_pil().convert("RGB").save(out_png)
            finally:
                bmp.close()
        finally:
            doc.close()
        return True
    except Exception:
        return False


def _write_html_report(out_dir: Path, rows: list[dict[str, Any]], fails: list[str], mode: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'><title>FidelPDF Golden Gate</title>",
        "<style>body{font-family:system-ui,sans-serif;margin:20px;background:#0f172a;color:#e2e8f0}",
        "table{border-collapse:collapse;width:100%;margin-bottom:20px;font-size:13px}",
        "th,td{border:1px solid #334155;padding:6px 8px;text-align:right}th:first-child,td:first-child{text-align:left}",
        ".bad{color:#f87171;font-weight:600}.ok{color:#4ade80}.grid{display:flex;gap:8px;margin:10px 0 24px}",
        ".grid img{max-width:32%;border:1px solid #475569;border-radius:4px}</style></head><body>",
        f"<h1>FidelPDF Golden Gate ({html.escape(mode)})</h1>",
        f"<p class='{'bad' if fails else 'ok'}'>{'FAILED: ' + str(len(fails)) + ' issue(s)' if fails else 'PASSED'}</p>",
    ]
    if fails:
        parts.append("<ul>" + "".join(f"<li class='bad'>{html.escape(f)}</li>" for f in fails) + "</ul>")
    parts.append(
        "<table><tr><th>Document</th><th>Pages</th><th>Col</th><th>OOB</th><th>BoxOv</th><th>Inv</th>"
        "<th>Ov</th><th>Ghost</th><th>Ink</th><th>Tofu</th><th>Script</th><th>___</th><th>LockTr</th>"
        "<th>RuleLoss</th><th>LumaDrift</th><th>TM%</th></tr>"
    )
    for r in rows:
        m = r["metrics"]
        parts.append(
            f"<tr><td>{html.escape(r.get('key', r['path']))}</td><td>{m['pages_evaluated']}</td>"
            f"<td>{m['net_collisions']}</td><td>{m['net_oob']}</td><td>{m['layout_overlaps']}</td>"
            f"<td>{m['inverted_boxes']}</td><td>{m['overflow']}</td><td>{m['ghost']}</td>"
            f"<td>{m['ink_stalled']}</td><td>{m['tofu']}</td><td>{m['wrong_script']}</td>"
            f"<td>{m['ghost_underscores']}</td><td>{m.get('locked_translatable', 0)}</td>"
            f"<td>{m['erased_rule_ratio']:.4f}</td>"
            f"<td>{m['scan_luma_drift']:.2f}</td><td>{r.get('tm_hit_pct', 0):.0f}%</td></tr>"
        )
    parts.append("</table>")
    for r in rows:
        for img_entry in r.get("images") or []:
            parts.append(f"<h3>{html.escape(r['path'])} — P{img_entry['page'] + 1}</h3><div class='grid'>")
            for k in ("src", "clean", "out"):
                if img_entry.get(k):
                    parts.append(f"<img src='{html.escape(img_entry[k])}' title='{k}'>")
            parts.append("</div>")
    parts.append("</body></html>")
    report_path = out_dir / "report.html"
    report_path.write_text("\n".join(parts), encoding="utf-8")
    return report_path


def _run_doc(
    eng: FidelPDFEngine,
    entry: dict[str, Any],
    *,
    mode: str,
    tm_path: Optional[Path],
    model_override: Optional[str],
    out_dir: Path,
    render_all: bool,
) -> dict[str, Any]:
    pdf_path = _REPO_ROOT / entry["path"]
    entry_key = str(entry.get("id") or entry["path"])
    lang = str(entry.get("lang", "zh"))
    pages_spec = str(entry.get("pages", "1"))
    translate_images = bool(entry.get("translate_images", False))
    with tempfile.TemporaryDirectory() as tmp:
        ws_dir = Path(tmp) / "ws"
        base_ir = eng.parse(pdf_path, ws_dir, src_lang="auto", pages_spec=pages_spec, translate_images=translate_images)
        if mode == "mock":
            provider: Any = MockTranslatorProvider(target_lang=lang)
            use_tm = None
        elif mode == "live":
            cfg = LLMConfig.from_env()
            if model_override:
                cfg.model = model_override
            provider = OpenAICompatibleProvider(cfg)
            use_tm = tm_path
        else:
            use_tm = tm_path if (tm_path and tm_path.is_file()) else None
            provider = TMFallbackProvider(_detect_tm_model(tm_path or Path(""), model_override))

        ir_doc = asyncio.run(
            eng.translate_lang_async(
                ws_dir,
                lang,
                provider,
                tm_path=use_tm,
                cache_mode="reuse",
                enable_tier4_shorten=False,
            )
        )
        out_pdf = Path(tmp) / "out.pdf"
        eng.render(ws_dir, lang, out_pdf, mode="mono", slice_only=True)
        eval_idxs = [p.page_index for p in ir_doc.pages if p.preflight.route_channel in ("native_vector", "ocr_inpainted")]
        rep = evaluate_rendered_pdf(ws_dir / "source_ref.pdf", ws_dir / "clean_base.pdf", out_pdf, ir_doc, eval_idxs)
        metrics = _extract_doc_metrics(rep)
        ts = ir_doc.doc_meta.translation_stats or {}
        total_b = max(int(ts.get("blocks_total", 0) or 0), 1)
        hits = int(ts.get("l1_hits", 0) or 0) + int(ts.get("l2_reuse_hits", 0) or 0) + int(ts.get("dedup_reused", 0) or 0) + int(ts.get("passthrough_skipped", 0) or 0)
        tm_hit_pct = min(100.0, 100.0 * hits / total_b)
        images: list[dict[str, Any]] = []
        if render_all:
            slug = re.sub(r"[^A-Za-z0-9_]+", "_", Path(entry_key).name if "#" in entry_key else pdf_path.stem)[:40]
            img_dir = out_dir / "images"
            img_dir.mkdir(parents=True, exist_ok=True)
            for p_idx in eval_idxs:
                rec: dict[str, Any] = {"page": p_idx}
                for key, src_p in (("src", ws_dir / "source_ref.pdf"), ("clean", ws_dir / "clean_base.pdf"), ("out", out_pdf)):
                    fn = f"{slug}_p{p_idx + 1}_{key}.png"
                    if _render_pdf_page_png(src_p, p_idx, img_dir / fn, scale=1.0):
                        rec[key] = f"images/{fn}"
                images.append(rec)
    return {"key": entry_key, "path": entry["path"], "pages": pages_spec, "lang": lang, "metrics": metrics, "tm_hit_pct": round(tm_hit_pct, 1), "images": images}


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="FidelPDF 0-Token Golden Set regression gate")
    ap.add_argument("--manifest", type=Path, default=Path("corpus/golden_manifest.json"))
    ap.add_argument("--baseline", type=Path, default=Path("corpus/golden_baseline.json"))
    ap.add_argument("--mode", choices=("tm", "mock", "live"), default="tm")
    ap.add_argument("--tm", type=Path, default=Path("corpus/_cache/tm.sqlite"))
    ap.add_argument("--model", default=None)
    ap.add_argument("--only", default=None, help="Substring filter on document path")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--render-all", action="store_true")
    args = ap.parse_args(argv)

    manifest_path = args.manifest if args.manifest.is_absolute() else (_REPO_ROOT / args.manifest)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    docs = manifest.get("documents") or []
    if args.only:
        needle = args.only.lower()
        docs = [
            d
            for d in docs
            if needle in str(d.get("id", "")).lower()
            or needle in str(d["path"]).lower()
            or needle in str(d.get("lang", "")).lower()
        ]
    if not docs:
        Console().print("[red]No matching documents in golden manifest.[/red]")
        return 2

    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = args.out or (_REPO_ROOT / "corpus" / "_reports" / f"golden_{ts}")
    tm_path = args.tm if args.tm.is_absolute() else (_REPO_ROOT / args.tm)
    eng = FidelPDFEngine()
    console = Console(width=140)
    console.print(f"[bold]FidelPDF Golden Gate[/bold]  mode={args.mode}  docs={len(docs)}  tm={tm_path if args.mode != 'mock' else 'off'}")

    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    for entry in docs:
        pdf_path = _REPO_ROOT / entry["path"]
        if not pdf_path.is_file():
            errors.append(f"{entry['path']}: file not found")
            continue
        console.print(f"  -> {Path(entry['path']).name} (p={entry.get('pages')}, lang={entry.get('lang')})")
        try:
            row = _run_doc(
                eng,
                entry,
                mode=args.mode,
                tm_path=tm_path,
                model_override=args.model,
                out_dir=out_dir,
                render_all=args.render_all,
            )
            rows.append(row)
        except Exception as exc:
            errors.append(f"{entry['path']}: {type(exc).__name__}: {str(exc)[:140]}")

    tbl = Table(title=f"Golden Set Results ({args.mode})")
    for col, just in (
        ("Document", "left"), ("P", "right"), ("Col", "right"), ("OOB", "right"), ("BoxOv", "right"),
        ("Inv", "right"), ("Ov", "right"), ("Ghost", "right"), ("Ink", "right"), ("Tofu", "right"),
        ("Script", "right"), ("___", "right"), ("LockTr", "right"), ("Rule%", "right"), ("Luma", "right"), ("TM%", "right"),
    ):
        tbl.add_column(col, justify=just)  # type: ignore[arg-type]
    for r in rows:
        m = r["metrics"]
        disp = Path(r["path"]).name + (f"#{r['lang']}" if "#" in r.get("key", "") else "")
        tbl.add_row(
            disp[:34], str(m["pages_evaluated"]), str(m["net_collisions"]), str(m["net_oob"]),
            str(m["layout_overlaps"]), str(m["inverted_boxes"]), str(m["overflow"]), str(m["ghost"]),
            str(m["ink_stalled"]), str(m["tofu"]), str(m["wrong_script"]), str(m["ghost_underscores"]),
            str(m.get("locked_translatable", 0)),
            f"{m['erased_rule_ratio']*100:.1f}%", f"{m['scan_luma_drift']:.1f}", f"{r['tm_hit_pct']:.0f}%",
        )
    console.print(tbl)

    current_map = {r.get("key", r["path"]): r["metrics"] for r in rows}
    baseline_path = args.baseline if args.baseline.is_absolute() else (_REPO_ROOT / args.baseline)
    baseline_map: dict[str, dict[str, Any]] = {}
    if not args.update_baseline and baseline_path.is_file():
        baseline_map = (json.loads(baseline_path.read_text(encoding="utf-8")).get("documents") or {})

    fails = _compare_golden_baseline(current_map, baseline_map, mode=args.mode)
    fails.extend(errors)

    if args.update_baseline:
        if errors:
            console.print("[red]Refusing to update baseline because some documents failed to run.[/red]")
            return 1
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "mode": args.mode,
            "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "documents": current_map,
        }
        baseline_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        console.print(f"[green]Updated baseline: {baseline_path}[/green]")

    report_path = _write_html_report(out_dir, rows, fails, args.mode)
    if fails:
        console.print(f"\n[red]Golden Gate FAILED ({len(fails)} issue(s))[/red]")
        for f in fails:
            console.print(f"  [red]✗[/red] {f}")
        console.print(f"Report: {report_path}")
        return 1

    console.print(f"\n[green]Golden Gate PASSED ({len(rows)} docs)[/green]")
    console.print(f"Report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
