"use client";

import { useEffect, useState } from "react";
import { BookOpen, Code2, CreditCard, ExternalLink, Plus, RefreshCw, Sparkles, Trash2 } from "lucide-react";
import { PricingCards } from "@/components/marketing/PricingCards";
import type { UserSession } from "@/lib/authStore";
import { getConsoleCopy } from "@/lib/consoleCopy";
import type { Locale } from "@/lib/i18n";
import { fetchBillingSummary, type BillingSummaryPayload } from "@/lib/platformApi";
import type { JobHistoryItem } from "@/lib/workbenchTypes";
import type { SiteMessages } from "@/messages";

export function HistoryPanel({
  locale,
  jobs,
  activeJobId,
  messages,
  onRefresh,
  onOpenJob,
  onDeleteJob,
}: {
  locale: Locale;
  jobs: JobHistoryItem[];
  activeJobId: string | null;
  messages: SiteMessages;
  onRefresh: () => void;
  onOpenJob: (jobId: string, lang: string) => void;
  onDeleteJob: (jobId: string) => void;
}) {
  const c = getConsoleCopy(locale);
  return (
    <div className="mx-auto max-w-4xl p-6">
      <div className="mb-5 flex items-center justify-between">
        <div>
          <h2 className="text-[22px] font-extrabold tracking-tight text-[#1d1d1f]">{messages.workbench.history}</h2>
          <p className="text-[12.5px] text-[#6e6e73]">{c.historySub}</p>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full border border-black/10 bg-white px-4 text-[12.5px] font-semibold hover:bg-[#f5f5f7]"
        >
          <RefreshCw className="h-3.5 w-3.5" /> {c.refresh}
        </button>
      </div>

      {jobs.length === 0 ? (
        <div className="rounded-3xl border border-black/[0.07] bg-white p-10 text-center text-[13.5px] text-[#6e6e73]">
          {c.noJobs}
        </div>
      ) : (
        <div className="space-y-2.5">
          {jobs.map((j) => {
            const lang = j.langs[0] || j.dst_lang || "zh";
            const isCur = j.job_id === activeJobId;
            return (
              <div
                key={j.job_id}
                onClick={() => onOpenJob(j.job_id, lang)}
                className={`flex cursor-pointer items-center justify-between gap-4 rounded-2xl border bg-white p-4 transition hover:border-[#0071e3]/40 ${
                  isCur ? "border-[#0071e3] ring-2 ring-[#0071e3]/15" : "border-black/[0.08]"
                }`}
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="truncate text-[14px] font-bold text-[#1d1d1f]">{j.filename}</span>
                    <span className="rounded-full bg-[#f5f5f7] px-2 py-0.5 text-[10.5px] font-semibold text-[#6e6e73]">
                      {j.page_count} p
                    </span>
                    {(j.langs.length ? j.langs : [lang]).map((l) => (
                      <span key={l} className="rounded-full bg-[#0071e3]/10 px-2 py-0.5 text-[10.5px] font-bold text-[#0071e3] uppercase">
                        {l}
                      </span>
                    ))}
                  </div>
                  <div className="mt-1 text-[11.5px] text-[#86868b]">
                    {j.job_id} · {new Date(j.updated_at * 1000).toLocaleString()}
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onOpenJob(j.job_id, lang);
                    }}
                    className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-full bg-[#0071e3] px-3.5 text-[12px] font-semibold text-white hover:bg-[#0077ed]"
                  >
                    <ExternalLink className="h-3 w-3" /> {c.openBtn}
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onDeleteJob(j.job_id);
                    }}
                    className="flex h-8 w-8 cursor-pointer items-center justify-center rounded-full border border-red-500/20 bg-red-500/[0.06] text-red-600 hover:bg-red-600 hover:text-white"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function GlossaryPanel({
  locale,
  jobId,
  dstLang,
  messages,
}: {
  locale: Locale;
  jobId: string | null;
  dstLang: string;
  messages: SiteMessages;
}) {
  const c = getConsoleCopy(locale);
  const [rows, setRows] = useState<{ k: string; v: string }[]>([]);
  const [status, setStatus] = useState("");

  useEffect(() => {
    if (!jobId) {
      setRows([]);
      return;
    }
    fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/glossary?lang=${encodeURIComponent(dstLang)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (!data?.glossary) return;
        setRows(Object.entries(data.glossary as Record<string, string>).map(([k, v]) => ({ k, v })));
      })
      .catch(() => {});
  }, [jobId, dstLang]);

  const save = async () => {
    if (!jobId) return;
    const glossary: Record<string, string> = {};
    for (const r of rows) {
      if (r.k.trim() && r.v.trim()) glossary[r.k.trim()] = r.v.trim();
    }
    setStatus(c.saving);
    const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/glossary?lang=${encodeURIComponent(dstLang)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ glossary }),
    });
    setStatus(res.ok ? c.savedCount(Object.keys(glossary).length) : c.saveFailed);
  };

  return (
    <div className="mx-auto max-w-3xl p-6">
      <div className="mb-5 flex items-center justify-between">
        <div>
          <h2 className="flex items-center gap-2 text-[22px] font-extrabold tracking-tight text-[#1d1d1f]">
            <BookOpen className="h-5 w-5 text-[#0071e3]" />
            {messages.workbench.glossary}
          </h2>
          <p className="text-[12.5px] text-[#6e6e73]">
            {jobId ? c.glossaryActive(jobId, dstLang) : c.glossaryEmptyJob}
          </p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            disabled={!jobId}
            onClick={() => setRows((prev) => [...prev, { k: "", v: "" }])}
            className="inline-flex h-9 cursor-pointer items-center gap-1 rounded-full border border-black/10 bg-white px-3.5 text-[12.5px] font-semibold disabled:opacity-40"
          >
            <Plus className="h-3.5 w-3.5" /> {c.addTerm}
          </button>
          <button
            type="button"
            disabled={!jobId}
            onClick={save}
            className="inline-flex h-9 cursor-pointer items-center rounded-full bg-[#0071e3] px-4 text-[12.5px] font-semibold text-white hover:bg-[#0077ed] disabled:opacity-40"
          >
            {c.saveBtn}
          </button>
        </div>
      </div>

      <div className="space-y-2 rounded-3xl border border-black/[0.07] bg-white p-5">
        {rows.length === 0 ? (
          <div className="py-6 text-center text-[13px] text-[#6e6e73]">{c.noGlossary}</div>
        ) : (
          rows.map((r, idx) => (
            <div key={idx} className="grid grid-cols-[1fr_1fr_36px] gap-2">
              <input
                value={r.k}
                onChange={(e) => setRows((prev) => prev.map((x, i) => (i === idx ? { ...x, k: e.target.value } : x)))}
                placeholder={c.srcTermPlaceholder}
                className="h-9 rounded-xl border border-black/12 bg-[#f5f5f7] px-3 text-[13px] outline-none focus:border-[#0071e3] focus:bg-white"
              />
              <input
                value={r.v}
                onChange={(e) => setRows((prev) => prev.map((x, i) => (i === idx ? { ...x, v: e.target.value } : x)))}
                placeholder={c.dstTermPlaceholder}
                className="h-9 rounded-xl border border-black/12 bg-[#f5f5f7] px-3 text-[13px] outline-none focus:border-[#0071e3] focus:bg-white"
              />
              <button
                type="button"
                onClick={() => setRows((prev) => prev.filter((_, i) => i !== idx))}
                className="flex h-9 w-9 cursor-pointer items-center justify-center rounded-xl text-[#86868b] hover:bg-red-50 hover:text-red-600"
              >
                <Trash2 className="h-4 w-4" />
              </button>
            </div>
          ))
        )}
        {status && <div className="pt-2 text-[12px] font-medium text-[#0071e3]">{status}</div>}
      </div>
    </div>
  );
}


export function BillingPanel({
  locale,
  user,
  onOpenAuth,
  onBalanceSynced,
}: {
  locale: Locale;
  user: UserSession | null;
  onOpenAuth: () => void;
  onBalanceSynced?: (credits: number) => void;
}) {
  const c = getConsoleCopy(locale);
  const [summary, setSummary] = useState<BillingSummaryPayload | null>(null);
  const [loading, setLoading] = useState(false);

  const loadSummary = async () => {
    if (!user) return;
    setLoading(true);
    try {
      const data = await fetchBillingSummary();
      setSummary(data);
      onBalanceSynced?.(data.credits_balance);
    } catch {
      // ignore if offline
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (user) void loadSummary();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user?.id]);

  const liveCredits = summary ? summary.credits_balance : user?.credits ?? 0;

  return (
    <div className="mx-auto max-w-5xl p-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-[22px] border border-black/[0.07] bg-white p-6 shadow-[0_1px_2px_rgba(0,0,0,0.03),0_10px_28px_rgba(0,0,0,0.03)]">
        <div>
          <div className="flex items-center gap-2 text-[12px] font-medium tracking-wide text-[#0071e3]">
            <CreditCard className="h-4 w-4" /> {c.billingEyebrow}
          </div>
          <h2 className="mac-num mt-1 text-[26px] font-semibold tracking-[-0.03em] text-[#1d1d1f]">
            {user ? c.creditsRemaining(liveCredits) : c.guestPreviewTitle}
          </h2>
          <p className="mt-1 text-[13px] text-[#6e6e73]">
            {user ? c.signedInMeta(user.email, user.role) : c.guestBillingSub}
          </p>
        </div>
        {!user ? (
          <button type="button" onClick={onOpenAuth} className="h-10 cursor-pointer rounded-full bg-[#0071e3] px-5 text-[13px] font-semibold text-white hover:bg-[#0077ed]">
            {c.signInTopUp}
          </button>
        ) : (
          <button type="button" disabled={loading} onClick={() => void loadSummary()} className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full border border-black/10 bg-white px-4 text-[12.5px] font-semibold hover:bg-[#f5f5f7] disabled:opacity-50">
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} /> {c.refresh}
          </button>
        )}
      </div>

      <PricingCards locale={locale} currentBalance={liveCredits} onRequireAuth={onOpenAuth} />

      {user && summary && summary.ledger.length > 0 && (
        <div className="rounded-3xl border border-black/[0.08] bg-white p-5">
          <h3 className="mb-3 text-[15px] font-bold text-[#1d1d1f]">
            {locale === "zh" ? "不可篡改点数账本流水" : "Credit Ledger History"}
          </h3>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-[12.5px]">
              <thead className="border-b border-black/[0.08] text-[#86868b]">
                <tr>
                  <th className="py-2 pr-4">Type</th>
                  <th className="py-2 pr-4">Delta</th>
                  <th className="py-2 pr-4">Balance</th>
                  <th className="py-2 pr-4">Reason</th>
                  <th className="py-2">Time</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-black/[0.05]">
                {summary.ledger.map((row) => (
                  <tr key={row.id}>
                    <td className="py-2 pr-4 font-mono text-[11.5px]">{row.tx_type}</td>
                    <td className={`py-2 pr-4 font-bold ${row.delta > 0 ? "text-[#0fb978]" : "text-[#1d1d1f]"}`}>
                      {row.delta > 0 ? `+${row.delta}` : row.delta}
                    </td>
                    <td className="py-2 pr-4 tabular-nums">{row.balance_after}</td>
                    <td className="py-2 pr-4 text-[#6e6e73]">{row.reason || "-"}</td>
                    <td className="py-2 text-[#86868b]">{new Date(row.created_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

export function UsagePanel({ locale, jobs }: { locale: Locale; jobs: JobHistoryItem[] }) {
  const c = getConsoleCopy(locale);
  const totalJobs = jobs.length;
  const totalPages = jobs.reduce((acc, j) => acc + (j.page_count || 0), 0);
  const langSet = new Set(jobs.flatMap((j) => (j.langs.length ? j.langs : j.dst_lang ? [j.dst_lang] : [])));

  const stats = [
    { label: c.usageStats.jobs, value: String(totalJobs) },
    { label: c.usageStats.pages, value: String(totalPages) },
    { label: c.usageStats.langs, value: String(langSet.size) },
    { label: c.usageStats.fastStart, value: c.usageStats.fastVal },
  ];

  return (
    <div className="mx-auto max-w-4xl p-6">
      <h2 className="mb-5 text-[22px] font-extrabold tracking-tight text-[#1d1d1f]">{c.usageTitle}</h2>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {stats.map((s) => (
          <div key={s.label} className="rounded-3xl border border-black/[0.08] bg-white p-5">
            <div className="text-[12px] font-medium text-[#6e6e73]">{s.label}</div>
            <div className="mt-2 text-[28px] font-extrabold tracking-tight text-[#1d1d1f]">{s.value}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

export function ApiComingSoonPanel({ locale }: { locale: Locale }) {
  const c = getConsoleCopy(locale);
  return (
    <div className="mx-auto max-w-3xl p-6">
      <div className="rounded-3xl border border-black/[0.08] bg-white p-8">
        <div className="mb-3 inline-flex items-center gap-2 rounded-full bg-[#0071e3]/10 px-3 py-1 text-[11.5px] font-bold text-[#0071e3]">
          <Sparkles className="h-3.5 w-3.5" /> {c.apiBadge}
        </div>
        <h2 className="flex items-center gap-2 text-[24px] font-extrabold tracking-tight text-[#1d1d1f]">
          <Code2 className="h-6 w-6 text-[#0071e3]" /> {c.apiTitle}
        </h2>
        <p className="mt-2 text-[14px] leading-relaxed text-[#6e6e73]">{c.apiDesc}</p>
        <pre className="mt-5 overflow-x-auto rounded-2xl bg-[#1d1d1f] p-4 text-[12px] text-[#e5e5ea]">
{`POST /api/v1/jobs
Content-Type: multipart/form-data
Authorization: Bearer fpdf_live_••••••••

file=@statement.pdf&dst_lang=en&preset=contract_finance&async_parse=true`}
        </pre>
      </div>
    </div>
  );
}
