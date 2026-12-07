"""Pass 9: VectorOverlayWriter (CIDFontType2 overlay, inline XObjects, outlines, 3 export modes)."""

from __future__ import annotations

import decimal
from pathlib import Path
from typing import Any, Optional

import pikepdf

from fidelpdf.fonts.embedder import EmbeddedFontHandle, subset_and_embed_font
from fidelpdf.fonts.resolver import FontSpec, resolve_font
from fidelpdf.geometry import visual_dimensions, visual_to_pdf_text_matrix
from fidelpdf.ir.schema import BlockIR, IRDocument, OutlineNode, PageIR
from fidelpdf.passes.pass7_typesetter import expand_display_tokens


def _hex_gid_bytes(gids: list[int]) -> bytes:
    """Pack GIDs as 2-byte big-endian bytes for pikepdf.String inside Identity-H TJ."""
    out = bytearray()
    for g in gids:
        out.append((g >> 8) & 0xFF)
        out.append(g & 0xFF)
    return bytes(out)


def _format_num(val: float) -> str:
    return f"{val:.4f}".rstrip("0").rstrip(".") or "0"


def _build_page_overlay_bytes(
    page_ir: PageIR,
    font_handles: dict[tuple[str, int], EmbeddedFontHandle],
) -> bytes:
    cbox_t = (
        float(page_ir.crop_box[0]),
        float(page_ir.crop_box[1]),
        float(page_ir.crop_box[2]),
        float(page_ir.crop_box[3]),
    )
    rot = page_ir.page_rotation
    chunks: list[str] = ["q\n"]

    for blk in page_ir.blocks:
        if blk.locked or blk.typeset_result is None:
            continue
        tr = blk.typeset_result
        fs = max(tr.fitted_font_size, 4.0)
        lh = max(tr.fitted_line_height, 1.0)
        ls = tr.letter_spacing
        lx0, ly0, lx1, ly1 = blk.layout_bbox
        box_w = max(lx1 - lx0, 10.0)
        box_h = max(ly1 - ly0, fs)

        tok_lines = tr.line_tokens or [[ln] for ln in tr.lines]
        n_lines = max(len(tok_lines), 1)
        total_h = fs + (n_lines - 1) * fs * lh
        if blk.style.valign == "middle":
            y0_base = ly0 + max(0.0, (box_h - total_h) * 0.5) + fs * 0.85
        elif blk.style.valign == "bottom":
            y0_base = ly1 - total_h + fs * 0.85
        else:
            y0_base = ly0 + fs * 0.85

        raw_full = blk.dst_text if blk.dst_text is not None else blk.src_text
        plain_for_font = "".join(v for k, v in expand_display_tokens(blk, raw_full) if k == "text")
        spec = resolve_font(blk.style.font_family, blk.style.is_bold, blk.style.is_italic, plain_for_font or raw_full)
        handle = font_handles.get((spec.path, spec.font_number))
        if handle is None:
            continue

        # Color operators (CMYK priority if original had CMYK)
        if blk.style.color_cmyk and len(blk.style.color_cmyk) == 4:
            c, m_v, y_v, k_v = blk.style.color_cmyk
            color_cmd = f"{_format_num(c)} {_format_num(m_v)} {_format_num(y_v)} {_format_num(k_v)} k\n"
        else:
            r, g, b = [max(0.0, min(1.0, v / 255.0)) for v in blk.style.color_rgb[:3]]
            color_cmd = f"{_format_num(r)} {_format_num(g)} {_format_num(b)} rg\n"

        chunks.append(color_cmd)
        for li, line_toks in enumerate(tok_lines):
            y_base = y0_base + li * fs * lh
            # Measure line width for align
            line_w = 0.0
            for tok in line_toks:
                ptok = blk.protected_tokens.get(tok)
                if ptok and ptok.kind == "inline_formula":
                    line_w += ptok.bbox_size[0] if ptok.bbox_size else fs * 1.5
                else:
                    line_w += (handle.shape_line(tok, ls).total_advance_em / 1000.0) * fs

            if blk.style.align == "center":
                cur_vx = lx0 + (box_w - line_w) * 0.5
            elif blk.style.align == "right":
                cur_vx = lx1 - line_w
            else:
                cur_vx = lx0

            for tok in line_toks:
                ptok = blk.protected_tokens.get(tok)
                if ptok and ptok.kind == "inline_formula" and ptok.xobj_id:
                    a, b, c, d, e, f = visual_to_pdf_text_matrix(cur_vx, y_base, cbox_t, rot, blk.rotation)
                    xname = "/" + ptok.xobj_id.lstrip("/")
                    chunks.append(f"q {_format_num(a)} {_format_num(b)} {_format_num(c)} {_format_num(d)} {_format_num(e)} {_format_num(f)} cm {xname} Do Q\n")
                    cur_vx += ptok.bbox_size[0] if ptok.bbox_size else fs * 1.5
                    continue
                if not tok:
                    continue
                run = handle.shape_line(tok, letter_spacing_em=ls)
                if not run.gids:
                    continue
                a, b, c, d, e, f = visual_to_pdf_text_matrix(cur_vx, y_base, cbox_t, rot, blk.rotation)
                tm_str = f"{_format_num(a * fs)} {_format_num(b * fs)} {_format_num(c * fs)} {_format_num(d * fs)} {_format_num(e)} {_format_num(f)} Tm"
                # Build TJ array with explicit GID advance corrections
                tj_parts: list[str] = []
                for gid, x_adv_em in zip(run.gids, run.x_advances):
                    tj_parts.append(f"<{gid:04X}>")
                    w_1000 = handle.default_widths_1000.get(gid, 1000)
                    adj = w_1000 - x_adv_em
                    if abs(adj) >= 0.5:
                        tj_parts.append(f"{adj:.2f}")
                chunks.append(f"BT /{handle.resource_name.lstrip('/')} 1 Tf {tm_str} [{' '.join(tj_parts)}] TJ ET\n")
                cur_vx += (run.total_advance_em / 1000.0) * fs

    chunks.append("Q\n")
    return "".join(chunks).encode("ascii")


