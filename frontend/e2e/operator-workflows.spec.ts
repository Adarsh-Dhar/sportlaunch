import { createHmac } from "node:crypto";
import { expect, test, type Browser, type Page } from "@playwright/test";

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

/** Every operator workflow page renders its header and real content region. */
const PAGES = [
  "overview", "matchday", "agents", "tasks", "approvals", "activity",
  "community", "sponsorship", "participants", "venues", "workforce",
  "tournament", "finance", "procurement", "safety", "operations",
  "disruptions", "rehearsal", "communications", "reports", "evidence",
  "settings",
];

test.describe("Operator workflow coverage", () => {
  test("all operator pages render for an authenticated member", async ({ page }) => {
    test.setTimeout(300_000);
    await signIn(page);
    const base = await openProgramme(page);

    for (const p of PAGES) {
      await page.goto(`${base}/${p}`);
      const h1 = page.locator("main h1").first();
      await expect(h1, `page ${p}`).toBeVisible({ timeout: 20_000 });
      await expect(h1, `page ${p}`).toHaveText(/\S/);
      // No error boundary / API failure state.
      await expect(page.getByText(/something went wrong|failed to load/i), `page ${p}`)
        .toHaveCount(0);
    }
  });
});

// ---------------------------------------------------------------------------
// Real operator transactions. Every write goes through the v1 API inside the
// authenticated browser session — the same policy-gated domain tools the UI
// calls — and persistence is verified by re-reading the domain endpoints.
// Tier-2/3/4 tool calls return {approval_id}; they are approved through the
// normal human approvals endpoint, exactly like the Approvals page does.
// ---------------------------------------------------------------------------

type ApiResult = { status: number; body: unknown };

async function apiCall(
  page: Page, method: string, path: string, body?: unknown,
): Promise<ApiResult> {
  return page.evaluate(async ([m, p, b]) => {
    const r = await fetch(p, {
      method: m,
      credentials: "include",
      headers: b !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: b !== undefined ? JSON.stringify(b) : undefined,
    });
    const text = await r.text();
    let json: unknown;
    try { json = JSON.parse(text); } catch { json = text; }
    return { status: r.status, body: json };
  }, [method, path, body] as const);
}

async function apiGet<T = Record<string, unknown>>(page: Page, path: string): Promise<T> {
  const r = await apiCall(page, "GET", path);
  if (r.status !== 200) throw new Error(`GET ${path} -> ${r.status}`);
  return r.body as T;
}

/** Pull the record id out of whatever shape a tool returned. */
function rid(res: ApiResult): string {
  const b = res.body as Record<string, unknown> | undefined;
  const data = b?.data as Record<string, unknown> | undefined;
  return String(b?.id ?? data?.id ?? "");
}

/** Run a tool-backed endpoint; approve the returned approval if the policy
 * gate asks for one, then return the final unwrapped data payload. */
async function toolCall(
  page: Page, apiBase: string, pid: string,
  method: string, path: string, body?: unknown,
): Promise<ApiResult> {
  const r = await apiCall(page, method, `${apiBase}${path}`, body);
  const rb = r.body as Record<string, unknown> | undefined;
  const rd = rb?.data as Record<string, unknown> | undefined;
  const approvalId = rb?.approval_id ?? rd?.approval_id;
  if (!approvalId) return r;
  // The decide route is global (/api/v1/approvals/{id}/decide), not nested
  // under the programme — same endpoint the Approvals page posts to.
  const d = await apiCall(page, "POST",
    `/api/v1/approvals/${approvalId}/decide`,
    { programme: pid, approve: true });
  if (d.status !== 200) {
    return { status: d.status, body: { error: `approve ${approvalId}: ${JSON.stringify(d.body)}` } };
  }
  const db = d.body as Record<string, unknown> | undefined;
  const result = ((db?.result ?? {}) as Record<string, unknown>);
  if (result.status === "blocked" || result.status === "failed") {
    return { status: 400, body: { error: result.error ?? result.status } };
  }
  return { status: 200, body: result.data ?? result };
}

async function e2eProgramme(page: Page): Promise<{ apiBase: string; pid: string }> {
  const programmes = await apiGet<{ id: string }[]>(page, "/api/v1/programmes");
  const prog = programmes.find((p) => p.id === "programme-e2e") ?? programmes[0];
  if (!prog) throw new Error("no programmes visible to the E2E member");
  return {
    apiBase: `/api/v1/programmes/${prog.id}`,
    pid: prog.id,
  };
}

