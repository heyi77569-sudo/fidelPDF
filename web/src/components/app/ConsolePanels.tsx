"use client";

import { useEffect, useState } from "react";
import { BookOpen, CheckCircle2, Code2, CreditCard, ExternalLink, Plus, RefreshCw, Sparkles, Trash2 } from "lucide-react";
import type { UserSession } from "@/lib/authStore";
import type { JobHistoryItem } from "@/lib/workbenchTypes";
import type { SiteMessages } from "@/messages";

export function HistoryPanel({
  jobs,
  activeJobId,
  messages,
  onRefresh,
  onOpenJob,
  onDeleteJob,
}: {
  jobs: JobHistoryItem[];
  activeJobId: string | null;
  messages: SiteMessages;
  onRefresh: () => void;
  onOpenJob: (jobId: string, lang: string) => void;
  onDeleteJob: (jobId: string) => void;
}) {
  return (
    <div className="mx-auto max-w-4xl p-6">
      <div className="mb-5 flex items-center justify-between">
        <div>
          <h2 className="text-[22px] font-extrabold tracking-tight text-[#1d1d1f]">{messages.workbench.history}</h2>
          <p className="text-[12.5px] text-[#6e6e73]">24h TTL auto-cleanup · Click any task to reopen on the live canvas</p>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full border border-black/10 bg-white px-4 text-[12.5px] font-semibold hover:bg-[#f5f5f7]"
        >
          <RefreshCw className="h-3.5 w-3.5" /> Refresh
        </button>
      </div>

      {jobs.length === 0 ? (
        <div className="rounded-3xl border border-black/[0.07] bg-white p-10 text-center text-[13.5px] text-[#6e6e73]">
          No translation jobs yet. Upload a PDF in Translate to start.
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
                    <ExternalLink className="h-3 w-3" /> Open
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
  jobId,
  dstLang,
  messages,
}: {
  jobId: string | null;
  dstLang: string;
  messages: SiteMessages;
}) {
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
    setStatus("Saving…");
    const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/glossary?lang=${encodeURIComponent(dstLang)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ glossary }),
    });
    setStatus(res.ok ? `Saved ${Object.keys(glossary).length} terms ✓` : "Save failed");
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
            {jobId ? `Active job ${jobId} (${dstLang.toUpperCase()})` : "Open or translate a document to edit its live glossary."}
          </p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            disabled={!jobId}
            onClick={() => setRows((prev) => [...prev, { k: "", v: "" }])}
            className="inline-flex h-9 cursor-pointer items-center gap-1 rounded-full border border-black/10 bg-white px-3.5 text-[12.5px] font-semibold disabled:opacity-40"
          >
            <Plus className="h-3.5 w-3.5" /> Add Term
          </button>
          <button
            type="button"
            disabled={!jobId}
            onClick={save}
            className="inline-flex h-9 cursor-pointer items-center rounded-full bg-[#0071e3] px-4 text-[12.5px] font-semibold text-white hover:bg-[#0077ed] disabled:opacity-40"
          >
            Save
          </button>
        </div>
      </div>

      <div className="space-y-2 rounded-3xl border border-black/[0.07] bg-white p-5">
        {rows.length === 0 ? (
          <div className="py-6 text-center text-[13px] text-[#6e6e73]">No glossary entries yet.</div>
        ) : (
          rows.map((r, idx) => (
            <div key={idx} className="grid grid-cols-[1fr_1fr_36px] gap-2">
              <input
                value={r.k}
                onChange={(e) => setRows((prev) => prev.map((x, i) => (i === idx ? { ...x, k: e.target.value } : x)))}
                placeholder="Source term"
                className="h-9 rounded-xl border border-black/12 bg-[#f5f5f7] px-3 text-[13px] outline-none focus:border-[#0071e3] focus:bg-white"
              />
              <input
                value={r.v}
                onChange={(e) => setRows((prev) => prev.map((x, i) => (i === idx ? { ...x, v: e.target.value } : x)))}
                placeholder="Target translation"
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
  user,
  onOpenAuth,
}: {
  user: UserSession | null;
  onOpenAuth: () => void;
}) {
  const plans = [
    { name: "Page Pack · 100 Pages", price: "$19", badge: "One-time", feats: ["Never expires", "All 19 languages & scans", "Live canvas + dual_side export"] },
    { name: "Pro Monthly · 500 Pages", price: "$29/mo", badge: "Popular", feats: ["Priority fast-start queue", "Custom CSV glossaries", "Red seal & LaMa inpaint included"] },
    { name: "Team Pack · 2,500 Pages", price: "$99", badge: "Best Value", feats: ["Shared glossaries", "Large 500+ page PDFs", "Priority support"] },
  ];
  return (
    <div className="mx-auto max-w-4xl p-6">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-4 rounded-3xl border border-black/[0.08] bg-white p-6">
        <div>
          <div className="flex items-center gap-2 text-[12px] font-bold uppercase tracking-wider text-[#0071e3]">
            <CreditCard className="h-4 w-4" /> Credits & Billing
          </div>
          <h2 className="mt-1 text-[24px] font-extrabold text-[#1d1d1f]">
            {user ? `${user.credits} Pages Remaining` : "Guest Preview · First 3 Pages Free"}
          </h2>
          <p className="mt-1 text-[13px] text-[#6e6e73]">
            {user ? `Signed in as ${user.email} (${user.plan.toUpperCase()})` : "Sign in to manage credits, top up page packs, and download invoices."}
          </p>
        </div>
        {!user && (
          <button
            type="button"
            onClick={onOpenAuth}
            className="h-10 cursor-pointer rounded-full bg-[#0071e3] px-5 text-[13px] font-semibold text-white hover:bg-[#0077ed]"
          >
            Sign in to Top Up
          </button>
        )}
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        {plans.map((pl) => (
          <div key={pl.name} className="flex flex-col rounded-3xl border border-black/[0.08] bg-white p-6 shadow-xs">
            <span className="w-fit rounded-full bg-[#0071e3]/10 px-2.5 py-0.5 text-[11px] font-bold text-[#0071e3]">
              {pl.badge}
            </span>
            <div className="mt-3 text-[16px] font-bold text-[#1d1d1f]">{pl.name}</div>
            <div className="mt-1 text-[28px] font-extrabold tracking-tight text-[#1d1d1f]">{pl.price}</div>
            <ul className="mt-4 flex-1 space-y-2 text-[13px] text-[#6e6e73]">
              {pl.feats.map((f) => (
                <li key={f} className="flex items-center gap-2">
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-[#0fb978]" /> {f}
                </li>
              ))}
            </ul>
            <button
              type="button"
              onClick={onOpenAuth}
              className="mt-5 h-9 w-full cursor-pointer rounded-full border border-black/15 bg-[#f5f5f7] text-[12.5px] font-semibold text-[#1d1d1f] transition hover:bg-[#0071e3] hover:text-white"
            >
              Stripe / Alipay Checkout (Slot Ready)
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}

export function UsagePanel({ jobs }: { jobs: JobHistoryItem[] }) {
  const totalJobs = jobs.length;
  const totalPages = jobs.reduce((acc, j) => acc + (j.page_count || 0), 0);
  const langSet = new Set(jobs.flatMap((j) => (j.langs.length ? j.langs : j.dst_lang ? [j.dst_lang] : [])));

  const stats = [
    { label: "Total Jobs (24h Workspace)", value: String(totalJobs) },
    { label: "Pages Processed", value: String(totalPages) },
    { label: "Target Languages Used", value: String(langSet.size) },
    { label: "Avg. Fast-Start Preview", value: "Pages 1–3" },
  ];

  return (
    <div className="mx-auto max-w-4xl p-6">
      <h2 className="mb-5 text-[22px] font-extrabold tracking-tight text-[#1d1d1f]">Usage Statistics</h2>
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

export function ApiComingSoonPanel() {
  return (
    <div className="mx-auto max-w-3xl p-6">
      <div className="rounded-3xl border border-black/[0.08] bg-white p-8">
        <div className="mb-3 inline-flex items-center gap-2 rounded-full bg-[#0071e3]/10 px-3 py-1 text-[11.5px] font-bold text-[#0071e3]">
          <Sparkles className="h-3.5 w-3.5" /> Coming Soon · Phase 3
        </div>
        <h2 className="flex items-center gap-2 text-[24px] font-extrabold tracking-tight text-[#1d1d1f]">
          <Code2 className="h-6 w-6 text-[#0071e3]" /> FidelPDF Developer API
        </h2>
        <p className="mt-2 text-[14px] leading-relaxed text-[#6e6e73]">
          Programmatic REST & Webhook API for automated batch PDF translation, glossary sync, and layout-preserving export.
        </p>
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
