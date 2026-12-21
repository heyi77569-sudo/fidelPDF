"""Programmatic PDF test fixtures for FidelPDF regression tests."""

from __future__ import annotations

from pathlib import Path
import pikepdf
import pytest

from fidelpdf.fonts.embedder import subset_and_embed_font
from fidelpdf.fonts.resolver import resolve_font


def _std_helvetica(pdf: pikepdf.Pdf) -> pikepdf.Dictionary:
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


def _dummy_image_xobj(pdf: pikepdf.Pdf, w: int = 200, h: int = 200) -> pikepdf.Stream:
    raw = bytes([200, 220, 240] * (w * h))
    img = pdf.make_stream(raw)
    img["/Type"] = pikepdf.Name("/XObject")
    img["/Subtype"] = pikepdf.Name("/Image")
    img["/Width"] = w
    img["/Height"] = h
    img["/ColorSpace"] = pikepdf.Name("/DeviceRGB")
    img["/BitsPerComponent"] = 8
    return img


@pytest.fixture(autouse=True)
def _isolate_tm_cache_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent local .env FIDELPDF_TM_PATH from leaking real/stale SQLite cache into unit tests."""
    monkeypatch.setenv("FIDELPDF_TM_PATH", "off")


@pytest.fixture
def make_sample_pdf(tmp_path: Path):
    def _builder(name: str = "sample.pdf") -> Path:
        out = tmp_path / name
        pdf = pikepdf.new()
        font = _std_helvetica(pdf)

        # Page 0: Title + two paragraphs + outline bookmark
        p0 = pdf.add_blank_page(page_size=(595, 842))
        p0["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
        stream = (
            b"BT /F1 18 Tf 50 780 Td (XR-900 Industrial Manual) Tj ET\n"
            b"BT /F1 11 Tf 50 720 Td (Operating temperature -40C to +85C at $1,250.50 USD.) Tj ET\n"
            b"BT /F1 11 Tf 50 700 Td (Certified CE and RoHS compliant. Visit https://example.com) Tj ET\n"
        )
        p0.Contents = pdf.make_stream(stream)
        with pdf.open_outline() as outline:
            outline.root.append(pikepdf.OutlineItem("1. Overview", 0))
        pdf.save(out)
        return out

    return _builder


@pytest.fixture
def make_tj_kerning_pdf(tmp_path: Path):
    def _builder() -> Path:
        out = tmp_path / "tj_kerning.pdf"
        pdf = pikepdf.new()
        spec = resolve_font("sans", False, False, "ergone computer KEEP")
        handle = subset_and_embed_font(pdf, spec, ["ergone computer KEEP"], "/F0")
        p = pdf.add_blank_page(page_size=(595, 842))
        p["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F0": handle.font_dict})})
        run = handle.shape_line("ergone computer")
        # Build TJ where each glyph is separated by kerning number + trailing locked word
        parts = []
        for g in run.gids:
            parts.append(f"<{g:04X}> 20")
        run_keep = handle.shape_line(" KEEP")
        for g in run_keep.gids:
            parts.append(f"<{g:04X}>")
        s = f"BT /F0 12 Tf 72 700 Td [{' '.join(parts)}] TJ ET\n".encode("ascii")
        p.Contents = pdf.make_stream(s)
        pdf.save(out)
        return out

    return _builder


@pytest.fixture
def make_shared_xobj_pdf(tmp_path: Path):
    def _builder() -> Path:
        out = tmp_path / "shared_xobj.pdf"
        pdf = pikepdf.new()
        font = _std_helvetica(pdf)
        form = pdf.make_stream(b"BT /F1 12 Tf 60 790 Td (Shared Header Text) Tj ET\n")
        form["/Type"] = pikepdf.Name("/XObject")
        form["/Subtype"] = pikepdf.Name("/Form")
        form["/BBox"] = pikepdf.Array([0, 0, 595, 842])
        form["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})

        for idx, body in enumerate(["Page Zero Body", "Page One Body"]):
            p = pdf.add_blank_page(page_size=(595, 842))
            p["/Resources"] = pikepdf.Dictionary(
                {
                    "/Font": pikepdf.Dictionary({"/F1": font}),
                    "/XObject": pikepdf.Dictionary({"/FmShared": form}),
                }
            )
            p.Contents = pdf.make_stream(
                f"/FmShared Do\nBT /F1 11 Tf 60 700 Td ({body}) Tj ET\n".encode("ascii")
            )
        pdf.save(out)
        return out

    return _builder


@pytest.fixture
def make_three_col_and_table_pdf(tmp_path: Path):
    def _builder() -> Path:
        out = tmp_path / "three_col_table.pdf"
        pdf = pikepdf.new()
        font = _std_helvetica(pdf)
        # Page 0: Full-width banner + 3 columns
        p0 = pdf.add_blank_page(page_size=(600, 800))
        p0["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
        ops = [
            "BT /F1 20 Tf 50 750 Td (Full Width Title Banner Here) Tj ET",
            # Col 1 (x=50..180)
            "BT /F1 10 Tf 50 700 Td (Column one line one) Tj ET",
            "BT /F1 10 Tf 50 686 Td (Column one line two) Tj ET",
            # Col 2 (x=220..360)
            "BT /F1 10 Tf 220 700 Td (Column two line one) Tj ET",
            "BT /F1 10 Tf 220 686 Td (Column two line two) Tj ET",
            # Col 3 (x=400..550)
            "BT /F1 10 Tf 400 700 Td (Column three line one) Tj ET",
            "BT /F1 10 Tf 400 686 Td (Column three line two) Tj ET",
        ]
        p0.Contents = pdf.make_stream(("\n".join(ops) + "\n").encode("ascii"))

        # Page 1: 2x2 Vector Table Grid (x=[50,250,500], y=[500,560,620])
        p1 = pdf.add_blank_page(page_size=(600, 800))
        p1["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font})})
        t_ops = [
            "0.5 w 50 500 m 500 500 l 50 560 m 500 560 l 50 620 m 500 620 l S",
            "50 500 m 50 620 l 250 500 m 250 620 l 500 500 m 500 620 l S",
            "BT /F1 11 Tf 60 595 Td (Param A) Tj ET",
            "BT /F1 11 Tf 260 595 Td (Very long descriptive parameter value that wraps multiple lines inside narrow cell) Tj ET",
            "BT /F1 11 Tf 60 535 Td (Param B) Tj ET",
            "BT /F1 11 Tf 260 535 Td (Short Val) Tj ET",
        ]
        p1.Contents = pdf.make_stream(("\n".join(t_ops) + "\n").encode("ascii"))
        pdf.save(out)
        return out

    return _builder


@pytest.fixture
def make_preflight_mix_pdf(tmp_path: Path):
    def _builder() -> Path:
        out = tmp_path / "preflight_mix.pdf"
        pdf = pikepdf.new()
        font = _std_helvetica(pdf)
        img = _dummy_image_xobj(pdf, 200, 200)

        # Page 0: invisible Tr=3 OCR overlay on full-page image
        p0 = pdf.add_blank_page(page_size=(400, 400))
        p0["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font}), "/XObject": pikepdf.Dictionary({"/Im0": img})})
        p0.Contents = pdf.make_stream(
            b"q 400 0 0 400 0 0 cm /Im0 Do Q\nBT /F1 12 Tf 3 Tr 40 200 Td (Hidden OCR Layer Text) Tj ET\n"
        )
        # Page 1: pure scan image (no text)
        p1 = pdf.add_blank_page(page_size=(400, 400))
        p1["/Resources"] = pikepdf.Dictionary({"/XObject": pikepdf.Dictionary({"/Im0": img})})
        p1.Contents = pdf.make_stream(b"q 400 0 0 400 0 0 cm /Im0 Do Q\n")
        # Page 2: blank page
        pdf.add_blank_page(page_size=(400, 400))
        # Page 3: native mixed (text + >=80x80 image)
        p3 = pdf.add_blank_page(page_size=(400, 400))
        p3["/Resources"] = pikepdf.Dictionary({"/Font": pikepdf.Dictionary({"/F1": font}), "/XObject": pikepdf.Dictionary({"/Im0": img})})
        p3.Contents = pdf.make_stream(
            b"q 120 0 0 120 250 50 cm /Im0 Do Q\nBT /F1 12 Tf 40 320 Td (Visible Native Mixed Paragraph Text) Tj ET\n"
        )
        pdf.save(out)
        return out

    return _builder
