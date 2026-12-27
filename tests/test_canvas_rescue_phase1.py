"""Comprehensive regression tests for Phase 1 Canvas Rescue & Interaction UX (FIX-075)."""

from __future__ import annotations

import time
from pathlib import Path

import pypdfium2 as pdfium
from fastapi.testclient import TestClient

from fidelpdf.ir.schema import ProtectedToken
from fidelpdf.ir.workspace import JobWorkspace
from fidelpdf.server.app import create_app


def _create_mock_job(client: TestClient, src_pdf: Path, dst_lang: str = "zh") -> tuple[str, dict]:
    with open(src_pdf, "rb") as f:
        resp = client.post(
            "/api/v1/jobs",
            files={"file": ("sample.pdf", f, "application/pdf")},
            data={"src_lang": "en", "dst_lang": dst_lang, "preset": "general", "provider": "mock"},
        )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]
    ir_data = None
    for _ in range(40):
        r = client.get(f"/api/v1/jobs/{job_id}/ir?lang={dst_lang}")
        if r.status_code == 200:
            cand = r.json()
            if cand["pages"][0]["blocks"] and cand["pages"][0]["blocks"][0]["dst_text"] is not None:
                ir_data = cand
                break
        time.sleep(0.1)
    assert ir_data is not None
    return job_id, ir_data


def _export_pdf_text(client: TestClient, job_id: str, lang: str = "zh") -> str:
    r_exp = client.post(f"/api/v1/jobs/{job_id}/export", json={"lang": lang, "mode": "mono"})
    assert r_exp.status_code == 200
    dl = client.get(r_exp.json()["download_url"])
    assert dl.status_code == 200
    doc = pdfium.PdfDocument(dl.content)
    try:
        return doc[0].get_textpage().get_text_range()
    finally:
        doc.close()


def test_static_canvas_assets_and_ui_contracts(tmp_path: Path) -> None:
    app = create_app(workspace_root=tmp_path / "ws_static")
    client = TestClient(app)

    r_css = client.get("/static/canvas_tools.css")
    assert r_css.status_code == 200 and "#canvasDock" in r_css.text and "#ctxFloatBar" in r_css.text
    r_js = client.get("/static/canvas_tools.js")
    assert r_js.status_code == 200 and "window.CanvasTools" in r_js.text and "openInlineEditor" in r_js.text
    assert client.get("/static/../app.py").status_code == 404

    html = client.get("/").text
    for token in (
        '/static/canvas_tools.css',
        '/static/canvas_tools.js',
        'id="canvasDock"',
        'id="dockUndo"',
        'id="dockRedo"',
        'id="dockSplit"',
        'id="dockPeek"',
        'id="btnSampleBg"',
        'id="btnErase"',
        'id="btnSplitCursor"',
        'id="btnValignMiddle"',
        "window.FidelCanvasHost =",
    ):
        assert token in html


