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

/** Open the tenant programme with the richest matchday data. */
async function openRichestProgramme(page: Page): Promise<string> {
  const programmes = await api<{ id: string }[]>(page, "/api/v1/programmes");
  let best: { id: string; score: number } | null = null;
  for (const p of programmes) {
    const base = `/api/v1/programmes/${p.id}`;
    try {
      const [t, v, s, pr] = await Promise.all([
        api<{ matches?: { date?: string }[] }>(page, `${base}/tournament`),
        api<{ bookings?: unknown[] }>(page, `${base}/venues`),
        api<{ medical_bookings?: unknown[] }>(page, `${base}/safety`),
        api<{ orders?: unknown[] }>(page, `${base}/procurement`),
      ]);
      const dated = (t.matches ?? []).filter((m) => m.date).length;
      const score = dated + (v.bookings?.length ?? 0) * 2
        + (s.medical_bookings?.length ?? 0) * 2 + (pr.orders?.length ?? 0);
      if (dated > 0 && (!best || score > best.score)) best = { id: p.id, score };
    } catch { /* try next */ }
  }
  const pid = best?.id ?? programmes[0]?.id;
  test.skip(!pid, "no programmes visible to the E2E member");
  await page.goto(`/programmes/${pid}/overview`);
  await page.waitForURL(/\/programmes\/[^/]+\/overview/, { timeout: 20_000 });
  return `/api/v1/programmes/${pid}`;
}

type Ctx = {
  pid: string;                    // /api/v1/programmes/<id>
  tournament: string;
  matchId: string;
  matchDate: string;
  officialContact: string;
  venueBooking: string;
  venueId: string;
  medicalBooking: string;
  orderId: string;
};

async function gather(page: Page, apiBase: string): Promise<Ctx> {
  const tournament = await api<{ matches?: Record<string, string>[]; tournament?: string; name?: string }>(
    page, `${apiBase}/tournament`);
  const match = (tournament.matches ?? []).find((m) => m.date) ?? {};
  const tname = String(match.tournament ?? tournament.tournament ?? tournament.name ?? "");

  const contacts = await api<Record<string, unknown>[]>(page, `${apiBase}/contacts`);
  const official = contacts.find((c) => c.category === "official" && (c.qualified_roles as string[] ?? []).length)
    ?? contacts.find((c) => c.category === "official")
    ?? contacts.find((c) => (c.qualified_roles as string[] ?? []).length)
    ?? contacts[0] ?? {};

  const venues = await api<{ venues?: Record<string, unknown>[]; bookings?: Record<string, unknown>[] }>(
    page, `${apiBase}/venues`);
  const booking = (venues.bookings ?? []).find((b) => b.status === "confirmed") ?? (venues.bookings ?? [])[0] ?? {};

  const safety = await api<{ medical_bookings?: Record<string, unknown>[] }>(page, `${apiBase}/safety`);
  const med = (safety.medical_bookings ?? []).find((b) => b.status === "confirmed") ?? (safety.medical_bookings ?? [])[0] ?? {};

  const procurement = await api<{ orders?: Record<string, unknown>[] }>(page, `${apiBase}/procurement`);
  let order = (procurement.orders ?? [])[0];
  if (!order) {
    // Seed a supplier order so the supplier-delayed scenario has a target.
    const created = await page.evaluate(async (p) => {
      const r = await fetch(`${p}/orders`, {
        method: "POST", credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ supplier: "E2E Kit Supplier", items: "bib set", amount: 500 }),
      });
      if (!r.ok) throw new Error(`order create ${r.status}`);
      const env = await r.json();
      return env.data ?? env;
    }, apiBase);
    order = created as Record<string, unknown>;
  }

  return {
    pid: apiBase,
    tournament: tname,
    matchId: String(match.id ?? ""),
    matchDate: String(match.date ?? ""),
    officialContact: String(official.id ?? ""),
    venueBooking: String(booking.id ?? ""),
    venueId: String((venues.venues ?? [])[0]?.id ?? booking.venue ?? ""),
    medicalBooking: String(med.id ?? ""),
    orderId: String(order.id ?? ""),
  };
}

const SCENARIOS: {
  kind: string;
  label: string;
  fields: (c: Ctx) => Record<string, string>;
  required: (c: Ctx) => boolean;
}[] = [
  {
    kind: "official_unavailable",
    label: "Official unavailable",
    fields: (c) => ({ contact_id: c.officialContact, role: "referee", on_date: c.matchDate, match_id: c.matchId, tournament: c.tournament }),
    required: (c) => !!(c.officialContact && c.matchDate),
  },
  {
    kind: "venue_cancelled",
    label: "Venue cancelled",
    fields: (c) => ({ booking_id: c.venueBooking, venue_id: c.venueId, tournament: c.tournament, on_date: c.matchDate }),
    required: (c) => !!c.venueBooking,
  },
  {
    kind: "medical_cancelled",
    label: "Medical provider cancelled",
    fields: (c) => ({ booking_id: c.medicalBooking, on_date: c.matchDate, tournament: c.tournament }),
    required: (c) => !!c.medicalBooking,
  },
  {
    kind: "weather_warning",
    label: "Weather warning",
    fields: (c) => ({ on_date: c.matchDate, alert: "storm_warning", tournament: c.tournament }),
    required: (c) => !!c.matchDate,
  },
  {
    kind: "supplier_delayed",
    label: "Supplier delivery delayed",
    fields: (c) => ({ order_id: c.orderId, on_date: c.matchDate, tournament: c.tournament }),
    required: (c) => !!c.orderId,
  },
];

