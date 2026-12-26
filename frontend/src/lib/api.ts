/** Typed client for the SportLaunch FastAPI backend.
 *
 * All requests are same-origin: Next.js rewrites proxy `/api/*` to the
 * FastAPI service, so the signed session cookie just works. The browser
 * never talks to Postgres or holds tokens.
 */

export class ApiError extends Error {
  status: number;
  detail: string;
  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (res.status === 401) {
    if (typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) {
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination -- full reload clears query cache on auth loss
      window.location.href = "/login";
    }
    throw new ApiError(401, "authentication required");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: "POST", body: JSON.stringify(body ?? {}) }),
  patch: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: "PATCH", body: JSON.stringify(body ?? {}) }),
  del: <T>(path: string) => request<T>(path, { method: "DELETE" }),
};

// ---- types (mirror sportlaunch/api/schemas.py) ----------------------------

export interface User {
  id: string;
  email: string;
  display_name?: string | null;
  tenant_id?: string | null;
  role: string;
  capabilities?: string[];
}

export interface Programme {
  id: string;
  goal?: string | null;
  budget?: number | null;
  mode?: string | null;
  status?: string | null;
  tenant_id?: string | null;
  created?: string | null;
  [key: string]: unknown;
}

export interface Task {
  id: string;
  agent?: string | null;
  objective?: string | null;
  status?: string | null;
  priority?: unknown;
  depends_on?: string[];
  soft_depends_on?: string[];
  attempts?: number;
  summary?: string | null;
  notes?: unknown[];
  created?: string | null;
  dep_blocked?: boolean;
  blockers?: string[];
  [key: string]: unknown;
}

export interface TaskDetail extends Task {
  questions: Question[];
  approvals: Approval[];
  audit: Record<string, unknown>[];
  interactions: Record<string, unknown>[];
  blockers: string[];
}

export interface Approval {
  id: string;
  scope?: string | null;
  tool?: string | null;
  args?: Record<string, unknown>;
  tier?: number | null;
  agent?: string | null;
  task?: string | null;
  decision?: string | null;
  decided?: string | null;
  decided_by?: string | null;
  campaign?: Record<string, unknown> | null;
  expires_at?: string | null;
  context?: Record<string, unknown>;
  created?: string | null;
  [key: string]: unknown;
}

export interface Question {
  id: string;
  text?: string | null;
  task?: string | null;
  answer?: string | null;
  created?: string | null;
  [key: string]: unknown;
}

export interface AgentStatus {
  name: string;
  role: string;
  status: string;
  task_count: number;
  running_tasks: number;
  pending_approvals: number;
  open_questions: number;
  last_activity?: string | null;
  last_error?: string | null;
  current_task?: string | null;
  current_objective?: string | null;
  paused?: boolean;
}

export interface BudgetSummary {
  budget?: number;
  committed?: number;
  remaining?: number;
  lines?: { label: string; amount: number }[];
  committed_by_label?: Record<string, number>;
  programme_budget?: number | null;
  lines_total?: number;
  within_budget?: boolean;
  error?: string;
}

export interface Overview {
  programme: Programme;
  running: boolean;
  tasks: Record<string, number>;
  agents: Record<string, number>;
  pending_approvals: number;
  pending_questions: number;
  teams: number;
  matches: number;
  budget: BudgetSummary;
  safety: { checks?: Record<string, string>; readiness?: string; error?: string };
  recent_activity: ActivityItem[];
}

export interface ActivityItem {
  kind: "interaction" | "audit" | "event";
  at?: string | null;
  source?: string | null;
  agent?: string | null;
  task?: string | null;
  text?: string | null;
  direction?: string | null;
  tool?: string | null;
  status?: string | null;
}

export interface RunLogEntry {
  id: string;
  created: string;
  level?: string;
  agent?: string;
  message?: string;
  task?: string;
  status?: string;
  error?: string;
  [key: string]: unknown;
}

// ---- auth ------------------------------------------------------------------

export interface LoginResponse {
  ok: boolean;
  mfa_required?: boolean;
  mfa_enroll?: boolean;
  user?: User;
}

