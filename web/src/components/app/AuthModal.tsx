"use client";

import { useState } from "react";
import { KeyRound, Loader2, Lock, Mail, ShieldCheck, X } from "lucide-react";
import { buildUserSession, type UserSession } from "@/lib/authStore";
import { PlatformApiError, sendOtpCode, verifyOtpCode } from "@/lib/platformApi";
import type { AuthGateReason } from "@/lib/workbenchTypes";
import type { SiteMessages } from "@/messages";

interface AuthModalProps {
  open: boolean;
  reason: AuthGateReason;
  hasActiveJob: boolean;
  messages: SiteMessages;
  onClose: () => void;
  onAuthenticated: (session: UserSession, claimedGuestJobs?: number) => void;
}

export function AuthModal({
  open,
  reason,
  hasActiveJob,
  messages,
  onClose,
  onAuthenticated,
}: AuthModalProps) {
  const [step, setStep] = useState<"email" | "otp">("email");
  const [email, setEmail] = useState("");
  const [otp, setOtp] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  if (!open) return null;

  const a = messages.auth;
  const title = reason === "export" ? a.exportGateTitle : reason === "unlock" ? a.unlockGateTitle : a.signInTitle;
  const sub = reason === "export" ? a.exportGateSub : reason === "unlock" ? a.unlockGateSub : a.signInSub;

  const startGoogleOAuth = () => {
    const nextPath = typeof window !== "undefined" ? `${window.location.pathname}${window.location.search}` : "/app";
    window.location.href = `/api/v1/auth/google/start?next_path=${encodeURIComponent(nextPath)}`;
  };

  const handleSendOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    const clean = email.trim().toLowerCase();
    if (!clean || !clean.includes("@")) {
      setError("Please enter a valid email address.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await sendOtpCode(clean);
      setStep("otp");
      setOtp("");
    } catch (err) {
      setError(err instanceof PlatformApiError ? err.message : "Failed to send verification code");
    } finally {
      setBusy(false);
    }
  };

  const handleVerifyOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    if (otp.trim().length !== 6) {
      setError("Enter the 6-digit code sent to your email.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const res = await verifyOtpCode(email.trim().toLowerCase(), otp.trim());
      const session = buildUserSession(res.user);
      setStep("email");
      setOtp("");
      onAuthenticated(session, res.claimed_guest_jobs);
    } catch (err) {
      setError(err instanceof PlatformApiError ? err.message : "Verification failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/35 p-4 backdrop-blur-sm" role="dialog" aria-modal="true">
      <div className="relative w-full max-w-[420px] rounded-3xl border border-black/10 bg-white p-6 shadow-[0_24px_64px_rgba(0,0,0,0.18)]">
        <button type="button" onClick={onClose} aria-label="Close" className="absolute right-4 top-4 flex h-8 w-8 cursor-pointer items-center justify-center rounded-full text-[#6e6e73] hover:bg-black/5 hover:text-[#1d1d1f]">
          <X className="h-4 w-4" />
        </button>

        <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-2xl bg-[#0071e3]/10 text-[#0071e3]">
          <Lock className="h-5 w-5" />
        </div>
        <h2 className="text-[20px] font-semibold tracking-[-0.025em] text-[#1d1d1f]">{title}</h2>
        <p className="mt-1.5 text-[13px] leading-relaxed text-[#6e6e73]">{sub}</p>

        {hasActiveJob && (
          <div className="mt-4 flex items-start gap-2 rounded-2xl border border-[#0fb978]/25 bg-[#0fb978]/[0.07] px-3.5 py-2.5 text-[12px] text-[#166534]">
            <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{a.claimNotice}</span>
          </div>
        )}

        {error && (
          <div data-testid="auth-error" className="mt-3 rounded-xl border border-red-500/25 bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700">
            {error}
          </div>
        )}

        <div className="mt-5 space-y-3">
          <button type="button" onClick={startGoogleOAuth} className="flex h-10 w-full cursor-pointer items-center justify-center gap-2 rounded-full border border-black/15 bg-white text-[13.5px] font-semibold text-[#1d1d1f] transition hover:bg-[#f5f5f7]">
            <span className="font-bold text-[#0071e3]">G</span>
            <span>{a.continueGoogle}</span>
          </button>

          {step === "email" ? (
            <form onSubmit={(e) => void handleSendOtp(e)} className="space-y-2">
              <div className="relative">
                <Mail className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#86868b]" />
                <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder={a.emailPlaceholder} className="h-10 w-full rounded-full border border-black/15 bg-[#f5f5f7] pl-10 pr-4 text-[13px] text-[#1d1d1f] outline-none focus:border-[#0071e3] focus:bg-white" />
              </div>
              <button type="submit" disabled={busy} className="flex h-10 w-full cursor-pointer items-center justify-center gap-2 rounded-full bg-[#0071e3] text-[13.5px] font-semibold text-white transition hover:bg-[#0077ed] disabled:opacity-50">
                {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                {a.continueEmail}
              </button>
            </form>
          ) : (
            <form onSubmit={(e) => void handleVerifyOtp(e)} className="space-y-2.5">
              <div className="text-[12px] text-[#6e6e73]">
                6-digit code sent to <b className="text-[#1d1d1f]">{email}</b> (10 min TTL)
              </div>
              <div className="relative">
                <KeyRound className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#86868b]" />
                <input inputMode="numeric" maxLength={6} required value={otp} onChange={(e) => setOtp(e.target.value.replace(/\D/g, "").slice(0, 6))} placeholder="000000" className="h-10 w-full rounded-full border border-black/15 bg-[#f5f5f7] pl-10 pr-4 font-mono text-[15px] tracking-[0.25em] text-[#1d1d1f] outline-none focus:border-[#0071e3] focus:bg-white" />
              </div>
              <button type="submit" disabled={busy} className="flex h-10 w-full cursor-pointer items-center justify-center gap-2 rounded-full bg-[#0071e3] text-[13.5px] font-semibold text-white transition hover:bg-[#0077ed] disabled:opacity-50">
                {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                Verify & Sign In
              </button>
              <button type="button" onClick={() => { setStep("email"); setError(""); }} className="w-full cursor-pointer text-center text-[12px] text-[#6e6e73] hover:text-[#0071e3]">
                Use another email
              </button>
            </form>
          )}
        </div>

        <p className="mt-4 text-center text-[11px] leading-relaxed text-[#86868b]">{a.guestModeNote}</p>
      </div>
    </div>
  );
}
