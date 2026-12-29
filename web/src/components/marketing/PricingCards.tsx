"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Check, Loader2, ShieldCheck } from "lucide-react";
import { localePath, type Locale } from "@/lib/i18n";
import { PlatformApiError, startCreemCheckout } from "@/lib/platformApi";
import { CREDIT_PACKS, recommendSkuForDeficit, type CreditPackSku } from "@/lib/pricing";

const TIER_BULLETS: Record<CreditPackSku, Record<Locale, string[]>> = {
  pack_starter_15: {
    en: ["Up to 15 vector or 7 scanned pages", "Custom page-range unlock supported", "Credits never expire · zero subscription"],
    zh: ["可译约 15 页纯文字或 7 页扫描件", "支持自选页码（如 1-3, 8）按需扣点", "点数永久有效 · 绝无自动续费"],
    ja: ["テキスト最大15頁・スキャン7頁対応", "ページ範囲指定アンロック対応", "クレジット無期限・サブスクなし"],
    de: ["Bis zu 15 Text- oder 7 Scan-Seiten", "Eigene Seitenbereiche freischaltbar", "Guthaben verfällt nie · kein Abo"],
  },
  pack_pro_80: {
    en: ["Save 43% per credit vs Starter", "Watermark-free Mono & Bilingual PDF", "Auto credit refund on failed pages"],
    zh: ["相比轻享包单价直降 43%", "支持无水印纯译文 / 左右双语导出", "异常失败页系统自动退还点数"],
    ja: ["スターター比で単価 43% オフ", "透かしなし単言語・見開き対訳出力", "失敗ページは自動クレジット返還"],
    de: ["43 % günstiger pro Punkt als Starter", "Wasserzeichenfreier Mono- & Zweisprach-Export", "Automatische Rückerstattung bei Fehlern"],
  },
  pack_studio_350: {
    en: ["Lowest $0.14 / credit volume rate", "Ideal for 100+ page catalogs & filings", "24h auto shredding + instant delete"],
    zh: ["最低单价 $0.14 / 点，大文档首选", "轻松覆盖百页画册、标书与法务卷宗", "24 小时物理粉碎 + 随时一键销毁"],
    ja: ["最安 $0.14 / pt の大容量レート", "100頁超のカタログ・法務資料に最適", "24時間自動物理削除＋即時削除"],
    de: ["Niedrigster Preis: $0.14 / Punkt", "Ideal für 100+ Seiten Kataloge & Akten", "24h-Automatiklöschung + Sofort-Löschung"],
  },
};

const CTA_COPY: Record<Locale, { buy: string; loading: string; unit: string; footer: string }> = {
  en: { buy: "Continue", loading: "Redirecting…", unit: "credits", footer: "1 pt vector · 2 pt scan · 0 pt blank · Processed by Creem (MoR) · 14-day unused pack refund" },
  zh: { buy: "立即购买", loading: "正在跳转支付…", unit: "点数", footer: "纯文字 1 点/页 · 扫描/图内字 2 点/页 · 空白页 0 点 · Creem 合规开票 · 未使用 14 天全额退" },
  ja: { buy: "購入へ進む", loading: "決済画面へ移動中…", unit: "pt", footer: "テキスト 1pt · スキャン 2pt · 白紙 0pt · Creem 決済・領収書対応 · 未使用14日返金保証" },
  de: { buy: "Weiter", loading: "Weiterleitung…", unit: "Punkte", footer: "1 Pkt Text · 2 Pkt Scan · 0 Pkt Leer · Creem (MoR) Rechnung · 14 Tage Erstattung" },
};

function splitPrice(priceDisplay: string): { whole: string; cents: string } {
  const clean = priceDisplay.replace(/^\$/, "");
  const [whole, cents = ""] = clean.split(".");
  return { whole, cents: cents ? `.${cents}` : "" };
}

