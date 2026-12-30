import { CheckCircle2, ShieldCheck, XCircle } from "lucide-react";
import type { Locale } from "@/lib/i18n";
import { getMarketingCroCopy } from "@/lib/marketingCopy";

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
    <section className="bg-white py-16 sm:py-20">
      <div className="mx-auto max-w-[1040px] px-6">
        <div className="mx-auto mb-10 max-w-[720px] text-center">
          <h2 className="mb-2.5 text-[clamp(26px,3.6vw,40px)] font-bold tracking-[-0.03em] text-[#1d1d1f]">
            {cro.vsTitle}
          </h2>
          <p className="text-[16.5px] text-[#6e6e73]">{cro.vsSub}</p>
        </div>

        <div className="overflow-hidden rounded-[22px] border border-black/[0.08] bg-white shadow-[0_8px_32px_rgba(0,0,0,0.04)]">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] border-collapse text-left text-[14px]">
              <thead>
                <tr className="border-b border-black/[0.08] bg-[#f5f5f7] text-[12.5px] font-semibold uppercase tracking-wide text-[#6e6e73]">
                  <th className="px-6 py-4">{cro.vsCols[0]}</th>
                  <th className="px-6 py-4">{cro.vsCols[1]}</th>
                  <th className="px-6 py-4 text-[#0071e3]">{cro.vsCols[2]}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-black/[0.06]">
                {cro.vsRows.map(([dim, bad, good]) => (
                  <tr key={dim} className="transition hover:bg-[#fafafa]">
                    <td className="px-6 py-4 font-semibold text-[#1d1d1f]">{dim}</td>
                    <td className="px-6 py-4 text-[#6e6e73]">
                      <span className="inline-flex items-start gap-2">
                        <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-black/25" />
                        <span>{bad}</span>
                      </span>
                    </td>
                    <td className="px-6 py-4 font-medium text-[#1d1d1f]">
                      <span className="inline-flex items-start gap-2">
                        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#0fb978]" />
                        <span>{good}</span>
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </section>
  );
}
