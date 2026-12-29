"use client";

import { apiJson } from "@/lib/platformApi";

/**
 * Authenticated session model synchronized with FastAPI stateless JWT HttpOnly cookies.
 * Zero signup free credits (new users start at 0 until they purchase a Credit Pack or get an admin grant).
 */
export interface UserSession {
  id: string;
  email: string;
  name: string;
  role: "user" | "admin";
  plan: "free" | "pro";
  credits: number;
}

const GUEST_KEY = "fidelpdf_guest_id_v1";
const USER_KEY = "fidelpdf_user_session_v1";

export function getOrCreateGuestId(): string {
  if (typeof window === "undefined") return "guest_ssr";
  try {
    const existing = localStorage.getItem(GUEST_KEY);
    if (existing) return existing;
    const id = `guest_${Math.random().toString(36).slice(2, 12)}`;
    localStorage.setItem(GUEST_KEY, id);
    return id;
  } catch {
    return "guest_mem";
  }
}

export function loadUserSession(): UserSession | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = localStorage.getItem(USER_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed.email === "string") {
      return {
        id: String(parsed.id || ""),
        email: parsed.email,
        name: String(parsed.name || parsed.email.split("@")[0] || "User"),
        role: parsed.role === "admin" ? "admin" : "user",
        plan: parsed.plan === "pro" || Number(parsed.credits) > 0 ? "pro" : "free",
        credits: Number.isFinite(Number(parsed.credits)) ? Number(parsed.credits) : 0,
      };
    }
  } catch {
    return null;
  }
  return null;
}

export function saveUserSession(session: UserSession | null): void {
  if (typeof window === "undefined") return;
  try {
    if (!session) localStorage.removeItem(USER_KEY);
    else localStorage.setItem(USER_KEY, JSON.stringify(session));
  } catch {
    // ignore storage quota errors
  }
}

export function buildUserSession(params: {
  id: string;
  email: string;
  role: "user" | "admin";
  credits_balance: number;
}): UserSession {
  const clean = params.email.trim().toLowerCase();
  const credits = Math.max(0, Number(params.credits_balance) || 0);
  const session: UserSession = {
    id: params.id,
    email: clean,
    name: clean.split("@")[0] || "User",
    role: params.role === "admin" ? "admin" : "user",
    plan: credits > 0 ? "pro" : "free",
    credits,
  };
  saveUserSession(session);
  return session;
}

/** Hydrate live session + credits_balance from backend HttpOnly JWT cookies (attempts 1 refresh on 401). */
export async function fetchCurrentUserSession(fetchImpl: typeof fetch = fetch): Promise<UserSession | null> {
  const fetchMe = async () =>
    apiJson<{ id: string; email: string; role: "user" | "admin" }>("/api/v1/auth/me", { method: "GET" }, fetchImpl);

  let me: { id: string; email: string; role: "user" | "admin" } | null = null;
  try {
    me = await fetchMe();
  } catch {
    try {
      await apiJson("/api/v1/auth/refresh", { method: "POST" }, fetchImpl);
      me = await fetchMe();
    } catch {
      saveUserSession(null);
      return null;
    }
  }
  if (!me) return null;

  let credits = 0;
  try {
    const summary = await apiJson<{ credits_balance: number }>("/api/v1/billing/summary", { method: "GET" }, fetchImpl);
    credits = Number(summary.credits_balance || 0);
  } catch {
    // keep 0 if billing endpoint unavailable
  }
  return buildUserSession({ id: me.id, email: me.email, role: me.role, credits_balance: credits });
}

export async function signOutServerSession(fetchImpl: typeof fetch = fetch): Promise<void> {
  try {
    await apiJson("/api/v1/auth/logout", { method: "POST" }, fetchImpl);
  } catch {
    // always clear local cache even if offline
  }
  saveUserSession(null);
}
