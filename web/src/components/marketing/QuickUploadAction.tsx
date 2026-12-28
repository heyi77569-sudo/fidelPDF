"use client";

import { useState } from "react";
import { X } from "lucide-react";
import { InstantUploadCard } from "@/components/marketing/InstantUploadCard";
import type { Locale } from "@/lib/i18n";
import type { SiteMessages } from "@/messages";

interface QuickUploadActionProps {
  locale: Locale;
  messages: SiteMessages;
  primaryLabel: string;
  secondaryLabel?: string;
  secondaryHref?: string;
  defaultPreset?: string;
  defaultDstLang?: string;
  defaultTranslateImages?: boolean;
  sourceSlug?: string;
}

export function QuickUploadAction({
  locale,
  messages,
  primaryLabel,
  secondaryLabel,
  secondaryHref = "#examples",
  defaultPreset = "general",
  defaultDstLang,
  defaultTranslateImages = false,
  sourceSlug,
}: QuickUploadActionProps) {
  const [open, setOpen] = useState(false);

  return (
    <>
      <div className="flex flex-wrap items-center justify-center gap-3.5">
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="inline-flex h-12 cursor-pointer items-center justify-center rounded-full bg-[#0071e3] px-6 text-[15px] font-medium text-white transition hover:bg-[#0077ed]"
        >
          {primaryLabel}
        </button>
        {secondaryLabel && (
          <a
            href={secondaryHref}
            className="inline-flex h-12 items-center justify-center rounded-full bg-[#e8e8ed] px-6 text-[15px] font-medium text-[#1d1d1f] transition hover:bg-[#dcdce2]"
          >
            {secondaryLabel}
          </a>
        )}
      </div>

      {open && (
        <div
          onClick={(e) => { if (e.target === e.currentTarget) setOpen(false); }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#1d1d1f]/50 p-4 backdrop-blur-md"
        >
          <div className="relative w-full max-w-[640px]">
            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label="Close"
              className="absolute right-4 top-4 z-10 flex h-8 w-8 cursor-pointer items-center justify-center rounded-full bg-[#f5f5f7] text-[#6e6e73] hover:bg-[#e8e8ed] hover:text-[#1d1d1f]"
            >
              <X className="h-4 w-4" />
            </button>
            <InstantUploadCard
              locale={locale}
              messages={messages}
              defaultPreset={defaultPreset}
              defaultDstLang={defaultDstLang}
              defaultTranslateImages={defaultTranslateImages}
              sourceSlug={sourceSlug}
            />
          </div>
        </div>
      )}
    </>
  );
}
