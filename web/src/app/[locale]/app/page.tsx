import type { Metadata } from "next";
import { Suspense } from "react";
import { WorkbenchShell } from "@/components/app/WorkbenchShell";
import { normalizeLocale } from "@/lib/i18n";
import { getMessages } from "@/messages";

export async function generateMetadata({
  params,
}: {
  params: Promise<{ locale: string }>;
}): Promise<Metadata> {
  const locale = normalizeLocale((await params).locale);
  const m = getMessages(locale);
  return {
    title: `${m.nav.workbench} · FidelPDF`,
    description: m.brandTagline,
    robots: { index: false, follow: false },
  };
}

export default async function WorkbenchAppPage({
  params,
}: {
  params: Promise<{ locale: string }>;
}) {
  const locale = normalizeLocale((await params).locale);
  const messages = getMessages(locale);

  return (
    <Suspense
      fallback={
        <div className="flex h-screen w-screen items-center justify-center bg-[#f5f5f7] text-[13px] text-[#6e6e73]">
          Loading FidelPDF Workbench…
        </div>
      }
    >
      <WorkbenchShell locale={locale} messages={messages} />
    </Suspense>
  );
}
