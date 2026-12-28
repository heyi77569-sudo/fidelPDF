"use client";

/**
 * Progressive Auth & Guest Session Store (ready to swap in Supabase/Clerk/NextAuth).
 * Supports anonymous guest_id for zero-friction first-3-pages preview, and seamless
 * in-place job claiming upon login so canvas edits are never lost.
 */
export interface UserSession {
  id: string;
  email: string;
  name: string;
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
    if (parsed && typeof parsed.email === "string") return parsed as UserSession;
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

export function createDemoSession(email = "dev@fidelpdf.com"): UserSession {
  const clean = (email || "dev@fidelpdf.com").trim();
  const name = clean.split("@")[0] || "FidelPDF User";
  const session: UserSession = {
    id: `usr_${Math.random().toString(36).slice(2, 10)}`,
    email: clean,
    name,
    plan: "pro",
    credits: 120,
  };
  saveUserSession(session);
  return session;
}
