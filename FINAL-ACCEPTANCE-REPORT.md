# SportLaunch — Final Acceptance Report

Status: **IN PROGRESS** — fill each section only with evidence you have actually
observed. Do not check a box without the corresponding artefact (command output,
screenshot, delivery receipt, or stored record).

Legend: ✅ verified · ⚠️ partial / pending · ❌ failing · ➖ not applicable

## Build

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Next.js production build (`cd frontend && npm run build`) | ✅ | clean build |
| Frontend lint (`npx eslint src e2e`) + `tsc --noEmit` | ✅ | clean |

## Backend

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Full pytest (`python -m pytest -q`) | ✅ | 281 passed, 6 skipped |
| `python -m compileall -q sportlaunch tests demo_driver.py` | ✅ | clean |
| PostgreSQL concurrency (`SPORTLAUNCH_TEST_PG_URL=… pytest tests/test_pg_concurrency.py`) | ⚠️ | |

## Database

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Migration version applied (`python -m sportlaunch migrate`) | ⚠️ | |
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
| Community | ⚠️ | |
| Venue | ⚠️ | |
| Sponsorship | ⚠️ | |
| Finance | ⚠️ | |
| Procurement | ⚠️ | |
| Impact | ⚠️ | |
| Tournament | ⚠️ | |
| Workforce | ⚠️ | |
| Safety | ⚠️ | |
| Safeguarding | ⚠️ | |
| Operations | ⚠️ | |
| Programme Director | ⚠️ | |

Agent rows: specialist agents were exercised end-to-end in earlier
`demo_driver.py` runs (see demo acceptance below); the Playwright E2E stack
intentionally pauses agent LLM turns for determinism while keeping reply
routing and approval execution live.

Demo acceptance: `demo_driver.py` `acceptance()` now requires ALL specialist
tasks done, no pending approvals/questions, every match GO, an impact report,
and manual approval mode.

## Readiness

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Per-match GO with complete evidence | ⚠️ | matchday page renders; GO verified in demo_driver runs |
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
| OAuth connect + allowlisted recipient | ➖ pending — requires user credentials |
| Approved campaign delivered (check Sent) | ➖ pending |
| Inbound reply correlated (`email_worker --once`, Communications inbox) | ➖ pending |
| Reconciliation / retry behaviour | ✅ mocked tests in `tests/test_mail.py` |

## Weather

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Live Open-Meteo retrieval | ➖ pending — run `python scripts/live_adapter_smoke.py` |
| Forecast within 15-day horizon for match dates | ⚠️ | matches beyond horizon return `beyond_forecast` |

## Discovery

| Item | Status | Evidence |
| ---- | ------ | -------- |
| Live OpenStreetMap medical/venue search | ➖ pending — run `scripts/live_adapter_smoke.py` |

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
