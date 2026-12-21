# SportLaunch agents

A Programme Director and eleven specialists on Google ADK, with a durable task engine,
a policy gate in code, and demo / live adapters. No frontend.

## Run
    python3 -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env    # add your key, then: source .env
    python -m pytest -q     # offline, no key needed

    python -m sportlaunch start "Organise one Under-16 cricket tournament in Pune" --budget 200000
    python -m sportlaunch approvals
    python -m sportlaunch approve <approval-id>
    python -m sportlaunch resume
    python -m sportlaunch event "Demo Coach A has cancelled"   # then resume
    python -m sportlaunch answer <question-id> "Pune"
    python -m sportlaunch log

Repeat approve / resume until no work is left. Use a new `--db` file for a fresh run.
Start with one tournament: five use many more model calls and can hit free-tier limits.

## Live mode: Gmail

Live mode uses the Gmail API with OAuth 2.0 — no password or app password is stored.

1. Google Cloud Console -> enable the **Gmail API**.
2. Configure the OAuth consent screen (External) and add your test addresses as test users.
3. Create an OAuth client ID (Desktop app) and download the JSON.
4. `export GMAIL_CLIENT_SECRET_FILE=/path/to/client_secret.json`
5. `python -m sportlaunch gmail-auth` — opens Google sign-in, stores tokens in
   `~/.config/sportlaunch/gmail_token.json` (gitignored, chmod 600).
6. `python -m sportlaunch gmail-status` / `gmail-disconnect` to check or revoke.

Scopes are limited to `gmail.send` + `gmail.readonly`.

### Two-way mail

- Outgoing mail carries `[SL:<task-id>]` and a unique RFC `Message-ID`; the interaction
  record stores `gmail_message_id`, `gmail_thread_id`, `rfc_message_id` and the campaign id.
- `poll()` syncs via the Gmail `historyId` cursor (stored in the DB), so each message is
  imported once; a 404/expired cursor triggers a rescan and dedupe by message id.
- Replies are correlated by thread id, then `In-Reply-To`/`References`, then the
  contact+task hint. The sender must match the expected contact's email — anything else
  is written to `quarantine` and never wakes a task. Auto-replies and delivery failures
  are labelled `auto` and recorded without waking the agent.
- `python -m sportlaunch worker --interval 60` runs a background loop that polls the
  inbox, fires follow-ups and resumes waiting tasks. `resume` still works manually.

### Outreach campaigns

R2 (outbound) approval is per **campaign**: exact recipient(s) + template + content
version, capped at `RT.max_campaign_messages` and expiring after `RT.campaign_days`.
A new recipient or materially different message needs a fresh human approval.
Opt-outs and the adult-contact rule are enforced in `dispatch()` before anything sends.

## Event safety & medical readiness

The Safety agent assembles an evidence-based package. Every mandatory check
(`risk_assessment`, `first_aid_cover`, `venue_documents`, `weather`,
`emergency_plan`, `emergency_contacts`) moves through
`not_started -> in_progress -> pending_verification -> verified | failed | expired`.
Only tier-4 human approvals set `verified`. Derived checks for safeguarding clearance
and staffing are computed from the safeguarding/workforce records.

- **Risk assessment**: `create_event_risk_assessment` stores structured hazards
  (likelihood, severity, controls, residual risk, owner) for human review.
- **Medical cover**: quote -> credentials -> human verification -> confirmed booking.
  `check_medical_coverage` compares bookings against every match date; a quote alone
  never satisfies `first_aid_cover`.
- **Venue documents**: `record_venue_documents_received` then human
  `verify_venue_documents`; expiry dates are enforced.
- **Weather**: `record_weather_check` stores the Open-Meteo forecast (live) or a
  labelled simulation. Sign-off requires a check retrieved within 14 days of the event;
  dates beyond the forecast window must be rechecked.
- **Incidents**: `escalate_safety_incident` records severity/location and notifies
  pre-authorised `emergency_lead` contacts via `adapter.notify` (email + optional
  `EMERGENCY_SMS_WEBHOOK`). A human must `acknowledge_incident` and
  `record_incident_resolution`; unresolved critical incidents block sign-off.
- **Sign-off**: `request_safety_signoff` (human-only) captures the approver, event
  date, assessment version and a fingerprint of venues/dates/bookings. Any material
  change — or `invalidate_safety_signoff` — makes `create_run_sheet` refuse until a
  fresh sign-off.

Live weather uses Open-Meteo (no key); live medical/venue discovery uses
OpenStreetMap Overpass. Other live discovery remains blocked — add contacts with
`add-contact`.

## Layout
    sportlaunch/agents.py      the 12 agents and their tool lists
    sportlaunch/engine.py      tasks, dependencies, retries, reply correlation, worker
    sportlaunch/policy.py      approval tiers, campaign approvals, idempotency, audit
    sportlaunch/adapters.py    simulator and live (Gmail API, Open-Meteo, OSM)
    sportlaunch/gmail.py       OAuth flow and token storage
    sportlaunch/tools/         tool functions
    sportlaunch/store.py       SQLite

ADK runs each agent's model and tool loop. Ordering between agents is handled by
`engine.py`, not by ADK graph workflows.

## Limits
Demo mode covers every tool with simulated results (labelled `simulated: true`).
In live mode, email (campaign-approved, to `ALLOWED_RECIPIENTS` when set), weather,
medical/venue discovery, distance calculation and emergency notification are real;
search (other categories), place details, forms and payments are blocked.
No WhatsApp or phone calls; SMS only via `EMERGENCY_SMS_WEBHOOK`.
A sender address match is not strong verification — replies must correlate to an
outgoing thread and the expected contact.
Use synthetic child data only.
# sportlaunch
