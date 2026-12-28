"use client";

import { Check } from "lucide-react";
import { STEP_KEYS, type StepItemState, type StepKey } from "@/lib/workbenchTypes";
import type { SiteMessages } from "@/messages";

interface StepperListProps {
  steps: Record<StepKey, StepItemState>;
  messages: SiteMessages;
}

export function StepperTimeline({ steps, messages }: StepperListProps) {
  const visible = STEP_KEYS.filter((k) => steps[k]?.status !== "skipped");
  return (
    <div className="flex w-full flex-col py-1 text-left">
      {visible.map((key, idx) => {
        const st = steps[key] || { status: "pending", meta: "" };
        const isLast = idx === visible.length - 1;
        return (
          <div
            key={key}
            className={`relative flex min-h-[34px] items-center gap-3 px-1.5 py-1 text-[13px] transition ${
              st.status === "active"
                ? "font-semibold text-[#0071e3]"
                : st.status === "done"
                  ? "font-medium text-[#1d1d1f]"
                  : "text-[#8e8e93]"
            }`}
          >
            {!isLast && (
              <span
                aria-hidden="true"
                className={`absolute left-[14px] top-[25px] -bottom-[9px] w-[1.5px] ${
                  st.status === "done"
                    ? "bg-[#28cd41]/45"
                    : "border-l-[1.5px] border-dashed border-[#d1d1d6]"
                }`}
              />
            )}

            <span
              className={`relative z-10 flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full border-[1.8px] ${
                st.status === "done"
                  ? "border-[#28cd41] bg-[#28cd41] text-white"
                  : st.status === "active"
                    ? "fp-spin border-[#0071e3]/20 border-r-[#0071e3] border-t-[#0071e3] bg-white"
                    : "border-[#c7c7cc] bg-white"
              }`}
            >
              {st.status === "done" && <Check className="h-3 w-3 stroke-[3]" />}
            </span>

            <span className="min-w-0 flex-1 truncate">{messages.workbench.steps[key] || key}</span>

            {st.meta && (st.status === "active" || st.status === "done") && (
              <span
                className={`rounded-full px-2 py-0.5 text-[11px] font-semibold tabular-nums ${
                  st.status === "done" ? "bg-[#28cd41]/12 text-[#166534]" : "bg-[#0071e3]/10 text-[#0071e3]"
                }`}
              >
                {st.meta}
              </span>
            )}
          </div>
        );
      })}
    </div>
  );
}

interface OverlayProps {
  visible: boolean;
  fastStart: boolean;
  steps: Record<StepKey, StepItemState>;
  messages: SiteMessages;
}

export function PipelineOverlayCard({ visible, fastStart, steps, messages }: OverlayProps) {
  if (!visible) return null;
  return (
    <div className="absolute inset-0 z-30 flex items-center justify-center bg-[#f5f5f7]/80 p-5 backdrop-blur-md">
      <div className="w-full max-w-[350px] rounded-3xl border border-black/[0.08] bg-white/95 p-6 shadow-[0_20px_54px_rgba(0,0,0,0.10)]">
        <div className="text-[16px] font-bold tracking-tight text-[#1d1d1f]">
          {messages.workbench.overlayTitle}
        </div>
        <div className="mt-1 mb-4 text-[12.5px] text-[#6e6e73]">
          {fastStart ? messages.workbench.overlaySubFast : messages.workbench.overlaySubStd}
        </div>
        <StepperTimeline steps={steps} messages={messages} />
      </div>
    </div>
  );
}
