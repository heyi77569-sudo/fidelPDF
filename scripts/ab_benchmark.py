"""E1 A/B benchmark runner across a local PDF corpus (legacy vs global or custom env pairs).

Usage:
    .venv/Scripts/python.exe scripts/ab_benchmark.py --corpus corpus --provider mock

排查友善性约定：
  * 单份 PDF 失败不中断整批：阶段级 try/except，失败样本进 summary["errors"] 与报告顶部面板。
  * 只导出于评测范围（--max-pages / manifest.pages）内的页面图片，未评测页在报告里明确标注。
  * --images {all,issue,none} 控制三联图导出策略（issue=只导异常页，长文档必需）。
  * --dump-ir {all,issue,none} 控制 IR JSON 落盘（配合 --debug-bundle 的 bbox 叠加图）。
  * --keep-workspace DIR 保留每份文档的 workspace（clean_base / tx_cache / IR），事后可深挖。
  * 两臂成品 PDF 永远保留在 <report>/pdfs/ 下。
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
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any, Iterator, Optional

from rich.console import Console
from rich.table import Table

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from fidelpdf.ir.schema import IRDocument, PageIR  # noqa: E402
from fidelpdf.ir.workspace import JobWorkspace  # noqa: E402
from fidelpdf.layout.measure import clear_curve_cache  # noqa: E402
from fidelpdf.pdfium_guard import render_page_png  # noqa: E402
from fidelpdf.pipeline import FidelPDFEngine, build_provider  # noqa: E402
from fidelpdf.qa_gate import DocQAReport, PageQAMetrics, evaluate_rendered_pdf  # noqa: E402

try:
    from scripts._ab_html import build_ab_html_report, render_debug_overlay
except ImportError:
    from _ab_html import build_ab_html_report, render_debug_overlay

DEFAULT_ARM_A_ENV: dict[str, str] = {"FIDELPDF_LAYOUT_ENGINE": "legacy"}
DEFAULT_ARM_B_ENV: dict[str, str] = {
    "FIDELPDF_LAYOUT_ENGINE": "global",
    "FIDELPDF_FONT_SCALE_SYNC": "doc",
}

# 单页硬缺陷阈值：这些指标非 0 即视为该页异常（与 A/B 差值无关，绝对质量问题）
_ABS_ISSUE_KEYS = ("ghost_chars", "rendered_glyph_collisions", "width_oob_blocks")
_TM_UNSET: Any = object()


def _resolve_tm_path(tm_arg: Optional[str], provider: str) -> Optional[Path]:
    raw = (tm_arg or "").strip()
    if raw.lower() in ("none", "off", "0"):
        return None
    if raw:
        return Path(raw)
    return Path("corpus/_cache/tm.sqlite") if provider == "openai" else None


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


def _discover_pdfs(corpus_dir: Path, only: Optional[str] = None) -> list[Path]:
    if not corpus_dir.exists():
        return []
    pdfs: list[Path] = []
    for p in sorted(corpus_dir.rglob("*.pdf")):
        rel_parts = p.relative_to(corpus_dir).parts
        if any(part in ("_reports", "_cache") for part in rel_parts):
            continue
        if only:
            pattern = only.replace("\\", "/")
            if not (p.match(pattern) or p.name == pattern or pattern in p.as_posix()):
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


def _net_collisions(rep: DocQAReport) -> int:
    """Rendered collisions the translation *introduced*, not the ones the source already had."""
    return max(int(rep.total_rendered_collisions) - int(rep.source_rendered_collisions), 0)


def _net_oob(rep: DocQAReport) -> int:
    return max(int(rep.total_width_oob) - int(rep.source_width_oob), 0)


def _is_regressed(a: DocQAReport, b: DocQAReport) -> bool:
    """Compare on **introduced** defects so a broken source doesn't flag every run.

    A source PDF can already be badly typeset (`sgs_sds_cr_target_en_de_dual_side.pdf`
    carries 1,634 collisions of its own). Counting those against the translation made 22 of
    32 corpus documents look "regressed" no matter what the engine did.
    """
    return (
        b.total_ghost_chars > a.total_ghost_chars
        or _net_collisions(b) > _net_collisions(a)
        or _net_oob(b) > _net_oob(a)
        or b.total_fallback_blocks > a.total_fallback_blocks
        or b.total_overflow_blocks > a.total_overflow_blocks
    )


def _is_improved(a: DocQAReport, b: DocQAReport) -> bool:
    if _is_regressed(a, b):
        return False
    return (
        b.total_ghost_chars < a.total_ghost_chars
        or _net_collisions(b) < _net_collisions(a)
        or _net_oob(b) < _net_oob(a)
        or b.total_fallback_blocks < a.total_fallback_blocks
        or b.total_overflow_blocks < a.total_overflow_blocks
        or b.total_layout_overlaps < a.total_layout_overlaps
        or b.min_font_scale > a.min_font_scale + 0.01
    )


def _page_is_issue(ma: Optional[PageQAMetrics], mb: Optional[PageQAMetrics]) -> bool:
    """Page-level triage: absolute defects on B, or B worse than A on any tracked metric."""
    if mb is None:
        return False
    if any(int(getattr(mb, k, 0) or 0) > 0 for k in _ABS_ISSUE_KEYS):
        return True
    if ma is None:
        return int(mb.overflow_blocks or 0) > 0
    return (
        int(mb.ghost_chars) > int(ma.ghost_chars)
        or int(mb.rendered_glyph_collisions) > int(ma.rendered_glyph_collisions)
        or int(mb.width_oob_blocks) > int(ma.width_oob_blocks)
        or int(mb.overflow_blocks) > int(ma.overflow_blocks)
        or int(mb.fallback_blocks) > int(ma.fallback_blocks)
        or int(mb.layout_box_overlaps) > int(ma.layout_box_overlaps)
    )


def _block_rows(page_ir: PageIR, text_cap: int = 400) -> list[dict[str, Any]]:
    """Flatten block-level IR into compact rows for the HTML detail table."""
    rows: list[dict[str, Any]] = []
    for blk in page_ir.blocks:
        tr = blk.typeset_result
        rows.append(
            {
                "id": blk.id,
                "type": blk.block_type,
                "order": blk.reading_order,
                "src_text": (blk.src_text or "")[:text_cap],
                "dst_text": (blk.dst_text or "")[:text_cap],
                "src_bbox": [round(float(v), 1) for v in (blk.src_bbox or [])],
                "layout_bbox": [round(float(v), 1) for v in (blk.layout_bbox or [])],
                "font_size": round(float(tr.fitted_font_size), 2) if tr is not None else None,
                "escape": (tr.escape if tr is not None else None),
                "warnings": list(blk.warnings or []),
                "locked": bool(blk.locked),
                "base_locked": bool(blk.base_locked),
            }
        )
    return rows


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
    tm_path: Optional[Path] = None,
    cache_mode: str = "reuse",
) -> tuple[DocQAReport, IRDocument, float]:
    if ws_arm_dir.exists():
        shutil.rmtree(ws_arm_dir, ignore_errors=True)
    shutil.copytree(ws_base, ws_arm_dir)
    if shared_cache.is_file():
        shutil.copy2(shared_cache, ws_arm_dir / "tx_cache.json")

    engine = FidelPDFEngine()
    prov = build_provider(provider_name=provider_name, target_lang=lang, model=model)
    t0 = time.perf_counter()
    with _patched_env(env_overrides):
        engine.translate_lang(
            ws_arm_dir,
            lang,
            prov,
            user_glossary=glossary,
            tm_path=tm_path,
            cache_mode=cache_mode,
        )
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
    debug_bundle: bool,
    images: str = "all",
    dump_ir: str = "issue",
) -> list[dict[str, Any]]:
    """Export per-page triage assets.

    Only pages inside the evaluated range produce images/IR; out-of-range pages are reported as
    `evaluated: False` so the report never disguises an unparsed page as a clean one.
    """
    img_dir = out_dir / "images"
    qa_a_map = {m.page_index: m for m in rep_a.pages}
    qa_b_map = {m.page_index: m for m in rep_b.pages}
    evaluated = set(qa_b_map) | set(qa_a_map)
    views: list[dict[str, Any]] = []
    pages_a = {p.page_index: p for p in ir_a.pages}
    pages_b = {p.page_index: p for p in ir_b.pages}

    for pidx in sorted(set(pages_b) | set(pages_a)):
        pb = pages_b.get(pidx)
        pa = pages_a.get(pidx)
        if pidx not in evaluated:
            views.append(
                {
                    "page_index": pidx,
                    "evaluated": False,
                    "issue": False,
                    "route_channel": None,
                    "metrics": None,
                    "note": "该页不在 --max-pages / manifest.pages 范围内，未解析未渲染",
                    "src_png": None,
                    "a_png": None,
                    "b_png": None,
                    "block_details": [],
                }
            )
            continue

        mb = qa_b_map.get(pidx)
        ma = qa_a_map.get(pidx)
        page_issue = _page_is_issue(ma, mb)
        want_images = images == "all" or (images == "issue" and page_issue)
        want_ir = dump_ir == "all" or (dump_ir == "issue" and page_issue)

        src_rel = a_rel = b_rel = None
        src_png = b""
        if want_images:
            img_dir.mkdir(parents=True, exist_ok=True)
            src_png = render_page_png(pdf_path, pidx, scale=1.2)
            a_png = render_page_png(out_a, pidx, scale=1.2)
            b_png = render_page_png(out_b, pidx, scale=1.2)
            f_src = img_dir / f"{stem}_p{pidx + 1}_src.png"
            f_a = img_dir / f"{stem}_p{pidx + 1}_a.png"
            f_b = img_dir / f"{stem}_p{pidx + 1}_b.png"
            f_src.write_bytes(src_png)
            f_a.write_bytes(a_png)
            f_b.write_bytes(b_png)
            src_rel, a_rel, b_rel = (f"images/{f_src.name}", f"images/{f_a.name}", f"images/{f_b.name}")

        block_details: list[dict[str, Any]] = []
        if debug_bundle and want_ir and pb is not None:
            dbg = out_dir / "debug" / f"{stem}_p{pidx + 1}"
            dbg.mkdir(parents=True, exist_ok=True)
            (dbg / "ir_b.json").write_text(pb.model_dump_json(indent=2), encoding="utf-8")
            if not src_png:
                src_png = render_page_png(pdf_path, pidx, scale=1.2)
            render_debug_overlay(src_png, pb, dbg / "overlay_b.png")
            if pa is not None:
                (dbg / "ir_a.json").write_text(pa.model_dump_json(indent=2), encoding="utf-8")
                render_debug_overlay(src_png, pa, dbg / "overlay_a.png")

        if want_ir and pb is not None:
            block_details = _block_rows(pb)

        metrics = (
            {
                "ghost_chars": mb.ghost_chars,
                "rendered_glyph_collisions": mb.rendered_glyph_collisions,
                "width_oob_blocks": mb.width_oob_blocks,
                "overflow_blocks": mb.overflow_blocks,
                "fallback_blocks": mb.fallback_blocks,
                "layout_box_overlaps": mb.layout_box_overlaps,
                "min_font_scale": mb.min_font_scale,
                "blocks_total": mb.blocks_total,
                "blocks_unlocked": mb.blocks_unlocked,
            }
            if mb is not None
            else None
        )
        views.append(
            {
                "page_index": pidx,
                "evaluated": True,
                "issue": bool(page_issue),
                "route_channel": mb.route_channel if mb is not None else None,
                "metrics": metrics,
                "note": (
                    f"B: ghost={mb.ghost_chars} col={mb.rendered_glyph_collisions} "
                    f"oob={mb.width_oob_blocks} ov={mb.overflow_blocks} min_s={mb.min_font_scale:.2f}"
                    if mb is not None
                    else ""
                ),
                "src_png": src_rel,
                "a_png": a_rel,
                "b_png": b_rel,
                "block_details": block_details,
            }
        )
    return views


def _print_summary(results: list[dict[str, Any]], label_a: str, label_b: str, errors: list[dict[str, Any]]) -> None:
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
    if errors:
        console.print(f"[yellow]失败样本 {len(errors)} 个（详见报告顶部面板）[/yellow]")
        for e in errors:
            console.print(f"  [yellow]{e['rel_path']}[/yellow] @ {e['stage']}: {e['error_type']}: {e['message'][:160]}")


def _git_rev() -> Optional[str]:
    try:
        out = subprocess.run(
            ["git", "-C", str(_REPO_ROOT), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return out.stdout.strip() or None
    except Exception:
        return None


def _file_md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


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
    images: str = "all",
    dump_ir: str = "issue",
    keep_workspace: Optional[Path] = None,
    only: Optional[str] = None,
    tm_path: Any = _TM_UNSET,
    cache_mode: str = "reuse",
) -> dict[str, Any]:
    """Run Arm A vs Arm B across all PDFs in `corpus_dir` and write summary + HTML report.

    A single broken PDF never aborts the batch: failures land in `summary["errors"]`, the rest of
    the corpus keeps running, and the report is still produced.
    """
    pdfs = _discover_pdfs(corpus_dir, only=only)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    report_dir = out_dir or (corpus_dir / "_reports" / stamp)
    env_a = dict(DEFAULT_ARM_A_ENV, **(arm_a_env or {}))
    env_b = dict(DEFAULT_ARM_B_ENV, **(arm_b_env or {}))
    label_a = ", ".join(f"{k}={v}" for k, v in env_a.items())
    label_b = ", ".join(f"{k}={v}" for k, v in env_b.items())
    meta = {
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "provider": provider,
        "model": model,
        "arm_a_label": label_a,
        "arm_b_label": label_b,
        "arm_a_env": env_a,
        "arm_b_env": env_b,
        "git_rev": _git_rev(),
        "pages_spec": "全部" if max_pages <= 0 else f"1-{max_pages}",
        "images": images,
        "dump_ir": dump_ir,
        "env_snapshot": {k: v for k, v in os.environ.items() if k.startswith("FIDELPDF_")},
        "corpus": {
            "root": str(corpus_dir),
            "search_root": str(_REPO_ROOT),
            "corpus_exists": corpus_dir.exists(),
        },
    }
    if not pdfs:
        print(f"[ab_benchmark] No PDFs found under {corpus_dir}. Drop test PDFs into corpus/01_*..05_* and re-run.")
        return {"meta": meta, "results": [], "errors": [], "regressed": 0, "out_dir": str(report_dir)}

    manifest = _load_manifest(corpus_dir)
    shared_cache = corpus_dir / "_cache" / "tx_cache.json"
    if tm_path is _TM_UNSET:
        eff_tm: Optional[Path] = Path("corpus/_cache/tm.sqlite") if provider == "openai" else None
    elif tm_path is None:
        eff_tm = None
    else:
        eff_tm = Path(tm_path)
    pdf_dir = report_dir / "pdfs"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    engine = FidelPDFEngine()

    for doc_idx, pdf_path in enumerate(pdfs, start=1):
        rel_path = pdf_path.relative_to(corpus_dir).as_posix()
        cfg = manifest.get(rel_path) or manifest.get(pdf_path.name) or {}
        eff_lang = str(cfg.get("lang") or lang)
        eff_preset = str(cfg.get("preset") or preset)
        eff_pages = cfg.get("pages") or (f"1-{max_pages}" if max_pages > 0 else None)
        glossary = cfg.get("glossary") if isinstance(cfg.get("glossary"), dict) else None
        stem = _safe_stem(rel_path[:-4] if rel_path.lower().endswith(".pdf") else rel_path)
        stage = "init"
        t_doc = time.perf_counter()
        print(f"[ab_benchmark] ({doc_idx}/{len(pdfs)}) {rel_path} pages={eff_pages or 'all'}", flush=True)

        try:
            with contextlib.ExitStack() as stack:
                if keep_workspace is not None:
                    root = Path(keep_workspace) / stem
                    root.mkdir(parents=True, exist_ok=True)
                    tmp_path = root
                else:
                    tmp_path = Path(stack.enter_context(tempfile.TemporaryDirectory()))
                ws_base = tmp_path / "base"

                stage = "parse"
                t0 = time.perf_counter()
                engine.parse(pdf_path, ws_base, src_lang="auto", preset=eff_preset, pages_spec=eff_pages)
                parse_sec = round(time.perf_counter() - t0, 3)

                out_a = pdf_dir / f"{stem}__armA.pdf"
                out_b = pdf_dir / f"{stem}__armB.pdf"
                stage = "arm_a"
                rep_a, ir_a, sec_a = _run_arm(
                    pdf_path,
                    ws_base,
                    tmp_path / "arm_a",
                    out_a,
                    eff_lang,
                    provider,
                    model,
                    glossary,
                    env_a,
                    shared_cache,
                    tm_path=eff_tm,
                    cache_mode=cache_mode,
                )
                stage = "arm_b"
                rep_b, ir_b, sec_b = _run_arm(
                    pdf_path,
                    ws_base,
                    tmp_path / "arm_b",
                    out_b,
                    eff_lang,
                    provider,
                    model,
                    glossary,
                    env_b,
                    shared_cache,
                    tm_path=eff_tm,
                    cache_mode=cache_mode,
                )
                rep_a.parse_seconds = rep_b.parse_seconds = parse_sec
                rep_a.parse_sec_per_page = round(parse_sec / max(rep_a.pages_evaluated, 1), 4)
                rep_b.parse_sec_per_page = round(parse_sec / max(rep_b.pages_evaluated, 1), 4)

                regressed = _is_regressed(rep_a, rep_b)
                improved = _is_improved(rep_a, rep_b)
                stage = "export"
                views = _export_page_assets(
                    pdf_path,
                    out_a,
                    out_b,
                    ir_a,
                    ir_b,
                    rep_a,
                    rep_b,
                    report_dir,
                    stem,
                    debug_bundle,
                    images=images,
                    dump_ir=dump_ir,
                )

            results.append(
                {
                    "rel_path": rel_path,
                    "lang": eff_lang,
                    "a": rep_a.model_dump(),
                    "b": rep_b.model_dump(),
                    "translation_stats_a": ir_a.doc_meta.translation_stats,
                    "translation_stats_b": ir_b.doc_meta.translation_stats,
                    "render_sec_a": round(sec_a, 3),
                    "render_sec_b": round(sec_b, 3),
                    "total_sec": round(time.perf_counter() - t_doc, 3),
                    "regressed": regressed,
                    "improved": improved,
                    "page_views": views,
                }
            )
        except Exception as exc:  # noqa: BLE001 - batch must survive any single-document failure
            errors.append(
                {
                    "rel_path": rel_path,
                    "stage": stage,
                    "error_type": type(exc).__name__,
                    "message": str(exc),
                    "traceback_tail": "".join(traceback.format_exc().splitlines(keepends=True)[-12:]),
                }
            )
            print(f"[ab_benchmark] !! FAILED {rel_path} @ {stage}: {type(exc).__name__}: {exc}", flush=True)
            continue

    report_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "meta": meta,
        "results": results,
        "errors": errors,
        "regressed": sum(1 for r in results if r["regressed"]),
        "improved": sum(1 for r in results if r["improved"]),
        "failed": len(errors),
        "corpus_files": [
            {
                "rel_path": p.relative_to(corpus_dir).as_posix(),
                "bytes": p.stat().st_size,
                "md5": _file_md5(p),
            }
            for p in pdfs
        ],
    }
    (report_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    build_ab_html_report(results, meta, report_dir / "report.html", errors=errors)
    _print_summary(results, label_a, label_b, errors)
    print(f"\nReport written to: {report_dir / 'report.html'}")
    return {**summary, "out_dir": str(report_dir)}


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Run A/B translation & layout benchmark on a PDF corpus.")
    ap.add_argument("--corpus", type=Path, default=Path("corpus"))
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--lang", default="zh")
    ap.add_argument("--preset", default="general")
    ap.add_argument("--max-pages", type=int, default=3, help="0 = 全部页")
    ap.add_argument("--provider", choices=("mock", "openai"), default="mock")
    ap.add_argument("--model", default=None)
    ap.add_argument(
        "--tm",
        default=None,
        help="SQLite TM path (default corpus/_cache/tm.sqlite for openai; 'none' disables)",
    )
    ap.add_argument("--cache-mode", choices=("reuse", "replay", "strict"), default="reuse")
    ap.add_argument("--arm-a-env", action="append", default=[])
    ap.add_argument("--arm-b-env", action="append", default=[])
    ap.add_argument("--debug-bundle", action="store_true", help="异常页落 IR JSON + bbox 叠加图")
    ap.add_argument("--images", choices=("all", "issue", "none"), default="all", help="三联图导出策略")
    ap.add_argument("--dump-ir", choices=("all", "issue", "none"), default="issue", help="IR/block 明细导出策略")
    ap.add_argument("--keep-workspace", type=Path, default=None, help="保留每份文档 workspace 到此目录")
    ap.add_argument("--only", default=None, help="只跑匹配的样本（子串或 glob）")
    ap.add_argument("--fail-on-regression", action="store_true")
    ap.add_argument("--fail-on-error", action="store_true", help="有失败样本时返回非零（CI 门禁用）")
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
        images=args.images,
        dump_ir=args.dump_ir,
        keep_workspace=args.keep_workspace,
        only=args.only,
        tm_path=_resolve_tm_path(args.tm, args.provider),
        cache_mode=args.cache_mode,
    )
    if args.fail_on_regression and summary["regressed"] > 0:
        return 1
    if args.fail_on_error and summary.get("failed", 0) > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
