"""Pass 1: PreFlightRouter (page-level triage waterfall + 2-layer font audit)."""

from __future__ import annotations

import ctypes
import re
from typing import Any

import pikepdf
from fontTools.agl import AGL2UV
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw

from fidelpdf.errors import (
    WARN_CMAP_GARBLED_BYPASSED,
    WARN_INVISIBLE_OCR_SKIPPED,
    WARN_OUTLINED_TEXT_SKIPPED,
    WARN_SCAN_PAGE_SKIPPED,
)
from fidelpdf.geometry import Matrix, bbox_ioa, pdf_to_visual_bbox, visual_dimensions
from fidelpdf.ir.schema import ImageBlock, PagePreflight, PagePreflightMetrics, SuspectFont
from fidelpdf.pdfium_guard import PDFIUM_LOCK

_ICON_FONT_RE = re.compile(
    r"Wingdings|Webdings|Symbol|ZapfDingbats|FontAwesome|MaterialIcons|Dingbats|Iconfont",
    re.IGNORECASE,
)

# Minimal Adobe Glyph List subset check for unmapped simple fonts; standard ASCII names + common ligatures
_AGL_BASIC_RE = re.compile(
    r"^/(?:space|exclam|quotedbl|numbersign|dollar|percent|ampersand|quotesingle|parenleft|parenright|"
    r"asterisk|plus|comma|hyphen|period|slash|zero|one|two|three|four|five|six|seven|eight|nine|colon|"
    r"semicolon|less|equal|greater|question|at|[A-Za-z]|bracketleft|backslash|bracketright|asciicircum|"
    r"underscore|grave|braceleft|bar|braceright|asciitilde|bullet|endash|emdash|quoteleft|quoteright|"
    r"quotedblleft|quotedblright|fi|fl|ff|ffi|ffl|ellipsis|degree|plusminus|multiply|divide|minus|"
    r"euro|sterling|yen|section|copyright|registered|trademark|germandbls|[A-Za-z]+acute|"
    r"[A-Za-z]+grave|[A-Za-z]+circumflex|[A-Za-z]+dieresis|[A-Za-z]+tilde|dotlessi|Lslash|lslash|"
    r"Oslash|oslash|AE|ae|OE|oe|uni[0-9A-Fa-f]{4,6}|u[0-9A-Fa-f]{4,6})$"
)


def _is_known_agl_glyph(glyph_name: str) -> bool:
    clean = glyph_name.lstrip("/")
    if clean in AGL2UV or clean in ("apple", "notdef"):
        return True
    return bool(_AGL_BASIC_RE.match(glyph_name))


def _strip_subset_prefix(name: str) -> str:
    clean = name.lstrip("/")
    if "+" in clean and len(clean.split("+", 1)[0]) == 6:
        return clean.split("+", 1)[1]
    return clean


def _is_bad_codepoint(ch: str) -> bool:
    cp = ord(ch)
    if cp == 0xFFFD:
        return True
    if cp < 0x20 and ch not in ("\t", "\n", "\r"):
        return True
    if 0xE000 <= cp <= 0xF8FF:
        return True
    return False


