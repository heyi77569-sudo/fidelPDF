"use client";

import { useState } from "react";
import { Check, ChevronLeft, ChevronRight, ListFilter, X } from "lucide-react";
import type { BlockIR, ReviewItem } from "@/lib/workbenchTypes";
import type { SiteMessages } from "@/messages";

interface ReviewGuideBarProps {
  items: ReviewItem[];
  cursor: number;
  visible: boolean;
  messages: SiteMessages;
  onJump: (delta: number) => void;
  onMarkCurrent: () => void;
  onOpenDrawer: () => void;
  onDismiss: () => void;
}

export function ReviewGuideBar({
  items,
  cursor,
  visible,
  messages,
  onJump,
  onMarkCurrent,
  onOpenDrawer,
  onDismiss,
}: ReviewGuideBarProps) {
  const pending = items.filter((it) => !it.checked);
  if (!visible || pending.length === 0) return null;
  const idx = cursor % pending.length;
  const cur = pending[idx];
  const wb = messages.workbench;

  return (
    <div className="flex flex-none items-center gap-2 border-b border-amber-500/25 bg-gradient-to-r from-amber-50/95 to-sky-50/95 px-3.5 py-1.5 text-[12px]">
      <span className="inline-flex shrink-0 items-center gap-1.5 font-semibold text-amber-800">
        <span className="h-2 w-2 rounded-full bg-amber-500" />
        {pending.length} {wb.reviewLeft}
      </span>
      <span className="min-w-0 flex-1 truncate text-[11.5px] text-[#6e6e73]">
        P{cur.pageIndex + 1} · {cur.tags.map((t) => t.text).join(" · ")}
      </span>
      <div className="flex shrink-0 items-center gap-1">
        <button
          type="button"
          onClick={() => onJump(-1)}
          className="flex h-6 w-6 cursor-pointer items-center justify-center rounded-full border border-black/10 bg-white hover:border-[#0071e3] hover:text-[#0071e3]"
        >
          <ChevronLeft className="h-3.5 w-3.5" />
        </button>
        <span className="min-w-[36px] text-center text-[11px] font-semibold tabular-nums text-[#6e6e73]">
          {idx + 1} / {pending.length}
        </span>
        <button
          type="button"
          onClick={() => onJump(1)}
          className="flex h-6 w-6 cursor-pointer items-center justify-center rounded-full border border-black/10 bg-white hover:border-[#0071e3] hover:text-[#0071e3]"
        >
          <ChevronRight className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          onClick={onMarkCurrent}
          className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-full border border-emerald-500/35 bg-emerald-500/12 px-2.5 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-600 hover:text-white"
        >
          <Check className="h-3 w-3" />
          {wb.reviewMark}
        </button>
        <button
          type="button"
          onClick={onOpenDrawer}
          className="inline-flex h-6 cursor-pointer items-center gap-1 rounded-full border border-black/10 bg-white px-2.5 text-[11px] font-semibold hover:border-[#0071e3] hover:text-[#0071e3]"
        >
          <ListFilter className="h-3 w-3" />
          {wb.reviewList}
        </button>
        <button
          type="button"
          onClick={onDismiss}
          className="flex h-6 w-6 cursor-pointer items-center justify-center rounded-full text-[#86868b] hover:bg-black/5"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  );
}

interface ReviewDrawerProps {
  open: boolean;
  items: ReviewItem[];
  messages: SiteMessages;
  onClose: () => void;
  onSelectBlock: (block: BlockIR, pageIndex: number) => void;
  onToggleChecked: (blockId: string) => void;
  onRetranslatePage: (pageIndex: number) => void;
}

export function ReviewDrawer({
  open,
  items,
  messages,
  onClose,
  onSelectBlock,
  onToggleChecked,
  onRetranslatePage,
}: ReviewDrawerProps) {
  const [filter, setFilter] = useState<"all" | "warn" | "shrink" | "compressed">("all");
  if (!open) return null;
  const wb = messages.workbench;

  const shown = filter === "all" ? items : items.filter((it) => it.cats.includes(filter));
  const counts = {
    all: items.length,
    warn: items.filter((x) => x.cats.includes("warn")).length,
    shrink: items.filter((x) => x.cats.includes("shrink")).length,
    compressed: items.filter((x) => x.cats.includes("compressed")).length,
  };

  return (
    <div className="fixed inset-y-0 right-0 z-50 flex w-[min(410px,92vw)] flex-col gap-3 border-l border-black/10 bg-white/95 p-5 shadow-2xl backdrop-blur-xl">
      <div className="flex items-center justify-between">
        <h3 className="text-[15px] font-bold text-[#1d1d1f]">{wb.reviewList}</h3>
        <button type="button" onClick={onClose} className="cursor-pointer rounded-full p-1 text-[#6e6e73] hover:bg-black/5">
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex flex-wrap gap-1.5">
        {(
          [
            ["all", wb.filterAll],
            ["warn", wb.filterWarn],
            ["shrink", wb.filterShrink],
            ["compressed", wb.filterComp],
          ] as const
        ).map(([k, label]) => (
          <button
            key={k}
            type="button"
            onClick={() => setFilter(k)}
            className={`cursor-pointer rounded-full px-2.5 py-1 text-[11px] font-semibold transition ${
              filter === k ? "bg-[#0071e3] text-white" : "bg-[#f5f5f7] text-[#6e6e73] hover:text-[#1d1d1f]"
            }`}
          >
            {label} ({counts[k]})
          </button>
        ))}
      </div>

      <div className="flex-1 space-y-2 overflow-y-auto pr-1">
        {shown.length === 0 && (
          <div className="rounded-xl bg-[#f5f5f7] p-4 text-[12.5px] text-[#6e6e73]">{wb.reviewEmpty}</div>
        )}
        {shown.map((it) => (
          <div
            key={it.block.id}
            onClick={() => onSelectBlock(it.block, it.pageIndex)}
            className={`cursor-pointer rounded-xl border border-black/[0.07] p-3 transition hover:border-[#0071e3]/40 ${
              it.checked ? "bg-emerald-50/40 opacity-60" : "bg-[#f5f5f7]"
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1">
                <span className="text-[11px] font-bold text-[#6e6e73]">P{it.pageIndex + 1}</span>
                {it.tags.map((tg, i) => (
                  <span
                    key={i}
                    className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                      tg.tone === "red"
                        ? "bg-red-500/12 text-red-700"
                        : tg.tone === "blue"
                          ? "bg-[#0071e3]/12 text-[#0071e3]"
                          : "bg-amber-500/15 text-amber-800"
                    }`}
                  >
                    {tg.text}
                  </span>
                ))}
              </div>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onRetranslatePage(it.pageIndex);
                  }}
                  className="cursor-pointer rounded-full bg-white px-2 py-0.5 text-[10px] font-semibold text-[#6e6e73] hover:text-[#0071e3]"
                >
                  {wb.retranslatePage}
                </button>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onToggleChecked(it.block.id);
                  }}
                  className="cursor-pointer rounded-full border border-emerald-500/30 bg-white px-2 py-0.5 text-[10.5px] font-semibold text-emerald-700 hover:bg-emerald-600 hover:text-white"
                >
                  {it.checked ? "✓" : wb.reviewMark}
                </button>
              </div>
            </div>
            <div className="mt-1.5 truncate text-[12px] text-[#6e6e73]">
              {(it.block.dst_text || it.block.src_text || it.block.id).replace(/\s+/g, " ")}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
