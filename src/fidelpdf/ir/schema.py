"""IR Schema v1.2 (Pydantic v2) and Pass 2 CharMap dataclasses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


@dataclass
class CharMap:
    """Character-level alignment record produced by Pass 2 and consumed by Pass 3/4/5."""

    char: str
    src_bbox: tuple[float, float, float, float]
    stream_id: str
    op_index: int
    elem_index: int
    code: int
    advance_pt: float
    width_raw: float = 0.0
    em_scale: float = 1000.0
    code_index: int = 0
    bytes_per_char: int = 1
    font_key: str = ""
    font_name: str = ""
    font_size: float = 12.0
    font_family: Literal["sans", "serif", "mono"] = "sans"
    is_bold: bool = False
    is_italic: bool = False
    tr: int = 0
    fill_rgb: tuple[int, int, int] = (0, 0, 0)
    fill_cmyk: Optional[tuple[float, float, float, float]] = None
    rotation_deg: float = 0.0
    writing_mode: Literal["horizontal", "vertical"] = "horizontal"
    is_vertical: bool = False
    baseline_y: float = 0.0
    is_ligature_extra: bool = False
    glyph_count: int = 1
    extra_elem_indices: list[int] = field(default_factory=list)
    extra_op_refs: list[Any] = field(default_factory=list)


class SuspectFont(BaseModel):
    font_key: str
    base_font: str
    reason: str
    char_count: int


class DocPreflight(BaseModel):
    encryption_status: Literal["unencrypted", "owner_locked_only", "encrypted_locked"] = "unencrypted"
    has_acroform: bool = False
    has_xfa: bool = False
    chunked_execution: bool = False
    doc_warnings: list[str] = Field(default_factory=list)


class PagePreflightMetrics(BaseModel):
    total_non_ws_chars: int = 0
    visible_non_ws_chars: int = 0
    exempt_symbol_chars: int = 0
    effective_visible_chars: int = 0
    invisible_char_ratio: float = 0.0
    ca_zero_count: int = 0
    white_text_count: int = 0
    clipped_count: int = 0
    occluded_by_bg_count: int = 0
    tr3_count: int = 0
    tr7_count: int = 0
    bad_codepoint_ratio: float = 0.0
    high_risk_font_char_ratio: float = 0.0
    max_image_coverage: float = 0.0
    total_image_coverage: float = 0.0
    text_area_ratio: float = 0.0
    font_size_p90: float = 0.0
    large_image_count: int = 0
    glyph_like_path_count: int = 0
    line_band_count: int = 0
    line_cluster_ratio: float = 0.0
    has_line_clusters: bool = False
    suspect_fonts: list[SuspectFont] = Field(default_factory=list)


TRANSLATABLE_CHANNELS: tuple[str, ...] = ("native_vector", "ocr_inpainted")


class PagePreflight(BaseModel):
    page_type: Literal[
        "out_of_range_bypass",
        "invisible_ocr_layer",
        "scan_or_image",
        "outlined_curves",
        "blank_or_graphic",
        "cmap_garbled",
        "native_mixed",
        "native",
    ] = "native"
    route_channel: Literal["native_vector", "ocr_inpainted", "bypass_clean", "bypass_visual"] = "native_vector"
    warnings: list[str] = Field(default_factory=list)
    metrics: PagePreflightMetrics = Field(default_factory=PagePreflightMetrics)


class OutlineNode(BaseModel):
    id: str
    src_title: str
    dst_title: Optional[str] = None
    target_page: int = 0
    dest_raw: Optional[Any] = None
    children: list["OutlineNode"] = Field(default_factory=list)


class ImageBlock(BaseModel):
    id: str
    bbox: list[float]
    z_index: int = 0
    needs_ocr: bool = False


class TableCell(BaseModel):
    cell_id: str
    row: int
    col: int
    rowspan: int = 1
    colspan: int = 1
    bbox: list[float]
    padding: list[float] = Field(default_factory=lambda: [4.0, 6.0, 4.0, 6.0])


class TableGrid(BaseModel):
    id: str
    bbox: list[float]
    row_count: int
    col_count: int
    uniform_row_font_sync: bool = True
    cells: list[TableCell] = Field(default_factory=list)
    continued_from_grid_id: Optional[str] = None
    has_repeated_header: bool = False
    inherited_headers: list[str] = Field(default_factory=list)


class FlowLink(BaseModel):
    group_id: str
    part_index: int
    total_parts: int
    char_ratio: float


class TJSliceItem(BaseModel):
    elem_index: int
    code_index: int = 0
    bytes_per_char: int = 1
    code: int
    width_raw: float
    em_scale: float = 1000.0


class StreamOpRef(BaseModel):
    stream_id: str
    op_indices: list[int] = Field(default_factory=list)
    tj_slice: Optional[list[TJSliceItem]] = None


class ProtectedToken(BaseModel):
    text: str
    kind: Literal[
        "model", "measurement", "url", "email", "cert", "currency", "inline_formula", "superscript", "custom"
    ] = "custom"
    xobj_id: Optional[str] = None
    bbox_size: Optional[list[float]] = None
    baseline_offset: float = 0.0
    # Superscript runs: rendered at `size_ratio * font_size` and raised by `rise_ratio` em.
    size_ratio: float = 1.0
    rise_ratio: float = 0.0
    src_op_refs: list[StreamOpRef] = Field(default_factory=list)


class BlockStyle(BaseModel):
    original_font_name: str = ""
    font_family: Literal["sans", "serif", "mono"] = "sans"
    is_bold: bool = False
    is_italic: bool = False
    is_underline: bool = False
    font_size: float = 12.0
    color_rgb: list[int] = Field(default_factory=lambda: [0, 0, 0])
    color_cmyk: Optional[list[float]] = None
    bg_color_rgb: Optional[list[int]] = None
    align: Literal["left", "center", "right", "justify"] = "left"
    valign: Literal["top", "middle", "bottom"] = "top"
    line_height: float = 1.2


class TypesetResult(BaseModel):
    fitted_font_size: float
    fitted_line_height: float
    letter_spacing: float = 0.0
    lines: list[str] = Field(default_factory=list)
    line_tokens: list[list[str]] = Field(default_factory=list)
    warning: Optional[str] = None
    # Global type-scale solver (docs/TYPE_SCALE_SOLVER.md). Optional so IR written by the
    # legacy engine round-trips unchanged and old workspaces still deserialize.
    group_id: Optional[str] = None
    target_scale: Optional[float] = None
    group_scale: Optional[float] = None
    escape: Optional[Literal["compress", "expand", "reflow", "overflow"]] = None
    # Narrow table-cell optimization (backward compatible defaults).
    use_condensed: bool = False
    horiz_scale: float = 100.0


class BlockIR(BaseModel):
    id: str
    source_layer: Literal["vector_text", "ocr_image", "ocr_outlined"] = "vector_text"
    block_type: Literal["title", "paragraph", "header", "footer", "table_cell", "caption", "display_math", "list_item"] = "paragraph"
    table_cell_ref: Optional[str] = None
    flow_link: Optional[FlowLink] = None
    reading_order: int = 0
    src_bbox: list[float]
    layout_bbox: list[float]
    # Pre-auto-fit box captured by Pass 7 on first run. The global type-scale solver
    # measures feasibility against this box, otherwise every block would already fit (the
    # legacy fitter expanded `layout_bbox` to make it so) and normalization could never fire.
    intent_bbox: Optional[list[float]] = None
    ocr_line_bboxes: list[list[float]] = Field(default_factory=list)
    rotation: float = 0.0
    writing_mode: Literal["horizontal", "vertical"] = "horizontal"
    # Paragraph base direction (roadmap Q12). `auto` means "derive from dst_text at render
    # time", so IR written before this field existed round-trips and behaves as LTR.
    direction: Literal["auto", "ltr", "rtl"] = "auto"
    stream_op_refs: list[StreamOpRef] = Field(default_factory=list)
    raw_src_text: str = ""
    src_text: str = ""
    protected_tokens: dict[str, ProtectedToken] = Field(default_factory=dict)
    dst_text: Optional[str] = None
    # D9: the pre-compression translation, kept so the workbench can compare/roll back.
    dst_text_origin: Optional[str] = None
    llm_compressed: bool = False
    style: BlockStyle = Field(default_factory=BlockStyle)
    spans: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    typeset_result: Optional[TypesetResult] = None
    user_edited: bool = False
    custom_font_size: bool = False
    initial_snapshot: Optional[dict[str, Any]] = None
    base_locked: bool = False
    locked: bool = False
    erased: bool = False
    user_created: bool = False
    # Promoted standalone vector list bullet (erased in Pass 5, re-drawn in Pass 9 aligned with layout_bbox).
    list_marker: Optional[dict[str, Any]] = None
    # True when a left-margin vector icon is too complex to erase safely; Pass 7 keeps the block vertically anchored.
    fixed_left_marker: bool = False


class OutlinedInkReport(BaseModel):
    """Telemetry for vector-outline (artwork-encoded text) erasure — see Pass 5 / outlined_ink."""

    streams: int = 0
    subpaths: int = 0
    dropped: int = 0
    kept: int = 0
    mixed_paths: int = 0
    # Subpaths protected because they are `re` rectangles (backgrounds, rules, table cells).
    kept_rect: int = 0
    # Subpaths protected because they became a clip region (removing them would crop other art).
    kept_clip: int = 0
    # Page totals (area-weighted over all unlocked blocks) — informational only.
    changed_ratio: Optional[float] = None
    # clean/source dark-pixel count inside those blocks; -1 when the source had no measurable ink.
    residual_ratio: Optional[float] = None
    # Per-block pixel gate: a block whose pixels did not move is a stalled residual outline.
    blocks_total: int = 0
    blocks_evaluated: int = 0
    stalled_blocks: list[str] = Field(default_factory=list)
    stalled_share: float = 0.0
    # ok | fail | fallback_raster | skipped
    gate: str = "skipped"
    # Raster inpainting was applied because the vector erase could not clear the page.
    fallback: Optional[str] = None


class PageIR(BaseModel):
    page_index: int
    width: float
    height: float
    media_box: list[float]
    crop_box: list[float]
    page_rotation: int = 0
    has_custom_lock_override: bool = False
    page_bypass_original: bool = False
    preflight: PagePreflight = Field(default_factory=PagePreflight)
    runtime_warnings: list[str] = Field(default_factory=list)
    foreground_overlays: list[str] = Field(default_factory=list)
    image_blocks: list[ImageBlock] = Field(default_factory=list)
    table_grids: list[TableGrid] = Field(default_factory=list)
    h_dividers: list[list[float]] = Field(default_factory=list)
    blocks: list[BlockIR] = Field(default_factory=list)
    outlined_ink: Optional[OutlinedInkReport] = None


class DocMeta(BaseModel):
    source_pdf: str = "source_ref.pdf"
    clean_base_pdf: str = "clean_base.pdf"
    source_lang: str = "auto"
    target_lang: Optional[str] = None
    preset: str = "general"
    page_count: int = 0
    doc_summary: Optional[str] = None
    glossary: dict[str, str] = Field(default_factory=dict)
    do_not_translate: list[str] = Field(default_factory=list)
    pdf_info: dict[str, str] = Field(default_factory=dict)
    dst_pdf_info: dict[str, str] = Field(default_factory=dict)
    translation_stats: Optional[dict[str, Any]] = None
    preflight: DocPreflight = Field(default_factory=DocPreflight)


class IRDocument(BaseModel):
    schema_version: str = "1.2"
    ir_kind: Literal["base_template", "derived_translation"] = "base_template"
    ir_revision: int = 1
    job_id: str
    doc_meta: DocMeta
    outlines: list[OutlineNode] = Field(default_factory=list)
    pages: list[PageIR] = Field(default_factory=list)

    def derive_for_language(self, target_lang: str, user_glossary: dict[str, str] | None = None) -> "IRDocument":
        """Create an independent derived_translation copy from base_template."""
        cloned = self.model_copy(deep=True)
        cloned.ir_kind = "derived_translation"
        cloned.ir_revision = 1
        cloned.doc_meta.target_lang = target_lang
        cloned.doc_meta.clean_base_pdf = "clean_base.pdf"
        if user_glossary:
            cloned.doc_meta.glossary.update(user_glossary)
        return cloned
