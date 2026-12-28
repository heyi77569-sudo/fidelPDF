"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, MoveHorizontal, X } from "lucide-react";

export interface CompareCaseItem {
  id: string;
  title: string;
  badge: string;
  subtitle?: string;
  category?: string;
  langPair?: string;
  srcImg: string;
  dstImg: string;
  href?: string;
}

interface ComparisonModalProps {
  items: CompareCaseItem[];
  index: number | null;
  beforeLabel: string;
  afterLabel: string;
  splitLabel?: string;
  sliderLabel?: string;
  onChangeIndex: (nextIdx: number) => void;
  onClose: () => void;
}

export function ComparisonModal({
  items,
  index,
  beforeLabel,
  afterLabel,
  splitLabel = "Split",
  sliderLabel = "Slider",
  onChangeIndex,
  onClose,
}: ComparisonModalProps) {
  const [mode, setMode] = useState<"split" | "curtain">("split");
  const [zoom, setZoom] = useState<"100%" | "150%" | "200%">("100%");
  const [curtainPct, setCurtainPct] = useState(50);
  const srcScrollRef = useRef<HTMLDivElement>(null);
  const dstScrollRef = useRef<HTMLDivElement>(null);
  const syncingRef = useRef(false);

  const open = index !== null && items.length > 0;
  const cur = open ? items[(index + items.length) % items.length] : null;

  useEffect(() => {
    if (!open || index === null) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowLeft") onChangeIndex((index - 1 + items.length) % items.length);
      else if (e.key === "ArrowRight") onChangeIndex((index + 1) % items.length);
    };
    window.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", onKey);
    };
  }, [index, items.length, onChangeIndex, onClose, open]);

  if (!open || !cur || index === null) return null;

  const syncScroll = (from: "src" | "dst") => {
    if (syncingRef.current) return;
    const a = from === "src" ? srcScrollRef.current : dstScrollRef.current;
    const b = from === "src" ? dstScrollRef.current : srcScrollRef.current;
    if (!a || !b) return;
    syncingRef.current = true;
    const ry = a.scrollHeight > a.clientHeight ? a.scrollTop / (a.scrollHeight - a.clientHeight) : 0;
    const rx = a.scrollWidth > a.clientWidth ? a.scrollLeft / (a.scrollWidth - a.clientWidth) : 0;
    b.scrollTop = ry * Math.max(0, b.scrollHeight - b.clientHeight);
    b.scrollLeft = rx * Math.max(0, b.scrollWidth - b.clientWidth);
    requestAnimationFrame(() => {
      syncingRef.current = false;
    });
  };

  return (
    <div
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#1d1d1f]/55 p-3 backdrop-blur-md sm:p-5"
    >
      <div className="flex h-[min(92vh,940px)] w-[min(1420px,100%)] flex-col overflow-hidden rounded-[20px] bg-white shadow-[0_32px_80px_rgba(0,0,0,0.28)]">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-black/[0.08] bg-[#fafafa] px-5 py-3">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className="rounded-full bg-[#f5f5f7] px-2.5 py-0.5 text-[11.5px] font-semibold text-[#1d1d1f]">
              {cur.badge}
            </span>
            <h3 className="truncate text-[15px] font-semibold text-[#1d1d1f]">{cur.title}</h3>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-full bg-[#e8e8ed] p-0.5 text-[12px]">
              {(["split", "curtain"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setMode(m)}
                  className={`cursor-pointer rounded-full px-3 py-1 font-medium transition ${
                    mode === m ? "bg-white text-[#1d1d1f] shadow-xs" : "text-[#6e6e73]"
                  }`}
                >
                  {m === "split" ? splitLabel : sliderLabel}
                </button>
              ))}
            </div>

            {mode === "split" && (
              <div className="inline-flex rounded-full bg-[#e8e8ed] p-0.5 text-[12px]">
                {(["100%", "150%", "200%"] as const).map((z) => (
                  <button
                    key={z}
                    type="button"
                    onClick={() => setZoom(z)}
                    className={`cursor-pointer rounded-full px-2.5 py-1 font-medium transition ${
                      zoom === z ? "bg-white text-[#1d1d1f] shadow-xs" : "text-[#6e6e73]"
                    }`}
                  >
                    {z}
                  </button>
                ))}
              </div>
            )}

            <button
              type="button"
              onClick={() => onChangeIndex((index - 1 + items.length) % items.length)}
              className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-full border border-black/14 bg-white hover:bg-[#f5f5f7]"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={() => onChangeIndex((index + 1) % items.length)}
              className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-full border border-black/14 bg-white hover:bg-[#f5f5f7]"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
            <button
              type="button"
              onClick={onClose}
              className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-full border border-black/14 bg-white hover:bg-[#f5f5f7]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="relative min-h-0 flex-1 overflow-hidden bg-[#ebebf0]">
          {mode === "split" ? (
            <div className="grid h-full grid-cols-1 md:grid-cols-2">
              <div className="flex min-h-0 flex-col border-b border-black/12 md:border-b-0 md:border-r">
                <div className="border-b border-black/[0.08] bg-[#f5f5f7] px-4 py-2 text-[12px] font-semibold text-[#6e6e73]">
                  {beforeLabel}
                </div>
                <div ref={srcScrollRef} onScroll={() => syncScroll("src")} className="flex-1 overflow-auto p-5 text-center">
                  <img src={cur.srcImg} alt={beforeLabel} style={{ width: zoom }} className="inline-block max-w-none rounded-lg bg-white shadow-md" />
                </div>
              </div>
              <div className="flex min-h-0 flex-col">
                <div className="border-b border-black/[0.08] bg-[#f5f5f7] px-4 py-2 text-[12px] font-semibold text-[#0071e3]">
                  {afterLabel}
                </div>
                <div ref={dstScrollRef} onScroll={() => syncScroll("dst")} className="flex-1 overflow-auto p-5 text-center">
                  <img src={cur.dstImg} alt={afterLabel} style={{ width: zoom }} className="inline-block max-w-none rounded-lg bg-white shadow-md" />
                </div>
              </div>
            </div>
          ) : (
            <div className="h-full overflow-auto p-6 text-center">
              <div className="relative inline-block w-[min(920px,100%)] overflow-hidden rounded-xl bg-white shadow-xl select-none">
                <img src={cur.dstImg} alt={afterLabel} className="block w-full" draggable={false} />
                <div className="pointer-events-none absolute inset-0 overflow-hidden" style={{ clipPath: `inset(0 ${100 - curtainPct}% 0 0)` }}>
                  <img src={cur.srcImg} alt={beforeLabel} className="block w-full" draggable={false} />
                </div>
                <div className="pointer-events-none absolute inset-y-0 w-0.5 bg-[#0071e3]" style={{ left: `${curtainPct}%` }}>
                  <div className="absolute left-1/2 top-1/2 flex h-9 w-9 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full bg-[#0071e3] text-white shadow-lg">
                    <MoveHorizontal className="h-4 w-4" />
                  </div>
                </div>
                <input
                  type="range"
                  min={0}
                  max={100}
                  value={curtainPct}
                  onChange={(e) => setCurtainPct(Number(e.target.value))}
                  className="absolute inset-0 h-full w-full cursor-ew-resize opacity-0"
                />
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between border-t border-black/[0.08] bg-[#fafafa] px-5 py-2.5 text-[12.5px] text-[#6e6e73]">
          <span className="truncate">{cur.subtitle || cur.title}</span>
          <span className="shrink-0 font-semibold tabular-nums">{index + 1} / {items.length}</span>
        </div>
      </div>
    </div>
  );
}
