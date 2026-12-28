import type { Metadata } from "next";
import Link from "next/link";
import { CheckCircle2, Layers, ShieldCheck, Sparkles, Zap } from "lucide-react";
import { InstantUploadCard } from "@/components/marketing/InstantUploadCard";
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

const PILLAR_ICONS = [ShieldCheck, Zap, Layers, Sparkles];

export default async function HomePage({ params }: { params: Promise<{ locale: string }> }) {
  const locale = normalizeLocale((await params).locale);
  const m = getMessages(locale);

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
    <div className="min-h-screen bg-[#f5f5f7] text-[#1d1d1f]">
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(faqJsonLd) }} />
      <SiteHeader locale={locale} messages={m} currentSubPath="/" />

      <main className="mx-auto max-w-[1180px] px-6">
        {/* Hero + Zero-Login Upload */}
        <section className="pb-12 pt-14 text-center sm:pt-20">
          <div className="inline-flex items-center gap-2 rounded-full border border-[#0071e3]/20 bg-[#0071e3]/[0.07] px-3.5 py-1 text-[11.5px] font-bold tracking-wide text-[#0071e3]">
            {m.home.eyebrow}
          </div>
          <h1 className="mx-auto mt-5 max-w-4xl text-[36px] font-extrabold leading-[1.1] tracking-tight text-[#1d1d1f] sm:text-[52px]">
            {m.home.title}
          </h1>
          <p className="mx-auto mt-5 max-w-2xl text-[16.5px] leading-relaxed text-[#6e6e73] sm:text-[18px]">
            {m.home.subtitle}
          </p>

          <div className="mx-auto mt-9 max-w-3xl">
            <InstantUploadCard locale={locale} messages={m} />
          </div>
        </section>

        {/* 4 Core Pillars */}
        <section id="features" className="py-14">
          <div className="mb-9 text-center">
            <h2 className="text-[28px] font-extrabold tracking-tight sm:text-[34px]">{m.home.pillarsTitle}</h2>
            <p className="mx-auto mt-2.5 max-w-2xl text-[15px] text-[#6e6e73]">{m.home.pillarsSub}</p>
          </div>
          <div className="grid grid-cols-1 gap-5 md:grid-cols-2 lg:grid-cols-4">
            {m.home.pillars.map((p, idx) => {
              const Icon = PILLAR_ICONS[idx % PILLAR_ICONS.length];
              return (
                <div
                  key={p.title}
                  className="rounded-3xl border border-black/[0.07] bg-white p-6 shadow-[0_4px_24px_rgba(0,0,0,0.04)]"
                >
                  <div className="mb-4 flex h-10 w-10 items-center justify-center rounded-2xl bg-[#0071e3]/10 text-[#0071e3]">
                    <Icon className="h-5 w-5" />
                  </div>
                  <h3 className="text-[16px] font-bold text-[#1d1d1f]">{p.title}</h3>
                  <p className="mt-2 text-[13.5px] leading-relaxed text-[#6e6e73]">{p.desc}</p>
                </div>
              );
            })}
          </div>
        </section>

        {/* 8 SEO Scenario Matrix */}
        <section id="scenarios" className="py-14">
          <div className="mb-9 text-center">
            <h2 className="text-[28px] font-extrabold tracking-tight sm:text-[34px]">{m.home.scenariosTitle}</h2>
            <p className="mx-auto mt-2.5 max-w-2xl text-[15px] text-[#6e6e73]">{m.home.scenariosSub}</p>
          </div>
          <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-4">
            {ALL_SCENARIOS.map((sc) => {
              const copy = sc.copy[locale];
              const thumb = sc.samples[0]?.dstImg;
              return (
                <Link
                  key={sc.slug}
                  href={localePath(locale, `/${sc.slug}`)}
                  className="group flex flex-col overflow-hidden rounded-3xl border border-black/[0.07] bg-white shadow-[0_4px_24px_rgba(0,0,0,0.04)] transition hover:-translate-y-0.5 hover:border-[#0071e3]/35 hover:shadow-[0_14px_34px_rgba(0,0,0,0.08)]"
                >
                  {thumb && (
                    <div className="h-44 overflow-hidden border-b border-black/[0.06] bg-[#f5f5f7]">
                      <img
                        src={thumb}
                        alt={copy.title}
                        className="h-full w-full object-cover object-top transition duration-300 group-hover:scale-[1.03]"
                        loading="lazy"
                      />
                    </div>
                  )}
                  <div className="flex flex-1 flex-col p-5">
                    <span className="text-[10.5px] font-bold tracking-wider text-[#0071e3]">{copy.badge}</span>
                    <h3 className="mt-1.5 text-[15.5px] font-bold text-[#1d1d1f]">{copy.title}</h3>
                    <p className="mt-2 flex-1 text-[12.5px] leading-relaxed text-[#6e6e73] line-clamp-3">
                      {copy.subheadline}
                    </p>
                    <span className="mt-3 text-[12.5px] font-semibold text-[#0071e3]">{m.home.viewCase}</span>
                  </div>
                </Link>
              );
            })}
          </div>
        </section>

        {/* FAQ */}
        <section className="py-12">
          <h2 className="mb-7 text-center text-[26px] font-extrabold tracking-tight">{m.home.faqTitle}</h2>
          <div className="mx-auto grid max-w-3xl gap-3.5">
            {m.home.faqs.map((item) => (
              <div key={item.q} className="rounded-2xl border border-black/[0.07] bg-white p-5">
                <h3 className="flex items-start gap-2.5 text-[15px] font-bold text-[#1d1d1f]">
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#0fb978]" />
                  <span>{item.q}</span>
                </h3>
                <p className="mt-2 pl-6.5 text-[13.5px] leading-relaxed text-[#6e6e73]">{item.a}</p>
              </div>
            ))}
          </div>
        </section>
      </main>

      <SiteFooter locale={locale} messages={m} />
    </div>
  );
}
