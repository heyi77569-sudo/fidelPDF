import type { MetadataRoute } from "next";
import { getPublishedScenarios } from "@/lib/contentStore";
import { DEFAULT_LOCALE, LOCALES, LOCALE_META, absoluteUrl } from "@/lib/i18n";

export default function sitemap(): MetadataRoute.Sitemap {
  const now = new Date();
  const entries: MetadataRoute.Sitemap = [];

  const paths = ["/", ...getPublishedScenarios().map((s) => `/${s.slug}`)];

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
        changeFrequency: subPath === "/" ? "weekly" : "monthly",
        priority: subPath === "/" ? 1.0 : 0.85,
        alternates: { languages },
      });
    }
  }
  return entries;
}
