import {
  BookOpenCheck,
  CheckCircle2,
  FileStack,
  Hash,
  LayoutGrid,
  Lock,
  ScanLine,
  ShieldCheck,
  SlidersHorizontal,
  XCircle,
} from "lucide-react";
import { BrandLogo } from "@/components/BrandLogo";
import type { Locale } from "@/lib/i18n";
import { getMarketingCroCopy, type VsComparisonRow } from "@/lib/marketingCopy";

const VS_ROW_ICONS: Record<VsComparisonRow["icon"], typeof FileStack> = {
  size: FileStack,
  layout: LayoutGrid,
  numbers: Hash,
  scan: ScanLine,
  glossary: BookOpenCheck,
  canvas: SlidersHorizontal,
  privacy: Lock,
};

export function TrustStrip({ locale }: { locale: Locale }) {
  const cro = getMarketingCroCopy(locale);
  return (
    <div className="border-y border-black/[0.06] bg-[#fafafa] py-4">
      <div className="mx-auto flex max-w-[1180px] flex-wrap items-center justify-center gap-x-7 gap-y-2 px-6 text-[13px] font-medium text-[#6e6e73]">
        {cro.trustBadges.map((b) => (
          <span key={b} className="inline-flex items-center gap-1.5">
            <ShieldCheck className="h-4 w-4 shrink-0 text-[#0fb978]" />
            {b}
          </span>
        ))}
      </div>
    </div>
  );
}

