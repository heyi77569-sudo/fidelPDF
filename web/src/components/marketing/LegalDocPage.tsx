import Link from "next/link";
import { SiteFooter } from "@/components/marketing/SiteFooter";
import { SiteHeader } from "@/components/marketing/SiteHeader";
import { localePath, type Locale } from "@/lib/i18n";
import { getMessages } from "@/messages";

export type LegalKind = "terms" | "privacy" | "refund";

interface LegalContent {
  title: string;
  updated: string;
  intro: string;
  sections: { heading: string; body: string }[];
}

export const LEGAL_DOCS: Record<LegalKind, Record<"en" | "zh", LegalContent>> = {
  terms: {
    en: {
      title: "Terms of Service",
      updated: "Effective Date: December 29, 2026",
      intro: "By accessing or using FidelPDF, you agree to these Terms of Service governing our layout-preserving PDF translation workspace and pay-as-you-go credit packs.",
      sections: [
        { heading: "1. Service & Credit Model", body: "FidelPDF sells one-time prepaid credit packs ($4.99 / 15 credits, $14.99 / 80 credits, $49 / 350 credits). Credits never expire and never auto-renew. Vector pages cost 1 credit, scanned/image-text pages cost 2 credits, and blank pages cost 0 credits. Guest previews of the first 3 pages carry a preview watermark and require no account." },
        { heading: "2. Payments & Merchant of Record", body: "All commercial transactions, global VAT/sales tax collection, and invoice issuance are handled by Creem (Merchant of Record). Pricing is shown in USD prior to checkout." },
        { heading: "3. User Content & Ownership", body: "You retain 100% ownership of all uploaded PDFs and translated outputs. You confirm you have the right to process submitted documents and will not upload unlawful content or attempt to bypass rate limits or security controls." },
        { heading: "4. Availability & Liability", body: "Automated AI translation should be reviewed before legal, medical, or regulatory filing. Our liability is limited to the fees paid for the affected order." },
      ],
    },
    zh: {
      title: "服务条款（Terms of Service）",
      updated: "生效日期：2026 年 12 月 29 日",
      intro: "使用 FidelPDF 高保真版式 PDF 翻译工作台及按需点数包服务，即表示您同意以下服务条款。",
      sections: [
        { heading: "1. 服务与按需计费规则", body: "FidelPDF 仅提供一次性买断点数包（$4.99 / 15 点、$14.99 / 80 点、$49 / 350 点），永久有效且无自动续费。纯文字矢量页 1 点/页、扫描或图内字翻译页 2 点/页、空白页 0 点。免登录游客可免费体验前 3 页带水印高清预览。" },
        { heading: "2. 支付与税务合规（Merchant of Record）", body: "所有收款、全球 VAT/销售税代扣代缴及正规发票由官方合作方 Creem（Merchant of Record）处理，结账前明确展示最终美元总价。" },
        { heading: "3. 文档所有权与合规使用", body: "您对上传的原始 PDF 与生成的译文保留 100% 所有权；您须确保有权处理所提交文档，且不得滥用接口、绕过限流或上传违法违规内容。" },
        { heading: "4. 免责与责任上限", body: "AI 译文在用于正式法律、医疗或金融申报前建议经人工核验（可通过实时画布精修）。在适用法律允许范围内，平台最高赔偿责任以受影响订单实付金额为限。" },
      ],
    },
  },
  privacy: {
    en: {
      title: "Privacy Policy",
      updated: "Effective Date: December 29, 2026",
      intro: "FidelPDF is engineered around strict data minimization and automatic 24-hour physical file shredding.",
      sections: [
        { heading: "1. 24-Hour Physical File Shredding", body: "Uploaded PDFs, intermediate page renders, and exported files are automatically and permanently deleted from storage 24 hours after upload. You can also trigger immediate deletion at any time from your workspace." },
        { heading: "2. Zero Model Training Guarantee", body: "Your private documents are never used to train foundation models. Document content is processed solely to perform OCR, layout preservation, and translation for your active job." },
        { heading: "3. Account & Billing Records", body: "We store your email address, immutable credit ledger entries, and Creem order identifiers solely to manage your balance, receipts, and abuse prevention. Payment card numbers never touch FidelPDF servers." },
        { heading: "4. Contact & Data Requests", body: "To request account deletion or privacy inquiries, email support@fidelpdf.com." },
      ],
    },
    zh: {
      title: "隐私政策（Privacy Policy）",
      updated: "生效日期：2026 年 12 月 29 日",
      intro: "FidelPDF 秉持数据最小化原则，默认执行 24 小时自动物理级文件销毁。",
      sections: [
        { heading: "1. 24 小时物理级自动销毁", body: "所有上传的原始 PDF、中间渲染图片及导出文件在上传满 24 小时后自动从存储介质中永久物理删除；您也可在工作台随时点击一键立即销毁。" },
        { heading: "2. 严禁用于模型训练", body: "您的私密文档绝不用于任何通用大模型训练，仅在当前翻译任务周期内用于版式解析、OCR 与翻译推理。" },
        { heading: "3. 账号与账单留存", body: "我们仅留存邮箱地址、不可篡改点数流水与 Creem 订单号用于余额核对与发票服务；银行卡等敏感支付信息全程由 Creem 托管，不经过 FidelPDF 服务器。" },
        { heading: "4. 数据删除与联系", body: "如需彻底注销账号或咨询隐私合规事宜，请联系 support@fidelpdf.com。" },
      ],
    },
  },
  refund: {
    en: {
      title: "Refund Policy",
      updated: "Effective Date: December 29, 2026",
      intro: "We want every credit pack purchase to feel completely risk-free. All refunds are processed via our Merchant of Record, Creem.",
      sections: [
        { heading: "1. Automatic Credit Refund for Failed Pages", body: "If any unlocked page fails to translate due to an engine or model error, its credits are automatically refunded back to your account balance with an auditable ledger entry." },
        { heading: "2. 14-Day Full Refund on Unused Packs", body: "If you purchased a credit pack and have not consumed any credits from that order, you may request a 100% full refund within 14 calendar days of purchase — no questions asked." },
        { heading: "3. Partially Used Packs & Quality Issues", body: "If a severe layout defect occurs on a translated document, email support@fidelpdf.com within 14 days with your order ID and job ID; we will restore credits or issue a prorated refund via Creem." },
        { heading: "4. How to Request a Refund", body: "Send your account email and Creem order ID to support@fidelpdf.com. Approved refunds are typically returned to your original payment method within 5–10 business days." },
      ],
    },
    zh: {
      title: "退款政策（Refund Policy）",
      updated: "生效日期：2026 年 12 月 29 日",
      intro: "FidelPDF 所有商业支付与退款均通过官方 Merchant of Record 合作方 Creem 透明处理。",
      sections: [
        { heading: "1. 翻译失败页自动退点", body: "如已解锁页面因系统或模型异常导致翻译失败，系统会自动将该页对应点数原路退还至账户余额，并在账单流水中留下完整凭证。" },
        { heading: "2. 未使用点数包 14 天无理由全额退款", body: "购买点数包后 14 个自然日内，若该订单对应点数尚未使用，可联系客服申请 100% 原路全额退款。" },
        { heading: "3. 严重排版异常赔付", body: "如您对已解锁文档的版式还原结果存在严重质量问题，请在购买后 14 天内携带订单号与任务 ID 联系 support@fidelpdf.com，我们将优先补发点数或通过 Creem 办理按比例退款。" },
        { heading: "4. 退款申请方式", body: "发送您的注册邮箱与 Creem 订单号至 support@fidelpdf.com，审核通过后一般 5–10 个工作日原路退回支付账户。" },
      ],
    },
  },
};

