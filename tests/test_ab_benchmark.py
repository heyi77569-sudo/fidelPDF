"""Tests for the E1 A/B benchmark runner and corpus scaffolding."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pikepdf

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from fidelpdf.ir.schema import BlockIR, BlockStyle, PageIR, PagePreflight, TypesetResult  # noqa: E402
from scripts._ab_html import render_debug_overlay  # noqa: E402
from scripts.ab_benchmark import _safe_stem, main, run_ab  # noqa: E402


def _make_sample_pdf(path: Path) -> Path:
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(595.0, 842.0))
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
                "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
            }
        )
    )
    page["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
    ops = [
        "BT /F1 14 Tf 50 760 Td (Quarterly Engineering Summary) Tj ET",
        "BT /F1 10 Tf 50 720 Td (This paragraph tests A/B legacy vs global layout scoring.) Tj ET",
    ]
    page.Contents = pdf.make_stream(("\n".join(ops) + "\n").encode("ascii"))
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.save(path)
    return path


def test_ab_benchmark_empty_corpus_is_graceful(tmp_path: Path) -> None:
    empty_corpus = tmp_path / "corpus"
    empty_corpus.mkdir()
    res = run_ab(empty_corpus, out_dir=tmp_path / "out", provider="mock")
    assert res["results"] == []
    assert res["regressed"] == 0
    assert main(["--corpus", str(empty_corpus), "--provider", "mock"]) == 0


def test_ab_benchmark_generates_report_and_pdfs(tmp_path: Path) -> None:
    corpus_dir = tmp_path / "corpus"
    _make_sample_pdf(corpus_dir / "01_tables_reports" / "sample.pdf")
    out_dir = tmp_path / "report_out"

    summary = run_ab(
        corpus_dir,
        out_dir=out_dir,
        lang="zh",
        max_pages=1,
        provider="mock",
        debug_bundle=True,
    )

    assert len(summary["results"]) == 1
    row = summary["results"][0]
    assert row["a"]["scale_groups"] == 0
    assert row["b"]["scale_groups"] >= 1

    summary_json = out_dir / "summary.json"
    report_html = out_dir / "report.html"
    assert summary_json.is_file()
    assert report_html.is_file()
    parsed = json.loads(summary_json.read_text(encoding="utf-8"))
    assert len(parsed["results"]) == 1

    stem = _safe_stem("01_tables_reports/sample")
    assert (out_dir / "pdfs" / f"{stem}__armA.pdf").is_file()
    assert (out_dir / "pdfs" / f"{stem}__armB.pdf").is_file()
    assert (out_dir / "images" / f"{stem}_p1_src.png").is_file()
    assert (out_dir / "images" / f"{stem}_p1_a.png").is_file()
    assert (out_dir / "images" / f"{stem}_p1_b.png").is_file()
    html_text = report_html.read_text(encoding="utf-8")
    assert "FidelPDF A/B 对比评测报告" in html_text
    assert f"images/{stem}_p1_b.png" in html_text


def test_debug_overlay_draws_png(tmp_path: Path) -> None:
    pdf_path = _make_sample_pdf(tmp_path / "sample.pdf")
    from fidelpdf.pdfium_guard import render_page_png

    src_png = render_page_png(pdf_path, 0, scale=1.0)
    page_ir = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[
            BlockIR(
                id="b1",
                src_bbox=[50.0, 70.0, 300.0, 90.0],
                layout_bbox=[50.0, 70.0, 300.0, 90.0],
                src_text="Summary",
                style=BlockStyle(font_size=12.0),
                typeset_result=TypesetResult(fitted_font_size=12.0, fitted_line_height=1.2, lines=["Summary"]),
            )
        ],
    )
    out_png = tmp_path / "overlay.png"
    render_debug_overlay(src_png, page_ir, out_png)
    assert out_png.is_file() and out_png.stat().st_size > 100


def test_regression_uses_introduced_defects_not_source_defects() -> None:
    """源稿自身就坏（SGS 双语 SDS 源稿 1,634 处碰撞）不能算翻译退化。

    否则 32 份语料里 22 份永远判退化，门禁失去意义。
    """
    from fidelpdf.qa_gate import DocQAReport
    from scripts.ab_benchmark import _is_improved, _is_regressed

    def _rep(col: int, src_col: int, oob: int = 0, src_oob: int = 0) -> DocQAReport:
        return DocQAReport(
            pdf_name="x.pdf",
            lang="zh",
            total_rendered_collisions=col,
            source_rendered_collisions=src_col,
            total_width_oob=oob,
            source_width_oob=src_oob,
        )

    # B 的绝对碰撞更高，但净增为 0（源稿更高）-> 不算退化
    a = _rep(col=600, src_col=600)
    b = _rep(col=700, src_col=1634)
    assert not _is_regressed(a, b)
    assert _is_improved(a, b) is False  # 净增都是 0，也没有改善

    # 真正的净增才判退化
    a2 = _rep(col=600, src_col=0)
    b2 = _rep(col=700, src_col=0)
    assert _is_regressed(a2, b2)

    # 越界同理
    a3 = _rep(col=0, src_col=0, oob=5, src_oob=40)
    b3 = _rep(col=0, src_col=0, oob=10, src_oob=40)
    assert not _is_regressed(a3, b3)


def test_source_baseline_is_recorded_in_report() -> None:
    """DocQAReport 必须携带源稿基线，A/B 才能算净增。"""
    from fidelpdf.qa_gate import DocQAReport

    rep = DocQAReport(pdf_name="x.pdf", lang="zh")
    assert hasattr(rep, "source_rendered_collisions")
    assert hasattr(rep, "source_width_oob")
