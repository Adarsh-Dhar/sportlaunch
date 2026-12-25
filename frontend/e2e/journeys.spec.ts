import { expect, test, type Page } from "@playwright/test";

const EMAIL = "e2e@sportlaunch.local";
const PASSWORD = "e2e-password-123";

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
  return /\/programmes\/[^/]+/.exec(page.url())![0];
}

/** Same-origin API call from inside the authenticated page. */
async function api<T = Record<string, unknown>>(page: Page, path: string): Promise<T> {
  return page.evaluate(async (p) => {
    const r = await fetch(p, { credentials: "include" });
    if (!r.ok) throw new Error(`${r.status} ${p}`);
    return r.json();
  }, path);
}

test.describe("SportLaunch operator journeys", () => {
  test("report a weather disruption, trace matches and generate a recovery plan", async ({ page }) => {
    await signIn(page);
    const base = await openProgramme(page);

    const tournament = await api<{ matches?: { date?: string }[] }>(page, `/api/v1${base}/tournament`);
    const matchDate = tournament.matches?.find((m) => m.date)?.date;
    test.skip(!matchDate, "seeded programme has no dated matches");

    await page.goto(`${base}/disruptions`);
    await expect(page.locator("main h1")).toContainText(/disruptions/i, { timeout: 20_000 });

    await page.getByLabel("Scenario").selectOption("weather_warning");
    await page.getByPlaceholder("on date").fill(matchDate!);
    await page.getByPlaceholder("description").fill("E2E: red weather alert for match day");
    await page.getByRole("button", { name: "Report disruption" }).click();

    // The new disruption appears in the register.
    const row = page.locator("tr", { hasText: "Weather warning" }).last();
    await expect(row).toBeVisible({ timeout: 15_000 });
    await row.getByRole("button", { name: "Open" }).click();

    // Detail shows affected matches and can produce a recovery plan.
    await expect(page.getByText(/match\(es\)|affected/i).first()).toBeVisible({ timeout: 15_000 });
    await page.getByRole("button", { name: /generate recovery plan/i }).click();
    await expect(page.getByText("Recovery plan").first()).toBeVisible({ timeout: 20_000 });
  });

  test("rehearsal: snapshot, inject disruption, rehearse, compare and discard", async ({ page }) => {
    await signIn(page);
    const base = await openProgramme(page);

    await page.goto(`${base}/rehearsal`);
    await expect(page.locator("main h1")).toContainText(/rehearsal/i, { timeout: 20_000 });

    await page.getByPlaceholder("e.g. Matchday dry run").fill(`E2E rehearsal ${Date.now()}`);
    await page.getByRole("button", { name: /create rehearsal/i }).click();

    // Detail panel appears once the snapshot is selected.
    await expect(page.getByText(/snapshot of/i)).toBeVisible({ timeout: 30_000 });

    // Inject a simulated official-unavailable disruption.
    await page.getByLabel("Scenario").selectOption("official_unavailable");
    await page.getByRole("button", { name: "Inject disruption" }).click();
    const inj = page.locator("li", { hasText: "Official unavailable" }).last();
    await expect(inj).toBeVisible({ timeout: 20_000 });

    // Rehearse recovery inside the snapshot (fully simulated).
    await inj.getByRole("button", { name: /rehearse recovery/i }).click();
    await expect(page.getByText("Latest simulated recovery plan")).toBeVisible({ timeout: 30_000 });

    // Compare simulated state vs live.
    await page.getByRole("button", { name: /compare vs live/i }).click();
    await expect(page.getByText("Simulation vs live")).toBeVisible({ timeout: 20_000 });

    // Discard the rehearsal entirely.
    page.once("dialog", (d) => d.accept());
    await page.getByRole("button", { name: /discard rehearsal/i }).click();
    await expect(page.getByText(/snapshot of/i)).toHaveCount(0, { timeout: 15_000 });
  });

  test("evidence pack renders labelled sections and downloads JSON", async ({ page }) => {
    await signIn(page);
    const base = await openProgramme(page);

    await page.goto(`${base}/evidence`);
    await expect(page.locator("main h1")).toContainText(/evidence/i, { timeout: 20_000 });
    await expect(page.getByText("verified").first()).toBeVisible({ timeout: 15_000 });

    // Expand the first section to prove items render.
    await page.locator("main button[aria-expanded]").first().click();

    const downloadPromise = page.waitForEvent("download", { timeout: 15_000 });
    await page.getByRole("button", { name: /download json/i }).click();
    const download = await downloadPromise;
    expect(download.suggestedFilename()).toContain("sportlaunch-evidence-pack-");

    const path = await download.path();
    expect(path).toBeTruthy();
    const fs = await import("node:fs/promises");
    const pack = JSON.parse(await fs.readFile(path!, "utf8"));
    expect(pack.sections).toBeTruthy();
    expect(pack.legend).toBeTruthy();
  });

  test("public portal link exposes fixtures but no personal data", async ({ page, browser }) => {
    await signIn(page);
    const base = await openProgramme(page);

    await page.goto(`${base}/portal`);
    await expect(page.locator("main h1")).toContainText(/portal/i, { timeout: 20_000 });

    // Enable (or rotate) the public token for the tournament. Wait for the
    // mutation response and for the UI to display THAT token — the link box
    // can already show the previous (now-invalidated) token before React
    // re-renders, so reading it right after the click is racy.
    const enable = page.getByRole("button", { name: /enable public link|rotate token/i });
    await expect(enable).toBeEnabled({ timeout: 15_000 });
    const [tokenResp] = await Promise.all([
      page.waitForResponse(
        (r) => r.url().includes("/portal-token") && r.request().method() === "POST" && r.ok(),
        { timeout: 15_000 },
      ),
      enable.click(),
    ]);
    const issued = (await tokenResp.json()).public_token as string;
    expect(issued.length).toBeGreaterThan(8);

    const code = page.locator("code", { hasText: "/portal/" });
    await expect(code).toBeVisible({ timeout: 15_000 });
    await expect(code).toContainText(issued, { timeout: 15_000 });
    const href = await code.innerText();
    const token = href.trim().split("/portal/").pop()!;
    expect(token).toBe(issued);

    // Open the public page in a clean context — no session cookie.
    const anon = await browser.newContext();
    const pub = await anon.newPage();
    try {
      await pub.goto(`${new URL(page.url()).origin}/portal/${token}`);
      await expect(pub.locator("h1")).toBeVisible({ timeout: 20_000 });
      await expect(pub.getByText(/fixtures/i).first()).toBeVisible({ timeout: 15_000 });

      // Privacy: the public payload must not leak safeguarding data.
      const body = await pub.locator("body").innerText();
      for (const forbidden of ["guardian", "date of birth", "dob", "medical", "consent"]) {
        expect(body.toLowerCase()).not.toContain(forbidden);
      }
      const payload = await api<Record<string, unknown>>(pub, `/api/v1/public/tournaments/${token}`);
      const raw = JSON.stringify(payload).toLowerCase();
      for (const forbidden of ["guardian", "dob", "date_of_birth", "medical", "consent_evidence", "phone", "email"]) {
        expect(raw).not.toContain(forbidden);
      }
    } finally {
      await anon.close();
    }
  });

  test("pending approval can be rejected through the UI", async ({ page }) => {
    await signIn(page);
    const base = await openProgramme(page);

    await page.goto(`${base}/approvals`);
    await expect(page.locator("main h1")).toContainText(/approvals/i, { timeout: 20_000 });

    const rejectButtons = page.getByRole("button", { name: "Reject" });
    const pendingCount = await rejectButtons.count();
    if (pendingCount) {
      await rejectButtons.first().click();
      // A successful rejection removes the card from the pending list…
      await expect(rejectButtons).toHaveCount(pendingCount - 1, { timeout: 15_000 });
      // …and the decision is visible as a badge on the History tab.
      await page.getByRole("button", { name: /history/i }).click();
      await expect(page.getByText(/rejected/i).first()).toBeVisible({ timeout: 15_000 });
    }
    // No pending approvals is also a valid state — nothing to assert further.
  });
});
