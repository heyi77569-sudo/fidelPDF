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
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4 backdrop-blur-sm" role="dialog" aria-modal="true">
      <div className="relative max-h-[90vh] w-full max-w-[780px] overflow-y-auto rounded-3xl border border-black/10 bg-white p-6 shadow-2xl">
        <button type="button" onClick={onClose} aria-label="Close" className="absolute right-4 top-4 flex h-8 w-8 cursor-pointer items-center justify-center rounded-full text-[#6e6e73] hover:bg-black/5">
          <X className="h-4 w-4" />
        </button>

        <div className="flex items-center gap-2.5">
          <div className="flex h-10 w-10 items-center justify-center rounded-2xl bg-[#0071e3]/10 text-[#0071e3]">
            <Unlock className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-[20px] font-extrabold tracking-tight text-[#1d1d1f]">
              {isZh ? "解锁无水印译文与全文导出" : "Unlock Watermark-Free Translation"}
            </h2>
            <p className="text-[12.5px] text-[#6e6e73]">
              {isZh ? `当前余额 ${currentBalance} 点 · 已解锁页不会重复扣费` : `Current balance: ${currentBalance} pts · Already unlocked pages are never charged twice`}
            </p>
          </div>
        </div>

        <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <button type="button" onClick={() => { setMode("all"); setDeficitInfo(null); }} className={`cursor-pointer rounded-2xl border p-3.5 text-left transition ${mode === "all" ? "border-[#0071e3] bg-[#0071e3]/[0.05]" : "border-black/10 hover:bg-[#f5f5f7]"}`}>
            <div className="text-[13.5px] font-bold text-[#1d1d1f]">{isZh ? `解锁整本（${pagesMeta.length} 页）` : `Full Document (${pagesMeta.length} pages)`}</div>
            <div className="mt-0.5 text-[12px] text-[#6e6e73]">{isZh ? "一步解锁所有页面与完整 PDF 导出" : "Unlock every page and full watermark-free export"}</div>
          </button>
          <button type="button" onClick={() => { setMode("custom"); setDeficitInfo(null); }} className={`cursor-pointer rounded-2xl border p-3.5 text-left transition ${mode === "custom" ? "border-[#0071e3] bg-[#0071e3]/[0.05]" : "border-black/10 hover:bg-[#f5f5f7]"}`}>
            <div className="text-[13.5px] font-bold text-[#1d1d1f]">{isZh ? "自选页码解锁" : "Custom Page Range"}</div>
            <div className="mt-0.5 text-[12px] text-[#6e6e73]">{isZh ? "仅为你需要的页面付费（如 1-3, 8）" : "Pay only for specific pages (e.g. 1-3, 8)"}</div>
          </button>
        </div>

        {mode === "custom" && (
          <div className="mt-3">
            <input value={customRange} onChange={(e) => setCustomRange(e.target.value)} placeholder="1-3, 8" className="h-10 w-full rounded-xl border border-black/15 bg-[#f5f5f7] px-3.5 text-[13.5px] outline-none focus:border-[#0071e3] focus:bg-white" />
          </div>
        )}

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-[#f5f5f7] px-4 py-3 text-[13px]">
          <span>
            {isZh ? `已选 ${selectedIndices.length} 页 · 预估需` : `Selected ${selectedIndices.length} page(s) · Estimated:`}{" "}
            <b className="text-[#0071e3]">{estimatedCredits} pts</b>
          </span>
          <button type="button" disabled={busy} onClick={() => void handleUnlock()} className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full bg-[#0071e3] px-5 text-[13px] font-semibold text-white hover:bg-[#0077ed] disabled:opacity-50">
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
            {isZh ? "立即扣点解锁" : "Unlock Now"}
          </button>
        </div>

        {error && <div className="mt-3 rounded-xl border border-red-500/25 bg-red-50 px-3.5 py-2 text-[12.5px] text-red-700">{error}</div>}

        {deficitInfo && (
          <div className="mt-5 border-t border-black/[0.08] pt-5">
            <div className="mb-3 rounded-2xl border border-amber-500/30 bg-amber-50 px-4 py-2.5 text-[13px] text-amber-950">
              {isZh
                ? `余额不足：本次需 ${deficitInfo.required} 点，当前 ${deficitInfo.balance} 点。已为您自动高亮最匹配点数包，支付返回后将自动扣点续跑！`
                : `Insufficient credits: need ${deficitInfo.required} pts, balance is ${deficitInfo.balance} pts. Choose a pack below — we auto-resume upon return.`}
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
