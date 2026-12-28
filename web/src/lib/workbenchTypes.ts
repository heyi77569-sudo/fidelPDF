export type SidebarTab = "translate" | "history" | "glossary" | "billing" | "usage" | "api";

export type AuthGateReason = "signin" | "export" | "unlock";

export const STEP_KEYS = [
  "parse_layout",
  "ocr_images",
  "pre_analyze",
  "parse_rest",
  "ocr_rest",
  "ai_translate",
  "redraw_images",
  "build_pdf",
] as const;

export type StepKey = (typeof STEP_KEYS)[number];
export type StepStatus = "pending" | "active" | "done" | "skipped";

export interface StepItemState {
  status: StepStatus;
  meta: string;
}

export interface PageMetaItem {
  page_index: number;
  width: number;
  height: number;
  page_type?: string;
}

export interface BlockStyleIR {
  font_family: string;
  font_size: number;
  line_height: number;
  is_bold: boolean;
  is_italic: boolean;
  is_underline?: boolean;
  color_rgb: number[];
  bg_color_rgb?: number[] | null;
  align: string;
  valign?: string;
}

export interface TypesetResultIR {
  fitted_font_size: number;
  fitted_line_height: number;
  horiz_scale?: number;
  lines: string[];
  warning?: string | null;
}

export interface BlockIR {
  id: string;
  block_type: string;
  src_bbox: number[];
  layout_bbox: number[];
  src_text: string;
  dst_text?: string | null;
  dst_text_origin?: string | null;
  llm_compressed?: boolean;
  locked: boolean;
  base_locked?: boolean;
  erased?: boolean;
  user_edited?: boolean;
  warnings?: string[];
  style: BlockStyleIR;
  typeset_result?: TypesetResultIR | null;
}

export interface PageIR {
  page_index: number;
  width: number;
  height: number;
  page_bypass_original?: boolean;
  preflight?: { page_type: string; route_channel: string };
  blocks: BlockIR[];
}

export interface IRDocument {
  job_id: string;
  ir_revision: number;
  doc_meta: {
    source_lang: string;
    target_lang?: string | null;
    preset: string;
    page_count: number;
    glossary?: Record<string, string>;
    translation_stats?: Record<string, unknown>;
  };
  pages: PageIR[];
  history?: {
    can_undo: boolean;
    can_redo: boolean;
    undo_label?: string | null;
    redo_label?: string | null;
  };
}

export interface JobHistoryItem {
  job_id: string;
  filename: string;
  page_count: number;
  src_lang: string;
  dst_lang?: string | null;
  langs: string[];
  updated_at: number;
}

export interface ReviewItem {
  pageIndex: number;
  block: BlockIR;
  cats: ("warn" | "shrink" | "compressed")[];
  tags: { text: string; tone: "red" | "amber" | "blue" }[];
  checked: boolean;
}