export const authApi = {
  me: () => api.get<User>("/api/v1/me"),
  login: (email: string, password: string) =>
    api.post<LoginResponse>("/api/login", { email, password }),
  signup: (org_name: string, display_name: string, email: string, password: string) =>
    api.post<{ ok: boolean; user: User }>("/api/signup",
      { org_name, display_name, email, password }),
  mfaEnroll: () => api.get<{ otpauth_uri: string; secret: string }>("/api/mfa/enroll"),
  mfaVerify: (code: string) =>
    api.post<{ ok: boolean; user: User }>("/api/mfa/verify", { code }),
  logout: () => api.post<{ ok: boolean }>("/api/logout"),
};

// ---- v1 resources ----------------------------------------------------------

export const v1 = {
  programmes: () => api.get<Programme[]>("/api/v1/programmes"),
  createProgramme: (goal: string, budget: number, live: boolean) =>
    api.post<{ ok: boolean }>("/api/v1/programmes", { goal, budget, live }),
  programme: (pid: string) => api.get<Programme>(`/api/v1/programmes/${pid}`),
  overview: (pid: string) => api.get<Overview>(`/api/v1/programmes/${pid}/overview`),
  agents: (pid: string) => api.get<AgentStatus[]>(`/api/v1/programmes/${pid}/agents`),
  agentControl: (pid: string, name: string, paused: boolean, reason = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/agents/${name}/control`, { paused, reason }),
  tasks: (pid: string, params?: { status?: string; agent?: string }) => {
    const q = new URLSearchParams();
    if (params?.status) q.set("status", params.status);
    if (params?.agent) q.set("agent", params.agent);
    const qs = q.toString();
    return api.get<Task[]>(`/api/v1/programmes/${pid}/tasks${qs ? `?${qs}` : ""}`);
  },
  task: (pid: string, tid: string) =>
    api.get<TaskDetail>(`/api/v1/programmes/${pid}/tasks/${tid}`),
  taskAction: (pid: string, tid: string, action: "retry" | "resume" | "cancel", reason: string) =>
    api.post<Task>(`/api/v1/programmes/${pid}/tasks/${tid}/action`, { action, reason }),
  approvals: (pid: string, params?: { tier?: number; decision?: string }) => {
    const q = new URLSearchParams();
    if (params?.tier != null) q.set("tier", String(params.tier));
    if (params?.decision) q.set("decision", params.decision);
    const qs = q.toString();
    return api.get<Approval[]>(`/api/v1/programmes/${pid}/approvals${qs ? `?${qs}` : ""}`);
  },
  decide: (approvalId: string, programme: string, approve: boolean) =>
    api.post<{ ok: boolean; result: unknown }>(`/api/v1/approvals/${approvalId}/decide`, {
      programme,
      approve,
    }),
  questions: (pid: string, openOnly = false) =>
    api.get<Question[]>(`/api/v1/programmes/${pid}/questions${openOnly ? "?open_only=true" : ""}`),
  answerQuestion: (qid: string, programme: string, text: string) =>
    api.post<{ ok: boolean }>(`/api/v1/questions/${qid}/answer`, { programme, text }),
  activity: (pid: string, limit = 300) =>
    api.get<ActivityItem[]>(`/api/v1/programmes/${pid}/activity?limit=${limit}`),
  logs: (pid: string, limit = 500) =>
    api.get<RunLogEntry[]>(`/api/v1/programmes/${pid}/logs?limit=${limit}`),
  resume: (pid: string) => api.post<{ ok: boolean }>(`/api/v1/programmes/${pid}/resume`, { programme: pid }),

  // ---- domains --------------------------------------------------------------
  organisations: (pid: string) => api.get<Record<string, unknown>[]>(`/api/v1/programmes/${pid}/organisations`),
  createOrganisation: (pid: string, name: string, category: string, city: string) =>
    api.post(`/api/v1/programmes/${pid}/organisations`, { name, category, city }),
  setOrgStage: (pid: string, oid: string, stage: string, evidence_id = "") =>
    api.post(`/api/v1/programmes/${pid}/organisations/${oid}/stage`, { stage, evidence_id }),
  contacts: (pid: string) => api.get<Record<string, unknown>[]>(`/api/v1/programmes/${pid}/contacts`),
  createContact: (pid: string, name: string, category: string, email: string, role: string) =>
    api.post(`/api/v1/programmes/${pid}/contacts`, { name, category, email, role }),
  optOutContact: (pid: string, cid: string) =>
    api.post(`/api/v1/programmes/${pid}/contacts/${cid}/opt-out`),
  updateContact: (pid: string, cid: string, body: Record<string, unknown>) =>
    api.patch<Rec>(`/api/v1/programmes/${pid}/contacts/${cid}`, body),
  scheduleFollowUp: (pid: string, contact_id: string, due_date: string, note = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/follow-ups`, { contact_id, due_date, note }),
  completeFollowUp: (pid: string, fid: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/follow-ups/${fid}/done`),
  sponsors: (pid: string) => api.get<Record<string, unknown>[]>(`/api/v1/programmes/${pid}/sponsors`),
  outreach: (pid: string) =>
    api.get<{ outbound: Rec[]; inbound: Rec[]; campaigns: Rec[]; followups: Rec[] }>(`/api/v1/programmes/${pid}/outreach`),
  participants: (pid: string) =>
    api.get<{
      participants: Rec[];
      consents: Rec[] | { restricted: boolean; count: number };
      flags: Rec[] | { restricted: boolean; count: number };
    }>(`/api/v1/programmes/${pid}/participants`),
  tournament: (pid: string) =>
    api.get<TournamentState>(`/api/v1/programmes/${pid}/tournament`),
  venues: (pid: string) =>
    api.get<{ venues: Rec[]; bookings: Rec[]; calendar_events: Rec[] }>(`/api/v1/programmes/${pid}/venues`),
  workforce: (pid: string) => api.get<WorkforceState>(`/api/v1/programmes/${pid}/workforce`),
  finance: (pid: string) => api.get<FinanceState>(`/api/v1/programmes/${pid}/finance`),
  procurement: (pid: string) =>
    api.get<{ orders: Rec[]; purchase_orders: Rec[]; equipment_requirements: Rec[]; quotes: Rec[]; deliveries: Rec[]; suppliers: Rec[] }>(`/api/v1/programmes/${pid}/procurement`),
  safety: (pid: string) => api.get<SafetyState>(`/api/v1/programmes/${pid}/safety`),
  operations: (pid: string) =>
    api.get<{ run_sheets: Rec[]; checkins: Rec[]; incidents: Rec[]; calendar_events: Rec[]; broadcasts: Rec[] }>(`/api/v1/programmes/${pid}/operations`),
  generateRunSheet: (pid: string, tournament = "") =>
    api.post(`/api/v1/programmes/${pid}/operations/run-sheet`, { tournament }),
  impact: (pid: string) =>
    api.get<{ reports: Rec[]; impact_reports: Rec[]; metrics: unknown }>(`/api/v1/programmes/${pid}/impact`),
  communications: (pid: string) => api.get<CommsState>(`/api/v1/programmes/${pid}/communications`),
  setMailRoute: (pid: string, agent: string, account_id: string) =>
    api.post(`/api/v1/programmes/${pid}/communications/route`, { agent, account_id }),
  retryMail: (id: string) => api.post(`/api/v1/communications/retry`, { id }),
  reconcileMail: (id: string) => api.post(`/api/v1/communications/reconcile`, { id }),
  reprocessMail: (inbox_id: string) => api.post(`/api/v1/communications/reprocess`, { inbox_id }),
  disconnectMail: (pid: string, account_id: string) =>
    api.post(`/api/v1/programmes/${pid}/communications/disconnect`, { account_id }),
  updateMailAccount: (pid: string, account_id: string, patch: Record<string, unknown>) =>
    api.post(`/api/v1/programmes/${pid}/communications/account`, { account_id, ...patch }),
  mailOAuthStart: (pid: string) =>
    api.get<{ url: string }>(`/api/v1/programmes/${pid}/communications/oauth/start`),
  adminUsers: () => api.get<Record<string, unknown>[]>("/api/v1/admin/users"),
  adminCreateUser: (body: {
    email: string; password: string; display_name?: string;
    tenant_id?: string | null; role?: string; capabilities?: string[];
  }) => api.post<Record<string, unknown>>("/api/v1/admin/users", body),
  adminUpdateUser: (uid: string, body: {
    display_name?: string; tenant_id?: string; password?: string;
    role?: string; capabilities?: string[];
  }) => api.patch<Record<string, unknown>>(`/api/v1/admin/users/${uid}`, body),
  adminCapabilities: () =>
    api.get<{ id: string; label: string }[]>("/api/v1/admin/capabilities"),
  setUserCapabilities: (uid: string, capabilities: string[]) =>
    api.post<Record<string, unknown>>(`/api/v1/admin/users/${uid}/capabilities`, { capabilities }),
  adminCreateTenant: (name: string) =>
    api.post<Record<string, unknown>>("/api/v1/admin/tenants", { name }),
  adminTenants: () => api.get<Record<string, unknown>[]>("/api/v1/admin/tenants"),
  updateProgrammeSettings: (pid: string, body: {
    goal?: string; budget?: number; mode?: string; confirm_live?: boolean;
  }) => api.patch<Programme>(`/api/v1/programmes/${pid}/settings`, body),

  // ---- operator management actions -------------------------------------------
  updateOrganisation: (pid: string, oid: string, body: Record<string, unknown>) =>
    api.patch<Rec>(`/api/v1/programmes/${pid}/organisations/${oid}`, body),
  createSponsor: (pid: string, body: { name: string; contact_id: string; fit_reason?: string }) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/sponsors`, body),
  sponsorProposal: (pid: string, sid: string, proposal_text: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/sponsors/${sid}/proposal`, { proposal_text }),
  sponsorInterest: (pid: string, sid: string, evidence_id: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/sponsors/${sid}/interest`, { evidence_id }),
  sponsorPledge: (pid: string, sid: string, amount: number, money_received: boolean) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/sponsors/${sid}/pledge`, { amount, money_received }),
  sponsorDeliverable: (pid: string, sid: string, item: string, delivered: boolean) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/sponsors/${sid}/deliverable`, { item, delivered }),
  updateSponsor: (pid: string, sid: string, body: Record<string, unknown>) =>
    api.patch<Rec>(`/api/v1/programmes/${pid}/sponsors/${sid}`, body),
  registerParticipant: (pid: string, body: Record<string, unknown>) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/participants`, body),
  participantAgeCheck: (pid: string, rid: string, on_date = "", under = 16) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/participants/${rid}/age-check`, { on_date, under }),
  verifyParticipantAge: (pid: string, rid: string, source_checked: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/participants/${rid}/verify-age`, { source_checked }),
  participantConsentRequest: (pid: string, rid: string, message: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/participants/${rid}/consent-request`, { message }),
  recordParticipantConsent: (pid: string, rid: string, evidence_id: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/participants/${rid}/record-consent`, { evidence_id }),
  verifyParticipantConsent: (pid: string, rid: string, evidence_id: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/participants/${rid}/verify-consent`, { evidence_id }),
  approveParticipant: (pid: string, rid: string, tournament = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/participants/${rid}/approve`, { tournament }),
  flagParticipant: (pid: string, rid: string, concern: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/participants/${rid}/flag`, { concern }),
  createVenue: (pid: string, body: { name: string; contact_id: string; city?: string; capacity?: number }) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/venues`, body),
  updateVenue: (pid: string, vid: string, body: Record<string, unknown>) =>
    api.patch<Rec>(`/api/v1/programmes/${pid}/venues/${vid}`, body),
  venueQuoteRequest: (pid: string, vid: string, on_date: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/venues/${vid}/quote-request`, { on_date }),
  recordVenueQuote: (pid: string, vid: string, amount: number, evidence_id: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/venues/${vid}/quote`, { amount, evidence_id }),
  requestVenueBooking: (pid: string, vid: string, on_date: string, amount: number, tournament = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/venues/${vid}/booking`, { on_date, amount, tournament }),
  confirmBooking: (pid: string, bid: string, evidence_id: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/bookings/${bid}/confirm`, { evidence_id }),
  cancelBooking: (pid: string, bid: string, reason: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/bookings/${bid}/cancel`, { reason }),
  staffCredential: (pid: string, contact_id: string, role: string, document: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/staff-credentials`, { contact_id, role, document }),
  verifyStaffCredential: (pid: string, contact_id: string, role: string, credential_id = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/staff-credentials/verify`, { contact_id, role, credential_id }),
  availabilityRequest: (pid: string, contact_id: string, on_date: string, role: string, tournament = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/availability-requests`, { contact_id, on_date, role, tournament }),
  assignShift: (pid: string, body: Record<string, unknown>) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/assignments`, body),
  cancelAssignment: (pid: string, aid: string, reason: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/assignments/${aid}/cancel`, { reason }),
  createTeams: (pid: string, team_names: string[], tournament = "") =>
    api.post<Rec[]>(`/api/v1/programmes/${pid}/teams`, { team_names, tournament }),
  updateTeam: (pid: string, tid: string, body: Record<string, unknown>) =>
    api.patch<Rec>(`/api/v1/programmes/${pid}/teams/${tid}`, body),
  updateMatch: (pid: string, mid: string, body: {
    new_date?: string; slot?: number; status?: string; reason?: string;
  }) => api.post<Rec>(`/api/v1/programmes/${pid}/matches/${mid}/update`, body),
  generateFixtures: (pid: string, start_date: string, matches_per_day = 2, tournament = "") =>
    api.post<Rec[]>(`/api/v1/programmes/${pid}/fixtures`, { start_date, matches_per_day, tournament }),
  recordMatchScore: (pid: string, mid: string, body: Record<string, unknown>) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/matches/${mid}/score`, body),
  verifyMatchResult: (pid: string, mid: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/matches/${mid}/verify-result`, {}),
  generateBracket: (pid: string) =>
    api.post<Rec[]>(`/api/v1/programmes/${pid}/tournament/bracket`, {}),
  createBudgetLine: (pid: string, label: string, amount: number) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/budget-lines`, { label, amount }),
  createObligation: (pid: string, label: string, amount: number) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/obligations`, { label, amount }),
  createCommitment: (pid: string, label: string, amount: number, source_type = "", source_id = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/commitments`, { label, amount, source_type, source_id }),
  createInvoice: (pid: string, supplier: string, amount: number) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/invoices`, { supplier, amount }),
  payInvoice: (pid: string, iid: string, amount: number) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/invoices/${iid}/payment`, { amount }),
  requestSupplierQuote: (pid: string, contact_id: string, items: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/supplier-quote-requests`, { contact_id, items }),
  placeOrder: (pid: string, supplier: string, items: string, amount: number,
              opts: { tournament?: string; match_ids?: string[]; expected_delivery?: string;
                      lines?: { item: string; quantity: number; unit?: string; sport?: string }[] } = {}) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/orders`, { supplier, items, amount, ...opts }),
  updateOrderStatus: (pid: string, oid: string, body: {
    status: string; note?: string; expected_delivery?: string;
    received?: string; verify_receipt?: boolean;
    received_lines?: { item: string; quantity: number; unit?: string; sport?: string }[];
  }) => api.post<Rec>(`/api/v1/programmes/${pid}/orders/${oid}/status`, body),
  recordEquipmentRequirement: (pid: string, body: {
    tournament?: string; item: string; quantity: number; unit?: string;
    sport?: string; match_id?: string; mandatory?: boolean;
  }) => api.post<Rec>(`/api/v1/programmes/${pid}/equipment-requirements`, body),
  createPurchaseOrder: (pid: string, supplier: string, items: string, amount: number) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/purchase-orders`, { supplier, items, amount }),
  reconcileInvoice: (pid: string, iid: string, order_id: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/invoices/${iid}/reconcile`, { order_id }),
  riskAssessment: (pid: string, hazards: Record<string, unknown>[], tournament = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/risk-assessments`, { hazards, tournament }),
  updateSafetyCheck: (pid: string, check: string, status: string, note = "", tournament = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/safety-checks`, { check, status, note, tournament }),
  verifySafetyCheck: (pid: string, check: string, note = "", tournament = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/safety-checks/verify`, { check, status: "verified", note, tournament }),
  medicalQuoteRequest: (pid: string, contact_id: string, on_date: string, details = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/medical-quote-requests`, { contact_id, on_date, details }),
  medicalBooking: (pid: string, body: Record<string, unknown>) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/medical-bookings`, body),
  verifyMedicalCredentials: (pid: string, booking_id: string, note = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/medical-credentials/verify`, { booking_id, note }),
  weatherCheck: (pid: string, city: string, on_date = "", tournament = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/weather-checks`, { city, on_date, tournament }),
  weatherDecision: (pid: string, on_date: string, decision: string, note = "", tournament = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/weather-decisions`, { on_date, decision, note, tournament }),
  emergencyPlan: (pid: string, plan: Record<string, unknown>, tournament = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/emergency-plans`, { plan, tournament }),
  emergencyContacts: (pid: string, contacts: Record<string, unknown>[], tournament = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/emergency-contacts`, { contacts, tournament }),
  createIncident: (pid: string, body: { description: string; severity?: string; location?: string; tournament?: string }) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/incidents`, body),
  acknowledgeIncident: (pid: string, iid: string, note = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/incidents/${iid}/acknowledge`, { note }),
  resolveIncident: (pid: string, iid: string, resolution: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/incidents/${iid}/resolve`, { resolution }),
  safetySignoff: (pid: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/safety-signoff`, {}),
  checkin: (pid: string, person: string, tournament = "") =>
    api.post<Rec>(`/api/v1/programmes/${pid}/checkins`, { person, tournament }),
  broadcast: (pid: string, contact_ids: string[], message: string) =>
    api.post<Rec[]>(`/api/v1/programmes/${pid}/broadcasts`, { contact_ids, message }),

  // ---- matchday ----------------------------------------------------------------
  matchdayTournament: (pid: string) =>
    api.get<TournamentReadiness>(`/api/v1/programmes/${pid}/matchday/tournament`),
  matchdaySummary: (pid: string) =>
    api.get<ReadinessSummary>(`/api/v1/programmes/${pid}/matchday/summary`),
  matchdayMatch: (pid: string, matchId: string) =>
    api.get<MatchReadiness>(`/api/v1/programmes/${pid}/matchday/matches/${matchId}`),
  disruptions: (pid: string, params?: { status?: string; tournament?: string }) => {
    const q = new URLSearchParams();
    if (params?.status) q.set("status", params.status);
    if (params?.tournament) q.set("tournament", params.tournament);
    const qs = q.toString();
    return api.get<Rec[]>(`/api/v1/programmes/${pid}/disruptions${qs ? `?${qs}` : ""}`);
  },
  reportDisruption: (pid: string, body: Record<string, unknown>) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/disruptions`, body),
  disruption: (pid: string, did: string) =>
    api.get<Rec & { affected_now?: Rec[] }>(`/api/v1/programmes/${pid}/disruptions/${did}`),
  disruptionPlan: (pid: string, did: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/disruptions/${did}/plan`, {}),
  recoveryPlans: (pid: string, disruptionId?: string) =>
    api.get<Rec[]>(`/api/v1/programmes/${pid}/recovery-plans${disruptionId ? `?disruption_id=${disruptionId}` : ""}`),
  recoveryPlan: (pid: string, planId: string) =>
    api.get<Rec>(`/api/v1/programmes/${pid}/recovery-plans/${planId}`),
  requestRecoveryApproval: (pid: string, planId: string, actionKey: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/recovery-plans/${planId}/request-approval`, { action_key: actionKey }),
  decideRecovery: (pid: string, approvalId: string, approve: boolean) =>
    api.post<{ ok: boolean; decision?: string; result?: unknown }>(
      `/api/v1/programmes/${pid}/recovery/${approvalId}/decide`, { approve }),
  rehearsals: (pid: string) => api.get<Rec[]>(`/api/v1/programmes/${pid}/rehearsals`),
  createRehearsal: (pid: string, name: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/rehearsals`, { name }),
  rehearsal: (pid: string, rid: string) =>
    api.get<Rec>(`/api/v1/programmes/${pid}/rehearsals/${rid}`),
  discardRehearsal: (pid: string, rid: string) =>
    api.post<Rec>(`/api/v1/programmes/${pid}/rehearsals/${rid}/discard`, {}),
  injectRehearsalDisruption: (pid: string, rid: string, body: Record<string, unknown>) =>
    api.post<{ disruption: Rec }>(`/api/v1/programmes/${pid}/rehearsals/${rid}/disruptions`, body),
  rehearseRecovery: (pid: string, rid: string, did: string, approve = true) =>
    api.post<{ plan: Rec; results: Rec[]; simulated: boolean }>(
      `/api/v1/programmes/${pid}/rehearsals/${rid}/disruptions/${did}/rehearse?approve=${approve}`, {}),
  compareRehearsal: (pid: string, rid: string, tournament?: string) =>
    api.get<Rec>(`/api/v1/programmes/${pid}/rehearsals/${rid}/compare${tournament ? `?tournament=${encodeURIComponent(tournament)}` : ""}`),
  evidencePack: (pid: string, tournament?: string) =>
    api.get<Rec>(`/api/v1/programmes/${pid}/evidence-pack${tournament ? `?tournament=${encodeURIComponent(tournament)}` : ""}`),
  portalToken: (pid: string, tref: string) =>
    api.post<{ tournament_id: string; public_token: string; name?: string }>(
      `/api/v1/programmes/${pid}/tournaments/${encodeURIComponent(tref)}/portal-token`, {}),
  rotatePortalToken: (pid: string, tref: string) =>
    api.post<{ tournament_id: string; public_token: string; rotations?: number; name?: string }>(
      `/api/v1/programmes/${pid}/tournaments/${encodeURIComponent(tref)}/portal-token/rotate`, {}),
  revokePortalToken: (pid: string, tref: string) =>
    api.del<{ tournament_id: string; revoked: boolean }>(
      `/api/v1/programmes/${pid}/tournaments/${encodeURIComponent(tref)}/portal-token`),
};

