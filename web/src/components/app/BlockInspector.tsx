"use client";

import { useEffect, useState } from "react";
import { Eraser, Lock, Pipette, RotateCcw, Sparkles, Unlock, X } from "lucide-react";
import { getConsoleCopy } from "@/lib/consoleCopy";
import type { Locale } from "@/lib/i18n";
import type { BlockIR } from "@/lib/workbenchTypes";
import type { SiteMessages } from "@/messages";

function rgbToHex(rgb?: number[] | null): string {
  if (!rgb || rgb.length < 3) return "#1d1d1f";
  return "#" + rgb.slice(0, 3).map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0")).join("");
}

function hexToRgb(hex: string): number[] {
  const clean = hex.replace("#", "");
  if (clean.length !== 6) return [29, 29, 31];
  return [parseInt(clean.slice(0, 2), 16), parseInt(clean.slice(2, 4), 16), parseInt(clean.slice(4, 6), 16)];
}

interface BlockInspectorProps {
  block: BlockIR | null;
  locale: Locale;
  messages: SiteMessages;
  busy: boolean;
  onClose: () => void;
  onPatchBlock: (blockId: string, patch: Record<string, unknown>) => Promise<void>;
  onRetranslateBlock: (blockId: string, instruction: string) => Promise<void>;
  onSampleBg: (blockId: string) => Promise<void>;
}

