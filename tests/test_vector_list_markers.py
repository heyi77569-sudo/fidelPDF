"""Tests for FIX-042: vector list bullet promotion, vertical anchoring, and Pass 9 alignment."""

from __future__ import annotations

import json
import pathlib
import tempfile
from pathlib import Path

import numpy as np
import pikepdf
import pypdfium2 as pdfium
from PIL import Image

from fidelpdf.geometry import Matrix, pdf_to_visual_bbox
from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    DocMeta,
    IRDocument,
    PageIR,
    PagePreflight,
    TypesetResult,
)
from fidelpdf.passes.pass5_clean_base import run_pass5_clean_base
from fidelpdf.passes.pass7_typesetter import typeset_page_with_layout
from fidelpdf.passes.pass9_writer import run_pass9_write
from fidelpdf.pipeline import FidelPDFEngine


def _circle_stream(cx: float, cy: float, r: float = 1.8) -> bytes:
    k = 0.5522847498 * r
    return (
        f"q 0 0 0 rg "
        f"{cx + r:.3f} {cy:.3f} m "
        f"{cx + r:.3f} {cy + k:.3f} {cx + k:.3f} {cy + r:.3f} {cx:.3f} {cy + r:.3f} c "
        f"{cx - k:.3f} {cy + r:.3f} {cx - r:.3f} {cy + k:.3f} {cx - r:.3f} {cy:.3f} c "
        f"{cx - r:.3f} {cy - k:.3f} {cx - k:.3f} {cy - r:.3f} {cx:.3f} {cy - r:.3f} c "
        f"{cx + k:.3f} {cy - r:.3f} {cx + r:.3f} {cy - k:.3f} {cx + r:.3f} {cy:.3f} c f Q\n"
    ).encode("ascii")


def _count_small_circle_fills(pdf_path: Path, page_idx: int) -> list[tuple[float, float, float, float]]:
    hits: list[tuple[float, float, float, float]] = []
    with pikepdf.open(pdf_path) as pk:
        page = pk.pages[page_idx]
        cb = tuple(float(x) for x in page.get("/CropBox", page.MediaBox))
        rot = int(page.get("/Rotate", 0)) % 360
        ops = list(pikepdf.parse_content_stream(page))
        ctm = Matrix.identity()
        stack: list[Matrix] = []
        pts: list[tuple[float, float]] = []
        has_c = False
        for inst in ops:
            op = str(inst.operator)
            args = inst.operands
            if op == "q":
                stack.append(ctm)
            elif op == "Q" and stack:
                ctm = stack.pop()
            elif op == "cm" and len(args) == 6:
                ctm = Matrix(*(float(x) for x in args)).matmul(ctm)
            elif op in ("m", "l") and len(args) == 2:
                pts.append(ctm.transform_point(float(args[0]), float(args[1])))
            elif op == "c" and len(args) == 6:
                for k in (0, 2, 4):
                    pts.append(ctm.transform_point(float(args[k]), float(args[k + 1])))
                has_c = True
            elif op in ("f", "F", "f*", "S", "s", "B", "B*", "b", "b*", "n"):
                if op != "n" and has_c and pts:
                    xs = [q[0] for q in pts]
                    ys = [q[1] for q in pts]
                    vb = pdf_to_visual_bbox((min(xs), min(ys), max(xs), max(ys)), cb, rot)
                    w, h = vb[2] - vb[0], vb[3] - vb[1]
                    if 1.5 <= w <= 8.5 and 1.5 <= h <= 8.5:
                        hits.append(vb)
                pts = []
                has_c = False
    return hits


def _make_bullet_pdf(path: Path, bullet_ys_vis: list[float], extra_circles: list[tuple[float, float]] = ()) -> None:
    page_h = 842.0
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(595.0, page_h))
    stream = bytearray()
    for vy in bullet_ys_vis:
        stream.extend(_circle_stream(76.5, page_h - vy, 1.8))
    for cx, vy in extra_circles:
        stream.extend(_circle_stream(cx, page_h - vy, 1.8))
    page.Contents = pdf.make_stream(bytes(stream))
    pdf.save(path)


