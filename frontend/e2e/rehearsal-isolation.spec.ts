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

async function api<T = Record<string, unknown>>(page: Page, path: string): Promise<T> {
  return page.evaluate(async (p) => {
    const r = await fetch(p, { credentials: "include" });
    if (!r.ok) throw new Error(`${r.status} ${p}`);
    return r.json();
  }, path);
}

/** Open the tenant programme that has dated matches (the tournament one). */
async function openTournamentProgramme(page: Page): Promise<string> {
  const programmes = await api<{ id: string }[]>(page, "/api/v1/programmes");
  for (const p of programmes) {
    try {
      const t = await api<{ matches?: { date?: string }[] }>(
        page, `/api/v1/programmes/${p.id}/tournament`);
      if ((t.matches ?? []).some((m) => m.date)) {
        await page.goto(`/programmes/${p.id}/overview`);
        await page.waitForURL(/\/programmes\/[^/]+\/overview/, { timeout: 20_000 });
        return `/api/v1/programmes/${p.id}`;
      }
    } catch { /* try next */ }
  }
  await page.locator('a[href*="/programmes/"][href$="/overview"]').first().click();
  await page.waitForURL(/\/programmes\/[^/]+\/overview/, { timeout: 20_000 });
  return `/api/v1/programmes/${/\/programmes\/([^/]+)/.exec(page.url())![1]}`;
}

function normalize(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(normalize);
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      if (k === "computed_at") continue;   // readiness timestamp, not data
      out[k] = normalize(v);
    }
    return out;
  }
  return value;
}

/** Live-state fingerprint across every domain the rehearsal could touch. */
async function liveSnapshot(page: Page, apiBase: string) {
  const endpoints = [
    "tournament", "venues", "workforce", "finance", "procurement",
    "safety", "operations", "participants", "communications",
    "disruptions", "recovery-plans", "approvals", "questions", "tasks",
    "matchday/summary",
  ];
  const snap: Record<string, unknown> = {};
  for (const ep of endpoints) {
    snap[ep] = normalize(await api(page, `${apiBase}/${ep}`));
  }
  return snap;
}

test.describe("Rehearsal isolation", () => {
  test("multiple simultaneous disruptions stay fully isolated from live data", async ({ page }) => {
    test.setTimeout(600_000);
    await signIn(page);
    const apiBase = await openTournamentProgramme(page);
    const pid = apiBase.split("/").pop()!;

    const tournament = await api<{ matches?: Record<string, string>[] }>(page, `${apiBase}/tournament`);
    const match = (tournament.matches ?? []).find((m) => m.date) ?? {};
    const matchDate = String(match.date ?? "");
    test.skip(!matchDate, "seeded programme has no dated matches");

    // Baseline: every live domain record before the rehearsal.
    const before = await liveSnapshot(page, apiBase);

    await page.goto(`/programmes/${pid}/rehearsal`);
    await expect(page.locator("main h1")).toContainText(/rehearsal/i, { timeout: 20_000 });

    // 1. Create a rehearsal snapshot.
    await page.getByPlaceholder("e.g. Matchday dry run").fill(`E2E multi-disruption ${Date.now()}`);
    await page.getByRole("button", { name: /create rehearsal/i }).click();
    await expect(page.getByText(/snapshot of/i)).toBeVisible({ timeout: 30_000 });

    // 2. Inject TWO simultaneous problems: official + venue cancellation.
    await page.getByLabel("Scenario").selectOption("official_unavailable");
    await page.getByRole("button", { name: "Inject disruption" }).click();
    await expect(page.locator("li", { hasText: "Official unavailable" }).last()).toBeVisible({ timeout: 90_000 });

    await page.getByLabel("Scenario").selectOption("venue_cancelled");
    await page.getByRole("button", { name: "Inject disruption" }).click();
    await expect(page.locator("li", { hasText: "Venue cancelled" }).last()).toBeVisible({ timeout: 90_000 });

    // 3. Rehearse recovery for each injected disruption (fully simulated).
    for (const label of ["Official unavailable", "Venue cancelled"]) {
      const item = page.locator("li", { hasText: label }).last();
      await item.getByRole("button", { name: /rehearse recovery/i }).click();
      await expect(page.getByText("Latest simulated recovery plan")).toBeVisible({ timeout: 120_000 });
    }

    // 4. Compare original vs proposed schedule and financial consequences.
    await page.getByRole("button", { name: /compare vs live/i }).click();
    await expect(page.getByText("Simulation vs live")).toBeVisible({ timeout: 60_000 });

    // 5. Discard the rehearsal.
    page.once("dialog", (d) => d.accept());
    await page.getByRole("button", { name: /discard rehearsal/i }).click();
    await expect(page.getByText(/snapshot of/i)).toHaveCount(0, { timeout: 60_000 });

    // 6. PROOF OF ISOLATION: re-read every live domain endpoint and require
    // byte-identical payloads — no live record, booking, payment, email,
    // approval or rehearsal artifact leaked into production data.
    const after = await liveSnapshot(page, apiBase);
    expect(after).toEqual(before);

    // And the live disruptions register gained nothing from the rehearsal.
    const liveDisruptions = await api<Record<string, unknown>[]>(page, `${apiBase}/disruptions`);
    const rehearsalDisruptions = liveDisruptions.filter((d) =>
      String(d.reported_by ?? "").includes("rehearsal") || d.rehearsal_id);
    expect(rehearsalDisruptions).toHaveLength(0);
  });
});
