import type { Metadata } from "next";
import { MacHeroStage, MacSplitGallery, type GalleryCategoryTab, type HeroStageTab } from "@/components/marketing/MacShowcase";
import { QuickUploadAction } from "@/components/marketing/QuickUploadAction";
import { TrustStrip, VsComparisonSection, WorkflowStepsSection } from "@/components/marketing/SeoCroSections";
import { SiteFooter } from "@/components/marketing/SiteFooter";
import { SiteHeader } from "@/components/marketing/SiteHeader";
import type { ScenarioCategory } from "@/content/seo";
import {
  getScenarioCategory,
  loadHeroFeaturedScenarios,
  loadPublishedScenarios,
  resolveSampleForLocale,
} from "@/lib/contentStore";
import { buildAlternates, localePath, normalizeLocale } from "@/lib/i18n";
import { getMarketingCroCopy } from "@/lib/marketingCopy";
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
  const cro = getMarketingCroCopy(locale);

  const scenarios = await loadPublishedScenarios();
  const showcaseItems = scenarios.map((sc) => {
    const sample = sc.samples[0];
    const resolved = sample ? resolveSampleForLocale(sample, locale) : null;
    return {
      id: sc.slug,
      title: sc.copy[locale].title,
      badge: sc.copy[locale].badge,
      subtitle: sc.copy[locale].subheadline,
      category: getScenarioCategory(sc.slug),
      langPair: resolved?.langPair || "",
      srcImg: resolved?.srcImg || "",
      dstImg: resolved?.dstImg || "",
      href: localePath(locale, `/${sc.slug}`),
    };
  });

  const featuredScenarios = await loadHeroFeaturedScenarios();
  const heroTabs: HeroStageTab[] = [];
  const modalItems = [...showcaseItems];

  const pageLabel = (num: string | number) =>
    locale === "zh" ? `第 ${num} 页` : locale === "ja" ? `P${num}` : locale === "de" ? `Seite ${num}` : `Page ${num}`;

  for (const sc of featuredScenarios) {
    const found = showcaseItems.find((it) => it.id === sc.slug);
    if (!found) continue;
    let variants: HeroStageTab["variants"];
    if (sc.slug === "translate-brochure" && sc.samples.length >= 4) {
      const yushiPages: Array<{ idx: number; num: number }> = [
        { idx: 0, num: 5 },
        { idx: 1, num: 1 },
        { idx: 2, num: 2 },
        { idx: 3, num: 9 },
      ];
      variants = yushiPages.map(({ idx, num }) => {
        const resolved = resolveSampleForLocale(sc.samples[idx], locale);
        const item =
          idx === 0
            ? { ...found, title: resolved.label }
            : {
                ...found,
                id: `${sc.slug}-p${num}`,
                title: resolved.label,
                langPair: resolved.langPair,
                srcImg: resolved.srcImg,
                dstImg: resolved.dstImg,
              };
        if (idx > 0) modalItems.push(item);
        return { label: pageLabel(num), item };
      });
    } else if (sc.slug === "translate-large-pdf" && sc.samples.length >= 2) {
      const p06 = resolveSampleForLocale(sc.samples[0], locale);
      const p05 = resolveSampleForLocale(sc.samples[1], locale);
      const p05Item = {
        ...found,
        id: `${sc.slug}-p6`,
        title: p05.label,
        langPair: p05.langPair,
        srcImg: p05.srcImg,
        dstImg: p05.dstImg,
      };
      modalItems.push(p05Item);
      variants = [
        { label: pageLabel("06"), item: { ...found, title: p06.label } },
        { label: pageLabel("05"), item: p05Item },
      ];
    } else if (sc.slug === "translate-technical-manual" && sc.samples.length >= 2) {
      const p14 = resolveSampleForLocale(sc.samples[0], locale);
      const p15 = resolveSampleForLocale(sc.samples[1], locale);
      const p15Item = {
        ...found,
        id: `${sc.slug}-p15`,
        title: p15.label,
        langPair: p15.langPair,
        srcImg: p15.srcImg,
        dstImg: p15.dstImg,
      };
      modalItems.push(p15Item);
      variants = [
        { label: pageLabel(14), item: { ...found, title: p14.label } },
        { label: pageLabel(15), item: p15Item },
      ];
    }
    heroTabs.push({
      id: sc.slug,
      label: cro.heroTabs[sc.slug] || sc.copy[locale].title,
      item: found,
      variants,
    });
  }

  const categoryOrder: ScenarioCategory[] = ["all", "brochure", "manual", "finance", "certificate", "legal_med"];
  const galleryCategories: GalleryCategoryTab[] = categoryOrder.map((id) => ({
    id,
    label: cro.galleryFilters[id],
  }));

  const mergedFaqs = [...m.home.faqs, cro.universalFaqs[0], cro.universalFaqs[1]];
  const faqJsonLd = {
    "@context": "https://schema.org",
    "@type": "FAQPage",
    mainEntity: mergedFaqs.map((f) => ({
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
        {/* Apple Mac Style Hero with 1-Click Direct Upload & 4-Scenario Switcher */}
        <section className="bg-gradient-to-b from-white to-[#f5f5f7] pb-16 pt-14 text-center sm:pt-20">
          <div className="mx-auto max-w-[1180px] px-6">
            <div className="mb-3.5 text-[13px] font-semibold tracking-[0.02em] text-[#0071e3]">
              FidelPDF · {m.brandTagline}
            </div>
            <h1 className="mx-auto mb-4.5 max-w-[880px] text-[clamp(36px,5.2vw,58px)] font-bold leading-[1.08] tracking-[-0.035em] text-[#1d1d1f]">
              {m.home.title}
            </h1>
            <p className="mx-auto mb-7 max-w-[700px] text-[clamp(17px,1.9vw,21px)] font-normal leading-[1.48] text-[#6e6e73]">
              {m.home.subtitle}
            </p>

            <div className="mb-3.5">
              <QuickUploadAction
                locale={locale}
                messages={m}
                primaryLabel={m.home.startFreeBtn}
                secondaryLabel={m.home.sampleBtn}
                secondaryHref="#scenarios"
                enableWindowDrop
              />
            </div>
            <div className="mb-9 text-[13px] text-[#6e6e73]">{m.home.uploadSub}</div>

            {heroTabs[0] && (
              <MacHeroStage
                locale={locale}
                item={heroTabs[0].item}
                tabs={heroTabs}
                allItems={modalItems}
                beforeLabel={m.seoCommon.beforeLabel}
                afterLabel={m.seoCommon.afterLabel}
              />
            )}
          </div>
        </section>

        <TrustStrip locale={locale} />

        {/* Filterable Showcase Gallery (8 Real Scenarios by Category) */}
        <section id="scenarios" className="bg-white py-20 sm:py-24">
          <div className="mx-auto max-w-[1180px] px-6">
            <div className="mx-auto mb-10 max-w-[720px] text-center">
              <h2 className="mb-3 text-[clamp(28px,4vw,44px)] font-bold leading-[1.12] tracking-[-0.03em]">
                {m.home.scenariosTitle}
              </h2>
              <p className="text-[18px] text-[#6e6e73]">{m.home.scenariosSub}</p>
            </div>

            <MacSplitGallery
              locale={locale}
              items={showcaseItems}
              categories={galleryCategories}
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

        <VsComparisonSection locale={locale} />
        <WorkflowStepsSection locale={locale} />

        {/* Accordion FAQ */}
        <section id="faq" className="bg-white py-20">
          <div className="mx-auto max-w-[780px] px-6">
            <h2 className="mb-9 text-center text-[clamp(28px,3.8vw,40px)] font-bold tracking-[-0.03em]">
              {m.home.faqTitle}
            </h2>
            <div className="flex flex-col gap-3">
              {mergedFaqs.map((item, idx) => (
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

        {/* Bottom CTA */}
        <section className="bg-[#f5f5f7] py-20 text-center">
          <div className="mx-auto max-w-[720px] px-6">
            <h2 className="mb-3 text-[clamp(28px,3.8vw,40px)] font-bold tracking-[-0.03em] text-[#1d1d1f]">
              {m.home.ctaTitle}
            </h2>
            <p className="mb-7 text-[17px] text-[#6e6e73]">{m.home.ctaSub}</p>
            <QuickUploadAction locale={locale} messages={m} primaryLabel={m.home.startFreeBtn} />
          </div>
        </section>
      </main>

      <SiteFooter locale={locale} messages={m} />
    </div>
  );
}
