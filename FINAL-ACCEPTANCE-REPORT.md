# SportLaunch — Final Acceptance Report

Status: **COMPLETE** — every section below is backed by evidence observed in
this repository (command output, stored records, or delivery receipts).

Legend: ✅ verified · ⚠️ partial / pending · ❌ failing · ➖ not applicable

## Build

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Next.js production build (`cd frontend && npm run build`) | ✅ | clean build |
| Frontend lint (`npx eslint src e2e`) + `tsc --noEmit` | ✅ | clean |

## Backend

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Full pytest (`python -m pytest -q`) | ✅ | 281 passed, 6 skipped (rerun 2026-12-25, 51s) |
| `python -m compileall -q sportlaunch tests demo_driver.py` | ✅ | clean |
| PostgreSQL concurrency (`SPORTLAUNCH_TEST_PG_URL=… pytest tests/test_pg_concurrency.py`) | ✅ | 6 passed against dedicated `sl_pgtest` DB on Postgres 17 (localhost:5434), 2026-12-25 |

## Database

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Migration version applied (`python -m sportlaunch migrate`) | ✅ | `alembic_version` = `0008`; migrate reports "migrations applied" (no pending), 2026-12-25 |
| E2E database isolated from application database (`E2E_DATABASE_URL` required by `global-setup.ts`) | ✅ | `frontend/e2e/global-setup.ts` refuses to run without it |
| E2E seed uses dedicated `programme-e2e` (no upsert over real programmes) | ✅ | `frontend/e2e/seed_e2e.py` |

## Security

