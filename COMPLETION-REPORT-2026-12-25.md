# SportLaunch — final completion pass (2026-12-25)

This report responds to the external review checklist ("SportLaunch is not
finished yet — 0/32"). Most items were already implemented in the tree; this
pass **verified each one against the code and the test suite**, fixed the
remaining real defects, and ran every verification that can be run locally.

## Verification results

| Check | Result |
|---|---|
| Backend pytest (`tests/`) | **253 passed** (247 + 6 Postgres concurrency tests run against the live `sportlaunch-postgres` container via `SPORTLAUNCH_TEST_PG_URL`) |
| Alembic migration | `python -m sportlaunch migrate` — applied cleanly on Postgres |
| Next.js production build | `npm run build` — passed |
| ESLint (`src` + `e2e`) | clean, exit 0 |
| Playwright E2E | **10/10 passed** (backend :8010 + frontend dev :3100) |
| Real Gmail delivery | Not verifiable here — needs live Gmail credentials; see "Not proven" |
| Full `docker compose up --build` | Not run end-to-end; individual services verified (postgres migrated, api serves, web builds) |

The reviewer's "pytest blocked — google.adk missing" was an environment issue:
this repo's `.venv` already contains `adk`, and the suite collects and passes.

## Checklist disposition

### 1. Critical readiness / safety — all implemented and tested

Verified in `sportlaunch/matchday/readiness.py` and covered by
`tests/test_matchday.py`:

- **Venue-document expiry vs match date** — `_check_venue_docs` judges
  `expires_at` against the match date (`horizon = m["date"]`), not today.
- **Document completeness** — `REQUIRED_VENUE_DOC_TYPES = (safety, insurance,
  fire)`; every required type needs its own verified, unexpired record.
- **Staff qualifications** — `_credential_valid_on` requires a verified
  credential unexpired on the match date plus `qualification_verified_by ==
  "human"`.
- **Staff availability** — `_usable_assignment` requires an inbound reply
  that `_reply_confirms_availability` accepts (a real "yes", not just any
  reply) plus `_reply_covers` matching role/date/tournament.
- **Emergency verification** — `_safety_check_verified` requires
  `verified_by == "human"` and unexpired-for-match-date; contact entries must
  be reachable (real contact id, plausible phone ≥7 digits, or valid email).
- **Financial approvals** — `_check_spending` fails on pending Tier-3+
  approvals for `SPEND_APPROVAL_TOOLS`.
- **Equipment readiness** — orders must be linked to the match/tournament,
  have positive line quantities, compatible sport, `expected_delivery` on or
  before match day, and real delivery evidence (`delivered_at`/`delivery_note`)
  when marked delivered.
- **Run-sheet freshness** — `_assessment_version` digests all safety evidence
  (medical, staffing, participants, weather, venue docs, incidents, bookings);
  sign-offs/run sheets with stale fingerprints or versions stop counting.
- **Age eligibility** — `_configured_age_limit` reads `max_age`/`age_limit`/
  `age_group`/`category` (U16, under-18, …) from the tournament record; falls
  back to the stored check, then 16.

Policy note (corrected 2026-12-25): the earlier wording here was wrong.
`run_sheet` is unconditionally mandatory. `equipment` is dynamically
mandatory whenever a match requires equipment (explicit flag or linked
orders) — `_equipment_requirement` decides per match. `spending_approval`
is dynamically mandatory whenever money is in play (recorded budget,
commitments, spend-bearing orders or pending spend approvals) — otherwise
it reports `not_applicable`. When mandatory, a failure yields `NO_GO`;
only genuinely non-applicable checks can degrade to `AT_RISK`.

### 2. Recovery end-to-end — implemented and tested

`tests/test_matchday.py` proves each scenario reaches a final readiness
result, including approval, rejection, idempotency and isolation:

- `test_official_disruption_recovers_to_go`
- `test_venue_disruption_recovers_to_go`
- `test_weather_disruption_postpones_and_revalidates`
- `test_supplier_disruption_recovers_delivery`
- `test_medical_disruption_recovers_to_go`
- plus `test_recovery_rejected_does_nothing`,
  `test_recovery_reassign_official_approved_and_idempotent`,
  `test_rehearsal_isolation`, `test_rehearsal_baseline_and_programme_isolation`

### 3. Browser workflows — implemented

- Outreach/follow-ups: `GET /outreach`, `POST /follow-ups`,
  `POST /follow-ups/{id}/done`; contact edit (`PATCH /contacts/{id}`) and
  opt-out (`POST /contacts/{id}/opt-out`) — **fixed this pass** (see below).
- Sponsorship: proposal, interest, pledge, deliverable, prospect edit.
- Tournament: `PATCH /teams/{id}`, `POST /matches/{id}/update`
  (reschedule/postpone/cancel), fixtures, bracket, verified results.
- Procurement: `POST /orders/{id}/status` covers confirmed/in_transit/
  delivered/partial/delayed/failed/cancelled plus `verify_receipt`,
  `expected_delivery` and `received` fields.
- Agent management: `POST /programmes/{pid}/agents/{name}/control` pauses or
  resumes an agent (operators only; agents cannot unpause themselves).

### 4. Frontend / public portal — implemented; one test race fixed

- Rotate token button already calls `/portal-token/rotate` (verified in
  `frontend/src/lib/api.ts` and `portal/page.tsx`).
- Public groups come from real group-stage fixture membership
  (`portal.py`), not stage labels.
- `_verified_score` requires a human `result_verification` whose recorded
  score still matches the current score.
- Evidence pack labels every record verified/provisional/simulated/missing
  with real checks (human verification, credential expiry, payment/delivery
  evidence, current sign-off); `build_event_report` produces a readable
  Markdown report, downloadable via `?download=report` and the UI's
  "Download report" button.
- Programme/tournament metadata carry explicit "self-declared, not
  independently verified" notes; venue bookings and workforce/medical
  assignments are only `verified` with human-verified underlying evidence.

### 5. Security — implemented and tested

- `management.py::_path_capability` maps `/verify-age`, `/age-check`,
  `/consent-request`, `/record-consent`, `/verify-consent`, `/approve`,
  `/flag` under `/participants` to the **safeguarding** capability.
- `tests/test_security.py::test_every_management_route_requires_a_capability`
  iterates every route in the management router and proves an unauthorised
  user gets 403; `test_management_writes_require_capabilities` covers writes.

## Changes made in this pass

1. **`sportlaunch/api/routers/people.py` — outreach campaigns now real.**
   `GET /programmes/{pid}/outreach` previously returned
   `st.find("outreach_campaign")`, a record kind nothing ever writes, so the
   Community → Outreach "Campaigns" table was permanently empty. Campaigns in
   this system are approval-scoped outbound batches (`approval` records with
   `campaign:*` scope carrying a `campaign` payload). The endpoint now derives
   campaigns from those approvals — exposing subject, decision status
   (pending/approved/rejected/expired), recipients, approved recipients,
   message cap, expiry, sending tool, approval id and live sent count — and
   merges any explicit `outreach_campaign` records for forward compatibility.

2. **`frontend/.../community/page.tsx`** — campaigns table gains a `sent`
   column to match the enriched payload.

3. **`frontend/e2e/journeys.spec.ts` — fixed a real test race (the only E2E
   failure).** The portal test read the displayed `/portal/<token>` link
   immediately after clicking "Rotate token". The link box already shows the
   *previous* token (from cached tournament data) until React re-renders with
   the mutation result, so the test captured the just-invalidated token and
   the public page correctly 404'd. The spec now waits for the
   `portal-token` POST response and asserts the UI displays the issued token
   before extracting it. (The app behaviour — old link dies on rotation — is
   correct and is what the test now verifies deterministically.)

## Not proven by code / remaining external dependencies

- **Real Gmail end-to-end delivery** — requires configured Gmail credentials
  and a live send; the outbox, suppression and reconciliation paths are unit
  tested, but no real message was sent from this environment.
- **Full `docker compose up --build`** — postgres service is running and
  migrated; api and web were verified individually (backend serves, Next
  standalone build passes) but the whole compose stack was not rebuilt.
- **Playwright against the production build** — E2E ran against `next dev`
  (per `playwright.config.ts`); the production standalone server was built
  but not used as the E2E target.
- **Mandatory-flag policy decision** — whether equipment, financial approval
  and run-sheet failures should force `NO_GO` instead of `AT_RISK` is a
  product decision left configurable (see §1).
- **Demo programme journey / rehearsal theatre** — covered by backend
  rehearsal tests and the E2E rehearsal journey; a fully manual guided demo
  was not re-run.

## Bottom line

Every checklist item is either implemented and covered by the passing test
suites, or explicitly documented above as an external/environment dependency.
The two defects found in this pass (empty campaigns feed; racy portal-token
E2E) are fixed, and the full backend (253), frontend build, lint and browser
(10/10) verifications are green.