def test_erase_vs_lock_page_bypass_sample_bg_and_undo_redo(tmp_path: Path, make_sample_pdf) -> None:
    src = make_sample_pdf()
    app = create_app(workspace_root=tmp_path / "ws_rescue")
    client = TestClient(app)
    job_id, ir_data = _create_mock_job(client, src, "zh")

    bid = ir_data["pages"][0]["blocks"][0]["id"]
    rev = ir_data["ir_revision"]
    orig_txt = _export_pdf_text(client, job_id)
    assert "[译] XR-900 Industrial Manual" in orig_txt

    # 1. Thoroughly erase block -> neither source nor translation appears in exported PDF.
    r_er = client.patch(
        f"/api/v1/jobs/{job_id}/ir?lang=zh",
        json={"ir_revision": rev, "blocks": [{"id": bid, "erased": True}]},
    )
    assert r_er.status_code == 200
    assert r_er.json()["history"]["can_undo"] is True
    erased_txt = _export_pdf_text(client, job_id)
    assert "XR-900 Industrial Manual" not in erased_txt

    # 2. Undo erase -> translated text returns cleanly.
    r_u1 = client.post(f"/api/v1/jobs/{job_id}/history/undo?lang=zh")
    assert r_u1.status_code == 200
    assert r_u1.json()["history"]["can_redo"] is True
    assert "[译] XR-900 Industrial Manual" in _export_pdf_text(client, job_id)

    # 3. Redo erase -> text disappears again.
    r_r1 = client.post(f"/api/v1/jobs/{job_id}/history/redo?lang=zh")
    assert r_r1.status_code == 200
    assert "XR-900 Industrial Manual" not in _export_pdf_text(client, job_id)

    # Undo once so block is active for sample-bg and bypass tests.
    assert client.post(f"/api/v1/jobs/{job_id}/history/undo?lang=zh").status_code == 200

    # 4. Sample outer 3px background RGB (white page -> near [255, 255, 255]).
    r_bg = client.post(f"/api/v1/jobs/{job_id}/blocks/{bid}/sample-bg", json={"lang": "zh", "apply": True})
    assert r_bg.status_code == 200
    rgb = r_bg.json()["sampled_rgb"]
    assert len(rgb) == 3 and all(c >= 245 for c in rgb)
    b_after = r_bg.json()["updated_pages"][0]["blocks"][0]
    assert b_after["style"]["bg_color_rgb"] == rgb and b_after["user_edited"] is True

    # 5. Whole-page bypass original -> exported PDF restores raw English original verbatim.
    r_bp = client.post(f"/api/v1/jobs/{job_id}/pages/0/mode", json={"lang": "zh", "bypass_original": True})
    assert r_bp.status_code == 200
    bp_txt = _export_pdf_text(client, job_id)
    assert "XR-900 Industrial Manual" in bp_txt and "[译]" not in bp_txt

    # Undo bypass -> translated text returns.
    r_ubp = client.post(f"/api/v1/jobs/{job_id}/history/undo?lang=zh")
    assert r_ubp.status_code == 200
    assert "[译] XR-900 Industrial Manual" in _export_pdf_text(client, job_id)


def test_merge_blocks_renumbers_keep_tokens_and_supports_undo(tmp_path: Path, make_sample_pdf) -> None:
    src = make_sample_pdf()
    ws_root = tmp_path / "ws_merge"
    app = create_app(workspace_root=ws_root)
    client = TestClient(app)
    job_id, ir_data = _create_mock_job(client, src, "zh")

    blocks = ir_data["pages"][0]["blocks"]
    assert len(blocks) >= 2
    b0_id, b1_id = blocks[0]["id"], blocks[1]["id"]
    orig_count = len(blocks)

    # Seed colliding {{KEEP_0}} tokens in both blocks to verify collision-free renumbering.
    ws = JobWorkspace(ws_root / job_id)
    ir = ws.load_lang_ir("zh")
    ir.pages[0].blocks[0].src_text = "Model {{KEEP_0}} ready"
    ir.pages[0].blocks[0].dst_text = "型号 {{KEEP_0}} 就绪"
    ir.pages[0].blocks[0].protected_tokens = {"{{KEEP_0}}": ProtectedToken(text="XR-900", kind="model")}
    ir.pages[0].blocks[1].src_text = "Price {{KEEP_0}} total"
    ir.pages[0].blocks[1].dst_text = "价格 {{KEEP_0}} 总计"
    ir.pages[0].blocks[1].protected_tokens = {"{{KEEP_0}}": ProtectedToken(text="$1,250.50", kind="currency")}
    ws.save_lang_ir("zh", ir)

    # 0-token concat merge preserves both distinct protected tokens without clobbering.
    r_m = client.post(
        f"/api/v1/jobs/{job_id}/pages/0/blocks/merge",
        json={"lang": "zh", "block_ids": [b0_id, b1_id], "retranslate": False},
    )
    assert r_m.status_code == 200
    body = r_m.json()
    up_blocks = body["updated_pages"][0]["blocks"]
    assert len(up_blocks) == orig_count - 1
    assert len({b["id"] for b in up_blocks}) == len(up_blocks)

    merged = next(b for b in up_blocks if b["id"] == body["merged_block_id"])
    toks = merged["protected_tokens"]
    assert len(toks) == 2
    assert {t["text"] for t in toks.values()} == {"XR-900", "$1,250.50"}
    assert "{{KEEP_0}}" in merged["dst_text"] and "{{KEEP_1}}" in merged["dst_text"]

    # Undo restores original block count cleanly.
    r_undo = client.post(f"/api/v1/jobs/{job_id}/history/undo?lang=zh")
    assert r_undo.status_code == 200
    assert len(r_undo.json()["updated_pages"][0]["blocks"]) == orig_count

    # Merge with AI retranslate (mock provider) also succeeds cleanly.
    r_m2 = client.post(
        f"/api/v1/jobs/{job_id}/pages/0/blocks/merge",
        json={"lang": "zh", "block_ids": [b0_id, b1_id], "retranslate": True, "provider": "mock"},
    )
    assert r_m2.status_code == 200
    assert len(r_m2.json()["updated_pages"][0]["blocks"]) == orig_count - 1


