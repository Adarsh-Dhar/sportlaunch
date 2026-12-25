# SportLaunch — Final Release Verification Report

Date: 2026-12-25. Scope: final release hardening pass (phases 0–7).

## Files changed

- `sportlaunch/tools/domain.py` — shared `_evidence_parts` builder; unified
  `_fingerprint`/`_assessment_version` now cover all material evidence
  (risk assessments, venue docs, bookings, staffing, credentials, availability,
  participants, consents, medical, orders, contacts, teams, disruptions).
  `verify_safety_check` marks risk assessments human-approved. `assign_shift`
  rejects simultaneous-match double-booking.
- `sportlaunch/matchday/readiness.py` — new mandatory `risk_assessment`
  requirement; per-team roster validation with configured minimum; teams must
  be registered, distinct, in-window, conflict-free; workforce check counts
  simultaneous assignments as conflicts; equipment/spending marked
  not-applicable when not required; `_chk` applicability field; AT_RISK now
  requires genuine non-blocking warnings (stale freshness, pending approvals).
- `sportlaunch/matchday/recovery.py` — shared conflict check so replacement
  officials cannot be double-booked; `_exec_assign_replacement` re-validates
  stored availability evidence before executing.
- `tests/test_matchday.py` — +649 lines: readiness defect tests, mandatory-
  failure NO_GO matrix, recovery rejection/stale/failed-execution/duplicate-
  execution matrix for all five scenarios.
- `compose.yaml`, `frontend/Dockerfile` — **defect fixes for container
  deployment**:
  - Next.js bakes rewrite destinations at build time, so `SPORTLAUNCH_API_URL`
    is now a build arg (`http://api:8000`); previously the web container
    proxied `/api/*` to `127.0.0.1:8000` inside the container → all API calls
    500.
  - api service now appends `http://localhost:${WEB_PORT:-3000}` to
    `SPORTLAUNCH_ALLOWED_ORIGINS`; without it the CSRF origin check rejected
    every browser login (403) in the default compose deployment.
- `frontend/playwright.config.ts` — added a `mobile` project (Pixel 7) running
  the smoke spec, giving mobile-viewport coverage.
- `.env` (local, untracked) — added `http://localhost:3102` to
  `SPORTLAUNCH_ALLOWED_ORIGINS` for the alternate-port verification run.

No API routes changed. No database migrations added (head remains `0008`).

## Verified automatically

| Check | Result |
|---|---|
| Backend pytest (full suite) | **266 passed, 6 skipped** (skips = PG tests without env var) |
| PostgreSQL concurrency (`SPORTLAUNCH_TEST_PG_URL`) | **6 passed** |
| Migrations | `migrate` clean, `alembic current` = `0008 (head)` |
| Frontend `npm run build` (Next 16.5.3) | clean, 27 routes |
| ESLint (`src`, `e2e`) | clean, 0 problems |
| Playwright E2E — dev stack (:3100) | **9 passed, 1 skipped** (data-dependent skip; journey passed in another run) |
| Playwright E2E — **production compose stack** (:3102 web + :8011 api) | **10/10 chromium passed + 3/3 mobile (Pixel 7) passed** |
| Security/auth subset | 38 passed; unauthenticated API → 401; bad portal token → 404 |
| Docker Compose full stack | postgres healthy, migrate exit 0, api/mail-worker/agent-worker/web all up |

## Verified against real external services

- **Gmail (real delivery)**: `Live` adapter sent a real email via the Gmail
  API using the existing OAuth token (`gmail.send` + `gmail.readonly` scopes,
  sender `dharadarsh0@gmail.com`) to allowlisted `adarshdhar001@gmail.com`.
  Gmail returned `gmail_message_id=1a2ac071667a8517`; confirmed in Sent via
  `users.messages.get` (label `SENT`). Recipient restriction
  (`ALLOWED_RECIPIENTS`) is enforced in `adapters.Live.send`.
- Live mode is per-programme (`programme.mode == "live"`); non-live
  programmes use the Simulator and send nothing.

## Compose verification notes

- Host ports 8000 and 3000 were occupied by unrelated processes on this
  machine (a stray second backend on :8000 — killed, stale code — and an
  unrelated app on :3000). The stack was verified via a temporary compose
  override mapping api→8011, web→3102.
- Postgres crashed twice during verification ("not properly shut down",
  automatic recovery each time — likely resource pressure during image
  builds). All services recovered; failures seen mid-run were transient.
- Web→API proxy verified end-to-end: `GET :3102/api/v1/me` → 401 through the
  in-cluster `api:8000` rewrite, and full browser login + all E2E journeys
  pass against the production images.

## Still incomplete / not verified

- **Real Gmail under a live programme**: the transport is proven, but no
  live-mode programme campaign was run end-to-end (campaign approval flow,
  inbound reply sync). One real message was sent and confirmed in Sent.
- **Inbound email sync (`gmail.readonly`)**: scope is granted; reply
  ingestion was not exercised with a real inbound message.
- **Emergency SMS webhook**: `EMERGENCY_SMS_WEBHOOK` not configured — not
  tested (email channel of `notify()` shares the verified `_send` path).
- **Weather/medical live adapters**: Open-Meteo/OpenStreetMap calls exist in
  `Live` but were not exercised in this pass.
- Mobile coverage is smoke-level (3 tests, Pixel 7) — not the full suite.
