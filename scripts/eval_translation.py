"""CLI for FidelPDF automated translation quality evaluation (L1 + L2 + L3 + HTML report)."""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import inspect
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))

from rich.console import Console  # noqa: E402
from rich.table import Table  # noqa: E402

from fidelpdf.eval_quality import (  # noqa: E402
    build_quality_html_report,
    evaluate_ir_translation_quality,
    judge_pairwise_blind,
    judge_single_run,
)
from fidelpdf.ir.schema import IRDocument  # noqa: E402
from fidelpdf.ir.workspace import JobWorkspace  # noqa: E402
from fidelpdf.pipeline import FidelPDFEngine, build_provider  # noqa: E402
from fidelpdf.qa_gate import evaluate_rendered_pdf  # noqa: E402

DEFAULT_TM_PATH = "corpus/_cache/tm.sqlite"


def _load_ir(path: Path) -> IRDocument:
    return IRDocument.model_validate_json(path.read_text(encoding="utf-8"))


def _resolve_tm_path(raw_tm: Optional[str], provider: str) -> Optional[Path]:
    if raw_tm is not None:
        norm = raw_tm.strip().lower()
        if norm in ("", "none", "off", "0"):
            return None
        return Path(raw_tm)
    if provider == "openai":
        return Path(DEFAULT_TM_PATH)
    return None


def _build_translate_kwargs(
    engine: FidelPDFEngine,
    tm_path: Optional[Path],
    cache_mode: Optional[str],
) -> dict[str, Any]:
    sig = inspect.signature(engine.translate_lang)
    params = sig.parameters
    kwargs: dict[str, Any] = {}
    if "tm_path" in params and tm_path is not None:
        kwargs["tm_path"] = tm_path
    if "cache_mode" in params and cache_mode is not None:
        kwargs["cache_mode"] = cache_mode
    return kwargs


def _collect_ir_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    if target.is_dir():
        found = sorted(target.rglob("ir_*.json"))
        return [p for p in found if p.is_file()]
    return []


def _collect_pdfs(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    if target.is_dir():
        return sorted(p for p in target.glob("*.pdf") if p.is_file())
    return []


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Evaluate FidelPDF translation quality (L1 render QA + L2 deterministic + L3 LLM judge)."
    )
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--ir", type=Path, help="Single ir_*.json file or directory containing ir_*.json files.")
    mode.add_argument("--compare-ir", nargs=2, type=Path, metavar=("IR_A", "IR_B"), help="Compare two IR JSON files.")
    mode.add_argument("--pdf", type=Path, help="PDF file or directory to translate and evaluate.")

    p.add_argument("--lang", default="zh", help="Target language code (default: zh).")
    p.add_argument("--provider", choices=("mock", "openai"), default="mock", help="Translation provider for --pdf mode.")
    p.add_argument("--model", default=None, help="Model override for run A (--pdf mode).")
    p.add_argument("--model-b", default=None, help="Optional second model for A/B comparison (--pdf mode).")
    p.add_argument("--max-pages", type=int, default=3, help="Max pages to parse per PDF (0 = all pages, default: 3).")
    p.add_argument("--tm", default=None, help="Translation memory sqlite path (use none/off/0 to disable).")
    p.add_argument("--cache-mode", choices=("reuse", "replay", "strict"), default="reuse", help="TM cache mode.")

    p.add_argument("--judge", action="store_true", help="Enable L3 LLM-as-a-Judge evaluation.")
    p.add_argument("--judge-model", default=None, help="Model override for L3 LLM judge.")
    p.add_argument("--judge-samples", type=int, default=16, help="Max stratified blocks to judge (default: 16).")
    p.add_argument("--seed", type=int, default=42, help="Sampling & shuffle seed (default: 42).")
    p.add_argument("--out", type=Path, default=None, help="Output directory for eval_summary.json & eval_report.html.")
    return p


def _make_judge_provider(args: argparse.Namespace, target_lang: str) -> Any:
    return build_provider(
        provider_name="openai",
        target_lang=target_lang,
        model=args.judge_model,
    )


