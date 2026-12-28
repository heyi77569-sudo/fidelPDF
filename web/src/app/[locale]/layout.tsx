import { notFound } from "next/navigation";
import { LocaleLangSync } from "@/components/LocaleLangSync";
import { LOCALES, LOCALE_META, isLocale } from "@/lib/i18n";

export function generateStaticParams() {
  return LOCALES.map((locale) => ({ locale }));
}

export default async function LocaleLayout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ locale: string }>;
}) {
  const { locale } = await params;
  if (!isLocale(locale)) notFound();
  const htmlLang = LOCALE_META[locale].htmlLang;
  return (
    <div lang={htmlLang}>
      <LocaleLangSync htmlLang={htmlLang} />
      {children}
    </div>
  );
}
