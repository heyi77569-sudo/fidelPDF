"""Typer CLI for FidelPDF."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Optional

import typer
import uvicorn
from rich.console import Console
from rich.table import Table

from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.passes.pass0_gatekeeper import run_pass0_gatekeeper
from fidelpdf.passes.pass1_preflight import run_pass1_preflight
from fidelpdf.pipeline import FidelPDFEngine, build_provider, parse_page_range
from fidelpdf.qa_gate import DocQAReport, evaluate_rendered_pdf

app = typer.Typer(name="fidelpdf", help="Zero-AGPL surgical PDF translation engine & workbench")
console = Console()


def _resolve_tm_path(tm_arg: Optional[str], provider: str) -> Optional[Path]:
    raw = (tm_arg or "").strip()
    if raw.lower() in ("none", "off", "0"):
        return None
    if raw:
        return Path(raw)
    return Path("corpus/_cache/tm.sqlite") if provider == "openai" else None


@app.command()
def inspect(
    input_pdf: Path = typer.Argument(..., exists=True, readable=True),
    pages: Optional[str] = typer.Option(None, "--pages", help="1-based page range, e.g. 1-5"),
    as_json: bool = typer.Option(False, "--json", help="Print machine-readable JSON"),
) -> None:
    """Run Pass 0 Gatekeeper + Pass 1 PreFlightRouter triage on a PDF."""
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        ws = JobWorkspace(tmp)
        doc_pf, outlines, page_count = run_pass0_gatekeeper(input_pdf, ws)
        target = parse_page_range(pages, page_count)
        results = run_pass1_preflight(str(ws.source_ref_path), target_pages=target)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    if as_json:
        payload = {
            "page_count": page_count,
            "elapsed_ms": round(elapsed_ms, 2),
            "outlines_count": len(outlines),
            "doc_preflight": doc_pf.model_dump(),
            "pages": [{"page_index": i, **pf.model_dump()} for i, (pf, _, _, _, _) in enumerate(results)],
        }
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    tbl = Table(title=f"PreFlight Report ({input_pdf.name}, {page_count}p in {elapsed_ms:.1f}ms)")
    tbl.add_column("Page")
    tbl.add_column("Type")
    tbl.add_column("Channel")
    tbl.add_column("VisChars", justify="right")
    tbl.add_column("ImgCov", justify="right")
    tbl.add_column("Warnings")
    for idx, (pf, _, _, _, _) in enumerate(results):
        tbl.add_row(
            str(idx + 1),
            pf.page_type,
            pf.route_channel,
            str(pf.metrics.visible_non_ws_chars),
            f"{pf.metrics.max_image_coverage:.2f}",
            ",".join(pf.warnings) or "-",
        )
    console.print(tbl)


@app.command()
def translate(
    input_pdf: Path = typer.Argument(..., exists=True, readable=True),
    src: str = typer.Option("auto", "--src", help="Source language"),
    dst: str = typer.Option("zh", "--dst", help="Target language(s), comma-separated e.g. zh,de"),
    preset: str = typer.Option("general", "--preset"),
    mode: str = typer.Option("mono", "--mode", help="mono | dual_side | dual_alt"),
    glossary: Optional[Path] = typer.Option(None, "--glossary"),
    pages: Optional[str] = typer.Option(None, "--pages"),
    slice_only: bool = typer.Option(False, "--slice-only"),
    keep_artifacts: Optional[Path] = typer.Option(None, "--keep-artifacts"),
    provider: str = typer.Option("openai", "--provider", help="openai | mock"),
    model: Optional[str] = typer.Option(None, "--model"),
    tm: Optional[str] = typer.Option(
        None, "--tm", help="SQLite TM path (default corpus/_cache/tm.sqlite for openai; 'none' disables)"
    ),
    cache_mode: str = typer.Option("reuse", "--cache-mode", help="reuse | replay | strict"),
    output: Optional[Path] = typer.Option(None, "-o", "--output"),
) -> None:
    """Translate a PDF via the 9-pass surgical pipeline."""
    user_gloss = json.loads(glossary.read_text(encoding="utf-8")) if glossary else None
    langs = [x.strip() for x in dst.split(",") if x.strip()]
    eff_tm = _resolve_tm_path(tm, provider)
    engine = FidelPDFEngine()

    def _run(ws_dir: Path) -> None:
        t0 = time.perf_counter()
        engine.parse(input_pdf, ws_dir, src_lang=src, preset=preset, pages_spec=pages)
        t_parse = time.perf_counter() - t0
        for lang in langs:
            prov = build_provider(provider_name=provider, target_lang=lang, model=model)
            engine.translate_lang(
                ws_dir, lang, prov, user_glossary=user_gloss, tm_path=eff_tm, cache_mode=cache_mode
            )
            if output and len(langs) == 1:
                out_p = output
            elif output:
                out_p = output.with_name(f"{output.stem}_{lang}{output.suffix}")
            else:
                out_p = input_pdf.with_name(f"{input_pdf.stem}_{lang}.pdf")
            res = engine.render(ws_dir, lang, out_p, mode=mode, slice_only=slice_only)
            console.print(f"[green]OK[/green] {lang} -> {res} (parse {t_parse:.2f}s)")

    if keep_artifacts:
        _run(keep_artifacts)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            _run(Path(tmp))


@app.command()
def render(
    workspace: Path = typer.Option(..., "--workspace", exists=True),
    lang: str = typer.Option("zh", "--lang"),
    mode: str = typer.Option("mono", "--mode"),
    slice_only: bool = typer.Option(False, "--slice-only"),
    output: Path = typer.Option(..., "-o", "--output"),
) -> None:
    """Re-render output PDF directly from workspace clean_base + ir_{lang}.json."""
    out = FidelPDFEngine().render(workspace, lang, output, mode=mode, slice_only=slice_only)
    console.print(f"[green]Rendered[/green] {out}")


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port"),
    workspace_root: Path = typer.Option(Path("./workspace"), "--workspace-root"),
) -> None:
    """Start local FastAPI + Dual-Column Web Workbench."""
    from fidelpdf.server.app import create_app

    fastapi_app = create_app(workspace_root=workspace_root)
    uvicorn.run(fastapi_app, host=host, port=port)


@app.command()
def qa(
    target: Path = typer.Argument(..., exists=True, help="Single PDF or directory of PDFs"),
    langs: str = typer.Option("zh,de", "--langs", help="Comma-separated target languages"),
    max_pages: int = typer.Option(4, "--max-pages", help="Max pages per PDF to evaluate (0=all)"),
    provider: str = typer.Option("mock", "--provider", help="mock | openai"),
    model: Optional[str] = typer.Option(None, "--model"),
    tm: Optional[str] = typer.Option(
        None, "--tm", help="SQLite TM path (default corpus/_cache/tm.sqlite for openai; 'none' disables)"
    ),
    cache_mode: str = typer.Option("reuse", "--cache-mode", help="reuse | replay | strict"),
    json_out: Optional[Path] = typer.Option(None, "--json-out", help="Write JSON report"),
    strict: bool = typer.Option(False, "--strict", help="Fail exit code on any collision/OOB"),
    max_size_ratio: float = typer.Option(
        0.0, "--max-size-ratio", help="Fail when output/source byte ratio exceeds this (0=off)"
    ),
    max_parse_sec_per_page: float = typer.Option(
        0.0, "--max-parse-sec-per-page", help="Fail when parse seconds/page exceeds this (0=off)"
    ),
) -> None:
    """Run automated QA regression gate across a PDF or golden corpus directory."""
    pdfs = sorted(target.rglob("*.pdf")) if target.is_dir() else [target]
    if not pdfs:
        console.print(f"[red]No PDFs found under {target}[/red]")
        raise typer.Exit(code=1)
    lang_list = [x.strip() for x in langs.split(",") if x.strip()]
    pages_spec = f"1-{max_pages}" if max_pages > 0 else None
    eff_tm = _resolve_tm_path(tm, provider)
    engine = FidelPDFEngine()
    reports: list[DocQAReport] = []

    for pdf_path in pdfs:
        with tempfile.TemporaryDirectory() as tmp:
            ws_dir = Path(tmp)
            ws = JobWorkspace(ws_dir)
            t0 = time.perf_counter()
            engine.parse(pdf_path, ws_dir, src_lang="auto", pages_spec=pages_spec)
            parse_seconds = time.perf_counter() - t0
            for lang in lang_list:
                prov = build_provider(provider_name=provider, target_lang=lang, model=model)
                ir = engine.translate_lang(ws_dir, lang, prov, tm_path=eff_tm, cache_mode=cache_mode)
                out_pdf = ws_dir / f"qa_{lang}.pdf"
                engine.render(ws_dir, lang, out_pdf, mode="mono")
                rep = evaluate_rendered_pdf(pdf_path, ws.active_clean_base_path(ir), out_pdf, ir)
                rep.pdf_name = pdf_path.name
                rep.parse_seconds = round(parse_seconds, 3)
                # Derive the per-page figure from the *rounded* total so a consumer that recomputes
                # one column from the other always lands on exactly the reported value.
                rep.parse_sec_per_page = round(rep.parse_seconds / max(rep.pages_evaluated, 1), 4)
                reports.append(rep)

    tbl = Table(title=f"FidelPDF QA Report ({len(pdfs)} PDFs, langs={','.join(lang_list)})")
    for col, just in (
        ("PDF", "left"),
        ("Lang", "left"),
        ("Pages", "right"),
        ("Ghosts", "right"),
        ("BoxOv", "right"),
        ("RenCol", "right"),
        ("WidthOOB", "right"),
        ("Overflow", "right"),
        ("Fallback", "right"),
        ("MinScale", "right"),
        ("SizeRatio", "right"),
        ("Parse/p", "right"),
    ):
        tbl.add_column(col, justify=just)  # type: ignore[arg-type]

    failed = False
    for r in reports:
        if r.total_ghost_chars > 0 or r.total_fallback_blocks > 0 or r.total_tofu_glyphs > 0 or (strict and not r.passed):
            failed = True
        if strict and max_size_ratio > 0.0 and r.size_ratio > max_size_ratio:
            failed = True
        if strict and max_parse_sec_per_page > 0.0 and r.parse_sec_per_page > max_parse_sec_per_page:
            failed = True
        tbl.add_row(
            r.pdf_name[:32],
            r.lang,
            str(r.pages_evaluated),
            str(r.total_ghost_chars),
            str(r.total_layout_overlaps),
            str(r.total_rendered_collisions),
            str(r.total_width_oob),
            str(r.total_overflow_blocks),
            str(r.total_fallback_blocks),
            f"{r.min_font_scale:.2f}",
            f"{r.size_ratio:.3f}",
            f"{r.parse_sec_per_page:.3f}",
        )
    console.print(tbl)

    if json_out:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        payload = [r.model_dump() for r in reports]
        json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    if failed:
        raise typer.Exit(code=1)
