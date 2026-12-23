# SportLaunch agent-run fix report — 2026-12-23

## Scope

Follow-up to `AGENT-RUN-REPORT-2026-12-23.md`. The goal was to fix the four prioritised issues from the review and rerun the Mumbai Under-16 football tournament flow end to end.

## Fixes implemented

### P0 — canonical tournament identity

- Added tournament identity helpers in `sportlaunch/tools/domain.py`: `_exact_tournament`, `_canonical_tournament`, `_tname`, `_tid`, `_tfields`, `_ensure_tournament`, `_adopt_legacy_tournaments`.
- Tournament-scoped records now store both the display name and stable `tournament_id`: teams, matches, bookings, medical quotes/bookings, assignments, safety records, venue documents, weather records, emergency plans/contacts, incidents, run sheets, sign-offs and check-ins.
- Records created before the tournament record existed are adopted by the first tournament; later tournaments only adopt records already labelled with that name.
- `policy.py` canonicalises the `tournament` argument for guarded tools, while `create_teams` and `request_availability` keep the raw value so genuinely separate tournaments and per-request evidence binding still work.
- Safety check record ids now key off the tournament id, so replanning/display-name drift cannot split safety state.

### P0 — deterministic workforce staffing matrix

- Added `staffing_matrix(tournament)` to `domain.py` and wired it into the Workforce agent.
- The matrix is generated from the fixture database and reports every match with required roles, assigned contacts and missing coverage.
- Workforce prompt now requires the agent to keep working until the matrix has no gaps or to report the exact blocker, to record/verify staff credentials before assignments count, and to avoid asking one person for multiple roles on the same date.

### P0 — safety verification approvals

- `_set_check(..., "pending_verification")` now raises the tier-4 `verify_safety_check` approval immediately for mandatory checks.
- The owning safety task therefore stays `needs_approval` while human verification is outstanding instead of falling into `waiting`.
- If a previously verified check re-opens, prior approvals are marked `superseded` and a fresh human decision is required.
- `policy.py` approval reuse now ignores superseded approved/rejected approvals.
- Safety prompt now explicitly requires complete evidence for every match date: first-aid bookings plus credentials, venue documents, weather, emergency plan and contacts.

### P1 — authenticated operational events

- Added an operational event path in `engine.py` (`event_type="operational"`) that is not correlated as an email reply.
- `staff_cancellation` events cancel matching assignments by contact/role/date/tournament/match, reopen or create the Workforce task, and write an operational note.
- CLI support added in `__main__.py`: `python -m sportlaunch event --type operational --action staff_cancellation --contact ... --role ... --date ... --tournament ...`.

### Additional orchestration fixes found during reruns

- Simulator replies now store the exact request subject/body, and `engine._correlate` uses them so multiple outstanding requests to the same contact correlate to the correct outbound message.
- Agent turns are bounded by `SPORTLAUNCH_TURN_TIMEOUT` so a stalled provider call cannot freeze the programme forever.
- Provider `retryDelay` values are capped at 90s so a daily-quota response cannot make the engine sleep for an hour.
- Director prompt now gives an explicit dependency order: tournament structure first, venue after tournament, safety after tournament+venue, downstream specialists after tournament.
- Finance prompt now requires budget lines before other spending; community prompt requires `upsert_organisation`; safeguarding prompt requires proactive guardian/participant registration when teams exist.

## Verification

```bash
./.venv/bin/python -m pytest -q
# 138 passed
```

New regression coverage includes canonical tournament identity, safety pending-verification approvals, operational staff cancellation, exact simulated reply correlation, and the existing staffing/safety suites.

## Live rerun status

The demo driver was rerun against fresh SQLite databases with the simulated adapters.

Observed progress after the fixes:

- Tournament structure, teams and fixtures completed with canonical `tournament_id` links.
- Finance created budget lines before spending.
- Venue and medical records were linked to the canonical tournament.
- Community registered organisations and contacts.
- Safeguarding began the participant/guardian consent flow.
- Pending human approvals were raised for the expected tier-2/tier-4 actions.

The run could not be completed because the available Gemini free-tier quota was exhausted:

- `gemini-3.1-flash-lite` and `gemini-3.5-flash-lite`: daily free-tier limit exceeded.
- `gemini-3.8-flash` and other non-lite fallbacks: persistent `503 UNAVAILABLE` high-demand errors and very small free-tier daily limits.

