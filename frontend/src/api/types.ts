export type Role = "admin" | "member";

export interface User {
  id: string;
  email: string;
  role: Role;
  tenant_id: string | null;
}

export interface Programme {
  id: string;
  goal: string;
  budget: number;
  mode: "simulator" | "live";
  status: string;
  tenant_id?: string | null;
  [key: string]: unknown;
}

export type TaskStatus =
  | "pending"
  | "in_progress"
  | "blocked"
  | "needs_approval"
  | "done"
  | "failed"
  | "retry_wait"
  | "waiting_input";

export interface Task {
  id: string;
  agent: string;
  status: TaskStatus;
  objective: string;
  summary?: string;
  attempts?: number;
  notes?: string[];
  dependencies?: string[];
  [key: string]: unknown;
}

export interface Approval {
  id: string;
  tier: number;
  tool: string;
  args: Record<string, unknown>;
  agent: string;
  task: string;
  status: string;
  decision?: string;
  reason?: string;
  context: Record<string, unknown> | null;
  [key: string]: unknown;
}

export interface Question {
  id: string;
  text: string;
  answer?: string;
  agent?: string;
  task?: string | null;
  [key: string]: unknown;
}

export interface Interaction {
  id: string;
  direction: "inbound" | "outbound";
  source: string;
  text: string;
  task: string;
  [key: string]: unknown;
}

export interface AuditEntry {
  id: string;
  created: string;
  agent: string;
  tool: string;
  result: { status: string; error?: string; [key: string]: unknown };
  [key: string]: unknown;
}

export interface ProgrammeState {
  running: boolean;
  programme: Programme[];
  tasks: Task[];
  approvals: Approval[];
  questions: Question[];
  interactions: Interaction[];
  audit: AuditEntry[];
}

export interface MailAccount {
  id: string;
  email: string;
  display_name: string;
  status: string;
  programme_id: string | null;
  last_sync_at?: string | null;
  daily_limit?: number | null;
  recipient_allowlist?: string[] | null;
  [key: string]: unknown;
}

export interface MailRoute {
  agent: string;
  programme_id: string | null;
  mail_account_id: string;
  email?: string;
  [key: string]: unknown;
}

export interface OutboxMessage {
  id: string;
  recipient: string;
  subject: string;
  status: string;
  attempts: number;
  mail_account_id: string;
  last_error?: string;
  [key: string]: unknown;
}

export interface InboxMessage {
  id: string;
  sender: string;
  subject: string;
  classification: string;
  status: string;
  correlation?: string;
  [key: string]: unknown;
}

export interface Suppression {
  id: string;
  email: string;
  reason: string;
  [key: string]: unknown;
}

export interface MailState {
  accounts: MailAccount[];
  routes: MailRoute[];
  sync_states: Record<string, unknown>;
  outbox: OutboxMessage[];
  inbox: InboxMessage[];
  events: Record<string, unknown>[];
  suppressions: Suppression[];
}

export interface LoginResponse {
  ok: boolean;
  mfa_required?: boolean;
  mfa_enroll?: boolean;
  user?: User;
}
