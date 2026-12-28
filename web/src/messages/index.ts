import type { Locale } from "@/lib/i18n";
import { deMessages } from "./de";
import { enMessages } from "./en";
import { jaMessages } from "./ja";
import type { SiteMessages } from "./types";
import { zhMessages } from "./zh";

const BUNDLE: Record<Locale, SiteMessages> = {
  en: enMessages,
  zh: zhMessages,
  ja: jaMessages,
  de: deMessages,
};

export function getMessages(locale: Locale): SiteMessages {
  return BUNDLE[locale] || enMessages;
}

export type { SiteMessages };
