"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { CheckCircle2, Loader2, ShieldCheck } from "lucide-react";
import { localePath, type Locale } from "@/lib/i18n";
import { PlatformApiError, startCreemCheckout } from "@/lib/platformApi";
import {
  CREDIT_PACKS,
  recommendSkuForDeficit,
  type CreditPackSku,
} from "@/lib/pricing";

const PACK_FEATURES: Record<Locale, string[]> = {
  en: [
    "Credits never expire · zero subscription",
    "1 pt vector page · 2 pt scan/image · 0 pt blank",
    "Unlock full PDF or pick custom page ranges",
    "Watermark-free Mono & Side-by-Side PDF export",
    "24h auto physical file shredding + instant delete",
  ],
  zh: [
    "点数永久有效 · 绝无自动续费陷阱",
    "纯文字 1 点/页 · 扫描/图内字 2 点/页 · 空白页 0 点",
    "支持整本解锁或自选页码（如 1-3, 8）按需扣点",
    "导出无水印单语译文 / 左右双语 / 交替双语 PDF",
    "24 小时物理级粉碎清理 + 支持随时一键销毁",
  ],
  ja: [
    "クレジット無期限 · サブスク自動更新なし",
    "テキスト 1pt/頁 · スキャン 2pt/頁 · 白紙 0pt",
    "全ページ解除またはページ範囲指定に対応",
    "透かしなし単言語・見開き対訳 PDF エクスポート",
    "24時間自動物理削除＋即時削除に対応",
  ],
  de: [
    "Guthaben verfällt nie · kein Abo",
    "1 Pkt Textseite · 2 Pkt Scan/OCR · 0 Pkt Leerseite",
    "Ganzes PDF oder eigene Seitenbereiche freischalten",
    "Wasserzeichenfreier Mono- & Zweisprach-Export",
    "Automatische 24h-Löschung + Sofort-Löschung",
  ],
};

const CTA_COPY: Record<Locale, { buy: string; loading: string; footer: string }> = {
  en: { buy: "Buy with Creem", loading: "Redirecting…", footer: "Tax & invoice handled by Creem (Merchant of Record) · 14-day unused pack refund" },
  zh: { buy: "立即购买点数包", loading: "正在跳转支付…", footer: "由 Creem (Merchant of Record) 安全收款并开具正规税务发票 · 未使用点数包支持 14 天退款" },
  ja: { buy: "クレジットを購入", loading: "決済画面へ移動中…", footer: "Creem (Merchant of Record) による安全決済・請求書対応 · 未使用パック14日返金保証" },
  de: { buy: "Guthaben kaufen", loading: "Weiterleitung…", footer: "Sichere Zahlung & Steuerrechnung über Creem (MoR) · 14 Tage Erstattung ungenutzter Pakete" },
};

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
  const feats = PACK_FEATURES[locale] || PACK_FEATURES.en;
  const cta = CTA_COPY[locale] || CTA_COPY.en;

  const handleCheckout = async (sku: CreditPackSku) => {
    setBusySku(sku);
    setErrorMsg("");
    try {
      const res = await startCreemCheckout({
        sku,
        ref_job_id: refJobId,
        page_range: pageRange,
        source_slug: sourceSlug,
      });
      window.location.href = res.checkout_url;
    } catch (err) {
      setBusySku(null);
      if (err instanceof PlatformApiError && err.status === 401) {
        if (onRequireAuth) {
          onRequireAuth();
        } else {
          router.push(`${localePath(locale, "/app")}?signin=1&buy=${encodeURIComponent(sku)}`);
        }
        return;
      }
      setErrorMsg(err instanceof Error ? err.message : "Checkout failed");
    }
  };

  return (
    <div>
      {errorMsg && (
        <div className="mb-4 rounded-2xl border border-red-500/25 bg-red-50 px-4 py-2.5 text-[13px] font-medium text-red-700">
          {errorMsg}
        </div>
      )}
      <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
        {CREDIT_PACKS.map((pack) => {
          const isHot = pack.sku === highlightedSku;
          const isLoading = busySku === pack.sku;
          return (
            <div
              key={pack.sku}
              data-testid={`pricing-card-${pack.sku}`}
              data-highlighted={isHot ? "true" : "false"}
              className={`relative flex flex-col rounded-[26px] border p-6 transition ${
                isHot
                  ? "border-[#0071e3] bg-white shadow-[0_14px_40px_rgba(0,113,227,0.14)] ring-2 ring-[#0071e3]/15"
                  : "border-black/[0.08] bg-white shadow-[0_4px_20px_rgba(0,0,0,0.03)]"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <span
                  className={`rounded-full px-3 py-0.5 text-[11px] font-bold ${
                    isHot ? "bg-[#0071e3] text-white" : "bg-[#f5f5f7] text-[#6e6e73]"
                  }`}
                >
                  {pack.badge[locale]}
                </span>
                <span className="text-[11.5px] font-semibold text-[#86868b]">{pack.perCreditDisplay}</span>
              </div>

              <div className="mt-4 text-[18px] font-bold text-[#1d1d1f]">
                {pack.label[locale]} · {pack.credits} pts
              </div>
              <div className="mt-1 flex items-baseline gap-1.5">
                <span className="text-[36px] font-extrabold tracking-tight text-[#1d1d1f]">{pack.priceDisplay}</span>
                <span className="text-[12.5px] text-[#6e6e73]">USD</span>
              </div>
              <p className="mt-2 min-h-[38px] text-[13px] leading-relaxed text-[#6e6e73]">{pack.tagline[locale]}</p>

              <ul className="mt-5 flex-1 space-y-2.5 border-t border-black/[0.06] pt-4 text-[12.5px] text-[#1d1d1f]/85">
                {feats.map((f) => (
                  <li key={f} className="flex items-start gap-2">
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#0fb978]" />
                    <span>{f}</span>
                  </li>
                ))}
              </ul>

              <button
                type="button"
                disabled={busySku !== null}
                onClick={() => void handleCheckout(pack.sku)}
                className={`mt-6 inline-flex h-10 w-full cursor-pointer items-center justify-center gap-2 rounded-full text-[13.5px] font-semibold transition disabled:opacity-50 ${
                  isHot
                    ? "bg-[#0071e3] text-white hover:bg-[#0077ed]"
                    : "bg-[#1d1d1f] text-white hover:bg-black"
                }`}
              >
                {isLoading && <Loader2 className="h-4 w-4 animate-spin" />}
                {isLoading ? cta.loading : `${cta.buy} (${pack.priceDisplay})`}
              </button>
            </div>
          );
        })}
      </div>
      <div className="mt-5 flex items-center justify-center gap-2 text-center text-[12px] text-[#6e6e73]">
        <ShieldCheck className="h-4 w-4 shrink-0 text-[#0fb978]" />
        <span>{cta.footer}</span>
      </div>
    </div>
  );
}