async function firstTournament(page: Page, apiBase: string) {
  return apiGet<{ tournament?: Record<string, unknown> | null;
    tournament_ref?: string; teams?: Record<string, unknown>[];
    matches?: Record<string, unknown>[] }>(page, `${apiBase}/tournament`);
}

/** The tournament that actually has dated matches — weather checks, staffing
 * and eligibility all resolve against match dates, so tests must use this one
 * rather than whichever tournament record sorts first. */
async function primaryTournament(page: Page, apiBase: string) {
  const t = await firstTournament(page, apiBase);
  const m = (t.matches ?? []).find((x) => x.date);
  return {
    name: String(m?.tournament ?? t.tournament?.name ??
      t.tournament?.canonical_name ?? ""),
    matchId: String(m?.id ?? ""),
    matchDate: String(m?.date ?? ""),
    teams: (t.teams ?? []).filter((x) => !m || x.tournament === m.tournament),
    matches: t.matches ?? [],
  };
}

/** Poll an endpoint until predicate passes or timeout — used for inbound
 * replies that only exist when the agent/mail worker is running. */
async function pollFor<T>(
  page: Page, path: string, pick: (data: T) => unknown,
  timeoutMs = 45_000, intervalMs = 3_000,
): Promise<unknown> {
  const deadline = Date.now() + timeoutMs;
  let last: unknown = null;
  while (Date.now() < deadline) {
    try {
      last = pick(await apiGet<T>(page, path));
      if (last) return last;
    } catch { /* retry */ }
    await page.waitForTimeout(intervalMs);
  }
  return last;
}

/** Sign the platform admin in on a fresh browser context (separate session
 * cookie from the member page). Returns the admin page. */
async function adminSession(browser: Browser, origin: string): Promise<Page> {
  const ctx = await browser.newContext();
  const admin = await ctx.newPage();
  await admin.goto(`${origin}/login`);
  await admin.getByPlaceholder("Email").fill(ADMIN_EMAIL);
  await admin.getByPlaceholder("Password").fill(ADMIN_PASSWORD);
  await admin.getByRole("button", { name: "Sign in" }).click();
  await admin.getByPlaceholder("6-digit code").fill(totp(ADMIN_TOTP_SECRET));
  await admin.getByRole("button", { name: "Verify" }).click();
  await expect(admin).toHaveURL(/\/programmes/, { timeout: 20_000 });
  return admin;
}

