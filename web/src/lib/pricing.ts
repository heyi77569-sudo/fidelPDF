import type { Locale } from "@/lib/i18n";

export type CreditPackSku = "pack_starter_15" | "pack_pro_80" | "pack_volume_350";

export interface CreditPackSpec {
  sku: CreditPackSku;
  credits: number;
  amountCents: number;
  priceDisplay: string;
  perCreditDisplay: string;
  recommended: boolean;
  label: Record<Locale, string>;
  badge: Record<Locale, string>;
  tagline: Record<Locale, string>;
}

/**
 * Option B Commercial Pricing SSOT (mirrors src/fidelpdf/platform/pricing.py).
 * Zero subscription traps; credits never expire; 0 free signup credits.
 */
export const CREDIT_PACKS: readonly CreditPackSpec[] = [
  {
    sku: "pack_starter_15",
    credits: 15,
    amountCents: 499,
    priceDisplay: "$4.99",
    perCreditDisplay: "$0.33 / pt",
    recommended: false,
    label: { en: "Starter Pack", zh: "轻享包", ja: "スターターパック", de: "Starter-Paket" },
    badge: { en: "One-time", zh: "单次小额", ja: "買い切り", de: "Einmalig" },
    tagline: {
      en: "Ideal for a single statement, certificate, or 1–15 page PDF.",
      zh: "适合单份账单、证明文件或 1–15 页轻度文档。",
      ja: "明細・証明書や 1〜15 ページの単発 PDF に最適。",
      de: "Ideal für einzelne Kontoauszüge, Urkunden oder 1–15 Seiten.",
    },
  },
  {
    sku: "pack_pro_80",
    credits: 80,
    amountCents: 1499,
    priceDisplay: "$14.99",
    perCreditDisplay: "$0.19 / pt",
    recommended: true,
    label: { en: "Pro Pack", zh: "专业包", ja: "プロパック", de: "Pro-Paket" },
    badge: { en: "Most Popular", zh: "主推高性价比", ja: "一番人気", de: "Beliebteste Wahl" },
    tagline: {
      en: "Best value for contracts, manuals, and recurring reports.",
      zh: "合同、手册与多份业务报告的主力性价比之选。",
      ja: "契約書・マニュアル・定期レポートに最もお得な定番。",
      de: "Bestes Preis-Leistungs-Verhältnis für Verträge & Handbücher.",
    },
  },
  {
    sku: "pack_volume_350",
    credits: 350,
    amountCents: 4900,
    priceDisplay: "$49",
    perCreditDisplay: "$0.14 / pt",
    recommended: false,
    label: { en: "Volume Pack", zh: "高频大包", ja: "ボリュームパック", de: "Volumen-Paket" },
    badge: { en: "Best Rate", zh: "最低单价", ja: "最安単価", de: "Bester Stückpreis" },
    tagline: {
      en: "Built for heavy catalogs, legal filings, and agency batches.",
      zh: "适合大部头画册、法务卷宗与团队批量高频翻译。",
      ja: "大型カタログ・法務資料・チームの大量処理向け。",
      de: "Für umfangreiche Kataloge, Rechtsakten und Agentur-Batches.",
    },
  },
] as const;

export function getCreditPack(sku: string): CreditPackSpec {
  const found = CREDIT_PACKS.find((p) => p.sku === sku);
  return found || CREDIT_PACKS[1];
}

/**
 * Auto-highlight SKU strictly by credit deficit (docs/01_PRODUCT_DESIGN.md §4.1):
 *   deficit <= 15  -> pack_starter_15 ($4.99)
 *   16..80         -> pack_pro_80 ($14.99)
 *   > 80           -> pack_volume_350 ($49)
 */
export function recommendSkuForDeficit(requiredCredits: number, currentBalance: number): CreditPackSku {
  const deficit = Math.max(0, Math.floor(requiredCredits) - Math.max(0, Math.floor(currentBalance)));
  if (deficit <= 15) return "pack_starter_15";
  if (deficit <= 80) return "pack_pro_80";
  return "pack_volume_350";
}

/** Transparent page pricing: blank=0, vector=1, scan/ocr or translate_images=2. */
export function pageCreditCost(routeChannel: string, translateImages = false): number {
  if (routeChannel === "blank") return 0;
  if (routeChannel === "ocr_inpainted" || translateImages) return 2;
  return 1;
}

/** Parse 1-based user page range string (e.g. "1-3, 5, 8-10") into sorted 0-based unique indices. */
export function parseUiPageRange(spec: string, totalPages: number): number[] {
  const clean = spec.trim();
  if (!clean) {
    return Array.from({ length: Math.max(0, totalPages) }, (_, i) => i);
  }
  const picked = new Set<number>();
  for (const part of clean.split(",")) {
    const token = part.trim();
    if (!token) continue;
    if (token.includes("-")) {
      const [aRaw, bRaw] = token.split("-", 2);
      const a = Number.parseInt(aRaw.trim(), 10);
      const b = Number.parseInt(bRaw.trim(), 10);
      if (!Number.isFinite(a) || !Number.isFinite(b) || a < 1 || b < a) continue;
      for (let p = a; p <= Math.min(b, totalPages); p += 1) picked.add(p - 1);
    } else {
      const p = Number.parseInt(token, 10);
      if (Number.isFinite(p) && p >= 1 && p <= totalPages) picked.add(p - 1);
    }
  }
  return Array.from(picked).sort((a, b) => a - b);
}