export function BlockInspector({
  block,
  locale,
  messages,
  busy,
  onClose,
  onPatchBlock,
  onRetranslateBlock,
  onSampleBg,
}: BlockInspectorProps) {
  const [text, setText] = useState("");
  const [note, setNote] = useState("");

  useEffect(() => {
    setText(block ? (block.dst_text ?? block.src_text ?? "") : "");
    setNote("");
  }, [block?.id, block?.dst_text]);

  if (!block) return null;
  const wb = messages.workbench;
  const copy = getConsoleCopy(locale);
  const fitted = Number((block.typeset_result?.fitted_font_size ?? block.style.font_size).toFixed(1));
  const readOnly = Boolean(block.locked || block.erased);
  const savedText = block.dst_text ?? block.src_text ?? "";
  const isDirty = !readOnly && text !== savedText;
  const showOrigin = Boolean(block.llm_compressed && block.dst_text_origin && block.dst_text_origin !== block.dst_text);

  const patchWithText = (patch: Record<string, unknown>) => {
    const payload =
      isDirty && !("dst_text" in patch) && !("restore_initial" in patch)
        ? { dst_text: text, ...patch }
        : patch;
    return onPatchBlock(block.id, payload);
  };

  return (
    <section className="flex-none border-t border-black/12 bg-white/95 px-5 py-3 shadow-[0_-10px_28px_rgba(0,0,0,0.06)] backdrop-blur-xl">
      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[1.25fr_1.3fr_1fr]">
        {/* Left: Source + Translated Editor */}
        <div className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between text-[11.5px] text-[#6e6e73]">
            <span className="font-bold text-[#0071e3]">
              {block.id} · {fitted}pt · {block.style.align}
            </span>
            <button type="button" onClick={onClose} className="cursor-pointer rounded-full p-0.5 hover:bg-black/5">
              <X className="h-3.5 w-3.5" />
            </button>
          </div>

          {readOnly && (
            <div className="rounded-lg border border-[#0071e3]/20 bg-[#0071e3]/[0.07] px-2.5 py-1 text-[11px] font-medium text-[#0066cc]">
              {block.erased ? wb.inspectorErased : wb.inspectorLocked}
            </div>
          )}

          <div className="max-h-11 overflow-auto rounded-lg border border-black/[0.07] bg-[#f5f5f7] px-2.5 py-1 text-[11.5px] text-[#3a3a3c]">
            {block.src_text}
          </div>

          {!readOnly && (
            <div className="flex flex-col gap-1">
              <textarea
                value={text}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => {
                  if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                    e.preventDefault();
                    onPatchBlock(block.id, { dst_text: text });
                  }
                }}
                rows={2}
                className={`w-full resize-y rounded-lg border bg-white px-2.5 py-1.5 text-[12px] leading-snug text-[#1d1d1f] outline-none focus:border-[#0071e3] ${
                  isDirty ? "border-amber-500 ring-1 ring-amber-400/35" : "border-black/15"
                }`}
              />
              <div className="flex items-center justify-between gap-2">
                {showOrigin ? (
                  <button
                    type="button"
                    onClick={() => onPatchBlock(block.id, { dst_text: block.dst_text_origin })}
                    className="cursor-pointer rounded-full border border-[#0071e3]/25 bg-[#0071e3]/[0.07] px-2.5 py-0.5 text-[11px] font-semibold text-[#0071e3] hover:bg-[#0071e3] hover:text-white"
                  >
                    {wb.restoreOrigin}
                  </button>
                ) : isDirty ? (
                  <span className="text-[11px] font-semibold text-amber-700">{copy.unsavedHint}</span>
                ) : (
                  <span />
                )}
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onPatchBlock(block.id, { dst_text: text })}
                  className="cursor-pointer rounded-full bg-[#0071e3] px-3 py-1 text-[11.5px] font-semibold text-white hover:bg-[#0077ed] disabled:opacity-50"
                >
                  {wb.applyText}
                </button>
              </div>
            </div>
          )}
        </div>

        {/* Middle: Typography & Style Controls */}
        <div className={`flex flex-col gap-2 ${readOnly ? "pointer-events-none opacity-40" : ""}`}>
          <div className="flex flex-wrap items-center gap-1.5">
            <select
              value={block.style.font_family || "sans"}
              onChange={(e) => patchWithText({ style: { font_family: e.target.value } })}
              className="h-7 rounded-lg border border-black/15 bg-white px-2 text-[11.5px]"
            >
              <option value="sans">Sans</option>
              <option value="serif">Serif</option>
              <option value="mono">Mono</option>
            </select>
            <button
              type="button"
              onClick={() => patchWithText({ style: { font_size: Math.max(4, fitted - 0.5) } })}
              className="h-7 cursor-pointer rounded-lg border border-black/12 bg-[#f5f5f7] px-2 text-[11.5px] font-semibold hover:bg-[#e8e8ed]"
            >
              A−
            </button>
            <span className="min-w-[40px] text-center text-[11.5px] font-semibold tabular-nums">{fitted}pt</span>
            <button
              type="button"
              onClick={() => patchWithText({ style: { font_size: Math.min(120, fitted + 0.5) } })}
              className="h-7 cursor-pointer rounded-lg border border-black/12 bg-[#f5f5f7] px-2 text-[11.5px] font-semibold hover:bg-[#e8e8ed]"
            >
              A+
            </button>
            <button
              type="button"
              onClick={() => patchWithText({ style: { is_bold: !block.style.is_bold } })}
              className={`h-7 w-7 cursor-pointer rounded-lg text-[12px] font-bold ${block.style.is_bold ? "bg-[#0071e3] text-white" : "bg-[#f5f5f7]"}`}
            >
              B
            </button>
            <button
              type="button"
              onClick={() => patchWithText({ style: { is_italic: !block.style.is_italic } })}
              className={`h-7 w-7 cursor-pointer rounded-lg text-[12px] italic ${block.style.is_italic ? "bg-[#0071e3] text-white" : "bg-[#f5f5f7]"}`}
            >
              I
            </button>
            <button
              type="button"
              onClick={() => patchWithText({ style: { is_underline: !block.style.is_underline } })}
              className={`h-7 w-7 cursor-pointer rounded-lg text-[12px] underline ${block.style.is_underline ? "bg-[#0071e3] text-white" : "bg-[#f5f5f7]"}`}
            >
              U
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {(["left", "center", "right", "justify"] as const).map((al) => (
              <button
                key={al}
                type="button"
                onClick={() => patchWithText({ style: { align: al } })}
                className={`h-7 cursor-pointer rounded-lg px-2.5 text-[11px] font-medium capitalize ${
                  block.style.align === al ? "bg-[#0071e3] text-white" : "bg-[#f5f5f7] text-[#1d1d1f]"
                }`}
              >
                {al}
              </button>
            ))}
            <input
              type="color"
              value={rgbToHex(block.style.color_rgb)}
              onChange={(e) => patchWithText({ style: { color_rgb: hexToRgb(e.target.value) } })}
              title="Text color"
              className="h-7 w-7 cursor-pointer rounded-md border border-black/15"
            />
            <button
              type="button"
              onClick={async () => {
                if (isDirty) await onPatchBlock(block.id, { dst_text: text });
                await onSampleBg(block.id);
              }}
              className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-lg bg-[#f5f5f7] px-2.5 text-[11px] font-semibold hover:bg-[#e8e8ed]"
            >
              <Pipette className="h-3 w-3" />
              {wb.sampleBg}
            </button>
            {block.style.bg_color_rgb && (
              <button
                type="button"
                onClick={() => patchWithText({ style: { bg_color_rgb: null } })}
                className="inline-flex h-7 cursor-pointer items-center rounded-lg border border-black/10 bg-white px-2 text-[11px] font-medium text-[#6e6e73] hover:text-[#1d1d1f]"
              >
                {copy.clearBg}
              </button>
            )}
          </div>
        </div>

        {/* Right: AI Retranslate & Block Rescue Actions */}
        <div className="flex flex-col gap-2">
          {!readOnly && (
            <div className="flex gap-1.5">
              <input
                type="text"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder={copy.aiNotePlaceholder}
                className="h-7 flex-1 rounded-lg border border-black/15 bg-[#f5f5f7] px-2.5 text-[11.5px] outline-none focus:border-[#0071e3] focus:bg-white"
              />
              <button
                type="button"
                disabled={busy}
                onClick={() => onRetranslateBlock(block.id, note)}
                className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-lg bg-[#1d1d1f] px-2.5 text-[11px] font-semibold text-white hover:bg-black disabled:opacity-50"
              >
                <Sparkles className="h-3 w-3" />
                {wb.retranslateBlock}
              </button>
            </div>
          )}

          <div className="flex flex-wrap items-center gap-1.5">
            <button
              type="button"
              disabled={busy}
              onClick={() => onPatchBlock(block.id, { locked: !block.locked, erased: false })}
              className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-lg bg-[#f5f5f7] px-2.5 text-[11px] font-semibold hover:bg-[#e8e8ed]"
            >
              {block.locked ? <Unlock className="h-3 w-3" /> : <Lock className="h-3 w-3" />}
              {block.locked ? wb.unlockBlock : wb.lockBlock}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => onPatchBlock(block.id, { erased: !block.erased, locked: false })}
              className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-lg bg-[#f5f5f7] px-2.5 text-[11px] font-semibold hover:bg-red-50 hover:text-red-700"
            >
              <Eraser className="h-3 w-3" />
              {wb.eraseBlock}
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => onPatchBlock(block.id, { restore_initial: true })}
              className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-lg bg-[#f5f5f7] px-2.5 text-[11px] font-semibold hover:bg-[#e8e8ed]"
            >
              <RotateCcw className="h-3 w-3" />
              {wb.restoreInitial}
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}
