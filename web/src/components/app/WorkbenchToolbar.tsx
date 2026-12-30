"use client";

import { useEffect, useRef, useState } from "react";
import { ChevronDown, Download, FileUp, SlidersHorizontal, Unlock, ZoomIn, ZoomOut } from "lucide-react";
import type { Locale } from "@/lib/i18n";
import { WORKBENCH_TARGET_LANGS } from "@/lib/workbenchHelpers";
import type { SiteMessages } from "@/messages";

export type ExportMode = "mono" | "dual_side" | "dual_alt";

interface WorkbenchToolbarProps {
  locale: Locale;
  messages: SiteMessages;
  filename: string | null;
  jobId: string | null;
  running: boolean;
  dstLang: string;
  activeJobLang: string;
  preset: string;
  zoom: number;
  showBoxes: boolean;
  translateImages: boolean;
  pendingReviewCount: number;
  statusText: string;
  statusTone: "idle" | "live" | "done" | "err";
  fitZoomLabel: string;
  onPickPdf: () => void;
  onChangeDstLang: (lang: string) => void;
  onSwitchLanguage: (lang: string) => void;
  onChangePreset: (preset: string) => void;
  onToggleShowBoxes: (v: boolean) => void;
  onToggleTranslateImages: (v: boolean) => void;
  onZoomDelta: (delta: number) => void;
  onFitZoom: () => void;
  onOpenReview: () => void;
  onOpenUnlock: () => void;
  onExport: (mode: ExportMode) => void;
}

const EXPORT_OPTIONS: Record<Locale, { mode: ExportMode; label: string; desc: string }[]> = {
  zh: [
    { mode: "mono", label: "纯译文 PDF", desc: "保留原版式，直接替换译文" },
    { mode: "dual_side", label: "左右双语对照", desc: "左侧原文 + 右侧译文合并单页" },
    { mode: "dual_alt", label: "交替双语逐页", desc: "一页原文紧跟一页译文" },
  ],
  en: [
    { mode: "mono", label: "Translated PDF", desc: "Original layout with translated text" },
    { mode: "dual_side", label: "Side-by-Side Bilingual", desc: "Original + translated spread" },
    { mode: "dual_alt", label: "Alternating Pages", desc: "Original page followed by translation" },
  ],
  ja: [
    { mode: "mono", label: "訳文のみ PDF", desc: "レイアウトを保持した翻訳版" },
    { mode: "dual_side", label: "左右見開き対訳", desc: "原文と訳文を並べて出力" },
    { mode: "dual_alt", label: "交互ページ対訳", desc: "原文・訳文ページを交互に配置" },
  ],
  de: [
    { mode: "mono", label: "Übersetztes PDF", desc: "Originallayout mit Übersetzung" },
    { mode: "dual_side", label: "Nebeneinander-Zweisprachig", desc: "Original + Übersetzung nebeneinander" },
    { mode: "dual_alt", label: "Wechselnde Seiten", desc: "Originalseite gefolgt von Übersetzung" },
  ],
};

