import type { MetadataRoute } from "next";
import { loadPublishedScenarios } from "@/lib/contentStore";
import { DEFAULT_LOCALE, LOCALES, LOCALE_META, absoluteUrl } from "@/lib/i18n";

export default async function sitemap(): Promise<MetadataRoute.Sitemap> {
  const now = new Date();
  const entries: MetadataRoute.Sitemap = [];
  const scenarios = await loadPublishedScenarios();

  const paths = [
    "/",
    "/pricing",
    "/terms",
    "/privacy",
    "/refund",
    ...scenarios.map((s) => `/${s.slug}`),
  ];

  for (const subPath of paths) {
    const languages: Record<string, string> = {};
    for (const loc of LOCALES) {
      languages[LOCALE_META[loc].htmlLang] = absoluteUrl(loc, subPath);
    }
    languages["x-default"] = absoluteUrl(DEFAULT_LOCALE, subPath);

    for (const loc of LOCALES) {
      entries.push({
        url: absoluteUrl(loc, subPath),
        lastModified: now,
        changeFrequency: subPath === "/" || subPath === "/pricing" ? "weekly" : "monthly",
        priority: subPath === "/" ? 1.0 : subPath === "/pricing" ? 0.9 : subPath.startsWith("/translate-") ? 0.85 : 0.4,
        alternates: { languages },
      });
    }
  }
  return entries;
}