def _eval_ir_mode(args: argparse.Namespace) -> list[dict[str, Any]]:
    ir_files = _collect_ir_files(args.ir)
    if not ir_files:
        raise SystemExit(f"No ir_*.json files found at: {args.ir}")
    docs: list[dict[str, Any]] = []
    for path in ir_files:
        ir = _load_ir(path)
        l2 = evaluate_ir_translation_quality(ir).model_dump()
        judge_data: Optional[dict[str, Any]] = None
        if args.judge:
            jp = _make_judge_provider(args, ir.doc_meta.target_lang or args.lang)
            judge_data = asyncio.run(
                judge_single_run(ir, jp, max_samples=args.judge_samples, seed=args.seed)
            ).model_dump()
        docs.append({"name": path.name, "ir_path": str(path), "l2": l2, "judge": judge_data})
    return docs


def _eval_compare_mode(args: argparse.Namespace) -> list[dict[str, Any]]:
    ir_a_path, ir_b_path = args.compare_ir
    ir_a = _load_ir(ir_a_path)
    ir_b = _load_ir(ir_b_path)
    l2_a = evaluate_ir_translation_quality(ir_a).model_dump()
    l2_b = evaluate_ir_translation_quality(ir_b).model_dump()
    judge_data: Optional[dict[str, Any]] = None
    if args.judge:
        jp = _make_judge_provider(args, ir_a.doc_meta.target_lang or ir_b.doc_meta.target_lang or args.lang)
        judge_data = asyncio.run(
            judge_pairwise_blind(ir_a, ir_b, jp, max_samples=args.judge_samples, seed=args.seed)
        ).model_dump()
    return [
        {
            "name": f"{ir_a_path.name} vs {ir_b_path.name}",
            "ir_a_path": str(ir_a_path),
            "ir_b_path": str(ir_b_path),
            "l2": l2_a,
            "l2_b": l2_b,
            "judge": judge_data,
        }
    ]


def _eval_pdf_mode(args: argparse.Namespace, out_dir: Path) -> list[dict[str, Any]]:
    pdfs = _collect_pdfs(args.pdf)
    if not pdfs:
        raise SystemExit(f"No PDF files found at: {args.pdf}")
    engine = FidelPDFEngine()
    pages_spec = f"1-{args.max_pages}" if args.max_pages and args.max_pages > 0 else None
    tm_path = _resolve_tm_path(args.tm, args.provider)
    tx_kwargs = _build_translate_kwargs(engine, tm_path, args.cache_mode)
    docs: list[dict[str, Any]] = []

    for pdf_path in pdfs:
        with tempfile.TemporaryDirectory(prefix="fidel_eval_") as tmp:
            tmp_dir = Path(tmp)
            ws_a = tmp_dir / "ws_a"
            engine.parse(pdf_path, ws_a, pages_spec=pages_spec)
            prov_a = build_provider(args.provider, target_lang=args.lang, model=args.model)
            ir_a = engine.translate_lang(ws_a, args.lang, prov_a, **tx_kwargs)
            out_pdf_a = tmp_dir / f"{pdf_path.stem}_a_{args.lang}.pdf"
            engine.render(ws_a, args.lang, out_pdf_a)
            ws_a_obj = JobWorkspace(ws_a)
            l1_a = evaluate_rendered_pdf(
                ws_a_obj.source_ref_path,
                ws_a_obj.active_clean_base_path(ir_a),
                out_pdf_a,
                ir_a,
            ).model_dump()
            l2_a = evaluate_ir_translation_quality(ir_a).model_dump()

            l2_b: Optional[dict[str, Any]] = None
            l1_b: Optional[dict[str, Any]] = None
            ir_b: Optional[IRDocument] = None
            if args.model_b:
                ws_b = tmp_dir / "ws_b"
                shutil.copytree(ws_a, ws_b, ignore=shutil.ignore_patterns("ir_*.json", "tx_cache.json"))
                prov_b = build_provider(args.provider, target_lang=args.lang, model=args.model_b)
                ir_b = engine.translate_lang(ws_b, args.lang, prov_b, **tx_kwargs)
                out_pdf_b = tmp_dir / f"{pdf_path.stem}_b_{args.lang}.pdf"
                engine.render(ws_b, args.lang, out_pdf_b)
                ws_b_obj = JobWorkspace(ws_b)
                l1_b = evaluate_rendered_pdf(
                    ws_b_obj.source_ref_path,
                    ws_b_obj.active_clean_base_path(ir_b),
                    out_pdf_b,
                    ir_b,
                ).model_dump()
                l2_b = evaluate_ir_translation_quality(ir_b).model_dump()

            judge_data: Optional[dict[str, Any]] = None
            if args.judge:
                jp = _make_judge_provider(args, args.lang)
                if ir_b is not None:
                    judge_data = asyncio.run(
                        judge_pairwise_blind(ir_a, ir_b, jp, max_samples=args.judge_samples, seed=args.seed)
                    ).model_dump()
                else:
                    judge_data = asyncio.run(
                        judge_single_run(ir_a, jp, max_samples=args.judge_samples, seed=args.seed)
                    ).model_dump()

            docs.append(
                {
                    "name": pdf_path.name,
                    "pdf_path": str(pdf_path),
                    "l1": l1_a,
                    "l1_b": l1_b,
                    "l2": l2_a,
                    "l2_b": l2_b,
                    "judge": judge_data,
                }
            )
    return docs


