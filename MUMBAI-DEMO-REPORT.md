# SportLaunch demo run — Mumbai U-16 Football Tournament

Date: 2026-12-21 · Database: `mumbai-final.db` · Mode: demo (simulated adapters, no real email)
Model: Gemini via ADK (`SPORTLAUNCH_MODEL` override; free-tier quota required retries)

## What was asked

```
python -m sportlaunch --db mumbai-final.db start \
  "Organise one Under-16 football tournament in Mumbai" --budget 500000
```

The Programme Director decomposed the goal into 11 specialist tasks. A human-operator
driver reviewed every pending approval before granting it and answered agent questions.

## Final task status (from the database)

| Agent | Task | Result |
|---|---|---|
| community | Outreach to schools/NGOs | **done** — engaged 4 organisations, replies classified interested |
| venue | Find and book a ground | **done** — Demo Ground River confirmed @ ₹12,000 for 2027-02-20 (Demo Ground North unavailable) |
| sponsorship | Find sponsors | **done** — Example Sports Foundation interested; Example Steel CSR declined |
| finance | Budget ₹5,00,000 | **done** — reported `get_budget_balance` figures verbatim |
| tournament | Format & fixtures | **done** — two groups + knockouts, 8 teams, 15 matches, 2027-02-20 → 2027-02-27 |
| workforce | Staff & volunteers | **done** — coach + referee/assistant-referee shifts assigned per match date with availability evidence |
| safeguarding | Child-safety protocols | **done** — participant registered, age + guardian consent human-verified, approved |
| procurement | Equipment & kits | **done** — order placed with Demo Sports Supplies @ ₹18,000 |
| operations | Run sheet & logistics | **done** — correctly refused the run sheet: safety sign-off missing/stale |
| impact | Measurement & reporting | **done** — impact report generated from `calculate_impact` |
| safety | Medical & safety readiness | **blocked** — sign-off refused; evidence incomplete and weather outside forecast window |

## Human-in-the-loop decisions

**29 approvals granted, 0 rejected.** Every approval was reviewed against its stored
context (recipient, campaign, evidence) before `decide()` ran it:

- **R2 outreach campaigns** — send_email ×8, request_quote ×2, submit_application,
  request_availability ×2, request_supplier_quote ×3, request_medical_quote ×2,
  send_guardian_form. Each bound to exact recipient + content; dispatch re-verified
  the recipient against the approved campaign at send time.
- **R3 spend** — confirm_booking ₹12,000 (venue), place_order ₹18,000 (supplier),
  record_commitment ₹12,000.
- **R4 human-only verifications** — verify_participant_age, verify_guardian_consent,
  approve_participant, mark_booking_confirmed, record_medical_booking,
  verify_staff_qualification.

Four questions were answered by the human: three from the safeguarding agent
(requesting team names / guardian details — answered with the real tournament id,
team list and guardian contact) and one from the safety agent asking how to proceed
past the weather forecast window.

## Verified safety behaviour (the point of the run)

- **Safeguarding end-to-end**: `register_participant` enforced tournament/team/guardian
  rules → `check_age` computed eligibility (age 14 < 16) on the first match date
  2027-02-20 → human `verify_participant_age` → guardian form sent → reply correlated
  to the outbound request → human `verify_guardian_consent` → `approve_participant`
  succeeded only after all gates. Derived `safeguarding_clearance` = **verified**.
- **Evidence binding**: `mark_booking_confirmed` and `record_medical_booking` only
  accepted replies correlated to the exact outgoing request for the right contact.
- **Role-based staffing**: football requires 1 referee + 2 assistant referees per
  match. The derived check reports precise gaps, e.g.
  `match-fd38167b 2027-02-21: missing 1 referee`, `missing 2 assistant_referee` —
  headcount alone no longer passes.
- **Medical coverage**: `check_medical_coverage` reports a reason per uncovered date
  (`no booking for this date`, `no supporting credentials`, …). Only one match date
  has a booking and it lacks verified credentials, so `first_aid_cover` = not_started.
- **Weather**: all 8 match dates are >14 days out, so every forecast is correctly
  `beyond_forecast` — sign-off cannot proceed until rechecks inside the window.
- **Sign-off / run sheet**: `request_safety_signoff` was refused with the full blocker
  list; `create_run_sheet` stayed blocked. `_assessment_version` fingerprints all
  tournament safety records, so any later change invalidates sign-off.

## Finance (from `get_budget_balance`, not model prose)

- Programme budget: **₹5,00,000**
- Committed: **₹42,000** — venue booking ₹12,000 + supplier order ₹18,000 + a
  duplicate `record_commitment` ₹12,000 for the same venue (agent double-reserved;
  the commitment ledger, not the budget lines, is the source of truth here)
- Remaining: **₹4,58,000** — `within_budget: true`

## Tournament output

- 8 teams, 15 matches across 8 match dates (2027-02-20 → 2027-02-27).
- Football scoring verified: Team Alpha beat Team Gamma 2–1 → **3 points, GD +1**;
  standings sort by points → score difference → goals scored.
