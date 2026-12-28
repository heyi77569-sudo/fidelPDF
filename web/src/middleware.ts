import { NextRequest, NextResponse } from "next/server";
import { DEFAULT_LOCALE, LOCALES } from "./lib/i18n";

const ALL_LOCALE_PREFIXES = LOCALES;

export function middleware(req: NextRequest) {
  const { pathname } = req.nextUrl;

  // Never intercept API proxy, static assets, or root SEO files (prevents 10MB body buffering).
  if (
    pathname.startsWith("/_next") ||
    pathname.startsWith("/api/") ||
    pathname.startsWith("/seo/") ||
    pathname === "/sitemap.xml" ||
    pathname === "/robots.txt" ||
    pathname === "/favicon.ico" ||
    pathname.includes(".")
  ) {
    return NextResponse.next();
  }

  // Pass through any explicit locale prefix (/en, /zh, /ja, /de) without 308 loops.
  for (const loc of ALL_LOCALE_PREFIXES) {
    if (pathname === `/${loc}` || pathname.startsWith(`/${loc}/`)) {
      return NextResponse.next();
    }
  }

  // Prefixless paths (/, /app, /translate-...) render default English cleanly via rewrite.
  const url = req.nextUrl.clone();
  url.pathname = pathname === "/" ? `/${DEFAULT_LOCALE}` : `/${DEFAULT_LOCALE}${pathname}`;
  return NextResponse.rewrite(url);
}

export const config = {
  matcher: ["/((?!api/|_next/static|_next/image|seo/|favicon\\.ico|robots\\.txt|sitemap\\.xml|logo\\.svg).*)"],
};
