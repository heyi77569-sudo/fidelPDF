import type { Metadata } from "next";
import { AdminConsoleShell } from "@/components/admin/AdminConsoleShell";
import { normalizeLocale } from "@/lib/i18n";

export const metadata: Metadata = {
  title: "Operations Admin Console",
  robots: { index: false, follow: false },
};

export default async function AdminPage({ params }: { params: Promise<{ locale: string }> }) {
  return <AdminConsoleShell locale={normalizeLocale((await params).locale)} />;
}
