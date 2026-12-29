"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { Globe, LogIn } from "lucide-react";
import { BrandLogo } from "@/components/BrandLogo";
import { LOCALES, LOCALE_META, localePath, type Locale } from "@/lib/i18n";
import type { SiteMessages } from "@/messages";

interface SiteHeaderProps {
  locale: Locale;
  messages: SiteMessages;
  currentSubPath?: string;
}

export function SiteHeader({ locale, messages, currentSubPath = "/" }: SiteHeaderProps) {
  const router = useRouter();
  return (
    <header className="sticky top-0 z-40 border-b border-black/[0.08] bg-white/80 backdrop-blur-xl">
      <div className="mx-auto flex h-14 max-w-[1180px] items-center justify-between gap-4 px-6">
        <Link href={localePath(locale, "/")} className="flex items-center">
          <BrandLogo />
        </Link>

        <nav className="hidden items-center gap-7 text-[13.5px] font-medium text-[#1d1d1f]/80 md:flex">
          <Link href={`${localePath(locale, "/")}#scenarios`} className="transition hover:text-[#0071e3]">
            {messages.nav.scenarios}
          </Link>
          <Link href={`${localePath(locale, "/")}#features`} className="transition hover:text-[#0071e3]">
            {messages.nav.features}
          </Link>
          <Link href={localePath(locale, "/pricing")} className="transition hover:text-[#0071e3]">
            {locale === "zh" ? "价格" : locale === "ja" ? "料金" : locale === "de" ? "Preise" : "Pricing"}
          </Link>
          <Link href={localePath(locale, "/app")} className="transition hover:text-[#0071e3]">
            {messages.nav.workbench}
          </Link>
        </nav>

        <div className="flex items-center gap-2">
          <select
            aria-label="Language"
            value={locale}
            onChange={(e) => router.push(localePath(e.target.value as Locale, currentSubPath))}
            className="h-8 rounded-full border border-black/10 bg-[#f5f5f7] px-2 text-[11.5px] font-semibold text-[#1d1d1f] sm:hidden"
          >
            {LOCALES.map((loc) => (
              <option key={loc} value={loc}>
                {LOCALE_META[loc].native}
              </option>
            ))}
          </select>

          <div className="hidden items-center gap-1 rounded-full border border-black/10 bg-[#f5f5f7] px-2 py-1 text-[11.5px] font-medium text-[#1d1d1f] sm:flex">
            <Globe className="h-3.5 w-3.5 text-[#6e6e73]" />
            {LOCALES.map((loc) => (
              <Link
                key={loc}
                href={localePath(loc, currentSubPath)}
                className={`rounded-full px-2 py-0.5 transition ${
                  loc === locale ? "bg-white font-semibold text-[#0071e3] shadow-xs" : "text-[#6e6e73] hover:text-[#1d1d1f]"
                }`}
              >
                {LOCALE_META[loc].native}
              </Link>
            ))}
          </div>

          <Link
            href={`${localePath(locale, "/app")}?signin=1`}
            aria-label={messages.nav.signIn}
            className="flex h-8 w-8 items-center justify-center rounded-full border border-black/10 text-[#1d1d1f] hover:bg-black/5 sm:hidden"
          >
            <LogIn className="h-3.5 w-3.5" />
          </Link>
          <Link
            href={`${localePath(locale, "/app")}?signin=1`}
            className="hidden rounded-full px-3.5 py-1.5 text-[13px] font-medium text-[#1d1d1f] transition hover:bg-black/5 sm:inline-flex"
          >
            {messages.nav.signIn}
          </Link>
          <Link
            href={localePath(locale, "/app")}
            className="inline-flex h-8 items-center rounded-full bg-[#0071e3] px-4 text-[13px] font-semibold text-white transition hover:bg-[#0077ed]"
          >
            {messages.nav.openApp}
          </Link>
        </div>
      </div>
    </header>
  );
}
