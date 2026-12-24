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
};

// ---- types (mirror sportlaunch/api/schemas.py) ----------------------------

export interface User {
  id: string;
  email: string;
  display_name?: string | null;
  tenant_id?: string | null;
  role: string;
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
  tasks: (pid: string, params?: { status?: string; agent?: string }) => {
    const q = new URLSearchParams();
    if (params?.status) q.set("status", params.status);
    if (params?.agent) q.set("agent", params.agent);
    const qs = q.toString();
    return api.get<Task[]>(`/api/v1/programmes/${pid}/tasks${qs ? `?${qs}` : ""}`);
  },
  task: (pid: string, tid: string) =>
    api.get<TaskDetail>(`/api/v1/programmes/${pid}/tasks/${tid}`),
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
  sponsors: (pid: string) => api.get<Record<string, unknown>[]>(`/api/v1/programmes/${pid}/sponsors`),
  outreach: (pid: string) =>
    api.get<{ outbound: Rec[]; inbound: Rec[]; campaigns: Rec[]; followups: Rec[] }>(`/api/v1/programmes/${pid}/outreach`),
  participants: (pid: string) =>
    api.get<{ participants: Rec[]; consents: Rec[]; flags: Rec[] }>(`/api/v1/programmes/${pid}/participants`),
  tournament: (pid: string) =>
    api.get<TournamentState>(`/api/v1/programmes/${pid}/tournament`),
  venues: (pid: string) =>
    api.get<{ venues: Rec[]; bookings: Rec[]; calendar_events: Rec[] }>(`/api/v1/programmes/${pid}/venues`),
  workforce: (pid: string) => api.get<WorkforceState>(`/api/v1/programmes/${pid}/workforce`),
  finance: (pid: string) => api.get<FinanceState>(`/api/v1/programmes/${pid}/finance`),
  procurement: (pid: string) =>
    api.get<{ orders: Rec[]; purchase_orders: Rec[]; quotes: Rec[]; deliveries: Rec[]; suppliers: Rec[] }>(`/api/v1/programmes/${pid}/procurement`),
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
  reprocessMail: (inbox_id: string) => api.post(`/api/v1/communications/reprocess`, { inbox_id }),
  disconnectMail: (pid: string, account_id: string) =>
    api.post(`/api/v1/programmes/${pid}/communications/disconnect`, { account_id }),
  updateMailAccount: (pid: string, account_id: string, patch: Record<string, unknown>) =>
    api.post(`/api/v1/programmes/${pid}/communications/account`, { account_id, ...patch }),
  mailOAuthStart: (pid: string) =>
    api.get<{ url: string }>(`/api/v1/programmes/${pid}/communications/oauth/start`),
  adminUsers: () => api.get<Record<string, unknown>[]>("/api/v1/admin/users"),
  adminTenants: () => api.get<Record<string, unknown>[]>("/api/v1/admin/tenants"),
};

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
  checklist: Record<string, string>;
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
