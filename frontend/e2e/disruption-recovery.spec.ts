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
  officialRole: string;
  officialMatchId: string;
  officialDate: string;
  officialTournament: string;
  venueBooking: string;
  venueId: string;
  venueTournament: string;
  venueDate: string;
  medicalBooking: string;
  medicalDate: string;
  medicalTournament: string;
  orderId: string;
};

async function gather(page: Page, apiBase: string): Promise<Ctx> {
  const tournament = await api<{ matches?: Record<string, string>[]; tournament?: string; name?: string }>(
    page, `${apiBase}/tournament`);
  const matches = (tournament.matches ?? []).filter((m) => m.date);
  const match = matches[0] ?? {};
  const tname = String(match.tournament ?? tournament.tournament ?? tournament.name ?? "");

  // official_unavailable only affects matches that have a real assignment
  // covering them — pick the official/date/match triple that actually exists
  // in workforce data rather than an arbitrary contact.
  const workforce = await api<{ assignments?: Record<string, unknown>[] }>(
    page, `${apiBase}/workforce`);
  let official: Record<string, unknown> = {};
  let officialRole = "referee";
  let officialDate = String(match.date ?? "");
  let officialMatchId = String(match.id ?? "");
  let officialTournament = tname;
  for (const a of workforce.assignments ?? []) {
    if (a.status !== "assigned") continue;
    const covered = matches.find((m) =>
      m.id === a.match ||
      (m.tournament === a.tournament && m.date === a.date));
    if (!covered) continue;
    official = { id: a.contact };
    officialRole = String(a.role ?? "referee");
    officialDate = String(covered.date ?? a.date ?? "");
    officialMatchId = String(covered.id ?? "");
    officialTournament = String(covered.tournament ?? a.tournament ?? tname);
    break;
  }
  if (!official.id) {
    const contacts = await api<Record<string, unknown>[]>(page, `${apiBase}/contacts`);
    official = contacts.find((c) => c.category === "official" && (c.qualified_roles as string[] ?? []).length)
      ?? contacts.find((c) => c.category === "official")
      ?? contacts.find((c) => (c.qualified_roles as string[] ?? []).length)
      ?? contacts[0] ?? {};
  }

  const venues = await api<{ venues?: Record<string, unknown>[]; bookings?: Record<string, unknown>[] }>(
    page, `${apiBase}/venues`);
  // venue_cancelled only affects matches that share the booking's tournament
  // and date AND are covered by a booking on the named venue — pick a
  // confirmed booking that actually aligns with a fixture match, or the
  // disruption legitimately resolves to zero affected matches.
  const venueBookings = venues.bookings ?? [];
  const aligned = venueBookings.find((b) =>
    b.status === "confirmed" && b.tournament && b.date &&
    matches.some((m) => m.tournament === b.tournament && m.date === b.date));
  const booking = aligned
    ?? venueBookings.find((b) => b.status === "confirmed")
    ?? venueBookings[0] ?? {};

  const safety = await api<{ medical_bookings?: Record<string, unknown>[] }>(page, `${apiBase}/safety`);
  // Same alignment rule as venue bookings: the booking's tournament (when
  // set) scopes affected matches, so prefer one whose on_date lands on a
  // real fixture date.
  const medBookings = safety.medical_bookings ?? [];
  const medAligned = medBookings.find((b) =>
    b.status === "confirmed" && typeof b.on_date === "string"
    && /^\d{4}-\d{2}-\d{2}$/.test(String(b.on_date))
    && matches.some((m) => m.date === b.on_date
      && (!b.tournament || m.tournament === b.tournament)));
  const med = medAligned
    ?? medBookings.find((b) => b.status === "confirmed")
    ?? medBookings[0] ?? {};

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
    officialRole,
    officialMatchId,
    officialDate,
    officialTournament,
    venueBooking: String(booking.id ?? ""),
    venueId: String(booking.venue ?? (venues.venues ?? [])[0]?.id ?? ""),
    venueTournament: String(booking.tournament ?? tname),
    venueDate: String(booking.date ?? match.date ?? ""),
    medicalBooking: String(med.id ?? ""),
    medicalDate: String(med.on_date ?? match.date ?? ""),
    medicalTournament: String(med.tournament ?? tname),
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
    fields: (c) => ({ contact_id: c.officialContact, role: c.officialRole, on_date: c.officialDate, match_id: c.officialMatchId, tournament: c.officialTournament }),
    required: (c) => !!(c.officialContact && c.officialDate),
  },
  {
    kind: "venue_cancelled",
    label: "Venue cancelled",
    fields: (c) => ({ booking_id: c.venueBooking, venue_id: c.venueId, tournament: c.venueTournament, on_date: c.venueDate }),
    required: (c) => !!c.venueBooking,
  },
  {
    kind: "medical_cancelled",
    label: "Medical provider cancelled",
    fields: (c) => ({ booking_id: c.medicalBooking, on_date: c.medicalDate, tournament: c.medicalTournament }),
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

      // 1. Record the disruption through the operator UI. The form keeps
      // state between scenarios, so every field must be cleared first —
      // stale ids from the previous scenario would corrupt this one.
      await page.getByLabel("Scenario").selectOption(s.kind);
      for (const f of ["tournament", "on date", "match id", "contact id",
                       "role", "booking id", "venue id", "order id",
                       "alert", "description"]) {
        const input = page.getByPlaceholder(f);
        if (await input.count()) await input.first().fill("");
      }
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

      // 4-5. Generate the deterministic recovery plan. The wait must be
      // exact: "Generate recovery plan" (the button) would otherwise satisfy
      // a substring match before the plan exists.
      await page.getByRole("button", { name: /generate recovery plan/i }).click();
      await expect(page.getByText("Recovery plan", { exact: true }).first())
        .toBeVisible({ timeout: 30_000 });

      // API proof: disruption recorded with affected matches, plan exists.
      const disruptions = await api<Record<string, unknown>[]>(page, `${apiBase}/disruptions`);
      const d = disruptions.find((x) => JSON.stringify(x).includes(tag))!;
      expect(d, `disruption ${s.kind} recorded`).toBeTruthy();
      const affectedMatches = (d!.affected_matches as unknown[]) ?? [];
      expect(
        affectedMatches.length,
        `Expected affected matches for ${s.kind}`
      ).toBeGreaterThan(0);

      const allPlans = await api<Record<string, unknown>[]>(page, `${apiBase}/recovery-plans`);
      const plans = allPlans.filter((p) => p.disruption_id === d!.id);
      expect(plans.length, `recovery plan for ${s.kind}`).toBeGreaterThan(0);
      const plan = plans[0];
      expect((plan.alternatives as unknown[])?.length ?? 0).toBeGreaterThan(0);

      // 6-7. Request human approval for the first action, then approve it.
      // Every scenario must produce an approvable action — a missing button
      // means the plan has no executable recovery path.
      const approveBtn = page.getByRole("button", { name: "Request approval" }).first();
      await expect(approveBtn, `request-approval action for ${s.kind}`).toBeVisible({ timeout: 15_000 });
      await approveBtn.click();
      const approve = page.getByRole("button", { name: "Approve", exact: true }).first();
      await expect(approve).toBeVisible({ timeout: 15_000 });
      await approve.click();
      await page.waitForTimeout(1000);

      // The approved action must be recorded as executed on the plan —
      // approval alone is not proof the recovery ran. Actions that trigger a
      // further policy approval (outbound comms, bookings) report
      // needs_approval; resolve those through the normal approvals flow.
      // NOTE: the plan's executed entry stays frozen at needs_approval —
      // the approval record is the source of truth for the downstream
      // decision, so each approval id is decided at most once.
      const approvalIdsIn = (r: Record<string, unknown>) =>
        [...JSON.stringify((r.data as Record<string, unknown>) ?? {})
          .matchAll(/"approval_id"\s*:\s*"([^"]+)"/g)].map((m) => m[1]);
      const decided = new Set<string>();
      let executed: Record<string, Record<string, unknown>> = {};
      for (let round = 0; round < 6; round++) {
        const updatedPlan = await api<Record<string, unknown>>(
          page, `${apiBase}/recovery-plans/${String(plan.id)}`);
        executed = (updatedPlan.executed as Record<string, Record<string, unknown>>) ?? {};
        const nested = new Set<string>();
        for (const r of Object.values(executed)) {
          if (r.status !== "needs_approval") continue;
          for (const aid of approvalIdsIn(r)) {
            if (!decided.has(aid)) nested.add(aid);
          }
        }
        if (!nested.size) break;
        for (const approvalId of nested) {
          decided.add(approvalId);
          const resp = await page.evaluate(async ([prog, aid]) => {
            const r = await fetch(`/api/v1/approvals/${aid}/decide`, {
              method: "POST", credentials: "include",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ programme: prog, approve: true }),
            });
            return { status: r.status, body: await r.json().catch(() => null) };
          }, [pid, approvalId] as const);
          // An already-decided approval is fine (idempotent re-read); any
          // other failure is a real defect.
          if (resp.status !== 200
              && !/already/.test(JSON.stringify(resp.body ?? ""))) {
            throw new Error(`decide ${approvalId}: ${resp.status} ${JSON.stringify(resp.body)}`);
          }
        }
        await page.waitForTimeout(500);
      }
      const results = Object.values(executed);
      expect(results.length,
        `approved recovery action executed for ${s.kind}`).toBeGreaterThan(0);
      // Every executed action must reach an honest terminal state:
      // succeeded, or needs_approval whose nested approval a human approved.
      // blocked/failed or an undecided approval is a real failure.
      const allApprovals = await api<Record<string, unknown>[]>(
        page, `${apiBase}/approvals?limit=200`);
      const decisionOf = new Map(allApprovals.map((a) => [String(a.id), String(a.decision)]));
      const unresolved = results.filter((r) => {
        if (r.status === "succeeded") return false;
        const ids = approvalIdsIn(r);
        return !ids.length || ids.some((id) => decisionOf.get(id) !== "approved");
      });
      expect(unresolved,
        `unresolved recovery results for ${s.kind}: ${JSON.stringify(results.map((r) => r.status))}`
      ).toEqual([]);
      expect(
        results.some((r) => r.status === "succeeded" || approvalIdsIn(r).length > 0),
        `recovery action reached a real result for ${s.kind}`
      ).toBe(true);

      // 10-11. Readiness is recalculated and an audit record exists.
      const summary = await api(page, `${apiBase}/matchday/summary`);
      expect(summary).toBeTruthy();
      const activity = await api<Record<string, unknown>[]>(page, `${apiBase}/activity?limit=100`);
      expect(activity.some((a) => a.kind === "audit")).toBe(true);
    }

    // Rejection path: a rejected recovery approval causes no execution and
    // leaves the underlying records untouched.
    const disruptions = await api<Record<string, unknown>[]>(page, `${apiBase}/disruptions`);
    const last = disruptions[disruptions.length - 1];
    const lastPlans = await api<Record<string, unknown>[]>(
      page, `${apiBase}/recovery-plans?disruption_id=${String(last.id)}`);
    expect(lastPlans.length, "recovery plan for rejection test").toBeGreaterThan(0);
    const rejPlan = lastPlans[0];

    // Pick a concrete action key from the plan's alternatives that has NOT
    // already been executed by the approval loop above.
    const alts = (rejPlan.alternatives as Record<string, unknown>[]) ?? [];
    const alreadyExecuted = new Set(
      Object.keys((rejPlan.executed as Record<string, unknown>) ?? {}));
    let actionKey = "";
    for (const alt of alts) {
      const actions = (alt.actions as Record<string, unknown>[]) ?? [];
      for (let i = 0; i < actions.length; i++) {
        const key = `${String(alt.key)}:${i}`;
        const akey = String(actions[i].key ?? key);
        if (!alreadyExecuted.has(key) && !alreadyExecuted.has(akey)) {
          actionKey = key;
          break;
        }
      }
      if (actionKey) break;
    }
    expect(actionKey, "plan exposes an unexecuted action").not.toBe("");

    // Snapshot the records the action could touch before requesting approval.
    const beforeOrders = await api<Record<string, unknown>>(page, `${apiBase}/procurement`);
    const beforeMatches = await api<{ matches?: Record<string, unknown>[] }>(
      page, `${apiBase}/tournament`);

    // Request approval for that exact action, then reject it.
    const approval = await page.evaluate(async ([p, planId, key]) => {
      const r = await fetch(`${p}/recovery-plans/${planId}/request-approval`, {
        method: "POST", credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action_key: key }),
      });
      if (!r.ok) throw new Error(`request-approval ${r.status}`);
      return r.json();
    }, [apiBase, String(rejPlan.id), actionKey] as const);
    expect(approval.id, "recovery approval created").toBeTruthy();

    // Recovery approvals are decided through the programme-nested route
    // (capability: recovery_approvals), not the generic approvals endpoint.
    // A rejection is a successful decision — the route returns
    // {ok: false, decision: "rejected"} with HTTP 200.
    const rej = await page.evaluate(async ([p, aid]) => {
      const r = await fetch(`${p}/recovery/${aid}/decide`, {
        method: "POST", credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approve: false }),
      });
      return { status: r.status, body: await r.json().catch(() => null) };
    }, [apiBase, String(approval.id)] as const);
    expect(rej.status, JSON.stringify(rej.body)).toBe(200);
    expect((rej.body as Record<string, unknown>).decision).toBe("rejected");

    // The rejected approval references THIS plan and action key.
    const rejected = await api<Record<string, unknown>[]>(
      page, `${apiBase}/approvals?decision=rejected`);
    const rejApproval = rejected.find((a) => a.id === approval.id);
    expect(rejApproval, "rejected approval recorded").toBeTruthy();
    expect(rejApproval!.tool).toBe("recovery_action");
    const rejArgs = rejApproval!.args as Record<string, unknown>;
    expect(rejArgs.plan_id).toBe(rejPlan.id);
    expect(rejArgs.action_key).toBe(actionKey);

    // The action was NOT executed and live records are unchanged.
    const afterPlan = await api<Record<string, unknown>>(
      page, `${apiBase}/recovery-plans/${String(rejPlan.id)}`);
    const afterExecuted = (afterPlan.executed as Record<string, unknown>) ?? {};
    expect(afterExecuted[actionKey],
      `rejected action ${actionKey} must not be executed`).toBeUndefined();

    const afterOrders = await api<Record<string, unknown>>(page, `${apiBase}/procurement`);
    const afterMatches = await api<{ matches?: Record<string, unknown>[] }>(
      page, `${apiBase}/tournament`);
    expect(JSON.stringify(afterOrders.orders ?? afterOrders))
      .toBe(JSON.stringify(beforeOrders.orders ?? beforeOrders));
    expect(JSON.stringify(afterMatches.matches ?? []))
      .toBe(JSON.stringify(beforeMatches.matches ?? []));

    expect(skippedScenarios, "scenarios missing prerequisite data").toEqual([]);
  });
});