def _print_summary(console: Console, docs: list[dict[str, Any]], mode: str) -> None:
    table = Table(title=f"FidelPDF Translation Quality ({mode})")
    table.add_column("Document", style="cyan")
    table.add_column("Score", justify="right")
    table.add_column("Trans", justify="right")
    table.add_column("Fallback", justify="right")
    table.add_column("Echo", justify="right")
    table.add_column("Leak", justify="right")
    table.add_column("KEEP", justify="right")
    table.add_column("Num", justify="right")
    table.add_column("Glossary", justify="right")
    table.add_column("Judge", justify="right")
    for doc in docs:
        l2 = doc["l2"]
        l2_b = doc.get("l2_b")
        judge = doc.get("judge")
        score_str = f"{l2['composite_score']:.2f}"
        if l2_b is not None:
            diff = l2_b["composite_score"] - l2["composite_score"]
            score_str += f" vs {l2_b['composite_score']:.2f} ({diff:+.2f})"
        judge_str = "-"
        if judge:
            if "a_wins" in judge:
                judge_str = f"A:{judge['a_wins']} B:{judge['b_wins']} T:{judge['ties']}"
            else:
                judge_str = f"{judge['overall_mean']:.2f}/5"
        table.add_row(
            doc["name"],
            score_str,
            f"{l2['translated_blocks']}/{l2['translatable_blocks']}",
            str(l2["fallback_count"]),
            str(l2["echo_count"]),
            str(l2["source_leak_count"]),
            f"{l2['keep_token_fidelity'] * 100:.1f}%",
            f"{l2['numeric_fidelity'] * 100:.1f}%",
            f"{l2['glossary_adherence'] * 100:.1f}%",
            judge_str,
        )
    console.print(table)


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = args.out or Path("corpus/_reports") / f"eval_{ts}"
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.ir is not None:
        mode = "ir"
        docs = _eval_ir_mode(args)
    elif args.compare_ir is not None:
        mode = "compare-ir"
        docs = _eval_compare_mode(args)
    else:
        mode = "pdf"
        docs = _eval_pdf_mode(args, out_dir)

    report_data: dict[str, Any] = {
        "title": "FidelPDF Translation Quality Report",
        "mode": mode,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "documents": docs,
    }
    summary_path = out_dir / "eval_summary.json"
    html_path = out_dir / "eval_report.html"
    summary_path.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8")
    build_quality_html_report(report_data, html_path)

    console = Console()
    _print_summary(console, docs, mode)
    console.print(f"[green]Summary JSON:[/green] {summary_path}")
    console.print(f"[green]HTML Report:[/green]  {html_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