export function WorkflowStepsSection({ locale }: { locale: Locale }) {
  const cro = getMarketingCroCopy(locale);
  return (
    <section className="bg-[#f5f5f7] py-16 sm:py-20">
      <div className="mx-auto max-w-[1180px] px-6">
        <h2 className="mx-auto mb-10 max-w-[740px] text-center text-[clamp(26px,3.6vw,38px)] font-bold tracking-[-0.03em] text-[#1d1d1f]">
          {cro.workflowTitle}
        </h2>
        <div className="grid grid-cols-1 gap-5 md:grid-cols-3">
          {cro.workflowSteps.map((st) => (
            <div
              key={st.num}
              className="rounded-[22px] border border-black/[0.08] bg-white p-7 shadow-[0_4px_20px_rgba(0,0,0,0.03)]"
            >
              <div className="mb-3 inline-flex h-8 w-8 items-center justify-center rounded-full bg-[#0071e3]/10 text-[12px] font-bold text-[#0071e3]">
                {st.num}
              </div>
              <h3 className="mb-2 text-[18px] font-semibold tracking-[-0.015em] text-[#1d1d1f]">{st.title}</h3>
              <p className="text-[14.5px] leading-[1.6] text-[#6e6e73]">{st.desc}</p>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}

export function VsComparisonSection({ locale }: { locale: Locale }) {
  const cro = getMarketingCroCopy(locale);
  return (
    <section className="bg-white py-20 sm:py-24">
      <div className="mx-auto max-w-[1140px] px-6">
        <div className="mx-auto mb-11 max-w-[740px] text-center">
          <div className="mb-2.5 text-[12px] font-semibold uppercase tracking-[0.08em] text-[#0071e3]">
            {cro.vsEyebrow}
          </div>
          <h2 className="mb-3 text-[clamp(28px,3.8vw,42px)] font-bold leading-[1.12] tracking-[-0.03em] text-[#1d1d1f]">
            {cro.vsTitle}
          </h2>
          <p className="text-[17px] leading-[1.55] text-[#6e6e73]">{cro.vsSub}</p>
        </div>

        <div className="overflow-hidden rounded-[24px] border border-black/[0.08] bg-white shadow-[0_12px_40px_rgba(0,0,0,0.05)]">
          {/* Desktop 3-Column Comparison Matrix */}
          <div className="hidden md:block">
            <table className="w-full table-fixed border-collapse text-left text-[14px]">
              <thead>
                <tr className="border-b border-black/[0.08] bg-[#f8f9fb] text-[12px] font-semibold uppercase tracking-[0.05em] text-[#6e6e73]">
                  <th className="w-[26%] px-6 py-4">{cro.vsCols[0]}</th>
                  <th className="w-[33%] px-6 py-4">{cro.vsCols[1]}</th>
                  <th className="w-[41%] border-l border-[#0071e3]/15 bg-[#0071e3]/[0.04] px-6 py-4 text-[#0071e3]">
                    <span className="inline-flex items-center gap-2">
                      <BrandLogo compact />
                      <span>{cro.vsCols[2]}</span>
                    </span>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-black/[0.06]">
                {cro.vsRows.map((row) => {
                  const Icon = VS_ROW_ICONS[row.icon];
                  return (
                    <tr key={row.dim} className="group align-top transition hover:bg-[#fafbfc]">
                      <td className="px-6 py-5">
                        <div className="flex items-start gap-3">
                          <span className="mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[#f5f5f7] text-[#1d1d1f] ring-1 ring-black/[0.05]">
                            <Icon className="h-4 w-4" />
                          </span>
                          <div>
                            <div className="text-[14.5px] font-semibold leading-snug text-[#1d1d1f]">{row.dim}</div>
                            <div className="mt-1 text-[12px] font-medium text-[#86868b]">{row.tag}</div>
                          </div>
                        </div>
                      </td>
                      <td className="px-6 py-5 text-[13.5px] leading-[1.6] text-[#6e6e73]">
                        <span className="inline-flex items-start gap-2.5">
                          <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-black/25" />
                          <span>{row.bad}</span>
                        </span>
                      </td>
                      <td className="border-l border-[#0071e3]/12 bg-[#0071e3]/[0.025] px-6 py-5 group-hover:bg-[#0071e3]/[0.045]">
                        <div className="flex items-start gap-2.5">
                          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#0fb978]" />
                          <div>
                            <div className="text-[14px] font-semibold leading-snug text-[#1d1d1f]">{row.goodTitle}</div>
                            <p className="mt-1 text-[13px] leading-[1.58] text-[#515154]">{row.goodDesc}</p>
                          </div>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Mobile Stacked Cards */}
          <div className="divide-y divide-black/[0.06] md:hidden">
            {cro.vsRows.map((row) => {
              const Icon = VS_ROW_ICONS[row.icon];
              return (
                <div key={row.dim} className="space-y-3 p-5">
                  <div className="flex items-center gap-2.5">
                    <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-[#f5f5f7] text-[#1d1d1f]">
                      <Icon className="h-4 w-4" />
                    </span>
                    <div>
                      <div className="text-[15px] font-semibold text-[#1d1d1f]">{row.dim}</div>
                      <div className="text-[12px] text-[#86868b]">{row.tag}</div>
                    </div>
                  </div>
                  <div className="rounded-xl bg-[#f5f5f7] p-3 text-[13px] leading-relaxed text-[#6e6e73]">
                    <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-[#86868b]">
                      {cro.vsCols[1]}
                    </div>
                    <span className="inline-flex items-start gap-2">
                      <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-black/25" />
                      <span>{row.bad}</span>
                    </span>
                  </div>
                  <div className="rounded-xl border border-[#0071e3]/15 bg-[#0071e3]/[0.035] p-3">
                    <div className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-[#0071e3]">
                      {cro.vsCols[2]}
                    </div>
                    <div className="flex items-start gap-2">
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#0fb978]" />
                      <div>
                        <div className="text-[13.5px] font-semibold text-[#1d1d1f]">{row.goodTitle}</div>
                        <p className="mt-0.5 text-[12.5px] leading-relaxed text-[#515154]">{row.goodDesc}</p>
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {/* Bottom Quantified Proof Strip */}
          <div className="grid grid-cols-1 divide-y divide-black/[0.06] border-t border-black/[0.08] bg-[#f8f9fb] sm:grid-cols-3 sm:divide-x sm:divide-y-0">
            {cro.vsMetrics.map((m) => (
              <div key={m.value} className="px-6 py-4 text-center sm:text-left">
                <div className="mac-num text-[20px] font-bold tracking-[-0.02em] text-[#1d1d1f]">{m.value}</div>
                <div className="mt-0.5 text-[12.5px] font-medium text-[#6e6e73]">{m.label}</div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
