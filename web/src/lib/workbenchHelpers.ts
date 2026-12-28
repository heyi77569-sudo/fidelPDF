import { STEP_KEYS, type IRDocument, type ReviewItem, type StepItemState, type StepKey } from "./workbenchTypes";
import type { SiteMessages } from "@/messages";

export const WORKBENCH_TARGET_LANGS = [
  ["zh", "Chinese (Simplified)"],
  ["zh-TW", "Chinese (Traditional)"],
  ["en", "English"],
  ["de", "German"],
  ["ja", "Japanese"],
  ["ko", "Korean"],
  ["fr", "French"],
  ["es", "Spanish"],
  ["ru", "Russian"],
  ["ar", "Arabic"],
  ["pt", "Portuguese"],
  ["it", "Italian"],
  ["nl", "Dutch"],
  ["pl", "Polish"],
  ["tr", "Turkish"],
  ["vi", "Vietnamese"],
  ["th", "Thai"],
  ["id", "Indonesian"],
  ["hi", "Hindi"],
] as const;

export function createInitialSteps(fastStart: boolean, reusedBase: boolean): Record<StepKey, StepItemState> {
  const out = {} as Record<StepKey, StepItemState>;
  for (const k of STEP_KEYS) {
    if (reusedBase && ["parse_layout", "ocr_images", "parse_rest", "ocr_rest", "redraw_images"].includes(k)) {
      out[k] = { status: "skipped", meta: "" };
    } else if (!fastStart && (k === "parse_rest" || k === "ocr_rest")) {
      out[k] = { status: "skipped", meta: "" };
    } else {
      out[k] = { status: "pending", meta: "" };
    }
  }
  out[reusedBase ? "pre_analyze" : "parse_layout"] = { status: "active", meta: "" };
  return out;
}

export function mapStagePayloadToStep(payload: Record<string, unknown>): StepKey | null {
  const rawStep = typeof payload.step === "string" ? payload.step : "";
  if ((STEP_KEYS as readonly string[]).includes(rawStep)) return rawStep as StepKey;
  const st = typeof payload.stage === "string" ? payload.stage : "";
  if (st === "prescan_glossary") return "pre_analyze";
  if (st === "translating_pages" || st === "pass6_translate") return "ai_translate";
  if (st === "pass5_clean_base") return "redraw_images";
  if (st === "pass1_to_4_parse" || st === "pass0_gatekeeper") return "parse_layout";
  if (st === "pass7_typeset" || st === "pass8_9_write") return "build_pdf";
  return null;
}

export function collectReviewItems(
  irDoc: IRDocument | null,
  reviewedIds: Set<string>,
  messages: SiteMessages
): ReviewItem[] {
  if (!irDoc?.pages) return [];
  const wb = messages.workbench;
  const items: ReviewItem[] = [];
  for (const p of irDoc.pages) {
    if (p.page_bypass_original) continue;
    for (const b of p.blocks || []) {
      if (b.locked || b.erased) continue;
      const cats: ReviewItem["cats"] = [];
      const tags: ReviewItem["tags"] = [];
      const ws = b.warnings || [];
      const tr = b.typeset_result;
      if (tr?.warning || ws.includes("WARN_OVERFLOW")) {
        cats.push("warn");
        tags.push({ text: wb.tagOverflow, tone: "red" });
      }
      if (ws.includes("WARN_TRANSLATE_FALLBACK")) {
        cats.push("warn");
        tags.push({ text: wb.tagFallback, tone: "red" });
      }
      if (ws.includes("WARN_TERM_MISS")) {
        cats.push("warn");
        tags.push({ text: wb.tagTerm, tone: "amber" });
      }
      const origFs = Number(b.style?.font_size || 0);
      const fitFs = tr ? Number(tr.fitted_font_size || origFs) : origFs;
      if (origFs >= 6 && fitFs > 0 && fitFs / origFs < 0.65) {
        cats.push("shrink");
        tags.push({ text: `${Math.round((fitFs / origFs) * 100)}%`, tone: "amber" });
      }
      if (b.llm_compressed) {
        cats.push("compressed");
        tags.push({ text: wb.tagCompressed, tone: "blue" });
      }
      if (tags.length > 0) {
        items.push({
          pageIndex: p.page_index,
          block: b,
          cats: Array.from(new Set(cats)),
          tags,
          checked: reviewedIds.has(b.id),
        });
      }
    }
  }
  return items;
}
