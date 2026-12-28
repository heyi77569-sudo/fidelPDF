"use client";

import { useEffect } from "react";

export function LocaleLangSync({ htmlLang }: { htmlLang: string }) {
  useEffect(() => {
    if (typeof document !== "undefined" && htmlLang) {
      document.documentElement.lang = htmlLang;
    }
  }, [htmlLang]);
  return null;
}