export function WorkbenchToolbar(props: WorkbenchToolbarProps) {
  const { locale, messages, jobId, running, dstLang, activeJobLang } = props;
  const isZh = locale === "zh";
  const [optsOpen, setOptsOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const barRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (barRef.current && !barRef.current.contains(e.target as Node)) {
        setOptsOpen(false);
        setExportOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  const langChanged = Boolean(jobId && !running && dstLang !== activeJobLang);
  const targetLabel = WORKBENCH_TARGET_LANGS.find(([c]) => c === dstLang)?.[1] || dstLang.toUpperCase();
  const exportOpts = EXPORT_OPTIONS[locale] || EXPORT_OPTIONS.en;
  const dotCls =
    props.statusTone === "live"
      ? "animate-pulse bg-[#0071e3]"
      : props.statusTone === "done"
        ? "bg-[#28cd41]"
        : props.statusTone === "err"
          ? "bg-red-500"
          : "bg-[#c7c7cc]";

  return (
    <header ref={barRef} className="mac-glass relative z-30 flex-none border-b border-black/[0.07]">
      <div className="flex min-h-12 flex-wrap items-center gap-2 px-4 py-1.5">
        {/* Left: Upload + Filename + Target Language */}
        <button
          type="button"
          onClick={props.onPickPdf}
          className="inline-flex h-8 max-w-[190px] cursor-pointer items-center gap-1.5 rounded-full border border-black/[0.08] bg-[#f2f2f7] px-3 text-[12px] font-medium text-[#1d1d1f] transition hover:border-black/15 hover:bg-white"
        >
          <FileUp className="h-3.5 w-3.5 shrink-0 text-[#0071e3]" />
          <span className="truncate">{props.filename || (isZh ? "上传 PDF" : "Upload PDF")}</span>
        </button>

        <div className="inline-flex h-8 items-center gap-1 rounded-full border border-black/[0.08] bg-white px-2.5 text-[12px] shadow-[0_1px_1px_rgba(0,0,0,0.03)]">
          <span className="text-[11px] font-normal text-[#86868b]">{isZh ? "译为" : "To"}</span>
          <select
            aria-label="Target language"
            value={dstLang}
            onChange={(e) => props.onChangeDstLang(e.target.value)}
            className="cursor-pointer bg-transparent pr-1 font-medium text-[#1d1d1f] outline-none"
          >
            {WORKBENCH_TARGET_LANGS.map(([code, name]) => (
              <option key={code} value={code}>
                {name}
              </option>
            ))}
          </select>
        </div>

        {langChanged && (
          <button
            type="button"
            onClick={() => props.onSwitchLanguage(dstLang)}
            className="h-8 cursor-pointer rounded-full bg-[#0071e3] px-3 text-[12px] font-semibold text-white transition hover:bg-[#0077ed]"
          >
            {isZh ? `切换译为 ${targetLabel}` : `Translate to ${targetLabel}`}
          </button>
        )}

        <div
          className={`min-w-0 items-center gap-1.5 text-[11.5px] text-[#6e6e73] ${
            props.statusTone === "err" ? "hidden sm:flex" : "hidden xl:flex"
          }`}
          title={props.statusText}
        >
          <span className={`h-2 w-2 shrink-0 rounded-full ${dotCls}`} />
          <span className={`max-w-[220px] truncate ${props.statusTone === "err" ? "font-semibold text-red-600" : ""}`}>
            {props.statusText}
          </span>
        </div>

        {/* Right: Zoom + Options Popover + Unlock + Export Dropdown */}
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <div className="inline-flex items-center rounded-full border border-black/10 bg-[#f5f5f7] p-0.5">
            <button type="button" onClick={() => props.onZoomDelta(-0.15)} className="flex h-6 w-6 cursor-pointer items-center justify-center rounded-full hover:bg-white">
              <ZoomOut className="h-3.5 w-3.5" />
            </button>
            <button type="button" onClick={props.onFitZoom} title={props.fitZoomLabel} className="mac-num cursor-pointer rounded-full px-1.5 text-[11px] font-medium hover:bg-white">
              {Math.round(props.zoom * 100)}%
            </button>
            <button type="button" onClick={() => props.onZoomDelta(0.15)} className="flex h-6 w-6 cursor-pointer items-center justify-center rounded-full hover:bg-white">
              <ZoomIn className="h-3.5 w-3.5" />
            </button>
          </div>

          <div className="relative">
            <button
              type="button"
              onClick={() => { setOptsOpen((v) => !v); setExportOpen(false); }}
              className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-full border border-black/12 bg-white px-3 text-[12px] font-medium text-[#1d1d1f] hover:bg-[#f5f5f7]"
            >
              <SlidersHorizontal className="h-3.5 w-3.5 text-[#6e6e73]" />
              <span>{isZh ? "选项" : "Options"}</span>
            </button>
            {optsOpen && (
              <div className="absolute right-0 top-10 z-50 w-[260px] space-y-3 rounded-2xl border border-black/10 bg-white p-4 shadow-xl">
                <div>
                  <label className="mb-1 block text-[11.5px] font-semibold text-[#6e6e73]">{isZh ? "文档风格" : "Document Style"}</label>
                  <select value={props.preset} onChange={(e) => props.onChangePreset(e.target.value)} className="h-8 w-full rounded-xl border border-black/12 bg-[#f5f5f7] px-2.5 text-[12px] font-medium">
                    {Object.entries(messages.presets).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </select>
                </div>
                <label className="flex cursor-pointer items-center gap-2 text-[12px] text-[#1d1d1f]">
                  <input type="checkbox" checked={props.showBoxes} onChange={(e) => props.onToggleShowBoxes(e.target.checked)} className="accent-[#0071e3]" />
                  {messages.workbench.showBoxes}
                </label>
                <label className="flex cursor-pointer items-center gap-2 text-[12px] text-[#1d1d1f]">
                  <input type="checkbox" checked={props.translateImages} onChange={(e) => props.onToggleTranslateImages(e.target.checked)} className="accent-[#0071e3]" />
                  {messages.workbench.translateImages}
                </label>
              </div>
            )}
          </div>

          {props.pendingReviewCount > 0 && (
            <button type="button" onClick={props.onOpenReview} className="h-8 cursor-pointer rounded-full border border-amber-500/35 bg-amber-50 px-3 text-[12px] font-semibold text-amber-800 hover:bg-amber-100">
              {messages.workbench.reviewPrefix}{props.pendingReviewCount}
            </button>
          )}

          {jobId && !running && (
            <button type="button" onClick={props.onOpenUnlock} className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-full bg-[#0071e3] px-3.5 text-[12px] font-medium text-white shadow-[0_1px_2px_rgba(0,113,227,0.28)] transition hover:bg-[#0077ed]">
              <Unlock className="h-3.5 w-3.5" />
              {isZh ? "解锁无水印" : "Unlock PDF"}
            </button>
          )}

          <div className="relative">
            <button
              type="button"
              disabled={!jobId || running}
              onClick={() => { setExportOpen((v) => !v); setOptsOpen(false); }}
              className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-full bg-[#1d1d1f] px-3.5 text-[12px] font-medium text-white transition hover:bg-black disabled:opacity-40"
            >
              <Download className="h-3.5 w-3.5" />
              <span>{isZh ? "导出 PDF" : "Export"}</span>
              <ChevronDown className="h-3.5 w-3.5 opacity-80" />
            </button>
            {exportOpen && (
              <div className="absolute right-0 top-10 z-50 w-[240px] rounded-2xl border border-black/10 bg-white p-1.5 shadow-xl">
                {exportOpts.map((opt) => (
                  <button
                    key={opt.mode}
                    type="button"
                    onClick={() => { setExportOpen(false); props.onExport(opt.mode); }}
                    className="flex w-full cursor-pointer flex-col rounded-xl px-3 py-2 text-left transition hover:bg-[#f5f5f7]"
                  >
                    <span className="text-[12.5px] font-semibold text-[#1d1d1f]">{opt.label}</span>
                    <span className="text-[11px] text-[#6e6e73]">{opt.desc}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </header>
  );
}
