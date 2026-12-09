"""Wave 3 W3-3: Golden QA benchmark gate over six deterministic synthetic documents.

Each scenario exercises a different stress axis of the 9-pass pipeline and then asserts the G4
budgets: zero ghost glyphs, zero layout-box overlaps, zero width overflow, zero translation
fallbacks, a sane byte-size ratio, and a bounded parse time per page for pure-vector pages.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

import numpy as np
import pikepdf
import pytest
from PIL import Image, ImageDraw, ImageFont
from typer.testing import CliRunner

from fidelpdf.cli import app
from fidelpdf.fonts.resolver import resolve_font
from fidelpdf.passes.pass6_translator import MockTranslatorProvider
from fidelpdf.pipeline import FidelPDFEngine
from fidelpdf.qa_gate import evaluate_rendered_pdf


def _helvetica(pdf: pikepdf.Pdf) -> pikepdf.Dictionary:
    return pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type1"),
                "/BaseFont": pikepdf.Name("/Helvetica"),
                "/Encoding": pikepdf.Name("/WinAnsiEncoding"),
            }
        )
    )


def _vector_page(pdf: pikepdf.Pdf, ops: list[str], size: tuple[float, float] = (595.0, 842.0)) -> None:
    page = pdf.add_blank_page(page_size=size)
    page["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": _helvetica(pdf)})})
    page.Contents = pdf.make_stream(("\n".join(ops) + "\n").encode("ascii"))


def _scanned_pdf(path: Path, img: Image.Image, size: tuple[float, float] = (595.0, 842.0)) -> Path:
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=size)
    xobj = pdf.make_stream(img.tobytes())
    xobj["/Type"] = pikepdf.Name("/XObject")
    xobj["/Subtype"] = pikepdf.Name("/Image")
    xobj["/Width"] = img.width
    xobj["/Height"] = img.height
    xobj["/ColorSpace"] = pikepdf.Name("/DeviceRGB")
    xobj["/BitsPerComponent"] = 8
    page["/Resources"] = pikepdf.Dictionary({"/XObject": pikepdf.Dictionary({"/Im0": xobj})})
    page.Contents = pdf.make_stream(f"q {size[0]} 0 0 {size[1]} 0 0 cm /Im0 Do Q\n".encode("ascii"))
    pdf.save(path)
    return path


# --------------------------------------------------------------------------------------
# Scenario builders (one per Golden case)
# --------------------------------------------------------------------------------------


def _golden_two_column_with_math(tmp_path: Path) -> Path:
    """① Two columns, one display-math fragment and one bordered block."""
    out = tmp_path / "g1_two_col_math.pdf"
    pdf = pikepdf.new()
    ops = [
        "BT /F1 17 Tf 50 790 Td (Quarterly Measurement Report) Tj ET",
        # Left column
        "BT /F1 10 Tf 50 750 Td (Left column first measured value is stable) Tj ET",
        "BT /F1 10 Tf 50 735 Td (Left column second measured value is also stable) Tj ET",
        "BT /F1 10 Tf 50 720 Td (Left column third line closes the paragraph) Tj ET",
        # Right column
        "BT /F1 10 Tf 320 750 Td (Right column reports the tolerance band) Tj ET",
        "BT /F1 10 Tf 320 735 Td (Right column also reports the sampling rate) Tj ET",
        "BT /F1 10 Tf 320 720 Td (Right column notes the reference standard) Tj ET",
        # Display math band
        "BT /F1 12 Tf 50 660 Td (E = m c squared holds for every sample) Tj ET",
        # Bordered note block
        "0.7 w 50 560 495 60 re S",
        "BT /F1 9 Tf 62 585 Td (Note: all values are reported in SI units.) Tj ET",
    ]
    _vector_page(pdf, ops)
    pdf.save(out)
    return out


def _golden_table_with_underline(tmp_path: Path) -> Path:
    """② Bordered table grid plus an inline fill-in-the-blank underline."""
    out = tmp_path / "g2_table_underline.pdf"
    pdf = pikepdf.new()
    ops = [
        "BT /F1 16 Tf 50 790 Td (Inspection Findings) Tj ET",
        # 2x2 grid
        "0.8 w 50 620 m 540 620 l 50 700 m 540 700 l 50 560 m 540 560 l S",
        "50 560 m 50 700 l 260 560 m 260 700 l 540 560 m 540 700 l S",
        "BT /F1 10 Tf 62 670 Td (Sample identifier) Tj ET",
        "BT /F1 10 Tf 272 670 Td (Batch reference number) Tj ET",
        "BT /F1 10 Tf 62 600 Td (Operator initials) Tj ET",
        "BT /F1 10 Tf 272 600 Td (Supervisor initials) Tj ET",
        # Inline underline inside a prose line
        "BT /F1 10 Tf 50 500 Td (The measured deviation stays within) Tj ET",
        "0.6 w 250 494 m 430 494 l S",
        "BT /F1 10 Tf 436 500 Td (of the declared tolerance.) Tj ET",
    ]
    _vector_page(pdf, ops)
    pdf.save(out)
    return out


def _golden_rotated_media_box(tmp_path: Path) -> Path:
    """③ Non-zero MediaBox origin plus a 90-degree /Rotate page."""
    out = tmp_path / "g3_rotated_origin.pdf"
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(600.0, 800.0))
    page["/MediaBox"] = pikepdf.Array([20.0, 30.0, 620.0, 830.0])
    page["/CropBox"] = pikepdf.Array([20.0, 30.0, 620.0, 830.0])
    page["/Rotate"] = 90
    page["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": _helvetica(pdf)})})
    ops = [
        "BT /F1 16 Tf 60 760 Td (Rotated Landscape Certificate) Tj ET",
        "BT /F1 11 Tf 60 720 Td (Issued under the visual top-left coordinate contract) Tj ET",
        "BT /F1 11 Tf 60 700 Td (Every glyph is placed after CropBox and Rotate are applied) Tj ET",
    ]
    page.Contents = pdf.make_stream(("\n".join(ops) + "\n").encode("ascii"))
    pdf.save(out)
    return out


def _golden_flow_link(tmp_path: Path) -> Path:
    """④ Two pages whose last/first blocks form a cross-page flow link."""
    out = tmp_path / "g4_flow_link.pdf"
    pdf = pikepdf.new()
    continued = (
        "The continuation paragraph begins on the previous page and it is deliberately long "
        "enough that the pipeline keeps it as one flowing paragraph spanning the page boundary."
    )
    _vector_page(
        pdf,
        [
            "BT /F1 15 Tf 50 790 Td (Continuity Of Evidence) Tj ET",
            "BT /F1 10 Tf 50 740 Td (The first body paragraph introduces the subject matter of the) Tj ET",
            "BT /F1 10 Tf 50 725 Td (report and states the applicable regulatory basis.) Tj ET",
            "BT /F1 10 Tf 50 690 Td (Page one ends with a sentence that visibly continues onto) Tj ET",
            "BT /F1 10 Tf 50 675 Td (the following page without any intervening heading.) Tj ET",
        ],
    )
    _vector_page(
        pdf,
        [
            f"BT /F1 10 Tf 50 780 Td ({continued[:74]}) Tj ET",
            f"BT /F1 10 Tf 50 765 Td ({continued[74:148]}) Tj ET",
            "BT /F1 10 Tf 50 730 Td (The report closes with the signature block below.) Tj ET",
        ],
    )
    pdf.save(out)
    return out


def _golden_red_seal_scan(tmp_path: Path) -> Path:
    """⑤ Raster scan carrying a red circular chop pressed over printed body text."""
    img = Image.new("RGB", (1190, 1684), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    spec = resolve_font("sans", False, False, "Sealed Agreement Body")
    font = ImageFont.truetype(spec.path, 34)
    draw.text((100, 220), "This agreement is executed by both parties.", fill=(0, 0, 0), font=font)
    draw.text((100, 285), "Sealed and delivered in the presence of witnesses.", fill=(0, 0, 0), font=font)

    cx, cy, r = 620, 470, 130
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(198, 24, 34), width=15)
    draw.ellipse([cx - r + 32, cy - r + 32, cx + r - 32, cy + r - 32], outline=(198, 24, 34), width=5)
    for ang in range(0, 360, 45):
        rad = math.radians(ang)
        draw.line(
            [
                (cx + 18 * math.cos(rad), cy + 18 * math.sin(rad)),
                (cx + 68 * math.cos(rad), cy + 68 * math.sin(rad)),
            ],
            fill=(198, 24, 34),
            width=8,
        )
    return _scanned_pdf(tmp_path / "g5_seal_scan.pdf", img)


def _golden_photo_scan(tmp_path: Path) -> Path:
    """⑥ Phone photo: 3-degree tilt plus a strong top-left shadow gradient."""
    base = Image.new("RGB", (1190, 1684), (255, 255, 255))
    draw = ImageDraw.Draw(base)
    spec = resolve_font("sans", False, False, "Handheld Capture Body Line")
    font = ImageFont.truetype(spec.path, 30)
    for i in range(12):
        draw.text(
            (90, 150 + i * 92),
            f"Capture line {i + 1}: measured values remain within tolerance.",
            fill=(15, 15, 15),
            font=font,
        )
    tilted = base.rotate(-3.0, resample=Image.BICUBIC, fillcolor=(255, 255, 255), expand=False)

    arr = np.asarray(tilted).astype(np.float32)
    h, w = arr.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    shadow = 1.0 - 0.42 * np.clip(1.0 - (xx / w + yy / h) * 0.5, 0.0, 1.0) ** 1.6
    photo = np.clip(arr * shadow[:, :, None], 0.0, 255.0).astype(np.uint8)
    return _scanned_pdf(tmp_path / "g6_photo_scan.pdf", Image.fromarray(photo))


GOLDEN_BUILDERS = {
    "two_column_math": _golden_two_column_with_math,
    "table_underline": _golden_table_with_underline,
    "rotated_media_box": _golden_rotated_media_box,
    "flow_link": _golden_flow_link,
    "red_seal_scan": _golden_red_seal_scan,
    "photo_scan": _golden_photo_scan,
}

PURE_VECTOR = {"two_column_math", "table_underline", "rotated_media_box", "flow_link"}


@pytest.mark.parametrize("scenario", sorted(GOLDEN_BUILDERS))
def test_golden_scenarios_pass_qa_gate(scenario: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every synthetic Golden document must clear the G4 budget with zero regressions."""
    monkeypatch.setenv("FIDELPDF_VISION_LAYOUT", "0")
    monkeypatch.setenv("FIDELPDF_VISION_OCR", "1")

    src = GOLDEN_BUILDERS[scenario](tmp_path)
    ws_dir = tmp_path / f"ws_{scenario}"
    engine = FidelPDFEngine()

    t0 = time.perf_counter()
    engine.parse(src, ws_dir, src_lang="en")
    parse_seconds = time.perf_counter() - t0

    ir = engine.translate_lang(ws_dir, "zh", MockTranslatorProvider("zh"))
    out_pdf = tmp_path / f"{scenario}_zh.pdf"
    engine.render(ws_dir, "zh", out_pdf, mode="mono")

    rep = evaluate_rendered_pdf(src, ws_dir / "clean_base.pdf", out_pdf, ir)
    rep.parse_seconds = round(parse_seconds, 3)
    rep.parse_sec_per_page = round(parse_seconds / max(rep.pages_evaluated, 1), 4)

    assert rep.pages_evaluated >= 1, scenario
    assert rep.total_ghost_chars == 0, f"{scenario}: {rep.total_ghost_chars} ghost glyphs remain"
    assert rep.total_layout_overlaps == 0, f"{scenario}: {rep.total_layout_overlaps} layout overlaps"
    assert rep.total_width_oob == 0, f"{scenario}: {rep.total_width_oob} width-out-of-bounds blocks"
    assert rep.total_fallback_blocks == 0, f"{scenario}: {rep.total_fallback_blocks} fallback blocks"
    assert rep.size_ratio > 0.0, f"{scenario}: size_ratio not populated"
    assert rep.source_size_bytes > 0 and rep.output_size_bytes > 0, scenario
    if scenario in PURE_VECTOR:
        assert rep.parse_sec_per_page <= 1.0, f"{scenario}: {rep.parse_sec_per_page:.3f}s/page"


