"use client";

import Link from "next/link";
import {
  BarChart3,
  BookOpen,
  Code2,
  CreditCard,
  FileText,
  History,
  LogIn,
  LogOut,
  PanelLeftClose,
  PanelLeftOpen,
  Shield,
} from "lucide-react";
import { BrandLogo } from "@/components/BrandLogo";
import { LOCALES, LOCALE_META, localePath, type Locale } from "@/lib/i18n";
import type { UserSession } from "@/lib/authStore";
import type { SidebarTab } from "@/lib/workbenchTypes";
import type { SiteMessages } from "@/messages";

const NAV_LABELS: Record<Locale, Record<SidebarTab, string>> = {
  zh: { translate: "文档翻译", history: "翻译历史", glossary: "术语库", billing: "充值与账单", usage: "使用统计", api: "API 接入" },
  en: { translate: "Translate", history: "History", glossary: "Glossary", billing: "Billing", usage: "Usage", api: "API" },
  ja: { translate: "文書翻訳", history: "翻訳履歴", glossary: "用語集", billing: "請求・チャージ", usage: "利用統計", api: "API 連携" },
  de: { translate: "Übersetzen", history: "Verlauf", glossary: "Glossar", billing: "Abrechnung", usage: "Statistik", api: "API" },
};

const SOON_TAG: Record<Locale, string> = { zh: "后期", en: "Soon", ja: "予定", de: "Bald" };

interface AppSidebarProps {
  locale: Locale;
  messages: SiteMessages;
  activeTab: SidebarTab;
  onSelectTab: (tab: SidebarTab) => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  user: UserSession | null;
  onOpenAuth: () => void;
  onSignOut: () => void;
  historyCount: number;
}

