"""Pass 8: HarfBuzz shaping, fontTools TrueType subsetting, and CIDFontType2 + ToUnicode embedding."""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import pikepdf
import uharfbuzz as hb
from fontTools.subset import Options, Subsetter
from fontTools.ttLib import TTCollection, TTFont

from fidelpdf.fonts.resolver import FontSpec, detect_script


@dataclass(frozen=True)
class ShapedRun:
    gids: list[int]
    x_advances: list[float]   # in 1000-em PDF units
    x_offsets: list[float]    # in 1000-em PDF units
    total_advance_em: float   # total advance in 1000-em units
    gid_to_text: dict[int, str]


@lru_cache(maxsize=32)
def _load_font_bytes_and_upem(path: str, font_number: int) -> tuple[bytes, int]:
    fp = Path(path)
    if fp.suffix.lower() == ".ttc":
        ttc = TTCollection(str(fp))
        tt = ttc.fonts[font_number]
        buf = io.BytesIO()
        tt.save(buf)
        raw = buf.getvalue()
        upem = int(tt["head"].unitsPerEm)
        return raw, upem
    raw = fp.read_bytes()
    tt = TTFont(io.BytesIO(raw), lazy=True)
    upem = int(tt["head"].unitsPerEm)
    return raw, upem


@lru_cache(maxsize=32)
def _get_hb_font(path: str, font_number: int) -> tuple[hb.Font, int]:
    raw, upem = _load_font_bytes_and_upem(path, font_number)
    blob = hb.Blob(raw)
    face = hb.Face(blob, 0)
    font = hb.Font(face)
    return font, upem


def shape_text(
    spec: FontSpec,
    text: str,
    letter_spacing_em: float = 0.0,
) -> ShapedRun:
    """Shape `text` with HarfBuzz using the given FontSpec (returns 1000-em advances)."""
    hb_font, upem = _get_hb_font(spec.path, spec.font_number)
    return _shape_with_hb_font(hb_font, upem, text, letter_spacing_em)


def _shape_with_hb_font(
    hb_font: hb.Font,
    upem: int,
    text: str,
    letter_spacing_em: float = 0.0,
) -> ShapedRun:
    if not text:
        return ShapedRun([], [], [], 0.0, {})
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    if detect_script(text) == "rtl":
        buf.direction = "rtl"
    hb.shape(hb_font, buf)
    infos = buf.glyph_infos
    positions = buf.glyph_positions
    scale = 1000.0 / max(upem, 1)
    ls_em = letter_spacing_em * 1000.0

    # Map clusters to original text slices for accurate ToUnicode on ligatures
    clusters = [info.cluster for info in infos]
    is_rtl = buf.direction == "rtl"
    unique_clusters = sorted(set(clusters))
    cluster_slice: dict[int, str] = {}
    for ci, c_start in enumerate(unique_clusters):
        c_end = unique_clusters[ci + 1] if ci + 1 < len(unique_clusters) else len(text)
        cluster_slice[c_start] = text[c_start:c_end]

    gids: list[int] = []
    x_advs: list[float] = []
    x_offs: list[float] = []
    gid_to_text: dict[int, str] = {}
    total_adv = 0.0

    for idx, (info, pos) in enumerate(zip(infos, positions)):
        gid = int(info.codepoint)
        adv = float(pos.x_advance) * scale + (ls_em if idx < len(infos) - 1 else 0.0)
        off = float(pos.x_offset) * scale
        gids.append(gid)
        x_advs.append(adv)
        x_offs.append(off)
        total_adv += adv
        cl = int(info.cluster)
        if gid not in gid_to_text and cl in cluster_slice and cluster_slice[cl]:
            gid_to_text[gid] = cluster_slice[cl]
    return ShapedRun(gids, x_advs, x_offs, total_adv, gid_to_text)


def _build_tounicode_stream(gid_map: dict[int, str]) -> bytes:
    entries = sorted((gid, txt) for gid, txt in gid_map.items() if txt)
    lines = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin",
        "begincmap",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        "/CMapName /Adobe-Identity-UCS def",
        "/CMapType 2 def",
        "1 begincodespacerange",
        "<0000> <FFFF>",
        "endcodespacerange",
    ]
    for i in range(0, len(entries), 100):
        batch = entries[i : i + 100]
        lines.append(f"{len(batch)} beginbfchar")
        for gid, txt in batch:
            uhex = txt.encode("utf-16-be").hex().upper()
            lines.append(f"<{gid:04X}> <{uhex}>")
        lines.append("endbfchar")
    lines.extend(["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"])
    return ("\n".join(lines) + "\n").encode("ascii")


@dataclass
class EmbeddedFontHandle:
    resource_name: str
    spec: FontSpec
    hb_font: hb.Font
    upem: int
    font_dict: pikepdf.Dictionary
    default_widths_1000: dict[int, int]
    # Baseline anchor: real (subset) hhea ascent/descent in em. Pass 9 uses these instead of
    # the hard-coded 0.85 estimate so CJK and Latin fonts sit on the same baseline.
    ascent_em: float = 0.85
    descent_em: float = 0.2

    def shape_line(self, text: str, letter_spacing_em: float = 0.0) -> ShapedRun:
        return _shape_with_hb_font(self.hb_font, self.upem, text, letter_spacing_em)


