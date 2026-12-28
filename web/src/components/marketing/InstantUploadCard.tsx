"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, FileUp, Sparkles } from "lucide-react";
import { localePath, type Locale } from "@/lib/i18n";
import { setPendingUpload } from "@/lib/pendingFileStore";
import type { SiteMessages } from "@/messages";

const TARGET_LANGS = [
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

interface InstantUploadCardProps {
  locale: Locale;
  messages: SiteMessages;
  defaultPreset?: string;
  defaultDstLang?: string;
  defaultTranslateImages?: boolean;
  sourceSlug?: string;
  headingOverride?: string;
  subOverride?: string;
}

export function InstantUploadCard({
  locale,
  messages,
  defaultPreset = "general",
  defaultDstLang,
  defaultTranslateImages = false,
  sourceSlug,
  headingOverride,
  subOverride,
}: InstantUploadCardProps) {
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);
  const [dstLang, setDstLang] = useState(defaultDstLang || (locale === "en" ? "zh" : locale));
  const [preset, setPreset] = useState(defaultPreset);
  const [translateImages, setTranslateImages] = useState(defaultTranslateImages);
  const [dragActive, setDragActive] = useState(false);
  const [pickedFile, setPickedFile] = useState<File | null>(null);

  const launchWorkbench = (file: File) => {
    setPendingUpload({ file, dstLang, preset, translateImages, sourceSlug });
    const qs = new URLSearchParams({
      dst_lang: dstLang,
      preset,
      translate_images: translateImages ? "1" : "0",
      autostart: "1",
    });
    router.push(`${localePath(locale, "/app")}?${qs.toString()}`);
  };

  const handleFile = (file: File | null | undefined) => {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".pdf")) return;
    setPickedFile(file);
    launchWorkbench(file);
  };

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        setDragActive(true);
      }}
      onDragLeave={() => setDragActive(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragActive(false);
        handleFile(e.dataTransfer.files?.[0]);
      }}
      className={`rounded-3xl border-2 border-dashed p-6 transition sm:p-8 ${
        dragActive
          ? "border-[#0071e3] bg-[#0071e3]/[0.05] shadow-[0_18px_48px_rgba(0,113,227,0.14)]"
          : "border-black/15 bg-white shadow-[0_12px_40px_rgba(0,0,0,0.06)] hover:border-[#0071e3]/50"
      }`}
    >
      <div className="flex flex-col items-center text-center">
        <div className="mb-3 flex h-13 w-13 items-center justify-center rounded-2xl bg-[#0071e3]/10 text-[#0071e3]">
          <FileUp className="h-6 w-6" />
        </div>
        <h2 className="text-[19px] font-bold tracking-tight text-[#1d1d1f]">
          {headingOverride || messages.home.uploadTitle}
        </h2>
        <p className="mt-1.5 max-w-xl text-[13.5px] text-[#6e6e73]">
          {subOverride || messages.home.uploadSub}
        </p>

        <div className="mt-5 grid w-full max-w-xl grid-cols-1 gap-2.5 sm:grid-cols-2">
          <label className="flex flex-col items-start gap-1 text-left">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-[#6e6e73]">
              {messages.home.targetLangLabel}
            </span>
            <select
              value={dstLang}
              onChange={(e) => setDstLang(e.target.value)}
              className="h-10 w-full rounded-xl border border-black/15 bg-[#f5f5f7] px-3 text-[13px] font-medium text-[#1d1d1f] outline-none focus:border-[#0071e3] focus:bg-white"
            >
              {TARGET_LANGS.map(([code, name]) => (
                <option key={code} value={code}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col items-start gap-1 text-left">
            <span className="text-[11px] font-semibold uppercase tracking-wide text-[#6e6e73]">
              {messages.home.presetLabel}
            </span>
            <select
              value={preset}
              onChange={(e) => setPreset(e.target.value)}
              className="h-10 w-full rounded-xl border border-black/15 bg-[#f5f5f7] px-3 text-[13px] font-medium text-[#1d1d1f] outline-none focus:border-[#0071e3] focus:bg-white"
            >
              {Object.entries(messages.presets).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
        </div>

        <label className="mt-3 inline-flex cursor-pointer items-center gap-2 text-[12.5px] text-[#6e6e73]">
          <input
            type="checkbox"
            checked={translateImages}
            onChange={(e) => setTranslateImages(e.target.checked)}
            className="accent-[#0071e3]"
          />
          <span>{messages.home.translateImagesLabel}</span>
        </label>

        <div className="mt-5 flex flex-wrap items-center justify-center gap-3">
          <input
            ref={inputRef}
            type="file"
            accept=".pdf,application/pdf"
            className="hidden"
            onChange={(e) => handleFile(e.target.files?.[0])}
          />
          <button
            type="button"
            onClick={() => inputRef.current?.click()}
            className="inline-flex h-11 cursor-pointer items-center gap-2 rounded-full bg-[#0071e3] px-6 text-[14px] font-semibold text-white shadow-[0_6px_20px_rgba(0,113,227,0.28)] transition hover:bg-[#0077ed]"
          >
            <Sparkles className="h-4 w-4" />
            {pickedFile ? pickedFile.name : messages.home.startFreeBtn}
            <ArrowRight className="h-4 w-4" />
          </button>
        </div>

        <p className="mt-3 text-[11.5px] text-[#86868b]">{messages.home.uploadHint}</p>
      </div>
    </div>
  );
}
