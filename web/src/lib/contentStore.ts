import {
  ALL_SCENARIOS,
  HERO_FEATURED_SLUGS,
  SCENARIO_CATEGORY_MAP,
  type ScenarioCategory,
  type ScenarioSpec,
} from "@/content/seo";
import type { ScenarioSample } from "@/content/seo/scenarios";
import { LOCALES, type Locale } from "@/lib/i18n";

export const SEO_CACHE_TAG = "seo-scenarios";

export interface RemoteSeoScenarioRow {
  slug: string;
  payload: Record<string, unknown>;
  version?: number;
  published_at?: string | null;
}

function coerceScenario(row: RemoteSeoScenarioRow, fallback?: ScenarioSpec): ScenarioSpec | null {
  const pl = row.payload || {};
  const copyIn = pl.copy as Record<string, Record<string, unknown>> | undefined;
  if (!copyIn || typeof copyIn !== "object") return fallback ?? null;

  const mergedCopy = {} as ScenarioSpec["copy"];
  for (const loc of LOCALES) {
    const raw = copyIn[loc];
    const fb = fallback?.copy[loc];
    if (!raw && !fb) return null;
    const metaTitle = String(raw?.metaTitle || fb?.metaTitle || "").trim();
    const headline = String(raw?.headline || raw?.h1 || fb?.headline || "").trim();
    if (!metaTitle || !headline) return null;
    mergedCopy[loc] = {
      title: String(raw?.title || fb?.title || headline),
      metaTitle,
      metaDescription: String(raw?.metaDescription || fb?.metaDescription || ""),
      badge: String(raw?.badge || fb?.badge || "PDF Translation"),
      headline,
      subheadline: String(raw?.subheadline || fb?.subheadline || ""),
      painPoints: Array.isArray(raw?.painPoints) ? raw.painPoints.map(String) : fb?.painPoints || [],
      supportedDocsHeading:
        typeof raw?.supportedDocsHeading === "string" ? raw.supportedDocsHeading : fb?.supportedDocsHeading,
      supportedDocs: Array.isArray(raw?.supportedDocs) ? raw.supportedDocs.map(String) : fb?.supportedDocs,
      faqs: Array.isArray(raw?.faqs)
        ? (raw.faqs as { q?: unknown; a?: unknown }[])
            .filter((f) => f && f.q && f.a)
            .map((f) => ({ q: String(f.q), a: String(f.a) }))
        : fb?.faqs || [],
    };
  }

  const presetRaw = String(pl.preset || fallback?.preset || "general");
  const preset: ScenarioSpec["preset"] =
    presetRaw === "brochure_manual" || presetRaw === "academic" || presetRaw === "contract_finance"
      ? presetRaw
      : "general";

  return {
    slug: row.slug.trim().toLowerCase(),
    preset,
    defaultTargetLang: (pl.defaultTargetLang as Record<Locale, string>) ||
      fallback?.defaultTargetLang || { en: "en", zh: "zh", ja: "ja", de: "de" },
    translateImagesDefault:
      typeof pl.translateImagesDefault === "boolean"
        ? pl.translateImagesDefault
        : Boolean(fallback?.translateImagesDefault),
    samples: Array.isArray(pl.samples) ? (pl.samples as ScenarioSpec["samples"]) : fallback?.samples || [],
    copy: mergedCopy,
  };
}

/** Merge PG-published SEO rows on top of static seed scenarios (overrides existing + appends new slugs). */
export function mergePublishedScenarios(base: ScenarioSpec[], remoteRows: RemoteSeoScenarioRow[]): ScenarioSpec[] {
  const bySlug = new Map<string, ScenarioSpec>(base.map((s) => [s.slug, s]));
  const order: string[] = base.map((s) => s.slug);

  for (const row of remoteRows) {
    const slug = String(row.slug || "").trim().toLowerCase();
    if (!slug) continue;
    const coerced = coerceScenario({ ...row, slug }, bySlug.get(slug));
    if (!coerced) continue;
    if (!bySlug.has(slug)) order.push(slug);
    bySlug.set(slug, coerced);
  }
  return order.map((slug) => bySlug.get(slug)!).filter(Boolean);
}

