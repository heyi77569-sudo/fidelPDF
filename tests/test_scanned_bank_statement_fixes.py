"""Regression tests for FIX-057: borderless table alignment, numeric lock, OCR density, & DNT/URL skip."""

from __future__ import annotations

import asyncio

import numpy as np
import pytest

from fidelpdf.ir.schema import BlockIR, DocMeta, IRDocument, PageIR
from fidelpdf.passes.pass3_layout import _TextLine, _emit_borderless_table_blocks
from fidelpdf.passes.pass4_guard import apply_pass4_guard
from fidelpdf.passes.pass6_translator import _looks_translatable, run_pass6_translate
from fidelpdf.vision.ocr_inpaint import _estimate_ink_density


def _line(text: str, bbox: tuple[float, float, float, float], fs: float = 8.0) -> _TextLine:
    return _TextLine(
        chars=[],
        text=text,
        bbox=bbox,
        baseline_y=bbox[3] - 1.0,
        font_size=fs,
        font_name="",
        font_family="sans",
        is_bold=False,
        is_italic=False,
        fill_rgb=(0, 0, 0),
        fill_cmyk=None,
    )


def test_borderless_table_preserves_left_and_right_column_alignment() -> None:
    # Mimic Postbank P2: left-aligned description column (x0=134) & right-aligned amounts (x1=522)
    slines = [
        _line("Booking", (50.0, 182.0, 88.0, 194.0)),
        _line("12.09.", (50.0, 200.0, 80.0, 212.0)),
        _line("Transaction/booking information", (134.0, 182.0, 248.0, 194.0)),
        _line("Transfer to Postbank current account", (134.0, 223.0, 270.0, 236.0)),
        _line("Standing order no. 0000000001", (134.0, 260.0, 254.0, 272.0)),
        _line("Credit", (494.0, 182.0, 522.0, 194.0)),
        _line("+ 50,00", (486.0, 200.0, 522.0, 212.0)),
        _line("+ 19.436,00", (469.0, 240.0, 522.0, 252.0)),
    ]
    blocks: list[BlockIR] = []
    _emit_borderless_table_blocks(0, slines, (45.0, 178.0, 530.0, 300.0), 8.0, blocks, source_layer="ocr_image")
    by_txt = {b.raw_src_text: b for b in blocks}
    for txt in ("Transaction/booking information", "Transfer to Postbank current account", "Standing order no. 0000000001"):
        assert by_txt[txt].style.align == "left"
        assert abs(by_txt[txt].layout_bbox[0] - 134.0) <= 2.0
    for txt in ("Credit", "+ 50,00", "+ 19.436,00"):
        assert by_txt[txt].style.align == "right"


def test_pass4_locks_formatted_amounts_dates_and_account_numbers() -> None:
    samples = [
        ("+ 730,00", True),
        ("+ 18.355,75", True),
        ("- 1.250,00", True),
        ("09.09.", True),
        ("1/2", True),
        ("123 456 789", True),
        ("EUR 6.100", False),
        ("47 Stück", False),
    ]
    blocks = [
        BlockIR(
            id=f"p0_b{i + 1}",
            raw_src_text=txt,
            src_text=txt,
            src_bbox=[40.0, 40.0 + i * 20.0, 160.0, 54.0 + i * 20.0],
            layout_bbox=[40.0, 40.0 + i * 20.0, 160.0, 54.0 + i * 20.0],
        )
        for i, (txt, _) in enumerate(samples)
    ]
    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        blocks=blocks,
    )
    apply_pass4_guard(page, [])
    for blk, (txt, should_lock) in zip(page.blocks, samples):
        assert blk.locked is should_lock, f"{txt!r}: expected locked={should_lock}, got {blk.locked}"


