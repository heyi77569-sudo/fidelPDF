"""E1 A/B benchmark runner across a local PDF corpus (legacy vs global or custom env pairs).

Usage:
    .venv/Scripts/python.exe scripts/ab_benchmark.py --corpus corpus --provider mock
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterator, Optional

from rich.console import Console
from rich.table import Table

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from fidelpdf.ir.schema import IRDocument  # noqa: E402
from fidelpdf.ir.workspace import JobWorkspace  # noqa: E402
from fidelpdf.layout.measure import clear_curve_cache  # noqa: E402
from fidelpdf.pdfium_guard import render_page_png  # noqa: E402
from fidelpdf.pipeline import FidelPDFEngine, build_provider  # noqa: E402
from fidelpdf.qa_gate import DocQAReport, evaluate_rendered_pdf  # noqa: E402

try:
    from scripts._ab_html import build_ab_html_report, render_debug_overlay
except ImportError:
    from _ab_html import build_ab_html_report, render_debug_overlay

DEFAULT_ARM_A_ENV: dict[str, str] = {"FIDELPDF_LAYOUT_ENGINE": "legacy"}
DEFAULT_ARM_B_ENV: dict[str, str] = {
    "FIDELPDF_LAYOUT_ENGINE": "global",
    "FIDELPDF_FONT_SCALE_SYNC": "doc",
}


def _parse_kv_list(items: Optional[list[str]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"Expected KEY=VALUE env override, got: {item!r}")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out


@contextlib.contextmanager
def _patched_env(overrides: dict[str, str]) -> Iterator[None]:
    prev = {k: os.environ.get(k) for k in overrides}
    try:
        for k, v in overrides.items():
            os.environ[k] = v
        clear_curve_cache()
        yield
    finally:
        for k, old in prev.items():
            if old is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = old
        clear_curve_cache()


def _discover_pdfs(corpus_dir: Path) -> list[Path]:
    if not corpus_dir.exists():
        return []
    pdfs: list[Path] = []
    for p in sorted(corpus_dir.rglob("*.pdf")):
        rel_parts = p.relative_to(corpus_dir).parts
        if any(part in ("_reports", "_cache") for part in rel_parts):
            continue
        pdfs.append(p)
    return pdfs


def _load_manifest(corpus_dir: Path) -> dict[str, dict[str, Any]]:
    mf = corpus_dir / "manifest.json"
    if not mf.is_file():
        return {}
    data = json.loads(mf.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _merge_tx_cache(src_cache: Path, shared_cache: Path) -> None:
    if not src_cache.is_file():
        return
    try:
        inc = json.loads(src_cache.read_text(encoding="utf-8"))
        if not isinstance(inc, dict):
            return
    except Exception:
        return
    merged: dict[str, Any] = {}
    if shared_cache.is_file():
        try:
            old = json.loads(shared_cache.read_text(encoding="utf-8"))
            if isinstance(old, dict):
                merged.update(old)
        except Exception:
            pass
    merged.update(inc)
    shared_cache.parent.mkdir(parents=True, exist_ok=True)
    shared_cache.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")


def _is_regressed(a: DocQAReport, b: DocQAReport) -> bool:
    return (
        b.total_ghost_chars > a.total_ghost_chars
        or b.total_rendered_collisions > a.total_rendered_collisions
        or b.total_width_oob > a.total_width_oob
        or b.total_fallback_blocks > a.total_fallback_blocks
        or b.total_overflow_blocks > a.total_overflow_blocks
    )


def _is_improved(a: DocQAReport, b: DocQAReport) -> bool:
    if _is_regressed(a, b):
        return False
    return (
        b.total_ghost_chars < a.total_ghost_chars
        or b.total_rendered_collisions < a.total_rendered_collisions
        or b.total_width_oob < a.total_width_oob
        or b.total_fallback_blocks < a.total_fallback_blocks
        or b.total_overflow_blocks < a.total_overflow_blocks
        or b.total_layout_overlaps < a.total_layout_overlaps
        or b.min_font_scale > a.min_font_scale + 0.01
    )


def _run_arm(
    pdf_path: Path,
    ws_base: Path,
    ws_arm_dir: Path,
    out_pdf: Path,
    lang: str,
    provider_name: str,
    model: Optional[str],
    glossary: Optional[dict[str, str]],
    env_overrides: dict[str, str],
    shared_cache: Path,
) -> tuple[DocQAReport, IRDocument, float]:
    shutil.copytree(ws_base, ws_arm_dir)
    if shared_cache.is_file():
        shutil.copy2(shared_cache, ws_arm_dir / "tx_cache.json")

    engine = FidelPDFEngine()
    prov = build_provider(provider_name=provider_name, target_lang=lang, model=model)
    t0 = time.perf_counter()
    with _patched_env(env_overrides):
        engine.translate_lang(ws_arm_dir, lang, prov, user_glossary=glossary)
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        engine.render(ws_arm_dir, lang, out_pdf, mode="mono")
    render_sec = time.perf_counter() - t0
    _merge_tx_cache(ws_arm_dir / "tx_cache.json", shared_cache)

    ws_arm = JobWorkspace(ws_arm_dir)
    ir_final = ws_arm.load_lang_ir(lang)
    rep = evaluate_rendered_pdf(pdf_path, ws_arm.active_clean_base_path(ir_final), out_pdf, ir_final)
    rep.pdf_name = pdf_path.name
    return rep, ir_final, render_sec


def _safe_stem(rel_path: str) -> str:
    """Filesystem-safe, collision-free stem.

    Non-ASCII names (e.g. `01_tables_reports/成绩证明.pdf` and `.../绿茶.pdf`) both collapse
    to the folder name after sanitising, so the second PDF used to overwrite the first one's
    `*__armA/B.pdf` and images. A short path hash keeps them distinct.
    """
    base = re.sub(r"[^A-Za-z0-9_.-]+", "_", rel_path).strip("_")
    digest = hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:8]
    return f"{base}__{digest}" if base else digest


def _export_page_assets(
    pdf_path: Path,
    out_a: Path,
    out_b: Path,
    ir_a: IRDocument,
    ir_b: IRDocument,
    rep_a: DocQAReport,
    rep_b: DocQAReport,
    out_dir: Path,
    stem: str,
    regressed: bool,
    debug_bundle: bool,
) -> list[dict[str, Any]]:
    img_dir = out_dir / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    qa_b_map = {m.page_index: m for m in rep_b.pages}
    views: list[dict[str, Any]] = []
    pages_a = {p.page_index: p for p in ir_a.pages}

    for pb in ir_b.pages:
        pidx = pb.page_index
        pa = pages_a.get(pidx)
        src_png = render_page_png(pdf_path, pidx, scale=1.2)
        a_png = render_page_png(out_a, pidx, scale=1.2)
        b_png = render_page_png(out_b, pidx, scale=1.2)
        f_src = img_dir / f"{stem}_p{pidx + 1}_src.png"
        f_a = img_dir / f"{stem}_p{pidx + 1}_a.png"
        f_b = img_dir / f"{stem}_p{pidx + 1}_b.png"
        f_src.write_bytes(src_png)
        f_a.write_bytes(a_png)
        f_b.write_bytes(b_png)

        mb = qa_b_map.get(pidx)
        page_issue = bool(
            regressed
            or (mb and (mb.ghost_chars or mb.rendered_glyph_collisions or mb.width_oob_blocks or mb.overflow_blocks or mb.fallback_blocks))
        )
        note = ""
        if mb:
            note = f"B: ghost={mb.ghost_chars} col={mb.rendered_glyph_collisions} oob={mb.width_oob_blocks} ov={mb.overflow_blocks} min_s={mb.min_font_scale:.2f}"
        views.append(
            {
                "page_index": pidx,
                "src_png": f"images/{f_src.name}",
                "a_png": f"images/{f_a.name}",
                "b_png": f"images/{f_b.name}",
                "issue": page_issue,
                "note": note,
            }
        )
        if debug_bundle and page_issue:
            dbg = out_dir / "debug" / f"{stem}_p{pidx + 1}"
            dbg.mkdir(parents=True, exist_ok=True)
            (dbg / "ir_b.json").write_text(pb.model_dump_json(indent=2), encoding="utf-8")
            render_debug_overlay(src_png, pb, dbg / "overlay_b.png")
            if pa is not None:
                (dbg / "ir_a.json").write_text(pa.model_dump_json(indent=2), encoding="utf-8")
                render_debug_overlay(src_png, pa, dbg / "overlay_a.png")
    return views


def _print_summary(results: list[dict[str, Any]], label_a: str, label_b: str) -> None:
    console = Console()
    tbl = Table(title=f"FidelPDF A/B Benchmark ({label_a} -> {label_b})")
    for col, just in (
        ("PDF", "left"),
        ("Pages", "right"),
        ("Ghosts", "right"),
        ("RenCol", "right"),
        ("OOB", "right"),
        ("Overflow", "right"),
        ("Fallback", "right"),
        ("Groups", "right"),
        ("GrpVar", "right"),
        ("Status", "left"),
    ):
        tbl.add_column(col, justify=just)  # type: ignore[arg-type]
    for r in results:
        a, b = r["a"], r["b"]
        status = "[red]REGRESSED[/red]" if r["regressed"] else ("[cyan]IMPROVED[/cyan]" if r["improved"] else "[green]OK[/green]")
        tbl.add_row(
            r["rel_path"][:36],
            str(a["pages_evaluated"]),
            f'{a["total_ghost_chars"]}->{b["total_ghost_chars"]}',
            f'{a["total_rendered_collisions"]}->{b["total_rendered_collisions"]}',
            f'{a["total_width_oob"]}->{b["total_width_oob"]}',
            f'{a["total_overflow_blocks"]}->{b["total_overflow_blocks"]}',
            f'{a["total_fallback_blocks"]}->{b["total_fallback_blocks"]}',
            f'{a["scale_groups"]}->{b["scale_groups"]}',
            f'{a["group_scale_variance"]:.4f}->{b["group_scale_variance"]:.4f}',
            status,
        )
    console.print(tbl)


def run_ab(
    corpus_dir: Path,
    out_dir: Optional[Path] = None,
    *,
    lang: str = "zh",
    preset: str = "general",
    max_pages: int = 3,
    provider: str = "mock",
    model: Optional[str] = None,
    arm_a_env: Optional[dict[str, str]] = None,
    arm_b_env: Optional[dict[str, str]] = None,
    debug_bundle: bool = False,
) -> dict[str, Any]:
    """Run Arm A vs Arm B across all PDFs in `corpus_dir` and write summary + HTML report."""
    pdfs = _discover_pdfs(corpus_dir)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    report_dir = out_dir or (corpus_dir / "_reports" / stamp)
    env_a = dict(DEFAULT_ARM_A_ENV, **(arm_a_env or {}))
    env_b = dict(DEFAULT_ARM_B_ENV, **(arm_b_env or {}))
    label_a = ", ".join(f"{k}={v}" for k, v in env_a.items())
    label_b = ", ".join(f"{k}={v}" for k, v in env_b.items())
    meta = {
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "provider": provider,
        "arm_a_label": label_a,
        "arm_b_label": label_b,
    }
    if not pdfs:
        print(f"[ab_benchmark] No PDFs found under {corpus_dir}. Drop test PDFs into corpus/01_*..05_* and re-run.")
        return {"meta": meta, "results": [], "regressed": 0, "out_dir": str(report_dir)}

    manifest = _load_manifest(corpus_dir)
    shared_cache = corpus_dir / "_cache" / "tx_cache.json"
    pdf_dir = report_dir / "pdfs"
    results: list[dict[str, Any]] = []
    engine = FidelPDFEngine()

    for pdf_path in pdfs:
        rel_path = pdf_path.relative_to(corpus_dir).as_posix()
        cfg = manifest.get(rel_path) or manifest.get(pdf_path.name) or {}
        eff_lang = str(cfg.get("lang") or lang)
        eff_preset = str(cfg.get("preset") or preset)
        eff_pages = cfg.get("pages") or (f"1-{max_pages}" if max_pages > 0 else None)
        glossary = cfg.get("glossary") if isinstance(cfg.get("glossary"), dict) else None
        stem = _safe_stem(rel_path[:-4] if rel_path.lower().endswith(".pdf") else rel_path)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ws_base = tmp_path / "base"
            t0 = time.perf_counter()
            engine.parse(pdf_path, ws_base, src_lang="auto", preset=eff_preset, pages_spec=eff_pages)
            parse_sec = round(time.perf_counter() - t0, 3)

            out_a = pdf_dir / f"{stem}__armA.pdf"
            out_b = pdf_dir / f"{stem}__armB.pdf"
            rep_a, ir_a, sec_a = _run_arm(
                pdf_path, ws_base, tmp_path / "arm_a", out_a, eff_lang, provider, model, glossary, env_a, shared_cache
            )
            rep_b, ir_b, sec_b = _run_arm(
                pdf_path, ws_base, tmp_path / "arm_b", out_b, eff_lang, provider, model, glossary, env_b, shared_cache
            )
            rep_a.parse_seconds = rep_b.parse_seconds = parse_sec
            rep_a.parse_sec_per_page = round(parse_sec / max(rep_a.pages_evaluated, 1), 4)
            rep_b.parse_sec_per_page = round(parse_sec / max(rep_b.pages_evaluated, 1), 4)

        regressed = _is_regressed(rep_a, rep_b)
        improved = _is_improved(rep_a, rep_b)
        views = _export_page_assets(
            pdf_path, out_a, out_b, ir_a, ir_b, rep_a, rep_b, report_dir, stem, regressed, debug_bundle
        )
        results.append(
            {
                "rel_path": rel_path,
                "lang": eff_lang,
                "a": rep_a.model_dump(),
                "b": rep_b.model_dump(),
                "render_sec_a": round(sec_a, 3),
                "render_sec_b": round(sec_b, 3),
                "regressed": regressed,
                "improved": improved,
                "page_views": views,
            }
        )

    report_dir.mkdir(parents=True, exist_ok=True)
    summary = {"meta": meta, "results": results, "regressed": sum(1 for r in results if r["regressed"])}
    (report_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    build_ab_html_report(results, meta, report_dir / "report.html")
    _print_summary(results, label_a, label_b)
    print(f"\nReport written to: {report_dir / 'report.html'}")
    return {**summary, "out_dir": str(report_dir)}


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Run A/B translation & layout benchmark on a PDF corpus.")
    ap.add_argument("--corpus", type=Path, default=Path("corpus"))
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--lang", default="zh")
    ap.add_argument("--preset", default="general")
    ap.add_argument("--max-pages", type=int, default=3)
    ap.add_argument("--provider", choices=("mock", "openai"), default="mock")
    ap.add_argument("--model", default=None)
    ap.add_argument("--arm-a-env", action="append", default=[])
    ap.add_argument("--arm-b-env", action="append", default=[])
    ap.add_argument("--debug-bundle", action="store_true")
    ap.add_argument("--fail-on-regression", action="store_true")
    args = ap.parse_args(argv)

    summary = run_ab(
        args.corpus,
        args.out,
        lang=args.lang,
        preset=args.preset,
        max_pages=args.max_pages,
        provider=args.provider,
        model=args.model,
        arm_a_env=_parse_kv_list(args.arm_a_env),
        arm_b_env=_parse_kv_list(args.arm_b_env),
        debug_bundle=args.debug_bundle,
    )
    if args.fail_on_regression and summary["regressed"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
