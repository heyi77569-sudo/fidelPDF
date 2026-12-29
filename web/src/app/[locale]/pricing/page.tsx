import type { Metadata } from "next";
import Link from "next/link";
import { PricingCards } from "@/components/marketing/PricingCards";
import { SiteFooter } from "@/components/marketing/SiteFooter";
import { SiteHeader } from "@/components/marketing/SiteHeader";
import { buildAlternates, localePath, normalizeLocale, type Locale } from "@/lib/i18n";
import { getMessages } from "@/messages";

const PAGE_COPY: Record<
  Locale,
  {
    metaTitle: string;
    metaDesc: string;
    eyebrow: string;
    h1: string;
    sub: string;
    rulesTitle: string;
    rules: { title: string; cost: string; desc: string }[];
    faqTitle: string;
    faqs: { q: string; a: string }[];
  }
> = {
  en: {
    metaTitle: "Pricing · Pay-As-You-Go PDF Translation Credits",
    metaDesc: "Transparent one-time credit packs from $4.99. Preview first 3 pages free with watermark, unlock full PDFs or custom page ranges. Credits never expire.",
    eyebrow: "Simple One-Time Credits · Zero Subscriptions",
    h1: "Pay only for the pages you translate.",
    sub: "Preview the first 3 pages free without signing up. Buy a credit pack only when you love the layout — credits never expire.",
    rulesTitle: "Transparent Per-Page Credit Rules",
    rules: [
      { title: "Digital / Vector Page", cost: "1 credit / page", desc: "Native text PDFs, financial tables, contracts, and manuals." },
      { title: "Scanned / Image-Text Page", cost: "2 credits / page", desc: "OCR + LaMa background inpainting + red-stamp preservation." },
      { title: "Blank / Cover-Only Page", cost: "0 credits", desc: "Automatically detected pages with zero translatable text are free." },
    ],
    faqTitle: "Billing & Refund FAQ",
    faqs: [
      { q: "Do credits expire or auto-renew?", a: "Never. Every pack is a one-time payment processed by Creem (Merchant of Record). No recurring charges." },
      { q: "Can I unlock just specific pages of a large PDF?", a: "Yes! Specify a custom page range (e.g. 1-5, 12) and pay only for those pages. Unlock more later without double-charging." },
      { q: "What if a page fails to translate?", a: "Failed unlocked pages are automatically refunded back to your credit balance with an immutable ledger record." },
    ],
  },
  zh: {
    metaTitle: "价格方案 · 按需点数包，无订阅陷阱",
    metaDesc: "单次小额 $4.99 起，免登录可先看前 3 页带水印高清排版效果，支持自选页码解锁，点数永久有效、失败页自动退点。",
    eyebrow: "按需付费点数包 · 绝无自动续费",
    h1: "只为你真正要翻译的页面付费。",
    sub: "免登录即可免费预览前 3 页高清排版并试拖活画布；满意后再按需购点，点数永久有效、不设月费订阅。",
    rulesTitle: "透明按页扣点规则（上传后精确报价）",
    rules: [
      { title: "纯文字 / 矢量页", cost: "1 点 / 页", desc: "原生文字层 PDF、财报表格、合同协议与产品手册。" },
      { title: "扫描件 / 开启图内翻译页", cost: "2 点 / 页", desc: "含 OCR 识别、LaMa 无痕擦除背景与红章提取保护。" },
      { title: "空白页 / 无文字封面页", cost: "0 点", desc: "系统预检自动识别无待译文本的页面，一律免费跳过。" },
    ],
    faqTitle: "计费与退款常见问题",
    faqs: [
      { q: "点数会过期或自动扣费吗？", a: "绝不会。所有点数包均为一次性买断，由 Creem（Merchant of Record）收款并开具税务发票，点数永久有效。" },
      { q: "100 页 PDF 只想翻译其中几页可以吗？", a: "完全支持！解锁时可自由输入页码范围（如 1-3, 10-12），仅扣除所选页点数；后续加选不重复收费。" },
      { q: "若某页翻译失败会扣点吗？", a: "不会。系统自动将失败页对应点数原路退回账户余额，并在账单流水中清晰记录。" },
    ],
  },
  ja: {
    metaTitle: "料金プラン · 買い切りクレジット制",
    metaDesc: "$4.99 からの買い切りクレジット。登録不要で最初の3ページを無料プレビュー、有効期限なし。",
    eyebrow: "買い切りクレジット · サブスクなし",
    h1: "翻訳したページ分だけお支払い。",
    sub: "ログイン不要で最初の 3 ページを無料プレビュー。クレジットは有効期限なし・自動更新なし。",
    rulesTitle: "明確なページ単価ルール",
    rules: [
      { title: "テキスト・ベクター頁", cost: "1 pt / 頁", desc: "契約書・マニュアル・金融表などのネイティブ PDF。" },
      { title: "スキャン・画像内翻訳頁", cost: "2 pt / 頁", desc: "OCR + LaMa 背景復元 + 朱肉公印保護を含みます。" },
      { title: "白紙・テキストなし頁", cost: "0 pt", desc: "翻訳対象テキストのないページは自動的に無料です。" },
    ],
    faqTitle: "お支払い・返金に関する FAQ",
    faqs: [
      { q: "有効期限や自動更新はありますか？", a: "ありません。Creem (Merchant of Record) による一回限りの買い切り決済です。" },
      { q: "必要なページだけ指定して解除できますか？", a: "はい。1-5, 12 のようにページ範囲を指定でき、後から追加解除しても二重課金されません。" },
    ],
  },
  de: {
    metaTitle: "Preise · Einmalige Guthabenpakete ohne Abo",
    metaDesc: "Transparente Einmalpakete ab $4.99. Erste 3 Seiten kostenlos testen, Guthaben verfällt nie.",
    eyebrow: "Einmaliges Guthaben · Kein Abo",
    h1: "Zahlen Sie nur für tatsächlich übersetzte Seiten.",
    sub: "Testen Sie die ersten 3 Seiten kostenlos ohne Konto. Guthaben verfällt nie und verlängert sich nicht automatisch.",
    rulesTitle: "Transparente Seitenabrechnung",
    rules: [
      { title: "Digitale Textseite", cost: "1 Pkt / Seite", desc: "Native PDFs, Tabellen, Verträge und technische Handbücher." },
      { title: "Scan / Bildtext-Seite", cost: "2 Pkt / Seite", desc: "Inkl. OCR, LaMa-Hintergrundrekonstruktion und Stempelschutz." },
      { title: "Leerseite", cost: "0 Pkt", desc: "Seiten ohne übersetzbaren Text werden automatisch kostenlos übersprungen." },
    ],
    faqTitle: "Häufige Fragen zur Abrechnung",
    faqs: [
      { q: "Verfällt Guthaben oder gibt es ein Abo?", a: "Nein. Alle Pakete sind Einmalzahlungen über Creem (Merchant of Record) ohne automatische Verlängerung." },
      { q: "Kann ich nur einzelne Seiten freischalten?", a: "Ja, geben Sie beliebige Seitenbereiche (z. B. 1-5, 12) an. Nachbuchungen werden nie doppelt berechnet." },
    ],
  },
};

