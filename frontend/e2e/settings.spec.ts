import { createHmac } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";

const EMAIL = "e2e@sportlaunch.local";
const PASSWORD = "e2e-password-123";
const ADMIN_EMAIL = "e2e-admin@sportlaunch.local";
const ADMIN_PASSWORD = "e2e-admin-123";
// Test-only TOTP seed set by e2e/seed_e2e.py — never a real credential.
const ADMIN_TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP";

const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
function base32Decode(input: string): Buffer {
  const clean = input.toUpperCase().replace(/=+$/, "");
  let bits = 0;
  let value = 0;
  const out: number[] = [];
  for (const ch of clean) {
    value = (value << 5) | B32.indexOf(ch);
    bits += 5;
    if (bits >= 8) {
      out.push((value >>> (bits - 8)) & 0xff);
      bits -= 8;
    }
  }
  return Buffer.from(out);
}

function totp(secret: string): string {
  const counter = Math.floor(Date.now() / 1000 / 30);
  const buf = Buffer.alloc(8);
  buf.writeBigUInt64BE(BigInt(counter));
  const digest = createHmac("sha1", base32Decode(secret)).update(buf).digest();
  const offset = digest[digest.length - 1] & 0x0f;
  const code = digest.readUInt32BE(offset) & 0x7fffffff;
  return String(code % 1_000_000).padStart(6, "0");
}

async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByPlaceholder("Email").fill(EMAIL);
  await page.getByPlaceholder("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/programmes/, { timeout: 20_000 });
}

async function openProgramme(page: Page): Promise<string> {
  await page.locator('a[href*="/programmes/"][href$="/overview"]').first().click();
  await page.waitForURL(/\/programmes\/[^/]+\/overview/, { timeout: 20_000 });
  return `/programmes/${/\/programmes\/([^/]+)/.exec(page.url())![1]}`;
}

async function e2ePid(page: Page): Promise<string> {
  return page.evaluate(async () => {
    const r = await fetch("/api/v1/programmes", { credentials: "include" });
    const list = await r.json();
    const p = list.find((x: { id: string }) => x.id === "programme-e2e") ?? list[0];
    return p.id as string;
  });
}

async function patchSettings(page: Page, pid: string, body: Record<string, unknown>) {
  return page.evaluate(async ([p, b]) => {
    const r = await fetch(`/api/v1/programmes/${p}/settings`, {
      method: "PATCH", credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(b),
    });
    const text = await r.text();
    let json: unknown;
    try { json = JSON.parse(text); } catch { json = text; }
    return { status: r.status, body: json as Record<string, unknown> };
  }, [pid, body] as const);
}

async function getProgramme(page: Page, pid: string) {
  return page.evaluate(async (p) => {
    const r = await fetch(`/api/v1/programmes/${p}`, { credentials: "include" });
    return r.json() as Promise<Record<string, unknown>>;
  }, pid);
}

test.describe("Programme settings", () => {
  test("operator can view and edit objective, budget and mode", async ({ page }) => {
    await signIn(page);
    const base = await openProgramme(page);

    await page.goto(`${base}/settings`);
    await expect(page.locator("main h1")).toContainText(/settings/i, { timeout: 20_000 });

    // Read-only fields: programme id, tenant, status, created.
    await expect(page.getByText("Programme ID", { exact: true })).toBeVisible();
    await expect(page.locator("dt", { hasText: "Tenant" })).toBeVisible();
    await expect(page.locator("dt", { hasText: "Created" })).toBeVisible();

    // Goal + budget edit through the real form, then verified after reload.
    const goalInput = page.locator("input").first();
    await goalInput.fill(`E2E objective ${Date.now()}`);
    const budgetInput = page.locator('input[type="number"]').first();
    await budgetInput.fill("750000");
    await page.getByRole("button", { name: /save settings/i }).click();
    await expect(page.getByText("Settings saved.")).toBeVisible({ timeout: 15_000 });

    await page.reload();
    await expect(page.locator('input[type="number"]').first()).toHaveValue("750000", { timeout: 15_000 });
    await expect(page.locator("input").first()).toHaveValue(/E2E objective/, { timeout: 15_000 });
  });

  test("settings API enforces budget, mode and live-confirmation rules", async ({ page }) => {
    test.setTimeout(120_000);
    await signIn(page);
    const pid = await e2ePid(page);
    const before = await getProgramme(page, pid);

    // Negative budget is rejected and nothing changes.
    const neg = await patchSettings(page, pid, { budget: -5 });
    expect(neg.status).toBe(400);
    expect((await getProgramme(page, pid)).budget).toBe(before.budget);

    // A normal member cannot switch to live mode, even with confirmation —
    // live mode is a platform-admin decision.
    const memberLive = await patchSettings(page, pid, { mode: "live", confirm_live: true });
    expect(memberLive.status).toBe(403);
    expect((await getProgramme(page, pid)).mode).toBe(before.mode);

    // Goal update works for the member (programme_settings capability).
    const newGoal = `E2E goal ${Date.now()}`;
    const goalRes = await patchSettings(page, pid, { goal: newGoal });
    expect(goalRes.status).toBe(200);
    expect((await getProgramme(page, pid)).goal).toBe(newGoal);

    // Platform admin: live mode without explicit confirmation is refused.
    const origin = new URL(page.url()).origin;
    const ctx = await page.context().browser()!.newContext();
    try {
      const admin = await ctx.newPage();
      await admin.goto(`${origin}/login`);
      await admin.getByPlaceholder("Email").fill(ADMIN_EMAIL);
      await admin.getByPlaceholder("Password").fill(ADMIN_PASSWORD);
      await admin.getByRole("button", { name: "Sign in" }).click();
      await admin.getByPlaceholder("6-digit code").fill(totp(ADMIN_TOTP_SECRET));
      await admin.getByRole("button", { name: "Verify" }).click();
      await expect(admin).toHaveURL(/\/programmes/, { timeout: 20_000 });

      const noConfirm = await patchSettings(admin, pid, { mode: "live" });
      expect(noConfirm.status).toBe(400);
      expect((await getProgramme(admin, pid)).mode).toBe(before.mode);

      // Confirmed live switch succeeds, then the programme is returned to
      // demo so later specs keep running against the simulator.
      const confirmed = await patchSettings(admin, pid, { mode: "live", confirm_live: true });
      expect(confirmed.status).toBe(200);
      expect((await getProgramme(admin, pid)).mode).toBe("live");

      const backToDemo = await patchSettings(admin, pid, { mode: "demo" });
      expect(backToDemo.status).toBe(200);
      expect((await getProgramme(admin, pid)).mode).toBe("demo");
    } finally {
      await ctx.close();
    }

    // Member view confirms the programme is back in demo mode.
    expect((await getProgramme(page, pid)).mode).toBe("demo");
  });
});