export interface ReadinessCheck {
  key: string;
  requirement: string;
  status: "pass" | "fail";
  mandatory: boolean;
  reason: string;
  responsible_agent: string;
  required_evidence?: string;
  current_status?: string;
  recommended_action?: string;
  evidence_freshness?: string;
  evidence_at?: string | null;
}

export interface MatchReadiness {
  match_id: string;
  tournament: string;
  tournament_id?: string;
  date?: string;
  slot?: number;
  stage?: string;
  team_a?: string;
  team_b?: string;
  status: "GO" | "AT_RISK" | "NO_GO";
  checks: ReadinessCheck[];
  blockers: ReadinessCheck[];
  computed_at?: string;
}

export interface TournamentReadiness {
  tournament: string;
  tournament_id?: string;
  status: "GO" | "AT_RISK" | "NO_GO";
  matches: (Omit<MatchReadiness, "computed_at"> & { match_status?: string })[];
  summary: {
    total: number; go: number; at_risk: number; no_go: number;
    critical_blockers: number; blockers: number; next_match?: string | null;
  };
  sections?: Record<string, { gaps?: Rec[]; alerts?: Rec[]; pending?: Rec[]; [k: string]: unknown }>;
  computed_at?: string;
}

export interface ReadinessSummary {
  tournament: string;
  tournament_id?: string;
  status: string;
  summary: TournamentReadiness["summary"];
  critical_blockers: Rec[];
  next_upcoming?: string | null;
  computed_at?: string;
}