def test_pass6_skips_urls_finance_abbrevs_and_exact_dnt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    for tok in ("IBAN", "EUR", "SWIFT", "BIC", "www.postbank.de", "business@postbank.de"):
        assert not _looks_translatable(tok)
    assert _looks_translatable("Account statement")

    class _NoCallProvider:
        model_name = "test-dnt"
        batch_calls = 0

        async def complete(self, system_prompt: str, user_prompt: str) -> str:
            if "terminology extractor" in system_prompt.lower():
                return '{"doc_summary": "Bank statement", "glossary": {}, "do_not_translate": ["Max Mustermann", "PBNKDEFF"]}'
            self.batch_calls += 1
            return "{}"

    ir = IRDocument(
        job_id="test_dnt_skip",
        doc_meta=DocMeta(
            source_lang="de",
            target_lang="en",
            page_count=1,
            doc_summary="Bank statement",
            glossary={"Auszug": "Statement"},
            do_not_translate=["Max Mustermann", "PBNKDEFF"],
        ),
        pages=[
            PageIR(
                page_index=0,
                width=595.0,
                height=842.0,
                media_box=[0.0, 0.0, 595.0, 842.0],
                crop_box=[0.0, 0.0, 595.0, 842.0],
                blocks=[
                    BlockIR(id="p0_b1", src_text="Max Mustermann", src_bbox=[0, 0, 100, 12], layout_bbox=[0, 0, 100, 12]),
                    BlockIR(id="p0_b2", src_text="PBNKDEFF", src_bbox=[0, 20, 100, 32], layout_bbox=[0, 20, 100, 32]),
                ],
            )
        ],
    )
    prov = _NoCallProvider()
    asyncio.run(run_pass6_translate(ir, prov, cache_mode="off"))
    assert prov.batch_calls == 0
    assert ir.doc_meta.translation_stats["passthrough_skipped"] == 2
    assert ir.doc_meta.translation_stats["llm_fallbacks"] == 0


def test_estimate_ink_density_distinguishes_bold_from_regular() -> None:
    img = np.full((60, 120, 3), 255, dtype=np.uint8)
    # Thin stroke (1px vertical bars)
    for x in range(10, 100, 8):
        img[10:24, x : x + 1] = 20
    # Bold stroke (3px vertical bars)
    for x in range(10, 100, 8):
        img[36:50, x : x + 3] = 20
    d_thin = _estimate_ink_density(img, 5, 8, 110, 26)
    d_bold = _estimate_ink_density(img, 5, 34, 110, 52)
    assert d_bold > d_thin * 1.5


def test_quad_rotation_deg_detects_tilted_watermark_and_ignores_jitter() -> None:
    from fidelpdf.vision.ocr_inpaint import _quad_rotation_deg

    # Tilted -8 deg watermark (top-left -> top-right rises upward)
    quad_tilted = [[100.0, 200.0], [300.0, 172.0], [304.0, 200.0], [104.0, 228.0]]
    ang = _quad_rotation_deg(quad_tilted, 0.5, 0.5)
    assert -9.0 <= ang <= -7.0

    # Slight 1.5 deg scan jitter must snap to 0.0
    quad_flat = [[100.0, 200.0], [300.0, 195.0], [300.0, 215.0], [100.0, 220.0]]
    assert _quad_rotation_deg(quad_flat, 0.5, 0.5) == 0.0


def test_structured_address_and_borderless_transaction_lines_stay_separate() -> None:
    from fidelpdf.passes.pass3_layout import _should_merge_lines

    l1 = _line("Musterfirma", (68.0, 146.0, 126.0, 156.0))
    l2 = _line("Musterstraße 1", (68.0, 158.0, 139.0, 168.0))
    l3 = _line("12345 Musterstadt", (68.0, 170.0, 156.0, 180.0))
    assert not _should_merge_lines(l1, l2, col_width=180.0, vr_label="header")
    assert not _should_merge_lines(l2, l3, col_width=180.0, vr_label="header")

    # Transaction details in borderless table keep separate rows
    slines = [
        _line("KBS 93048111 KRT0001/12.15", (157.0, 470.0, 285.0, 481.0)),
        _line("09.09. 12:30 TA-NR- 44923", (157.0, 483.0, 270.0, 494.0)),
        _line("MSGID+35434431143-3143131-19", (157.0, 536.0, 290.0, 547.0)),
        _line("NBOFTX+0000047", (157.0, 549.0, 240.0, 560.0)),
    ]
    blocks: list[BlockIR] = []
    _emit_borderless_table_blocks(0, slines, (150.0, 465.0, 310.0, 570.0), 8.0, blocks, source_layer="ocr_image")
    texts = [b.raw_src_text for b in blocks]
    assert "KBS 93048111 KRT0001/12.15" in texts
    assert "MSGID+35434431143-3143131-19" in texts
    assert "NBOFTX+0000047" in texts


