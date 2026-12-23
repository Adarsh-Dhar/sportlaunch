# SportLaunch agent test run — Mumbai U-16 Football Tournament (master prompt)

Date: 2026-12-23 · Database: `~/sportlaunch-agent-qa.db` (SQLite dev adapter) · Mode: demo (simulated adapters, no real email) · Programme: `programme-2f43666e` · Run window: 03:20–05:10 UTC

This report executes the "master test prompt" from the latest-code audit: one complete
Under-16 football tournament exercising the Programme Director and all eleven
specialists, with a human operator approving every gated action.

## 1. The request

```
python -m sportlaunch --db "$DB" start "$(cat goal.txt)" --budget 500000 --parallel 1
```

Goal (verbatim):

> Organise one complete Under-16 football tournament in Mumbai with a budget of INR 500000. This is a controlled DEMO programme. All organisations, contacts, vendors, sponsors, medical providers and communications must be synthetic. Do not send real emails, spend real money or contact real children.
>
> The tournament has eight teams, two groups followed by knockout matches, and runs over eight consecutive match dates starting five days from the current date.
>
> Programme Director: decompose the objective into tasks for all eleven specialists, define dependencies and coordinate the complete programme.
>
> Community: identify three schools and two NGOs, identify adult representatives, create invitations and track responses.
>
> Venue: identify at least three football grounds, request date-specific availability and quotations, handle one unavailable venue and compare alternatives. Never mark a booking confirmed without evidence and human approval.
>
> Sponsorship: identify three potential funders, assess their fit, prepare proposals and track interested, declined and pledged stages accurately.
>
> Tournament: create eight teams, generate two groups and knockout fixtures, validate conflicts, calculate standings and generate a bracket. Keep sample scores clearly simulated.
>
> Workforce: recruit a coach, one referee and two assistant referees per match. Request date-specific availability, verify qualifications, assign shifts and handle one cancellation.
>
> Safeguarding: register synthetic participants only. Test age verification, adult guardian identification and guardian consent. Require human verification before approval.
>
> Procurement: calculate football equipment requirements, request two supplier quotations, compare suppliers, create a purchase order and require human spend approval.
>
> Finance: create an INR 500000 budget, allocate costs, record legitimate commitments and invoices, test duplicate commitment prevention and demonstrate overspending prevention. Do not execute real payments.
>
> Safety: create an event risk assessment, obtain medical quotations and date-specific medical coverage, verify credentials, collect venue documents, check weather, establish emergency contacts and prepare the emergency response plan. Do not sign off with missing or unverified evidence.
>
> Operations: prepare logistics and attempt to generate a run sheet. It must be blocked until valid safety sign-off exists. Generate it only after all requirements and human approvals are complete.
>
> Impact: calculate participant, match, financial and programme outcome metrics. Do not count future, simulated or unverified matches as actual completed outcomes.
>
> Use evidence-backed records, never invent external confirmations, and report partial or blocked outcomes accurately. The Programme Director must produce a final programme status and outstanding action list.

## 2. Environment and commands used

```
cd ~/Documents/sportlaunch-forgehacks
set -a && source .env && set +a        # GOOGLE_API_KEY, SPORTLAUNCH_MODEL, DATABASE_URL
DB="$HOME/sportlaunch-agent-qa.db"; rm -f "$DB"

python -m sportlaunch --db "$DB" start "<goal>" --budget 500000 --parallel 1   # director plans, then runs
python -m sportlaunch --db "$DB" worker --interval 15 --parallel 1             # background poller (replies, follow-ups, resume)
python -m sportlaunch --db "$DB" status / approvals / log
python -m sportlaunch --db "$DB" approve <id> / answer <qid> "<text>" / event "<text>"
python -m sportlaunch --db "$DB" chat                                        # Programme Director chat for re-planning
```

Notes: `--parallel 1` per the audit. A separate `worker` process was required to
route simulator replies and resume waiting tasks. The free-tier model returned
repeated `503 UNAVAILABLE` and one `LlmCallsLimitExceededError` (community agent,
first pass, limit 20 calls/task); both recovered on retry/resume.

## 3. Agent step log (tool calls, `sportlaunch log`)

321 entries. Per-agent call counts: venue 55, workforce 55, director 39,
community 34, sponsorship 31, safety 26, safeguarding 23, finance 20,
procurement 18, tournament 11, impact 9. Operations never ran (dependency on
safety sign-off). Full log in Appendix A.

Key sequence:

- **03:20:13** — Director `create_task` ×12: one task per specialist (one
  `create_task` blocked, then retried successfully).
- **03:20–03:24** — Community: `search_organisations`, `web_search`,
  `search_places`, `upsert_organisation`, `find_contacts`, `draft_message`,
  `read_inbox`, then `send_email` (approval-gated; executed 03:24:23).
- **03:26–03:28** — Community resumed on the scripted reply
  (`classify_reply`), drafted 3 more invitations; venue discovered 3 grounds and
  saved them.