def test_golden_corpus_directory_qa_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`fidelpdf qa` over a Golden directory emits size/time telemetry and honours --strict budgets."""
    monkeypatch.setenv("FIDELPDF_VISION_LAYOUT", "0")
    corpus = tmp_path / "golden"
    corpus.mkdir()
    for name in ("two_column_math", "table_underline"):
        GOLDEN_BUILDERS[name](corpus)

    runner = CliRunner()
    json_out = tmp_path / "golden_qa.json"
    res = runner.invoke(
        app,
        [
            "qa",
            str(corpus),
            "--langs",
            "zh",
            "--max-pages",
            "2",
            "--provider",
            "mock",
            "--json-out",
            str(json_out),
            "--strict",
            "--max-size-ratio",
            "50.0",
            "--max-parse-sec-per-page",
            "120.0",
        ],
        env={"COLUMNS": "240"},
    )
    assert res.exit_code == 0, res.output
    loaded = json.loads(json_out.read_text(encoding="utf-8"))
    assert len(loaded) == 2
    for row in loaded:
        assert row["source_size_bytes"] > 0
        assert row["output_size_bytes"] > 0
        assert row["size_ratio"] > 0.0
        assert row["parse_seconds"] > 0.0
        assert row["parse_sec_per_page"] > 0.0
        assert row["total_ghost_chars"] == 0
        assert row["total_fallback_blocks"] == 0
    # Both budget columns are rendered by the rich table when the terminal is wide enough.
    assert "SizeRatio" in res.output and "Parse/p" in res.output, res.output[:400]


def test_golden_cli_strict_budget_violation_exits_nonzero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A deliberately impossible --max-parse-sec-per-page budget must fail the gate."""
    monkeypatch.setenv("FIDELPDF_VISION_LAYOUT", "0")
    src = _golden_two_column_with_math(tmp_path)
    runner = CliRunner()
    res = runner.invoke(
        app,
        [
            "qa",
            str(src),
            "--langs",
            "zh",
            "--max-pages",
            "1",
            "--provider",
            "mock",
            "--strict",
            "--max-parse-sec-per-page",
            "0.00001",
        ],
    )
    assert res.exit_code == 1, res.output
