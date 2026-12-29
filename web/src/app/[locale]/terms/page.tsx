import type { Metadata } from "next";
import { LEGAL_DOCS, LegalDocPage } from "@/components/marketing/LegalDocPage";
import { buildAlternates, normalizeLocale } from "@/lib/i18n";

export async function generateMetadata({ params }: { params: Promise<{ locale: string }> }): Promise<Metadata> {
  const locale = normalizeLocale((await params).locale);
  const doc = LEGAL_DOCS.terms[locale === "zh" ? "zh" : "en"];
  return { title: doc.title, description: doc.intro, alternates: buildAlternates(locale, "/terms") };
}

export default async function TermsPage({ params }: { params: Promise<{ locale: string }> }) {
  return <LegalDocPage locale={normalizeLocale((await params).locale)} kind="terms" />;
}
