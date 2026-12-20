"""Regression tests for Everdell, Ostrelle, and Hello Kitty visual & script fixes."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pikepdf
from fastapi.testclient import TestClient
from PIL import Image

from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    DocMeta,
    IRDocument,
    PageIR,
    PagePreflight,
    ProtectedToken,
    TableCell,
    TableGrid,
)
from fidelpdf.passes.pass2_parser import VectorSegment
from fidelpdf.passes.pass3_layout import _detect_centered_titles, _detect_table_grids, _TextLine
from fidelpdf.passes.pass3_vision_fusion import partition_lines_with_vision
from fidelpdf.passes.pass4_guard import apply_pass4_guard
from fidelpdf.passes.pass6_translator import _looks_translatable
from fidelpdf.passes.pass7_typesetter import _fits_height, project_spans_to_expanded, typeset_page
from fidelpdf.passes.pass9_writer import run_pass9_write
from fidelpdf.server.app import create_app
from fidelpdf.vision.ocr_inpaint import preprocess_photo_image


def test_looks_translatable_covers_non_latin_scripts() -> None:
    assert _looks_translatable("キティのポーチ") is True
    assert _looks_translatable("キティのイヤーマフ") is True
    assert _looks_translatable("こんにちは") is True
    assert _looks_translatable("가방") is True
    assert _looks_translatable("Привет") is True
    assert _looks_translatable("مرحبا") is True
    assert _looks_translatable("123") is False
    assert _looks_translatable("-") is False
    assert _looks_translatable("mg/kg") is False


def test_preprocess_photo_preserves_uniform_pastel_scan() -> None:
    arr = np.full((600, 480, 3), [217, 197, 208], dtype=np.uint8)
    img = Image.fromarray(arr, mode="RGB")
    out, angle = preprocess_photo_image(img)
    assert angle == 0.0
    assert np.array_equal(np.asarray(out), arr)


def test_pass4_remaps_spans_and_pass9_emits_bold_with_keep_tokens(tmp_path: Path) -> None:
    raw = "100% arabica. Store cool, dry and away from light. Roast date and batch B-451 are stamped on the seal."
    s0 = raw.index("Roast date and batch B-451")
    e0 = s0 + len("Roast date and batch B-451")
    blk = BlockIR(
        id="p0_b1",
        block_type="paragraph",
        src_bbox=[40.0, 40.0, 460.0, 80.0],
        layout_bbox=[40.0, 40.0, 460.0, 80.0],
        raw_src_text=raw,
        src_text=raw,
        style=BlockStyle(font_family="sans", font_size=10.0, color_rgb=[120, 104, 88], line_height=1.2),
        spans=[
            {"id": 1, "src_start": s0, "src_end": e0, "is_bold": True, "is_italic": False, "color_rgb": [62, 42, 30], "is_default": False},
        ],
    )
    page = PageIR(page_index=0, width=595.0, height=842.0, media_box=[0, 0, 595, 842], crop_box=[0, 0, 595, 842], preflight=PagePreflight(route_channel="native_vector"), blocks=[blk])
    apply_pass4_guard(page, [])
    assert blk.protected_tokens
    sp = blk.spans[0]
    mapped_src = blk.src_text[sp["src_start"] : sp["src_end"]]
    assert "Roast date and batch" in mapped_src and "{{KEEP_" in mapped_src

    # Simulate translated text preserving {{KEEP_0}} and {{KEEP_1}} with bold span on the batch phrase
    dst = "{{KEEP_0}}阿拉比卡。请存放于阴凉干燥处。烘焙日期与批次{{KEEP_1}}均印于封口处。"
    ds = dst.index("烘焙日期与批次{{KEEP_1}}")
    de = ds + len("烘焙日期与批次{{KEEP_1}}")
    blk.dst_text = dst
    blk.spans = [
        {"id": 1, "src_start": sp["src_start"], "src_end": sp["src_end"], "dst_start": ds, "dst_end": de, "is_bold": True, "is_italic": False, "color_rgb": [62, 42, 30], "is_default": False},
    ]
    exp, runs = project_spans_to_expanded(dst, blk.protected_tokens, blk.spans)
    assert exp[runs[0][0] : runs[0][1]] == "烘焙日期与批次B-451"

    typeset_page(page)
    base_pdf = tmp_path / "base.pdf"
    out_pdf = tmp_path / "out.pdf"
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page(page_size=(595, 842))
        pdf.save(base_pdf)
    ir = IRDocument(job_id="t", doc_meta=DocMeta(source_lang="en", target_lang="zh", page_count=1), pages=[page])
    run_pass9_write(base_pdf, base_pdf, ir, out_pdf, mode="mono")

    with pikepdf.open(out_pdf) as pdf:
        fonts = pdf.pages[0].Resources.get("/Font", {})
        assert len(fonts) >= 2, f"Expected both regular and bold fonts, got {list(fonts.keys())}"
        raw_stream = pdf.pages[0].Contents[-1].read_bytes().decode("latin1", errors="replace") if isinstance(pdf.pages[0].Contents, pikepdf.Array) else pdf.pages[0].Contents.read_bytes().decode("latin1", errors="replace")
        assert "0.2431 0.1647 0.1176 rg" in raw_stream


def test_giant_frame_not_treated_as_table_and_hetero_cell_no_min_sync() -> None:
    vecs = [
        VectorSegment(orientation="H", x0=50, y0=50, x1=1050, y1=50),
        VectorSegment(orientation="H", x0=50, y0=320, x1=1050, y1=320),
        VectorSegment(orientation="H", x0=50, y0=600, x1=1050, y1=600),
        VectorSegment(orientation="V", x0=50, y0=50, x1=50, y1=600),
        VectorSegment(orientation="V", x0=550, y0=50, x1=550, y1=600),
        VectorSegment(orientation="V", x0=1050, y0=50, x1=1050, y1=600),
    ]
    grids, frames = _detect_table_grids(0, vecs, page_size=(1120.0, 680.0))
    assert grids == []
    assert len(frames) == 4

    # Even if a heterogeneous cell enters a grid, min-sync must not crush a 28pt title to 8pt.
    title = BlockIR(
        id="p0_b1", block_type="table_cell", table_cell_ref="p0_tbl1_r0_c0",
        src_bbox=[60, 100, 400, 150], layout_bbox=[60, 100, 400, 150],
        raw_src_text="OSTRELLE", src_text="OSTRELLE", dst_text="奥斯特雷",
        style=BlockStyle(font_size=28.0, line_height=1.2),
    )
    label = BlockIR(
        id="p0_b2", block_type="table_cell", table_cell_ref="p0_tbl1_r0_c0",
        src_bbox=[60, 200, 120, 212], layout_bbox=[60, 200, 120, 212],
        raw_src_text="Process label long text", src_text="Process label long text", dst_text="处理方式说明标签文字较长",
        style=BlockStyle(font_size=8.0, line_height=1.2),
    )
    grid = TableGrid(
        id="p0_tbl1", bbox=[50, 50, 500, 300],
        row_count=1, col_count=1,
        cells=[TableCell(cell_id="p0_tbl1_r0_c0", row=0, col=0, bbox=[50, 50, 500, 300])],
    )
    page = PageIR(page_index=0, width=600, height=400, media_box=[0, 0, 600, 400], crop_box=[0, 0, 600, 400], preflight=PagePreflight(route_channel="native_vector"), table_grids=[grid], blocks=[title, label])
    typeset_page(page)
    assert title.typeset_result is not None
    assert title.typeset_result.fitted_font_size >= 24.0


def test_detect_centered_titles_and_valign_middle() -> None:
    cover = BlockIR(
        id="p0_b1", block_type="title",
        src_bbox=[50.0, 210.0, 485.6, 407.0], layout_bbox=[50.0, 210.0, 485.6, 407.0],
        raw_src_text="Everdell", src_text="Everdell",
        style=BlockStyle(font_size=48.0, align="left", valign="top"),
    )
    sub = BlockIR(
        id="p0_b2", block_type="paragraph",
        src_bbox=[191.0, 600.0, 344.6, 636.0], layout_bbox=[191.0, 600.0, 344.6, 636.0],
        raw_src_text="RULES OF PLAY", src_text="RULES OF PLAY",
        style=BlockStyle(font_size=20.5, align="left", valign="top"),
    )
    _detect_centered_titles([cover, sub], page_w=535.6)
    assert cover.style.align == "center" and cover.style.valign == "middle"
    assert sub.style.align == "center"


def test_vision_fusion_releases_prose_callout_inside_image() -> None:
    def _mk(y: float, text: str) -> _TextLine:
        return _TextLine(
            chars=[], text=text, bbox=(182.0, y, 255.0, y + 7.5), baseline_y=y + 6.0,
            font_size=7.0, font_name="Times", font_family="serif", is_bold=False, is_italic=False,
            fill_rgb=(0, 0, 0), fill_cmyk=None,
        )

    callout = [
        _mk(72.0, "Ejemplo: Si otro jugador"),
        _mk(81.0, "coloca sus trabajadores en"),
        _mk(90.0, "la Oficina de Correos (Post"),
        _mk(99.0, "Office), el propietario gana"),
        _mk(108.0, "1 punto."),
    ]
    short_ann = [_mk(200.0, "Post Office")]
    vr = SimpleNamespace(label="image", score=0.92, bbox=(170.0, 65.0, 270.0, 230.0))
    locked, _sem, unassigned = partition_lines_with_vision(callout, [vr], 540.0, 700.0, 12.0)
    assert locked == []
    assert len(unassigned) == 5

    locked2, _sem2, unassigned2 = partition_lines_with_vision(short_ann, [vr], 540.0, 700.0, 12.0)
    assert len(locked2) == 1 and unassigned2 == []


def test_fits_height_tightened_for_multiline() -> None:
    # 6 lines * 12.48 * 1.54 -> pdf_h = 108.6pt, box_h = 106.7pt -> must not pass
    assert _fits_height(6, 12.48, 1.54, 106.7) is False
    assert _fits_height(6, 12.48, 1.48, 106.7) is True


def test_api_forwards_translate_images_flag(tmp_path: Path) -> None:
    pdf_bytes = tmp_path / "sample.pdf"
    with pikepdf.Pdf.new() as pdf:
        pdf.add_blank_page(page_size=(300, 300))
        pdf.save(pdf_bytes)

    seen: list[object] = []
    dummy_ir = IRDocument(
        job_id="j", doc_meta=DocMeta(source_lang="en", target_lang="zh", page_count=1),
        pages=[PageIR(page_index=0, width=300, height=300, media_box=[0, 0, 300, 300], crop_box=[0, 0, 300, 300])],
    )

    def _fake_parse(*args, **kwargs):
        seen.append(kwargs.get("translate_images"))
        return dummy_ir

    async def _noop_tx(*args, **kwargs):
        return dummy_ir

    app = create_app(workspace_root=tmp_path / "ws")
    with patch("fidelpdf.server.app.FidelPDFEngine.parse", side_effect=_fake_parse), patch(
        "fidelpdf.server.app.FidelPDFEngine.translate_lang_async", side_effect=_noop_tx
    ), patch("fidelpdf.server.app.build_provider", return_value=object()):
        client = TestClient(app)
        data = pdf_bytes.read_bytes()
        r1 = client.post("/api/v1/jobs", files={"file": ("s.pdf", data, "application/pdf")}, data={"translate_images": "false"})
        r2 = client.post("/api/v1/jobs", files={"file": ("s.pdf", data, "application/pdf")}, data={"translate_images": "true"})
    assert r1.status_code == 200 and r2.status_code == 200
    assert seen == [False, True]


def test_index_html_binds_scroll_sync_to_pane_bodies() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert 'leftBody.addEventListener("scroll"' in html
    assert 'rightBody.addEventListener("scroll"' in html
    assert "leftPane.onscroll" not in html
    assert "rightPane.onscroll" not in html


def test_index_html_wraps_flow_paragraph_in_single_block_child() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert "if (flow) {" in html
    assert 'wrap.style.width = "100%";' in html
    assert "pushStyled(wrap," in html
    assert "pushStyled(holder," not in html
