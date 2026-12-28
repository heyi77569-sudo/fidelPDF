"use client";

import Link from "next/link";
import { useState } from "react";
import { ComparisonModal, type CompareCaseItem } from "@/components/marketing/ComparisonModal";
import { getConsoleCopy } from "@/lib/consoleCopy";
import type { Locale } from "@/lib/i18n";

interface MacHeroStageProps {
  locale?: Locale;
  item: CompareCaseItem;
  allItems: CompareCaseItem[];
  beforeLabel: string;
  afterLabel: string;
  stageBtnLabel: string;
}

export function MacHeroStage({
  locale = "en",
  item,
  allItems,
  beforeLabel,
  afterLabel,
  stageBtnLabel,
}: MacHeroStageProps) {
  const [modalIdx, setModalIdx] = useState<number | null>(null);
  const c = getConsoleCopy(locale);

  return (
    <>
      <div
        role="button"
        tabIndex={0}
        onClick={() => setModalIdx(0)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            setModalIdx(0);
          }
        }}
        className="group relative mx-auto max-w-[1080px] cursor-pointer overflow-hidden rounded-[24px] border border-black/[0.08] bg-white text-left shadow-[0_24px_64px_rgba(0,0,0,0.08)]"
      >
        <div className="grid grid-cols-2 border-b border-black/[0.08] bg-[#fafafa] text-[12.5px] font-medium text-[#6e6e73]">
          <span className="flex items-center gap-2 border-r border-black/[0.08] px-4 py-2.5">
            <i className="h-[7px] w-[7px] rounded-full bg-[#86868b]" />
            <span className="truncate">{beforeLabel} · {item.title}</span>
          </span>
          <span className="flex items-center gap-2 px-4 py-2.5">
            <i className="h-[7px] w-[7px] rounded-full bg-[#0071e3]" />
            <span className="truncate">{afterLabel}</span>
          </span>
        </div>

        <div className="relative grid max-h-[460px] grid-cols-2 overflow-hidden bg-white">
          <div className="border-r border-black/[0.14]">
            <img src={item.srcImg} alt={`${item.title} ${beforeLabel}`} className="block h-auto w-full" />
          </div>
          <div>
            <img src={item.dstImg} alt={`${item.title} ${afterLabel}`} className="block h-auto w-full" />
          </div>
          <div className="absolute inset-x-0 bottom-0 flex h-[148px] items-end justify-center bg-gradient-to-b from-white/0 via-white/90 to-white pb-6">
            <span className="rounded-full bg-[#1d1d1f]/90 px-5 py-2.5 text-[13.5px] font-medium text-white shadow-[0_8px_24px_rgba(0,0,0,0.18)] transition group-hover:-translate-y-0.5 group-hover:bg-[#0071e3]">
              {stageBtnLabel}
            </span>
          </div>
        </div>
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

interface MacSplitGalleryProps {
  locale?: Locale;
  items: CompareCaseItem[];
  beforeLabel: string;
  afterLabel: string;
  viewPageLabel?: string;
}

export function MacSplitGallery({
  locale = "en",
  items,
  beforeLabel,
  afterLabel,
  viewPageLabel,
}: MacSplitGalleryProps) {
  const [modalIdx, setModalIdx] = useState<number | null>(null);
  const c = getConsoleCopy(locale);

  return (
    <>
      <div className="grid grid-cols-1 gap-[22px] sm:grid-cols-2 lg:grid-cols-3">
        {items.map((c, idx) => (
          <article
            key={c.id}
            onClick={() => setModalIdx(idx)}
            className="group flex cursor-pointer flex-col overflow-hidden rounded-[18px] border border-black/[0.08] bg-white shadow-[0_4px_24px_rgba(0,0,0,0.04),0_1px_2px_rgba(0,0,0,0.04)] transition duration-200 hover:-translate-y-1 hover:border-[#0071e3]/35 hover:shadow-[0_16px_40px_rgba(0,0,0,0.09)]"
          >
            <div className="relative grid aspect-[16/10] grid-cols-2 overflow-hidden border-b border-black/[0.08] bg-white">
              <div className="overflow-hidden border-r border-black/[0.14]">
                <img src={c.srcImg} alt={`${c.title} ${beforeLabel}`} loading="lazy" className="block h-full w-full object-cover object-top" />
              </div>
              <div className="overflow-hidden">
                <img src={c.dstImg} alt={`${c.title} ${afterLabel}`} loading="lazy" className="block h-full w-full object-cover object-top" />
              </div>
              <span className="absolute left-2 top-2 rounded-md border border-black/[0.08] bg-white/88 px-2 py-0.5 text-[10.5px] font-semibold text-[#1d1d1f] backdrop-blur-md">
                {beforeLabel}
              </span>
              <span className="absolute right-2 top-2 rounded-md border border-black/[0.08] bg-white/88 px-2 py-0.5 text-[10.5px] font-semibold text-[#0071e3] backdrop-blur-md">
                {afterLabel}
              </span>
            </div>

            <div className="flex flex-1 flex-col gap-2 p-5">
              <div className="flex items-center justify-between gap-2 text-[11.5px]">
                <span className="rounded-full bg-[#f5f5f7] px-2.5 py-0.5 font-semibold text-[#1d1d1f]">
                  {c.badge}
                </span>
              </div>
              <h3 className="text-[16.5px] font-semibold tracking-[-0.015em] text-[#1d1d1f]">{c.title}</h3>
              {c.subtitle && <p className="flex-1 text-[13.5px] leading-relaxed text-[#6e6e73] line-clamp-3">{c.subtitle}</p>}
              {c.href && viewPageLabel && (
                <div className="pt-1">
                  <Link
                    href={c.href}
                    onClick={(e) => e.stopPropagation()}
                    className="text-[13px] font-medium text-[#0071e3] hover:underline"
                  >
                    {viewPageLabel}
                  </Link>
                </div>
              )}
            </div>
          </article>
        ))}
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
