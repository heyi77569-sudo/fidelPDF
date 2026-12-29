import Link from "next/link";
import { BrandLogo } from "@/components/BrandLogo";
import { ALL_SCENARIOS } from "@/content/seo";
import { LOCALES, LOCALE_META, localePath, type Locale } from "@/lib/i18n";
import type { SiteMessages } from "@/messages";

export function SiteFooter({ locale, messages }: { locale: Locale; messages: SiteMessages }) {
  return (
    <footer className="mt-20 border-t border-black/[0.08] bg-white py-12 text-[13px] text-[#6e6e73]">
      <div className="mx-auto grid max-w-[1180px] grid-cols-1 gap-8 px-6 md:grid-cols-4">
        <div className="space-y-3">
          <BrandLogo />
          <p className="text-[12.5px] leading-relaxed text-[#6e6e73]">{messages.brandTagline}</p>
          <p className="text-[11.5px] text-[#86868b]">© {new Date().getFullYear()} FidelPDF</p>
        </div>

        <div className="md:col-span-2">
          <div className="mb-3 text-[12px] font-bold uppercase tracking-wider text-[#1d1d1f]">
            {messages.nav.scenarios}
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {ALL_SCENARIOS.map((sc) => (
              <Link
                key={sc.slug}
                href={localePath(locale, `/${sc.slug}`)}
                className="transition hover:text-[#0071e3]"
              >
                {sc.copy[locale].title}
              </Link>
            ))}
          </div>
        </div>

        <div>
          <div className="mb-3 text-[12px] font-bold uppercase tracking-wider text-[#1d1d1f]">
            {locale === "zh" ? "价格与合规" : "Legal & Pricing"}
          </div>
          <div className="mb-5 flex flex-col gap-2">
            <Link href={localePath(locale, "/pricing")} className="transition hover:text-[#0071e3]">
              {locale === "zh" ? "点数包定价" : "Pricing"}
            </Link>
            <Link href={localePath(locale, "/terms")} className="transition hover:text-[#0071e3]">
              {locale === "zh" ? "服务条款" : "Terms of Service"}
            </Link>
            <Link href={localePath(locale, "/privacy")} className="transition hover:text-[#0071e3]">
              {locale === "zh" ? "隐私政策（24h 销毁）" : "Privacy Policy"}
            </Link>
            <Link href={localePath(locale, "/refund")} className="transition hover:text-[#0071e3]">
              {locale === "zh" ? "退款政策" : "Refund Policy"}
            </Link>
          </div>
          <div className="mb-2 text-[12px] font-bold uppercase tracking-wider text-[#1d1d1f]">
            Languages
          </div>
          <div className="flex flex-wrap gap-3">
            {LOCALES.map((loc) => (
              <Link key={loc} href={localePath(loc, "/")} className="transition hover:text-[#0071e3]">
                {LOCALE_META[loc].label}
              </Link>
            ))}
          </div>
        </div>
      </div>
    </footer>
  );
}
