import {
  ALL_SCENARIOS,
  HERO_FEATURED_SLUGS,
  SCENARIO_CATEGORY_MAP,
  type ScenarioCategory,
  type ScenarioSpec,
} from "@/content/seo";

/**
 * Server-side Content Repository for Homepage & SEO Scenario Pages.
 *
 * SEO guarantee: always read server-side inside Server Components (SSG / ISR),
 * never via client-side fetch. When the Operations Admin Console (`运维后台`)
 * connects to Postgres/Supabase later, only these functions need to swap their
 * backing query while keeping all routes and JSON-LD 100% static/ISR.
 */
export function getPublishedScenarios(): ScenarioSpec[] {
  return ALL_SCENARIOS;
}

export function getPublishedScenarioBySlug(slug: string): ScenarioSpec | undefined {
  return ALL_SCENARIOS.find((s) => s.slug === slug);
}

export function getHeroFeaturedScenarios(): ScenarioSpec[] {
  const out: ScenarioSpec[] = [];
  for (const slug of HERO_FEATURED_SLUGS) {
    const found = ALL_SCENARIOS.find((s) => s.slug === slug);
    if (found) out.push(found);
  }
  return out.length ? out : ALL_SCENARIOS.slice(0, 4);
}

export function getScenarioCategory(slug: string): Exclude<ScenarioCategory, "all"> {
  return SCENARIO_CATEGORY_MAP[slug] || "brochure";
}

export function extractLangPair(label: string): string {
  const m = label.match(/[（(]([^（）()]*→[^（）()]*)[)）]/);
  return m ? m[1].trim() : "";
}
