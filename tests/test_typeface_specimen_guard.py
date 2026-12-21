"""Tests for FIX-046: alphabet and Lorem Ipsum typeface specimen locking + page-badge placement."""

from __future__ import annotations

from pathlib import Path

from fidelpdf.passes.pass4_guard import is_typeface_specimen
from fidelpdf.passes.pass6_translator import _looks_translatable
from fidelpdf.pipeline import FidelPDFEngine


def test_is_typeface_specimen_detects_alphabets_and_lorem() -> None:
    specimens = [
        "AaBbCcDdEe",
        "FfGgHhIiJjKkLl MmNnOoPpQq RrSsTtUuVvWw XxYyZz&!@#$%",
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "abcdefghijklmnopqrstuvwxyz",
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ abcdefghijklmnopqrstuvwxyz",
        "Lorem Ipsum Dolor Sit Amet, Consectetur Adipiscing Elit.",
        "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Donec consequat vehicula metus nec sollicitudin.",
    ]
    for s in specimens:
        assert is_typeface_specimen(s) is True, f"expected specimen: {s!r}"
        assert _looks_translatable(s) is False, f"expected non-translatable: {s!r}"

    normal = [
        "The Outfit typefaces should be used on all external-facing products and visuals.",
        "Avoid using Lorem Ipsum in final drafts.",
        "Primary Typeface",
        "APU",
        "ABC",
        "Google Drive Link",
    ]
    for s in normal:
        assert is_typeface_specimen(s) is False, f"false positive specimen: {s!r}"


def test_coral_brand_guidelines_p34_p35_locks_specimens_keeps_prose(tmp_path: Path) -> None:
    pdf_path = Path("corpus/03_brochure_manual/coral_partner_brand_guidelines_en.pdf")
    assert pdf_path.is_file()
    eng = FidelPDFEngine()
    base_ir = eng.parse(pdf_path, tmp_path / "ws", pages_spec="34,35")

    p34 = base_ir.pages[33]
    p35 = base_ir.pages[34]

    # P34: specimens & Lorem Ipsum must be locked; real copy must stay unlocked.
    for b in p34.blocks:
        t = (b.src_text or "").strip()
        if any(k in t for k in ("AaBbCcDdEe", "FfGgHhIiJjKkLl", "Lorem Ipsum", "Lorem ipsum", "0123456789")):
            assert b.locked is True, f"P34 specimen should be locked: {t!r}"
        elif any(k in t for k in ("Typography", "Primary Typeface", "The Outfit typefaces", "Share the font files")):
            assert b.locked is False, f"P34 prose should stay unlocked: {t!r}"

    # P35: all 7 alphabet strips must be locked; labels & prose must stay unlocked.
    alpha_locked = [b for b in p35.blocks if "ABCDEFG" in b.src_text or "abcdefg" in b.src_text]
    assert len(alpha_locked) == 7
    assert all(b.locked for b in alpha_locked)
    for b in p35.blocks:
        if any(k in b.src_text for k in ("Typography", "Typeface Weights", "Outfit: Bold")):
            assert b.locked is False, f"P35 prose should stay unlocked: {b.src_text!r}"


def test_index_html_places_page_badge_above_page_card() -> None:
    html = Path("src/fidelpdf/server/static/index.html").read_text(encoding="utf-8")
    assert ".page-badge{" in html
    assert "top:-23px" in html or "top: -23px" in html
    assert "overflow:visible" in html
