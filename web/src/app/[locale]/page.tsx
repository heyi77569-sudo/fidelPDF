import type { Metadata } from "next";
import { MacHeroStage, MacSplitGallery } from "@/components/marketing/MacShowcase";
import { QuickUploadAction } from "@/components/marketing/QuickUploadAction";
import { SiteFooter } from "@/components/marketing/SiteFooter";
import { SiteHeader } from "@/components/marketing/SiteHeader";
import { ALL_SCENARIOS } from "@/content/seo";
import { buildAlternates, localePath, normalizeLocale } from "@/lib/i18n";
import { getMessages } from "@/messages";

export async function generateMetadata({
  params,
}: {
  params: Promise<{ locale: string }>;
}): Promise<Metadata> {
  const locale = normalizeLocale((await params).locale);
  const m = getMessages(locale);
  return {
    title: `${m.brandTagline} · FidelPDF`,
    description: m.home.subtitle,
    alternates: buildAlternates(locale, "/"),
  };
}

export default async function HomePage({ params }: { params: Promise<{ locale: string }> }) {
  const locale = normalizeLocale((await params).locale);
  const m = getMessages(locale);

  const showcaseItems = ALL_SCENARIOS.map((sc) => ({
    id: sc.slug,
    title: sc.copy[locale].title,
    badge: sc.copy[locale].badge,
    subtitle: sc.copy[locale].subheadline,
    srcImg: sc.samples[0]?.srcImg || "",
    dstImg: sc.samples[0]?.dstImg || "",
    href: localePath(locale, `/${sc.slug}`),
  }));

  const heroItem = showcaseItems[0];
  const faqJsonLd = {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    mainEntity: m.home.faqs.map((f) => ({
      "@type": "Question",
      name: f.q,
      acceptedAnswer: { "@type": "Answer", text: f.a },
    })),
  };

  return (
    <div className="min-h-screen bg-white text-[#1d1d1f]">
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(faqJsonLd) }} />
      <SiteHeader locale={locale} messages={m} currentSubPath="/" />

      <main>
        {/* Apple Mac Style Hero */}
        <section className="bg-gradient-to-b from-white to-[#f5f5f7] pb-16 pt-16 text-center sm:pt-20">
          <div className="mx-auto max-w-[1180px] px-6">
            <div className="mb-3.5 text-[13px] font-semibold tracking-[0.02em] text-[#0071e3]">
              FidelPDF · {m.brandTagline}
            </div>
            <h1 className="mx-auto mb-4.5 max-w-[860px] text-[clamp(36px,5.2vw,58px)] font-bold leading-[1.08] tracking-[-0.035em] text-[#1d1d1f]">
              {m.home.title}
            </h1>
            <p className="mx-auto mb-7 max-w-[680px] text-[clamp(17px,1.9vw,21px)] font-normal leading-[1.48] text-[#6e6e73]">
              {m.home.subtitle}
            </p>

            <div className="mb-4">
              <QuickUploadAction
                locale={locale}
                messages={m}
                primaryLabel={m.home.startFreeBtn}
                secondaryLabel={m.home.scenariosTitle.split("·")[0].trim()}
                secondaryHref="#scenarios"
              />
            </div>
            <div className="mb-11 text-[13px] text-[#6e6e73]">{m.home.uploadSub}</div>

            {heroItem && (
              <MacHeroStage
                locale={locale}
                item={heroItem}
                allItems={showcaseItems}
                beforeLabel={m.seoCommon.beforeLabel}
                afterLabel={m.seoCommon.afterLabel}
                stageBtnLabel={m.seoCommon.dragToCompare}
              />
            )}
          </div>
        </section>

        {/* Pure White Showcase Gallery (8 Real Scenarios with 50/50 Split Thumbs) */}
        <section id="scenarios" className="bg-white py-20 sm:py-24">
          <div className="mx-auto max-w-[1180px] px-6">
            <div className="mx-auto mb-11 max-w-[720px] text-center">
              <h2 className="mb-3 text-[clamp(28px,4vw,44px)] font-bold leading-[1.12] tracking-[-0.03em]">
                {m.home.scenariosTitle}
              </h2>
              <p className="text-[18px] text-[#6e6e73]">{m.home.scenariosSub}</p>
            </div>

            <MacSplitGallery
              locale={locale}
              items={showcaseItems}
              beforeLabel={m.seoCommon.beforeLabel}
              afterLabel={m.seoCommon.afterLabel}
              viewPageLabel={m.home.viewCase}
            />
          </div>
        </section>

        {/* Apple Asymmetric Bento Grid (2+1 & 1+2) */}
        <section id="features" className="bg-[#f5f5f7] py-20 sm:py-24">
          <div className="mx-auto max-w-[1180px] px-6">
            <div className="mx-auto mb-11 max-w-[720px] text-center">
              <h2 className="mb-3 text-[clamp(28px,4vw,44px)] font-bold leading-[1.12] tracking-[-0.03em]">
                {m.home.pillarsTitle}
              </h2>
              <p className="text-[18px] text-[#6e6e73]">{m.home.pillarsSub}</p>
            </div>

            <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
              {m.home.pillars.map((p, idx) => {
                const isWide = idx === 0 || idx === 3;
                return (
                  <div
                    key={p.title}
                    className={`rounded-[24px] border border-black/[0.08] bg-white p-7 shadow-[0_4px_24px_rgba(0,0,0,0.04)] sm:p-8 ${
                      isWide ? "lg:col-span-2" : ""
                    }`}
                  >
                    <div className="mb-2.5 text-[12px] font-semibold uppercase tracking-[0.04em] text-[#0071e3]">
                      0{idx + 1} · FIDELPDF ENGINE
                    </div>
                    <h3 className="mb-2.5 text-[22px] font-semibold tracking-[-0.02em] text-[#1d1d1f]">{p.title}</h3>
                    <p className="text-[15px] leading-[1.6] text-[#6e6e73]">{p.desc}</p>
                  </div>
                );
              })}
            </div>
          </div>
        </section>

        {/* Accordion FAQ */}
        <section id="faq" className="bg-white py-20">
          <div className="mx-auto max-w-[780px] px-6">
            <h2 className="mb-9 text-center text-[clamp(28px,3.8vw,40px)] font-bold tracking-[-0.03em]">
              {m.home.faqTitle}
            </h2>
            <div className="flex flex-col gap-3">
              {m.home.faqs.map((item, idx) => (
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

        {/* Final Apple CTA */}
        <section className="bg-[#f5f5f7] py-20 text-center">
          <div className="mx-auto max-w-[720px] px-6">
            <h2 className="mb-3 text-[clamp(28px,4vw,42px)] font-bold tracking-[-0.03em]">{m.home.ctaTitle}</h2>
            <p className="mb-7 text-[18px] text-[#6e6e73]">{m.home.ctaSub}</p>
            <QuickUploadAction locale={locale} messages={m} primaryLabel={m.home.startFreeBtn} />
          </div>
        </section>
      </main>

      <SiteFooter locale={locale} messages={m} />
    </div>
  );
}