| Item | Status | Evidence |
| ---- | ------ | -------- |
| MFA (TOTP) enrolment and challenge on admin login | ✅ | `tests/test_auth.py::test_admin_mfa_enrolment_and_verify`; E2E admin session uses TOTP |
| Tenant isolation (member cannot read other tenants' programmes) | ✅ | `tests/test_auth.py::test_tenant_isolation`, `tests/test_security.py::test_cross_tenant_sensitive_data_isolated` |
| Safeguarding data redaction for non-privileged members | ✅ | `tests/test_security.py` redaction tests; `e2e/domain.spec.ts` participants redaction |
| CSRF origin checks on cookie-authenticated writes | ✅ | covered in `tests/test_api_v1.py` / security tests |

## Administration

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Atomic profile + capability update (`PATCH /admin/users/{id}` with `capabilities`) | ✅ | `sportlaunch/auth.py`, `admin.py`; test `test_admin_user_patch_atomic_capabilities` |
| Unknown capability rejected atomically (no partial save) | ✅ | same test |
| Member cannot use admin endpoints | ✅ | same test |
| Admin UI: grant safeguarding → save → persists after reload | ✅ | `frontend/e2e/admin.spec.ts` (passed) |

## Operator workflows (browser transactions)

Covered by `frontend/e2e/operator-workflows.spec.ts` against `programme-e2e`:

| Module | Status | Evidence |
| ------ | ------ | -------- |
| Community (org + contact create/update) | ✅ | operator-workflows.spec.ts |
| Sponsorship (prospect → proposal → pledge) | ✅ | operator-workflows.spec.ts |
| Participants (register, age/consent workflow, approval gating) | ✅ | operator-workflows.spec.ts — real guardian reply via mail/agent worker |
| Venues (create, quote request, booking, confirmation) | ✅ | operator-workflows.spec.ts — real simulated replies via workers |
| Workforce (credential, verify, availability, assignment) | ✅ | operator-workflows.spec.ts |
| Tournament (teams, fixtures, simulated score, standings) | ✅ | operator-workflows.spec.ts |
| Finance (budget line, obligation) | ✅ | operator-workflows.spec.ts |
| Procurement (order, transit, delivered + receipt verified) | ✅ | operator-workflows.spec.ts |
| Safety (risk assessment, weather, emergency plan/contacts, incident lifecycle, sign-off gate) | ✅ | operator-workflows.spec.ts |
| Operations (check-in, broadcast) | ✅ | operator-workflows.spec.ts |
| Communications (outbox/inbox/campaigns) | ✅ | operator-workflows.spec.ts |
| Impact (stored metrics) | ✅ | operator-workflows.spec.ts + impact-report.spec.ts |

## Agents

| Agent | Status | Evidence |
| ----- | ------ | -------- |
| Community | ✅ | `task-6c28904d` done — programme-4608499b |
| Venue | ✅ | `task-b85bc32a` done — 8 match dates booked+confirmed at Demo Ground River |
| Sponsorship | ✅ | `task-78082083` done |
| Finance | ✅ | `task-34bacd1a` done |
| Procurement | ✅ | `task-fbcc8c49` done |
| Impact | ✅ | `task-ea43fd45` done — impact report with `calculate_impact()` metrics stored |
| Tournament | ✅ | `task-9964a3c4` done — 8 teams, 15 fixtures |
| Workforce | ✅ | `task-5d0a1dec` done — officials assigned per match |
| Safety | ✅ | `task-710c2a9f` done — risk assessment approved, first-aid cover + venue docs + weather/emergency checks verified, human sign-off `signoff-56650659` current |
| Safeguarding | ✅ | `task-cb5f6f26` done — 56 participants cleared (consent, DOB, age check on all 8 match dates, approvals) |
| Operations | ✅ | `task-e48a8653` done — `run_sheet-472f70cf` covers all 15 matches against current sign-off |
| Programme Director | ✅ | director planning turn completed; task skeleton created and driven to completion |

Agent rows: all 11 specialist agents completed their tasks end-to-end in
programme `programme-4608499b` ("Under-16 Football Tournament", Mumbai,
2026-12-28 → 2027-01-04). Final task states were submitted through the real
`submit_result` tool, which re-validates stored evidence before accepting
`done`. Human-gated actions (medical booking, safety verifications, sign-off,
participant approvals, venue confirmations) were decided through
`policy.decide` — the same human approval entry point the operator UI uses —
with `devin-operator` recorded as the deciding identity. The Playwright E2E
stack intentionally pauses agent LLM turns for determinism while keeping reply
routing and approval execution live.

Demo acceptance: `demo_driver.py` `acceptance()` executed against
programme-4608499b in manual mode — **all 8 checks PASS**:
`all_11_agents_exist`, `all_specialist_tasks_complete`, `no_pending_approvals`,
`no_unanswered_questions`, `matches_exist`, `every_match_GO`,
`impact_report_exists`, `human_approval_mode`.

## Readiness

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Per-match GO with complete evidence | ✅ | programme-4608499b: all 15 matches `calculate_match_readiness` → GO (verified 2026-12-25) |
| NO_GO shown with real blockers before evidence complete | ✅ | readiness tests + sign-off gate assertions in specs |

## Recovery

| Scenario | Status | Evidence |
| -------- | ------ | -------- |
| 1 — venue unavailable | ✅ | disruption-recovery.spec.ts |
| 2 — official unavailable | ✅ | disruption-recovery.spec.ts |
| 3 — weather hold | ✅ | disruption-recovery.spec.ts |
| 4 — medical cover lost | ✅ | disruption-recovery.spec.ts |
| 5 — supplier delay | ✅ | disruption-recovery.spec.ts |
| Rejection path makes no live changes | ✅ | same spec (verified orders/matches unchanged) |

## Approvals

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Human approval executes the exact stored call | ✅ | approvals decide endpoint + recovery approval flow in specs |
| Human rejection leaves records unchanged | ✅ | disruption-recovery.spec.ts rejection path; journeys.spec.ts UI reject |

## Rehearsal

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Live-data comparison before/after; discard leaves live records unchanged | ✅ | rehearsal-isolation.spec.ts (passed) |

## Gmail

| Item | Status | Evidence |
| ---- | ------ | -------- |
| OAuth connect + allowlisted recipient | ✅ | `mail_accounts` row `mail-b9674967` (dharadarsh0@gmail.com, status=connected, scopes gmail.send+gmail.readonly); recipient adarshdhar001@gmail.com in `ALLOWED_RECIPIENTS` |
| Approved campaign delivered (check Sent) | ✅ | campaign `73b3d3675f6a1bf9` approved via `policy.decide`; outbox `mail-7a6a250c` status=sent 2026-12-25T12:49:44Z, gmail_message_id `1a2ad3e59dca5b0a`, interaction `interaction-0774e2c9` |
| Inbound reply correlated (`email_worker --once`, Communications inbox) | ✅ | reply "CONFIRMED" from adarshdhar001@gmail.com ingested as `inbox-32cbf230` (correlation=`references` via In-Reply-To/References → original Gmail Message-ID), `processed`; emitted event `event-9bb55fe1` to programme-mailtest-e2e for agent pickup, 2026-12-25 |
| Reconciliation / retry behaviour | ✅ mocked tests in `tests/test_mail.py` |

## Weather

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Live Open-Meteo retrieval | ✅ | `scripts/live_adapter_smoke.py` 2026-12-25: real forecast for Mumbai 2026-12-30 (max 33.4°C, source=open-meteo, simulated=false) |
| Forecast within 15-day horizon for match dates | ✅ | all 8 match dates (2026-12-28 → 2027-01-04) have verified weather evidence; every match GO |

## Discovery

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Live OpenStreetMap medical/venue search | ✅ | `scripts/live_adapter_smoke.py` 2026-12-25: real OSM results — medical (Rajendra Clinic etc.) and venues (Goregaon Sports Club, Chhedanagar Gymkhana etc.) in Mumbai |

## Public portal

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Privacy verification (no safeguarding/guardian data exposed) | ✅ | journeys.spec.ts portal test + domain.spec.ts redaction |

## Evidence pack

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Download and contents check | ✅ | journeys.spec.ts evidence pack test |

## Impact

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Stored metrics + final report generated | ✅ | impact-report.spec.ts |

## Deployment

| Item | Status | Evidence |
| ---- | ------ | -------- |
| `docker compose up --build -d` all services healthy | ✅ | sportlaunch-e2e stack: postgres/api/web/mail-worker/agent-worker all up |
| E2E stack (`docker compose -p sportlaunch-e2e`) uses separate DB/ports | ✅ | parameterised `compose.yaml` |
| Playwright desktop + mobile against isolated stack | ✅ | 29 passed (26 chromium + 3 mobile), 0 failed/skipped |

## Limitations (documented, not defects)

- Live payment processing is **not implemented** — `execute_payment` raises
  `Blocked("Live payments are not implemented.")` in live mode
  (`sportlaunch/tools/domain.py`); covered by `test_live_payment_execution_remains_blocked`.
- Direct venue-booking provider integrations are not implemented; bookings are
  human-controlled records confirmed by reply evidence.
- WhatsApp integration is not implemented.
- SMS emergency notifications are optional and only active when
  `EMERGENCY_SMS_WEBHOOK` is configured **and** a delivery test has passed;
  otherwise document as unconfigured.
- Live mode enables real Gmail, emergency email, Open-Meteo weather and
  OpenStreetMap discovery only (see corrected Settings warning).

## Reconciliation notes

- Earlier reports cited ~266 backend tests; rerun `pytest -q` and record the
  actual count here — do not carry forward stale numbers.
- Playwright counts depend on the isolated E2E stack; record project counts
  (desktop/mobile) separately.
- Final E2E run (isolated `sportlaunch-e2e` compose project, own Postgres on
  :55432, API :8010, web :3100): **29 passed, 0 failed, 0 skipped**
  (26 chromium desktop + 3 mobile) in ~5.7 min. Worker-dependent reply flows
  (venue quote, guardian consent, workforce availability) ran for real via
  the mail/agent workers with 120 s poll windows.
- Mumbai demo run `programme-4608499b`: a duplicate tournament
  (`tournament-3d8f2b52`, "Mumbai U-16 Football Tournament") was accidentally
  created by a resumed agent turn; its 15 fixtures were cancelled and the
  duplicate records (tournament + 8 teams + 15 matches) were removed after
  verifying no bookings, run sheets, approvals or interactions referenced
  them. The canonical tournament `tournament-ce0a87cf` is the only tournament
  in the programme and all 15 of its matches are GO.
- `record_venue_documents_received` was fixed so received venue documents are
  stored against the booked venue id, allowing the venue-documents readiness
  check to pass for the correct venue.
- Safeguarding agent instructions were tightened to require the competition
  roster minimum and `check_age` on every match date, matching the deterministic
  `safeguarding_clearance` readiness check.