def test_find_baseline_rule_ignores_gray_paper_and_inpaint_protects_locked_strokes() -> None:
    from PIL import Image
    from fidelpdf.vision.ocr_inpaint import _find_baseline_rule_run, inpaint_page_image

    # Uniform gray paper (luma ~178) must NOT trigger a fake underline blank.
    gray_paper = np.full((60, 200), 178.0, dtype=np.float32)
    assert _find_baseline_rule_run(gray_paper, 10, 10, 180, 40) is None

    # A true dark underline (luma ~40) on the same gray paper must still be detected.
    gray_with_rule = gray_paper.copy()
    gray_with_rule[36:38, 20:170] = 40.0
    assert _find_baseline_rule_run(gray_with_rule, 10, 10, 180, 40) is not None

    # Overlapping unlocked block below a locked block must not erase the locked block's ink strokes.
    arr = np.full((80, 160, 3), 230, dtype=np.uint8)
    # Draw dark stroke inside locked block y=[16..34] (extending into overlap y=[28..34])
    arr[20:33, 40:120] = 20
    # Draw dark stroke inside unlocked block y=[28..56]
    arr[42:50, 40:120] = 20
    locked_blk = BlockIR(
        id="p0_b1",
        source_layer="ocr_image",
        src_bbox=[20.0, 16.0, 140.0, 34.0],
        layout_bbox=[20.0, 16.0, 140.0, 34.0],
        ocr_line_bboxes=[[20.0, 16.0, 140.0, 34.0]],
        src_text="015002-310502/313",
        base_locked=True,
        locked=True,
    )
    unlocked_blk = BlockIR(
        id="p0_b2",
        source_layer="ocr_image",
        src_bbox=[20.0, 28.0, 140.0, 56.0],
        layout_bbox=[20.0, 28.0, 140.0, 56.0],
        ocr_line_bboxes=[[20.0, 28.0, 140.0, 56.0]],
        src_text="BEZUGSGEBUEHR",
        base_locked=False,
        locked=False,
    )
    out = np.asarray(inpaint_page_image(Image.fromarray(arr), 160.0, 80.0, [locked_blk, unlocked_blk]))
    # Locked stroke inside the overlap band y=[29..32] must stay dark (<60), while unlocked stroke y=[44..48] is erased (>180).
    assert float(np.mean(out[29:32, 50:110])) < 60.0
    assert float(np.mean(out[44:48, 50:110])) > 180.0


def test_borderless_table_splits_rows_with_own_column_siblings_and_locks_eq_amounts() -> None:
    # Mimic Truist Account Summary (right-column amounts) and SBI Netbank (YYYY年MM月DD日 rows)
    slines = [
        _line("Other withdrawals, debits and service charges", (27.4, 352.8, 200.4, 362.0)),
        _line("- 45,339.14", (420.0, 352.8, 470.0, 362.0)),
        _line("Deposits, credits and interest", (27.4, 363.0, 148.0, 372.3)),
        _line("+ 32,822.67", (420.0, 363.0, 470.0, 372.3)),
    ]
    blocks: list[BlockIR] = []
    _emit_borderless_table_blocks(0, slines, (20.0, 345.0, 480.0, 380.0), 8.5, blocks, source_layer="vector_text")
    texts = [b.raw_src_text for b in blocks]
    assert "Other withdrawals, debits and service charges" in texts
    assert "Deposits, credits and interest" in texts

    # Pass 4 must lock leading-equals amounts like "= $1,929.02"
    eq_blk = BlockIR(
        id="p0_b1",
        raw_src_text="= $1,929.02",
        src_text="= $1,929.02",
        src_bbox=[400.0, 375.0, 470.0, 385.0],
        layout_bbox=[400.0, 375.0, 470.0, 385.0],
    )
    page = PageIR(
        page_index=0,
        width=612.0,
        height=792.0,
        media_box=[0.0, 0.0, 612.0, 792.0],
        crop_box=[0.0, 0.0, 612.0, 792.0],
        blocks=[eq_blk],
    )
    apply_pass4_guard(page, [])
    assert eq_blk.locked is True