export function LegalDocPage({ locale, kind }: { locale: Locale; kind: LegalKind }) {
  const m = getMessages(locale);
  const doc = LEGAL_DOCS[kind][locale === "zh" ? "zh" : "en"];

  return (
    <div className="min-h-screen bg-white text-[#1d1d1f]">
      <SiteHeader locale={locale} messages={m} currentSubPath={`/${kind}`} />
      <main className="mx-auto max-w-[820px] px-6 py-14">
        <div className="text-[12px] font-semibold uppercase tracking-wider text-[#0071e3]">FidelPDF Legal</div>
        <h1 className="mt-2 text-[34px] font-extrabold tracking-tight">{doc.title}</h1>
        <p className="mt-1 text-[13px] text-[#86868b]">{doc.updated}</p>
        <p className="mt-5 text-[15px] leading-relaxed text-[#424245]">{doc.intro}</p>

        <div className="mt-8 space-y-6">
          {doc.sections.map((s) => (
            <section key={s.heading} className="rounded-2xl border border-black/[0.08] bg-[#f5f5f7]/60 p-6">
              <h2 className="text-[17px] font-bold text-[#1d1d1f]">{s.heading}</h2>
              <p className="mt-2 text-[14.5px] leading-relaxed text-[#424245]">{s.body}</p>
            </section>
          ))}
        </div>

        <div className="mt-10 flex flex-wrap gap-5 border-t border-black/[0.08] pt-6 text-[13px] font-medium text-[#0071e3]">
          <Link href={localePath(locale, "/pricing")} className="hover:underline">Pricing</Link>
          <Link href={localePath(locale, "/terms")} className="hover:underline">Terms</Link>
          <Link href={localePath(locale, "/privacy")} className="hover:underline">Privacy</Link>
          <Link href={localePath(locale, "/refund")} className="hover:underline">Refund Policy</Link>
        </div>
      </main>
      <SiteFooter locale={locale} messages={m} />
    </div>
  );
}
