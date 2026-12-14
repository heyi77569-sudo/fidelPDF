"""Regression guard: malformed /ToUnicode CMap bfranges must never crash the parser.

Real-world PDFs (observed on an Elsevier two-column article) contain bfranges whose destination
is a 32-bit sentinel such as ``<FFFFFFFF>``. ``chr(0xFFFFFFFF + off)`` raises ``OverflowError``
(not ``ValueError``), which used to abort the whole document during Pass 2.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pikepdf

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from fidelpdf.passes.pass2_parser import _parse_tounicode_cmap  # noqa: E402


def _cmap_stream(body: str) -> tuple[pikepdf.Pdf, object]:
    """Build a CMap stream; the owning Pdf must stay referenced or the stream is invalidated."""
    pdf = pikepdf.new()
    payload = (
        "/CIDInit /ProcSet findresource begin\n"
        "begincmap\n"
        "1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
        f"{body}\n"
        "endcmap\n"
    ).encode("latin1")
    return pdf, pdf.make_stream(payload)


def test_bfrange_with_huge_destination_is_skipped_not_fatal() -> None:
    pdf, stream = _cmap_stream(
        "2 beginbfrange\n"
        "<0000> <0002> <0041>\n"
        "<0010> <0012> <FFFFFFFF>\n"
        "endbfrange"
    )
    mapping = _parse_tounicode_cmap(stream)
    assert pdf is not None
    assert mapping[0x00] == "A"
    assert mapping[0x01] == "B"
    assert mapping[0x02] == "C"
    # 越界目标码位必须被丢弃，而不是让整份文档解析失败
    assert 0x10 not in mapping
    assert 0x12 not in mapping


def test_bfrange_destination_overflowing_by_offset_is_clamped() -> None:
    _, stream = _cmap_stream("1 beginbfrange\n<0020> <0023> <10FFFE>\nendbfrange")
    mapping = _parse_tounicode_cmap(stream)
    assert mapping[0x20] == chr(0x10FFFE)
    assert mapping[0x21] == chr(0x10FFFF)
    # 0x22 / 0x23 会越过 U+10FFFF，必须被跳过
    assert 0x22 not in mapping
    assert 0x23 not in mapping


def test_bfchar_and_normal_bfrange_still_parse() -> None:
    _, stream = _cmap_stream(
        "1 beginbfchar\n<0003> <30AC>\nendbfchar\n"
        "1 beginbfrange\n<0008> <0009> <0027>\nendbfrange"
    )
    mapping = _parse_tounicode_cmap(stream)
    assert mapping[0x03] == "\u30ac"
    assert mapping[0x08] == "'"
    assert mapping[0x09] == "("