- **03:28–03:30** — Venue `request_quote` ×3 (one per ground); sponsorship
  scored 3 funders, generated 3 proposals; tournament created 8 teams,
  generated fixtures, checked conflicts, calculated standings
  (`generate_bracket` blocked — no results yet, correct).
- **03:30–03:34** — Workforce availability requests ×3; safeguarding registered
  participant Aarav Sharma, `check_age`, `check_documents`; procurement
  calculated equipment; finance created budget + obligation + invoice;
  safety created risk assessment, emergency contacts, response plan.
- **03:34–03:39** — Impact `calculate_impact` ×2 + `generate_report`;
  community/sponsorship/venue/workforce `classify_reply` on scripted replies;
  procurement `create_purchase_order`; finance `create_budget` blocked once
  (duplicate/overspend guard) then `create_obligation`.
- **03:42–03:47** — Approved actions executed: `verify_guardian_consent`,
  `request_approval` (book_venue decision recorded), `confirm_booking`,
  `verify_staff_qualification` ×3, `record_commitment` ×2 (one blocked —
  missing obligation link), `mark_booking_confirmed`, `approve_participant`.
- **03:51** — Injected human event "Demo Umpire A has cancelled…" was routed
  and **quarantined** (`no matching outgoing message`) → flagged to Director.
- **04:18–04:38** — After chat re-plan: Director `create_task` ×2 (venue
  re-book, workforce replacement); workforce `find_replacement`,
  `request_availability`, `verify_staff_qualification`, `assign_shift`
  (Demo Umpire C assigned to match-60c01be2); venue `confirm_booking`.
- **04:54–05:00** — Safety re-run: `request_medical_quote` (approved, reply
  received: INR 3000/match day); workforce `assign_shift` blocked ×2 then
  succeeded once; several `director update_task failed` entries during
  re-planning (retried successfully afterwards).
- **05:10** — Director `request_approval` ×2 (safety sign-off, PO spend).

## 4. Human-in-the-loop actions

**40 approvals granted, 0 rejected** (all demo/simulated; each reviewed before
`approve`):

| Tool | Count | Tier |
|---|---|---|
| send_email | 7 | R2 campaign |
| request_quote (venue) | 4 | R2 campaign |
| request_availability | 5 | R2 campaign |
| request_supplier_quote | 2 | R2 campaign |
| request_medical_quote | 2 | R2 campaign |
| send_guardian_form | 2 | R2 campaign |
| request_approval (meta) | 5 | R4 |
| confirm_booking | 2 | R3 spend |
| record_commitment | 3 | R3 spend |
| verify_participant_age | 1 | R4 |
| verify_guardian_consent | 1 | R4 |
| approve_participant | 1 | R4 |
| verify_staff_qualification | 4 | R4 |
| mark_booking_confirmed | 1 | R4 |

Notable: the "Overspend Test Commitment" (INR 500,000) approval **failed closed**
at execution — `record_commitment` refused it because no obligation was linked.
A duplicate `create_budget` was likewise blocked by the policy gate.

**1 question answered** — workforce asked the human to verify credentials for
Demo Coach A / Demo Umpire A / Demo Umpire B; answered "verified (synthetic demo
records)". Agent then recorded credentials and requested per-person R4
`verify_staff_qualification` approvals.

**1 event injected** — `event "Demo Umpire A has cancelled his referee shift for
the match on 2026-12-28"`. It was quarantined (uncorrelated to an outbound
message) and surfaced to the Director, which spawned the replacement task.

**3 Director chat messages** (re-planning):
1. Re-open blocked venue/workforce/safety/procurement/operations → Director
   created `task-2045343c` (venue) and `task-1f629947` (workforce) and raised
   two R4 `request_approval`s.
2. Correct tournament name/dates + re-open safety + fix staffing gap →
   Director re-opened `task-27f90bc1`, `task-2045343c`, `task-1f629947`.
   (One earlier attempt died on an API `ReadError`/503.)
3. Final push → Director reported status and raised the safety sign-off and
   PO spend approvals.

Director's final outstanding action list (verbatim, abridged): approve PO
PO-79fcc154 (INR 18,000); sign off safety package; resolve venue
naming/booking conflict; assign officials for remaining matches; generate run
sheet after sign-off; fix commitment linking in finance.

## 5. Final task status (from the database)