def audit_page_fonts(page: pikepdf.Page) -> dict[str, SuspectFont]:
    """Layer-2 font dictionary audit for high-risk unmapped fonts."""
    suspects: dict[str, SuspectFont] = {}
    visited_forms: set[tuple[int, int]] = set()

    def inspect_res(res: Any) -> None:
        if not isinstance(res, pikepdf.Dictionary):
            return
        fonts = res.get("/Font")
        if isinstance(fonts, pikepdf.Dictionary):
            for fk, fobj in fonts.items():
                if not isinstance(fobj, pikepdf.Dictionary):
                    continue
                key = str(fk)
                base_font = str(fobj.get("/BaseFont", ""))
                subtype = str(fobj.get("/Subtype", ""))
                has_tounicode = "/ToUnicode" in fobj
                if has_tounicode:
                    continue
                if _ICON_FONT_RE.search(_strip_subset_prefix(base_font)):
                    continue
                reason: str | None = None
                if subtype in ("/Type1", "/TrueType"):
                    enc = fobj.get("/Encoding")
                    if isinstance(enc, pikepdf.Dictionary):
                        diffs = enc.get("/Differences")
                        if isinstance(diffs, pikepdf.Array):
                            non_agl = sum(
                                1
                                for item in diffs
                                if isinstance(item, pikepdf.Name) and not _is_known_agl_glyph(str(item))
                            )
                            if non_agl >= 4:
                                reason = "custom_differences_unmapped"
                elif subtype == "/Type3":
                    enc = fobj.get("/Encoding")
                    if isinstance(enc, pikepdf.Dictionary) and "/Differences" in enc:
                        diffs = enc.get("/Differences")
                        if isinstance(diffs, pikepdf.Array):
                            non_agl = sum(
                                1
                                for item in diffs
                                if isinstance(item, pikepdf.Name) and not _is_known_agl_glyph(str(item))
                            )
                            if non_agl >= 4:
                                reason = "type3_custom_unmapped"
                elif subtype == "/Type0":
                    enc_name = str(fobj.get("/Encoding", ""))
                    if enc_name in ("/Identity-H", "/Identity-V"):
                        desc = fobj.get("/DescendantFonts")
                        ordering = ""
                        if isinstance(desc, pikepdf.Array) and len(desc) > 0 and isinstance(desc[0], pikepdf.Dictionary):
                            csi = desc[0].get("/CIDSystemInfo")
                            if isinstance(csi, pikepdf.Dictionary):
                                ordering = str(csi.get("/Ordering", ""))
                        if ordering not in ("GB1", "CNS1", "Japan1", "Korea1"):
                            reason = "cid_missing_cmap"
                if reason:
                    suspects[key] = SuspectFont(
                        font_key=key,
                        base_font=base_font.lstrip("/"),
                        reason=reason,
                        char_count=0,
                    )
        xobjs = res.get("/XObject")
        if isinstance(xobjs, pikepdf.Dictionary):
            for _, xobj in xobjs.items():
                if isinstance(xobj, pikepdf.Stream) and str(xobj.get("/Subtype", "")) == "/Form":
                    og = xobj.objgen
                    if og not in visited_forms:
                        visited_forms.add(og)
                        inspect_res(xobj.get("/Resources"))

    inspect_res(page.get("/Resources"))
    return suspects


def _extract_page_boxes(page: pikepdf.Page) -> tuple[list[float], list[float], int]:
    mbox = [float(v) for v in page.mediabox]
    cbox = [float(v) for v in page.cropbox] if "/CropBox" in page else list(mbox)
    rot = int(page.get("/Rotate", 0)) % 360
    return mbox, cbox, rot


def _collect_ca_zero_ops(page: pikepdf.Page) -> tuple[bool, bool]:
    """Quick scan via pikepdf for any ca=0 or CA=0 ExtGState or white text color."""
    has_ca_zero = False
    res = page.get("/Resources")
    if isinstance(res, pikepdf.Dictionary):
        gs_dict = res.get("/ExtGState")
        if isinstance(gs_dict, pikepdf.Dictionary):
            for _, gso in gs_dict.items():
                if isinstance(gso, pikepdf.Dictionary):
                    ca = gso.get("/ca")
                    CA = gso.get("/CA")
                    if (ca is not None and float(ca) < 0.01) or (CA is not None and float(CA) < 0.01):
                        has_ca_zero = True
                        break
    return has_ca_zero, False


def _estimate_union_coverage(bboxes: list[tuple[float, float, float, float]], width: float, height: float) -> float:
    """Grid sampling approximation (32x32) for union coverage of images on page."""
    if not bboxes or width <= 0 or height <= 0:
        return 0.0
    cols, rows = 32, 32
    cw, ch = width / cols, height / rows
    covered = 0
    for r in range(rows):
        cy = (r + 0.5) * ch
        for c in range(cols):
            cx = (c + 0.5) * cw
            for x0, y0, x1, y1 in bboxes:
                if x0 <= cx <= x1 and y0 <= cy <= y1:
                    covered += 1
                    break
    return covered / (cols * rows)


def _cluster_glyph_paths(path_bboxes: list[tuple[float, float, float, float]]) -> tuple[int, float]:
    """Cluster glyph-like path bboxes into horizontal text bands."""
    if not path_bboxes:
        return 0, 0.0
    sorted_p = sorted(path_bboxes, key=lambda b: (b[1] + b[3]) * 0.5)
    bands: list[tuple[float, list[tuple[float, float, float, float]]]] = []
    for b in sorted_p:
        cy = (b[1] + b[3]) * 0.5
        bh = max(b[3] - b[1], 2.0)
        placed = False
        for idx, (band_y, items) in enumerate(bands):
            if abs(cy - band_y) <= max(bh * 0.65, 4.0):
                items.append(b)
                new_y = (band_y * (len(items) - 1) + cy) / len(items)
                bands[idx] = (new_y, items)
                placed = True
                break
        if not placed:
            bands.append((cy, [b]))
    valid_bands = [items for _, items in bands if len(items) >= 5]
    clustered = sum(len(items) for items in valid_bands)
    return len(valid_bands), clustered / len(path_bboxes)


