"use client";

import Link from "next/link";
import { useState } from "react";
import { Maximize2, MoveHorizontal } from "lucide-react";
import { ComparisonModal, type CompareCaseItem } from "@/components/marketing/ComparisonModal";
import { getConsoleCopy } from "@/lib/consoleCopy";
import type { Locale } from "@/lib/i18n";
import { getMarketingCroCopy } from "@/lib/marketingCopy";

export interface HeroStageTab {
  id: string;
  label: string;
  item: CompareCaseItem;
  variants?: { label: string; item: CompareCaseItem }[];
}

interface MacHeroStageProps {
  locale?: Locale;
  item: CompareCaseItem;
  tabs?: HeroStageTab[];
  allItems: CompareCaseItem[];
  beforeLabel: string;
  afterLabel: string;
  stageBtnLabel?: string;
}

export function MacHeroStage({
  locale = "en",
  item,
  tabs,
  allItems,
  beforeLabel,
  afterLabel,
}: MacHeroStageProps) {
  const isLandscapeItem = (c: CompareCaseItem) =>
    /(?:nanlite_p1|coral_zh|apc_zh|shandong_en)/.test(c.srcImg || c.id);

  const [activeTabId, setActiveTabId] = useState(tabs?.[0]?.id || item.id);
  const [variantIdx, setVariantIdx] = useState(0);
  const [viewMode, setViewMode] = useState<"split" | "curtain">(() =>
    isLandscapeItem(tabs?.[0]?.item || item) ? "curtain" : "split"
  );
  const [splitPct, setSplitPct] = useState(50);
  const [modalIdx, setModalIdx] = useState<number | null>(null);
  const c = getConsoleCopy(locale);
  const cro = getMarketingCroCopy(locale);

  const activeTab = tabs?.find((t) => t.id === activeTabId);
  const variants = activeTab?.variants && activeTab.variants.length > 1 ? activeTab.variants : null;
  const activeItem = variants ? variants[Math.min(variantIdx, variants.length - 1)].item : activeTab?.item || item;
  const openModalForActive = () => {
    const found = allItems.findIndex((x) => x.id === activeItem.id || x.dstImg === activeItem.dstImg);
    setModalIdx(found >= 0 ? found : 0);
  };

  return (
    <>
      {tabs && tabs.length > 1 && (
        <div className="mb-5 flex flex-wrap items-center justify-center gap-2" role="tablist">
          {tabs.map((tab) => {
            const active = tab.id === activeTabId;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => {
                  setActiveTabId(tab.id);
                  setVariantIdx(0);
                  const firstItem = tab.variants?.[0]?.item || tab.item;
                  setViewMode(isLandscapeItem(firstItem) ? "curtain" : "split");
                  setSplitPct(50);
                }}
                className={`cursor-pointer rounded-full px-4 py-1.5 text-[13.5px] font-semibold transition ${
                  active
                    ? "bg-[#1d1d1f] text-white shadow-sm"
                    : "border border-black/10 bg-white text-[#6e6e73] hover:border-black/25 hover:text-[#1d1d1f]"
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      )}

      <div className="relative mx-auto max-w-[1080px] overflow-hidden rounded-[24px] border border-black/[0.08] bg-white text-left shadow-[0_24px_64px_rgba(0,0,0,0.08)]">
        {/* Top Stage Header */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-black/[0.08] bg-[#fafafa] px-4 py-2.5 text-[12.5px]">
          <div className="flex min-w-0 items-center gap-2 text-[#6e6e73]">
            <i className="h-[7px] w-[7px] shrink-0 rounded-full bg-[#0071e3]" />
            {activeItem.href ? (
              <Link
                href={activeItem.href}
                className="truncate font-semibold text-[#1d1d1f] transition hover:text-[#0071e3] hover:underline"
              >
                {activeItem.title}
              </Link>
            ) : (
              <span className="truncate font-semibold text-[#1d1d1f]">{activeItem.title}</span>
            )}
            {activeItem.langPair && (
              <span className="rounded-full bg-[#e8e8ed] px-2 py-0.5 text-[11px] font-semibold text-[#1d1d1f]">
                {activeItem.langPair}
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {variants && (
              <div className="inline-flex rounded-full bg-[#e8e8ed] p-0.5 text-[11.5px]">
                {variants.map((v, idx) => (
                  <button
                    key={v.label}
                    type="button"
                    onClick={() => {
                      setVariantIdx(idx);
                      setViewMode(isLandscapeItem(v.item) ? "curtain" : "split");
                      setSplitPct(50);
                    }}
                    className={`cursor-pointer rounded-full px-2.5 py-0.5 font-semibold transition ${
                      idx === variantIdx ? "bg-white text-[#0071e3] shadow-xs" : "text-[#6e6e73]"
                    }`}
                  >
                    {v.label}
                  </button>
                ))}
              </div>
            )}
            <div className="inline-flex rounded-full bg-[#e8e8ed] p-0.5 text-[11.5px]">
              {(["split", "curtain"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setViewMode(m)}
                  className={`cursor-pointer rounded-full px-2.5 py-0.5 font-semibold transition ${
                    viewMode === m ? "bg-white text-[#1d1d1f] shadow-xs" : "text-[#6e6e73]"
                  }`}
                >
                  {m === "split" ? c.splitView : c.sliderView}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={openModalForActive}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-black/12 bg-white px-3 py-1 text-[12px] font-semibold text-[#1d1d1f] transition hover:border-[#0071e3] hover:text-[#0071e3]"
            >
              <Maximize2 className="h-3.5 w-3.5" />
              {cro.fullscreenBtn}
            </button>
          </div>
        </div>

        {/* Full-Page Zero-Crop Viewer */}
        {viewMode === "split" ? (
          <div
            onClick={openModalForActive}
            className="grid cursor-pointer grid-cols-1 gap-4 bg-[#eceef2] p-4 sm:p-6 md:grid-cols-2"
          >
            <div className="flex flex-col items-center">
              <div className="mb-2 flex w-full items-center justify-between px-1 text-[11.5px] font-semibold text-[#6e6e73]">
                <span className="inline-flex items-center gap-1.5">
                  <i className="h-2 w-2 rounded-full bg-[#86868b]" /> {beforeLabel}
                </span>
              </div>
              <img
                src={activeItem.srcImg}
                alt={`${activeItem.title} ${beforeLabel}`}
                draggable={false}
                className="max-h-[600px] w-auto max-w-full rounded-xl border border-black/[0.08] bg-white object-contain shadow-[0_10px_28px_rgba(0,0,0,0.09)]"
              />
            </div>
            <div className="flex flex-col items-center">
              <div className="mb-2 flex w-full items-center justify-between px-1 text-[11.5px] font-semibold text-[#0071e3]">
                <span className="inline-flex items-center gap-1.5">
                  <i className="h-2 w-2 rounded-full bg-[#0fb978]" /> {afterLabel}
                </span>
              </div>
              <img
                src={activeItem.dstImg}
                alt={`${activeItem.title} ${afterLabel}`}
                draggable={false}
                className="max-h-[600px] w-auto max-w-full rounded-xl border border-[#0071e3]/25 bg-white object-contain shadow-[0_10px_28px_rgba(0,113,227,0.12)]"
              />
            </div>
          </div>
        ) : (
          <div className="flex flex-col items-center bg-[#eceef2] p-4 sm:p-6">
            <div className="relative inline-block overflow-hidden rounded-xl border border-black/[0.08] bg-white shadow-[0_12px_36px_rgba(0,0,0,0.10)] select-none">
              <img
                src={activeItem.dstImg}
                alt={`${activeItem.title} ${afterLabel}`}
                draggable={false}
                className="block max-h-[600px] w-auto max-w-full"
              />
              <div
                className="pointer-events-none absolute inset-0 overflow-hidden"
                style={{ clipPath: `inset(0 ${100 - splitPct}% 0 0)` }}
              >
                <img
                  src={activeItem.srcImg}
                  alt={`${activeItem.title} ${beforeLabel}`}
                  draggable={false}
                  className="block h-full w-full"
                />
              </div>

              <span className="pointer-events-none absolute left-3 top-3 rounded-full border border-black/10 bg-white/92 px-3 py-1 text-[11.5px] font-semibold text-[#1d1d1f] shadow-xs backdrop-blur-md">
                {beforeLabel}
              </span>
              <span className="pointer-events-none absolute right-3 top-3 rounded-full border border-[#0071e3]/20 bg-white/92 px-3 py-1 text-[11.5px] font-semibold text-[#0071e3] shadow-xs backdrop-blur-md">
                {afterLabel}
              </span>

              <div
                className="pointer-events-none absolute inset-y-0 w-0.5 bg-[#0071e3] shadow-[0_0_12px_rgba(0,113,227,0.45)]"
                style={{ left: `${splitPct}%` }}
              >
                <div className="absolute left-1/2 top-1/2 flex h-10 w-10 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border-2 border-white bg-[#0071e3] text-white shadow-lg">
                  <MoveHorizontal className="h-4 w-4" />
                </div>
              </div>

              <input
                type="range"
                min={5}
                max={95}
                value={splitPct}
                aria-label={cro.inlineHint}
                onChange={(e) => setSplitPct(Number(e.target.value))}
                className="absolute inset-0 z-10 h-full w-full cursor-ew-resize opacity-0"
              />
            </div>
            <span className="mt-3 text-[12px] font-medium text-[#6e6e73]">{cro.inlineHint}</span>
          </div>
        )}
      </div>

      <ComparisonModal
        items={allItems}
        index={modalIdx}
        beforeLabel={beforeLabel}
        afterLabel={afterLabel}
        splitLabel={c.splitView}
        sliderLabel={c.sliderView}
        onChangeIndex={setModalIdx}
        onClose={() => setModalIdx(null)}
      />
    </>
  );
}

export interface GalleryCategoryTab {
  id: string;
  label: string;
}

interface MacSplitGalleryProps {
  locale?: Locale;
  items: CompareCaseItem[];
  categories?: GalleryCategoryTab[];
  beforeLabel: string;
  afterLabel: string;
  viewPageLabel?: string;
}

export function MacSplitGallery({
  locale = "en",
  items,
  categories,
  beforeLabel,
  afterLabel,
  viewPageLabel,
}: MacSplitGalleryProps) {
  const [activeCategory, setActiveCategory] = useState("all");
  const [modalIdx, setModalIdx] = useState<number | null>(null);
  const c = getConsoleCopy(locale);

  const visibleItems =
    activeCategory === "all" ? items : items.filter((item) => item.category === activeCategory);

  return (
    <>
      {categories && categories.length > 1 && (
        <div className="mb-9 flex flex-wrap items-center justify-center gap-2" role="tablist">
          {categories.map((cat) => {
            const count =
              cat.id === "all" ? items.length : items.filter((it) => it.category === cat.id).length;
            if (cat.id !== "all" && count === 0) return null;
            const active = activeCategory === cat.id;
            return (
              <button
                key={cat.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setActiveCategory(cat.id)}
                className={`cursor-pointer rounded-full px-4 py-1.5 text-[13.5px] font-semibold transition ${
                  active
                    ? "bg-[#1d1d1f] text-white shadow-xs"
                    : "border border-black/12 bg-white text-[#1d1d1f] hover:border-black/35"
                }`}
              >
                {cat.label}
                <span className={`ml-1.5 text-[11.5px] ${active ? "text-white/70" : "text-[#86868b]"}`}>
                  {count}
                </span>
              </button>
            );
          })}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        {visibleItems.map((card) => {
          const globalIdx = items.findIndex((x) => x.id === card.id);
          return (
            <article
              key={card.id}
              onClick={() => setModalIdx(globalIdx >= 0 ? globalIdx : 0)}
              className="group flex cursor-pointer flex-col overflow-hidden rounded-[20px] border border-black/[0.08] bg-white shadow-[0_4px_24px_rgba(0,0,0,0.04),0_1px_2px_rgba(0,0,0,0.04)] transition duration-200 hover:-translate-y-1 hover:border-[#0071e3]/35 hover:shadow-[0_16px_40px_rgba(0,0,0,0.09)]"
            >
              <div className="relative grid aspect-[16/10] grid-cols-2 gap-2.5 overflow-hidden border-b border-black/[0.08] bg-[#eceef2] p-3">
                <div className="overflow-hidden rounded-lg border border-black/[0.08] bg-white shadow-[0_4px_12px_rgba(0,0,0,0.07)]">
                  <img
                    src={card.srcImg}
                    alt={`${card.title} ${beforeLabel}`}
                    loading="lazy"
                    className="block h-full w-full object-cover object-top"
                  />
                </div>
                <div className="overflow-hidden rounded-lg border border-[#0071e3]/20 bg-white shadow-[0_4px_12px_rgba(0,113,227,0.09)]">
                  <img
                    src={card.dstImg}
                    alt={`${card.title} ${afterLabel}`}
                    loading="lazy"
                    className="block h-full w-full object-cover object-top"
                  />
                </div>
                <span className="absolute bottom-4 left-4 rounded-md border border-black/[0.08] bg-white/94 px-2 py-0.5 text-[10.5px] font-semibold text-[#1d1d1f] shadow-xs backdrop-blur-md">
                  {beforeLabel}
                </span>
                <span className="absolute bottom-4 right-4 inline-flex items-center gap-1 rounded-md border border-[#0071e3]/20 bg-white/94 px-2 py-0.5 text-[10.5px] font-semibold text-[#0071e3] shadow-xs backdrop-blur-md">
                  <i className="h-1.5 w-1.5 rounded-full bg-[#0fb978]" />
                  {afterLabel}
                </span>
              </div>

              <div className="flex flex-1 flex-col gap-2 p-5">
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px]">
                  <span className="rounded-full bg-[#f5f5f7] px-2.5 py-0.5 font-semibold text-[#1d1d1f]">
                    {card.badge}
                  </span>
                  {card.langPair && (
                    <span className="font-semibold text-[#6e6e73]">{card.langPair}</span>
                  )}
                </div>
                <h3 className="text-[16.5px] font-semibold tracking-[-0.015em] text-[#1d1d1f]">{card.title}</h3>
                {card.subtitle && (
                  <p className="flex-1 text-[13.5px] leading-relaxed text-[#6e6e73] line-clamp-3">{card.subtitle}</p>
                )}
                {card.href && viewPageLabel && (
                  <div className="pt-1">
                    <Link
                      href={card.href}
                      onClick={(e) => e.stopPropagation()}
                      className="text-[13px] font-medium text-[#0071e3] hover:underline"
                    >
                      {viewPageLabel}
                    </Link>
                  </div>
                )}
              </div>
            </article>
          );
        })}
      </div>

      <ComparisonModal
        items={items}
        index={modalIdx}
        beforeLabel={beforeLabel}
        afterLabel={afterLabel}
        splitLabel={c.splitView}
        sliderLabel={c.sliderView}
        onChangeIndex={setModalIdx}
        onClose={() => setModalIdx(null)}
      />
    </>
  );
}
