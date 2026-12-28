"use client";

import { useState } from "react";
import { MoveHorizontal } from "lucide-react";
import type { Locale } from "@/lib/i18n";
import type { ScenarioSample } from "@/content/seo/scenarios";

interface BeforeAfterSliderProps {
  samples: ScenarioSample[];
  locale: Locale;
  beforeLabel: string;
  afterLabel: string;
  dragHint: string;
}

export function BeforeAfterSlider({
  samples,
  locale,
  beforeLabel,
  afterLabel,
  dragHint,
}: BeforeAfterSliderProps) {
  const [activeIdx, setActiveIdx] = useState(0);
  const [splitPct, setSplitPct] = useState(50);

  const cur = samples[activeIdx] || samples[0];
  if (!cur) return null;

  return (
    <div className="rounded-3xl border border-black/[0.08] bg-white p-4 shadow-[0_12px_40px_rgba(0,0,0,0.06)] sm:p-6">
      {samples.length > 1 && (
        <div className="mb-4 flex flex-wrap items-center gap-2">
          {samples.map((s, idx) => (
            <button
              key={s.id}
              type="button"
              onClick={() => {
                setActiveIdx(idx);
                setSplitPct(50);
              }}
              className={`rounded-full px-3.5 py-1.5 text-[12.5px] font-semibold transition ${
                idx === activeIdx
                  ? "bg-[#0071e3] text-white shadow-xs"
                  : "bg-[#f5f5f7] text-[#6e6e73] hover:bg-[#e8e8ed] hover:text-[#1d1d1f]"
              }`}
            >
              {s.label[locale] || s.label.en}
            </button>
          ))}
        </div>
      )}

      <div className="relative mx-auto overflow-hidden rounded-2xl border border-black/[0.08] bg-[#f5f5f7] select-none">
        {/* After (Translated) full layer */}
        <img
          src={cur.dstImg}
          alt={`${cur.label[locale]} - ${afterLabel}`}
          className="block w-full h-auto max-h-[680px] object-contain bg-white"
          draggable={false}
        />

        {/* Before (Original) clipped layer */}
        <div
          className="pointer-events-none absolute inset-0 overflow-hidden"
          style={{ clipPath: `inset(0 ${100 - splitPct}% 0 0)` }}
        >
          <img
            src={cur.srcImg}
            alt={`${cur.label[locale]} - ${beforeLabel}`}
            className="block w-full h-full max-h-[680px] object-contain bg-white"
            draggable={false}
          />
        </div>

        {/* Labels */}
        <span className="pointer-events-none absolute left-3 top-3 rounded-full bg-black/70 px-3 py-1 text-[11px] font-semibold text-white backdrop-blur-sm">
          {beforeLabel}
        </span>
        <span className="pointer-events-none absolute right-3 top-3 rounded-full bg-[#0071e3]/90 px-3 py-1 text-[11px] font-semibold text-white backdrop-blur-sm">
          {afterLabel}
        </span>

        {/* Divider Line & Handle */}
        <div
          className="pointer-events-none absolute bottom-0 top-0 w-0.5 bg-[#0071e3] shadow-[0_0_12px_rgba(0,113,227,0.45)]"
          style={{ left: `${splitPct}%` }}
        >
          <div className="absolute left-1/2 top-1/2 flex h-9 w-9 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border-2 border-white bg-[#0071e3] text-white shadow-lg">
            <MoveHorizontal className="h-4 w-4" />
          </div>
        </div>

        {/* Accessible Range Overlay */}
        <input
          type="range"
          min={2}
          max={98}
          value={splitPct}
          aria-label={dragHint}
          onChange={(e) => setSplitPct(Number(e.target.value))}
          className="absolute inset-0 h-full w-full cursor-ew-resize opacity-0"
        />
      </div>

      <div className="mt-3 flex items-center justify-between text-[12px] text-[#6e6e73]">
        <span>{cur.label[locale] || cur.label.en}</span>
        <span>{dragHint}</span>
      </div>
    </div>
  );
}
