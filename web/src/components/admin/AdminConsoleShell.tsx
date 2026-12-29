"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Activity, BarChart3, CreditCard, FileText, Globe, ShieldAlert } from "lucide-react";
import { BrandLogo } from "@/components/BrandLogo";
import { AdminFunnelTab, AdminOrdersAndUsersTab } from "@/components/admin/AdminFunnelAndOrders";
import { AdminSeoCmsTab } from "@/components/admin/AdminSeoCmsTab";
import { AdminAuditLogsTab, AdminWorkersTab } from "@/components/admin/AdminWorkersAndAudit";
import { fetchCurrentUserSession, type UserSession } from "@/lib/authStore";
import { localePath, type Locale } from "@/lib/i18n";

type AdminTab = "funnel" | "orders" | "workers" | "seo" | "audit";

const TABS: { id: AdminTab; label: string; icon: typeof BarChart3 }[] = [
  { id: "funnel", label: "Funnel & Revenue", icon: BarChart3 },
  { id: "orders", label: "Orders & Credits", icon: CreditCard },
  { id: "workers", label: "Workers & Queue", icon: Activity },
  { id: "seo", label: "SEO CMS (ISR)", icon: Globe },
  { id: "audit", label: "Audit Logs", icon: FileText },
];

export function AdminConsoleShell({ locale }: { locale: Locale }) {
  const [user, setUser] = useState<UserSession | null>(null);
  const [checked, setChecked] = useState(false);
  const [tab, setTab] = useState<AdminTab>("funnel");

  useEffect(() => {
    void fetchCurrentUserSession().then((sess) => {
      setUser(sess);
      setChecked(true);
    });
  }, []);

  if (!checked) {
    return <div className="flex min-h-screen items-center justify-center bg-[#f5f5f7] text-[14px] text-[#6e6e73]">Checking admin session…</div>;
  }

  if (!user || user.role !== "admin") {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#f5f5f7] p-6">
        <div className="max-w-md rounded-3xl border border-black/[0.08] bg-white p-8 text-center shadow-sm">
          <ShieldAlert className="mx-auto h-10 w-10 text-red-500" />
          <h1 className="mt-3 text-[22px] font-extrabold text-[#1d1d1f]">Admin Access Required</h1>
          <p className="mt-2 text-[13.5px] text-[#6e6e73]">
            Sign in with an allowlisted `FIDELPDF_ADMIN_EMAILS` account to access the 5-tab operations console.
          </p>
          <div className="mt-6 flex justify-center gap-3">
            <Link href={`${localePath(locale, "/app")}?signin=1`} className="inline-flex h-10 items-center rounded-full bg-[#0071e3] px-5 text-[13px] font-semibold text-white">
              Sign In
            </Link>
            <Link href={localePath(locale, "/")} className="inline-flex h-10 items-center rounded-full border border-black/15 px-5 text-[13px] font-semibold text-[#1d1d1f]">
              Back Home
            </Link>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-[#f5f5f7] text-[#1d1d1f]">
      <header className="sticky top-0 z-30 border-b border-black/[0.08] bg-white/90 backdrop-blur-xl">
        <div className="mx-auto flex h-14 max-w-[1200px] items-center justify-between px-6">
          <div className="flex items-center gap-3">
            <Link href={localePath(locale, "/")}><BrandLogo /></Link>
            <span className="rounded-full bg-[#0071e3]/10 px-2.5 py-0.5 text-[11px] font-bold text-[#0071e3]">OPS ADMIN</span>
          </div>
          <div className="flex items-center gap-3 text-[12.5px]">
            <span className="text-[#6e6e73]">{user.email}</span>
            <Link href={localePath(locale, "/app")} className="rounded-full border border-black/10 px-3 py-1 font-semibold hover:bg-[#f5f5f7]">
              Workbench
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1200px] px-6 py-6">
        <nav className="mb-6 flex flex-wrap gap-2" role="tablist">
          {TABS.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              onClick={() => setTab(id)}
              className={`inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full px-4 text-[13px] font-semibold transition ${
                tab === id ? "bg-[#1d1d1f] text-white" : "border border-black/10 bg-white text-[#6e6e73] hover:text-[#1d1d1f]"
              }`}
            >
              <Icon className="h-4 w-4" />
              {label}
            </button>
          ))}
        </nav>

        {tab === "funnel" && <AdminFunnelTab />}
        {tab === "orders" && <AdminOrdersAndUsersTab />}
        {tab === "workers" && <AdminWorkersTab />}
        {tab === "seo" && <AdminSeoCmsTab />}
        {tab === "audit" && <AdminAuditLogsTab />}
      </main>
    </div>
  );
}