def _garbled_exceeds_threshold(bad_count: int, eff_chars: int) -> bool:
    if eff_chars <= 0 or bad_count <= 0:
        return False
    ratio = bad_count / eff_chars
    if eff_chars >= 50:
        return ratio > 0.15
    if eff_chars >= 15:
        return ratio > 0.30 and bad_count >= 8
    return ratio > 0.50 and bad_count >= 4


_TEXT_SHOW_OPS = frozenset({"Tj", "TJ", "'", '"'})
_PATH_PAINT_OPS = frozenset({"n", "f", "F", "f*", "S", "s", "B", "B*", "b", "b*"})
_CURVE_PATH_OPS = frozenset({"c", "v", "y"})


def _intersect_rect_lists(
    a: list[tuple[float, float, float, float]],
    b: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, float, float]]:
    out: list[tuple[float, float, float, float]] = []
    for ax0, ay0, ax1, ay1 in a:
        for bx0, by0, bx1, by1 in b:
            x0, y0 = max(ax0, bx0), max(ay0, by0)
            x1, y1 = min(ax1, bx1), min(ay1, by1)
            if x1 > x0 and y1 > y0:
                out.append((x0, y0, x1, y1))
    return out


def _scan_text_clip_regions(
    page: pikepdf.Page,
    crop_box: tuple[float, float, float, float],
    page_rotation: int,
) -> tuple[
    list[Optional[list[tuple[float, float, float, float]]]],
    list[Optional[list[tuple[float, float, float, float]]]],
]:
    """Return per-BT-block and per-text-showing-operator active rect clip regions (visual coords).

    An entry of ``None`` means "no definite rectangular clip in effect" and is never used to
    flag characters. Non-rectangular clip paths (curves ``c/v/y``) conservatively reset the
    entry to None so normal body text is never misclassified as clipped. Both lists are empty
    when the content stream cannot be walked reliably.
    """
    try:
        instructions = list(pikepdf.parse_content_stream(page))
    except Exception:
        return [], []

    stack: list[tuple[Matrix, Optional[list[tuple[float, float, float, float]]]]] = [
        (Matrix.identity(), None)
    ]
    pending_rects: list[tuple[float, float, float, float]] = []
    pending_has_curve = False
    pending_clip = False
    per_bt: list[Optional[list[tuple[float, float, float, float]]]] = []
    per_text_op: list[Optional[list[tuple[float, float, float, float]]]] = []

    for inst in instructions:
        try:
            op = str(inst.operator)
        except Exception:
            return [], []
        operands = inst.operands
        ctm, clip = stack[-1]
        if op == "q":
            stack.append((ctm, clip))
        elif op == "Q":
            if len(stack) > 1:
                stack.pop()
        elif op == "cm":
            try:
                vals = [float(v) for v in operands]
            except Exception:
                vals = []
            if len(vals) == 6:
                new_ctm = Matrix(*vals).matmul(ctm)
                stack[-1] = (new_ctm, clip)
        elif op == "re":
            try:
                x, y, w, h = (float(v) for v in operands)
            except Exception:
                pending_has_curve = True
                continue
            x0, x1 = (x, x + w) if w >= 0 else (x + w, x)
            y0, y1 = (y, y + h) if h >= 0 else (y + h, y)
            pending_rects.append((x0, y0, x1, y1))
        elif op in _CURVE_PATH_OPS:
            pending_has_curve = True
        elif op in ("W", "W*"):
            pending_clip = True
        elif op in _PATH_PAINT_OPS:
            if pending_clip:
                if pending_has_curve or not pending_rects:
                    # Curve/scalar clip: unknown region -> treat as unclipped (conservative).
                    stack[-1] = (ctm, None)
                else:
                    visual_rects: list[tuple[float, float, float, float]] = []
                    for rx0, ry0, rx1, ry1 in pending_rects:
                        pdf_rect = ctm.transform_bbox((rx0, ry0, rx1, ry1))
                        visual_rects.append(pdf_to_visual_bbox(pdf_rect, crop_box, page_rotation))
                    merged = visual_rects if clip is None else _intersect_rect_lists(clip, visual_rects)
                    stack[-1] = (ctm, merged)
            pending_rects = []
            pending_has_curve = False
            pending_clip = False
        elif op == "BT":
            per_bt.append(clip)
        elif op in _TEXT_SHOW_OPS:
            per_text_op.append(clip)

    return per_bt, per_text_op


