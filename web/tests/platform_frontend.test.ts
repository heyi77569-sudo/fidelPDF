import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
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
import { loadPublishedScenarios, mergePublishedScenarios, resolveSampleForLocale } from "@/lib/contentStore";
import { uploadPdfAdaptive } from "@/lib/chunkedUpload";
import { ALL_SCENARIOS, HERO_FEATURED_SLUGS } from "@/content/seo";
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

test("uploadPdfAdaptive routes small files directly and chunks large files with retry and resume", async () => {
  // 1) Small file <= threshold -> single POST /api/v1/jobs
  const smallCalls: string[] = [];
  const smallBlob = new Blob([new Uint8Array(64)]);
  const smallRes = await uploadPdfAdaptive(
    Object.assign(smallBlob, { name: "tiny.pdf", lastModified: 1 }),
    {
      dstLang: "zh",
      preset: "general",
      translateImages: false,
      thresholdBytes: 1024,
      storage: null,
      fetchImpl: (async (url: string | URL) => {
        smallCalls.push(String(url));
        return new Response(JSON.stringify({ job_id: "job-small", page_count: 1 }), { status: 200 });
      }) as unknown as typeof fetch,
    }
  );
  assert.deepEqual(smallCalls, ["/api/v1/jobs"]);
  assert.equal(smallRes.job_id, "job-small");

  // 2) Large file > threshold -> resume skips chunk 0, retries transient 502 on chunk 1, completes cleanly
  const memStore = new Map<string, string>();
  const fakeStorage = {
    getItem: (k: string) => memStore.get(k) ?? null,
    setItem: (k: string, v: string) => {
      memStore.set(k, v);
    },
    removeItem: (k: string) => {
      memStore.delete(k);
    },
  };
  const bigBytes = new Uint8Array(250);
  const bigFile = Object.assign(new Blob([bigBytes]), { name: "big.pdf", lastModified: 42 });
  // Pre-seed resume key as if chunk 0 already uploaded before network drop
  fakeStorage.setItem("fidelpdf_up:big.pdf:250:42:zh:general:0", "a".repeat(32));

  const putAttempts: Record<number, number> = {};
  const percents: number[] = [];
  const bigFetch = (async (url: string | URL, init?: RequestInit) => {
    const u = String(url);
    const method = (init?.method || "GET").toUpperCase();
    if (method === "GET" && u.includes(`/api/v1/uploads/${"a".repeat(32)}`)) {
      return new Response(
        JSON.stringify({
          upload_id: "a".repeat(32),
          file_size: 250,
          chunk_size: 100,
          total_chunks: 3,
          uploaded_chunks: [0],
        }),
        { status: 200 }
      );
    }
    const m = u.match(/\/chunks\/(\d+)$/);
    if (method === "PUT" && m) {
      const idx = Number(m[1]);
      putAttempts[idx] = (putAttempts[idx] || 0) + 1;
      // Inject transient 502 on first attempt of chunk 1
      if (idx === 1 && putAttempts[idx] === 1) {
        return new Response("Bad Gateway", { status: 502 });
      }
      return new Response(JSON.stringify({ ok: true, chunk_index: idx }), { status: 200 });
    }
    if (method === "POST" && u.endsWith("/complete")) {
      return new Response(JSON.stringify({ job_id: "job-big", page_count: 12 }), { status: 200 });
    }
    return new Response("Not Found", { status: 404 });
  }) as unknown as typeof fetch;

  const bigRes = await uploadPdfAdaptive(bigFile, {
    dstLang: "zh",
    preset: "general",
    translateImages: false,
    thresholdBytes: 100,
    concurrency: 2,
    maxRetries: 2,
    retryBaseDelayMs: 1,
    storage: fakeStorage,
    fetchImpl: bigFetch,
    onProgress: (p) => percents.push(p.percent),
  });
  assert.equal(bigRes.job_id, "job-big");
  assert.equal(putAttempts[0], undefined); // chunk 0 skipped on resume!
  assert.equal(putAttempts[1], 2); // chunk 1 retried once after 502!
  assert.equal(putAttempts[2], 1);
  assert.equal(percents[percents.length - 1], 100);
  assert.equal(memStore.size, 0); // resume key cleaned on completion
});