/**
 * Option B Server-Side Content Repository (100% SSR/ISR, never client-fetched).
 * Queries FastAPI -> PostgreSQL `seo_scenarios` with ISR tag `seo-scenarios` and
 * falls back seamlessly to static seed scenarios when backend is offline or building.
 */
export async function loadPublishedScenarios(options?: {
  apiOrigin?: string;
  fetchImpl?: typeof fetch;
}): Promise<ScenarioSpec[]> {
  const apiOrigin = (options?.apiOrigin ?? process.env.FIDELPDF_API_ORIGIN ?? "").replace(/\/+$/, "");
  if (!apiOrigin) return ALL_SCENARIOS;

  const fetchImpl = options?.fetchImpl ?? fetch;
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 2500);
    const res = await fetchImpl(`${apiOrigin}/api/v1/public/seo/scenarios`, {
      signal: controller.signal,
      next: { revalidate: 300, tags: [SEO_CACHE_TAG] },
    } as RequestInit);
    clearTimeout(timer);
    if (!res.ok) return ALL_SCENARIOS;
    const data = (await res.json()) as { scenarios?: RemoteSeoScenarioRow[] };
    if (!Array.isArray(data.scenarios) || data.scenarios.length === 0) return ALL_SCENARIOS;
    return mergePublishedScenarios(ALL_SCENARIOS, data.scenarios);
  } catch {
    return ALL_SCENARIOS;
  }
}

export async function loadPublishedScenarioBySlug(
  slug: string,
  options?: { apiOrigin?: string; fetchImpl?: typeof fetch }
): Promise<ScenarioSpec | undefined> {
  const all = await loadPublishedScenarios(options);
  return all.find((s) => s.slug === slug);
}

export async function loadHeroFeaturedScenarios(): Promise<ScenarioSpec[]> {
  const all = await loadPublishedScenarios();
  const out = HERO_FEATURED_SLUGS.map((slug) => all.find((s) => s.slug === slug)).filter(
    (s): s is ScenarioSpec => Boolean(s)
  );
  return out.length ? out : all.slice(0, 4);
}

export function getPublishedScenarios(): ScenarioSpec[] {
  return ALL_SCENARIOS;
}

export function getPublishedScenarioBySlug(slug: string): ScenarioSpec | undefined {
  return ALL_SCENARIOS.find((s) => s.slug === slug);
}

export function getHeroFeaturedScenarios(): ScenarioSpec[] {
  const out = HERO_FEATURED_SLUGS.map((slug) => ALL_SCENARIOS.find((s) => s.slug === slug)).filter(
    (s): s is ScenarioSpec => Boolean(s)
  );
  return out.length ? out : ALL_SCENARIOS.slice(0, 4);
}

export function getScenarioCategory(slug: string): Exclude<ScenarioCategory, "all"> {
  return SCENARIO_CATEGORY_MAP[slug] || "brochure";
}

export function extractLangPair(label: string): string {
  const m = label.match(/[（(]([^（）()]*→[^（）()]*)[)）]/);
  return m ? m[1].trim() : "";
}

export function resolveSampleForLocale(sample: ScenarioSample, locale: Locale) {
  const baseLabel = sample.label[locale] || sample.label.en;
  const override = sample.byLocale?.[locale];
  const srcImg = override?.srcImg || sample.srcImg;
  const dstImg = override?.dstImg || sample.dstImg;
  const langPair = override?.langPair || extractLangPair(baseLabel);
  const label = override?.langPair
    ? baseLabel.replace(/[（(][^（）()]*→[^（）()]*[)）]/, `(${override.langPair})`)
    : baseLabel;
  return { srcImg, dstImg, label, langPair };
}