def test_pure_red_title_not_stripped_and_red_seal_box_detected() -> None:
    from fidelpdf.vision.ocr_inpaint import _estimate_fg_bg_rgb, _estimate_ink_height_pt, _is_red_seal_box

    # Pure red title strokes (~20% area) with pink anti-aliased fringe pixels on white paper
    img = np.full((60, 160, 3), 255, dtype=np.uint8)
    for x in range(24, 136, 14):
        img[10:50, x - 1 : x + 4] = (242, 214, 218)  # pink anti-alias halo (R-max(G,B) < 35)
        img[12:48, x : x + 3] = (200, 10, 30)        # vivid red core stroke
    fg, _bg = _estimate_fg_bg_rgb(img, 10, 6, 150, 54)
    assert fg[0] >= 180 and fg[1] <= 40, f"Pure red title got tinted to {fg}"
    h_est = _estimate_ink_height_pt(img, 10, 6, 150, 54, sy=0.5, fallback_h=24.0)
    assert h_est >= 16.0, f"Pure red title height shrank to {h_est}"

    # Red square seal enclosing short red text -> True; bare red text without border -> False
    assert not _is_red_seal_box(img, 20, 10, 140, 50, (200, 10, 30), "見本")
    seal_img = np.full((80, 80, 3), 255, dtype=np.uint8)
    seal_img[10:12, 10:70] = (210, 40, 40)
    seal_img[68:70, 10:70] = (210, 40, 40)
    seal_img[10:70, 10:12] = (210, 40, 40)
    seal_img[10:70, 68:70] = (210, 40, 40)
    seal_img[30:50, 24:56] = (210, 40, 40)
    assert _is_red_seal_box(seal_img, 24, 30, 56, 50, (210, 40, 40), "発行印")


def test_inpaint_table_rule_does_not_bleed_gray_shadow_into_cell() -> None:
    from PIL import Image
    from fidelpdf.vision.ocr_inpaint import inpaint_page_image

    # White cell with slight paper noise (forces TELEA path) bounded by a dark horizontal rule at y=42
    rng = np.random.default_rng(42)
    arr = np.clip(250 + rng.integers(-4, 4, size=(60, 200, 3)), 240, 255).astype(np.uint8)
    arr[42:44, 0:200] = 15   # full-width black table rule
    for x in range(32, 120, 8):
        arr[24:41, x : x + 2] = 25  # thin glyph strokes touching just above the rule
    blk = BlockIR(
        id="p0_b1",
        source_layer="ocr_image",
        block_type="table_cell",
        src_bbox=[25.0, 20.0, 130.0, 44.0],
        layout_bbox=[25.0, 20.0, 130.0, 44.0],
        ocr_line_bboxes=[[25.0, 20.0, 130.0, 44.0]],
        src_text="SBI Hybrid Deposit",
        base_locked=False,
        locked=False,
    )
    out = np.asarray(inpaint_page_image(Image.fromarray(arr), 200.0, 60.0, [blk]))
    # Interior just above the rule (y=36..40) must stay clean bright (>220), no dark TELEA bleed
    assert float(np.mean(out[36:40, 35:115])) > 220.0
    # The horizontal rule itself at y=42..44 must remain sharp and dark (<60)
    assert float(np.mean(out[42:44, 35:115])) < 60.0


