"use client";

import { useEffect, useState } from "react";
import { Globe, Rocket, Save } from "lucide-react";
import { LOCALES, type Locale } from "@/lib/i18n";
import { apiJson, PlatformApiError } from "@/lib/platformApi";

interface LocaleDraft {
  title: string;
  metaTitle: string;
  metaDescription: string;
  badge: string;
  headline: string;
  subheadline: string;
}

function emptyDraft(): Record<Locale, LocaleDraft> {
  return {
    en: { title: "", metaTitle: "", metaDescription: "", badge: "PDF Translation", headline: "", subheadline: "" },
    zh: { title: "", metaTitle: "", metaDescription: "", badge: "PDF 翻译", headline: "", subheadline: "" },
    ja: { title: "", metaTitle: "", metaDescription: "", badge: "PDF 翻訳", headline: "", subheadline: "" },
    de: { title: "", metaTitle: "", metaDescription: "", badge: "PDF-Übersetzung", headline: "", subheadline: "" },
  };
}

export function AdminSeoCmsTab() {
  const [publishedSlugs, setPublishedSlugs] = useState<string[]>([]);
  const [slug, setSlug] = useState("translate-invoice");
  const [preset, setPreset] = useState<"general" | "brochure_manual" | "academic" | "contract_finance">("contract_finance");
  const [activeLoc, setActiveLoc] = useState<Locale>("en");
  const [copy, setCopy] = useState<Record<Locale, LocaleDraft>>(emptyDraft);
  const [statusMsg, setStatusMsg] = useState("");
  const [errMsg, setErrMsg] = useState("");

  const loadList = async () => {
    try {
      const res = await apiJson<{ scenarios: { slug: string; payload: Record<string, unknown> }[] }>("/api/v1/public/seo/scenarios");
      setPublishedSlugs((res.scenarios || []).map((s) => s.slug));
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    void loadList();
  }, []);

  const updateField = (field: keyof LocaleDraft, val: string) => {
    setCopy((prev) => ({ ...prev, [activeLoc]: { ...prev[activeLoc], [field]: val } }));
  };

  const buildPayload = () => ({
    preset,
    defaultTargetLang: { en: "en", zh: "zh", ja: "ja", de: "de" },
    translateImagesDefault: false,
    samples: [],
    copy: Object.fromEntries(
      LOCALES.map((loc) => [
        loc,
        {
          ...copy[loc],
          h1: copy[loc].headline,
          title: copy[loc].title || copy[loc].headline,
          painPoints: [],
          faqs: [],
        },
      ])
    ),
  });

  const saveDraft = async () => {
    setErrMsg("");
    setStatusMsg("");
    try {
      const res = await apiJson<{ slug: string; version: number }>(`/api/v1/admin/seo/${encodeURIComponent(slug.trim())}`, {
        method: "PUT",
        body: JSON.stringify({ payload: buildPayload() }),
      });
      setStatusMsg(`Draft saved: ${res.slug} (v${res.version})`);
    } catch (e) {
      setErrMsg(e instanceof PlatformApiError ? e.message : "Save draft failed");
    }
  };

  const publishAndRevalidate = async () => {
    setErrMsg("");
    setStatusMsg("");
    try {
      const res = await apiJson<{ slug: string; revalidated: boolean }>(`/api/v1/admin/seo/${encodeURIComponent(slug.trim())}/publish`, {
        method: "POST",
      });
      setStatusMsg(`Published /${res.slug} · ISR revalidated=${String(res.revalidated)}`);
      void loadList();
    } catch (e) {
      setErrMsg(e instanceof PlatformApiError ? e.message : "Publish failed (ensure all 4 locales have metaTitle & headline)");
    }
  };

  const cur = copy[activeLoc];

  return (
    <div className="space-y-5">
      <div className="rounded-3xl border border-black/[0.08] bg-white p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-[14px] font-bold">
            <Globe className="h-4 w-4 text-[#0071e3]" /> Option B SEO CMS (PG → Next.js On-Demand ISR)
          </div>
          <div className="flex gap-2">
            <button type="button" onClick={() => void saveDraft()} className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full border border-black/15 bg-white px-4 text-[12.5px] font-semibold">
              <Save className="h-3.5 w-3.5" /> Save Draft
            </button>
            <button type="button" onClick={() => void publishAndRevalidate()} className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full bg-[#0071e3] px-4 text-[12.5px] font-semibold text-white">
              <Rocket className="h-3.5 w-3.5" /> Publish & Revalidate ISR
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <input value={slug} onChange={(e) => setSlug(e.target.value)} placeholder="slug (e.g. translate-invoice)" className="h-9 rounded-xl border border-black/15 px-3 font-mono text-[13px]" />
          <select value={preset} onChange={(e) => setPreset(e.target.value as typeof preset)} className="h-9 rounded-xl border border-black/15 px-3 text-[13px]">
            <option value="general">general</option>
            <option value="contract_finance">contract_finance</option>
            <option value="brochure_manual">brochure_manual</option>
            <option value="academic">academic</option>
          </select>
        </div>

        <div className="flex gap-1.5">
          {LOCALES.map((loc) => (
            <button key={loc} type="button" onClick={() => setActiveLoc(loc)} className={`h-8 cursor-pointer rounded-full px-3.5 text-[12px] font-semibold uppercase ${activeLoc === loc ? "bg-[#1d1d1f] text-white" : "bg-[#f5f5f7] text-[#6e6e73]"}`}>
              {loc}
            </button>
          ))}
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <input value={cur.metaTitle} onChange={(e) => updateField("metaTitle", e.target.value)} placeholder={`${activeLoc.toUpperCase()} metaTitle (required)`} className="h-9 rounded-xl border border-black/15 px-3 text-[13px]" />
          <input value={cur.headline} onChange={(e) => updateField("headline", e.target.value)} placeholder={`${activeLoc.toUpperCase()} H1 / headline (required)`} className="h-9 rounded-xl border border-black/15 px-3 text-[13px]" />
          <input value={cur.subheadline} onChange={(e) => updateField("subheadline", e.target.value)} placeholder={`${activeLoc.toUpperCase()} subheadline`} className="h-9 rounded-xl border border-black/15 px-3 text-[13px]" />
          <input value={cur.metaDescription} onChange={(e) => updateField("metaDescription", e.target.value)} placeholder={`${activeLoc.toUpperCase()} metaDescription`} className="h-9 rounded-xl border border-black/15 px-3 text-[13px]" />
        </div>

        {statusMsg && <div data-testid="seo-cms-status" className="rounded-xl bg-[#0fb978]/10 px-4 py-2 text-[12.5px] font-semibold text-[#166534]">{statusMsg}</div>}
        {errMsg && <div className="rounded-xl bg-red-50 px-4 py-2 text-[12.5px] font-semibold text-red-700">{errMsg}</div>}
        {publishedSlugs.length > 0 && (
          <div className="text-[12px] text-[#6e6e73]">
            Live PG Published Slugs: <span className="font-mono text-[#1d1d1f]">{publishedSlugs.join(", ")}</span>
          </div>
        )}
      </div>
    </div>
  );
}