def _write_outlines(pdf: pikepdf.Pdf, outlines: list[OutlineNode], page_multiplier: int = 1) -> None:
    if not outlines:
        return
    n_pages = len(pdf.pages)

    def build_items(nodes: list[OutlineNode]) -> list[pikepdf.OutlineItem]:
        items: list[pikepdf.OutlineItem] = []
        for n in nodes:
            title = n.dst_title or n.src_title or "Untitled"
            t_page = min(max(0, n.target_page * page_multiplier), max(0, n_pages - 1))
            oi = pikepdf.OutlineItem(title, t_page)
            if n.children:
                oi.children.extend(build_items(n.children))
            items.append(oi)
        return items

    with pdf.open_outline() as outline:
        outline.root.clear()
        outline.root.extend(build_items(outlines))


def _save_pdf(
    pdf: pikepdf.Pdf,
    output_path: Path,
    encryption: Optional[dict[str, Any]] = None,
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if encryption:
        perms = pikepdf.Permissions(
            extract=bool(encryption.get("allow_extract", True)),
            print_highres=bool(encryption.get("allow_print", True)),
            modify_assembly=False,
            modify_form=False,
            modify_annotation=False,
            modify_other=False,
        )
        enc = pikepdf.Encryption(
            owner=str(encryption.get("owner_password", "fidelpdf-owner")),
            user=str(encryption.get("user_password", "")),
            allow=perms,
            aes=True,
        )
        pdf.save(output_path, encryption=enc)
    else:
        pdf.save(output_path)


def run_pass9_write(
    clean_base_path: Path | str,
    source_ref_path: Path | str,
    ir: IRDocument,
    output_path: Path | str,
    mode: str = "mono",
    slice_only: bool = False,
    encryption: Optional[dict[str, Any]] = None,
) -> Path:
    """Pass 8 + Pass 9: Embed subset CIDFontType2 fonts, overlay vector text, and export mono/dual_side/dual_alt."""
    out_path = Path(output_path)

    with pikepdf.open(clean_base_path) as mono_pdf:
        # Collect texts grouped by resolved FontSpec
        texts_by_spec: dict[tuple[str, int], tuple[FontSpec, list[str]]] = {}
        for page_ir in ir.pages:
            if page_ir.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
                continue
            for blk in page_ir.blocks:
                if blk.locked or blk.typeset_result is None:
                    continue
                raw_full = blk.dst_text if blk.dst_text is not None else blk.src_text
                plain = "".join(v for k, v in expand_display_tokens(blk, raw_full) if k == "text")
                spec = resolve_font(blk.style.font_family, blk.style.is_bold, blk.style.is_italic, plain or raw_full)
                key = (spec.path, spec.font_number)
                bucket = texts_by_spec.setdefault(key, (spec, []))
                tok_lines = blk.typeset_result.line_tokens or [[ln] for ln in blk.typeset_result.lines]
                for lt in tok_lines:
                    for tok in lt:
                        if tok not in blk.protected_tokens or blk.protected_tokens[tok].kind != "inline_formula":
                            if tok:
                                bucket[1].append(tok)

        font_handles: dict[tuple[str, int], EmbeddedFontHandle] = {}
        for idx, (key, (spec, texts)) in enumerate(texts_by_spec.items()):
            font_handles[key] = subset_and_embed_font(
                mono_pdf,
                spec,
                texts or [" "],
                resource_name=f"/FidelF{idx}",
            )

        # Render overlay per native_vector page
        for page_ir in ir.pages:
            if page_ir.preflight.route_channel not in ("native_vector", "ocr_inpainted"):
                continue
            has_unlocked = any((not b.locked and b.typeset_result is not None) for b in page_ir.blocks)
            if not has_unlocked:
                continue
            page = mono_pdf.pages[page_ir.page_index]
            res = page.get("/Resources")
            if not isinstance(res, pikepdf.Dictionary):
                res = pikepdf.Dictionary()
                page["/Resources"] = res
            if "/Font" not in res or not isinstance(res["/Font"], pikepdf.Dictionary):
                res["/Font"] = pikepdf.Dictionary()
            for handle in font_handles.values():
                res["/Font"][pikepdf.Name(handle.resource_name)] = handle.font_dict

            ov_bytes = _build_page_overlay_bytes(page_ir, font_handles)
            if "/Contents" in page:
                raw_c = page["/Contents"]
                orig_streams = list(raw_c) if isinstance(raw_c, pikepdf.Array) else [raw_c]
            else:
                orig_streams = []
            page["/Contents"] = pikepdf.Array(
                [mono_pdf.make_stream(b"q\n"), *orig_streams, mono_pdf.make_stream(b"\nQ\n" + ov_bytes)]
            )

        # Active page indices when slice_only=True
        active_indices = [
            p.page_index
            for p in ir.pages
            if not (slice_only and p.preflight.page_type == "out_of_range_bypass")
        ]
        if not active_indices:
            active_indices = [p.page_index for p in ir.pages]

        if mode == "mono":
            if slice_only and len(active_indices) < len(mono_pdf.pages):
                keep_set = set(active_indices)
                for idx in range(len(mono_pdf.pages) - 1, -1, -1):
                    if idx not in keep_set:
                        del mono_pdf.pages[idx]
            _write_outlines(mono_pdf, ir.outlines, page_multiplier=1)
            _save_pdf(mono_pdf, out_path, encryption)
            return out_path

        with pikepdf.open(source_ref_path) as src_pdf:
            out_pdf = pikepdf.new()
            if mode == "dual_side":
                for p_idx in active_indices:
                    p_ir = ir.pages[p_idx]
                    cbox_t = (p_ir.crop_box[0], p_ir.crop_box[1], p_ir.crop_box[2], p_ir.crop_box[3])
                    vw, vh = visual_dimensions(cbox_t, p_ir.page_rotation)
                    dst_p = out_pdf.add_blank_page(page_size=(vw * 2.0, vh))
                    dst_p.add_overlay(src_pdf.pages[p_idx], pikepdf.Rectangle(0.0, 0.0, vw, vh))
                    dst_p.add_overlay(mono_pdf.pages[p_idx], pikepdf.Rectangle(vw, 0.0, vw * 2.0, vh))
                _write_outlines(out_pdf, ir.outlines, page_multiplier=1)
            elif mode == "dual_alt":
                for p_idx in active_indices:
                    out_pdf.pages.append(src_pdf.pages[p_idx])
                    out_pdf.pages.append(mono_pdf.pages[p_idx])
                _write_outlines(out_pdf, ir.outlines, page_multiplier=2)
            else:
                raise ValueError(f"Unsupported export mode: {mode}")

            _save_pdf(out_pdf, out_path, encryption)
            return out_path
