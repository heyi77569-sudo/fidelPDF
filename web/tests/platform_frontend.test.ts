import assert from "node:assert/strict";
import test from "node:test";

import {
  CREDIT_PACKS,
  pageCreditCost,
  parseUiPageRange,
  recommendSkuForDeficit,
} from "@/lib/pricing";
import {
  PlatformApiError,
  pollOrderUntilPaid,
  sendOtpCode,
  unlockJobPagesApi,
  verifyOtpCode,
} from "@/lib/platformApi";
import { loadPublishedScenarios, mergePublishedScenarios } from "@/lib/contentStore";
import { ALL_SCENARIOS } from "@/content/seo";
import robots from "@/app/robots";

test("Option B pricing SKUs and deficit auto-highlight thresholds match SSOT", () => {
  assert.deepEqual(
    CREDIT_PACKS.map((p) => [p.sku, p.credits, p.amountCents]),
    [
      ["pack_starter_15", 15, 499],
      ["pack_pro_80", 80, 1499],
      ["pack_studio_350", 350, 4900],
    ]
  );
  assert.equal(recommendSkuForDeficit(15, 0), "pack_starter_15");
  assert.equal(recommendSkuForDeficit(16, 0), "pack_pro_80");
  assert.equal(recommendSkuForDeficit(80, 0), "pack_pro_80");
  assert.equal(recommendSkuForDeficit(81, 0), "pack_studio_350");
  assert.equal(recommendSkuForDeficit(25, 15), "pack_starter_15");
});

test("Transparent page pricing and custom 1-based page range parser", () => {
  assert.equal(pageCreditCost("blank", false), 0);
  assert.equal(pageCreditCost("blank", true), 0);
  assert.equal(pageCreditCost("native_vector", false), 1);
  assert.equal(pageCreditCost("native_vector", true), 2);
  assert.equal(pageCreditCost("ocr_inpainted", false), 2);

  assert.deepEqual(parseUiPageRange("", 4), [0, 1, 2, 3]);
  assert.deepEqual(parseUiPageRange("1-3, 6, 2", 10), [0, 1, 2, 5]);
  assert.deepEqual(parseUiPageRange("9-20", 10), [8, 9]);
});

test("pollOrderUntilPaid resolves once webhook marks order paid and stops on 30s timeout", async () => {
  let calls = 0;
  let clock = 1_000;
  const fakeFetch = (async () => {
    calls += 1;
    const status = calls >= 3 ? "paid" : "pending";
    return new Response(
      JSON.stringify({
        order_id: "ord-1",
        status,
        credits_granted: 80,
        credits_balance: status === "paid" ? 80 : 0,
        ref_job_id: "job-1",
        paid_at: status === "paid" ? "2026-12-29T00:00:00Z" : null,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  }) as unknown as typeof fetch;

  const res = await pollOrderUntilPaid("ord-1", {
    maxWaitMs: 30_000,
    intervalMs: 1_500,
    fetchImpl: fakeFetch,
    nowImpl: () => clock,
    sleepImpl: async (ms) => {
      clock += ms;
    },
  });
  assert.equal(res.paid, true);
  assert.equal(calls, 3);
  assert.equal(res.order?.credits_balance, 80);

  // Timeout path when order stays pending beyond 30s
  let tClock = 0;
  const alwaysPending = (async () =>
    new Response(
      JSON.stringify({ order_id: "ord-2", status: "pending", credits_granted: 15, credits_balance: 0, ref_job_id: null, paid_at: null }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    )) as unknown as typeof fetch;
  const timedOut = await pollOrderUntilPaid("ord-2", {
    maxWaitMs: 30_000,
    intervalMs: 10_000,
    fetchImpl: alwaysPending,
    nowImpl: () => tClock,
    sleepImpl: async (ms) => {
      tClock += ms;
    },
  });
  assert.equal(timedOut.paid, false);
  assert.ok(tClock >= 30_000);
});

test("OTP & 402 unlock API clients surface structured PlatformApiError", async () => {
  const okOtp = (async () =>
    new Response(JSON.stringify({ ok: true, ttl_minutes: 10 }), { status: 200 })) as unknown as typeof fetch;
  assert.equal((await sendOtpCode("a@b.com", okOtp)).ttl_minutes, 10);

  const okVerify = (async () =>
    new Response(
      JSON.stringify({ user: { id: "u1", email: "a@b.com", role: "user", credits_balance: 0 }, claimed_guest_jobs: 2 }),
      { status: 200 }
    )) as unknown as typeof fetch;
  const verified = await verifyOtpCode("a@b.com", "123456", okVerify);
  assert.equal(verified.claimed_guest_jobs, 2);
  assert.equal(verified.user.credits_balance, 0);

  const err402 = (async () =>
    new Response(
      JSON.stringify({ code: "ERR_INSUFFICIENT_CREDITS", required_credits: 40, current_balance: 5, recommended_sku: "pack_pro_80" }),
      { status: 402 }
    )) as unknown as typeof fetch;
  await assert.rejects(
    () => unlockJobPagesApi("job-1", "1-20", err402),
    (err: unknown) =>
      err instanceof PlatformApiError && err.status === 402 && err.payload.recommended_sku === "pack_pro_80"
  );
});

test("Option B contentStore merges PG scenarios, adds dynamic slugs, and falls back when offline", async () => {
  const baseCount = ALL_SCENARIOS.length;
  const samplePayload = {
    preset: "contract_finance",
    copy: {
      en: { metaTitle: "Invoice PDF Translator", h1: "Translate Invoice PDFs" },
      zh: { metaTitle: "发票 PDF 翻译", h1: "高保真翻译发票 PDF" },
      ja: { metaTitle: "請求書 PDF 翻訳", h1: "請求書 PDF を翻訳" },
      de: { metaTitle: "Rechnung PDF Übersetzen", h1: "Rechnungen als PDF übersetzen" },
    },
  };
  const merged = mergePublishedScenarios(ALL_SCENARIOS, [{ slug: "translate-invoice", payload: samplePayload }]);
  assert.equal(merged.length, baseCount + 1);
  assert.equal(merged.find((s) => s.slug === "translate-invoice")?.copy.en.headline, "Translate Invoice PDFs");

  const loaded = await loadPublishedScenarios({
    apiOrigin: "http://127.0.0.1:8000",
    fetchImpl: (async () =>
      new Response(JSON.stringify({ scenarios: [{ slug: "translate-invoice", payload: samplePayload }] }), {
        status: 200,
      })) as unknown as typeof fetch,
  });
  assert.equal(loaded.length, baseCount + 1);

  const offlineFallback = await loadPublishedScenarios({
    apiOrigin: "http://127.0.0.1:9",
    fetchImpl: (async () => {
      throw new Error("ECONNREFUSED");
    }) as unknown as typeof fetch,
  });
  assert.equal(offlineFallback.length, baseCount);

  const r = robots();
  const disallow = Array.isArray(r.rules) ? r.rules[0].disallow : r.rules.disallow;
  assert.ok(Array.isArray(disallow) && disallow.includes("/admin"));
});