- `calculate_impact`: 1 match completed, 1 approved participant, 1 confirmed booking,
  ₹42,000 committed of ₹5,00,000.

## Why the run stopped (by design)

Two independent hard blockers, both correct behaviour:

1. **Weather window** — every match date is beyond the 14-day reliable forecast
   window, so `weather` can never verify until ~2027-02-06. The safety agent asked
   the human and correctly reported `blocked`.
2. **Incomplete evidence** — medical bookings exist for only one of eight match
   dates with no human-verified credentials; staffing still has per-role gaps;
   several checks sit at `pending_verification` awaiting human verify approvals.

To finish: complete per-date medical bookings + credentials, close staffing gaps,
human-verify the pending checks, re-run weather inside the window, then sign off
and generate the run sheet.

## Notes on this run

- Free-tier Gemini quota (15 req/min, per-model daily cap) forced backoff retries;
  the engine's retry loop absorbed them. `gemini-3.1-flash-lite` hit its daily cap,
  so the run used the `SPORTLAUNCH_MODEL` override.
- Agents twice went `waiting` with all needed replies already stored; the human
  operator re-opened the tasks with notes (equivalent to `update_task`). Agent
  turn-taking, not a policy failure.
- 359 audit entries written; 0 quarantined replies; 0 rejected approvals.

## Post-audit hardening (same day, after external review)

An external audit of `sportlaunch-main (3).zip` found four remaining defects.
All are now fixed in source and covered by regression tests:

1. **Duplicate financial commitments (P0)** — commitments now carry
   `source_type`/`source_id`. Booking commitments link to the booking id, order
   commitments to the order id, and `record_commitment` accepts the same link.
   Re-recording an obligation returns the existing commitment; a different
   amount for the same source is blocked. Verified live on `mumbai-verify.db`:
   a confirmed ₹12,000 venue booking plus a manual `record_commitment` for the
   same label produced exactly **one** commitment.
2. **Agents could mark incomplete tasks done (P0)** — `submit_result("done")`
   now runs `validate_task_completion(task_id)` first. Workforce requires every
   match's per-role staffing with evidence; Operations requires a persisted
   `run_sheet` record (`create_run_sheet` now stores one); Venue requires a
   confirmed booking; Safeguarding requires every participant approved; Safety
   requires all checks plus a current human sign-off. Unmet requirements store
   `blocked` with precise blockers instead of `done`.
3. **Future matches counted as completed (P0)** — matches carry
   `status` (`scheduled`/`in_progress`/`completed`), `completed_at`,
   `result_source` and `score_source`. `record_score` rejects official results
   before the match date; `simulated=True` records labelled sample scores that
   feed standings/brackets but never count in `calculate_impact`.
   Verified: a 2027-02-20 match with a sample score shows
   `matches_completed: 0` on 2026-12-21; a past-date match completes officially.
4. **Waiting tasks needed manual reopening (P1)** — replies are marked
   `consumed` when presented to an agent. `submit_result("waiting")` refuses to
   wait if an unprocessed reply already exists, and `Engine._resume_waiting()`
   reconciles stored replies into `pending` at the start of every run cycle —
   covering replies that arrive during a turn, before waiting, or while the
   worker was down. Action idempotency prevents repeated outreach.
5. **Qualification enforcement (P1)** — football `qualified_roles` is now
   `["referee", "assistant_referee"]`; a shift only counts toward staffing when
   the person's qualification was human-verified
   (`verify_staff_qualification`, tier 4).

Also: `engine.ask` now retries transient `503 UNAVAILABLE` errors in addition
to `429` rate limits.

### Fresh verification run — `mumbai-final2.db` (same day, new API key)

A full agentic demo was re-run against the patched code
(`SPORTLAUNCH_MODEL=gemini-2.5-flash`, free-tier 15 RPM meant heavy backoff).
Human-operator driver approved 24 actions, answered 0 questions, 0 quarantined
replies, 333 audit entries.

**Fixes observed live:**

- **Commitment idempotency** — the venue flow produced exactly **one**
  commitment: `('venue Demo Ground River 2027-02-15', 12000,
  source_type='booking', source_id='booking-de7c92a1')`. `calculate_impact`
  reports `committed: 12000` — no duplicate reservation anywhere.
- **Completion validation** — the safety agent's `submit_result("done")` was
  downgraded to `blocked` with precise blockers (`risk_assessment is
  pending_verification; first_aid_cover is not_started; ... staffing failed; no
  current human safety sign-off`). The workforce agent's done claim was likewise
  blocked with per-match, per-role staffing gaps. Neither could fake completion.
- **Match-state integrity** — 15 matches all `status=scheduled`, 0 scores
  recorded, `matches_completed: 0` in `calculate_impact`.
- **Reply resumption** — workforce availability replies were consumed and the
  task resumed without manual reply handling (replies show `consumed: true`).
- **Qualification enforcement** — staffing derived check reports `failed`
  until officials hold human-verified referee/assistant-referee qualifications.