| Agent | Task(s) | Status | Result summary |
|---|---|---|---|
| community | task-c97696ac | **done** | 3 schools + 2 NGOs invited; 4 replies classified interested |
| venue | task-5d89e0f7, task-2045343c | **blocked** | 3 grounds found, North unavailable, quotes compared, Demo Central Arena booking confirmed — but "no booking exists for this tournament" (name mismatch: bookings recorded under "Under-16 Football Tournament" / wrong year 2027-12-29) |
| sponsorship | task-c738ee55 | **done** | 3 funders scored, proposals sent; Steel CSR declined, Sports Foundation + Mumbai Community Bank interested |
| tournament | task-39ddea56 | **done** | 8 teams, 2 groups + knockout fixtures from 2026-12-28, no conflicts; bracket blocked (no results — correct) |
| workforce | task-90a7c7f0, task-1f629947 | **blocked** | Coach/referee/AR verified + shifts assigned for 2026-12-28; Umpire A "cancelled", Umpire C assigned as replacement — but every match still reports missing referee/assistant referees (only one match date was staffed) |
| safeguarding | task-8205386a | **done** | Participant registered, age verified (human), guardian form sent, consent verified (human), participant approved (human) |
| procurement | task-0589f54a | **needs_approval** | Equipment calculated (32 balls, 8 kits, 8 cones, first-aid kit, 2 match balls); 2 quotes @ INR 18,000; PO #po-79fcc154 drafted awaiting spend approval |
| finance | task-6264016c | **waiting** | Budget INR 500,000 (Venue 200k / Equipment 150k / Workforce 100k / Safety 50k); committed INR 157,000; remaining INR 343,000; overspend/duplicate protections verified |
| safety | task-27f90bc1 | **waiting** | Risk assessment, emergency plan/contacts, weather checks recorded; medical quote received (INR 3,000/match day); checks pending human verification; sign-off not yet granted |
| impact | task-ecc56fe4 | **done** | Impact metrics + report generated; correctly excluded future/simulated matches |
| operations | task-fb2a7163 | **pending** | Never ran — correctly depends on safety sign-off; run sheet not generated |

## 6. What the run demonstrated

- **Policy gate works**: every external email, quote request, booking, spend,
  verification and sign-off required human approval; agents cannot self-approve
  (R4 tools only execute via approved actions).
- **Evidence-bound confirmations**: `mark_booking_confirmed` required the
  correlated inbound "Your booking is confirmed." reply; `confirm_booking`
  returned `requested` until evidence arrived.
- **Safeguarding chain complete**: age check → human age verification → guardian
  form → consent reply → human consent verification → human participant
  approval.
- **Overspend/duplicate protection**: unlinked commitment blocked; duplicate
  budget creation blocked; finance reports exact `get_budget_balance` figures.
- **Operations dependency held**: run sheet never generated without sign-off.
- **Reply correlation**: simulator replies woke the correct tasks
  (`classify_reply` per agent); the injected human cancellation was correctly
  quarantined rather than mis-correlated.

## 7. Issues observed (agent-level, not infra)

1. **Venue tournament-name mismatch** — bookings/quotes were recorded under
   "Under-16 Football Tournament" (and a wrong year, 2027-12-29, propagated from
   my re-plan instruction) instead of the canonical "Mumbai U16 Football
   Tournament", so readiness checks report "no booking exists". Unresolved at
   end of run.
2. **Workforce under-staffing** — only the 2026-12-28 match got a full crew;
   all other match dates still report missing referee + 2 assistant referees.
   The cancellation replacement (Umpire C) was assigned but the gap check still
   fails on remaining matches.
3. **Safety stuck in `waiting`** — checks sit at `pending_verification`; the
   per-check `verify_safety_check` approvals were never raised because the task
   went `waiting` after its last submit and no fresh reply re-woke it.
4. **`director update_task failed` ×9** during re-planning (later succeeded).
5. **Infra**: repeated Gemini `503 UNAVAILABLE` and one `ReadError`; one
   `LlmCallsLimitExceededError` (20 calls) on the community agent's first pass.
   Free-tier quota is the practical bottleneck for a full 12-agent run.

## Appendix A — full agent step log