export function AppSidebar({
  locale,
  messages,
  activeTab,
  onSelectTab,
  collapsed,
  onToggleCollapse,
  user,
  onOpenAuth,
  onSignOut,
  historyCount,
}: AppSidebarProps) {
  const labels = NAV_LABELS[locale] || NAV_LABELS.en;
  const items: { id: SidebarTab; icon: typeof FileText; badge?: string }[] = [
    { id: "translate", icon: FileText },
    { id: "history", icon: History, badge: historyCount > 0 ? String(historyCount) : undefined },
    { id: "glossary", icon: BookOpen },
    { id: "billing", icon: CreditCard },
    { id: "usage", icon: BarChart3 },
    { id: "api", icon: Code2, badge: SOON_TAG[locale] },
  ];

  return (
    <aside
      className={`flex h-full shrink-0 flex-col border-r border-black/[0.07] bg-[#f7f7f9]/95 backdrop-blur-2xl transition-all duration-200 ${
        collapsed ? "w-[62px]" : "w-[220px]"
      }`}
    >
      {/* Top Brand + Collapse */}
      <div className="flex h-12 items-center justify-between border-b border-black/[0.06] px-3">
        <Link href={localePath(locale, "/")} className="flex items-center overflow-hidden">
          <BrandLogo compact={collapsed} />
        </Link>
        <button
          type="button"
          onClick={onToggleCollapse}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className="flex h-7 w-7 cursor-pointer items-center justify-center rounded-lg text-[#6e6e73] transition hover:bg-black/5 hover:text-[#1d1d1f]"
        >
          {collapsed ? <PanelLeftOpen className="h-4 w-4" /> : <PanelLeftClose className="h-4 w-4" />}
        </button>
      </div>

      {/* 6 Navigation Modules */}
      <nav className="flex flex-1 flex-col gap-1 p-2">
        {items.map(({ id, icon: Icon, badge }) => {
          const active = activeTab === id;
          return (
            <button
              key={id}
              type="button"
              onClick={() => onSelectTab(id)}
              title={collapsed ? labels[id] : undefined}
              className={`flex h-9 w-full cursor-pointer items-center gap-2.5 rounded-[10px] px-2.5 text-[13px] font-medium transition ${
                active
                  ? "bg-white font-semibold text-[#1d1d1f] shadow-[0_1px_2px_rgba(0,0,0,0.06)] ring-1 ring-black/[0.05]"
                  : "text-[#424245] hover:bg-black/[0.04] hover:text-[#1d1d1f]"
              } ${collapsed ? "justify-center px-0" : ""}`}
            >
              <Icon className={`h-[17px] w-[17px] shrink-0 ${active ? "text-[#0071e3]" : "text-[#6e6e73]"}`} />
              {!collapsed && <span className="flex-1 truncate text-left">{labels[id]}</span>}
              {!collapsed && badge && (
                <span
                  className={`rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${
                    id === "api" ? "bg-black/[0.06] text-[#86868b]" : "bg-[#0071e3]/12 text-[#0071e3]"
                  }`}
                >
                  {badge}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Bottom Locale + Account Slot */}
      <div className="border-t border-black/[0.06] p-2 space-y-2">
        {!collapsed ? (
          <div className="flex items-center justify-between rounded-xl bg-[#f5f5f7] p-1 text-[11px]">
            {LOCALES.map((loc) => (
              <Link
                key={loc}
                href={localePath(loc, "/app")}
                className={`flex-1 rounded-lg py-1 text-center font-semibold transition ${
                  loc === locale ? "bg-white text-[#0071e3] shadow-xs" : "text-[#6e6e73] hover:text-[#1d1d1f]"
                }`}
              >
                {LOCALE_META[loc].native}
              </Link>
            ))}
          </div>
        ) : (
          <Link
            href={localePath(LOCALES[(LOCALES.indexOf(locale) + 1) % LOCALES.length], "/app")}
            title={LOCALE_META[locale].native}
            className="flex h-8 w-full items-center justify-center rounded-xl bg-[#f5f5f7] text-[10.5px] font-bold uppercase text-[#6e6e73] transition hover:text-[#0071e3]"
          >
            {locale}
          </Link>
        )}

        {user?.role === "admin" && !collapsed && (
          <Link
            href={localePath(locale, "/admin")}
            className="flex h-8 w-full items-center justify-center gap-1.5 rounded-xl border border-[#0071e3]/25 bg-[#0071e3]/[0.07] text-[12px] font-semibold text-[#0071e3] transition hover:bg-[#0071e3] hover:text-white"
          >
            <Shield className="h-3.5 w-3.5" /> Admin Console
          </Link>
        )}

        {user ? (
          <div className={`flex items-center gap-2 rounded-xl bg-[#f5f5f7] p-2 ${collapsed ? "justify-center" : ""}`}>
            <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#0071e3] text-[11px] font-bold text-white uppercase">
              {user.name.slice(0, 2)}
            </div>
            {!collapsed && (
              <div className="min-w-0 flex-1">
                <div className="truncate text-[12px] font-semibold text-[#1d1d1f]">{user.name}</div>
                <div className="mac-num text-[11px] text-[#6e6e73]">
                  {messages.auth.creditsLabel}: <span className="font-semibold text-[#0071e3]">{user.credits}</span>
                </div>
              </div>
            )}
            {!collapsed && (
              <button
                type="button"
                onClick={onSignOut}
                title={messages.auth.signOut}
                className="flex h-7 w-7 cursor-pointer items-center justify-center rounded-lg text-[#6e6e73] hover:bg-black/5 hover:text-[#d70015]"
              >
                <LogOut className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        ) : (
          <button
            type="button"
            onClick={onOpenAuth}
            title={messages.nav.signIn}
            className={`flex h-9 w-full cursor-pointer items-center justify-center gap-1.5 rounded-xl bg-[#1d1d1f] text-[12.5px] font-semibold text-white transition hover:bg-black ${
              collapsed ? "px-0" : "px-3"
            }`}
          >
            <LogIn className="h-3.5 w-3.5 shrink-0" />
            {!collapsed && <span>{messages.nav.signIn}</span>}
          </button>
        )}
      </div>
    </aside>
  );
}
