import type { CreditPackSku } from "@/lib/pricing";

export interface PlatformApiErrorPayload {
  code?: string;
  message?: string;
  detail?: string;
  required_credits?: number;
  current_balance?: number;
  recommended_sku?: CreditPackSku;
}

export class PlatformApiError extends Error {
  status: number;
  code: string;
  payload: PlatformApiErrorPayload;

  constructor(status: number, payload: PlatformApiErrorPayload) {
    super(payload.message || payload.detail || `Request failed (${status})`);
    this.status = status;
    this.code = payload.code || `HTTP_${status}`;
    this.payload = payload;
  }
}

export interface OrderPollStatus {
  order_id: string;
  status: string;
  credits_granted: number;
  credits_balance: number;
  ref_job_id: string | null;
  paid_at: string | null;
}

export interface BillingSummaryPayload {
  credits_balance: number;
  ledger: {
    id: number;
    delta: number;
    balance_after: number;
    tx_type: string;
    ref_job_id: string | null;
    reason: string | null;
    created_at: string;
  }[];
  orders: {
    id: string;
    sku: string;
    amount_cents: number;
    currency: string;
    credits_granted: number;
    status: string;
    paid_at: string | null;
    created_at: string;
  }[];
}

export interface UnlockSuccessPayload {
  ok: boolean;
  charged_credits: number;
  balance_after: number;
  unlocked_pages: number[];
  already_unlocked: boolean;
  task_id: number | null;
}

export async function apiJson<T>(
  input: string,
  init: RequestInit = {},
  fetchImpl: typeof fetch = fetch
): Promise<T> {
  const res = await fetchImpl(input, {
    credentials: "include",
    ...init,
    headers: {
      ...(init.body && !(init.body instanceof FormData) ? { "Content-Type": "application/json" } : {}),
      ...(init.headers || {}),
    },
  });
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  if (!res.ok) {
    throw new PlatformApiError(res.status, (body && typeof body === "object" ? body : {}) as PlatformApiErrorPayload);
  }
  return body as T;
}

export async function sendOtpCode(email: string, fetchImpl: typeof fetch = fetch): Promise<{ ok: boolean; ttl_minutes: number }> {
  return apiJson("/api/v1/auth/otp/send", { method: "POST", body: JSON.stringify({ email }) }, fetchImpl);
}

export async function verifyOtpCode(
  email: string,
  code: string,
  fetchImpl: typeof fetch = fetch
): Promise<{
  user: { id: string; email: string; role: "user" | "admin"; credits_balance: number };
  claimed_guest_jobs: number;
}> {
  return apiJson("/api/v1/auth/otp/verify", { method: "POST", body: JSON.stringify({ email, code }) }, fetchImpl);
}

export async function startCreemCheckout(
  params: { sku: CreditPackSku; ref_job_id?: string; source_slug?: string; page_range?: string },
  fetchImpl: typeof fetch = fetch
): Promise<{ order_id: string; provider: string; checkout_url: string }> {
  return apiJson("/api/v1/billing/checkout", { method: "POST", body: JSON.stringify(params) }, fetchImpl);
}

export async function unlockJobPagesApi(
  jobId: string,
  pageRange?: string,
  fetchImpl: typeof fetch = fetch
): Promise<UnlockSuccessPayload> {
  return apiJson(
    `/api/v1/jobs/${encodeURIComponent(jobId)}/unlock`,
    { method: "POST", body: JSON.stringify({ page_range: pageRange || null }) },
    fetchImpl
  );
}

export async function fetchBillingSummary(fetchImpl: typeof fetch = fetch): Promise<BillingSummaryPayload> {
  return apiJson("/api/v1/billing/summary", { method: "GET" }, fetchImpl);
}

/**
 * Poll GET /api/v1/billing/orders/{order_id} for up to maxWaitMs (default 30s)
 * after returning from Creem Checkout (?checkout=success&order_id=...).
 */
export async function pollOrderUntilPaid(
  orderId: string,
  options: {
    maxWaitMs?: number;
    intervalMs?: number;
    fetchImpl?: typeof fetch;
    sleepImpl?: (ms: number) => Promise<void>;
    nowImpl?: () => number;
  } = {}
): Promise<{ paid: boolean; order: OrderPollStatus | null }> {
  const maxWaitMs = options.maxWaitMs ?? 30_000;
  const intervalMs = options.intervalMs ?? 1_500;
  const fetchImpl = options.fetchImpl ?? fetch;
  const sleepImpl = options.sleepImpl ?? ((ms) => new Promise((r) => setTimeout(r, ms)));
  const nowImpl = options.nowImpl ?? Date.now;

  const deadline = nowImpl() + maxWaitMs;
  let lastOrder: OrderPollStatus | null = null;

  while (true) {
    try {
      const order = await apiJson<OrderPollStatus>(
        `/api/v1/billing/orders/${encodeURIComponent(orderId)}`,
        { method: "GET" },
        fetchImpl
      );
      lastOrder = order;
      if (order.status === "paid") {
        return { paid: true, order };
      }
    } catch (err) {
      if (err instanceof PlatformApiError && (err.status === 401 || err.status === 403 || err.status === 404)) {
        return { paid: false, order: lastOrder };
      }
    }
    if (nowImpl() >= deadline) {
      return { paid: false, order: lastOrder };
    }
    await sleepImpl(intervalMs);
  }
}