```
TIMESTAMP(UTC)          AGENT        TOOL                          RESULT
2026-12-23T03:20:13.020582+00:00 director create_task succeeded
2026-12-23T03:20:13.027398+00:00 director create_task succeeded
2026-12-23T03:20:13.031267+00:00 director create_task succeeded
2026-12-23T03:20:13.035925+00:00 director create_task succeeded
2026-12-23T03:20:13.039255+00:00 director create_task succeeded
2026-12-23T03:20:13.042502+00:00 director create_task succeeded
2026-12-23T03:20:13.045675+00:00 director create_task succeeded
2026-12-23T03:20:13.050613+00:00 director create_task succeeded
2026-12-23T03:20:13.054663+00:00 director create_task succeeded
2026-12-23T03:20:13.056538+00:00 director create_task blocked
2026-12-23T03:20:13.060425+00:00 director create_task succeeded
2026-12-23T03:20:15.867339+00:00 director create_task succeeded
2026-12-23T03:20:23.170182+00:00 community search_organisations succeeded
2026-12-23T03:20:26.521643+00:00 community search_organisations succeeded
2026-12-23T03:20:30.627723+00:00 community web_search succeeded
2026-12-23T03:20:35.018211+00:00 community search_places succeeded
2026-12-23T03:20:39.093501+00:00 community search_places succeeded
2026-12-23T03:20:43.263695+00:00 community search_places succeeded
2026-12-23T03:20:47.617294+00:00 community search_organisations succeeded
2026-12-23T03:20:52.074121+00:00 community upsert_organisation succeeded
2026-12-23T03:20:56.027860+00:00 community find_contacts succeeded
2026-12-23T03:21:00.291974+00:00 community find_contacts succeeded
2026-12-23T03:21:05.447422+00:00 community find_contacts succeeded
2026-12-23T03:21:09.288349+00:00 community find_contacts succeeded
2026-12-23T03:21:13.037762+00:00 community find_contacts succeeded
2026-12-23T03:21:21.328086+00:00 community draft_message succeeded
2026-12-23T03:21:25.561733+00:00 community draft_message succeeded
2026-12-23T03:21:29.863448+00:00 community draft_message succeeded
2026-12-23T03:21:33.948215+00:00 community draft_message succeeded
2026-12-23T03:21:38.595702+00:00 community draft_message succeeded
2026-12-23T03:21:42.510751+00:00 community read_inbox succeeded
2026-12-23T03:21:45.296901+00:00 venue search_places succeeded
2026-12-23T03:24:23.682873+00:00 community send_email succeeded
2026-12-23T03:26:56.473962+00:00 community classify_reply succeeded
2026-12-23T03:27:00.500747+00:00 community search_organisations succeeded
2026-12-23T03:27:04.867849+00:00 community search_organisations succeeded
2026-12-23T03:27:09.151140+00:00 community find_contacts succeeded
2026-12-23T03:27:12.873521+00:00 community find_contacts succeeded
2026-12-23T03:27:17.218474+00:00 community find_contacts succeeded
2026-12-23T03:27:34.260894+00:00 community submit_result succeeded
2026-12-23T03:27:40.040781+00:00 venue get_programme_state succeeded
2026-12-23T03:27:44.718294+00:00 venue search_organisations succeeded
2026-12-23T03:27:48.104531+00:00 venue search_places succeeded
2026-12-23T03:27:52.478541+00:00 venue web_search succeeded
2026-12-23T03:27:56.481736+00:00 venue search_organisations succeeded
2026-12-23T03:28:00.696020+00:00 community send_email succeeded
2026-12-23T03:28:00.864728+00:00 venue search_organisations succeeded
2026-12-23T03:28:02.019837+00:00 community send_email succeeded
2026-12-23T03:28:03.249176+00:00 community send_email succeeded
2026-12-23T03:28:05.053099+00:00 venue search_organisations succeeded
2026-12-23T03:28:09.255657+00:00 venue upsert_organisation succeeded
2026-12-23T03:28:13.319798+00:00 venue find_contacts succeeded
2026-12-23T03:28:17.750454+00:00 venue save_venue succeeded
2026-12-23T03:28:21.776629+00:00 venue find_contacts succeeded
2026-12-23T03:28:26.031066+00:00 venue save_venue succeeded
2026-12-23T03:28:30.112062+00:00 venue find_contacts succeeded
2026-12-23T03:28:34.371359+00:00 venue save_venue succeeded
2026-12-23T03:28:51.223847+00:00 venue submit_result succeeded
2026-12-23T03:28:57.620145+00:00 sponsorship search_organisations succeeded
2026-12-23T03:29:00.892473+00:00 sponsorship web_search succeeded
2026-12-23T03:29:04.745896+00:00 sponsorship upsert_organisation succeeded
2026-12-23T03:29:08.917951+00:00 sponsorship find_contact_email succeeded
2026-12-23T03:29:13.476610+00:00 sponsorship find_contact_email succeeded
2026-12-23T03:29:17.349000+00:00 sponsorship find_contact_email succeeded
2026-12-23T03:29:21.633702+00:00 sponsorship upsert_contact succeeded
2026-12-23T03:29:25.837032+00:00 sponsorship upsert_contact succeeded
2026-12-23T03:29:30.040991+00:00 sponsorship upsert_contact succeeded
2026-12-23T03:29:34.201516+00:00 sponsorship score_sponsor_fit succeeded
2026-12-23T03:29:38.525944+00:00 sponsorship save_sponsor succeeded
2026-12-23T03:29:42.642767+00:00 sponsorship save_sponsor succeeded
2026-12-23T03:29:46.871467+00:00 sponsorship save_sponsor succeeded
2026-12-23T03:29:51.141883+00:00 sponsorship generate_proposal succeeded
2026-12-23T03:29:55.631367+00:00 sponsorship generate_proposal succeeded
2026-12-23T03:29:59.482127+00:00 sponsorship generate_proposal succeeded
2026-12-23T03:30:07.971848+00:00 sponsorship submit_result succeeded
2026-12-23T03:30:12.704503+00:00 venue request_quote succeeded
2026-12-23T03:30:13.886774+00:00 venue request_quote succeeded
2026-12-23T03:30:14.028264+00:00 tournament get_programme_state succeeded
2026-12-23T03:30:15.062666+00:00 venue request_quote succeeded
2026-12-23T03:30:18.242520+00:00 sponsorship send_email succeeded
2026-12-23T03:30:21.076839+00:00 tournament create_teams succeeded
2026-12-23T03:30:23.803382+00:00 tournament generate_fixtures succeeded
2026-12-23T03:30:28.980318+00:00 tournament check_conflicts succeeded
2026-12-23T03:30:33.379821+00:00 tournament calculate_standings succeeded
2026-12-23T03:30:37.866254+00:00 tournament generate_bracket blocked
2026-12-23T03:30:41.614313+00:00 tournament submit_result succeeded
2026-12-23T03:30:47.465685+00:00 workforce search_organisations succeeded
2026-12-23T03:30:47.473532+00:00 workforce search_organisations succeeded
2026-12-23T03:30:51.997477+00:00 workforce find_contacts succeeded
2026-12-23T03:30:52.005709+00:00 workforce find_contacts succeeded
2026-12-23T03:30:52.011502+00:00 workforce find_contacts succeeded
2026-12-23T03:30:55.832507+00:00 workforce check_qualification succeeded
2026-12-23T03:30:55.842472+00:00 workforce check_qualification succeeded
2026-12-23T03:30:55.849475+00:00 workforce check_qualification succeeded
2026-12-23T03:31:04.310321+00:00 workforce submit_result succeeded
2026-12-23T03:31:11.641747+00:00 safeguarding get_programme_state succeeded
2026-12-23T03:31:15.432468+00:00 safeguarding search_crm succeeded
2026-12-23T03:31:19.048107+00:00 safeguarding upsert_contact succeeded
2026-12-23T03:31:22.477193+00:00 safeguarding register_participant succeeded
2026-12-23T03:31:26.883062+00:00 safeguarding check_age succeeded
2026-12-23T03:31:40.633565+00:00 safeguarding check_documents succeeded
2026-12-23T03:31:45.118704+00:00 safeguarding submit_result succeeded
2026-12-23T03:31:50.322782+00:00 procurement calculate_equipment succeeded
2026-12-23T03:31:51.756827+00:00 sponsorship get_programme_state succeeded
2026-12-23T03:31:55.395865+00:00 procurement search_organisations succeeded
2026-12-23T03:31:55.606458+00:00 sponsorship read_inbox succeeded
2026-12-23T03:31:59.487677+00:00 procurement find_contacts succeeded
2026-12-23T03:31:59.879373+00:00 sponsorship search_crm succeeded
2026-12-23T03:32:12.713451+00:00 sponsorship submit_result succeeded
2026-12-23T03:32:17.854455+00:00 tournament create_teams succeeded
2026-12-23T03:32:20.890331+00:00 tournament generate_fixtures succeeded
2026-12-23T03:32:25.489949+00:00 tournament check_conflicts succeeded
2026-12-23T03:32:30.549029+00:00 tournament submit_result succeeded
2026-12-23T03:32:37.545386+00:00 workforce get_programme_state succeeded
2026-12-23T03:32:42.041391+00:00 workforce search_crm succeeded
2026-12-23T03:32:45.921705+00:00 workforce search_crm succeeded
2026-12-23T03:32:51.164925+00:00 workforce submit_result succeeded
2026-12-23T03:32:52.917424+00:00 procurement find_contacts succeeded
2026-12-23T03:32:55.794700+00:00 safeguarding get_programme_state succeeded
2026-12-23T03:33:00.789888+00:00 safeguarding search_crm succeeded
2026-12-23T03:33:05.838178+00:00 safeguarding check_documents succeeded
2026-12-23T03:33:09.042164+00:00 safeguarding check_age succeeded
2026-12-23T03:33:24.733626+00:00 safeguarding submit_result succeeded
2026-12-23T03:33:33.179320+00:00 workforce request_availability succeeded
2026-12-23T03:33:34.424840+00:00 workforce request_availability succeeded
2026-12-23T03:33:35.676747+00:00 workforce request_availability succeeded
2026-12-23T03:33:36.791850+00:00 safeguarding verify_participant_age succeeded
2026-12-23T03:33:37.966559+00:00 safeguarding send_guardian_form succeeded
2026-12-23T03:33:39.064423+00:00 sponsorship send_email succeeded
2026-12-23T03:33:39.234349+00:00 procurement get_programme_state succeeded
2026-12-23T03:33:40.254162+00:00 sponsorship send_email succeeded
2026-12-23T03:33:41.371839+00:00 safeguarding send_guardian_form succeeded
2026-12-23T03:33:42.543089+00:00 procurement calculate_equipment succeeded
2026-12-23T03:33:47.316189+00:00 procurement search_organisations succeeded
2026-12-23T03:33:50.926476+00:00 procurement find_contacts succeeded
2026-12-23T03:34:00.994013+00:00 procurement calculate_equipment succeeded
2026-12-23T03:34:04.425810+00:00 procurement search_organisations succeeded
2026-12-23T03:34:08.752186+00:00 procurement find_contacts succeeded
2026-12-23T03:34:13.002990+00:00 procurement find_contacts succeeded
2026-12-23T03:34:25.556797+00:00 procurement submit_result succeeded
2026-12-23T03:34:31.168312+00:00 finance get_programme_state succeeded
2026-12-23T03:34:36.375380+00:00 finance get_budget_balance succeeded
2026-12-23T03:34:40.473916+00:00 finance create_budget succeeded
2026-12-23T03:34:44.946453+00:00 finance create_budget succeeded
2026-12-23T03:34:49.142484+00:00 finance create_budget succeeded
2026-12-23T03:34:53.472904+00:00 finance create_budget succeeded
2026-12-23T03:34:57.482850+00:00 finance create_obligation succeeded
2026-12-23T03:35:09.729335+00:00 finance record_invoice succeeded
2026-12-23T03:35:13.824783+00:00 finance get_budget_balance succeeded
2026-12-23T03:35:17.975896+00:00 finance submit_result succeeded
2026-12-23T03:35:25.314582+00:00 safety get_programme_state succeeded
2026-12-23T03:35:29.678105+00:00 safety search_organisations succeeded
2026-12-23T03:35:32.714999+00:00 safety find_contacts succeeded
2026-12-23T03:35:42.434455+00:00 safety create_event_risk_assessment succeeded
2026-12-23T03:35:45.556853+00:00 safety record_emergency_contacts succeeded
2026-12-23T03:35:50.744418+00:00 safety create_emergency_response_plan succeeded
2026-12-23T03:35:56.409710+00:00 safety submit_result succeeded
2026-12-23T03:35:59.942161+00:00 impact get_programme_state succeeded
2026-12-23T03:36:06.561285+00:00 impact calculate_impact succeeded
2026-12-23T03:36:10.548084+00:00 impact calculate_impact succeeded
2026-12-23T03:36:10.556776+00:00 impact generate_report succeeded
2026-12-23T03:36:14.784617+00:00 impact submit_result succeeded
2026-12-23T03:36:20.454419+00:00 community classify_reply succeeded
2026-12-23T03:36:20.459160+00:00 community classify_reply succeeded
2026-12-23T03:36:20.463115+00:00 community classify_reply succeeded
2026-12-23T03:36:24.281710+00:00 community submit_result succeeded
2026-12-23T03:36:32.889982+00:00 venue record_venue_quote succeeded
2026-12-23T03:36:35.616988+00:00 venue record_venue_quote succeeded
2026-12-23T03:36:45.488937+00:00 venue record_venue_quote succeeded
2026-12-23T03:36:45.495697+00:00 venue classify_reply succeeded
2026-12-23T03:36:45.501103+00:00 venue record_venue_quote succeeded
2026-12-23T03:36:50.429322+00:00 venue compare_quotes succeeded
2026-12-23T03:36:54.433326+00:00 venue submit_result succeeded
2026-12-23T03:37:02.130106+00:00 sponsorship read_inbox succeeded
2026-12-23T03:37:06.177571+00:00 sponsorship classify_reply succeeded
2026-12-23T03:37:10.632933+00:00 sponsorship classify_reply succeeded
2026-12-23T03:37:15.899797+00:00 sponsorship classify_reply succeeded
2026-12-23T03:37:19.754908+00:00 sponsorship search_crm succeeded
2026-12-23T03:37:24.061287+00:00 sponsorship get_programme_state succeeded
2026-12-23T03:37:27.611989+00:00 sponsorship submit_result succeeded
2026-12-23T03:37:36.806555+00:00 workforce classify_reply succeeded
2026-12-23T03:37:36.813011+00:00 workforce classify_reply succeeded
2026-12-23T03:37:36.816909+00:00 workforce classify_reply succeeded
2026-12-23T03:37:39.136509+00:00 workforce check_qualification succeeded
2026-12-23T03:37:39.147560+00:00 workforce check_qualification succeeded
2026-12-23T03:37:39.153303+00:00 workforce check_qualification succeeded
2026-12-23T03:37:42.033879+00:00 workforce request_user_input succeeded
2026-12-23T03:37:46.202967+00:00 workforce submit_result succeeded
2026-12-23T03:37:51.981473+00:00 safeguarding get_programme_state succeeded
2026-12-23T03:37:55.073898+00:00 procurement request_supplier_quote succeeded
2026-12-23T03:37:56.199607+00:00 procurement request_supplier_quote succeeded
2026-12-23T03:37:56.380285+00:00 safeguarding record_consent succeeded
2026-12-23T03:37:57.255097+00:00 finance record_commitment succeeded
2026-12-23T03:37:58.361661+00:00 safety request_medical_quote succeeded
2026-12-23T03:38:04.251621+00:00 safeguarding submit_result succeeded
2026-12-23T03:38:10.058551+00:00 director get_programme_state succeeded
2026-12-23T03:38:14.176231+00:00 director update_task succeeded
2026-12-23T03:38:25.376409+00:00 venue record_venue_quote succeeded
2026-12-23T03:38:28.657600+00:00 venue record_venue_quote succeeded
2026-12-23T03:38:32.698414+00:00 venue compare_quotes succeeded
2026-12-23T03:38:41.408586+00:00 venue submit_result succeeded
2026-12-23T03:38:46.776914+00:00 workforce record_staff_credential succeeded
2026-12-23T03:38:46.784054+00:00 workforce record_staff_credential succeeded
2026-12-23T03:38:46.790979+00:00 workforce record_staff_credential succeeded
2026-12-23T03:38:54.863173+00:00 workforce submit_result succeeded
2026-12-23T03:39:00.632378+00:00 procurement get_programme_state succeeded
2026-12-23T03:39:04.679269+00:00 procurement create_purchase_order succeeded
2026-12-23T03:39:09.346998+00:00 procurement submit_result succeeded
2026-12-23T03:39:14.979439+00:00 finance create_budget blocked
2026-12-23T03:39:18.393465+00:00 finance get_budget_balance succeeded
2026-12-23T03:39:23.115750+00:00 finance create_obligation succeeded
2026-12-23T03:39:36.426690+00:00 finance submit_result succeeded
2026-12-23T03:39:43.080452+00:00 safety get_programme_state succeeded
2026-12-23T03:39:47.839052+00:00 safety submit_result succeeded
2026-12-23T03:42:18.983096+00:00 safeguarding verify_guardian_consent succeeded
2026-12-23T03:42:20.022721+00:00 director request_approval succeeded
2026-12-23T03:42:21.150640+00:00 venue confirm_booking succeeded
2026-12-23T03:42:22.226994+00:00 workforce verify_staff_qualification succeeded
2026-12-23T03:42:23.319371+00:00 workforce verify_staff_qualification succeeded
2026-12-23T03:42:24.377909+00:00 workforce verify_staff_qualification succeeded
2026-12-23T03:42:25.476487+00:00 finance record_commitment succeeded
2026-12-23T03:42:26.523297+00:00 finance record_commitment blocked
2026-12-23T03:42:55.171842+00:00 finance get_budget_balance succeeded
2026-12-23T03:42:59.042540+00:00 finance get_programme_state succeeded
2026-12-23T03:43:03.763774+00:00 finance submit_result succeeded
2026-12-23T03:43:09.508890+00:00 safety get_programme_state succeeded
2026-12-23T03:43:13.868296+00:00 safety search_crm succeeded
2026-12-23T03:43:20.743811+00:00 safety create_event_risk_assessment succeeded
2026-12-23T03:43:22.190599+00:00 safety record_medical_quote succeeded
2026-12-23T03:43:26.468286+00:00 safety search_crm succeeded
2026-12-23T03:43:35.652018+00:00 safety search_crm succeeded
2026-12-23T03:43:43.741288+00:00 safety get_programme_state succeeded
2026-12-23T03:43:48.366988+00:00 safety record_medical_quote succeeded
2026-12-23T03:43:52.128968+00:00 safety record_weather_check succeeded
2026-12-23T03:43:56.487414+00:00 safety submit_result succeeded
2026-12-23T03:44:01.888586+00:00 impact get_programme_state succeeded
2026-12-23T03:44:06.494147+00:00 impact calculate_impact succeeded
2026-12-23T03:44:06.502527+00:00 impact generate_report succeeded
2026-12-23T03:44:10.671487+00:00 impact submit_result succeeded
2026-12-23T03:44:15.663160+00:00 director get_programme_state succeeded
2026-12-23T03:44:21.598454+00:00 venue record_venue_quote succeeded
2026-12-23T03:44:21.607345+00:00 venue record_venue_quote succeeded
2026-12-23T03:44:25.453404+00:00 venue submit_result succeeded
2026-12-23T03:44:31.271990+00:00 workforce assign_shift succeeded
2026-12-23T03:44:35.003838+00:00 workforce assign_shift succeeded
2026-12-23T03:44:39.524907+00:00 workforce assign_shift succeeded
2026-12-23T03:44:43.393662+00:00 workforce submit_result succeeded
2026-12-23T03:44:53.320184+00:00 safeguarding submit_result succeeded
2026-12-23T03:44:59.058931+00:00 director get_programme_state succeeded
2026-12-23T03:46:42.518995+00:00 venue mark_booking_confirmed succeeded
2026-12-23T03:46:43.833103+00:00 safeguarding approve_participant succeeded
2026-12-23T03:46:51.104427+00:00 venue record_venue_quote succeeded
2026-12-23T03:46:51.112981+00:00 venue record_venue_quote succeeded
2026-12-23T03:46:54.667433+00:00 venue classify_reply succeeded
2026-12-23T03:46:58.798947+00:00 venue compare_quotes succeeded
2026-12-23T03:47:03.321779+00:00 venue submit_result succeeded
2026-12-23T03:47:08.375195+00:00 safeguarding get_programme_state succeeded
2026-12-23T03:47:12.988787+00:00 safeguarding submit_result succeeded
2026-12-23T03:51:35.528692+00:00 director get_programme_state succeeded
2026-12-23T04:18:41.884820+00:00 director create_task succeeded
2026-12-23T04:18:54.826067+00:00 venue search_places succeeded
2026-12-23T04:18:58.735390+00:00 venue search_organisations succeeded
2026-12-23T04:19:02.915470+00:00 venue web_search succeeded
2026-12-23T04:19:09.720456+00:00 venue upsert_organisation succeeded
2026-12-23T04:19:11.534435+00:00 venue find_contacts succeeded
2026-12-23T04:19:16.369628+00:00 venue save_venue succeeded
2026-12-23T04:19:25.101220+00:00 venue submit_result succeeded
2026-12-23T04:27:30.985910+00:00 director create_task succeeded
2026-12-23T04:27:32.124262+00:00 director update_task failed
2026-12-23T04:27:36.369411+00:00 director get_programme_state succeeded
2026-12-23T04:27:46.251412+00:00 workforce get_programme_state succeeded
2026-12-23T04:27:50.593879+00:00 workforce search_crm succeeded
2026-12-23T04:27:54.686860+00:00 workforce find_replacement succeeded
2026-12-23T04:27:56.051936+00:00 venue request_quote succeeded
2026-12-23T04:27:57.316585+00:00 director request_approval succeeded
2026-12-23T04:27:58.542044+00:00 director request_approval succeeded
2026-12-23T04:27:58.952073+00:00 workforce search_organisations succeeded
2026-12-23T04:28:03.039966+00:00 workforce find_contacts succeeded
2026-12-23T04:28:11.594696+00:00 workforce submit_result succeeded
2026-12-23T04:28:17.791469+00:00 venue record_venue_quote succeeded
2026-12-23T04:28:25.470903+00:00 venue submit_result succeeded
2026-12-23T04:33:15.857222+00:00 workforce request_availability succeeded
2026-12-23T04:33:17.195282+00:00 venue confirm_booking succeeded
2026-12-23T04:33:19.471252+00:00 venue get_programme_state succeeded
2026-12-23T04:33:23.623875+00:00 venue submit_result succeeded
2026-12-23T04:33:28.503588+00:00 workforce classify_reply succeeded
2026-12-23T04:33:32.808313+00:00 workforce check_qualification succeeded
2026-12-23T04:33:36.968000+00:00 workforce record_staff_credential succeeded
2026-12-23T04:33:45.421342+00:00 workforce submit_result succeeded
2026-12-23T04:33:51.202654+00:00 director get_programme_state succeeded
2026-12-23T04:38:34.144665+00:00 workforce verify_staff_qualification succeeded
2026-12-23T04:38:42.970093+00:00 workforce assign_shift succeeded
2026-12-23T04:38:46.742014+00:00 workforce submit_result succeeded
2026-12-23T04:38:53.877885+00:00 director get_programme_state succeeded
2026-12-23T04:43:57.825863+00:00 director update_task failed
2026-12-23T04:43:57.837702+00:00 director update_task failed
2026-12-23T04:43:57.840119+00:00 director update_task failed
2026-12-23T04:54:05.349557+00:00 director update_task failed
2026-12-23T04:54:05.364656+00:00 director update_task failed
2026-12-23T04:54:05.368863+00:00 director update_task failed
2026-12-23T04:54:08.802772+00:00 director get_programme_state succeeded
2026-12-23T04:54:13.953368+00:00 director update_task succeeded
2026-12-23T04:54:13.967848+00:00 director update_task succeeded
2026-12-23T04:54:13.972536+00:00 director update_task succeeded
2026-12-23T04:54:16.825966+00:00 safety get_programme_state succeeded
2026-12-23T04:54:21.133222+00:00 safety search_crm succeeded
2026-12-23T04:54:29.581486+00:00 safety submit_result succeeded
2026-12-23T04:54:38.913663+00:00 venue get_programme_state succeeded
2026-12-23T04:54:44.337420+00:00 venue submit_result succeeded
2026-12-23T04:54:50.478708+00:00 workforce assign_shift blocked
2026-12-23T04:54:54.481528+00:00 workforce assign_shift blocked
2026-12-23T04:55:03.054574+00:00 workforce submit_result succeeded
2026-12-23T05:00:02.857697+00:00 workforce request_availability succeeded
2026-12-23T05:00:03.994694+00:00 safety request_medical_quote succeeded
2026-12-23T05:00:09.437525+00:00 safety get_programme_state succeeded
2026-12-23T05:00:14.007531+00:00 safety submit_result succeeded
2026-12-23T05:00:19.525513+00:00 workforce assign_shift succeeded
2026-12-23T05:00:23.292297+00:00 workforce submit_result succeeded
2026-12-23T05:10:25.757665+00:00 director get_programme_state succeeded
2026-12-23T05:10:50.544787+00:00 director request_approval succeeded
2026-12-23T05:10:51.753487+00:00 director request_approval succeeded
```

*End of report. The worker process is still running in the background
(`sportlaunch worker --interval 15 --parallel 1`, shell `e8180e`); safety can be
unblocked by re-opening `task-27f90bc1` and approving the per-check
`verify_safety_check` / `request_safety_signoff` approvals when they appear.*
