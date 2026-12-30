"""FidelPDF Portal Showcase Asset Builder & Integrity Auditor.

Manages `corpus/showcase/manifest.json` -> `web/public/seo/<slug>/*.webp`.

Usage:
    # Verify all PDFs, WebPs, and cross-scenario primary cover uniqueness
    .venv/bin/python scripts/build_showcase_assets.py --check

    # Re-render a scenario (e.g. DJI Mavic 4 Pro manual P14 & P65 -> EN/DE/JA)
    .venv/bin/python scripts/build_showcase_assets.py --render --scenario translate-technical-manual

    # Re-render a single sample & target lang using live LLM + TM cache
    .venv/bin/python scripts/build_showcase_assets.py --render --scenario translate-scanned-document --sample scanned_sbi --langs en
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))

import pypdfium2 as pdfium  # noqa: E402
from PIL import Image, ImageDraw, ImageFilter  # noqa: E402

from fidelpdf.config import LLMConfig  # noqa: E402
from fidelpdf.passes.pass6_translator import OpenAICompatibleProvider  # noqa: E402
from fidelpdf.pipeline import FidelPDFEngine  # noqa: E402
from fidelpdf.qa_gate import evaluate_rendered_pdf  # noqa: E402


def _load_manifest(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _render_pdf_page_webp(
    pdf_path: Path,
    page_index_0: int,
    out_webp: Path,
    *,
    target_width_px: int = 1280,
    quality: int = 88,
    method: int = 6,
) -> tuple[int, int]:
    out_webp.parent.mkdir(parents=True, exist_ok=True)
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        page = doc[page_index_0]
        w_pt, _h_pt = page.get_size()
        scale = max(1.5, min(4.0, float(target_width_px) / max(float(w_pt), 1.0)))
        bmp = page.render(scale=scale)
        try:
            img = bmp.to_pil().convert("RGB")
            img.save(out_webp, format="WEBP", quality=quality, method=method)
            return img.size
        finally:
            bmp.close()
    finally:
        doc.close()


def _apply_redactions_to_image(
    img_path: Path,
    redactions: list[dict[str, Any]],
    *,
    lang_key: str = "src",
    quality: int = 88,
    method: int = 6,
) -> int:
    """Apply clean, repeatable privacy masks (dark pill bars or frosted mosaic) onto a showcase WebP."""
    if not redactions or not img_path.is_file():
        return 0
    im = Image.open(img_path).convert("RGB")
    w, h = im.size
    draw = ImageDraw.Draw(im)
    applied = 0
    for rule in redactions:
        by_lang = rule.get("by_lang") or {}
        frac = by_lang.get(lang_key) or rule.get("bbox_frac")
        if not frac or len(frac) != 4:
            continue
        x0 = max(0, int(round(frac[0] * w)))
        y0 = max(0, int(round(frac[1] * h)))
        x1 = min(w, int(round(frac[2] * w)))
        y1 = min(h, int(round(frac[3] * h)))
        if x1 <= x0 + 2 or y1 <= y0 + 2:
            continue
        style = str(rule.get("style", "bar")).lower()
        if style == "mosaic":
            region = im.crop((x0, y0, x1, y1))
            rw, rh = region.size
            cell = max(8, min(14, min(rw, rh) // 8))
            small = region.resize((max(2, rw // cell), max(2, rh // cell)), Image.Resampling.BILINEAR)
            mosaic = small.resize((rw, rh), Image.Resampling.NEAREST).filter(ImageFilter.GaussianBlur(radius=1.8))
            im.paste(mosaic, (x0, y0))
        else:
            radius = max(3, min(8, (y1 - y0) // 4))
            draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=(29, 29, 31))
        applied += 1
    if applied:
        im.save(img_path, format="WEBP", quality=quality, method=method)
    return applied


def apply_manifest_redactions(
    manifest_path: Path,
    *,
    scenario_filter: str | None = None,
    sample_filter: str | None = None,
) -> int:
    data = _load_manifest(manifest_path)
    defaults = data.get("render_defaults") or {}
    quality = int(defaults.get("webp_quality", 88))
    method = int(defaults.get("webp_method", 6))
    sample_set = {x.strip() for x in sample_filter.split(",") if x.strip()} if sample_filter else None
    total_files = 0
    for sc in data.get("scenarios", []):
        slug = sc["slug"]
        if scenario_filter and slug != scenario_filter:
            continue
        for smp in sc.get("samples", []):
            if sample_set and smp["id"] not in sample_set:
                continue
            redactions = smp.get("redactions") or []
            if not redactions:
                continue
            n_src = _apply_redactions_to_image(_REPO_ROOT / smp["src_webp"], redactions, lang_key="src", quality=quality, method=method)
            print(f"  [REDACT] {slug}/{smp['id']}:src -> {smp['src_webp']} ({n_src} masks)")
            total_files += 1
            for lang, rec in (smp.get("renders") or {}).items():
                n_dst = _apply_redactions_to_image(_REPO_ROOT / rec["dst_webp"], redactions, lang_key=lang, quality=quality, method=method)
                print(f"  [REDACT] {slug}/{smp['id']}:{lang} -> {rec['dst_webp']} ({n_dst} masks)")
                total_files += 1
    print(f"Redaction complete: {total_files} showcase WebP file(s) masked.")
    return 0


def check_assets(manifest_path: Path) -> int:
    data = _load_manifest(manifest_path)
    errors: list[str] = []
    primary_srcs: dict[str, str] = {}
    pdf_count = 0
    webp_count = 0

    for sc in data.get("scenarios", []):
        slug = sc["slug"]
        folder = _REPO_ROOT / sc["folder"]
        if not folder.is_dir():
            errors.append(f"[{slug}] missing scenario folder: {sc['folder']}")
        for smp in sc.get("samples", []):
            sid = smp["id"]
            pdf_p = _REPO_ROOT / smp["source_pdf"]
            pdf_count += 1
            if not pdf_p.is_file():
                errors.append(f"[{slug}/{sid}] missing source PDF: {smp['source_pdf']}")
            src_w = _REPO_ROOT / smp["src_webp"]
            webp_count += 1
            if not src_w.is_file():
                errors.append(f"[{slug}/{sid}] missing src WebP: {smp['src_webp']}")
            if smp.get("primary"):
                prev = primary_srcs.get(smp["src_webp"])
                if prev:
                    errors.append(
                        f"[{slug}/{sid}] DUPLICATE primary cover '{smp['src_webp']}' collides with '{prev}'"
                    )
                primary_srcs[smp["src_webp"]] = f"{slug}/{sid}"
            for lang, rec in (smp.get("renders") or {}).items():
                dst_w = _REPO_ROOT / rec["dst_webp"]
                webp_count += 1
                if not dst_w.is_file():
                    errors.append(f"[{slug}/{sid}:{lang}] missing dst WebP: {rec['dst_webp']}")

    print(
        f"Showcase audit: {len(data.get('scenarios', []))} scenarios, "
        f"{pdf_count} sample entries, {webp_count} WebP refs, {len(errors)} issue(s)."
    )
    for err in errors:
        print(f"  ERROR: {err}")
    return 1 if errors else 0


def render_assets(
    manifest_path: Path,
    *,
    scenario_filter: str | None = None,
    sample_filter: str | None = None,
    langs_filter: set[str] | None = None,
    tm_path: Path | None = None,
    cache_mode: str = "reuse",
) -> int:
    data = _load_manifest(manifest_path)
    defaults = data.get("render_defaults") or {}
    target_w = int(defaults.get("target_width_px", 1280))
    quality = int(defaults.get("webp_quality", 88))
    method = int(defaults.get("webp_method", 6))

    cfg = LLMConfig.from_env()
    provider = OpenAICompatibleProvider(cfg)
    eng = FidelPDFEngine()
    print(f"Using model={cfg.model} base_url={cfg.base_url} tm={tm_path}")

    # Group selected samples by (source_pdf, preset, translate_images, src_lang) to parse each PDF once
    groups: dict[tuple[str, str, bool, str], list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    sample_set = {x.strip() for x in sample_filter.split(",") if x.strip()} if sample_filter else None
    for sc in data.get("scenarios", []):
        slug = sc["slug"]
        if scenario_filter and slug != scenario_filter:
            continue
        preset = sc.get("preset", "general")
        for smp in sc.get("samples", []):
            if sample_set and smp["id"] not in sample_set:
                continue
            key = (
                smp["source_pdf"],
                preset,
                bool(smp.get("translate_images", False)),
                str(smp.get("src_lang") or "auto"),
            )
            groups[key].append((slug, smp))

    if not groups:
        print("No matching showcase samples found.")
        return 1

    for (pdf_rel, preset, translate_images, src_lang), items in groups.items():
        pdf_path = _REPO_ROOT / pdf_rel
        if not pdf_path.is_file():
            print(f"ERROR: Missing PDF {pdf_rel}")
            return 1
        pages = sorted({int(smp["page"]) for _slug, smp in items})
        pages_spec = ",".join(str(p) for p in pages)
        print(f"\n=== Parsing {pdf_rel} (pages={pages_spec}, src={src_lang}, preset={preset}, translate_images={translate_images}) ===")
        with tempfile.TemporaryDirectory() as tmp:
            ws_dir = Path(tmp) / "ws"
            eng.parse(
                pdf_path,
                ws_dir,
                src_lang=src_lang,
                preset=preset,
                pages_spec=pages_spec,
                translate_images=translate_images,
            )
            # Render src WebP for each sample
            for slug, smp in items:
                p_idx = int(smp["page"]) - 1
                src_out = _REPO_ROOT / smp["src_webp"]
                sz = _render_pdf_page_webp(
                    ws_dir / "source_ref.pdf", p_idx, src_out, target_width_px=target_w, quality=quality, method=method
                )
                if smp.get("redactions"):
                    _apply_redactions_to_image(src_out, smp["redactions"], lang_key="src", quality=quality, method=method)
                print(f"  [SRC] {slug}/{smp['id']} P{smp['page']} -> {smp['src_webp']} ({sz[0]}x{sz[1]})")

            # Collect all needed target languages across these samples
            all_langs = sorted(
                {
                    lang
                    for _slug, smp in items
                    for lang in (smp.get("renders") or {}).keys()
                    if not langs_filter or lang in langs_filter
                }
            )
            for lang in all_langs:
                print(f"  Translating -> {lang} ...")
                ir_doc = asyncio.run(
                    eng.translate_lang_async(
                        ws_dir,
                        lang,
                        provider,
                        tm_path=tm_path,
                        cache_mode=cache_mode,
                        enable_tier4_shorten=True,
                    )
                )
                ts = ir_doc.doc_meta.translation_stats or {}
                if ts.get("circuit_broken") or ts.get("last_error"):
                    print(f"  ERROR [{lang}] translation failed: {ts.get('last_error') or 'circuit_broken'}")
                    return 2
                out_pdf = Path(tmp) / f"out_{lang}.pdf"
                eng.render(ws_dir, lang, out_pdf, mode="mono", slice_only=False)
                eval_idxs = [int(smp["page"]) - 1 for _slug, smp in items if lang in (smp.get("renders") or {})]
                rep = evaluate_rendered_pdf(
                    ws_dir / "source_ref.pdf", ws_dir / "clean_base.pdf", out_pdf, ir_doc, sorted(set(eval_idxs))
                )
                print(
                    f"  [QA {lang}] col={max(rep.total_rendered_collisions - rep.source_rendered_collisions, 0)} "
                    f"ov={rep.total_overflow_blocks} ghost={rep.total_ghost_chars} "
                    f"tofu={rep.total_tofu_glyphs} wrong_script={rep.total_wrong_script_blocks}"
                )
                for slug, smp in items:
                    rec = (smp.get("renders") or {}).get(lang)
                    if not rec:
                        continue
                    p_idx = int(smp["page"]) - 1
                    dst_out = _REPO_ROOT / rec["dst_webp"]
                    sz = _render_pdf_page_webp(
                        out_pdf, p_idx, dst_out, target_width_px=target_w, quality=quality, method=method
                    )
                    if smp.get("redactions"):
                        _apply_redactions_to_image(dst_out, smp["redactions"], lang_key=lang, quality=quality, method=method)
                    print(f"  [DST] {slug}/{smp['id']}:{lang} -> {rec['dst_webp']} ({sz[0]}x{sz[1]})")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="FidelPDF showcase PDF asset manager & renderer")
    ap.add_argument("--manifest", type=Path, default=Path("corpus/showcase/manifest.json"))
    ap.add_argument("--check", action="store_true", help="Verify PDFs, WebPs, and zero duplicate covers")
    ap.add_argument("--render", action="store_true", help="Render selected showcase samples via FidelPDFEngine")
    ap.add_argument("--redact", action="store_true", help="Apply manifest privacy redactions to existing WebPs")
    ap.add_argument("--scenario", default=None, help="Filter by scenario slug")
    ap.add_argument("--sample", default=None, help="Filter by sample id")
    ap.add_argument("--langs", default=None, help="Comma-separated target language codes (e.g. en,de,ja)")
    ap.add_argument("--tm", type=Path, default=Path("corpus/_cache/tm.sqlite"))
    ap.add_argument("--cache-mode", choices=("reuse", "refresh", "off"), default="reuse")
    args = ap.parse_args(argv)

    manifest_path = args.manifest if args.manifest.is_absolute() else _REPO_ROOT / args.manifest
    if args.render:
        langs = {x.strip() for x in args.langs.split(",") if x.strip()} if args.langs else None
        rc = render_assets(
            manifest_path,
            scenario_filter=args.scenario,
            sample_filter=args.sample,
            langs_filter=langs,
            tm_path=args.tm if args.tm.is_file() or args.cache_mode != "off" else None,
            cache_mode=args.cache_mode,
        )
        if rc != 0:
            return rc
    if args.redact:
        rc = apply_manifest_redactions(
            manifest_path,
            scenario_filter=args.scenario,
            sample_filter=args.sample,
        )
        if rc != 0:
            return rc
    if args.check or (not args.render and not args.redact):
        return check_assets(manifest_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
