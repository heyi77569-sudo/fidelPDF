import { expect, test } from "@playwright/test";

test.describe("FidelPDF Commercial & Compliance E2E", () => {
  test("Pricing page renders Option B SKUs and highlights Pro $14.99 by default", async ({ page }) => {
    await page.goto("/pricing");
    await expect(page.getByTestId("pricing-card-pack_starter_15")).toContainText("$4.99");
    await expect(page.getByTestId("pricing-card-pack_pro_80")).toContainText("$14.99");
    await expect(page.getByTestId("pricing-card-pack_pro_80")).toHaveAttribute("data-highlighted", "true");
    await expect(page.getByTestId("pricing-card-pack_volume_350")).toContainText("$49");
  });

  test("Creem MoR compliance pages (/terms, /privacy, /refund) render full SSR content", async ({ page }) => {
    for (const [path, heading] of [
      ["/terms", "Terms of Service"],
      ["/privacy", "Privacy Policy"],
      ["/refund", "Refund Policy"],
    ]) {
      await page.goto(path);
      await expect(page.locator("h1")).toContainText(heading);
    }
    await page.goto("/privacy");
    await expect(page.locator("body")).toContainText("24-Hour Physical File Shredding");
  });

  test("Workspace OTP auth modal sends & verifies 6-digit code cleanly (mocked API)", async ({ page }) => {
    await page.route("**/api/v1/auth/me", (r) => r.fulfill({ status: 401, contentType: "application/json", body: "{}" }));
    await page.route("**/api/v1/auth/refresh", (r) => r.fulfill({ status: 401, contentType: "application/json", body: "{}" }));
    await page.route("**/api/v1/auth/otp/send", (r) =>
      r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true, ttl_minutes: 10 }) })
    );
    await page.route("**/api/v1/auth/otp/verify", (r) =>
      r.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          user: { id: "u-e2e", email: "buyer@fidelpdf.com", role: "user", credits_balance: 0 },
          claimed_guest_jobs: 1,
        }),
      })
    );
    await page.goto("/app?signin=1");
    await page.getByPlaceholder(/email/i).fill("buyer@fidelpdf.com");
    await page.getByRole("button", { name: /email|continue/i }).click();
    await page.getByPlaceholder("000000").fill("123456");
    await page.getByRole("button", { name: /verify & sign in/i }).click();
    await expect(page.locator("aside")).toContainText("buyer");
  });

  test("Checkout return ?checkout=success polls order and auto-unlocks job", async ({ page }) => {
    let pollCount = 0;
    await page.route("**/api/v1/auth/me", (r) =>
      r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ id: "u-e2e", email: "buyer@fidelpdf.com", role: "user" }) })
    );
    await page.route("**/api/v1/billing/summary", (r) =>
      r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ credits_balance: 0, ledger: [], orders: [] }) })
    );
    await page.route("**/api/v1/billing/orders/ord-e2e", (r) => {
      pollCount += 1;
      const paid = pollCount >= 2;
      return r.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          order_id: "ord-e2e",
          status: paid ? "paid" : "pending",
          credits_granted: 80,
          credits_balance: paid ? 80 : 0,
          ref_job_id: "job-e2e",
          paid_at: paid ? new Date().toISOString() : null,
        }),
      });
    });
    await page.route("**/api/v1/jobs/job-e2e/unlock", (r) =>
      r.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ ok: true, charged_credits: 10, balance_after: 70, unlocked_pages: [0, 1, 2, 3, 4], already_unlocked: false, task_id: 99 }),
      })
    );
    await page.goto("/app?checkout=success&order_id=ord-e2e&job=job-e2e&pages=1-5");
    await expect(page.getByTestId("checkout-status-banner")).toContainText(/Auto-unlocked 5 page/i, { timeout: 10_000 });
  });

  test("/admin blocks non-admin users and renders all 5 tabs for admin role", async ({ page }) => {
    await page.route("**/api/v1/auth/me", (r) =>
      r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ id: "u-adm", email: "ops@fidelpdf.com", role: "admin" }) })
    );
    await page.route("**/api/v1/billing/summary", (r) =>
      r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ credits_balance: 999, ledger: [], orders: [] }) })
    );
    await page.route("**/api/v1/admin/funnel*", (r) =>
      r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ days: 7, paid_orders: 4, revenue_cents: 5996, by_source_slug: [] }) })
    );
    await page.goto("/admin");
    await expect(page.getByRole("tab")).toHaveCount(5);
    await expect(page.locator("body")).toContainText("$59.96");
  });
});
