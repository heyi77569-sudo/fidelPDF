import { revalidatePath, revalidateTag } from "next/cache";
import { NextRequest, NextResponse } from "next/server";
import { SEO_CACHE_TAG } from "@/lib/contentStore";
import { LOCALES } from "@/lib/i18n";

export const dynamic = "force-dynamic";

/**
 * On-demand ISR revalidation endpoint for the upcoming Operations Admin Console.
 * Protected by FIDELPDF_OPS_SECRET so publishing/updating a scenario or benchmark
 * refreshes static HTML + sitemap immediately without rebuilding the app.
 */
export async function POST(request: NextRequest) {
  const expected = process.env.FIDELPDF_OPS_SECRET || "";
  if (!expected) {
    return NextResponse.json({ error: "FIDELPDF_OPS_SECRET is not configured" }, { status: 503 });
  }
  const auth = request.headers.get("authorization") || "";
  if (auth !== `Bearer ${expected}`) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  let slug = "";
  try {
    const body = (await request.json()) as { slug?: string };
    slug = typeof body.slug === "string" ? body.slug.trim() : "";
  } catch {
    // allow empty body to revalidate home + sitemap
  }

  const revalidated: string[] = [];
  revalidateTag(SEO_CACHE_TAG);
  revalidatePath("/");
  revalidatePath("/sitemap.xml");
  revalidated.push(`tag:${SEO_CACHE_TAG}`, "/", "/sitemap.xml");
  for (const loc of LOCALES) {
    revalidatePath(`/${loc}`);
    revalidated.push(`/${loc}`);
    if (slug) {
      revalidatePath(`/${loc}/${slug}`);
      revalidated.push(`/${loc}/${slug}`);
    }
  }

  return NextResponse.json({ ok: true, revalidated });
}