export function PricingCards({
  locale,
  requiredCredits = 0,
  currentBalance = 0,
  refJobId,
  pageRange,
  sourceSlug,
  onRequireAuth,
}: {
  locale: Locale;
  requiredCredits?: number;
  currentBalance?: number;
  refJobId?: string;
  pageRange?: string;
  sourceSlug?: string;
  onRequireAuth?: () => void;
}) {
  const router = useRouter();
  const [busySku, setBusySku] = useState<CreditPackSku | null>(null);
  const [errorMsg, setErrorMsg] = useState<string>("");

  const highlightedSku: CreditPackSku =
    requiredCredits > 0 ? recommendSkuForDeficit(requiredCredits, currentBalance) : "pack_pro_80";
  const cta = CTA_COPY[locale] || CTA_COPY.en;

  const handleCheckout = async (sku: CreditPackSku) => {
    setBusySku(sku);
    setErrorMsg("");
    try {
      const res = await startCreemCheckout({ sku, ref_job_id: refJobId, page_range: pageRange, source_slug: sourceSlug });
      window.location.href = res.checkout_url;
    } catch (err) {
      setBusySku(null);
      if (err instanceof PlatformApiError && err.status === 401) {
        if (onRequireAuth) onRequireAuth();
        else router.push(`${localePath(locale, "/app")}?signin=1&buy=${encodeURIComponent(sku)}`);
        return;
      }
      setErrorMsg(err instanceof Error ? err.message : "Checkout failed");
    }
  };

  return (
    <div>
      {errorMsg && (
        <div className="mb-4 rounded-2xl border border-red-500/20 bg-red-50/90 px-4 py-2.5 text-[13px] font-medium text-red-700">
          {errorMsg}
        </div>
      )}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        {CREDIT_PACKS.map((pack) => {
          const isHot = pack.sku === highlightedSku;
          const isLoading = busySku === pack.sku;
          const { whole, cents } = splitPrice(pack.priceDisplay);
          const bullets = TIER_BULLETS[pack.sku]?.[locale] || TIER_BULLETS[pack.sku].en;

          return (
            <div
              key={pack.sku}
              data-testid={`pricing-card-${pack.sku}`}
              data-highlighted={isHot ? "true" : "false"}
              className={`relative flex flex-col rounded-[22px] border p-6 text-left transition-all duration-200 ${
                isHot
                  ? "border-[#0071e3]/75 bg-gradient-to-b from-[#0071e3]/[0.03] to-white shadow-[0_2px_8px_rgba(0,113,227,0.08),0_18px_42px_rgba(0,113,227,0.11)]"
                  : "border-black/[0.07] bg-white shadow-[0_1px_2px_rgba(0,0,0,0.03),0_10px_28px_rgba(0,0,0,0.04)] hover:border-black/[0.14]"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span
                  className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-medium tracking-[-0.01em] ${
                    isHot ? "bg-[#0071e3] text-white" : "bg-[#f2f2f7] text-[#6e6e73]"
                  }`}
                >
                  {pack.badge[locale]}
                </span>
                <span className="mac-num text-[11.5px] font-medium text-[#86868b]">{pack.perCreditDisplay}</span>
              </div>

              <div className="mt-5">
                <div className="text-[17px] font-semibold tracking-[-0.02em] text-[#1d1d1f]">{pack.label[locale]}</div>
                <div className="mac-num mt-0.5 text-[12.5px] font-medium text-[#0071e3]">
                  {pack.credits} {cta.unit}
                </div>
              </div>

              <div className="mt-4 flex items-baseline gap-0.5">
                <span className="mac-num self-start pt-1.5 text-[18px] font-medium text-[#1d1d1f]/70">$</span>
                <span className="mac-num text-[42px] font-semibold leading-none tracking-[-0.045em] text-[#1d1d1f]">{whole}</span>
                {cents && <span className="mac-num text-[24px] font-medium tracking-[-0.03em] text-[#1d1d1f]/75">{cents}</span>}
                <span className="ml-1.5 text-[12px] font-normal text-[#86868b]">USD</span>
              </div>

              <p className="mt-3 min-h-[38px] text-[12.5px] leading-[1.55] text-[#6e6e73]">{pack.tagline[locale]}</p>

              <ul className="mt-5 flex-1 space-y-2.5 border-t border-black/[0.06] pt-4 text-[12.5px] leading-[1.45] text-[#424245]">
                {bullets.map((f) => (
                  <li key={f} className="flex items-start gap-2">
                    <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#0071e3]" strokeWidth={2.4} />
                    <span>{f}</span>
                  </li>
                ))}
              </ul>

              <button
                type="button"
                disabled={busySku !== null}
                onClick={() => void handleCheckout(pack.sku)}
                className={`mt-6 inline-flex h-10 w-full cursor-pointer items-center justify-center gap-2 rounded-full text-[13.5px] font-medium tracking-[-0.01em] transition disabled:opacity-50 ${
                  isHot
                    ? "bg-[#0071e3] text-white shadow-[0_1px_2px_rgba(0,113,227,0.3)] hover:bg-[#0077ed]"
                    : "bg-[#f2f2f7] text-[#1d1d1f] hover:bg-[#1d1d1f] hover:text-white"
                }`}
              >
                {isLoading && <Loader2 className="h-4 w-4 animate-spin" />}
                {isLoading ? cta.loading : `${cta.buy} · ${pack.priceDisplay}`}
              </button>
            </div>
          );
        })}
      </div>
      <div className="mt-5 flex items-center justify-center gap-2 text-center text-[11.5px] text-[#86868b]">
        <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-[#0fb978]" />
        <span>{cta.footer}</span>
      </div>
    </div>
  );
}
