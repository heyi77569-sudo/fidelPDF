"""受保护 token（上标 / 量词 / URL）的字形必须进入字体子集，否则渲染成小方块。

真实语料回归（`stanford_ai_index_report_2026_en.pdf` 第 113 页）：块文本里是
`{{KEEP_0}}` 占位符，画布上真正写的是 `ptok.text = "34"`。Pass 9 收集子集时只
把占位符塞进 `used_texts`，数字字形被 subsetter 丢掉 → gid 0 → .notdef 方块。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pikepdf

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from fidelpdf.ir.schema import (  # noqa: E402
    BlockIR,
    BlockStyle,
    IRDocument,
    PageIR,
    PagePreflight,
    ProtectedToken,
    TypesetResult,
)
from fidelpdf.passes.pass9_writer import run_pass9_write  # noqa: E402


def _clean_base(path: Path) -> Path:
    pdf = pikepdf.new()
    page = pdf.add_blank_page(page_size=(595.0, 842.0))
    page["/Resources"] = pikepdf.Dictionary({})
    page.Contents = pdf.make_stream(b"")
    pdf.save(path)
    return path


def _ir_with_superscript() -> IRDocument:
    block = BlockIR(
        id="b1",
        src_bbox=[50.0, 100.0, 400.0, 140.0],
        layout_bbox=[50.0, 100.0, 400.0, 140.0],
        src_text="Accuracy 34",
        dst_text="准确率 {{KEEP_0}}",
        protected_tokens={
            "{{KEEP_0}}": ProtectedToken(kind="superscript", text="34", size_ratio=0.58, rise_ratio=0.35)
        },
        style=BlockStyle(font_size=10.0, line_height=1.2),
        typeset_result=TypesetResult(
            fitted_font_size=10.0,
            fitted_line_height=1.2,
            lines=["准确率 34"],
            line_tokens=[["准确率", " ", "{{KEEP_0}}"]],
        ),
    )
    page = PageIR(
        page_index=0,
        width=595.0,
        height=842.0,
        media_box=[0.0, 0.0, 595.0, 842.0],
        crop_box=[0.0, 0.0, 595.0, 842.0],
        preflight=PagePreflight(page_type="native", route_channel="native_vector"),
        blocks=[block],
    )
    return IRDocument(job_id="notdef", doc_meta={"source_pdf": "s.pdf", "target_lang": "zh"}, pages=[page])


def test_superscript_token_text_reaches_font_subset(tmp_path: Path) -> None:
    clean = _clean_base(tmp_path / "clean.pdf")
    out = tmp_path / "out.pdf"

    run_pass9_write(clean, clean, _ir_with_superscript(), out, mode="mono")

    pdf = pikepdf.open(out)
    try:
        contents = pdf.pages[0].Contents
        raw = b"".join(
            bytes(s.read_bytes()) for s in (contents if isinstance(contents, pikepdf.Array) else [contents])
        )
    finally:
        pdf.close()
    text = raw.decode("latin1")
    gids = [m.group(1) for m in re.finditer(r"<([0-9A-F]{4})>", text)]
    assert gids, "overlay 里没有任何字形，测试前提不成立"
    # gid 0 是 .notdef —— 渲染出来就是小方块
    assert "0000" not in gids, f"出现 .notdef 字形（缺子集）: {text[:400]}"
    # 上标字形必须真的画出来（3 和 4 各一个）
    assert len(gids) >= len("准确率34"), gids