def test_synthetic_vector_bullets_promote_compact_and_rerender(tmp_path: Path) -> None:
    src = tmp_path / "src.pdf"
    clean = tmp_path / "clean.pdf"
    out = tmp_path / "out.pdf"
    orig_ys = [200.0, 260.0, 320.0]
    _make_bullet_pdf(src, orig_ys)

    blocks = [
        BlockIR(
            id=f"p0_b{i+1}",
            block_type="paragraph",
            src_bbox=[84.0, vy - 5.0, 500.0, vy + 35.0],
            layout_bbox=[84.0, vy - 5.0, 500.0, vy + 35.0],
            src_text=f"Item {i+1}: Long English bullet paragraph description spanning multiple lines in original layout.",
            dst_text=f"第{i+1}项：简短中文译文。",
            style=BlockStyle(font_size=10.0, color_rgb=[0, 0, 0]),
        )
        for i, vy in enumerate(orig_ys)
    ]
    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=blocks,
    )
    run_pass5_clean_base(src, clean, [page])
    assert all(b.list_marker is not None for b in page.blocks)
    assert _count_small_circle_fills(clean, 0) == []

    typeset_page_with_layout(page)
    # Blocks 2 and 3 should compact upward significantly relative to their original Y positions.
    assert page.blocks[1].layout_bbox[1] < page.blocks[1].src_bbox[1] - 10.0
    assert page.blocks[2].layout_bbox[1] < page.blocks[2].src_bbox[1] - 20.0

    ir = IRDocument(
        job_id="test_bullets",
        ir_kind="derived_translation",
        doc_meta=DocMeta(source_pdf="src.pdf", clean_base_pdf="clean.pdf", target_lang="zh", page_count=1),
        pages=[page],
    )
    run_pass9_write(clean, src, ir, out)

    doc = pdfium.PdfDocument(str(out))
    bmp = doc[0].render(scale=2.0)
    arr = np.asarray(bmp.to_pil().convert("L"))
    bmp.close()
    doc.close()

    # Dark ink must exist at each new aligned bullet center and NOT at the old 3rd bullet Y.
    for b in page.blocks:
        cx = int((b.layout_bbox[0] + b.list_marker["dx"]) * 2.0)
        cy = int((b.layout_bbox[1] + 5.0) * 2.0)
        patch = arr[max(0, cy - 8) : cy + 9, max(0, cx - 8) : cx + 9]
        assert patch.min() < 120, f"missing re-rendered bullet near ({cx}, {cy})"
    old_cx = int(76.5 * 2.0)
    old_cy = int(320.0 * 2.0)
    old_patch = arr[old_cy - 6 : old_cy + 7, old_cx - 6 : old_cx + 7]
    assert old_patch.min() > 240, "ghost bullet remained at original Y=320"


