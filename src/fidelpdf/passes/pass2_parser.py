"""Pass 2: StreamAndLayoutParser (pikepdf GState interpreter + PDFium band alignment)."""

from __future__ import annotations

import ctypes
import decimal
import re
from dataclasses import dataclass, field, replace
from typing import Any, Optional

import pikepdf
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw

from fidelpdf.geometry import Matrix, pdf_to_visual_bbox, pdf_to_visual_point
from fidelpdf.ir.schema import CharMap, StreamOpRef, TJSliceItem
from fidelpdf.text_sanitize import sanitize_text


def is_pdf_number(val: Any) -> bool:
    return isinstance(val, (int, float, decimal.Decimal)) and not isinstance(val, bool)


@dataclass(frozen=True)
class GState:
    ctm: Matrix = field(default_factory=Matrix.identity)
    fill_alpha: float = 1.0
    stroke_alpha: float = 1.0
    font_key: str = ""
    font_size: float = 12.0
    char_space: float = 0.0
    word_space: float = 0.0
    h_scale: float = 100.0
    leading: float = 0.0
    rise: float = 0.0
    render_mode: int = 0
    fill_rgb: tuple[int, int, int] = (0, 0, 0)
    fill_cmyk: Optional[tuple[float, float, float, float]] = None
    fill_cs: str = "/DeviceGray"
    parent: Optional["GState"] = None


@dataclass
class StreamGlyph:
    stream_id: str
    op_index: int
    elem_index: int
    code_index: int
    bytes_per_char: int
    code: int
    unicode_guess: str
    vx: float
    vy: float
    advance_pt: float
    width_raw: float
    em_scale: float
    font_key: str
    font_name: str
    font_size: float
    tr: int
    fill_rgb: tuple[int, int, int]
    fill_cmyk: Optional[tuple[float, float, float, float]]
    is_vertical: bool = False
    fill_alpha: float = 1.0


_UNICODE_CJK_CMAP_PREFIXES = (
    "/UniGB-UCS2",
    "/UniGB-UTF16",
    "/UniCNS-UCS2",
    "/UniCNS-UTF16",
    "/UniJIS-UCS2",
    "/UniJIS-UTF16",
    "/UniKS-UCS2",
    "/UniKS-UTF16",
)


@dataclass
class FontWidthInfo:
    font_key: str
    base_font: str
    is_type0: bool
    bytes_per_char: int
    widths: dict[int, float]
    default_width: float
    em_scale: float
    tounicode: dict[int, str]
    encoding_map: dict[int, str]
    is_unicode_cjk_cmap: bool = False

    def get_width_raw(self, code: int) -> float:
        # In Adobe UniGB/UniCNS/UniJIS/UniKS UCS2/UTF16 CMaps, stream codes are Unicode
        # code points while /W is indexed by Adobe CJK CID (ASCII 0x20..0x7E -> CID 1..95).
        if self.is_unicode_cjk_cmap and 32 <= code <= 126:
            cid = code - 31
            if cid in self.widths:
                return self.widths[cid]
        return self.widths.get(code, self.default_width)

    def decode_code(self, code: int) -> str:
        if code in self.tounicode:
            return self.tounicode[code]
        if code in self.encoding_map:
            return self.encoding_map[code]
        if self.is_unicode_cjk_cmap and 0x20 <= code <= 0xFFFF and not (0xD800 <= code <= 0xDFFF):
            return chr(code)
        if 32 <= code <= 126:
            return chr(code)
        return ""


