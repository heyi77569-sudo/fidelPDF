import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { MacHeroStage, MacSplitGallery } from "@/components/marketing/MacShowcase";
import { QuickUploadAction } from "@/components/marketing/QuickUploadAction";
import { SiteFooter } from "@/components/marketing/SiteFooter";
import { SiteHeader } from "@/components/marketing/SiteHeader";
import { ALL_SCENARIOS, getScenarioBySlug } from "@/content/seo";
import { LOCALES, buildAlternates, localePath, normalizeLocale } from "@/lib/i18n";
import { getMessages } from "@/messages";

export function generateStaticParams() {
  const out: { locale: string; slug: string }[] = [];
  for (const locale of LOCALES) {
    for (const sc of ALL_SCENARIOS) out.push({ locale, slug: sc.slug });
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

  const sampleCases = sc.samples.map((s) => ({
    id: s.id,
    title: s.label[locale] || s.label.en,
    badge: copy.badge,
    subtitle: copy.subheadline,
    srcImg: s.srcImg,
    dstImg: s.dstImg,
  }));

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
    <div className="min-h-screen bg-white text-[#1d1d1f]">
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }} />
      <SiteHeader locale={locale} messages={m} currentSubPath={`/${sc.slug}`} />

      <main>
        {/* Apple Mac Hero */}
        <section className="bg-gradient-to-b from-white to-[#f5f5f7] pb-16 pt-14 text-center sm:pt-20">
          <div className="mx-auto max-w-[1180px] px-6">
            <div className="mb-3 text-[13px] font-semibold tracking-[0.02em] text-[#0071e3]">
              FidelPDF · {copy.badge}
            </div>
            <h1 className="mx-auto mb-4.5 max-w-[840px] text-[clamp(34px,5vw,56px)] font-bold leading-[1.08] tracking-[-0.035em] text-[#1d1d1f]">
              {copy.headline}
            </h1>
            <p className="mx-auto mb-7 max-w-[680px] text-[clamp(17px,1.9vw,21px)] leading-[1.48] text-[#6e6e73]">
              {copy.subheadline}
            </p>

            <div className="mb-4">
              <QuickUploadAction
                locale={locale}
                messages={m}
                primaryLabel={m.home.startFreeBtn}
                secondaryLabel={m.seoCommon.backHome}
                secondaryHref={localePath(locale, "/")}
                defaultPreset={sc.preset}
                defaultDstLang={sc.defaultTargetLang[locale]}
                defaultTranslateImages={sc.translateImagesDefault}
                sourceSlug={sc.slug}
              />
            </div>
            <div className="mb-11 text-[13px] text-[#6e6e73]">{m.seoCommon.uploadCta}</div>

            {sampleCases[0] && (
              <MacHeroStage
                locale={locale}
                item={sampleCases[0]}
                allItems={sampleCases}
                beforeLabel={m.seoCommon.beforeLabel}
                afterLabel={m.seoCommon.afterLabel}
                stageBtnLabel={m.seoCommon.dragToCompare}
              />
            )}
          </div>
        </section>

        {/* Real Samples Split Gallery */}
        <section id="examples" className="bg-white py-20">
          <div className="mx-auto max-w-[1180px] px-6">
            <div className="mx-auto mb-10 max-w-[720px] text-center">
              <h2 className="mb-2.5 text-[clamp(26px,3.8vw,40px)] font-bold tracking-[-0.03em]">{copy.title}</h2>
              <p className="text-[17px] text-[#6e6e73]">{m.seoCommon.dragToCompare}</p>
            </div>
            <MacSplitGallery
              locale={locale}
              items={sampleCases}
              beforeLabel={m.seoCommon.beforeLabel}
              afterLabel={m.seoCommon.afterLabel}
            />
          </div>
        </section>

        {/* Bento Feature Cards */}
        <section id="features" className="bg-[#f5f5f7] py-20">
          <div className="mx-auto max-w-[1180px] px-6">
            <div className="mx-auto mb-10 max-w-[720px] text-center">
              <h2 className="text-[clamp(26px,3.8vw,40px)] font-bold tracking-[-0.03em]">{m.seoCommon.whyFidelTitle}</h2>
            </div>
            <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
              {copy.painPoints.map((pt, idx) => (
                <div key={pt} className="rounded-[24px] border border-black/[0.08] bg-white p-7 shadow-[0_4px_24px_rgba(0,0,0,0.04)]">
                  <div className="mb-2 text-[12px] font-semibold uppercase tracking-[0.04em] text-[#0071e3]">
                    0{idx + 1} · {copy.badge}
                  </div>
                  <p className="text-[15.5px] leading-[1.6] text-[#1d1d1f]">{pt}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* Accordion FAQ */}
        <section id="faq" className="bg-white py-20">
          <div className="mx-auto max-w-[780px] px-6">
            <h2 className="mb-8 text-center text-[clamp(26px,3.6vw,38px)] font-bold tracking-[-0.03em]">
              {m.seoCommon.faqTitle}
            </h2>
            <div className="flex flex-col gap-3">
              {copy.faqs.map((item, idx) => (
                <details
                  key={item.q}
                  open={idx === 0}
                  className="group rounded-[18px] border border-black/[0.08] bg-[#f5f5f7]/60 px-6 py-4.5"
                >
                  <summary className="flex cursor-pointer list-none items-center justify-between text-[16px] font-semibold text-[#1d1d1f]">
                    <span>{item.q}</span>
                    <span className="ml-4 text-[20px] font-normal text-[#6e6e73] group-open:hidden">+</span>
                    <span className="ml-4 hidden text-[20px] font-normal text-[#6e6e73] group-open:inline">−</span>
                  </summary>
                  <p className="mt-3 text-[15px] leading-[1.65] text-[#6e6e73]">{item.a}</p>
                </details>
              ))}
            </div>
          </div>
        </section>

        {/* Other Scenarios + Final CTA */}
        <section className="bg-[#f5f5f7] py-16">
          <div className="mx-auto max-w-[1180px] px-6">
            <h2 className="mb-5 text-center text-[20px] font-bold tracking-tight">{m.seoCommon.otherScenarios}</h2>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {others.map((item) => (
                <Link
                  key={item.slug}
                  href={localePath(locale, `/${item.slug}`)}
                  className="rounded-[18px] border border-black/[0.08] bg-white p-4 transition hover:-translate-y-0.5 hover:border-[#0071e3]/40 hover:shadow-md"
                >
                  <div className="text-[11px] font-semibold tracking-wider text-[#0071e3]">{item.copy[locale].badge}</div>
                  <div className="mt-1 text-[14.5px] font-semibold text-[#1d1d1f]">{item.copy[locale].title}</div>
                </Link>
              ))}
            </div>
          </div>
        </section>
      </main>

      <SiteFooter locale={locale} messages={m} />
    </div>
  );
}