def _normalize_clip_region(
    region: Optional[list[tuple[float, float, float, float]]],
    vis_w: float,
    vis_h: float,
) -> Optional[list[tuple[float, float, float, float]]]:
    """Drop degenerate clip regions; a near-full-page clip is treated as "no clip"."""
    if not region:
        return None
    page_area = max(vis_w * vis_h, 1.0)
    kept: list[tuple[float, float, float, float]] = []
    for x0, y0, x1, y1 in region:
        w, h = x1 - x0, y1 - y0
        if w <= 0.5 or h <= 0.5:
            continue
        if (w * h) / page_area >= 0.995:
            continue
        kept.append((x0, y0, x1, y1))
    return kept or None


def _rect_contains_center(
    rects: list[tuple[float, float, float, float]],
    cx: float,
    cy: float,
    tol: float,
) -> bool:
    for x0, y0, x1, y1 in rects:
        if (x0 - tol) <= cx <= (x1 + tol) and (y0 - tol) <= cy <= (y1 + tol):
            return True
    return False


def preflight_page(
    page_index: int,
    pike_page: pikepdf.Page,
    pdfium_page: pdfium.PdfPage,
    in_page_range: bool = True,
) -> tuple[PagePreflight, list[ImageBlock], list[float], list[float], int]:
    """Run Pass 1 short-circuit triage on a single page."""
    mbox, cbox, rot = _extract_page_boxes(pike_page)
    cbox_t = (cbox[0], cbox[1], cbox[2], cbox[3])
    vis_w, vis_h = visual_dimensions(cbox_t, rot)
    page_area = max(vis_w * vis_h, 1.0)

    if not in_page_range:
        return (
            PagePreflight(page_type="out_of_range_bypass", route_channel="bypass_clean"),
            [],
            mbox,
            cbox,
            rot,
        )

    suspect_fonts = audit_page_fonts(pike_page)
    has_ca_zero, _ = _collect_ca_zero_ops(pike_page)

    image_bboxes: list[tuple[int, tuple[float, float, float, float]]] = []
    large_images: list[ImageBlock] = []
    large_image_cnt = 0
    glyph_path_bboxes: list[tuple[float, float, float, float]] = []
    text_obj_z: dict[int, int] = {}
    text_obj_ordinal: dict[int, int] = {}
    text_obj_seen = 0
    compound_filled_segments = 0

    def scan_objects(objs: Any, z_counter: list[int]) -> None:
        nonlocal compound_filled_segments, text_obj_seen, large_image_cnt
        for obj in objs:
            otype = obj.type
            if otype == pdfium_raw.FPDF_PAGEOBJ_TEXT:
                z = z_counter[0]
                z_counter[0] += 1
                ordinal = text_obj_seen
                text_obj_seen += 1
                try:
                    ptr = int(ctypes.cast(obj.raw, ctypes.c_void_p).value or 0)
                    if ptr:
                        text_obj_z[ptr] = z
                        text_obj_ordinal[ptr] = ordinal
                except Exception:
                    pass
            elif otype == pdfium_raw.FPDF_PAGEOBJ_IMAGE:
                z = z_counter[0]
                z_counter[0] += 1
                try:
                    pos = obj.get_bounds()
                except Exception:
                    pos = obj.get_pos()
                v_box = pdf_to_visual_bbox(pos, cbox_t, rot)
                cx0 = max(0.0, min(vis_w, v_box[0]))
                cy0 = max(0.0, min(vis_h, v_box[1]))
                cx1 = max(0.0, min(vis_w, v_box[2]))
                cy1 = max(0.0, min(vis_h, v_box[3]))
                if cx1 > cx0 and cy1 > cy0:
                    clipped = (cx0, cy0, cx1, cy1)
                    image_bboxes.append((z, clipped))
                    if (cx1 - cx0) >= 80.0 and (cy1 - cy0) >= 80.0:
                        large_image_cnt += 1
                    # Record >=8x8pt raster icons/avatars as layout obstacles while keeping
                    # >=80x80pt strictly for large_image_count and native_mixed triage.
                    if (cx1 - cx0) >= 8.0 and (cy1 - cy0) >= 8.0:
                        large_images.append(
                            ImageBlock(
                                id=f"p{page_index}_img{len(large_images) + 1}",
                                bbox=[round(cx0, 2), round(cy0, 2), round(cx1, 2), round(cy1, 2)],
                                z_index=z,
                                needs_ocr=False,
                            )
                        )
            elif otype == pdfium_raw.FPDF_PAGEOBJ_PATH:
                z_counter[0] += 1
                try:
                    fill_mode = ctypes.c_int(0)
                    stroke = ctypes.c_int(0)
                    pdfium_raw.FPDFPath_GetDrawMode(obj.raw, ctypes.byref(fill_mode), ctypes.byref(stroke))
                    if fill_mode.value != 0:
                        pos = obj.get_bounds()
                        v_box = pdf_to_visual_bbox(pos, cbox_t, rot)
                        pw, ph = v_box[2] - v_box[0], v_box[3] - v_box[1]
                        n_pts = pdfium_raw.FPDFPath_CountSegments(obj.raw)
                        if n_pts >= 40 and pw >= 20.0 and ph >= 12.0:
                            compound_filled_segments += n_pts
                        if 2.0 <= pw <= 72.0 and 2.0 <= ph <= 72.0:
                            aspect = pw / max(ph, 0.1)
                            if 0.1 <= aspect <= 8.0 and n_pts >= 6:
                                glyph_path_bboxes.append(v_box)
                except Exception:
                    pass

    z_counter = [0]
    try:
        scan_objects(pdfium_page.get_objects(max_depth=5), z_counter)
    except TypeError:
        scan_objects(pdfium_page.get_objects(), z_counter)

    max_img_cov = max((((b[2] - b[0]) * (b[3] - b[1])) / page_area for _, b in image_bboxes), default=0.0)
    total_img_cov = _estimate_union_coverage([b for _, b in image_bboxes], vis_w, vis_h)
    large_img_z_boxes = [(z, b) for z, b in image_bboxes if ((b[2] - b[0]) * (b[3] - b[1])) / page_area >= 0.50]

    tp = pdfium_page.get_textpage()
    total_non_ws = 0
    tr3_count = 0
    tr7_count = 0
    ca_zero_count = 0
    white_text_count = 0
    clipped_count = 0
    occluded_count = 0
    invisible_count = 0
    invisible_overlaps_large = False
    exempt_symbol_chars = 0
    bad_codepoint_count = 0
    high_risk_font_chars = 0
    font_sizes: list[float] = []
    text_area_sum = 0.0

    font_buf = ctypes.create_string_buffer(256)
    font_flags = ctypes.c_int(0)
    r_c, g_c, b_c, a_c = ctypes.c_uint(0), ctypes.c_uint(0), ctypes.c_uint(0), ctypes.c_uint(0)

    suspect_by_clean_name = {_strip_subset_prefix(sf.base_font): sf for sf in suspect_fonts.values()}

    # Rectangular clip (`re W n`) tracking: only used when the count of BT blocks matches the
    # count of granted text objects, otherwise we conservatively treat the page as unclipped.
    bt_clips, _ = _scan_text_clip_regions(pike_page, cbox_t, rot)
    clip_rack: list[Optional[list[tuple[float, float, float, float]]]]
    if bt_clips and len(bt_clips) == text_obj_seen:
        clip_rack = [_normalize_clip_region(c, vis_w, vis_h) for c in bt_clips]
    else:
        clip_rack = []

    prev_was_newline = True
    try:
        total_chars = tp.count_chars()
        for i in range(total_chars):
            uni = pdfium_raw.FPDFText_GetUnicode(tp.raw, i)
            ch = chr(uni) if uni > 0 else ""
            if not ch or ch.isspace():
                if ch in ("\n", "\r"):
                    prev_was_newline = True
                continue
            total_non_ws += 1
            cbox_pdf = tp.get_charbox(i)
            vbox = pdf_to_visual_bbox(cbox_pdf, cbox_t, rot)
            fs = float(pdfium_raw.FPDFText_GetFontSize(tp.raw, i) or 0.0)
            if fs <= 1.5 and (vbox[3] - vbox[1]) > 1.5:
                fs = max(fs, (vbox[3] - vbox[1]) * 1.15)
            if fs > 0:
                font_sizes.append(fs)

            n_len = pdfium_raw.FPDFText_GetFontInfo(tp.raw, i, font_buf, 256, ctypes.byref(font_flags))
            fname = font_buf.value.decode("utf-8", errors="ignore") if n_len > 0 else ""
            clean_fname = _strip_subset_prefix(fname)

            tr = 0
            tz = z_counter[0]
            tptr = -1
            try:
                tobj = pdfium_raw.FPDFText_GetTextObject(tp.raw, i)
                if tobj:
                    tr = int(pdfium_raw.FPDFTextObj_GetTextRenderMode(tobj))
                    pdfium_raw.FPDFPageObj_GetFillColor(
                        tobj, ctypes.byref(r_c), ctypes.byref(g_c), ctypes.byref(b_c), ctypes.byref(a_c)
                    )
                    tptr = int(ctypes.cast(tobj, ctypes.c_void_p).value or 0)
                    tz = text_obj_z.get(tptr, z_counter[0])
            except Exception:
                pass

            is_tr3 = tr == 3
            is_tr7 = tr == 7
            is_ca0 = has_ca_zero and a_c.value < 3
            is_white = r_c.value >= 253 and g_c.value >= 253 and b_c.value >= 253
            is_occluded = any(iz > tz and bbox_ioa(vbox, lb) >= 0.95 for iz, lb in large_img_z_boxes)
            region: Optional[list[tuple[float, float, float, float]]] = None
            ordinal = text_obj_ordinal.get(tptr, -1)
            if 0 <= ordinal < len(clip_rack):
                region = clip_rack[ordinal]
            is_clipped = False
            if region is not None:
                is_clipped = not _rect_contains_center(
                    region,
                    (vbox[0] + vbox[2]) * 0.5,
                    (vbox[1] + vbox[3]) * 0.5,
                    2.0,
                )
            if is_tr3:
                tr3_count += 1
            if is_tr7:
                tr7_count += 1
            if is_ca0:
                ca_zero_count += 1
            if is_white:
                white_text_count += 1
            if is_occluded:
                occluded_count += 1
            if is_clipped:
                clipped_count += 1

            char_invisible = is_tr3 or is_ca0 or is_occluded or is_clipped
            if char_invisible:
                invisible_count += 1
                if is_occluded or any(bbox_ioa(vbox, lb) >= 0.50 for _, lb in large_img_z_boxes):
                    invisible_overlaps_large = True
                prev_was_newline = False
                continue

            text_area_sum += max(0.0, (vbox[2] - vbox[0]) * (vbox[3] - vbox[1]))
            is_pua = 0xE000 <= ord(ch) <= 0xF8FF
            if _ICON_FONT_RE.search(clean_fname) or (is_pua and prev_was_newline):
                exempt_symbol_chars += 1
            else:
                if _is_bad_codepoint(ch):
                    bad_codepoint_count += 1
                if clean_fname in suspect_by_clean_name:
                    high_risk_font_chars += 1
                    suspect_by_clean_name[clean_fname].char_count += 1
            prev_was_newline = False
    finally:
        tp.close()
    visible_non_ws = max(total_non_ws - invisible_count, 0)
    eff_visible = max(visible_non_ws - exempt_symbol_chars, 0)
    inv_ratio = (invisible_count / total_non_ws) if total_non_ws > 0 else 0.0
    bad_ratio = (bad_codepoint_count / eff_visible) if eff_visible > 0 else 0.0
    hr_ratio = (high_risk_font_chars / eff_visible) if eff_visible > 0 else 0.0
    text_area_ratio = text_area_sum / page_area
    fs_p90 = sorted(font_sizes)[int(0.9 * (len(font_sizes) - 1))] if font_sizes else 0.0
    line_bands, line_cluster_ratio = _cluster_glyph_paths(glyph_path_bboxes)

    metrics = PagePreflightMetrics(
        total_non_ws_chars=total_non_ws,
        visible_non_ws_chars=visible_non_ws,
        exempt_symbol_chars=exempt_symbol_chars,
        effective_visible_chars=eff_visible,
        invisible_char_ratio=round(inv_ratio, 4),
        ca_zero_count=ca_zero_count,
        white_text_count=white_text_count,
        clipped_count=clipped_count,
        occluded_by_bg_count=occluded_count,
        tr3_count=tr3_count,
        tr7_count=tr7_count,
        bad_codepoint_ratio=round(bad_ratio, 4),
        high_risk_font_char_ratio=round(hr_ratio, 4),
        max_image_coverage=round(max_img_cov, 4),
        total_image_coverage=round(total_img_cov, 4),
        text_area_ratio=round(text_area_ratio, 6),
        font_size_p90=round(fs_p90, 2),
        large_image_count=large_image_cnt,
        glyph_like_path_count=len(glyph_path_bboxes),
        line_band_count=line_bands,
        line_cluster_ratio=round(line_cluster_ratio, 4),
        has_line_clusters=line_bands >= 2 and line_cluster_ratio >= 0.50,
        suspect_fonts=[sf for sf in suspect_fonts.values() if sf.char_count > 0],
    )

    # 0 -> 7 short-circuit waterfall
    if total_non_ws >= 10 and inv_ratio >= 0.80 and max_img_cov >= 0.50 and invisible_overlaps_large:
        return (
            PagePreflight(
                page_type="invisible_ocr_layer",
                route_channel="bypass_visual",
                warnings=[WARN_INVISIBLE_OCR_SKIPPED],
                metrics=metrics,
            ),
            large_images,
            mbox,
            cbox,
            rot,
        )

    is_scan_by_cov = visible_non_ws < 15 and (max_img_cov >= 0.70 or total_img_cov >= 0.80)
    is_scan_by_sparse = visible_non_ws < 40 and text_area_ratio <= 0.01 and fs_p90 <= 12.0 and max_img_cov >= 0.25
    if is_scan_by_cov or is_scan_by_sparse:
        return (
            PagePreflight(
                page_type="scan_or_image",
                route_channel="bypass_visual",
                warnings=[WARN_SCAN_PAGE_SKIPPED],
                metrics=metrics,
            ),
            large_images,
            mbox,
            cbox,
            rot,
        )

    if visible_non_ws < 15 and (
        (len(glyph_path_bboxes) >= 200 and line_bands >= 2 and line_cluster_ratio >= 0.50)
        or compound_filled_segments >= 4000
    ):
        return (
            PagePreflight(
                page_type="outlined_curves",
                route_channel="bypass_visual",
                warnings=[WARN_OUTLINED_TEXT_SKIPPED],
                metrics=metrics,
            ),
            large_images,
            mbox,
            cbox,
            rot,
        )

    if visible_non_ws == 0:
        return (
            PagePreflight(page_type="blank_or_graphic", route_channel="bypass_clean", metrics=metrics),
            large_images,
            mbox,
            cbox,
            rot,
        )

    if _garbled_exceeds_threshold(bad_codepoint_count, eff_visible) or _garbled_exceeds_threshold(
        high_risk_font_chars, eff_visible
    ):
        return (
            PagePreflight(
                page_type="cmap_garbled",
                route_channel="bypass_visual",
                warnings=[WARN_CMAP_GARBLED_BYPASSED],
                metrics=metrics,
            ),
            large_images,
            mbox,
            cbox,
            rot,
        )

    if large_image_cnt > 0:
        return (
            PagePreflight(page_type="native_mixed", route_channel="native_vector", metrics=metrics),
            large_images,
            mbox,
            cbox,
            rot,
        )

    return (
        PagePreflight(page_type="native", route_channel="native_vector", metrics=metrics),
        large_images,
        mbox,
        cbox,
        rot,
    )


def run_pass1_preflight(
    source_ref_path: str,
    target_pages: set[int] | None = None,
) -> list[tuple[PagePreflight, list[ImageBlock], list[float], list[float], int]]:
    """Run Pass 1 PreFlightRouter across all pages of source_ref.pdf."""
    results: list[tuple[PagePreflight, list[ImageBlock], list[float], list[float], int]] = []
    with PDFIUM_LOCK:
        with pikepdf.open(source_ref_path) as pike_pdf:
            pdfium_doc = pdfium.PdfDocument(source_ref_path)
            try:
                for idx in range(len(pike_pdf.pages)):
                    in_range = target_pages is None or idx in target_pages
                    p_page = pdfium_doc[idx]
                    try:
                        results.append(preflight_page(idx, pike_pdf.pages[idx], p_page, in_page_range=in_range))
                    finally:
                        p_page.close()
            finally:
                pdfium_doc.close()
    return results