export type Rec = Record<string, unknown> & { id?: string; created?: string };

export interface TournamentState {
  tournament: Rec | null;
  tournament_ref?: string;
  teams: Rec[];
  matches: Rec[];
  standings: unknown[];
  groups: Rec[];
}

export interface MatrixMatch {
  match_id: string;
  date: string;
  slot?: number;
  stage?: string;
  team_a?: string;
  team_b?: string;
  required_roles?: Record<string, number>;
  assigned?: Record<string, string[]>;
  missing?: string[];
}

export interface StaffingNeed {
  date: string;
  role: string;
  needed: number;
  covered_by: string[];
  deficit: number;
  candidates?: { contact_id: string; name: string; qualified: boolean }[];
}

export interface WorkforceState {
  staff: Rec[];
  credentials: Rec[];
  assignments: Rec[];
  availability_requests: Rec[];
  tournament: Rec | null;
  matrix?: { matches?: MatrixMatch[]; uncovered?: unknown[]; gaps?: unknown[] } | null;
  gaps?: { matches?: number; needs?: StaffingNeed[] } | null;
}

export interface FinanceState {
  programme_budget?: number | null;
  budget_lines: Rec[];
  obligations: Rec[];
  commitments: Rec[];
  invoices: Rec[];
  orders: Rec[];
  summary?: { budget?: number; committed?: number; remaining?: number; lines?: Rec[]; error?: string };
}

export interface SafetyState {
  tournament: Rec | null;
  tournament_ref?: string;
  checklist: Record<string, unknown>;
  readiness_plan?: { missing?: string[]; match_dates?: string[] } | null;
  medical_coverage?: unknown;
  risk_assessments: Rec[];
  medical_bookings: Rec[];
  medical_credentials: Rec[];
  medical_quotes: Rec[];
  weather_checks: Rec[];
  emergency_plans: Rec[];
  emergency_contacts: Rec[];
  incidents: Rec[];
  signoffs: Rec[];
  venue_docs: Rec[];
}

export interface CommsState {
  accounts: Rec[];
  routes: Rec[];
  sync_states: Record<string, unknown>[];
  outbox: Rec[];
  inbox: Rec[];
  events: Rec[];
  suppressions: Rec[];
}