test("Locale-aware showcases keep English primary cards free of EN->ZH, unique covers, and zero unused WebPs", () => {
  const pubRoot = path.resolve(process.cwd(), "public");
  assert.equal(HERO_FEATURED_SLUGS.length, 5);

  const primarySrcs = new Map<string, string>();
  const referenced = new Set<string>();

  for (const sc of ALL_SCENARIOS) {
    assert.ok(sc.samples.length > 0, `scenario ${sc.slug} must have samples`);
    const enPrimary = resolveSampleForLocale(sc.samples[0], "en");
    assert.ok(
      !enPrimary.langPair.endsWith("→ ZH") && !enPrimary.langPair.endsWith("→ 中"),
      `English primary showcase for ${sc.slug} must not target Chinese, got ${enPrimary.langPair}`
    );

    const prevOwner = primarySrcs.get(sc.samples[0].srcImg);
    assert.equal(
      prevOwner,
      undefined,
      `Duplicate primary cover ${sc.samples[0].srcImg} between ${prevOwner} and ${sc.slug}`
    );
    primarySrcs.set(sc.samples[0].srcImg, sc.slug);

    if (sc.slug === "translate-technical-manual") {
      assert.equal(sc.samples[0].id, "dji_p14", "Technical manual must lead with DJI Mavic 4 Pro manual, not SDS");
    }

    for (const s of sc.samples) {
      for (const loc of ["en", "zh", "de", "ja"] as const) {
        const resolved = resolveSampleForLocale(s, loc);
        referenced.add(path.resolve(pubRoot, resolved.srcImg.replace(/^\/+/, "")));
        referenced.add(path.resolve(pubRoot, resolved.dstImg.replace(/^\/+/, "")));
        assert.ok(fs.existsSync(path.join(pubRoot, resolved.srcImg)), `missing srcImg ${resolved.srcImg}`);
        assert.ok(fs.existsSync(path.join(pubRoot, resolved.dstImg)), `missing dstImg ${resolved.dstImg}`);
      }
    }
  }

  // Ensure zero orphan WebP files remain under public/seo
  const seoRoot = path.join(pubRoot, "seo");
  const diskWebps: string[] = [];
  const walk = (dir: string) => {
    for (const ent of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, ent.name);
      if (ent.isDirectory()) walk(full);
      else if (ent.name.endsWith(".webp")) diskWebps.push(full);
    }
  };
  walk(seoRoot);
  const orphans = diskWebps.filter((p) => !referenced.has(p));
  assert.deepEqual(orphans, [], `Unused orphan WebP files found: ${orphans.join(", ")}`);
});

test("CanvasPageCard & WorkbenchShell prevent untranslated source flash before translated PNG loads", () => {
  const cardSrc = fs.readFileSync(
    path.resolve(process.cwd(), "src/components/app/CanvasPageCard.tsx"),
    "utf-8"
  );
  const shellSrc = fs.readFileSync(
    path.resolve(process.cwd(), "src/components/app/WorkbenchShell.tsx"),
    "utf-8"
  );

  // CanvasPageCard must gate variant=translated behind !isTranslating, double-buffer via Image(),
  // keep shimmer until first translated PNG loads, and use sourceImgUrl for paywall-locked pages
  assert.match(cardSrc, /if \(side !== "right" \|\| lockedPaywall \|\| isTranslating \|\| !inView\) return;/);
  assert.match(cardSrc, /new window\.Image\(\)/);
  assert.match(cardSrc, /const awaitingFirstTranslated =/);
  assert.match(cardSrc, /side === "left" \|\| lockedPaywall \|\| peekingOriginal/);

  // WorkbenchShell left pane must use fixed stamp=1 (never re-fetch source on page_ready),
  // and job_completed must only clear setRunning(false) in finally after fetching /ir
  assert.match(shellSrc, /side="left"\s+scale=\{zoom\}\s+imageStamp=\{1\}/);
  assert.match(shellSrc, /const readySnapshot = new Map\(pendingReadyPagesRef\.current\)/);
  assert.match(shellSrc, /finally\s*\{\s*setRunning\(false\);\s*\}/);
});
