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


def test_fix065_explicit_newlines_and_per_span_font_size_and_frontend_contracts(tmp_path: Path) -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    for token in (
        'id="insSelBadge"',
        'id="btnClearSpans"',
        "function applySelectionSpanPatch(",
        "function scheduleCoalescedPatch(",
        "function clearLocalSpans()",
        '.handle::after{content:"";position:absolute;inset:-5px}',
        'e.key === "ArrowLeft"',
        '.dst-box[data-block-id="${CSS.escape(selectedBlock.id)}"]',
    ):
        assert token in html

    ws = JobWorkspace(tmp_path)
    blk = BlockIR(
        id="p0_b1",
        block_type="paragraph",
        src_bbox=[40.0, 80.0, 320.0, 160.0],
        layout_bbox=[40.0, 80.0, 320.0, 160.0],
        raw_src_text="Line A\nLine B",
        src_text="Line A\nLine B",
        dst_text="First line\nSecond bold big line",
        style=BlockStyle(font_size=10.0, color_rgb=[0, 0, 0]),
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
    assert pg.blocks[0].typeset_result is not None
    assert pg.blocks[0].typeset_result.lines == ["First line", "Second bold big line"]

    ir = IRDocument(job_id="fix065_test", doc_meta=DocMeta(source_lang="en", target_lang="en"), pages=[pg])
    ws.save_lang_ir("en", ir)
    sig_before = _page_preview_signature(pg, tmp_path / "missing.pdf")

    eng = FidelPDFEngine()
    res = eng.patch_ir(
        tmp_path,
        "en",
        expected_revision=ir.ir_revision,
        block_patches=[
            {
                "id": "p0_b1",
                "spans": [
                    {"dst_start": 0, "dst_end": 10, "is_bold": False, "is_italic": False, "color_rgb": [0, 0, 0]},
                    {"dst_start": 11, "dst_end": 22, "is_bold": True, "is_italic": False, "color_rgb": [220, 38, 38], "font_size": 16.0},
                    {"dst_start": 22, "dst_end": 31, "is_bold": False, "is_italic": False, "color_rgb": [0, 0, 0]},
                ],
            }
        ],
    )
    assert res["ir_revision"] == ir.ir_revision + 1
    reloaded = ws.load_lang_ir("en")
    b = reloaded.pages[0].blocks[0]
    assert b.typeset_result is not None
    assert len(b.typeset_result.lines) >= 2
    assert b.typeset_result.lines[0] == "First line"
    assert _page_preview_signature(reloaded.pages[0], tmp_path / "missing.pdf") != sig_before

    import pikepdf
    from fidelpdf.fonts.resolver import resolve_font
    from fidelpdf.fonts.embedder import subset_and_embed_font

    pdf = pikepdf.Pdf.new()
    spec_reg = resolve_font(b.style.font_family, False, False, b.dst_text or "")
    spec_bold = resolve_font(b.style.font_family, True, False, b.dst_text or "")
    h_reg = subset_and_embed_font(pdf, spec_reg, b.dst_text or "", "/F_REG")
    h_bold = subset_and_embed_font(pdf, spec_bold, b.dst_text or "", "/F_BOLD")
    overlay = _build_page_overlay_bytes(
        reloaded.pages[0],
        {(spec_reg.path, spec_reg.font_number): h_reg, (spec_bold.path, spec_bold.font_number): h_bold},
    ).decode("ascii")
    assert "/F_BOLD 1 Tf 16 0 0 16 " in overlay
    assert "/F_REG 1 Tf 10 0 0 10 " in overlay


def test_fix066_logo_favicon_and_right_pane_loading_animation_contracts() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    for token in (
        '<link rel="icon" type="image/svg+xml"',
        'id="rightLoadingOverlay"',
        'id="rightStageBar"',
        'data-step="extract"',
        'data-step="cleanbase"',
        'data-step="translate"',
        'data-step="render"',
        "function startRightParseAnimation()",
        "function markRightPagesTranslating(",
        "function markRightPageDone(",
        "function clearRightLoading()",
        ".page-wrap.page-translating .page-loader",
    ):
        assert token in html


def test_fix074_patch_ir_409_does_not_mutate_base_and_retranslate_rejects_locked(
    tmp_path: Path, make_sample_pdf, monkeypatch
) -> None:
    import asyncio
    import pytest
    from fidelpdf.errors import ERR_BLOCK_LOCKED, ERR_IR_CONFLICT, FidelPDFError

    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    src = make_sample_pdf()
    ws_dir = tmp_path / "ws_fix074"
    out_pdf = tmp_path / "out.pdf"
    eng = FidelPDFEngine()
    eng.translate_pdf(src, out_pdf, ws_dir, dst_lang="zh", mode="mono", provider_name="mock")

    ws = JobWorkspace(ws_dir)
    ir = ws.load_lang_ir("zh")
    bid = ir.pages[0].blocks[0].id
    assert not ws.lang_clean_base_path("zh").exists()

    # 1. Stale revision on a lock toggle must fail with 409 BEFORE creating/mutating clean_base_zh.pdf.
    with pytest.raises(FidelPDFError) as exc_409:
        eng.patch_ir(ws_dir, "zh", expected_revision=ir.ir_revision + 99, block_patches=[{"id": bid, "locked": True}])
    assert exc_409.value.http_status == 409
    assert exc_409.value.code == ERR_IR_CONFLICT
    assert not ws.lang_clean_base_path("zh").exists()

    # 2. Locking the block succeeds, and retranslating a locked block must raise 400 without calling LLM.
    eng.patch_ir(ws_dir, "zh", expected_revision=ir.ir_revision, block_patches=[{"id": bid, "locked": True}])
    assert ws.lang_clean_base_path("zh").exists()

    calls = 0

    class _BoomProvider:
        async def translate_batch(self, *args, **kwargs):
            nonlocal calls
            calls += 1
            return {}

    with pytest.raises(FidelPDFError) as exc_locked:
        asyncio.run(eng.retranslate_block_async(ws_dir, "zh", bid, "shorter", _BoomProvider()))
    assert exc_locked.value.http_status == 400
    assert exc_locked.value.code == ERR_BLOCK_LOCKED
    assert calls == 0


def test_fix074_canvas_interaction_bugfix_contracts() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    for token in (
        "function updateSelectionUI(",
        "function clampBboxToPage(",
        "function mountHandles(",
        "let suppressNextPaneClick = false;",
        "if (suppressNextPaneClick) { suppressNextPaneClick = false; return; }",
        "if (ev.button !== 0 || !b || b.locked) return;",
        "function flushCoalescedPatch()",
        "function cancelCoalescedPatch()",
        "async function flushAllPendingEdits()",
        "function getUnsavedTextPatch(",
        "function requireEditableSelection()",
        "function rebindSelectedBlock()",
        'id="insLockedBanner"',
        'id="btnRetranslate"',
        "#inspector.is-locked .ins-edit-only",
    ):
        assert token in html
    # selectBlock must not wipe all overlays via drawAllOverlays() (prevents detached drag node bug).
    sel_start = html.index("function selectBlock(b)")
    sel_end = html.index("function closeInspector()")
    assert "drawAllOverlays()" not in html[sel_start:sel_end]
    # retranslatePage catch block must clear loading overlay so network failures never freeze UI.
    rp_start = html.index("async function retranslatePage(pageIndex)")
    rp_end = html.index("let glossaryCache = {};")
    rp_body = html[rp_start:rp_end]
    assert "catch (err)" in rp_body and rp_body.count("clearRightLoading()") >= 3