def subset_and_embed_font(
    pdf: pikepdf.Pdf,
    spec: FontSpec,
    used_texts: list[str],
    resource_name: str,
) -> EmbeddedFontHandle:
    """Subset TrueType font for `used_texts` and embed Type0/CIDFontType2 + ToUnicode in `pdf`."""
    raw_full, _ = _load_font_bytes_and_upem(spec.path, spec.font_number)
    tt = TTFont(io.BytesIO(raw_full))
    full_hb, upem = _get_hb_font(spec.path, spec.font_number)

    unicodes: set[int] = {0x20}
    glyph_names: set[str] = set()
    glyph_order = tt.getGlyphOrder()
    for txt in used_texts:
        for ch in txt:
            unicodes.add(ord(ch))
        run = _shape_with_hb_font(full_hb, upem, txt)
        for gid in run.gids:
            if 0 <= gid < len(glyph_order):
                glyph_names.add(glyph_order[gid])

    opts = Options()
    opts.retain_gids = False
    opts.notdef_outline = True
    opts.layout_features = ["*"]
    opts.name_IDs = ["*"]
    logging.getLogger("fontTools.subset").setLevel(logging.ERROR)
    subsetter = Subsetter(opts)
    subsetter.populate(unicodes=unicodes, glyphs=glyph_names)
    subsetter.subset(tt)

    sub_buf = io.BytesIO()
    tt.save(sub_buf)
    sub_bytes = sub_buf.getvalue()

    sub_tt = TTFont(io.BytesIO(sub_bytes))
    sub_upem = int(sub_tt["head"].unitsPerEm)
    scale = 1000.0 / max(sub_upem, 1)
    sub_hb = hb.Font(hb.Face(hb.Blob(sub_bytes), 0))

    gid_to_text: dict[int, str] = {}
    for txt in used_texts:
        run = _shape_with_hb_font(sub_hb, sub_upem, txt)
        for gid, gtxt in run.gid_to_text.items():
            gid_to_text.setdefault(gid, gtxt)

    cmap = sub_tt.getBestCmap() or {}
    sub_gorder = sub_tt.getGlyphOrder()
    gname_to_gid = {gname: idx for idx, gname in enumerate(sub_gorder)}
    for cp, gname in sorted(cmap.items()):
        if 0x2F00 <= cp <= 0x2FDF:
            continue  # Skip Kangxi Radicals so standard CJK unified ideographs win
        gid = gname_to_gid.get(gname)
        if gid is not None and gid not in gid_to_text:
            gid_to_text[gid] = chr(cp)

    hmtx = sub_tt["hmtx"].metrics
    widths_1000: dict[int, int] = {}
    w_pairs: list[Any] = []
    for gid, gname in enumerate(sub_gorder):
        adv_raw = hmtx[gname][0] if gname in hmtx else 500
        w_val = int(round(adv_raw * scale))
        widths_1000[gid] = w_val
        w_pairs.append(gid)
        w_pairs.append(pikepdf.Array([w_val]))

    hhea = sub_tt["hhea"]
    head = sub_tt["head"]
    bbox = [int(round(v * scale)) for v in (head.xMin, head.yMin, head.xMax, head.yMax)]
    ascent = int(round(hhea.ascent * scale))
    descent = int(round(hhea.descent * scale))

    font_file = pdf.make_stream(sub_bytes)
    font_file["/Length1"] = len(sub_bytes)

    sub_tag = f"FIDELP+{spec.ps_name[:28]}"
    fd = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/FontDescriptor"),
                "/FontName": pikepdf.Name(f"/{sub_tag}"),
                "/Flags": 4,
                "/FontBBox": pikepdf.Array(bbox),
                "/ItalicAngle": 0,
                "/Ascent": ascent,
                "/Descent": descent,
                "/CapHeight": int(round(ascent * 0.85)),
                "/StemV": 80,
                "/FontFile2": font_file,
            }
        )
    )
    cid_font = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/CIDFontType2"),
                "/BaseFont": pikepdf.Name(f"/{sub_tag}"),
                "/CIDSystemInfo": pikepdf.Dictionary(
                    {"/Registry": "Adobe", "/Ordering": "Identity", "/Supplement": 0}
                ),
                "/FontDescriptor": fd,
                "/DW": 1000,
                "/W": pikepdf.Array(w_pairs),
                "/CIDToGIDMap": pikepdf.Name("/Identity"),
            }
        )
    )
    tounicode_stream = pdf.make_stream(_build_tounicode_stream(gid_to_text))
    type0 = pdf.make_indirect(
        pikepdf.Dictionary(
            {
                "/Type": pikepdf.Name("/Font"),
                "/Subtype": pikepdf.Name("/Type0"),
                "/BaseFont": pikepdf.Name(f"/{sub_tag}"),
                "/Encoding": pikepdf.Name("/Identity-H"),
                "/DescendantFonts": pikepdf.Array([cid_font]),
                "/ToUnicode": tounicode_stream,
            }
        )
    )
    return EmbeddedFontHandle(
        resource_name=resource_name,
        spec=spec,
        hb_font=sub_hb,
        upem=sub_upem,
        font_dict=type0,
        default_widths_1000=widths_1000,
        ascent_em=ascent / 1000.0,
        descent_em=abs(descent) / 1000.0,
    )
