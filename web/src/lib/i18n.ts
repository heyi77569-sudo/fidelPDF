import type { Metadata } from "next";

export const LOCALES = ["en", "zh", "ja", "de"] as const;
export type Locale = (typeof LOCALES)[number];
export const DEFAULT_LOCALE: Locale = "en";

export const SITE_URL = (process.env.NEXT_PUBLIC_SITE_URL || "https://fidelpdf.com").replace(/\/+$/, "");

export const LOCALE_META: Record<Locale, { label: string; native: string; htmlLang: string; ogLocale: string }> = {
  en: { label: "English", native: "EN", htmlLang: "en", ogLocale: "en_US" },
  zh: { label: "中文", native: "中文", htmlLang: "zh-CN", ogLocale: "zh_CN" },
  ja: { label: "日本語", native: "日本語", htmlLang: "ja", ogLocale: "ja_JP" },
  de: { label: "Deutsch", native: "DE", htmlLang: "de", ogLocale: "de_DE" },
};

export function isLocale(value: string): value is Locale {
  return (LOCALES as readonly string[]).includes(value);
}

export function normalizeLocale(value: string | undefined): Locale {
  return value && isLocale(value) ? value : DEFAULT_LOCALE;
}

/** Build public URL path: default English has no prefix; other locales use /{locale}. */
export function localePath(locale: Locale, subPath = "/"): string {
  const clean = subPath.startsWith("/") ? subPath : `/${subPath}`;
  if (locale === DEFAULT_LOCALE) return clean;
  if (clean === "/") return `/${locale}`;
  return `/${locale}${clean}`;
}

export function absoluteUrl(locale: Locale, subPath = "/"): string {
  return `${SITE_URL}${localePath(locale, subPath)}`;
}

export function buildAlternates(locale: Locale, subPath = "/"): Metadata["alternates"] {
  const languages: Record<string, string> = {};
  for (const loc of LOCALES) {
    languages[LOCALE_META[loc].htmlLang] = absoluteUrl(loc, subPath);
  }
  languages["x-default"] = absoluteUrl(DEFAULT_LOCALE, subPath);
  return {
    canonical: absoluteUrl(locale, subPath),
    languages,
  };
}
