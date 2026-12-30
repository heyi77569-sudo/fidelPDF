"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { FileUp, Languages } from "lucide-react";
import { localePath, type Locale } from "@/lib/i18n";
import { getMarketingCroCopy } from "@/lib/marketingCopy";
import { setPendingUpload } from "@/lib/pendingFileStore";
import type { SiteMessages } from "@/messages";

const QUICK_LANGS = [
  ["en", "English"],
  ["zh", "中文 (简体)"],
  ["zh-TW", "中文 (繁體)"],
  ["ja", "日本語"],
  ["de", "Deutsch"],
  ["fr", "Français"],
  ["es", "Español"],
  ["ko", "한국어"],
  ["ru", "Русский"],
  ["ar", "العربية"],
  ["pt", "Português"],
  ["it", "Italiano"],
] as const;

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
  enableWindowDrop?: boolean;
}

export function QuickUploadAction({
  locale,
  primaryLabel,
  secondaryLabel,
  secondaryHref = "#scenarios",
  defaultPreset = "general",
  defaultDstLang,
  defaultTranslateImages = false,
  sourceSlug,
  enableWindowDrop = false,
}: QuickUploadActionProps) {
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);
  const cro = getMarketingCroCopy(locale);
  const [dstLang, setDstLang] = useState(defaultDstLang || (locale === "en" ? "es" : locale));
  const [dragActive, setDragActive] = useState(false);

  const launchWithFile = (file: File | null | undefined) => {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".pdf")) return;
    setPendingUpload({
      file,
      dstLang,
      preset: defaultPreset,
      translateImages: defaultTranslateImages,
      sourceSlug,
    });
    const qs = new URLSearchParams({
      dst_lang: dstLang,
      preset: defaultPreset,
      translate_images: defaultTranslateImages ? "1" : "0",
      autostart: "1",
    });
    router.push(`${localePath(locale, "/app")}?${qs.toString()}`);
  };

  useEffect(() => {
    if (!enableWindowDrop) return;
    let depth = 0;
    const hasFiles = (e: DragEvent) => Boolean(e.dataTransfer?.types?.includes("Files"));
    const onEnter = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depth += 1;
      setDragActive(true);
    };
    const onOver = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
    };
    const onLeave = () => {
      depth = Math.max(0, depth - 1);
      if (depth === 0) setDragActive(false);
    };
    const onDrop = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depth = 0;
      setDragActive(false);
      const f = e.dataTransfer?.files?.[0];
      if (f) launchWithFile(f);
    };
    window.addEventListener("dragenter", onEnter);
    window.addEventListener("dragover", onOver);
    window.addEventListener("dragleave", onLeave);
    window.addEventListener("drop", onDrop);
    return () => {
      window.removeEventListener("dragenter", onEnter);
      window.removeEventListener("dragover", onOver);
      window.removeEventListener("dragleave", onLeave);
      window.removeEventListener("drop", onDrop);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enableWindowDrop, dstLang, defaultPreset, defaultTranslateImages, sourceSlug, locale]);

  return (
    <>
      <input
        ref={inputRef}
        type="file"
        accept=".pdf,application/pdf"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          launchWithFile(f);
        }}
      />

      <div className="flex flex-wrap items-center justify-center gap-3">
        <div className="inline-flex items-center rounded-full border border-black/12 bg-white p-1 shadow-[0_6px_22px_rgba(0,0,0,0.06)]">
          <div className="inline-flex items-center gap-1.5 pl-3 pr-1.5 text-[#6e6e73]">
            <Languages className="h-4 w-4 text-[#0071e3]" />
            <select
              aria-label={cro.targetLangAria}
              value={dstLang}
              onChange={(e) => setDstLang(e.target.value)}
              className="h-9 cursor-pointer bg-transparent pr-1 text-[13.5px] font-semibold text-[#1d1d1f] outline-none"
            >
              {QUICK_LANGS.map(([code, name]) => (
                <option key={code} value={code}>
                  → {name}
                </option>
              ))}
            </select>
          </div>
          <button
            type="button"
            onClick={() => inputRef.current?.click()}
            className="inline-flex h-10 cursor-pointer items-center gap-2 rounded-full bg-[#0071e3] px-5 text-[14.5px] font-semibold text-white transition hover:bg-[#0077ed]"
          >
            <FileUp className="h-4 w-4" />
            {primaryLabel}
          </button>
        </div>

        {secondaryLabel && (
          <a
            href={secondaryHref}
            className="inline-flex h-12 items-center justify-center rounded-full bg-[#e8e8ed] px-5 text-[14.5px] font-medium text-[#1d1d1f] transition hover:bg-[#dcdce2]"
          >
            {secondaryLabel}
          </a>
        )}
      </div>

      {dragActive && (
        <div className="pointer-events-none fixed inset-0 z-50 flex items-center justify-center bg-white/80 p-6 backdrop-blur-md">
          <div className="flex max-w-md flex-col items-center rounded-[28px] border-2 border-dashed border-[#0071e3] bg-white px-10 py-12 text-center shadow-2xl">
            <div className="mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-[#0071e3]/10 text-[#0071e3]">
              <FileUp className="h-7 w-7" />
            </div>
            <div className="text-[20px] font-bold text-[#1d1d1f]">{cro.dropOverlayTitle}</div>
            <p className="mt-1.5 text-[13.5px] text-[#6e6e73]">{cro.dropOverlaySub}</p>
          </div>
        </div>
      )}
    </>
  );
}
