"use client";

import { useMemo, useState } from "react";
import { Loader2, Sparkles, Unlock, X } from "lucide-react";
import { PricingCards } from "@/components/marketing/PricingCards";
import type { Locale } from "@/lib/i18n";
import { PlatformApiError, unlockJobPagesApi } from "@/lib/platformApi";
import { pageCreditCost, parseUiPageRange } from "@/lib/pricing";
import type { PageMetaItem } from "@/lib/workbenchTypes";

interface UnlockModalProps {
  open: boolean;
  locale: Locale;
  jobId: string;
  pagesMeta: PageMetaItem[];
  translateImages: boolean;
  currentBalance: number;
  initialPageRange?: string;
  onClose: () => void;
  onUnlocked: (res: { balanceAfter: number; unlockedPages: number[]; chargedCredits: number }) => void;
  onRequireAuth: () => void;
}

export function UnlockModal({
  open,
  locale,
  jobId,
  pagesMeta,
  translateImages,
  currentBalance,
  initialPageRange = "",
  onClose,
  onUnlocked,
  onRequireAuth,
}: UnlockModalProps) {
  const [mode, setMode] = useState<"all" | "custom">(initialPageRange ? "custom" : "all");
  const [customRange, setCustomRange] = useState(initialPageRange);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [deficitInfo, setDeficitInfo] = useState<{ required: number; balance: number } | null>(null);

  const selectedIndices = useMemo(() => {
    const total = pagesMeta.length;
    if (mode === "all") return Array.from({ length: total }, (_, i) => i);
    return parseUiPageRange(customRange, total);
  }, [customRange, mode, pagesMeta.length]);

  const estimatedCredits = useMemo(() => {
    return selectedIndices.reduce((sum, idx) => {
      const meta = pagesMeta.find((m) => m.page_index === idx);
      const ch = meta?.page_type === "scanned" ? "ocr_inpainted" : meta?.page_type === "blank" ? "blank" : "native_vector";
      return sum + pageCreditCost(ch, translateImages);
    }, 0);
  }, [pagesMeta, selectedIndices, translateImages]);

  if (!open) return null;

  const isZh = locale === "zh";
  const effectiveRange = mode === "custom" ? customRange.trim() : "";

  const handleUnlock = async () => {
    if (selectedIndices.length === 0) {
      setError(isZh ? "请输入有效的页码范围（例如 1-3, 8）" : "Enter a valid page range (e.g. 1-3, 8)");
      return;
    }
    setBusy(true);
    setError("");
    setDeficitInfo(null);
    try {
      const res = await unlockJobPagesApi(jobId, effectiveRange || undefined);
      onUnlocked({
        balanceAfter: res.balance_after,
        unlockedPages: res.unlocked_pages,
        chargedCredits: res.charged_credits,
      });
    } catch (err) {
      if (err instanceof PlatformApiError) {
        if (err.status === 401) {
          onRequireAuth();
          return;
        }
        if (err.status === 402) {
          setDeficitInfo({
            required: Number(err.payload.required_credits ?? estimatedCredits),
            balance: Number(err.payload.current_balance ?? currentBalance),
          });
          return;
        }
        setError(err.message);
      } else {
        setError("Unlock failed");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4 backdrop-blur-md" role="dialog" aria-modal="true">
      <div className="relative max-h-[90vh] w-full max-w-[820px] overflow-y-auto rounded-[26px] border border-black/[0.08] bg-white/95 p-7 shadow-[0_24px_80px_rgba(0,0,0,0.22)] backdrop-blur-2xl">
        <button type="button" onClick={onClose} aria-label="Close" className="absolute right-5 top-5 flex h-8 w-8 cursor-pointer items-center justify-center rounded-full bg-black/[0.04] text-[#6e6e73] transition hover:bg-black/[0.08] hover:text-[#1d1d1f]">
          <X className="h-4 w-4" />
        </button>

        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[#0071e3]/10 text-[#0071e3]">
            <Unlock className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-[20px] font-semibold tracking-[-0.025em] text-[#1d1d1f]">
              {isZh ? "解锁无水印译文与 PDF 导出" : "Unlock Watermark-Free PDF"}
            </h2>
            <p className="mac-num text-[12.5px] text-[#6e6e73]">
              {isZh ? `当前余额 ${currentBalance} 点 · 已解锁页面永不重复计费` : `Available balance: ${currentBalance} pts · Unlocked pages are never charged twice`}
            </p>
          </div>
        </div>

        {/* Authentic macOS Segmented Control */}
        <div className="mt-5 inline-grid w-full grid-cols-2 rounded-[14px] bg-[#f2f2f7] p-1">
          <button
            type="button"
            onClick={() => { setMode("all"); setDeficitInfo(null); }}
            className={`cursor-pointer rounded-[11px] py-2 text-[13px] font-medium transition ${
              mode === "all" ? "bg-white text-[#1d1d1f] shadow-[0_1px_3px_rgba(0,0,0,0.08)]" : "text-[#6e6e73] hover:text-[#1d1d1f]"
            }`}
          >
            {isZh ? `解锁整本（${pagesMeta.length} 页）` : `Full Document (${pagesMeta.length} pages)`}
          </button>
          <button
            type="button"
            onClick={() => { setMode("custom"); setDeficitInfo(null); }}
            className={`cursor-pointer rounded-[11px] py-2 text-[13px] font-medium transition ${
              mode === "custom" ? "bg-white text-[#1d1d1f] shadow-[0_1px_3px_rgba(0,0,0,0.08)]" : "text-[#6e6e73] hover:text-[#1d1d1f]"
            }`}
          >
            {isZh ? "自选页码范围" : "Custom Page Range"}
          </button>
        </div>

        {mode === "custom" && (
          <div className="mt-3">
            <input
              value={customRange}
              onChange={(e) => setCustomRange(e.target.value)}
              placeholder={isZh ? "输入页码，如 1-3, 8" : "Enter page range, e.g. 1-3, 8"}
              className="mac-num h-10 w-full rounded-xl border border-black/10 bg-[#f5f5f7] px-3.5 text-[13.5px] text-[#1d1d1f] outline-none transition focus:border-[#0071e3] focus:bg-white focus:ring-2 focus:ring-[#0071e3]/15"
            />
          </div>
        )}

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-black/[0.05] bg-[#f5f5f7]/80 px-4 py-3 text-[13px]">
          <span className="mac-num text-[#424245]">
            {isZh ? `已选 ${selectedIndices.length} 页 · 预计消耗` : `Selected ${selectedIndices.length} page(s) · Estimated:`}{" "}
            <strong className="font-semibold text-[#0071e3]">{estimatedCredits} {isZh ? "点" : "pts"}</strong>
          </span>
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleUnlock()}
            className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full bg-[#0071e3] px-5 text-[13px] font-medium text-white shadow-[0_1px_2px_rgba(0,113,227,0.3)] transition hover:bg-[#0077ed] disabled:opacity-50"
          >
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
            {isZh ? "扣点解锁" : "Unlock Now"}
          </button>
        </div>

        {error && <div className="mt-3 rounded-xl border border-red-500/20 bg-red-50 px-3.5 py-2 text-[12.5px] text-red-700">{error}</div>}

        {deficitInfo && (
          <div className="mt-6 border-t border-black/[0.07] pt-5">
            <div className="mac-num mb-4 rounded-2xl border border-[#0071e3]/20 bg-[#0071e3]/[0.05] px-4 py-2.5 text-[12.5px] text-[#1d1d1f]">
              {isZh
                ? `本次需 ${deficitInfo.required} 点，当前余额 ${deficitInfo.balance} 点。已为您自动高亮最匹配点数包，付款返回后将自动扣点并续跑全文。`
                : `Need ${deficitInfo.required} pts (balance: ${deficitInfo.balance} pts). Choose a pack below — we auto-unlock as soon as payment returns.`}
            </div>
            <PricingCards
              locale={locale}
              requiredCredits={deficitInfo.required}
              currentBalance={deficitInfo.balance}
              refJobId={jobId}
              pageRange={effectiveRange || undefined}
              onRequireAuth={onRequireAuth}
            />
          </div>
        )}
      </div>
    </div>
  );
}
