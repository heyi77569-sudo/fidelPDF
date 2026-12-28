"use client";

import { useState } from "react";
import { Lock, Mail, ShieldCheck, X } from "lucide-react";
import { createDemoSession, type UserSession } from "@/lib/authStore";
import type { AuthGateReason } from "@/lib/workbenchTypes";
import type { SiteMessages } from "@/messages";

interface AuthModalProps {
  open: boolean;
  reason: AuthGateReason;
  hasActiveJob: boolean;
  messages: SiteMessages;
  onClose: () => void;
  onAuthenticated: (session: UserSession) => void;
}

export function AuthModal({
  open,
  reason,
  hasActiveJob,
  messages,
  onClose,
  onAuthenticated,
}: AuthModalProps) {
  const [email, setEmail] = useState("");
  if (!open) return null;

  const a = messages.auth;
  const title = reason === "export" ? a.exportGateTitle : reason === "unlock" ? a.unlockGateTitle : a.signInTitle;
  const sub = reason === "export" ? a.exportGateSub : reason === "unlock" ? a.unlockGateSub : a.signInSub;

  const completeSignIn = (addr?: string) => {
    const session = createDemoSession(addr || email || "user@fidelpdf.com");
    onAuthenticated(session);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/35 p-4 backdrop-blur-sm">
      <div className="relative w-full max-w-[420px] rounded-3xl border border-black/10 bg-white p-6 shadow-[0_24px_64px_rgba(0,0,0,0.18)]">
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          className="absolute right-4 top-4 flex h-8 w-8 cursor-pointer items-center justify-center rounded-full text-[#6e6e73] hover:bg-black/5 hover:text-[#1d1d1f]"
        >
          <X className="h-4 w-4" />
        </button>

        <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-2xl bg-[#0071e3]/10 text-[#0071e3]">
          <Lock className="h-5 w-5" />
        </div>
        <h2 className="text-[20px] font-extrabold tracking-tight text-[#1d1d1f]">{title}</h2>
        <p className="mt-1.5 text-[13px] leading-relaxed text-[#6e6e73]">{sub}</p>

        {hasActiveJob && (
          <div className="mt-4 flex items-start gap-2 rounded-2xl border border-[#0fb978]/25 bg-[#0fb978]/[0.07] px-3.5 py-2.5 text-[12px] text-[#166534]">
            <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{a.claimNotice}</span>
          </div>
        )}

        <div className="mt-5 space-y-3">
          <button
            type="button"
            onClick={() => completeSignIn("google-user@fidelpdf.com")}
            className="flex h-10 w-full cursor-pointer items-center justify-center gap-2 rounded-full border border-black/15 bg-white text-[13.5px] font-semibold text-[#1d1d1f] transition hover:bg-[#f5f5f7]"
          >
            <span>G</span>
            <span>{a.continueGoogle}</span>
          </button>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              completeSignIn(email);
            }}
            className="space-y-2"
          >
            <div className="relative">
              <Mail className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#86868b]" />
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder={a.emailPlaceholder}
                className="h-10 w-full rounded-full border border-black/15 bg-[#f5f5f7] pl-10 pr-4 text-[13px] text-[#1d1d1f] outline-none focus:border-[#0071e3] focus:bg-white"
              />
            </div>
            <button
              type="submit"
              className="flex h-10 w-full cursor-pointer items-center justify-center rounded-full bg-[#0071e3] text-[13.5px] font-semibold text-white transition hover:bg-[#0077ed]"
            >
              {a.continueEmail}
            </button>
          </form>
        </div>

        <p className="mt-4 text-center text-[11px] leading-relaxed text-[#86868b]">{a.guestModeNote}</p>
      </div>
    </div>
  );
}