_BFCHAR_RE = re.compile(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>")
_BFRANGE_RE = re.compile(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>")
_BFRANGE_ARR_RE = re.compile(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\[(.*?)\]", re.S)


def _hex_to_str(h: str) -> str:
    try:
        raw = bytes.fromhex(h if len(h) % 2 == 0 else "0" + h)
        # 单个代理项（如 <D835>）不会被 utf-16-be 解码器合并，必须净化，否则孤立代理项
        # 会一路带进 IR，最终让 model_dump_json 抛 "surrogates not allowed"。
        return sanitize_text(raw.decode("utf-16-be", errors="replace"))
    except Exception:
        return ""


def _parse_tounicode_cmap(stream_obj: Any) -> dict[int, str]:
    mapping: dict[int, str] = {}
    if not isinstance(stream_obj, pikepdf.Stream):
        return mapping
    try:
        text = bytes(stream_obj.read_bytes()).decode("latin1", errors="ignore")
    except Exception:
        return mapping
    for sec in re.findall(r"beginbfchar(.*?)endbfchar", text, re.S):
        for src_h, dst_h in _BFCHAR_RE.findall(sec):
            mapping[int(src_h, 16)] = _hex_to_str(dst_h)
    for sec in re.findall(r"beginbfrange(.*?)endbfrange", text, re.S):
        for s_h, e_h, arr_s in _BFRANGE_ARR_RE.findall(sec):
            start = int(s_h, 16)
            for idx, dh in enumerate(re.findall(r"<([0-9A-Fa-f]+)>", arr_s)):
                mapping[start + idx] = _hex_to_str(dh)
        for s_h, e_h, d_h in _BFRANGE_RE.findall(sec):
            start, end, dst0 = int(s_h, 16), int(e_h, 16), int(d_h, 16)
            if end - start <= 4096:
                for off in range(end - start + 1):
                    # Malformed CMap destinations (e.g. `<0001> <00FF> <FFFFFFFF>`) are common in
                    # real-world files. chr() raises OverflowError (not ValueError) for ints that
                    # do not fit a C int, so guard the code point before touching chr().
                    codepoint = dst0 + off
                    if codepoint < 0 or codepoint > 0x10FFFF:
                        continue
                    # A destination inside the UTF-16 surrogate block (D800-DFFF) is not a
                    # character: chr() would happily build a lone surrogate, which then
                    # survives into the IR and makes every later JSON dump fail with
                    # "surrogates not allowed". Drop it so the caller falls back to /Encoding.
                    if 0xD800 <= codepoint <= 0xDFFF:
                        continue
                    mapping[start + off] = chr(codepoint)
    return mapping


def _std14_widths(base_font: str) -> dict[int, int]:
    """Standard-14 PDF Type1 fallback ASCII widths (used only when /Widths is omitted)."""
    low = base_font.lower()
    if "courier" in low:
        return {c: 600 for c in range(32, 256)}
    if "times" in low:
        s = (
            "250,333,408,500,500,833,778,180,333,333,500,564,250,333,250,278,"
            "500,500,500,500,500,500,500,500,500,500,278,278,564,564,564,444,"
            "921,722,667,667,722,611,556,722,722,333,389,722,611,889,722,722,"
            "556,722,667,556,611,722,722,944,722,722,611,333,278,333,469,500,"
            "333,444,500,444,500,444,333,500,500,278,278,500,278,778,500,500,"
            "500,500,333,389,278,500,500,722,500,500,444,480,200,480,541"
        )
        return {32 + i: int(v) for i, v in enumerate(s.split(","))}
    # Helvetica / Arial default
    s = (
        "278,278,355,556,556,889,667,191,333,333,389,584,278,333,278,278,"
        "556,556,556,556,556,556,556,556,556,556,278,278,584,584,584,556,"
        "1015,667,667,722,722,667,611,778,722,278,500,667,556,833,722,778,"
        "667,778,722,667,611,722,667,944,667,667,611,278,278,278,469,556,"
        "333,556,556,500,556,556,278,556,556,222,222,500,222,833,556,556,"
        "556,556,333,500,278,556,500,722,500,500,500,334,260,334,584"
    )
    return {32 + i: int(v) for i, v in enumerate(s.split(","))}


def _parse_font_info(font_key: str, font_obj: pikepdf.Dictionary) -> FontWidthInfo:
    base_font = str(font_obj.get("/BaseFont", "")).lstrip("/")
    subtype = str(font_obj.get("/Subtype", ""))
    tounicode = _parse_tounicode_cmap(font_obj.get("/ToUnicode"))
    widths: dict[int, float] = {}
    default_width = 500.0
    em_scale = 1000.0
    is_type0 = subtype == "/Type0"
    is_unicode_cjk_cmap = False
    bytes_per_char = 1
    encoding_map: dict[int, str] = {}

    if is_type0:
        default_width = 1000.0
        enc_str = str(font_obj.get("/Encoding", ""))
        is_unicode_cjk_cmap = any(enc_str.startswith(p) for p in _UNICODE_CJK_CMAP_PREFIXES)
        if "Identity" in enc_str or "UTF16" in enc_str or "UCS2" in enc_str:
            bytes_per_char = 2
        elif any(k > 255 for k in tounicode):
            bytes_per_char = 2
        desc = font_obj.get("/DescendantFonts")
        if isinstance(desc, pikepdf.Array) and len(desc) > 0 and isinstance(desc[0], pikepdf.Dictionary):
            cid_font = desc[0]
            if "/DW" in cid_font:
                default_width = float(cid_font["/DW"])
            w_arr = cid_font.get("/W")
            if isinstance(w_arr, pikepdf.Array):
                i = 0
                n = len(w_arr)
                while i < n:
                    c1 = int(w_arr[i])
                    if i + 1 < n and isinstance(w_arr[i + 1], pikepdf.Array):
                        for off, wv in enumerate(w_arr[i + 1]):
                            widths[c1 + off] = float(wv)
                        i += 2
                    elif i + 2 < n:
                        c2 = int(w_arr[i + 1])
                        wv = float(w_arr[i + 2])
                        for c in range(c1, min(c2 + 1, c1 + 65536)):
                            widths[c] = wv
                        i += 3
                    else:
                        break
    else:
        if subtype == "/Type3":
            fm = font_obj.get("/FontMatrix")
            if isinstance(fm, pikepdf.Array) and len(fm) >= 1 and abs(float(fm[0])) > 1e-9:
                em_scale = 1.0 / abs(float(fm[0]))
        fd = font_obj.get("/FontDescriptor")
        if isinstance(fd, pikepdf.Dictionary) and "/MissingWidth" in fd:
            default_width = float(fd["/MissingWidth"])
        first_char = int(font_obj.get("/FirstChar", 0))
        w_arr = font_obj.get("/Widths")
        if isinstance(w_arr, pikepdf.Array):
            for off, wv in enumerate(w_arr):
                widths[first_char + off] = float(wv)
        else:
            widths = {k: float(v) for k, v in _std14_widths(base_font).items()}
        enc = font_obj.get("/Encoding")
        enc_name = str(enc) if isinstance(enc, pikepdf.Name) else ""
        if isinstance(enc, pikepdf.Dictionary):
            enc_name = str(enc.get("/BaseEncoding", "/WinAnsiEncoding"))
        codec = "mac_roman" if "MacRoman" in enc_name else "cp1252"
        for b in range(32, 256):
            try:
                encoding_map[b] = bytes([b]).decode(codec, errors="ignore")
            except Exception:
                pass

    return FontWidthInfo(
        font_key=font_key,
        base_font=base_font,
        is_type0=is_type0,
        bytes_per_char=bytes_per_char,
        widths=widths,
        default_width=default_width,
        em_scale=em_scale,
        tounicode=tounicode,
        encoding_map=encoding_map,
        is_unicode_cjk_cmap=is_unicode_cjk_cmap,
    )


def _build_font_table(res: Any) -> dict[str, FontWidthInfo]:
    table: dict[str, FontWidthInfo] = {}
    if not isinstance(res, pikepdf.Dictionary):
        return table
    fonts = res.get("/Font")
    if isinstance(fonts, pikepdf.Dictionary):
        for fk, fobj in fonts.items():
            if isinstance(fobj, pikepdf.Dictionary):
                table[str(fk)] = _parse_font_info(str(fk), fobj)
    return table


def _iter_codes(raw_bytes: bytes, finfo: Optional[FontWidthInfo]) -> list[int]:
    if finfo and finfo.bytes_per_char == 2 and len(raw_bytes) >= 2 and len(raw_bytes) % 2 == 0:
        return [(raw_bytes[i] << 8) | raw_bytes[i + 1] for i in range(0, len(raw_bytes), 2)]
    return list(raw_bytes)


@dataclass
class VectorSegment:
    """Visual-coordinate axis-aligned segment extracted for table grid detection."""

    x0: float
    y0: float
    x1: float
    y1: float
    orientation: str  # "H" | "V"


@dataclass
class FilledRect:
    """Non-white filled rectangle/region in visual coordinates."""

    bbox: tuple[float, float, float, float]
    fill_rgb: tuple[int, int, int]


def _interpret_stream(
    stream_source: Any,
    stream_id: str,
    crop_box: tuple[float, float, float, float],
    page_rotation: int,
    parent_gs: GState,
    parent_res: Any,
    glyphs_out: list[StreamGlyph],
    vectors_out: list[VectorSegment],
    visited_forms: set[tuple[str, tuple[int, int]]],
    filled_rects_out: Optional[list[FilledRect]] = None,
) -> None:
    try:
        ops = pikepdf.parse_content_stream(stream_source)
    except Exception:
        return

    res = stream_source.get("/Resources") if isinstance(stream_source, pikepdf.Stream) else None
    if not isinstance(res, pikepdf.Dictionary):
        res = parent_res
    fonts = _build_font_table(res)
    if parent_res is not None and res is not parent_res:
        parent_fonts = _build_font_table(parent_res)
        for k, v in parent_fonts.items():
            fonts.setdefault(k, v)

    ext_gs = res.get("/ExtGState") if isinstance(res, pikepdf.Dictionary) else None
    xobjects = res.get("/XObject") if isinstance(res, pikepdf.Dictionary) else None

    gs = parent_gs
    tm = Matrix.identity()
    tlm = Matrix.identity()
    path_pts: list[tuple[float, float]] = []
    fill_pts: list[tuple[float, float]] = []
    cur_pt: tuple[float, float] = (0.0, 0.0)
    pending_rects: list[tuple[float, float, float, float]] = []

    def emit_string(raw_bytes: bytes, op_idx: int, elem_idx: int) -> None:
        nonlocal tm
        finfo = fonts.get(gs.font_key)
        codes = _iter_codes(raw_bytes, finfo)
        bpc = 2 if (finfo and finfo.bytes_per_char == 2 and len(raw_bytes) >= 2 and len(raw_bytes) % 2 == 0) else 1
        em_scale = finfo.em_scale if finfo else 1000
        h_factor = gs.h_scale / 100.0
        for code_idx, code in enumerate(codes):
            w_raw = finfo.get_width_raw(code) if finfo else 500.0
            trm = Matrix(gs.font_size * h_factor, 0.0, 0.0, gs.font_size, 0.0, gs.rise).matmul(tm).matmul(gs.ctm)
            px, py = trm.transform_point(0.0, 0.0)
            vx, vy = pdf_to_visual_point(px, py, crop_box, page_rotation)
            ux, uy = trm.transform_point(1.0, 0.0)
            vux, vuy = pdf_to_visual_point(ux, uy, crop_box, page_rotation)
            is_vert = abs(vux - vx) < abs(vuy - vy) * 0.65
            tx = ((w_raw / em_scale) * gs.font_size + gs.char_space + (gs.word_space if code == 32 else 0.0)) * h_factor
            px2, py2 = trm.transform_point(tx / max(gs.font_size * h_factor, 1e-6), 0.0) if abs(gs.font_size * h_factor) > 1e-6 else (px, py)
            vx2, vy2 = pdf_to_visual_point(px2, py2, crop_box, page_rotation)
            adv_pt = ((vx2 - vx) ** 2 + (vy2 - vy) ** 2) ** 0.5
            uni = finfo.decode_code(code) if finfo else (chr(code) if 32 <= code <= 126 else "")
            eff_fs = trm.approx_scale()
            if eff_fs <= 0.1:
                eff_fs = 12.0
            glyphs_out.append(
                StreamGlyph(
                    stream_id=stream_id,
                    op_index=op_idx,
                    elem_index=elem_idx,
                    code_index=code_idx,
                    bytes_per_char=bpc,
                    code=code,
                    unicode_guess=uni,
                    vx=vx,
                    vy=vy,
                    advance_pt=adv_pt,
                    width_raw=w_raw,
                    em_scale=em_scale,
                    font_key=gs.font_key,
                    font_name=finfo.base_font if finfo else "",
                    font_size=eff_fs,
                    tr=gs.render_mode,
                    fill_rgb=gs.fill_rgb,
                    fill_cmyk=gs.fill_cmyk,
                    is_vertical=is_vert,
                    fill_alpha=gs.fill_alpha,
                )
            )
            tm = Matrix.translate(tx, 0.0).matmul(tm)

    def flush_vectors(do_stroke: bool, do_fill: bool) -> None:
        nonlocal path_pts, fill_pts, pending_rects
        page_w = abs(crop_box[2] - crop_box[0])
        page_h = abs(crop_box[3] - crop_box[1])
        page_area = max(page_w * page_h, 1.0)

        def _maybe_record_filled(vb: tuple[float, float, float, float]) -> None:
            if filled_rects_out is None or gs.fill_alpha <= 0.05:
                return
            vw_f, vh_f = vb[2] - vb[0], vb[3] - vb[1]
            lum_f = (gs.fill_rgb[0] + gs.fill_rgb[1] + gs.fill_rgb[2]) / 765.0
            if vw_f >= 10.0 and vh_f >= 8.0 and (vw_f * vh_f) < 0.60 * page_area and lum_f <= 0.975:
                filled_rects_out.append(FilledRect(bbox=vb, fill_rgb=gs.fill_rgb))

        if do_stroke and len(path_pts) >= 2:
            for i in range(len(path_pts) - 1):
                p0 = pdf_to_visual_point(*gs.ctm.transform_point(*path_pts[i]), crop_box, page_rotation)
                p1 = pdf_to_visual_point(*gs.ctm.transform_point(*path_pts[i + 1]), crop_box, page_rotation)
                if abs(p0[1] - p1[1]) <= 1.5 and abs(p0[0] - p1[0]) >= 8.0:
                    y_avg = (p0[1] + p1[1]) * 0.5
                    vectors_out.append(VectorSegment(min(p0[0], p1[0]), y_avg, max(p0[0], p1[0]), y_avg, "H"))
                elif abs(p0[0] - p1[0]) <= 1.5 and abs(p0[1] - p1[1]) >= 8.0:
                    x_avg = (p0[0] + p1[0]) * 0.5
                    vectors_out.append(VectorSegment(x_avg, min(p0[1], p1[1]), x_avg, max(p0[1], p1[1]), "V"))
        for rx, ry, rw, rh in pending_rects:
            vb = pdf_to_visual_bbox(gs.ctm.transform_bbox((rx, ry, rx + rw, ry + rh)), crop_box, page_rotation)
            vw, vh = vb[2] - vb[0], vb[3] - vb[1]
            if do_fill:
                _maybe_record_filled(vb)
            if do_stroke and vw >= 8.0 and vh >= 8.0:
                vectors_out.append(VectorSegment(vb[0], vb[1], vb[2], vb[1], "H"))
                vectors_out.append(VectorSegment(vb[0], vb[3], vb[2], vb[3], "H"))
                vectors_out.append(VectorSegment(vb[0], vb[1], vb[0], vb[3], "V"))
                vectors_out.append(VectorSegment(vb[2], vb[1], vb[2], vb[3], "V"))
            elif do_fill and vw >= 12.0 and vh <= 3.0:
                ym = (vb[1] + vb[3]) * 0.5
                vectors_out.append(VectorSegment(vb[0], ym, vb[2], ym, "H"))
            elif do_fill and vh >= 12.0 and vw <= 3.0:
                xm = (vb[0] + vb[2]) * 0.5
                vectors_out.append(VectorSegment(xm, vb[1], xm, vb[3], "V"))
            elif do_fill and 24.0 <= vw <= 540.0 and 10.0 <= vh <= 500.0:
                lum = (gs.fill_rgb[0] + gs.fill_rgb[1] + gs.fill_rgb[2]) / 765.0
                if 0.60 <= lum <= 0.98:
                    vectors_out.append(VectorSegment(vb[0], vb[1], vb[2], vb[1], "H"))
                    vectors_out.append(VectorSegment(vb[0], vb[3], vb[2], vb[3], "H"))
                    vectors_out.append(VectorSegment(vb[0], vb[1], vb[0], vb[3], "V"))
                    vectors_out.append(VectorSegment(vb[2], vb[1], vb[2], vb[3], "V"))
        if do_fill and 4 <= len(fill_pts) <= 20:
            tpts = [gs.ctm.transform_point(px, py) for px, py in fill_pts]
            xs = [pt[0] for pt in tpts]
            ys = [pt[1] for pt in tpts]
            vb = pdf_to_visual_bbox((min(xs), min(ys), max(xs), max(ys)), crop_box, page_rotation)
            _maybe_record_filled(vb)
        path_pts = []
        fill_pts = []
        pending_rects = []

    for op_idx, inst in enumerate(ops):
        op = str(inst.operator)
        args = inst.operands
        if op == "q":
            gs = replace(gs, parent=gs)
        elif op == "Q":
            if gs.parent is not None:
                gs = gs.parent
        elif op == "cm" and len(args) >= 6:
            m = Matrix(*(float(args[i]) for i in range(6)))
            gs = replace(gs, ctm=m.matmul(gs.ctm))
        elif op == "gs" and len(args) >= 1 and isinstance(ext_gs, pikepdf.Dictionary):
            gso = ext_gs.get(str(args[0]))
            if isinstance(gso, pikepdf.Dictionary):
                fa = float(gso["/ca"]) if "/ca" in gso else gs.fill_alpha
                sa = float(gso["/CA"]) if "/CA" in gso else gs.stroke_alpha
                gs = replace(gs, fill_alpha=fa, stroke_alpha=sa)
        elif op == "cs" and len(args) >= 1:
            gs = replace(gs, fill_cs=str(args[0]))
        elif op == "g" and len(args) >= 1:
            v = int(round(max(0.0, min(1.0, float(args[0]))) * 255))
            gs = replace(gs, fill_rgb=(v, v, v), fill_cmyk=None, fill_cs="/DeviceGray")
        elif op == "rg" and len(args) >= 3:
            rgb = tuple(int(round(max(0.0, min(1.0, float(args[i]))) * 255)) for i in range(3))
            gs = replace(gs, fill_rgb=rgb, fill_cmyk=None, fill_cs="/DeviceRGB")  # type: ignore[arg-type]
        elif op == "k" and len(args) >= 4:
            c, m_v, y_v, k_v = (max(0.0, min(1.0, float(args[i]))) for i in range(4))
            r = int(round(255 * (1.0 - c) * (1.0 - k_v)))
            g_v = int(round(255 * (1.0 - m_v) * (1.0 - k_v)))
            b = int(round(255 * (1.0 - y_v) * (1.0 - k_v)))
            gs = replace(gs, fill_rgb=(r, g_v, b), fill_cmyk=(c, m_v, y_v, k_v), fill_cs="/DeviceCMYK")
        elif op in ("sc", "scn"):
            nums = [float(a) for a in args if is_pdf_number(a)]
            if len(nums) == 1:
                if gs.fill_cs in ("/DeviceGray", "/CalGray"):
                    v = int(round(max(0.0, min(1.0, nums[0])) * 255))
                    gs = replace(gs, fill_rgb=(v, v, v), fill_cmyk=None)
                else:
                    rgb = (128, 128, 128) if nums[0] > 0.05 else (255, 255, 255)
                    gs = replace(gs, fill_rgb=rgb, fill_cmyk=None)
            elif len(nums) == 3:
                rgb = tuple(int(round(max(0.0, min(1.0, nums[i])) * 255)) for i in range(3))
                gs = replace(gs, fill_rgb=rgb, fill_cmyk=None)  # type: ignore[arg-type]
            elif len(nums) == 4:
                c, m_v, y_v, k_v = (max(0.0, min(1.0, nums[i])) for i in range(4))
                r = int(round(255 * (1.0 - c) * (1.0 - k_v)))
                g_v = int(round(255 * (1.0 - m_v) * (1.0 - k_v)))
                b = int(round(255 * (1.0 - y_v) * (1.0 - k_v)))
                gs = replace(gs, fill_rgb=(r, g_v, b), fill_cmyk=(c, m_v, y_v, k_v))
        elif op == "BT":
            tm = Matrix.identity()
            tlm = Matrix.identity()
        elif op == "Tf" and len(args) >= 2:
            gs = replace(gs, font_key=str(args[0]), font_size=float(args[1]))
        elif op == "Tc" and len(args) >= 1:
            gs = replace(gs, char_space=float(args[0]))
        elif op == "Tw" and len(args) >= 1:
            gs = replace(gs, word_space=float(args[0]))
        elif op == "Tz" and len(args) >= 1:
            gs = replace(gs, h_scale=float(args[0]))
        elif op == "TL" and len(args) >= 1:
            gs = replace(gs, leading=float(args[0]))
        elif op == "Tr" and len(args) >= 1:
            gs = replace(gs, render_mode=int(args[0]))
        elif op == "Ts" and len(args) >= 1:
            gs = replace(gs, rise=float(args[0]))
        elif op == "Td" and len(args) >= 2:
            tlm = Matrix.translate(float(args[0]), float(args[1])).matmul(tlm)
            tm = tlm
        elif op == "TD" and len(args) >= 2:
            ty = float(args[1])
            gs = replace(gs, leading=-ty)
            tlm = Matrix.translate(float(args[0]), ty).matmul(tlm)
            tm = tlm
        elif op == "Tm" and len(args) >= 6:
            tm = Matrix(*(float(args[i]) for i in range(6)))
            tlm = tm
        elif op == "T*":
            tlm = Matrix.translate(0.0, -gs.leading).matmul(tlm)
            tm = tlm
        elif op == "Tj" and len(args) >= 1 and isinstance(args[0], pikepdf.String):
            emit_string(bytes(args[0]), op_idx, 0)
        elif op == "'" and len(args) >= 1 and isinstance(args[0], pikepdf.String):
            tlm = Matrix.translate(0.0, -gs.leading).matmul(tlm)
            tm = tlm
            emit_string(bytes(args[0]), op_idx, 0)
        elif op == '"' and len(args) >= 3 and isinstance(args[2], pikepdf.String):
            gs = replace(gs, word_space=float(args[0]), char_space=float(args[1]))
            tlm = Matrix.translate(0.0, -gs.leading).matmul(tlm)
            tm = tlm
            emit_string(bytes(args[2]), op_idx, 2)
        elif op == "TJ" and len(args) >= 1 and isinstance(args[0], pikepdf.Array):
            finfo = fonts.get(gs.font_key)
            em_s = finfo.em_scale if finfo else 1000
            hf = gs.h_scale / 100.0
            for elem_idx, el in enumerate(args[0]):
                if isinstance(el, pikepdf.String):
                    emit_string(bytes(el), op_idx, elem_idx)
                elif is_pdf_number(el):
                    adj_tx = -(float(el) / 1000.0) * gs.font_size * hf
                    tm = Matrix.translate(adj_tx, 0.0).matmul(tm)
        elif op == "Do" and len(args) >= 1 and isinstance(xobjects, pikepdf.Dictionary):
            xname = str(args[0])
            xobj = xobjects.get(xname)
            if isinstance(xobj, pikepdf.Stream) and str(xobj.get("/Subtype", "")) == "/Form":
                sub_id = f"{stream_id}/{xname.lstrip('/')}"
                key = (sub_id, xobj.objgen)
                if key not in visited_forms and len(visited_forms) < 512:
                    visited_forms.add(key)
                    fm_arr = xobj.get("/Matrix")
                    fm_mat = Matrix(*(float(fm_arr[i]) for i in range(6))) if isinstance(fm_arr, pikepdf.Array) and len(fm_arr) >= 6 else Matrix.identity()
                    sub_gs = replace(gs, ctm=fm_mat.matmul(gs.ctm), parent=gs)
                    _interpret_stream(xobj, sub_id, crop_box, page_rotation, sub_gs, res, glyphs_out, vectors_out, visited_forms, filled_rects_out)
        elif op == "m" and len(args) >= 2:
            cur_pt = (float(args[0]), float(args[1]))
            path_pts.append(cur_pt)
            fill_pts.append(cur_pt)
        elif op == "l" and len(args) >= 2:
            cur_pt = (float(args[0]), float(args[1]))
            path_pts.append(cur_pt)
            fill_pts.append(cur_pt)
        elif op == "c" and len(args) >= 6:
            cur_pt = (float(args[4]), float(args[5]))
            fill_pts.append(cur_pt)
        elif op in ("v", "y") and len(args) >= 4:
            cur_pt = (float(args[2]), float(args[3]))
            fill_pts.append(cur_pt)
        elif op == "re" and len(args) >= 4:
            pending_rects.append((float(args[0]), float(args[1]), float(args[2]), float(args[3])))
        elif op in ("S", "s"):
            flush_vectors(True, False)
        elif op in ("f", "F", "f*"):
            flush_vectors(False, True)
        elif op in ("B", "b", "B*", "b*"):
            flush_vectors(True, True)
        elif op == "n":
            path_pts = []
            fill_pts = []
            pending_rects = []


@dataclass
class _PdfiumChar:
    char: str
    src_bbox: tuple[float, float, float, float]
    baseline_y: float
    font_size: float
    font_name: str
    font_family: str
    is_bold: bool
    is_italic: bool
    tr: int
    fill_rgb: tuple[int, int, int]


def _classify_font_family(name: str, flags: int) -> tuple[str, bool, bool]:
    low = name.lower()
    is_bold = ("bold" in low or "black" in low or "heavy" in low or "demi" in low or bool(flags & (1 << 18)))
    is_italic = ("italic" in low or "oblique" in low or bool(flags & (1 << 6)))
    if "mono" in low or "courier" in low or "consolas" in low or "menlo" in low or bool(flags & 1):
        return "mono", is_bold, is_italic
    # Adobe ClearScan synthesized OCR fonts (/Fd123456 or Fd123456-Identity-H) routinely set Flags=6 (Serif bit).
    is_clearscan_synth = bool(re.fullmatch(r"(?:[a-z]{6}\+)?fd\d{4,}(?:-.*)?", low.lstrip("/")))
    if "serif" in low or "times" in low or "song" in low or "ming" in low or "georgia" in low or (
        bool(flags & (1 << 1)) and not is_clearscan_synth
    ):
        if "sans" not in low:
            return "serif", is_bold, is_italic
    return "sans", is_bold, is_italic


def _extract_pdfium_chars(
    pdfium_page: pdfium.PdfPage,
    crop_box: tuple[float, float, float, float],
    page_rotation: int,
) -> list[_PdfiumChar]:
    tp = pdfium_page.get_textpage()
    out: list[_PdfiumChar] = []
    font_buf = ctypes.create_string_buffer(256)
    flags = ctypes.c_int(0)
    rc, gc, bc, ac = ctypes.c_uint(0), ctypes.c_uint(0), ctypes.c_uint(0), ctypes.c_uint(0)
    try:
        n = tp.count_chars()
        for i in range(n):
            uni = pdfium_raw.FPDFText_GetUnicode(tp.raw, i)
            if uni <= 0:
                continue
            ch = chr(uni)
            if ch in ("\r", "\n"):
                continue
            pdf_box = tp.get_charbox(i)
            vbox = pdf_to_visual_bbox(pdf_box, crop_box, page_rotation)
            fs = float(pdfium_raw.FPDFText_GetFontSize(tp.raw, i) or 12.0)
            if fs <= 1.5 and (vbox[3] - vbox[1]) > 1.5:
                fs = max(fs, (vbox[3] - vbox[1]) * 1.15)
            nlen = pdfium_raw.FPDFText_GetFontInfo(tp.raw, i, font_buf, 256, ctypes.byref(flags))
            fname = font_buf.value.decode("utf-8", errors="ignore") if nlen > 0 else ""
            ffam, is_b, is_i = _classify_font_family(fname, flags.value)
            tr = 0
            rgb = (0, 0, 0)
            try:
                tobj = pdfium_raw.FPDFText_GetTextObject(tp.raw, i)
                if tobj:
                    tr = int(pdfium_raw.FPDFTextObj_GetTextRenderMode(tobj))
                    if pdfium_raw.FPDFPageObj_GetFillColor(
                        tobj, ctypes.byref(rc), ctypes.byref(gc), ctypes.byref(bc), ctypes.byref(ac)
                    ):
                        rgb = (int(rc.value), int(gc.value), int(bc.value))
            except Exception:
                pass
            # Baseline approximation in visual coords (around 82% down from top of charbox)
            baseline_y = vbox[1] + (vbox[3] - vbox[1]) * 0.82
            out.append(
                _PdfiumChar(
                    char=ch,
                    src_bbox=vbox,
                    baseline_y=baseline_y,
                    font_size=fs if fs > 0 else 12.0,
                    font_name=fname,
                    font_family=ffam,
                    is_bold=is_b,
                    is_italic=is_i,
                    tr=tr,
                    fill_rgb=rgb,
                )
            )
    finally:
        tp.close()
    return out


_LIGATURE_MAP = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl"}


def _group_pdfium_bands(chars: list[_PdfiumChar]) -> list[list[_PdfiumChar]]:
    if not chars:
        return []
    ordered = sorted(chars, key=lambda c: (c.src_bbox[1] + c.src_bbox[3]) * 0.5)
    bands: list[tuple[float, list[_PdfiumChar]]] = []
    for ch in ordered:
        cy = (ch.src_bbox[1] + ch.src_bbox[3]) * 0.5
        tol = max(ch.font_size * 0.45, 3.5)
        placed = False
        for i in range(len(bands) - 1, max(-1, len(bands) - 8), -1):
            by, items = bands[i]
            if abs(cy - by) <= tol:
                items.append(ch)
                bands[i] = ((by * (len(items) - 1) + cy) / len(items), items)
                placed = True
                break
        if not placed:
            bands.append((cy, [ch]))
    result: list[list[_PdfiumChar]] = []
    for _, items in bands:
        items.sort(key=lambda c: c.src_bbox[0])
        result.append(items)
    return result


def _align_chars(
    pchars: list[_PdfiumChar],
    sglyphs: list[StreamGlyph],
) -> list[CharMap]:
    # Detect tiled white security-paper background Form XObjects (e.g. Parchment university
    # transcripts tiling white "OREGON STATE UNIVERSITY •" across the full page behind dark
    # foreground text). Skipping them preserves the security paper intact in clean_base.pdf
    # and prevents background letters from interleaving with foreground course rows.
    wallpaper_streams: set[str] = set()
    by_stream_white: dict[str, list[StreamGlyph]] = {}
    dark_ys: list[float] = []
    for sg in sglyphs:
        if sg.tr == 3:
            continue
        if sg.stream_id != "main" and min(sg.fill_rgb) >= 242:
            by_stream_white.setdefault(sg.stream_id, []).append(sg)
        elif max(sg.fill_rgb) <= 180 and sg.fill_alpha > 0.25:
            dark_ys.append(sg.vy)
    if dark_ys and by_stream_white:
        dark_y0, dark_y1 = min(dark_ys), max(dark_ys)
        all_xs = [sg.vx for sg in sglyphs if sg.tr != 3]
        all_ys = [sg.vy for sg in sglyphs if sg.tr != 3]
        page_span_x = max(all_xs) - min(all_xs) if all_xs else 0.0
        page_span_y = max(all_ys) - min(all_ys) if all_ys else 0.0
        for sid, wsgs in by_stream_white.items():
            if len(wsgs) < 300 or page_span_x < 100.0 or page_span_y < 100.0:
                continue
            wxs = [g.vx for g in wsgs]
            wys = [g.vy for g in wsgs]
            if (
                (max(wxs) - min(wxs)) >= page_span_x * 0.72
                and (max(wys) - min(wys)) >= page_span_y * 0.55
                and min(wys) <= dark_y1
                and max(wys) >= dark_y0
            ):
                wallpaper_streams.add(sid)

    buckets: dict[int, list[int]] = {}
    for idx, sg in enumerate(sglyphs):
        buckets.setdefault(int(sg.vy // 6.0), []).append(idx)

    used = [False] * len(sglyphs)
    bands = _group_pdfium_bands(pchars)
    aligned: list[CharMap] = []

    for band in bands:
        band_fs = max((c.font_size for c in band), default=12.0)
        y_tol = max(band_fs * 0.9, 9.0)
        x_tol = max(band_fs * 2.0, 16.0)
        b_idx = 0
        while b_idx < len(band):
            pc = band[b_idx]
            if pc.tr == 3:
                b_idx += 1
                continue
            b_center = int(pc.baseline_y // 6.0)
            b_span = int(y_tol // 6.0) + 2
            cands: list[tuple[float, int]] = []
            for bk in range(b_center - b_span, b_center + b_span + 1):
                for s_idx in buckets.get(bk, ()):
                    if used[s_idx]:
                        continue
                    sg = sglyphs[s_idx]
                    if sg.tr == 3:
                        continue
                    pc_h = max(pc.src_bbox[3] - pc.src_bbox[1], 0.0)
                    if pc_h > 22.0 and sg.font_size > 1.5 and pc_h > sg.font_size * 2.5:
                        continue
                    dx = abs(sg.vx - pc.src_bbox[0])
                    dy = abs(sg.vy - pc.baseline_y)
                    if dy > y_tol or dx > x_tol:
                        continue
                    ug = _LIGATURE_MAP.get(sg.unicode_guess, sg.unicode_guess)
                    if pc.char.isspace():
                        if not (ug.isspace() or sg.code == 32):
                            continue
                        score = dx + 0.3 * dy
                    else:
                        if ug.isspace() and not pc.char.isspace():
                            continue
                        bonus = -100.0 if (ug == pc.char or (len(ug) > 1 and ug.startswith(pc.char))) else 0.0
                        score = dx + 0.4 * dy + bonus
                    cands.append((score, s_idx))

            if not cands and not pc.char.isspace():
                # Wide same-baseline exact-char rescue for streams with mild cumulative width drift.
                wide_x_tol = max(band_fs * 5.0, 48.0)
                tight_y_tol = max(band_fs * 0.55, 4.5)
                for bk in range(b_center - b_span, b_center + b_span + 1):
                    for s_idx in buckets.get(bk, ()):
                        if used[s_idx]:
                            continue
                        sg = sglyphs[s_idx]
                        if sg.tr == 3:
                            continue
                        pc_h = max(pc.src_bbox[3] - pc.src_bbox[1], 0.0)
                        if pc_h > 22.0 and sg.font_size > 1.5 and pc_h > sg.font_size * 2.5:
                            continue
                        dx = abs(sg.vx - pc.src_bbox[0])
                        dy = abs(sg.vy - pc.baseline_y)
                        if dy > tight_y_tol or dx > wide_x_tol:
                            continue
                        ug = _LIGATURE_MAP.get(sg.unicode_guess, sg.unicode_guess)
                        if ug and (ug == pc.char or (len(ug) > 1 and ug.startswith(pc.char))):
                            cands.append((dx + 0.4 * dy - 100.0, s_idx))

            if cands:
                cands.sort(key=lambda t: t[0])
                best_idx = cands[0][1]
                sg = sglyphs[best_idx]
                used[best_idx] = True
                # Skip faint semi-transparent watermarks (0.01 < ca <= 0.25, e.g. /ca 0.1
                # Parchment diagonal "Copy of Official Transcript") and tiled white
                # security-paper Form XObjects so they remain untouched in clean_base.pdf.
                # Keep ca == 0.0 untouched: some PDFs use /ca 0 as an invisible text layer
                # over outlined faux-bold glyph paths.
                if (0.01 < sg.fill_alpha <= 0.25) or sg.stream_id in wallpaper_streams:
                    b_idx += 1
                    continue
                ug = _LIGATURE_MAP.get(sg.unicode_guess, sg.unicode_guess)
                eff_fs = round(sg.font_size if sg.font_size > 1.5 else pc.font_size, 2)
                aligned.append(
                    CharMap(
                        char=pc.char,
                        src_bbox=pc.src_bbox,
                        stream_id=sg.stream_id,
                        op_index=sg.op_index,
                        elem_index=sg.elem_index,
                        code_index=sg.code_index,
                        bytes_per_char=sg.bytes_per_char,
                        code=sg.code,
                        advance_pt=sg.advance_pt,
                        width_raw=sg.width_raw,
                        em_scale=sg.em_scale,
                        font_key=sg.font_key,
                        font_name=sg.font_name or pc.font_name,
                        font_size=eff_fs,
                        font_family=pc.font_family,  # type: ignore[arg-type]
                        is_bold=pc.is_bold,
                        is_italic=pc.is_italic,
                        tr=pc.tr,
                        fill_rgb=pc.fill_rgb,
                        fill_cmyk=sg.fill_cmyk,
                        writing_mode="vertical" if sg.is_vertical else "horizontal",
                        is_vertical=sg.is_vertical,
                        baseline_y=sg.vy,
                    )
                )
                # Handle 1-glyph -> N-char ligature expansion (e.g. fi -> f + i)
                if len(ug) > 1 and ug.startswith(pc.char):
                    for extra_k in range(1, len(ug)):
                        if b_idx + extra_k < len(band) and band[b_idx + extra_k].char == ug[extra_k]:
                            epc = band[b_idx + extra_k]
                            aligned.append(
                                CharMap(
                                    char=epc.char,
                                    src_bbox=epc.src_bbox,
                                    stream_id=sg.stream_id,
                                    op_index=sg.op_index,
                                    elem_index=sg.elem_index,
                                    code_index=sg.code_index,
                                    bytes_per_char=sg.bytes_per_char,
                                    code=sg.code,
                                    advance_pt=0.0,
                                    width_raw=sg.width_raw,
                                    em_scale=sg.em_scale,
                                    font_key=sg.font_key,
                                    font_name=sg.font_name or epc.font_name,
                                    font_size=eff_fs,
                                    font_family=epc.font_family,  # type: ignore[arg-type]
                                    is_bold=epc.is_bold,
                                    is_italic=epc.is_italic,
                                    tr=epc.tr,
                                    fill_rgb=epc.fill_rgb,
                                    fill_cmyk=aligned[-1].fill_cmyk,
                                    writing_mode="vertical" if sg.is_vertical else "horizontal",
                                    is_vertical=sg.is_vertical,
                                    baseline_y=sg.vy,
                                    is_ligature_extra=True,
                                )
                            )
                    b_idx += len(ug)
                    continue
            else:
                aligned.append(
                    CharMap(
                        char=pc.char,
                        src_bbox=pc.src_bbox,
                        stream_id="main",
                        op_index=-1,
                        elem_index=-1,
                        code=ord(pc.char) if len(pc.char) == 1 else 0,
                        advance_pt=max(0.0, pc.src_bbox[2] - pc.src_bbox[0]),
                        width_raw=0.0,
                        font_name=pc.font_name,
                        font_size=pc.font_size,
                        font_family=pc.font_family,  # type: ignore[arg-type]
                        is_bold=pc.is_bold,
                        is_italic=pc.is_italic,
                        tr=pc.tr,
                        fill_rgb=pc.fill_rgb,
                        baseline_y=pc.baseline_y,
                    )
                )
            b_idx += 1

    # Harvest duplicate double-strike faux-bold glyphs (same char drawn twice within small offset)
    aligned_buckets: dict[int, list[CharMap]] = {}
    for cm in aligned:
        if cm.op_index >= 0 and not cm.is_ligature_extra:
            aligned_buckets.setdefault(int(cm.baseline_y // 6.0), []).append(cm)

    # 兜底：凡是**与已对齐字符位置重合、码位不同**的残余流字形，也一并纳入删除范围。
    # 真实案例：`powder_metallurgy_oil_bearing_catalog_cn_en.pdf` 的 TJ 字符串第 0 个
    # code 是 "1"，而 pdfium 在该位置读到的是 "P"（PDF 里存在两套渲染层）。对齐阶段
    # 因 unicode 不同不匹配，于是 code_index 0 永远不进删除集，clean base 里每块都
    # 留下一个 `P` 重影（该档 14 处）。
    # 判断依据只看几何：位置几乎重合、字号一致，就是同一处画面的另一份副本。
    for s_idx, sg in enumerate(sglyphs):
        if used[s_idx] or sg.tr == 3:
            continue
        bk = int(sg.vy // 6.0)
        for yk in (bk - 1, bk, bk + 1):
            for cm in aligned_buckets.get(yk, ()):
                tol = max(cm.font_size * 0.45, 2.5)
                if abs(sg.vx - cm.src_bbox[0]) > tol or abs(sg.vy - cm.baseline_y) > tol:
                    continue
                # **必须换码位**才兜底：同码位的重合副本是「双 strike 假粗」，要留给下面的
                # faux-bold 检测去标 is_bold，否则会被这里提前吃掉、粗体丢失。
                if sg.code == cm.code:
                    continue
                used[s_idx] = True
                cm.extra_op_refs.append(
                    StreamOpRef(
                        stream_id=sg.stream_id,
                        op_indices=[sg.op_index],
                        tj_slice=[
                            TJSliceItem(
                                elem_index=sg.elem_index,
                                code_index=sg.code_index,
                                bytes_per_char=sg.bytes_per_char,
                                code=sg.code,
                                width_raw=sg.width_raw,
                                em_scale=sg.em_scale,
                            )
                        ],
                    )
                )
                break
            if used[s_idx]:
                break

    for s_idx, sg in enumerate(sglyphs):
        if used[s_idx] or sg.tr == 3:
            continue
        ug = _LIGATURE_MAP.get(sg.unicode_guess, sg.unicode_guess)
        bk = int(sg.vy // 6.0)
        best_cm: Optional[CharMap] = None
        best_dist = 1e9
        for yk in (bk - 1, bk, bk + 1):
            for cm in aligned_buckets.get(yk, ()):
                tol = max(cm.font_size * 0.45, 2.5)
                dx = abs(sg.vx - cm.src_bbox[0])
                dy = abs(sg.vy - cm.baseline_y)
                if dx > tol or dy > tol:
                    continue
                if sg.code != cm.code and not (ug and (ug == cm.char or ug.startswith(cm.char))):
                    continue
                dist = dx + dy
                if dist < best_dist:
                    best_dist = dist
                    best_cm = cm
        if best_cm is not None:
            used[s_idx] = True
            best_cm.is_bold = True
            best_cm.extra_op_refs.append(
                StreamOpRef(
                    stream_id=sg.stream_id,
                    op_indices=[sg.op_index],
                    tj_slice=[
                        TJSliceItem(
                            elem_index=sg.elem_index,
                            code_index=sg.code_index,
                            bytes_per_char=sg.bytes_per_char,
                            code=sg.code,
                            width_raw=sg.width_raw,
                            em_scale=sg.em_scale,
                        )
                    ],
                )
            )
    return aligned


def annotate_block_backgrounds(blocks: list[Any], filled_rects: list[FilledRect]) -> None:
    """Attach matched non-white filled rectangle colors to blocks' `style.bg_color_rgb`."""
    if not blocks or not filled_rects:
        return
    ordered_rects = sorted(
        filled_rects,
        key=lambda fr: max(fr.bbox[2] - fr.bbox[0], 0.0) * max(fr.bbox[3] - fr.bbox[1], 0.0),
    )
    for blk in blocks:
        if blk.style.bg_color_rgb is not None:
            continue
        bx0, by0, bx1, by1 = blk.src_bbox
        blk_area = max((bx1 - bx0) * (by1 - by0), 1e-3)
        for fr in ordered_rects:
            fx0, fy0, fx1, fy1 = fr.bbox
            iw = min(bx1, fx1) - max(bx0, fx0)
            ih = min(by1, fy1) - max(by0, fy0)
            if iw > 0.0 and ih > 0.0 and (iw * ih) / blk_area >= 0.50:
                blk.style.bg_color_rgb = list(fr.fill_rgb)
                break


def parse_page_stream_and_layout(
    pike_page: pikepdf.Page,
    pdfium_page: pdfium.PdfPage,
    crop_box: tuple[float, float, float, float],
    page_rotation: int,
    filled_rects_out: Optional[list[FilledRect]] = None,
) -> tuple[list[CharMap], list[VectorSegment]]:
    """Run Pass 2 dual-track parser on a single native_vector page."""
    sglyphs: list[StreamGlyph] = []
    vectors: list[VectorSegment] = []
    visited: set[tuple[str, tuple[int, int]]] = set()
    _interpret_stream(
        pike_page,
        "main",
        crop_box,
        page_rotation,
        GState(),
        pike_page.get("/Resources"),
        sglyphs,
        vectors,
        visited,
        filled_rects_out=filled_rects_out,
    )
    pchars = _extract_pdfium_chars(pdfium_page, crop_box, page_rotation)
    aligned = _align_chars(pchars, sglyphs)
    return aligned, vectors