def test_split_block_horizontal_vertical_cursor_and_independent_restore(tmp_path: Path, make_sample_pdf) -> None:
    src = make_sample_pdf()
    ws_root = tmp_path / "ws_split"
    app = create_app(workspace_root=ws_root)
    client = TestClient(app)
    job_id, ir_data = _create_mock_job(client, src, "zh")

    blocks = ir_data["pages"][0]["blocks"]
    orig_count = len(blocks)
    target = blocks[0]
    bid = target["id"]

    # 1. Split horizontally -> produces 2 unique blocks and splits bbox top/bottom.
    mid_y = (target["layout_bbox"][1] + target["layout_bbox"][3]) * 0.5
    r_sh = client.post(
        f"/api/v1/jobs/{job_id}/blocks/{bid}/split",
        json={"lang": "zh", "axis": "horizontal", "split_pos_pt": mid_y, "retranslate": False},
    )
    assert r_sh.status_code == 200
    sh = r_sh.json()
    assert len(sh["block_ids"]) == 2
    up_blocks = sh["updated_pages"][0]["blocks"]
    assert len(up_blocks) == orig_count + 1
    assert len({b["id"] for b in up_blocks}) == len(up_blocks)

    # Undo horizontal split -> back to orig_count.
    r_u = client.post(f"/api/v1/jobs/{job_id}/history/undo?lang=zh")
    assert r_u.status_code == 200
    assert len(r_u.json()["updated_pages"][0]["blocks"]) == orig_count

    # 2. Split vertically -> partitions vector stream_op_refs so locking ONLY the 1st half keeps 2nd half translated!
    mid_x = (target["layout_bbox"][0] + target["layout_bbox"][2]) * 0.5
    r_sv = client.post(
        f"/api/v1/jobs/{job_id}/blocks/{bid}/split",
        json={"lang": "zh", "axis": "vertical", "split_pos_pt": mid_x, "retranslate": False},
    )
    assert r_sv.status_code == 200
    id1, id2 = r_sv.json()["block_ids"]
    ws = JobWorkspace(ws_root / job_id)
    ir_after = ws.load_lang_ir("zh")
    b1 = next(b for b in ir_after.pages[0].blocks if b.id == id1)
    b2 = next(b for b in ir_after.pages[0].blocks if b.id == id2)
    assert b1.layout_bbox[2] <= b2.layout_bbox[0] + 0.05
    assert len(b1.stream_op_refs) > 0 and len(b2.stream_op_refs) > 0

    # Lock only b1 -> b1 restores original fragment while b2 remains translated!
    r_lock1 = client.patch(
        f"/api/v1/jobs/{job_id}/ir?lang=zh",
        json={"ir_revision": ir_after.ir_revision, "blocks": [{"id": id1, "locked": True}]},
    )
    assert r_lock1.status_code == 200 and r_lock1.json()["base_pdf_updated"] is True

    # 3. Cursor split on a freshly edited block.
    r_edit = client.patch(
        f"/api/v1/jobs/{job_id}/ir?lang=zh",
        json={"ir_revision": r_lock1.json()["ir_revision"], "blocks": [{"id": id2, "dst_text": "前半段内容后半段内容"}]},
    )
    assert r_edit.status_code == 200
    r_sc = client.post(
        f"/api/v1/jobs/{job_id}/blocks/{id2}/split",
        json={"lang": "zh", "axis": "cursor", "cursor_index": 5, "retranslate": False},
    )
    assert r_sc.status_code == 200
    c_id1, c_id2 = r_sc.json()["block_ids"]
    cb1 = next(b for b in r_sc.json()["updated_pages"][0]["blocks"] if b["id"] == c_id1)
    cb2 = next(b for b in r_sc.json()["updated_pages"][0]["blocks"] if b["id"] == c_id2)
    assert cb1["dst_text"] == "前半段内容" and cb2["dst_text"] == "后半段内容"


