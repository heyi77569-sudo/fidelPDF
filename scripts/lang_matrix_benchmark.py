"""代表语种翻译矩阵回归（Lang Matrix）：真实 provider 下逐语种验证译文语种、字形覆盖与排版指标。

用法：
    .venv/bin/python scripts/lang_matrix_benchmark.py \
        --corpus corpus --langs zh-TW,en,ja,ko,de,es,ar,ru \
        --docs bitcoin_peer_to_peer_electronic_cash_en.pdf,shandong_city_service_college_transcript_zh.pdf \
        --max-pages 1 --provider openai

检查项（任一失败即该 (样本, 语种) 组合判 FAIL）：
  1. 译文存在：可译 block 的 dst_text 非空
  2. 语种正确：dst_text 命中目标语种字符集（ja→假名/汉字，ko→谚文，ar→阿拉伯，ru→西里尔…）
  3. 未翻译残留：dst_text 与 src_text 完全相同的可译 block 占比（>50% 判未翻译）
  4. 字形覆盖：dst_text 全部码位命中实际嵌入字体 cmap（否则渲染出豆腐块）
  5. 渲染文本：输出 PDF 可提取文本中无 U+FFFD / 私有区字符
  6. 排版指标：ghost / rendered_collisions / width_oob 为 0

报告输出：corpus/_reports/lang_matrix_<ts>/report.html + summary.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
import unicodedata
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

from fidelpdf.fonts.resolver import _verify_glyf_font, resolve_font  # noqa: E402
from fidelpdf.ir.workspace import JobWorkspace  # noqa: E402
from fidelpdf.pdfium_guard import PDFIUM_LOCK  # noqa: E402
from fidelpdf.pipeline import FidelPDFEngine, build_provider  # noqa: E402
from fidelpdf.qa_gate import evaluate_rendered_pdf  # noqa: E402

# 目标语种 -> 该语种必须出现的字符集（命中即视为翻译到位）
_LANG_SCRIPT: dict[str, re.Pattern[str]] = {
    "zh": re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]"),
    "ja": re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]"),
    "ko": re.compile(r"[\uac00-\ud7af\u1100-\u11ff]"),
    "ar": re.compile(r"[\u0600-\u06ff]"),
    "ru": re.compile(r"[\u0400-\u04ff]"),
    "de": re.compile(r"[A-Za-zÄÖÜäöüß]"),
    "es": re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ¿¡]"),
    "fr": re.compile(r"[A-Za-zÀÂÇÉÈÊËÎÏÔÙÛÜŸàâçéèêëîïôùûüÿœæ]"),
    "pt": re.compile(r"[A-Za-zÁÂÃÀÇÉÊÍÓÔÕÚÜáâãàçéêíóôõúü]"),
    "it": re.compile(r"[A-Za-zÀÈÉÌÍÎÒÓÙÚàèéìíîòóùú]"),
    "th": re.compile(r"[\u0e00-\u0e7f]"),
    "hi": re.compile(r"[\u0900-\u097f]"),
    "vi": re.compile(r"[A-Za-zÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚÝàáâãèéêìíòóôõùúýăđĩũơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]"),
    "tr": re.compile(r"[A-Za-zÇĞİÖŞÜçğıöşü]"),
    "id": re.compile(r"[A-Za-z]"),
    "nl": re.compile(r"[A-Za-zÀÁÂÈÉÊËÏÓÔÙÛÜàáâèéêëïóôùûüĳ]"),
    "pl": re.compile(r"[A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż]"),
    "zh-TW": re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]"),
    "en": re.compile(r"[A-Za-z]"),
}

# 无需翻译的 block 类型（纯数字/公式/图形，语种判定应豁免）
_NON_TRANSLATABLE = {"figure", "image", "table_cell_border", "chart"}

_BAD_CP_RANGES = (
    (0xE000, 0xF8FF),  # 私有区
    (0xF0000, 0xFFFFD),
    (0x100000, 0x10FFFD),
)


def _extract_text(pdf_path: Path) -> str:
    chunks: list[str] = []
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            for idx in range(len(doc)):
                page = doc[idx]
                try:
                    tp = page.get_textpage()
                    try:
                        chunks.append(tp.get_text_range())
                    finally:
                        tp.close()
                finally:
                    page.close()
        finally:
            doc.close()
    return "\n".join(chunks)


def _is_bad_cp(cp: int) -> bool:
    if cp == 0xFFFD:
        return True
    return any(lo <= cp <= hi for lo, hi in _BAD_CP_RANGES)


def _translatable_blocks(page_ir: Any) -> list[Any]:
    out = []
    for blk in page_ir.blocks:
        if blk.locked or not (blk.src_text or "").strip():
            continue
        if blk.block_type in _NON_TRANSLATABLE:
            continue
        if not any(ch.isalpha() for ch in blk.src_text):
            continue
        out.append(blk)
    return out


def _pua_set(text: str) -> set[int]:
    return {ord(ch) for ch in text if _is_bad_cp(ord(ch))}


def _check_lang(ir_doc: Any, out_pdf: Path, lang: str, src_pua: set[int] | None = None) -> dict[str, Any]:
    pattern = _LANG_SCRIPT.get(lang) or _LANG_SCRIPT.get(lang.split("-")[0])
    blocks = [b for p in ir_doc.pages for b in _translatable_blocks(p)]
    dst_texts = [(b.dst_text or "").strip() for b in blocks]
    src_texts = [(b.src_text or "").strip() for b in blocks]

    missing = [i for i, t in enumerate(dst_texts) if not t]
    same = [i for i, (s, d) in enumerate(zip(src_texts, dst_texts)) if d and s == d]
    hits = [t for t in dst_texts if t and pattern and pattern.search(t)]
    hit_ratio = round(len(hits) / max(len([t for t in dst_texts if t]), 1), 3)

    # 字形覆盖：用真实嵌入字体判定是否有豆腐块风险
    joined = "".join(dst_texts)
    cps = {ord(ch) for ch in joined if not ch.isspace() and unicodedata.category(ch)[0] not in ("C",)}
    missing_glyphs: list[int] = []
    font_path = None
    if cps:
        spec = resolve_font(text=joined[:2000])
        verified = _verify_glyf_font(spec.path, spec.font_number)
        if verified is not None:
            font_path = spec.path
            missing_glyphs = sorted(cps - set(verified[1]))

    rendered = _extract_text(out_pdf)
    # 源 PDF 自带的私有区码位（数学/符号字体）是原稿既有内容，不是本次翻译引入的豆腐块；
    # 只有「相对源文件新增」的 PUA 才判失败。
    bad_cps = _pua_set(rendered) - (src_pua or set())
    bad_chars = sorted(chr(cp) for cp in bad_cps)

    return {
        "lang": lang,
        "source_lang": getattr(ir_doc.doc_meta, "source_lang", "") or "",
        "blocks_translatable": len(blocks),
        "blocks_empty_dst": len(missing),
        "blocks_identical_src": len(same),
        "lang_hit_ratio": hit_ratio,
        "missing_glyphs": missing_glyphs,
        "missing_glyph_chars": "".join(chr(c) for c in missing_glyphs[:20]),
        "font": (font_path or "").split("/")[-1],
        "rendered_bad_chars": bad_chars,
        "rendered_chars": len(rendered),
        "sample_dst": dst_texts[:3],
    }


def _verdict(row: dict[str, Any], qa: dict[str, Any]) -> tuple[bool, list[str]]:
    fails: list[str] = []
    if row["blocks_translatable"] and row["blocks_empty_dst"] > 0:
        fails.append(f"{row['blocks_empty_dst']} 个 block 无译文")
    if row["lang_hit_ratio"] < 0.5:
        fails.append(f"语种命中率仅 {row['lang_hit_ratio']:.0%}")
    # 源语言 == 目标语言时（如 en PDF 翻 en），译文与原文相同是正确行为，不能算未翻译。
    same_lang = (row.get("source_lang") or "").split("-")[0] == row["lang"].split("-")[0]
    if (
        not same_lang
        and row["blocks_translatable"]
        and row["blocks_identical_src"] / row["blocks_translatable"] > 0.5
    ):
        fails.append(f"{row['blocks_identical_src']}/{row['blocks_translatable']} 个 block 未翻译（同原文）")
    if row["missing_glyphs"]:
        fails.append(f"缺字形 {len(row['missing_glyphs'])} 个：{row['missing_glyph_chars']!r}")
    if row["rendered_bad_chars"]:
        fails.append(f"产出 PDF 含替换/私有区字符：{row['rendered_bad_chars']}")
    for key, label in (
        ("total_ghost_chars", "ghost"),
        ("total_rendered_collisions", "渲染重叠"),
        ("total_width_oob", "越界"),
    ):
        if int(qa.get(key, 0) or 0) > 0:
            fails.append(f"{label}={qa.get(key)}")
    return (not fails), fails


_CSS = """
body{margin:0;padding:24px;background:#0b1120;color:#e2e8f0;font:13px/1.55 Inter,system-ui,"PingFang SC",sans-serif}
h1,h2{margin:0 0 10px}.sub{color:#94a3b8;margin-bottom:18px;font-size:12px}
table{width:100%;border-collapse:collapse;font-size:12px;background:#111827;border-radius:8px;overflow:hidden}
th,td{padding:8px 10px;border-bottom:1px solid rgba(148,163,184,.18);text-align:left;vertical-align:top}
th{background:#0f172a;color:#94a3b8}
.pass{color:#34d399;font-weight:700}.fail{color:#f87171;font-weight:700}
td.num{text-align:right;font-variant-numeric:tabular-nums}
code{background:#1e293b;padding:1px 5px;border-radius:4px}
"""


def _write_report(rows: list[dict[str, Any]], meta: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    trs = "".join(
        "<tr>"
        f"<td>{r['doc']}</td><td><code>{r['lang']}</code></td>"
        f"<td class='num'>{r['blocks_translatable']}</td>"
        f"<td class='num'>{r['blocks_empty_dst']}</td>"
        f"<td class='num'>{r['blocks_identical_src']}</td>"
        f"<td class='num'>{r['lang_hit_ratio']:.0%}</td>"
        f"<td>{r['font']}</td>"
        f"<td class='num'>{len(r['missing_glyphs'])}</td>"
        f"<td class='num'>{r['total_ghost_chars']}/{r['total_rendered_collisions']}/{r['total_width_oob']}</td>"
        f"<td>{r['elapsed_sec']:.1f}s</td>"
        f"<td class={'pass' if r['passed'] else 'fail'}>{'PASS' if r['passed'] else 'FAIL'}</td>"
        f"<td>{'<br>'.join(r['fails'])}</td>"
        "</tr>"
        for r in rows
    )
    n_pass = sum(1 for r in rows if r["passed"])
    html = (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"/>'
        f"<title>代表语种翻译矩阵回归</title><style>{_CSS}</style></head><body>"
        "<h1>代表语种翻译矩阵回归（Lang Matrix）</h1>"
        f'<div class="sub">Provider: <code>{meta["provider"]}</code> · 模型: <code>{meta.get("model") or "-"}</code>'
        f' · 每份样本页数: {meta["max_pages"]} · 生成时间: {meta["generated_at"]}</div>'
        f'<div class="sub">通过 <b class="pass">{n_pass}</b> / {len(rows)} 组合</div>'
        "<table><thead><tr>"
        "<th>样本</th><th>目标语种</th><th>可译块</th><th>空译文</th><th>同原文</th><th>语种命中</th>"
        "<th>嵌入字体</th><th>缺字形</th><th>ghost/重叠/越界</th><th>耗时</th><th>结论</th><th>失败原因</th>"
        f"</tr></thead><tbody>{trs}</tbody></table></body></html>"
    )
    path = out_dir / "report.html"
    path.write_text(html, encoding="utf-8")
    (out_dir / "summary.json").write_text(
        json.dumps({"meta": meta, "results": rows}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return path


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="代表语种翻译矩阵回归")
    ap.add_argument("--corpus", type=Path, default=Path("corpus"))
    ap.add_argument("--langs", default="zh-TW,en,ja,ko,de,es,ar,ru")
    ap.add_argument("--docs", default="", help="逗号分隔的样本文件名；留空=自动挑最小的几份")
    ap.add_argument("--num-docs", type=int, default=2)
    ap.add_argument("--max-pages", type=int, default=1)
    ap.add_argument("--provider", choices=("mock", "openai"), default="openai")
    ap.add_argument("--model", default=None)
    ap.add_argument("--preset", default="general")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    langs = [x.strip() for x in args.langs.split(",") if x.strip()]
    if args.docs:
        names = [x.strip() for x in args.docs.split(",") if x.strip()]
        pdfs = [p for p in args.corpus.rglob("*.pdf") if p.name in names or p.stem in names]
    else:
        all_pdfs = [p for p in args.corpus.rglob("*.pdf") if "_reports" not in p.parts and "_cache" not in p.parts]
        pdfs = sorted(all_pdfs, key=lambda p: p.stat().st_size)[: args.num_docs]
    if not pdfs:
        print("[lang_matrix] no PDFs matched")
        return 2

    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = args.out or (args.corpus / "_reports" / f"lang_matrix_{stamp}")
    out_dir.mkdir(parents=True, exist_ok=True)
    engine = FidelPDFEngine()
    console = Console()
    rows: list[dict[str, Any]] = []
    src_pua_cache: dict[str, set[int]] = {}

    for pdf_path in pdfs:
        for lang in langs:
            t0 = time.perf_counter()
            ws = out_dir / "ws" / f"{pdf_path.stem}__{lang}"
            print(f"[lang_matrix] {pdf_path.name} -> {lang}", flush=True)
            try:
                engine.parse(pdf_path, ws, src_lang="auto", preset=args.preset, pages_spec=f"1-{args.max_pages}")
                prov = build_provider(provider_name=args.provider, target_lang=lang, model=args.model)
                engine.translate_lang(ws, lang, prov)
                out_pdf = out_dir / "pdfs" / f"{pdf_path.stem}__{lang}.pdf"
                out_pdf.parent.mkdir(parents=True, exist_ok=True)
                engine.render(ws, lang, out_pdf, mode="mono")

                job_ws = JobWorkspace(ws)
                ir = job_ws.load_lang_ir(lang)
                rep = evaluate_rendered_pdf(pdf_path, job_ws.active_clean_base_path(ir), out_pdf, ir)
                if pdf_path.name not in src_pua_cache:
                    src_pua_cache[pdf_path.name] = _pua_set(_extract_text(pdf_path))
                row = _check_lang(ir, out_pdf, lang, src_pua=src_pua_cache[pdf_path.name])
                row.update(rep.model_dump(include={
                    "total_ghost_chars", "total_rendered_collisions", "total_width_oob",
                    "total_overflow_blocks", "total_fallback_blocks", "min_font_scale",
                }))
                row["doc"] = pdf_path.name
                row["elapsed_sec"] = round(time.perf_counter() - t0, 1)
                ok, fails = _verdict(row, row)
                row["passed"], row["fails"] = ok, fails
                rows.append(row)
            except Exception as exc:  # noqa: BLE001 - 单语种失败不能中断整个矩阵
                rows.append(
                    {
                        "doc": pdf_path.name,
                        "lang": lang,
                        "blocks_translatable": 0,
                        "blocks_empty_dst": 0,
                        "blocks_identical_src": 0,
                        "lang_hit_ratio": 0.0,
                        "missing_glyphs": [],
                        "missing_glyph_chars": "",
                        "font": "",
                        "rendered_bad_chars": [],
                        "rendered_chars": 0,
                        "sample_dst": [],
                        "total_ghost_chars": 0,
                        "total_rendered_collisions": 0,
                        "total_width_oob": 0,
                        "elapsed_sec": round(time.perf_counter() - t0, 1),
                        "passed": False,
                        "fails": [f"{type(exc).__name__}: {exc}"],
                    }
                )

    meta = {
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "provider": args.provider,
        "model": args.model,
        "max_pages": args.max_pages,
        "langs": langs,
    }
    report = _write_report(rows, meta, out_dir)

    tbl = Table(title="代表语种翻译矩阵")
    for col in ("样本", "语种", "可译块", "空译文", "同原文", "命中", "缺字形", "结论"):
        tbl.add_column(col)
    for r in rows:
        tbl.add_row(
            r["doc"][:30],
            r["lang"],
            str(r["blocks_translatable"]),
            str(r["blocks_empty_dst"]),
            str(r["blocks_identical_src"]),
            f"{r['lang_hit_ratio']:.0%}",
            str(len(r["missing_glyphs"])),
            "[green]PASS[/green]" if r["passed"] else "[red]FAIL[/red]",
        )
    console.print(tbl)
    print(f"\nReport: {report}")
    return 0 if all(r["passed"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