This matches the infrastructure warning in the original review: the orchestration fixes are in place, but a provisioned model/API quota is required for a reliable full run.

## Resumable state

Latest attempted programme:

- DB: `/tmp/sportlaunch-fixed3-1798006750.db`
- Programme id: `programme-201d3d7c`
- Tournament: `U-16 Mumbai Tournament` (`tournament-2c22d103`)
- Teams/matches: 8 teams, 15 matches scheduled `2027-01-10` to `2027-01-17`
- Budget lines: venue, medical, staffing, equipment, contingency
- Organisations: 6
- Participants: 1 (`Child A1`, age-checked eligible, guardian consent still missing)
- Pending approvals at last snapshot: `send_guardian_form`, two `request_quote`
- Task state at last snapshot: tournament/finance done; venue and safeguarding `needs_approval`; workforce/community `TimeoutError` retries; procurement `TimeoutError`; sponsorship `ReadError`; safety/operations/impact still pending.

Resume command once quota is available:

```bash
set -a; . ./.env; set +a
./.venv/bin/python demo_driver.py /tmp/sportlaunch-fixed3-1798006750.db programme-201d3d7c
```

With non-lite fallback models:

```bash
set -a; . ./.env; set +a
export SPORTLAUNCH_MODEL='gemini-3.8-flash,gemini-3.6-flash,gemini-3.7-flash,gemini-3.5-flash'
export SPORTLAUNCH_TURN_TIMEOUT=900
./.venv/bin/python demo_driver.py /tmp/sportlaunch-fixed3-1798006750.db programme-201d3d7c
```

Note: during one resume, the Director hung before finishing planning, so the missing finance/community/sponsorship/impact/operations task rows were added manually to that DB to keep the run moving.

## Second traced run (2026-12-23, evening)

A fresh traced run (`trace_driver.py`, trace in `AGENT-TRACE-2026-12-23.md`,
DB `/tmp/trace-run2.db`, programme `programme-597d509f`) was executed after
additional fixes:

- `create_task`/`assign_task` now normalise specialist display titles to agent
  ids (`tools/core.py::_agent_id`), and the Director prompt lists the exact ids.
  The director's first turn created all 11 specialist tasks with zero rejected
  calls (run 1 had burned its whole turn on `agent must be one of ...` errors).
- The tournament prompt now schedules the event within ~10 days so venue,
  weather and safety evidence stays inside the 14-day freshness window. Run 2
  scheduled 2026-12-28 → 2027-01-04 (run 1 picked 2027-01-10+, which made
  safety sign-off genuinely impossible).
- The workforce prompt now requires recruiting additional officials when the
  staffing matrix has gaps instead of reporting blocked early.
- The Director prompt (and resume prompts) now forbid cancelling a task just to
  close it — run 1's workforce task was cancelled with ~24 staffing gaps still
  open after the agent claimed staffing was "complete and sufficient".
- `RT.max_messages` raised 60 → 150: availability evidence needs one outbound
  request per official/role/date, which exceeded the old cap before coverage
  could complete.

Verified on the live run before the quota wall:

- Canonical `tournament_id` propagates to teams, matches and (pending) bookings.
- Tier-2/tier-3/tier-4 approvals flow and auto-execute correctly.
- The authenticated operational `staff_cancellation` path was exercised against
  run-1 data: the assignment was cancelled, nothing was quarantined as a fake
  email reply, and a replacement workforce task was opened.

The run then hit the Gemini free-tier daily quota (429, ~18h reset) with
workforce/safety/operations still in flight. Resume command once quota returns:

```bash
set -a; . ./.env; set +a
./.venv/bin/python trace_driver.py /tmp/trace-run2.db programme-597d509f
```

## Remaining risks

- Free-tier Gemini quota remains the main blocker for long multi-agent runs.
- Workforce still needs a full clean pass: credentials, availability replies, assignments and `staffing_matrix` gaps must all converge.
- Safety still needs a full clean pass: every match date needs confirmed first-aid coverage plus credentials, venue documents, weather, emergency plan and contacts before sign-off.
- Operations/run-sheet generation has not yet been exercised in the live rerun.
