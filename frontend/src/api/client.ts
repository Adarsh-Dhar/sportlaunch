/** Typed fetch wrapper for the FastAPI backend. Session cookies carry auth. */

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function parse(r: Response): Promise<unknown> {
  const text = await r.text();
  try {
    return text ? JSON.parse(text) : null;
  } catch {
    return text;
  }
}

async function detail(r: Response): Promise<string> {
  const body = (await parse(r)) as { detail?: unknown } | string | null;
  if (body && typeof body === "object" && "detail" in body) {
    const d = body.detail;
    return typeof d === "string" ? d : JSON.stringify(d);
  }
  return typeof body === "string" && body ? body : `request failed (${r.status})`;
}

export async function apiGet<T>(path: string): Promise<T> {
  const r = await fetch(path);
  if (r.status === 401) throw new ApiError(401, "Signed out");
  if (!r.ok) throw new ApiError(r.status, await detail(r));
  return (await parse(r)) as T;
}

export async function apiPost<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  });
  if (r.status === 401) throw new ApiError(401, "Signed out");
  if (!r.ok) throw new ApiError(r.status, await detail(r));
  return (await parse(r)) as T;
}

export async function apiPostVoid(path: string, body?: unknown): Promise<void> {
  await apiPost(path, body);
}
