# SportLaunch — Final Release Report

Date: 2026-12-26 (IST). Branch: `main`. Head commit at report time: `75240c1`
("Harden matchday readiness: verified equipment, scoped staffing conflicts,
financial fingerprint").

## Scope delivered this sprint

Final hardening pass over the existing FastAPI + Google ADK + SQLAlchemy/
PostgreSQL backend and Next.js operator UI. No infrastructure rewrites, no new
agents, no duplicated business logic in React.

### Phase 1 — Matchday readiness (`sportlaunch/matchday/readiness.py`)

Verified already-correct and fixed the remaining defect:

- Risk assessment: complete hazards + human-approved review + human-verified
  `risk_assessment` safety check unexpired at the match date, correctly scoped
  per match/date — mandatory, every failure is NO_GO.
- Teams: both sides must be registered in the tournament, distinct, non-
  placeholder; fixture dates validated against tournament bounds; match
  status checked; same-team simultaneous fixtures rejected.
- Rosters validated independently per side against configured/sport-minimum
  sizes; every participant must be approved, consent-verified, DOB-verified
  and age-eligible **on each match date** under the configured competition
  age category.
- Officials: date/slot/role-scoped usable assignments only (real availability
  reply that confirms, qualified roles human-verified, credential valid on the
  match date). **Fixed:** simultaneous-official conflicts are now scoped to
  the affected matches only — an unrelated fixture at another slot is no
  longer penalised.

### Phase 2 — Equipment & procurement

- New `equipment_requirement` record kind + `record_equipment_requirement`
  domain tool (tier 1) + `POST /api/v1/programmes/{pid}/equipment-requirements`
  (procurement capability) + procurement UI "Requirements" tab.
- `place_order` accepts structured `lines` [{item, quantity, unit, sport}];
  `update_order_status` accepts structured `received_lines` (verified received
  quantities). Legacy text orders keep working.
- Readiness rule: equipment counts as physically present **only** when the
  order is linked to the match/tournament, status `delivered`, carries delivery
  evidence, `expected_delivery` on/before match day, `receipt_verified`, and
  verified received quantity of the exact item meets the requirement. Ordered,
  confirmed and in-transit stock never counts. Structured requirements are
  matched on item/unit/sport; insufficient ordered or received quantity,
  wrong item, wrong sport, partial/overdue/unproven/unverified delivery all
  fail. Mandatory requirement failures are NO_GO; non-mandatory shortfalls
  degrade to AT_RISK.

### Phase 3 — Fingerprints & policy

- `domain._assessment_version` / `domain._fingerprint` and the readiness
  equivalents digest the same `_evidence_parts` mapping (aligned by
  construction). Added `equipment_requirements` and spend-bearing
  `financial_approvals` (canonical `FINANCIAL_APPROVAL_TOOLS` set shared with
  the spending check) to the digest, so material equipment/financial changes
  invalidate stale sign-offs and run sheets.
- Policy: mandatory failure → NO_GO; only non-mandatory warnings → AT_RISK;
  all mandatory satisfied → GO. Matches the specified mandatory/conditional
  split (equipment and financial approvals are conditional on requirement).

### Phase 4 — Recovery

All five disruption scenarios (official unavailable, venue cancelled, medical
provider cancelled, weather warning, supplier delivery delayed) verified
end-to-end by the existing suite: persistence, affected-match identification,
validated alternatives, schedule/budget consequences, human approval,
idempotent exact-action execution, readiness recalculation, stale
sign-off/run-sheet invalidation and audit preservation — including rejection,
stale-plan revalidation, invalid alternatives, failed execution and duplicate
execution cases.

### Phase 5 — Regression

- New management route mapped to the `procurement` capability (403 for
  members without it — covered by the route-iteration security test).
- `test_every_tool_on_every_agent` extended for `record_equipment_requirement`.
- Procurement page shows requirements; API client types extended.

## Files changed (commit 75240c1)

- `sportlaunch/matchday/readiness.py` — scoped simultaneous conflicts;
  structured equipment evaluation; evidence parts via domain.
- `sportlaunch/tools/domain.py` — `FINANCIAL_APPROVAL_TOOLS`, order
  `lines`/`received_lines`, `record_equipment_requirement`, digest coverage.
- `sportlaunch/api/routers/management.py` — `OrderLineIn`, `lines`,
  `received_lines`, equipment-requirements endpoint, capability mapping.
- `sportlaunch/api/routers/resources.py` — procurement payload includes
  `equipment_requirements`.
- `sportlaunch/agents.py` — procurement agent gains the new tool.
- `frontend/src/lib/api.ts`, `frontend/.../procurement/page.tsx` — types +
  Requirements tab.
- `tests/test_matchday.py` — +17 regression tests; fixture order now
  receipt-verified; supplier-recovery test uses honest in-transit → delayed →
  delivered+verified flow.
- `tests/test_all_tools.py` — exercise the new tool.

## Test evidence (all run 2026-12-26, this machine)

| Check | Command | Result |
|---|---|---|
| Backend suite (baseline, pre-change) | `.venv/bin/python -m pytest tests -x -q` | 281 passed, 6 skipped |
| Backend suite (final) | `.venv/bin/python -m pytest tests -q` | **298 passed, 6 skipped** (~67s) |
| PG concurrency/migrations | `SPORTLAUNCH_TEST_PG_URL=postgresql+psycopg://…@localhost:55432/sl_pgtest .venv/bin/python -m pytest tests/test_pg_concurrency.py -x -q` | **6 passed** (dedicated `sl_pgtest` DB, alembic through 0008) |
| Frontend lint | `cd frontend && pnpm exec eslint src e2e` | clean, 0 problems |
| Frontend build/typecheck | `cd frontend && pnpm build` | success (Next 16.5.3, all routes) |
| Playwright (prod build) | `E2E_DATABASE_URL=postgresql+psycopg://…@localhost:55432/sportlaunch pnpm test:e2e` | **36 passed (6.0m)** — chromium + mobile, against rebuilt `sportlaunch-e2e` compose stack |
| Docker stack | `docker compose up -d --build` (main project) + `docker compose -p sportlaunch-e2e up -d --build` | all services up; migrate applied; api 401 auth-gated; web 307→login; postgres healthy |

Skipped tests are the 6 PG tests under the default env (they require
`SPORTLAUNCH_TEST_PG_URL`; run separately above — all pass).

## Migrations

Alembic chain through `0008_user_capabilities` applied by the `migrate`
compose service on both stacks; no new migrations were needed (new record
types live in the schemaless `records` table).

## External integrations genuinely verified

- Gmail/mail worker: container running; mail paths covered by
  `tests/test_mail.py` (simulated adapter). No live Gmail send was performed.
- LLM agents: Google ADK wiring exercised in tests with fake/one-call models;
  the scripted demo below uses the real Gemini key where available.

## Demonstration

`demo_driver.py --mode scripted` ran against a fresh SQLite DB
(`/tmp/sl-demo2.db`, log `/tmp/demo-run2.log`) with the real Gemini key,
resumed twice via `--programme programme-4b69375f` after the driver's
stability counter tripped during provider throttling. Final state:

- **7/11 specialist tasks done**: community (organisations + contacts +
  outreach), venue (grounds, quotes, all match-date bookings confirmed),
  sponsorship (proposals, interest tracking), tournament (8 teams, fixtures,
  15 matches), procurement (equipment sourced, order placed), finance
  (budget lines), impact (verified metrics report).
- **In progress at provider-throttle stop**: workforce (staffing matrix,
  availability replies processed, credentials recorded — assignment loops
  pending), safeguarding (all 15 participants registered, guardian consents
  and age checks across all match dates — approval gates pending), safety
  (risk assessment, 8 weather checks, emergency plan, medical coverage
  booking approvals raised), operations (pending on safety sign-off).
- 78 approval records exercised (scripted SIMULATED decisions — labelled as
  such, never claimed as human-in-the-loop).
- **New equipment logic verified live**: the procurement agent used
  `record_equipment_requirement` to declare jerseys×8, footballs×30,
  cones×8, first-aid kit×1; readiness correctly reported
  `verified received 0 < required N` for each because orders were not yet
  delivered + receipt-verified — no false GO.
- Provider note: Gemini free-tier quota (15 req/min, shared across two
  configured models) caused 429/503 throttling; the engine's retry_wait +
  circuit-breaker path absorbed it (tasks recovered, none corrupted).

The deterministic equivalents of every demonstration step (programme
creation → clearance → venues/workforce → scheduling → safety evidence →
readiness → all five recoveries → rehearsal isolation → portal privacy →
evidence pack) are covered by the 298-test backend suite and the 36-spec
Playwright run above.

## Remaining limitations

- Agent-driven demo requires a valid `GOOGLE_API_KEY`; without it agent
  tasks fail fast (deterministic tools/tests unaffected).
- Equipment "physically present" evidence is only as strong as the human
  receipt-verification step; the system enforces the flag, humans supply the
  judgement (by design).
- Tournament-wide equipment requirements apply to every match in the
  tournament; per-match scoping is available via `match_id`.
- Legacy text-only orders satisfy equipment only through the legacy path
  (delivered + verified + on time); they cannot satisfy structured
  per-item requirements.