test.describe("Operator transactions", () => {
  test("community, sponsorship, finance and procurement writes persist", async ({ page }) => {
    test.setTimeout(300_000);
    await signIn(page);
    const { apiBase, pid } = await e2eProgramme(page);
    const stamp = Date.now();

    // The cloned programme's budget lines may already sit near the cap —
    // raise the programme budget so finance writes have headroom.
    const bump = await apiCall(page, "PATCH", `${apiBase}/settings`,
      { budget: 5_000_000 });
    expect(bump.status, JSON.stringify(bump.body)).toBe(200);

    // -- Community: organisation + contact ---------------------------------
    const org = await toolCall(page, apiBase, pid, "POST", "/organisations",
      { name: `E2E School ${stamp}`, category: "school", city: "Mumbai" });
    expect(org.status, JSON.stringify(org.body)).toBe(200);
    const orgId = rid(org);
    expect(orgId).toBeTruthy();

    const orgPatch = await apiCall(page, "PATCH",
      `${apiBase}/organisations/${orgId}`, { city: "Pune" });
    expect(orgPatch.status).toBe(200);
    expect((orgPatch.body as Record<string, unknown>).city).toBe("Pune");

    const contact = await toolCall(page, apiBase, pid, "POST", "/contacts",
      { name: `E2E Rep ${stamp}`, category: "venue",
        email: `e2e-rep-${stamp}@example.org`, role: "representative" });
    expect(contact.status, JSON.stringify(contact.body)).toBe(200);
    const contactId = rid(contact);

    const orgs = await apiGet<Record<string, unknown>[]>(page, `${apiBase}/organisations`);
    expect(orgs.some((o) => o.id === orgId && o.city === "Pune")).toBe(true);
    const contacts = await apiGet<Record<string, unknown>[]>(page, `${apiBase}/contacts`);
    expect(contacts.some((c) => c.id === contactId)).toBe(true);

    // -- Sponsorship: prospect -> proposal -> pledge ------------------------
    const sponsor = await toolCall(page, apiBase, pid, "POST", "/sponsors",
      { name: `E2E Sponsor ${stamp}`, contact_id: contactId,
        fit_reason: "local club partnership" });
    expect(sponsor.status, JSON.stringify(sponsor.body)).toBe(200);
    const sid = rid(sponsor);

    const proposal = await toolCall(page, apiBase, pid, "POST",
      `/sponsors/${sid}/proposal`, { proposal_text: "Title sponsorship for E2E Cup" });
    expect(proposal.status, JSON.stringify(proposal.body)).toBe(200);

    const pledge = await toolCall(page, apiBase, pid, "POST",
      `/sponsors/${sid}/pledge`, { amount: 25000, money_received: true });
    expect(pledge.status, JSON.stringify(pledge.body)).toBe(200);

    const sponsors = await apiGet<Record<string, unknown>[]>(page, `${apiBase}/sponsors`);
    const sp = sponsors.find((s) => s.id === sid);
    expect(sp, "sponsor persisted").toBeTruthy();
    expect(sp!.stage).toBe("money_received");
    expect(Number(sp!.amount)).toBe(25000);

    // -- Finance: budget line + obligation ----------------------------------
    const budget = await toolCall(page, apiBase, pid, "POST", "/budget-lines",
      { label: `e2e-line-${stamp}`, amount: 1000 });
    expect(budget.status, JSON.stringify(budget.body)).toBe(200);
    const obligation = await toolCall(page, apiBase, pid, "POST", "/obligations",
      { label: `e2e-obligation-${stamp}`, amount: 500 });
    expect(obligation.status, JSON.stringify(obligation.body)).toBe(200);

    const finance = await apiGet<{ budget_lines: Record<string, unknown>[];
      obligations: Record<string, unknown>[] }>(page, `${apiBase}/finance`);
    expect(finance.budget_lines.some((b) => b.label === `e2e-line-${stamp}`)).toBe(true);
    expect(finance.obligations.some((o) => o.label === `e2e-obligation-${stamp}`)).toBe(true);

    // -- Procurement: order + delivery status -------------------------------
    const order = await toolCall(page, apiBase, pid, "POST", "/orders",
      { supplier: `E2E Supplier ${stamp}`, items: "bib set", amount: 750,
        expected_delivery: "2027-01-15" });
    expect(order.status, JSON.stringify(order.body)).toBe(200);
    const orderId = rid(order);

    const shipped = await toolCall(page, apiBase, pid, "POST",
      `/orders/${orderId}/status`, { status: "in_transit", note: "left warehouse" });
    expect(shipped.status, JSON.stringify(shipped.body)).toBe(200);
    const delivered = await toolCall(page, apiBase, pid, "POST",
      `/orders/${orderId}/status`,
      { status: "delivered", note: "signed delivery note", verify_receipt: true });
    expect(delivered.status, JSON.stringify(delivered.body)).toBe(200);

    const procurement = await apiGet<{ orders: Record<string, unknown>[] }>(
      page, `${apiBase}/procurement`);
    const ord = procurement.orders.find((o) => o.id === orderId);
    expect(ord, "order persisted").toBeTruthy();
    expect(ord!.status).toBe("delivered");
    expect(ord!.receipt_verified).toBe(true);
  });

  test("tournament transactions: teams, fixtures, score and standings", async ({ page }) => {
    test.setTimeout(300_000);
    await signIn(page);
    const { apiBase, pid } = await e2eProgramme(page);
    const stamp = Date.now();
    const tname = `E2E Cup ${stamp}`;
    const start = new Date(Date.now() + 14 * 86_400_000).toISOString().slice(0, 10);

    // A fresh tournament so team/fixture creation cannot collide with the
    // seeded programme's existing schedule.
    const teams = await toolCall(page, apiBase, pid, "POST", "/teams",
      { tournament: tname,
        team_names: [`E2E Falcons ${stamp}`, `E2E Lions ${stamp}`,
                     `E2E Tigers ${stamp}`, `E2E Bears ${stamp}`] });
    expect(teams.status, JSON.stringify(teams.body)).toBe(200);
    expect(Array.isArray(teams.body)).toBe(true);

    const fixtures = await toolCall(page, apiBase, pid, "POST", "/fixtures",
      { tournament: tname, start_date: start, matches_per_day: 2 });
    expect(fixtures.status, JSON.stringify(fixtures.body)).toBe(200);
    const created = Array.isArray(fixtures.body) ? fixtures.body
      : ((fixtures.body as Record<string, unknown> | undefined)?.data ?? []);
    expect(Array.isArray(created) && created.length > 0).toBe(true);

    const tstate = await apiGet<{ matches: Record<string, unknown>[] }>(
      page, `${apiBase}/tournament`);
    const ours = tstate.matches.filter((m) => m.tournament === tname);
    expect(ours.length).toBeGreaterThan(0);

    // Record a simulated score on the first fixture, then read standings.
    const mid = String(ours[0].id);
    const score = await toolCall(page, apiBase, pid, "POST",
      `/matches/${mid}/score`, { score_a: 2, score_b: 1, simulated: true,
                                 source: "e2e scorekeeper" });
    expect(score.status, JSON.stringify(score.body)).toBe(200);

    const after = await apiGet<{ matches: Record<string, unknown>[];
      standings: Record<string, unknown>[] }>(page, `${apiBase}/tournament`);
    const scored = after.matches.find((m) => m.id === mid);
    expect(scored!.score_a).toBe(2);
    expect(scored!.result_source).toBe("simulated");
  });

  test("venues: create venue, request quote, booking workflow", async ({ page }) => {
    test.setTimeout(300_000);
    await signIn(page);
    const { apiBase, pid } = await e2eProgramme(page);
    const stamp = Date.now();
    const onDate = new Date(Date.now() + 21 * 86_400_000).toISOString().slice(0, 10);

    // A venue-category contact to own the venue record.
    const contact = await toolCall(page, apiBase, pid, "POST", "/contacts",
      { name: `E2E Ground Manager ${stamp}`, category: "venue",
        email: `e2e-ground-${stamp}@example.org`, role: "representative" });
    expect(contact.status, JSON.stringify(contact.body)).toBe(200);
    const contactId = rid(contact);

    const venue = await toolCall(page, apiBase, pid, "POST", "/venues",
      { name: `E2E Ground ${stamp}`, contact_id: contactId,
        city: "Mumbai", capacity: 800 });
    expect(venue.status, JSON.stringify(venue.body)).toBe(200);
    const vid = rid(venue);

    // Quote request is outbound (tier 2): approved through the human flow,
    // then the simulator queues a reply the worker turns into evidence.
    const quoteReq = await toolCall(page, apiBase, pid, "POST",
      `/venues/${vid}/quote-request`, { on_date: onDate });
    expect(quoteReq.status, JSON.stringify(quoteReq.body)).toBe(200);

    const venuesState = await apiGet<{ venues: Record<string, unknown>[] }>(
      page, `${apiBase}/venues`);
    const v = venuesState.venues.find((x) => x.id === vid);
    expect(v, "venue persisted").toBeTruthy();
    expect(v!.stage).toBe("contacted");

    // Booking before any recorded quote must be refused — the workflow
    // enforces quote -> booking ordering.
    const earlyBooking = await apiCall(page, "POST", `${apiBase}/venues/${vid}/booking`,
      { on_date: onDate, amount: 100, tournament: "" });
    expect(earlyBooking.status).toBe(400);

    // If the mail/agent worker is running, the simulator's quote reply
    // becomes inbound evidence; record the quote and complete the booking.
    const reply = await pollFor<{ inbound?: Record<string, unknown>[] }>(
      page, `${apiBase}/outreach`,
      (d) => (d.inbound ?? []).find((i) =>
        String(i.contact ?? "") === contactId),
      120_000);
    test.skip(!reply, "no inbound reply — agent/mail worker not running");

    const evidenceId = String((reply as Record<string, unknown>).id);
    const quote = await toolCall(page, apiBase, pid, "POST",
      `/venues/${vid}/quote`, { amount: 12000, evidence_id: evidenceId });
    expect(quote.status, JSON.stringify(quote.body)).toBe(200);

    const booking = await toolCall(page, apiBase, pid, "POST",
      `/venues/${vid}/booking`, { on_date: onDate, amount: 12000, tournament: "" });
    expect(booking.status, JSON.stringify(booking.body)).toBe(200);
    const bid = rid(booking);

    // The booking request itself is outbound; its confirmation reply is the
    // evidence for mark_booking_confirmed.
    const confirmReply = await pollFor<{ inbound?: Record<string, unknown>[] }>(
      page, `${apiBase}/outreach`,
      (d) => (d.inbound ?? []).filter((i) =>
        String(i.contact ?? "") === contactId &&
        /booking is confirmed/i.test(String(i.text ?? ""))).at(-1),
      120_000);
    test.skip(!confirmReply, "no booking confirmation reply — worker not running");

    const confirmed = await toolCall(page, apiBase, pid, "POST",
      `/bookings/${bid}/confirm`,
      { evidence_id: String((confirmReply as Record<string, unknown>).id) });
    expect(confirmed.status, JSON.stringify(confirmed.body)).toBe(200);

    const venuesAfter = await apiGet<{ bookings: Record<string, unknown>[] }>(
      page, `${apiBase}/venues`);
    expect(venuesAfter.bookings.find((b) => b.id === bid)?.status).toBe("confirmed");
  });

  test("workforce: credential, availability request and verified assignment", async ({ page }) => {
    test.setTimeout(300_000);
    await signIn(page);
    const { apiBase, pid } = await e2eProgramme(page);
    const stamp = Date.now();
    const t = await primaryTournament(page, apiBase);
    const tname = t.name;
    const matchDate = t.matchDate ||
      new Date(Date.now() + 30 * 86_400_000).toISOString().slice(0, 10);

    const contact = await toolCall(page, apiBase, pid, "POST", "/contacts",
      { name: `E2E Referee ${stamp}`, category: "official",
        email: `e2e-ref-${stamp}@example.org`, role: "representative" });
    expect(contact.status, JSON.stringify(contact.body)).toBe(200);
    const contactId = rid(contact);

    // Qualification record then human verification (tier 4 -> approval).
    const cred = await toolCall(page, apiBase, pid, "POST", "/staff-credentials",
      { contact_id: contactId, role: "referee", document: "FA level 2 certificate" });
    expect(cred.status, JSON.stringify(cred.body)).toBe(200);
    const verified = await toolCall(page, apiBase, pid, "POST",
      "/staff-credentials/verify",
      { contact_id: contactId, role: "referee" });
    expect(verified.status, JSON.stringify(verified.body)).toBe(200);

    const workforce = await apiGet<{ credentials: Record<string, unknown>[] }>(
      page, `${apiBase}/workforce`);
    expect(workforce.credentials.some((c) =>
      c.contact === contactId || c.contact_id === contactId)).toBe(true);

    // Availability request is outbound; its reply is the assignment evidence.
    const avail = await toolCall(page, apiBase, pid, "POST",
      "/availability-requests",
      { contact_id: contactId, on_date: matchDate, role: "referee",
        tournament: tname });
    expect(avail.status, JSON.stringify(avail.body)).toBe(200);

    const reply = await pollFor<{ inbound?: Record<string, unknown>[] }>(
      page, `${apiBase}/outreach`,
      (d) => (d.inbound ?? []).find((i) =>
        String(i.contact ?? "") === contactId),
      120_000);
    test.skip(!reply, "no availability reply — agent/mail worker not running");

    const assign = await toolCall(page, apiBase, pid, "POST", "/assignments",
      { contact_id: contactId, on_date: matchDate, role: "referee",
        evidence_id: String((reply as Record<string, unknown>).id),
        tournament: tname });
    expect(assign.status, JSON.stringify(assign.body)).toBe(200);

    const wfAfter = await apiGet<{ assignments: Record<string, unknown>[] }>(
      page, `${apiBase}/workforce`);
    expect(wfAfter.assignments.some((a) => a.contact === contactId)).toBe(true);
  });

  test("participants: registration and consent workflow", async ({ page, browser }) => {
    test.setTimeout(300_000);
    await signIn(page);
    const { apiBase, pid } = await e2eProgramme(page);
    const stamp = Date.now();
    const t = await primaryTournament(page, apiBase);
    const tname = t.name;
    const teamName = String(t.teams[0]?.name ?? "");
    test.skip(!tname || !teamName, "seeded programme has no tournament teams");

    // Guardian contact (adult, role=guardian) then participant registration.
    const guardian = await toolCall(page, apiBase, pid, "POST", "/contacts",
      { name: `E2E Guardian ${stamp}`, category: "school",
        email: `e2e-guardian-${stamp}@example.org`, role: "guardian" });
    expect(guardian.status, JSON.stringify(guardian.body)).toBe(200);
    const guardianId = rid(guardian);

    const participant = await toolCall(page, apiBase, pid, "POST", "/participants",
      { synthetic_name: `E2E Player ${stamp}`, dob: "2013-04-04",
        team: teamName, guardian_contact_id: guardianId, tournament: tname });
    expect(participant.status, JSON.stringify(participant.body)).toBe(200);
    const rid_ = rid(participant);
    expect(rid_).toBeTruthy();

    // The member sees the participant but safeguarding fields are redacted.
    const parts = await apiGet<{ participants: Record<string, unknown>[] }>(
      page, `${apiBase}/participants`);
    const mine = parts.participants.find((p) => p.id === rid_);
    expect(mine, "participant persisted").toBeTruthy();
    expect(mine!.consent).toBe("missing");
    expect(mine!.approved).toBe(false);

    // Safeguarding-gated steps need the capability the member deliberately
    // lacks — run them as the platform admin in a separate session.
    const origin = new URL(page.url()).origin;
    const admin = await adminSession(browser, origin);
    try {
      const ageCheck = await toolCall(admin, apiBase, pid, "POST",
        `/participants/${rid_}/age-check`, { under: 16 });
      expect(ageCheck.status, JSON.stringify(ageCheck.body)).toBe(200);
      expect((ageCheck.body as Record<string, unknown>).eligible).toBe(true);

      const verifyAge = await toolCall(admin, apiBase, pid, "POST",
        `/participants/${rid_}/verify-age`,
        { source_checked: "birth certificate sighted" });
      expect(verifyAge.status, JSON.stringify(verifyAge.body)).toBe(200);

      // approve_participant requires an eligibility check on EVERY match
      // date of the tournament — one check_age call only covers one date.
      const matchDates = [...new Set(t.matches
        .filter((m) => m.date && String(m.tournament ?? tname) === tname)
        .map((m) => String(m.date)))];
      expect(matchDates.length, "tournament has dated matches").toBeGreaterThan(0);
      for (const onDate of matchDates) {
        const c = await toolCall(admin, apiBase, pid, "POST",
          `/participants/${rid_}/age-check`, { on_date: onDate, under: 16 });
        expect(c.status, JSON.stringify(c.body)).toBe(200);
        expect((c.body as Record<string, unknown>).eligible).toBe(true);
      }

      // Consent request is outbound to the guardian (tier 2 -> approval).
      const consentReq = await toolCall(admin, apiBase, pid, "POST",
        `/participants/${rid_}/consent-request`,
        { message: "Please return the signed consent form." });
      expect(consentReq.status, JSON.stringify(consentReq.body)).toBe(200);

      // Approval is tier-4 gated: the request itself returns an approval id,
      // and approving it must fail at execution while consent is unverified —
      // the workflow cannot be shortcut. toolCall approves then surfaces the
      // blocked result as a 400.
      const premature = await toolCall(admin, apiBase, pid, "POST",
        `/participants/${rid_}/approve`,
        { evidence_id: "", tournament: tname });
      expect(premature.status, JSON.stringify(premature.body)).toBe(400);
      const stillUnapproved = await apiGet<{ participants: Record<string, unknown>[] }>(
        admin, `${apiBase}/participants`);
      expect(stillUnapproved.participants.find((p) => p.id === rid_)?.approved)
        .not.toBe(true);

      // If the worker is running, the guardian's reply becomes evidence for
      // the record/verify/approve chain.
      const consentReply = await pollFor<{ inbound?: Record<string, unknown>[] }>(
        admin, `${apiBase}/outreach`,
        (d) => (d.inbound ?? []).find((i) =>
          String(i.contact ?? "") === guardianId),
        120_000);
      test.skip(!consentReply, "no consent reply — agent/mail worker not running");

      const consentEvidence = String((consentReply as Record<string, unknown>).id);
      const recordConsent = await toolCall(admin, apiBase, pid, "POST",
        `/participants/${rid_}/record-consent`,
        { evidence_id: consentEvidence });
      expect(recordConsent.status, JSON.stringify(recordConsent.body)).toBe(200);
      const verifyConsent = await toolCall(admin, apiBase, pid, "POST",
        `/participants/${rid_}/verify-consent`,
        { evidence_id: consentEvidence });
      expect(verifyConsent.status, JSON.stringify(verifyConsent.body)).toBe(200);
      const approved = await toolCall(admin, apiBase, pid, "POST",
        `/participants/${rid_}/approve`,
        { evidence_id: "", tournament: tname });
      expect(approved.status, JSON.stringify(approved.body)).toBe(200);

      const partsAfter = await apiGet<{ participants: Record<string, unknown>[] }>(
        admin, `${apiBase}/participants`);
      expect(partsAfter.participants.find((p) => p.id === rid_)?.approved).toBe(true);
    } finally {
      await admin.context().close();
    }
  });

  test("safety: risk assessment, checks, incident and sign-off gate", async ({ page }) => {
    test.setTimeout(300_000);
    await signIn(page);
    const { apiBase, pid } = await e2eProgramme(page);
    const stamp = Date.now();
    const t = await primaryTournament(page, apiBase);
    const tname = t.name;

    // Structured risk assessment with the required hazard fields.
    const risk = await toolCall(page, apiBase, pid, "POST", "/risk-assessments",
      { tournament: tname, hazards: [{
        hazard: "uneven playing surface", likelihood: "medium",
        severity: "high",
        controls: "inspect pitch day before; cordon off soft spots",
        residual_risk: "low", owner: "E2E Safety Lead",
      }] });
    expect(risk.status, JSON.stringify(risk.body)).toBe(200);

    // A malformed hazard list is rejected.
    const badRisk = await apiCall(page, "POST", `${apiBase}/risk-assessments`,
      { tournament: tname, hazards: [{ hazard: "x" }] });
    expect(badRisk.status).toBe(400);

    // Weather evidence + human weather decision.
    const wcheck = await toolCall(page, apiBase, pid, "POST", "/weather-checks",
      { city: "Mumbai", on_date: "", tournament: tname });
    expect(wcheck.status, JSON.stringify(wcheck.body)).toBe(200);
    const wdecision = await toolCall(page, apiBase, pid, "POST",
      "/weather-decisions",
      { on_date: "", decision: "proceed", note: "forecast acceptable", tournament: tname });
    // Decision may need approval or be blocked without a dated check — either
    // is an honest policy outcome, not a silent pass.
    expect([200, 400]).toContain(wdecision.status);

    // Emergency plan + contacts are internal writes.
    const plan = await toolCall(page, apiBase, pid, "POST", "/emergency-plans",
      { tournament: tname, plan: {
        location: "E2E Ground", entrance: "main gate",
        coordinator: "E2E Safety Lead", first_aid_contact: "E2E Medic",
        medical_facility: "Demo First Aid Unit", access: "pitch side road",
        evacuation: "north car park assembly point",
        comms: "whistle + phone tree", escalation: "call 108 then organiser",
        recording: "incident log at admin tent",
      } });
    expect(plan.status, JSON.stringify(plan.body)).toBe(200);
    // Emergency contacts must resolve to adult CRM contacts (role
    // representative/guardian) with an email — bare names are rejected.
    const crm = await apiGet<Record<string, unknown>[]>(page, `${apiBase}/contacts`);
    const usable = crm.filter((c) => c.email
      && ["representative", "guardian"].includes(String(c.role ?? "")));
    const leadC = usable.find((c) => c.category === "ngo" || c.category === "sponsor")
      ?? usable[0];
    const aidC = usable.find((c) => c.id !== leadC?.id) ?? usable[usable.length - 1];
    expect(usable.length, "CRM contacts for emergency roles").toBeGreaterThanOrEqual(2);
    const econtacts = await toolCall(page, apiBase, pid, "POST",
      "/emergency-contacts",
      { tournament: tname, contacts: [
        { name: String(leadC.name ?? "E2E Lead"), role: "event_lead",
          contact_id: String(leadC.id) },
        { name: String(aidC.name ?? "E2E Medic"), role: "first_aid",
          contact_id: String(aidC.id) },
      ] });
    expect(econtacts.status, JSON.stringify(econtacts.body)).toBe(200);

    // Incident lifecycle: record -> acknowledge -> resolve.
    const incident = await toolCall(page, apiBase, pid, "POST", "/incidents",
      { description: `E2E minor incident ${stamp}`, tournament: tname,
        severity: "minor", location: "pitch side" });
    expect(incident.status, JSON.stringify(incident.body)).toBe(200);
    const iid = rid(incident);
    const ack = await toolCall(page, apiBase, pid, "POST",
      `/incidents/${iid}/acknowledge`, { note: "safety lead notified" });
    expect(ack.status, JSON.stringify(ack.body)).toBe(200);
    const resolved = await toolCall(page, apiBase, pid, "POST",
      `/incidents/${iid}/resolve`, { resolution: "player rested, returned to play" });
    expect(resolved.status, JSON.stringify(resolved.body)).toBe(200);

    const safety = await apiGet<{ incidents: Record<string, unknown>[];
      risk_assessments: Record<string, unknown>[];
      emergency_plans: Record<string, unknown>[] }>(page, `${apiBase}/safety`);
    expect(safety.incidents.find((i) => i.id === iid)?.status).toBe("resolved");
    expect(safety.risk_assessments.length).toBeGreaterThan(0);
    expect(safety.emergency_plans.length).toBeGreaterThan(0);

    // Safety sign-off is human-gated (tier 4): it either executes after
    // approval or is blocked with the real readiness reason — never silently
    // succeeds. Run-sheet generation enforces the same gate.
    const signoff = await toolCall(page, apiBase, pid, "POST", "/safety-signoff", {});
    if (signoff.status === 200) {
      const safetyAfter = await apiGet<{ signoffs: Record<string, unknown>[] }>(
        page, `${apiBase}/safety`);
      expect(safetyAfter.signoffs.length).toBeGreaterThan(0);
    } else {
      expect(signoff.status).toBe(400);
      expect(JSON.stringify(signoff.body ?? ""))
        .toMatch(/sign-off|readiness|blocked|approval/i);
    }

    const runSheet = await apiCall(page, "POST", `${apiBase}/operations/run-sheet`,
      { tournament: tname });
    // Either a real run sheet or the honest safety gate — both are correct.
    expect([200, 400]).toContain(runSheet.status);
    if (runSheet.status === 200) {
      const ops = await apiGet<{ run_sheets: Record<string, unknown>[] }>(
        page, `${apiBase}/operations`);
      expect(ops.run_sheets.length).toBeGreaterThan(0);
    }
  });

  test("operations: check-in and broadcast; communications outbox", async ({ page }) => {
    test.setTimeout(300_000);
    await signIn(page);
    const { apiBase, pid } = await e2eProgramme(page);
    const stamp = Date.now();
    const t = await primaryTournament(page, apiBase);
    const tname = t.name;

    const checkin = await toolCall(page, apiBase, pid, "POST", "/checkins",
      { person: `E2E Team ${stamp}`, tournament: tname });
    expect(checkin.status, JSON.stringify(checkin.body)).toBe(200);

    const ops = await apiGet<{ checkins: Record<string, unknown>[] }>(
      page, `${apiBase}/operations`);
    expect(ops.checkins.some((c) => c.person === `E2E Team ${stamp}`)).toBe(true);

    // Broadcast to an adult contact is outbound (tier 2 -> approval).
    const contact = await toolCall(page, apiBase, pid, "POST", "/contacts",
      { name: `E2E Announce ${stamp}`, category: "school",
        email: `e2e-announce-${stamp}@example.org`, role: "representative" });
    const contactId = rid(contact);
    const broadcast = await toolCall(page, apiBase, pid, "POST", "/broadcasts",
      { contact_ids: [contactId], message: `E2E schedule note ${stamp}` });
    expect(broadcast.status, JSON.stringify(broadcast.body)).toBe(200);

    // Communications state: outbox carries the approved sends, inbox the replies.
    const comms = await apiGet<{ outbound: Record<string, unknown>[];
      inbound: Record<string, unknown>[]; campaigns: Record<string, unknown>[] }>(
      page, `${apiBase}/outreach`);
    expect(Array.isArray(comms.outbound)).toBe(true);
    expect(Array.isArray(comms.inbound)).toBe(true);
    expect(comms.campaigns.some((c) =>
      c.status === "approved" || c.status === "pending")).toBe(true);
  });

  test("impact: stored metrics reflect real programme records", async ({ page }) => {
    test.setTimeout(120_000);
    await signIn(page);
    const { apiBase } = await e2eProgramme(page);

    const impact = await apiGet<{ reports: Record<string, unknown>[];
      impact_reports: Record<string, unknown>[];
      metrics: Record<string, unknown> }>(page, `${apiBase}/impact`);
    expect(impact).toHaveProperty("metrics");
    expect(impact.metrics).not.toHaveProperty("error");
    for (const key of ["matches_completed", "approved_participants",
                       "confirmed_bookings", "money_received"]) {
      expect(impact.metrics, `metric ${key}`).toHaveProperty(key);
      expect(Number(impact.metrics[key])).toBeGreaterThanOrEqual(0);
    }
  });
});