def test_split_text_at_ratios_and_red_seal_preserved_under_black_text() -> None:
    from PIL import Image
    from fidelpdf.vision.ocr_inpaint import _split_text_at_ratios, inpaint_page_image

    parts = _split_text_at_ratios("2026年08月03日SBIハイブリッド預金", [0.43])
    assert parts == ["2026年08月03日", "SBIハイブリッド預金"]

    # Non-red text block overlapping a red stamp border must not erase the red stamp pixels.
    arr = np.full((60, 160, 3), 255, dtype=np.uint8)
    for x in range(20, 100, 8):
        arr[20:36, x : x + 2] = 20        # black text strokes
    arr[16:44, 120:124] = (210, 30, 30)   # red stamp vertical edge inside the text box
    blk = BlockIR(
        id="p0_b1",
        source_layer="ocr_image",
        src_bbox=[15.0, 14.0, 130.0, 46.0],
        layout_bbox=[15.0, 14.0, 130.0, 46.0],
        ocr_line_bboxes=[[15.0, 14.0, 130.0, 46.0]],
        src_text="3-2-1 Roppongi",
        style={"color_rgb": [20, 20, 20]},
        base_locked=False,
        locked=False,
    )
    out = np.asarray(inpaint_page_image(Image.fromarray(arr), 160.0, 60.0, [blk]))
    # Red stamp edge at x=120..124 must stay vivid red
    assert float(np.mean(out[20:40, 120:124, 0])) > 180.0
    assert float(np.mean(out[20:40, 120:124, 1])) < 70.0
    # Black text strokes at x=20..90 must be cleanly erased
    assert float(np.mean(out[22:34, 20:90])) > 235.0


def test_fix067_dnt_script_guard_table_junction_rule_and_ocr_font_harmonization() -> None:
    from types import SimpleNamespace
    from fidelpdf.passes.pass6_translator import _sanitize_do_not_translate
    from fidelpdf.vision.ocr_inpaint import _build_external_rule_preserve_mask, _harmonize_ocr_font_sizes

    # 1. DNT must drop foreign-script entries (e.g. Japanese product/currency terms) for non-CJK targets.
    dnt_en = _sanitize_do_not_translate(
        ["ドコモSMTBネッ下銀行", "SBIハイブリッド預金", "NZドル", "SMTB", "ATM"],
        "ドコモSMTBネッ下銀行 SBIハイブリッド預金 NZドル SMTB ATM",
        None,
        target_lang="en",
    )
    assert dnt_en == ["SMTB", "ATM"]

    # 2. Horizontal table rule crossing a vertical divider '+' junction must stay intact inside narrow cell.
    bgr = np.full((80, 240, 3), 255, dtype=np.uint8)
    bgr[50:52, 10:230] = 15  # continuous horizontal table rule
    bgr[10:70, 90:92] = 15   # vertical divider creating '+' junction at x=90..91
    rp = _build_external_rule_preserve_mask(bgr, [(10, 26, 91, 54, True)], sx=1.0, sy=1.0)
    assert float(np.mean(rp[50:52, 15:85] > 0)) > 0.90

    # 3. OCR font harmonization: Kana+Kanji prose line stacked on body line + same-row table headers.
    lines = [
        SimpleNamespace(text="2026年08月03日", font_size=7.9, bbox=[15.0, 205.0, 88.0, 217.0]),
        SimpleNamespace(text="2026年08月03日", font_size=7.9, bbox=[15.0, 217.0, 88.0, 229.0]),
        SimpleNamespace(text="2026年08月03日", font_size=7.9, bbox=[15.0, 229.0, 88.0, 241.0]),
        SimpleNamespace(text="2026年08月03日", font_size=7.9, bbox=[15.0, 241.0, 88.0, 253.0]),
        SimpleNamespace(text="2026年08月03日", font_size=7.9, bbox=[15.0, 253.0, 88.0, 265.0]),
        SimpleNamespace(text="東京都港区六本木3丁目2番1号", font_size=7.9, bbox=[400.0, 77.5, 548.0, 95.5]),
        SimpleNamespace(text="株式会社ドコモSMTBネッ下銀行", font_size=12.9, bbox=[400.0, 62.0, 558.0, 82.5]),
        SimpleNamespace(text="日付", font_size=10.1, bbox=[15.0, 192.0, 80.0, 206.0]),
        SimpleNamespace(text="内容", font_size=11.8, bbox=[90.0, 192.0, 200.0, 207.0]),
        SimpleNamespace(text="残高", font_size=11.4, bbox=[500.0, 192.0, 550.0, 207.0]),
    ]
    _harmonize_ocr_font_sizes(lines)
    assert lines[6].font_size == 7.9
    assert lines[7].font_size == lines[8].font_size == lines[9].font_size == 11.4
