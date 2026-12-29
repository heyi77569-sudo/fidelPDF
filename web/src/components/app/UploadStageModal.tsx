"use client";

import { useEffect, useState } from "react";
import { FileText, Languages, Sparkles, X } from "lucide-react";
import type { Locale } from "@/lib/i18n";
import { WORKBENCH_TARGET_LANGS } from "@/lib/workbenchHelpers";
import type { SiteMessages } from "@/messages";

interface UploadStageModalProps {
  file: File | null;
  locale: Locale;
  messages: SiteMessages;
  initialDstLang: string;
  initialPreset: string;
  initialTranslateImages: boolean;
  onCancel: () => void;
  onConfirm: (opts: { file: File; dstLang: string; preset: string; translateImages: boolean }) => void;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function UploadStageModal({
  file,
  locale,
  messages,
  initialDstLang,
  initialPreset,
  initialTranslateImages,
  onCancel,
  onConfirm,
}: UploadStageModalProps) {
  const defaultLang = locale === "zh" ? "zh" : locale === "ja" ? "ja" : locale === "de" ? "de" : initialDstLang || "zh";
  const [dstLang, setDstLang] = useState(defaultLang);
  const [preset, setPreset] = useState(initialPreset || "general");
  const [translateImages, setTranslateImages] = useState(initialTranslateImages);

  useEffect(() => {
    if (!file) return;
    setDstLang(defaultLang);
    setPreset(initialPreset || "general");
    setTranslateImages(initialTranslateImages);
  }, [defaultLang, file, initialPreset, initialTranslateImages]);

  if (!file) return null;

  const isZh = locale === "zh";

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/35 p-4 backdrop-blur-sm" role="dialog" aria-modal="true">
      <div className="relative w-full max-w-[460px] rounded-3xl border border-black/10 bg-white p-6 shadow-[0_24px_64px_rgba(0,0,0,0.18)]">
        <button
          type="button"
          onClick={onCancel}
          aria-label="Close"
          className="absolute right-4 top-4 flex h-8 w-8 cursor-pointer items-center justify-center rounded-full text-[#6e6e73] hover:bg-black/5 hover:text-[#1d1d1f]"
        >
          <X className="h-4 w-4" />
        </button>

        <div className="flex items-center gap-3">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-[#0071e3]/10 text-[#0071e3]">
            <FileText className="h-5 w-5" />
          </div>
          <div className="min-w-0 pr-6">
            <h2 className="text-[18px] font-semibold tracking-[-0.02em] text-[#1d1d1f]">
              {isZh ? "确认翻译设置" : "Confirm Translation Settings"}
            </h2>
            <p className="truncate text-[12.5px] text-[#6e6e73]">
              {file.name} · {formatBytes(file.size)}
            </p>
          </div>
        </div>

        <div className="mt-5 space-y-4">
          <div>
            <label className="mb-1.5 flex items-center gap-1.5 text-[12.5px] font-semibold text-[#1d1d1f]">
              <Languages className="h-3.5 w-3.5 text-[#0071e3]" />
              {isZh ? "目标语言（译为）" : "Translate To"}
            </label>
            <select
              data-testid="stage-dst-lang"
              value={dstLang}
              onChange={(e) => setDstLang(e.target.value)}
              className="h-10 w-full rounded-2xl border border-black/15 bg-[#f5f5f7] px-3.5 text-[13.5px] font-semibold text-[#1d1d1f] outline-none focus:border-[#0071e3] focus:bg-white"
            >
              {WORKBENCH_TARGET_LANGS.map(([code, name]) => (
                <option key={code} value={code}>
                  {name}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-[12.5px] font-semibold text-[#1d1d1f]">
              {isZh ? "文档类型（排版优化风格）" : "Document Style"}
            </label>
            <select
              value={preset}
              onChange={(e) => setPreset(e.target.value)}
              className="h-10 w-full rounded-2xl border border-black/15 bg-[#f5f5f7] px-3.5 text-[13px] font-medium text-[#1d1d1f] outline-none focus:border-[#0071e3] focus:bg-white"
            >
              {Object.entries(messages.presets).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </div>

          <label className="flex cursor-pointer items-start gap-2.5 rounded-2xl border border-black/[0.08] bg-[#f5f5f7]/70 p-3.5 text-[12.5px]">
            <input
              type="checkbox"
              checked={translateImages}
              onChange={(e) => setTranslateImages(e.target.checked)}
              className="mt-0.5 accent-[#0071e3]"
            />
            <div>
              <div className="font-semibold text-[#1d1d1f]">
                {isZh ? "同时翻译图片内文字" : "Translate text inside embedded images"}
              </div>
              <div className="mt-0.5 text-[11.5px] text-[#6e6e73]">
                {isZh ? "适合含架构图/产品图/扫描件的 PDF（解锁时 2 点/页）" : "For diagrams, brochures & scans (2 credits/page on unlock)"}
              </div>
            </div>
          </label>
        </div>

        <p className="mt-4 text-[11.5px] leading-relaxed text-[#86868b]">
          {isZh
            ? "免扣点先预览前 3 页带水印高清排版，满意后再按需解锁导出。"
            : "Preview the first 3 pages free with watermark. Unlock full PDF or selected pages only when satisfied."}
        </p>

        <div className="mt-5 flex items-center justify-end gap-2.5">
          <button
            type="button"
            onClick={onCancel}
            className="h-10 cursor-pointer rounded-full border border-black/15 px-4 text-[13px] font-semibold text-[#1d1d1f] hover:bg-[#f5f5f7]"
          >
            {isZh ? "取消" : "Cancel"}
          </button>
          <button
            type="button"
            data-testid="stage-confirm-btn"
            onClick={() => onConfirm({ file, dstLang, preset, translateImages })}
            className="inline-flex h-10 cursor-pointer items-center gap-1.5 rounded-full bg-[#0071e3] px-5 text-[13.5px] font-semibold text-white transition hover:bg-[#0077ed]"
          >
            <Sparkles className="h-4 w-4" />
            {isZh ? "开始翻译" : "Start Translation"}
          </button>
        </div>
      </div>
    </div>
  );
}
