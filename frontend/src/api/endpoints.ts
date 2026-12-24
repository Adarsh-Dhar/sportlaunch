import { apiGet, apiPost, apiPostVoid } from "./client";
import type {
  Approval,
  LoginResponse,
  MailState,
  Programme,
  ProgrammeState,
  Question,
  User,
} from "./types";

export const authApi = {
  me: () => apiGet<User>("/api/me"),
  login: (email: string, password: string) =>
    apiPost<LoginResponse>("/api/login", { email, password }),
  mfaEnroll: () =>
    apiGet<{ otpauth_uri: string; secret: string }>("/api/mfa/enroll"),
  mfaVerify: (code: string) =>
    apiPost<{ ok: boolean; user: User }>("/api/mfa/verify", { code }),
  logout: () => apiPostVoid("/api/logout"),
};

export const programmeApi = {
  list: () => apiGet<Programme[]>("/api/programmes"),
  state: (programme: string) =>
    apiGet<ProgrammeState>(
      `/api/state?programme=${encodeURIComponent(programme)}`,
    ),
  start: (goal: string, budget: number) =>
    apiPostVoid("/api/start", { goal, budget }),
  resume: (programme: string) => apiPostVoid("/api/resume", { programme }),
  decide: (programme: string, id: string, approve: boolean) =>
    apiPost<{ ok: boolean; result: unknown }>("/api/decide", {
      programme,
      id,
      approve,
    }),
  answer: (programme: string, id: string, text: string) =>
    apiPostVoid("/api/answer", { programme, id, text }),
  injectEvent: (programme: string, text: string) =>
    apiPostVoid("/api/event", { programme, text }),
};

export const mailApi = {
  state: (programme: string) =>
    apiGet<MailState>(`/api/mail?programme=${encodeURIComponent(programme)}`),
  route: (programme: string, agent: string, account_id: string) =>
    apiPostVoid("/api/mail/route", { programme, agent, account_id }),
  retry: (id: string) => apiPostVoid("/api/mail/retry", { id }),
  disconnect: (programme: string, account_id: string) =>
    apiPostVoid("/api/mail/disconnect", { programme, account_id }),
  updateAccount: (
    programme: string,
    account_id: string,
    patch: { display_name?: string; daily_limit?: number },
  ) => apiPostVoid("/api/mail/account", { programme, account_id, ...patch }),
  reprocess: (inbox_id: string) =>
    apiPostVoid("/api/mail/reprocess", { inbox_id }),
  oauthStart: async (programme: string) => {
    const r = await apiGet<{ url: string }>(
      `/api/mail/oauth/start?programme=${encodeURIComponent(programme)}`,
    );
    window.location.href = r.url;
  },
};

export type { Approval, Programme, ProgrammeState, Question, User };