def test_scatter_cluster_guard_skips_off_column_dots(tmp_path: Path) -> None:
    src = tmp_path / "scatter.pdf"
    clean = tmp_path / "scatter_clean.pdf"
    extras = [(90.0 + (i % 5) * 10.0, 180.0 + (i // 5) * 14.0) for i in range(10)]
    _make_bullet_pdf(src, [200.0], extra_circles=extras)
    blk = BlockIR(
        id="p0_b1",
        block_type="paragraph",
        src_bbox=[84.0, 195.0, 420.0, 225.0],
        layout_bbox=[84.0, 195.0, 420.0, 225.0],
        src_text="This label sits beside a dense scatter plot cluster and must not lose its point.",
        style=BlockStyle(font_size=10.0),
    )
    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[blk],
    )
    run_pass5_clean_base(src, clean, [page])
    assert blk.list_marker is None
    assert len(_count_small_circle_fills(clean, 0)) == 11


def test_fixed_left_marker_and_hanging_text_bullet_block_compaction() -> None:
    # Pair 1: fixed_left_marker=True on b2; Pair 2: single-line text bullet beside multi-line b4.
    b1 = BlockIR(
        id="p0_b1",
        block_type="paragraph",
        src_bbox=[84.0, 100.0, 500.0, 140.0],
        layout_bbox=[84.0, 100.0, 500.0, 140.0],
        src_text="Intro paragraph.",
        dst_text="导语。",
        style=BlockStyle(font_size=10.0),
        typeset_result=TypesetResult(fitted_font_size=10.0, fitted_line_height=1.2, lines=["导语。"]),
    )
    b2 = BlockIR(
        id="p0_b2",
        block_type="paragraph",
        src_bbox=[84.0, 160.0, 500.0, 200.0],
        layout_bbox=[84.0, 160.0, 500.0, 200.0],
        src_text="Anchored icon bullet paragraph.",
        dst_text="带图标段落。",
        fixed_left_marker=True,
        style=BlockStyle(font_size=10.0),
        typeset_result=TypesetResult(fitted_font_size=10.0, fitted_line_height=1.2, lines=["带图标段落。"]),
    )
    b3_bullet = BlockIR(
        id="p0_b3",
        block_type="paragraph",
        src_bbox=[70.0, 220.0, 78.0, 230.0],
        layout_bbox=[70.0, 220.0, 78.0, 230.0],
        src_text="•",
        dst_text="•",
        style=BlockStyle(font_size=10.0),
        typeset_result=TypesetResult(fitted_font_size=10.0, fitted_line_height=1.2, lines=["•"]),
    )
    b4_para = BlockIR(
        id="p0_b4",
        block_type="paragraph",
        src_bbox=[84.0, 220.0, 500.0, 260.0],
        layout_bbox=[84.0, 220.0, 500.0, 260.0],
        src_text="Multi-line paragraph beside a hanging single-line text bullet.",
        dst_text="挂在文本项目符号旁的多行段落。",
        style=BlockStyle(font_size=10.0),
        typeset_result=TypesetResult(fitted_font_size=10.0, fitted_line_height=1.2, lines=["挂在文本项目符号旁的多行段落。"]),
    )
    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[b1, b2, b3_bullet, b4_para],
    )
    from fidelpdf.passes.pass7_typesetter import _compact_vertical_flow

    _compact_vertical_flow(page)
    assert b2.layout_bbox[1] == 160.0
    assert b4_para.layout_bbox[1] == 220.0


def test_apu_offer_letter_vector_bullets_real_pdf(tmp_path: Path) -> None:
    pdf_path = Path("corpus/05_multilang_misc/apu_offer_letter_vector_bullets_en.pdf")
    assert pdf_path.is_file()
    engine = FidelPDFEngine()
    base_ir = engine.parse(pdf_path, tmp_path / "ws", pages_spec="2,4,5")
    expected_counts = {1: 5, 3: 4, 4: 2}
    clean_pdf = tmp_path / "ws" / "clean_base.pdf"
    for p_idx, expected in expected_counts.items():
        pg = base_ir.pages[p_idx]
        promoted = [b for b in pg.blocks if b.list_marker is not None]
        assert len(promoted) == expected, f"page {pg.page_index+1}: expected {expected} bullets, got {len(promoted)}"
        assert _count_small_circle_fills(clean_pdf, p_idx) == [], f"leftover bullet circle on page {pg.page_index+1}"

    # Apply short Chinese translations and verify bullets re-render aligned with line 1 after compaction.
    ir = base_ir.derive_for_language("zh")
    for pg in ir.pages:
        for b in pg.blocks:
            if not b.locked:
                b.dst_text = "测试短译文。" if len(b.src_text) > 12 else b.src_text
        typeset_page_with_layout(pg)

    out_pdf = tmp_path / "apu_out.pdf"
    run_pass9_write(clean_pdf, pdf_path, ir, out_pdf)
    for p_idx in (3, 4):  # P4 and P5
        pg = ir.pages[p_idx]
        drawn = _count_small_circle_fills(out_pdf, p_idx)
        promoted = [b for b in pg.blocks if b.list_marker is not None]
        assert len(drawn) == len(promoted)
        for b, vb in zip(promoted, drawn):
            bullet_cy = 0.5 * (vb[1] + vb[3])
            tr = b.typeset_result
            assert tr is not None
            line1_cy = b.layout_bbox[1] + tr.fitted_font_size * 0.5
            assert abs(bullet_cy - line1_cy) <= 2.5, (
                f"P{pg.page_index+1} {b.id}: bullet_cy={bullet_cy:.2f} vs line1_cy={line1_cy:.2f}"
            )
