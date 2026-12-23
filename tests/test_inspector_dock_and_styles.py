"""Regression tests for FIX-052: non-overlapping bottom dock #inspector and block style patching/export."""

from __future__ import annotations

from pathlib import Path

from fidelpdf.ir.schema import (
    BlockIR,
    BlockStyle,
    DocMeta,
    IRDocument,
    PageIR,
    PagePreflight,
)
from fidelpdf.passes.pass7_typesetter import typeset_page
from fidelpdf.passes.pass9_writer import _build_page_overlay_bytes
from fidelpdf.pipeline import FidelPDFEngine
from fidelpdf.server.app import _page_preview_signature
from fidelpdf.ir.workspace import JobWorkspace


def test_index_html_uses_bottom_dock_inspector_and_exposes_style_controls() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert "#inspector{display:none;flex:none;position:relative;" in html
    assert "#inspector.open{display:grid;" in html
    for token in (
        'id="insFontFamily"',
        'id="insFontSize"',
        'id="btnBold"',
        'id="btnItalic"',
        'id="btnUnderline"',
        'id="btnAlignJustify"',
        'id="insColor"',
        'id="insBgColor"',
        'id="btnBgNone"',
        'id="btnBgWhite"',
        'id="insRetranslateNote"',
        'id="btnLock"',
        'id="btnRestoreInitial"',
        "function restoreInitialBlock()",
        "let patchQueue = Promise.resolve();",
        "res.status === 409 && allowRetry",
        "async function previewLocalPdf(file)",
        "function clearLocalPreview()",
        "previewLocalPdf(f);",
    ):
        assert token in html


def test_patch_ir_updates_block_styles_and_pass9_renders_underline_and_bg(tmp_path: Path) -> None:
    ws = JobWorkspace(tmp_path)
    blk = BlockIR(
        id="p0_b1",
        block_type="paragraph",
        src_bbox=[50.0, 100.0, 300.0, 130.0],
        layout_bbox=[50.0, 100.0, 300.0, 130.0],
        raw_src_text="Hello world",
        src_text="Hello world",
        dst_text="你好世界",
        style=BlockStyle(font_size=12.0, color_rgb=[0, 0, 0], color_cmyk=[0.0, 0.0, 0.0, 1.0]),
    )
    pg = PageIR(
        page_index=0,
        width=612.0,
        height=792.0,
        media_box=[0.0, 0.0, 612.0, 792.0],
        crop_box=[0.0, 0.0, 612.0, 792.0],
        preflight=PagePreflight(route_channel="native_vector"),
        blocks=[blk],
    )
    typeset_page(pg)
    ir = IRDocument(job_id="style_test", doc_meta=DocMeta(source_lang="en", target_lang="zh"), pages=[pg])
    ws.save_lang_ir("zh", ir)

    sig_before = _page_preview_signature(pg, tmp_path / "missing.pdf")
    eng = FidelPDFEngine()
    res = eng.patch_ir(
        tmp_path,
        "zh",
        expected_revision=ir.ir_revision,
        block_patches=[
            {
                "id": "p0_b1",
                "font_family": "serif",
                "is_bold": True,
                "is_italic": True,
                "is_underline": True,
                "align": "justify",
                "color_rgb": [0, 113, 227],
                "bg_color_rgb": [255, 255, 255],
            }
        ],
    )
    assert res["ir_revision"] == ir.ir_revision + 1
    reloaded = ws.load_lang_ir("zh")
    b = reloaded.pages[0].blocks[0]
    assert b.style.font_family == "serif"
    assert b.style.is_bold is True
    assert b.style.is_italic is True
    assert b.style.is_underline is True
    assert b.style.align == "justify"
    assert b.style.color_rgb == [0, 113, 227]
    assert b.style.color_cmyk is None
    assert b.style.bg_color_rgb == [255, 255, 255]
    assert _page_preview_signature(reloaded.pages[0], tmp_path / "missing.pdf") != sig_before

    # Verify Pass 9 emits both background fill rect (`h f Q`) and underline stroke (`l S Q`).
    import pikepdf
    from fidelpdf.fonts.resolver import resolve_font
    from fidelpdf.fonts.embedder import subset_and_embed_font

    pdf = pikepdf.Pdf.new()
    spec = resolve_font(b.style.font_family, b.style.is_bold, b.style.is_italic, b.dst_text or "")
    handle = subset_and_embed_font(pdf, spec, b.dst_text or "你好世界", "/F_TEST")
    overlay = _build_page_overlay_bytes(reloaded.pages[0], {(spec.path, spec.font_number): handle}).decode("ascii")
    assert "1 1 1 rg " in overlay and " h f Q" in overlay
    assert " RG " in overlay and " l S Q" in overlay

    # Clearing bg_color_rgb back to None works cleanly.
    eng.patch_ir(tmp_path, "zh", expected_revision=reloaded.ir_revision, block_patches=[{"id": "p0_b1", "bg_color_rgb": None}])
    assert ws.load_lang_ir("zh").pages[0].blocks[0].style.bg_color_rgb is None

    # One-click restore_initial restores original text, bbox, style, and clears user_edited.
    cur_ir = ws.load_lang_ir("zh")
    eng.patch_ir(
        tmp_path,
        "zh",
        expected_revision=cur_ir.ir_revision,
        block_patches=[{"id": "p0_b1", "dst_text": "修改后的文本", "layout_bbox": [80.0, 120.0, 340.0, 160.0]}],
    )
    cur_ir2 = ws.load_lang_ir("zh")
    eng.patch_ir(
        tmp_path,
        "zh",
        expected_revision=cur_ir2.ir_revision,
        block_patches=[{"id": "p0_b1", "restore_initial": True}],
    )
    restored = ws.load_lang_ir("zh").pages[0].blocks[0]
    assert restored.dst_text == "你好世界"
    assert restored.style.font_family == "sans"
    assert restored.style.is_bold is False
    assert restored.style.is_italic is False
    assert restored.style.is_underline is False
    assert restored.style.color_rgb == [0, 0, 0]
    assert restored.style.bg_color_rgb is None
    assert restored.user_edited is False
    assert restored.custom_font_size is False