def test_fix076_empty_patch_narrow_split_guard_base_locked_merge_and_bypass_retranslate(
    tmp_path: Path, make_sample_pdf, monkeypatch
) -> None:
    monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)
    src = make_sample_pdf()
    ws_root = tmp_path / "ws_fix076"
    app = create_app(workspace_root=ws_root)
    client = TestClient(app)
    job_id, ir_data = _create_mock_job(client, src, "zh")

    # 1. Empty PATCH blocks list returns 200 without IndexError.
    r_empty = client.patch(
        f"/api/v1/jobs/{job_id}/ir?lang=zh",
        json={"ir_revision": ir_data["ir_revision"], "blocks": []},
    )
    assert r_empty.status_code == 200 and r_empty.json()["updated_pages"] == []

    # 2. Horizontal split on a 10pt single-line block is cleanly rejected with 400.
    ws = JobWorkspace(ws_root / job_id)
    ir = ws.load_lang_ir("zh")
    b0 = ir.pages[0].blocks[0]
    b0.layout_bbox = [b0.layout_bbox[0], b0.layout_bbox[1], b0.layout_bbox[2], b0.layout_bbox[1] + 10.0]
    ws.save_lang_ir("zh", ir)
    r_tiny = client.post(
        f"/api/v1/jobs/{job_id}/blocks/{b0.id}/split",
        json={"lang": "zh", "axis": "horizontal", "retranslate": False},
    )
    assert r_tiny.status_code == 400 and r_tiny.json()["code"] == "ERR_INVALID_SPLIT"

    # 3. Merging an unlocked base_locked=True block into base_locked=False keeps custom CoW base active.
    ir2 = ws.load_lang_ir("zh")
    b_a, b_b = ir2.pages[0].blocks[0], ir2.pages[0].blocks[1]
    b_a.base_locked = False
    b_a.locked = False
    b_b.base_locked = True
    b_b.locked = False
    ws.save_lang_ir("zh", ir2)
    r_m = client.post(
        f"/api/v1/jobs/{job_id}/pages/0/blocks/merge",
        json={"lang": "zh", "block_ids": [b_a.id, b_b.id], "retranslate": False},
    )
    assert r_m.status_code == 200
    ir_merged = ws.load_lang_ir("zh")
    merged_blk = next(b for b in ir_merged.pages[0].blocks if b.id == r_m.json()["merged_block_id"])
    assert merged_blk.base_locked is True and merged_blk.locked is False
    assert ir_merged.pages[0].has_custom_lock_override is True
    assert ws.lang_clean_base_path("zh").exists()

    # 4. Page retranslate skips erased blocks and exits page_bypass_original=True cleanly.
    ir_merged.pages[0].blocks[0].erased = True
    ir_merged.pages[0].blocks[0].dst_text = "SHOULD_STAY_ERASED"
    ws.save_lang_ir("zh", ir_merged)
    assert client.post(f"/api/v1/jobs/{job_id}/pages/0/mode", json={"lang": "zh", "bypass_original": True}).status_code == 200
    r_rp = client.post(
        f"/api/v1/jobs/{job_id}/pages/0/retranslate",
        json={"lang": "zh", "provider": "mock"},
    )
    assert r_rp.status_code == 200
    ir_after = ws.load_lang_ir("zh")
    assert ir_after.pages[0].page_bypass_original is False
    assert ir_after.pages[0].blocks[0].erased is True
    assert ir_after.pages[0].blocks[0].dst_text == "SHOULD_STAY_ERASED"

    # 5. Frontend FIX-076 interaction contracts.
    js = Path("src/fidelpdf/server/static/canvas_tools.js").read_text(encoding="utf-8")
    css = Path("src/fidelpdf/server/static/canvas_tools.css").read_text(encoding="utf-8")
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert "let busyAction = false;" in js
    assert "let splitLastClient = null;" in js
    assert "b.user_edited && Array.isArray(b.style.bg_color_rgb)" in js
    assert "clearMultiSelect," in js
    assert "#leftBody,#rightBody{padding-bottom:74px}" in css
    assert "if (b.locked || b.erased)" in html
