# SportLaunch — agent notes

## Layout

- `sportlaunch/` — Python FastAPI backend (agents, engine, policy, mail, store).
  - `sportlaunch/ui.py` — FastAPI app + legacy HTML dashboard (kept during migration).
  - `sportlaunch/api/` — versioned JSON API mounted at `/api/v1` (deps, schemas, routers).
- `frontend/` — Next.js (App Router, TS, Tailwind) operator UI. Talks to the
  backend only through same-origin `/api/*` rewrites (`next.config.ts`,
  target from `SPORTLAUNCH_API_URL`, default `http://127.0.0.1:8000`).
  `output: "standalone"` + `frontend/Dockerfile` → `web` service in compose.
- `tests/` — pytest suite (`tests/test_api_v1.py` covers the v1 API).
- `frontend/e2e/` — Playwright specs + `seed_e2e.py` fixture seeder
  (E2E tenant/member login, tags the richest programme for the member).

## Run locally

Backend (needs Postgres — `docker compose up -d postgres`, or any DATABASE_URL):

```sh
set -a; . ./.env; set +a
.venv/bin/python -m sportlaunch.ui --port 8010
```

Frontend:

```sh
cd frontend
npm install
npm run dev -- --port 3100   # SPORTLAUNCH_API_URL in .env.local points at the API
```

Ports 3000/8000 are commonly taken on this machine — 3100/8010 are used here.

## Auth

- Session = signed cookie via Starlette SessionMiddleware (same for legacy UI
  and `/api/v1`). Admins must complete TOTP MFA; members log in with password only.
- CSRF: cookie-authenticated writes are checked for a matching `Origin`/`Host`;
  extra browser origins go in `SPORTLAUNCH_ALLOWED_ORIGINS` (see `.env.example`).
- Test admin created during development: `admin@sportlaunch.local` (change it).

## Verify

```sh
.venv/bin/python -m pytest tests -x -q     # backend
cd frontend && npm run build               # frontend typecheck + build
cd frontend && npx eslint src e2e          # lint
cd frontend && npm run test:e2e            # Playwright (needs both dev servers up)
```

E2E prerequisites: backend on :8010 and `npm run dev -- --port 3100` running;
`global-setup` seeds the E2E tenant/member (`e2e@sportlaunch.local` /
`e2e-password-123`, admin `e2e-admin@sportlaunch.local`) against
`E2E_DATABASE_URL` — a disposable database that MUST differ from
`DATABASE_URL`. The API under test must run with `DATABASE_URL=$E2E_DATABASE_URL`
too, or logins/seeding land in different databases. `seed_e2e.py` clones the
richest programme into `programme-e2e`; it never modifies existing programmes.

Full stack: `docker compose up -d --build` runs postgres + migrate + api +
mail-worker + agent-worker + web (Next standalone, `WEB_PORT`, default 3000).

## Conventions

- All record reads/writes are programme-scoped via `runtime.PROGRAMME`
  (`scoped(pid)` in `sportlaunch/api/deps.py`).
- v1 routers must authenticate (`current_user`), authorize
  (`programme_for_user` / `authn.can_access_programme`) and reuse domain tools —
  never mutate `Store` records generically from the API.
- Tool functions are policy-gated: calling them server-side for human actions
  is audited and returns `{ok, status, data, error}` envelopes; unwrap `data`.