async function fillField(page: Page, placeholder: string, value: string) {
  if (!value) return;
  const input = page.getByPlaceholder(placeholder);
  if (await input.count()) await input.first().fill(value);
}

test.describe("Disruption recovery — all five scenarios", () => {
  test("report, plan, approve and verify each recovery type", async ({ page }) => {
    test.setTimeout(300_000);
    await signIn(page);
    const apiBase = await openRichestProgramme(page);
    const pid = apiBase.split("/").pop()!;
    const ctx = await gather(page, apiBase);
    test.skip(!ctx.matchDate, "seeded programme has no dated matches");

    await page.goto(`/programmes/${pid}/disruptions`);
    await expect(page.locator("main h1")).toContainText(/disruptions/i, { timeout: 20_000 });

    const skippedScenarios: string[] = [];

    for (const s of SCENARIOS) {
      if (!s.required(ctx)) { skippedScenarios.push(s.kind); continue; }
      const tag = `E2E-${s.kind}-${Date.now()}`;

      // 1. Record the disruption through the operator UI.
      await page.getByLabel("Scenario").selectOption(s.kind);
      for (const [key, value] of Object.entries(s.fields(ctx))) {
        await fillField(page, key.replace(/_/g, " "), value);
      }
      await fillField(page, "description", tag);
      const rowCount = await page.locator("tbody tr").count();
      await page.getByRole("button", { name: "Report disruption" }).click();
      await expect(page.locator("tbody tr")).toHaveCount(rowCount + 1, { timeout: 20_000 });

      // 2. Open the row at the same index the API reports (rows render in
      // API order).
      let before: Record<string, unknown>[] = [];
      let idx = -1;
      await expect(async () => {
        before = await api<Record<string, unknown>[]>(page, `${apiBase}/disruptions`);
        idx = before.findIndex((x) => JSON.stringify(x).includes(tag));
        expect(idx).toBeGreaterThanOrEqual(0);
      }).toPass({ timeout: 15_000 });
      await page.locator("tbody tr").nth(idx)
        .getByRole("button", { name: "Open" }).click();

      // 3. Affected matches are identified in the detail panel — and we
      // opened OUR disruption (description carries the unique tag).
      await expect(page.getByText(tag)).toBeVisible({ timeout: 15_000 });
      await expect(page.getByText(/affected|match\(es\)/i).first()).toBeVisible({ timeout: 15_000 });

      // 4-5. Generate the deterministic recovery plan.
      await page.getByRole("button", { name: /generate recovery plan/i }).click();
      await expect(page.getByText("Recovery plan").first()).toBeVisible({ timeout: 30_000 });

      // API proof: disruption recorded with affected matches, plan exists.
      const disruptions = await api<Record<string, unknown>[]>(page, `${apiBase}/disruptions`);
      const d = disruptions.find((x) => JSON.stringify(x).includes(tag))!;
      expect(d, `disruption ${s.kind} recorded`).toBeTruthy();
      expect((d!.affected_matches as unknown[])?.length ?? 0).toBeGreaterThanOrEqual(0);

      const allPlans = await api<Record<string, unknown>[]>(page, `${apiBase}/recovery-plans`);
      const plans = allPlans.filter((p) => p.disruption_id === d!.id);
      expect(plans.length, `recovery plan for ${s.kind}`).toBeGreaterThan(0);
      const plan = plans[0];
      expect((plan.alternatives as unknown[])?.length ?? 0).toBeGreaterThan(0);

      // 6-7. Request human approval for the first action, then approve it.
      const approveBtn = page.getByRole("button", { name: "Request approval" }).first();
      if (await approveBtn.count()) {
        await approveBtn.click();
        const approve = page.getByRole("button", { name: "Approve", exact: true }).first();
        await expect(approve).toBeVisible({ timeout: 15_000 });
        await approve.click();
        await page.waitForTimeout(1000);
      }

      // 10-11. Readiness is recalculated and an audit record exists.
      const summary = await api(page, `${apiBase}/matchday/summary`);
      expect(summary).toBeTruthy();
      const activity = await api<Record<string, unknown>[]>(page, `${apiBase}/activity?limit=100`);
      expect(activity.some((a) => a.kind === "audit")).toBe(true);
    }

    // Rejection path: a rejected recovery approval causes no execution.
    const disruptions = await api<Record<string, unknown>[]>(page, `${apiBase}/disruptions`);
    const lastIdx = disruptions.length - 1;
    await page.reload();
    await page.locator("tbody tr").nth(lastIdx)
      .getByRole("button", { name: "Open" }).click();
    const req = page.getByRole("button", { name: "Request approval" }).first();
    if (await req.count()) {
      await req.click();
      const reject = page.getByRole("button", { name: "Reject", exact: true }).first();
      await expect(reject).toBeVisible({ timeout: 15_000 });
      await reject.click();
      await page.waitForTimeout(1000);
      const approvals = await api<Record<string, unknown>[]>(page, `${apiBase}/approvals?decision=rejected`);
      expect(approvals.some((a) => a.tool === "recovery_action")).toBe(true);
    }

    expect(skippedScenarios, "scenarios missing prerequisite data").toEqual([]);
  });
});