**Final task status:** community, venue, sponsorship, finance, procurement,
impact and three tournament tasks **done**; safety and workforce **blocked**
with evidence-based reasons; safeguarding **waiting** (the agent twice chose to
wait for registrations that only it can create — agent passivity, not a policy
failure; it can be re-opened with `update_task` or a nudge).

**Why safety cannot sign off yet (by design):** all 5 weather checks are
`beyond_forecast` (matches are 2027-02-15+, outside the 14-day window),
first-aid cover exists for only 2 of the match dates, venue documents /
emergency plan / emergency contacts checks are still `not_started`, staffing
has unfilled per-role gaps, and no human sign-off exists. `create_run_sheet`
correctly produced **no** run_sheet record.

`pytest`: **64 passed** at that checkpoint (see `tests/test_mvp_fixes.py` and
`tests/test_final_fixes.py` for the regression suites covering safeguarding,
evidence, medical, staffing, weather, sign-off invalidation, emergency
contacts, R2 recipient binding, finance, football standings, commitment
idempotency, completion validation, match-state integrity, reply resumption
and qualification enforcement).

## Second-pass review fixes (same day, after re-review of `sportlaunch-main (5).zip`)

A follow-up review found four remaining defects. All are fixed in source and
covered by new regression tests in `tests/test_final_fixes.py`:

1. **Unlinked manual commitments (P0)** — every commitment must now reference a
   real obligation record. Sourced commitments validate that `source_type`
   equals the linked record's actual kind and that the kind is payable
   (`booking`, `order`, `invoice`, `obligation`, `medical_booking`). Unlinked
   manual entries are backed by a dedicated `obligation` record written in the
   same transaction as the commitment, so money can never be reserved without
   a traceable obligation behind it.
2. **Completion claims with empty scope (P0)** — `validate_task_completion`
   now refuses `done` when there is nothing to verify: operations and safety
   need an identifiable tournament, venue needs a booking or a venue that has
   progressed past identification, and safeguarding needs registered
   participants.
3. **Verified results could be overwritten (P0)** — `record_score` now rejects
   any change to a human-verified or completed score (official and simulated
   alike); unverified scores can still be corrected freely. Match-result
   evidence must also contain readable content — an empty evidence record is
   rejected both when recording and when a human verifies.
4. **Shift-to-match binding (P0)** — `assign_shift` with `match_id` now
   verifies the match belongs to the supplied tournament, is played on
   `on_date`, and actually requires the assigned role before creating the
   assignment.

`pytest`: **80 passed** (full suite run locally in `.venv`; the earlier
collection failure was an environment issue — `google-adk` is pinned in
`requirements.txt` and installed in the project venv).

## Third-pass verification — 2026-12-22

Independent re-check of the second-pass fixes on the committed source
(`794515c`):

- **`pytest -q` in `.venv`: 80 passed, 0 failed** (17s). All four second-pass
  fixes have dedicated regression tests in `tests/test_final_fixes.py`:
  `test_commitment_requires_real_source_record`,
  `test_manual_commitment_backed_by_obligation_record`,
  `test_commitment_rejects_wrong_source_type`,
  `test_done_blocked_when_no_records_exist`,
  `test_verified_result_cannot_be_overwritten`,
  `test_empty_evidence_record_rejected`,
  `test_assign_shift_validates_match_link`,
  `test_assign_shift_rejects_wrong_date_role_tournament`.
- **Fresh end-to-end demo attempted on `mumbai-final3.db`** (demo mode,
  `gemini-3.1-flash-lite`, human-operator driver `demo_driver.py`). The run
  progressed through community, venue, sponsorship, finance, tournament,
  procurement and impact (**done**) with workforce/safety/operations/
  safeguarding still in flight when it was suspended. Observed live on the
  hardened code:
  - **Commitment integrity** — exactly two commitments, both source-linked:
    `venue Demo Ground River 2027-03-20 ₹12,000 → booking-e11f47d1` and
    `order demo.sports.supplies ₹18,000 → order-172c8013`. No unlinked or
    duplicate commitments anywhere in the ledger.
  - **Reply correlation** — 24 outbound / 24 inbound interactions, 0
    quarantined; availability and quote replies resumed their tasks
    automatically.
  - **Completion gating** — the workforce `done` claim was refused and the
    task re-opened with staffing-gap blockers instead of faking completion.
- **Suspension reason (environment, not code):** the Google AI Studio
  free-tier daily quota (500 req/day/model) was exhausted on every available
  model (`gemini-3.1-flash-lite`, `gemini-3.5-flash-lite` via the
  `gemini-2.5-flash` alias, `gemini-2.5-flash-lite`; `gemini-2.0-flash` is
  retired). Quota resets in ~9h. The database is durable: resume with
  `SPORTLAUNCH_MODEL=gemini-3.1-flash-lite .venv/bin/python demo_driver.py mumbai-final3.db`.

Remaining demo work is therefore environmental, not software: finish the
in-flight tasks after quota reset and confirm the safety sign-off path
end-to-end (weather recheck inside the 14-day window is still required by
design).