export async function generateMetadata({ params }: { params: Promise<{ locale: string }> }): Promise<Metadata> {
  const locale = normalizeLocale((await params).locale);
  const c = PAGE_COPY[locale];
  return { title: c.metaTitle, description: c.metaDesc, alternates: buildAlternates(locale, "/pricing") };
}

export default async function PricingPage({ params }: { params: Promise<{ locale: string }> }) {
  const locale = normalizeLocale((await params).locale);
  const m = getMessages(locale);
  const c = PAGE_COPY[locale];

  return (
    <div className="min-h-screen bg-white text-[#1d1d1f]">
      <SiteHeader locale={locale} messages={m} currentSubPath="/pricing" />
      <main>
        <section className="bg-gradient-to-b from-white to-[#f5f5f7] pb-16 pt-14 text-center">
          <div className="mx-auto max-w-[1080px] px-6">
            <div className="mb-3 text-[13px] font-medium tracking-[-0.01em] text-[#0071e3]">{c.eyebrow}</div>
            <h1 className="mx-auto max-w-[760px] text-[clamp(32px,4.5vw,52px)] font-semibold leading-[1.08] tracking-[-0.035em] text-[#1d1d1f]">
              {c.h1}
            </h1>
            <p className="mx-auto mt-3.5 mb-12 max-w-[600px] text-[17px] leading-[1.5] text-[#6e6e73]">{c.sub}</p>
            <PricingCards locale={locale} />
          </div>
        </section>

        <section className="bg-white py-16">
          <div className="mx-auto max-w-[1040px] px-6">
            <h2 className="mb-8 text-center text-[28px] font-bold tracking-tight">{c.rulesTitle}</h2>
            <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
              {c.rules.map((r) => (
                <div key={r.title} className="rounded-3xl border border-black/[0.08] bg-[#f5f5f7]/60 p-6">
                  <div className="text-[12px] font-bold text-[#0071e3]">{r.cost}</div>
                  <div className="mt-1 text-[17px] font-bold text-[#1d1d1f]">{r.title}</div>
                  <p className="mt-2 text-[13.5px] leading-relaxed text-[#6e6e73]">{r.desc}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        <section className="bg-[#f5f5f7] py-16">
          <div className="mx-auto max-w-[760px] px-6">
            <h2 className="mb-6 text-center text-[26px] font-bold tracking-tight">{c.faqTitle}</h2>
            <div className="space-y-3">
              {c.faqs.map((f) => (
                <div key={f.q} className="rounded-2xl border border-black/[0.08] bg-white p-5">
                  <div className="text-[15.5px] font-bold text-[#1d1d1f]">{f.q}</div>
                  <p className="mt-1.5 text-[14px] leading-relaxed text-[#6e6e73]">{f.a}</p>
                </div>
              ))}
            </div>
            <div className="mt-8 flex justify-center gap-6 text-[13px] font-medium text-[#0071e3]">
              <Link href={localePath(locale, "/terms")} className="hover:underline">Terms</Link>
              <Link href={localePath(locale, "/privacy")} className="hover:underline">Privacy</Link>
              <Link href={localePath(locale, "/refund")} className="hover:underline">Refund Policy</Link>
            </div>
          </div>
        </section>
      </main>
      <SiteFooter locale={locale} messages={m} />
    </div>
  );
}
