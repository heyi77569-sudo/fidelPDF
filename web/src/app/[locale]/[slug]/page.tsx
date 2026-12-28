import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { CheckCircle2 } from "lucide-react";
import { BeforeAfterSlider } from "@/components/marketing/BeforeAfterSlider";
import { InstantUploadCard } from "@/components/marketing/InstantUploadCard";
import { SiteFooter } from "@/components/marketing/SiteFooter";
import { SiteHeader } from "@/components/marketing/SiteHeader";
import { ALL_SCENARIOS, getScenarioBySlug } from "@/content/seo";
import { LOCALES, buildAlternates, localePath, normalizeLocale } from "@/lib/i18n";
import { getMessages } from "@/messages";

export function generateStaticParams() {
  const out: { locale: string; slug: string }[] = [];
  for (const locale of LOCALES) {
    for (const sc of ALL_SCENARIOS) {
      out.push({ locale, slug: sc.slug });
    }
  }
  return out;
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ locale: string; slug: string }>;
}): Promise<Metadata> {
  const p = await params;
  const locale = normalizeLocale(p.locale);
  const sc = getScenarioBySlug(p.slug);
  if (!sc) return {};
  const copy = sc.copy[locale];
  return {
    title: copy.metaTitle,
    description: copy.metaDescription,
    alternates: buildAlternates(locale, `/${sc.slug}`),
    openGraph: {
      title: copy.metaTitle,
      description: copy.metaDescription,
      type: "website",
      images: sc.samples[0]?.dstImg ? [{ url: sc.samples[0].dstImg }] : undefined,
    },
  };
}

export default async function ScenarioSeoPage({
  params,
}: {
  params: Promise<{ locale: string; slug: string }>;
}) {
  const p = await params;
  const locale = normalizeLocale(p.locale);
  const sc = getScenarioBySlug(p.slug);
  if (!sc) notFound();

  const m = getMessages(locale);
  const copy = sc.copy[locale];
  const others = ALL_SCENARIOS.filter((item) => item.slug !== sc.slug);

  const jsonLd = [
    {
      "@context": "https://schema.org",
      "@type": "SoftwareApplication",
      name: `FidelPDF · ${copy.title}`,
      applicationCategory: "BusinessApplication",
      operatingSystem: "Web",
      description: copy.metaDescription,
    },
    {
      "@context": "https://schema.org",
      "@type": "FAQPage",
      mainEntity: copy.faqs.map((f) => ({
        "@type": "Question",
        name: f.q,
        acceptedAnswer: { "@type": "Answer", text: f.a },
      })),
    },
  ];

  return (
    <div className="min-h-screen bg-[#f5f5f7] text-[#1d1d1f]">
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }} />
      <SiteHeader locale={locale} messages={m} currentSubPath={`/${sc.slug}`} />

      <main className="mx-auto max-w-[1180px] px-6 py-10 sm:py-14">
        <Link href={localePath(locale, "/")} className="text-[13px] font-semibold text-[#0071e3] hover:underline">
          {m.seoCommon.backHome}
        </Link>

        <section className="mt-5 text-center">
          <span className="inline-flex rounded-full border border-[#0071e3]/20 bg-[#0071e3]/[0.07] px-3.5 py-1 text-[11px] font-bold tracking-wider text-[#0071e3]">
            {copy.badge}
          </span>
          <h1 className="mx-auto mt-4 max-w-4xl text-[32px] font-extrabold leading-[1.12] tracking-tight sm:text-[46px]">
            {copy.headline}
          </h1>
          <p className="mx-auto mt-4 max-w-2xl text-[16px] leading-relaxed text-[#6e6e73]">{copy.subheadline}</p>
        </section>

        {/* Interactive Real Sample Comparison */}
        <section className="mt-10">
          <BeforeAfterSlider
            samples={sc.samples}
            locale={locale}
            beforeLabel={m.seoCommon.beforeLabel}
            afterLabel={m.seoCommon.afterLabel}
            dragHint={m.seoCommon.dragToCompare}
          />
        </section>

        {/* Zero-Login Scenario Upload Box */}
        <section className="mx-auto mt-10 max-w-3xl">
          <InstantUploadCard
            locale={locale}
            messages={m}
            defaultPreset={sc.preset}
            defaultDstLang={sc.defaultTargetLang[locale]}
            defaultTranslateImages={sc.translateImagesDefault}
            sourceSlug={sc.slug}
            headingOverride={m.seoCommon.tryThisScenario}
            subOverride={m.seoCommon.uploadCta}
          />
        </section>

        {/* Technical Differentiators */}
        <section className="mt-14 rounded-3xl border border-black/[0.07] bg-white p-7 sm:p-9">
          <h2 className="text-[22px] font-extrabold tracking-tight">{m.seoCommon.whyFidelTitle}</h2>
          <div className="mt-5 grid grid-cols-1 gap-4 md:grid-cols-3">
            {copy.painPoints.map((pt) => (
              <div key={pt} className="flex items-start gap-2.5 rounded-2xl bg-[#f5f5f7] p-4 text-[13.5px] leading-relaxed">
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#0fb978]" />
                <span>{pt}</span>
              </div>
            ))}
          </div>
        </section>

        {/* FAQ */}
        <section className="mt-12">
          <h2 className="mb-5 text-[22px] font-extrabold tracking-tight">{m.seoCommon.faqTitle}</h2>
          <div className="grid gap-3.5 md:grid-cols-2">
            {copy.faqs.map((item) => (
              <div key={item.q} className="rounded-2xl border border-black/[0.07] bg-white p-5">
                <h3 className="text-[15px] font-bold text-[#1d1d1f]">{item.q}</h3>
                <p className="mt-2 text-[13.5px] leading-relaxed text-[#6e6e73]">{item.a}</p>
              </div>
            ))}
          </div>
        </section>

        {/* Internal Linking Matrix */}
        <section className="mt-14">
          <h2 className="mb-4 text-[18px] font-bold tracking-tight">{m.seoCommon.otherScenarios}</h2>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {others.map((item) => (
              <Link
                key={item.slug}
                href={localePath(locale, `/${item.slug}`)}
                className="rounded-2xl border border-black/[0.07] bg-white p-4 transition hover:border-[#0071e3]/40 hover:shadow-md"
              >
                <div className="text-[10px] font-bold tracking-wider text-[#0071e3]">{item.copy[locale].badge}</div>
                <div className="mt-1 text-[14px] font-bold text-[#1d1d1f]">{item.copy[locale].title}</div>
              </Link>
            ))}
          </div>
        </section>
      </main>

      <SiteFooter locale={locale} messages={m} />
    </div>
  );
}
