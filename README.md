# SportLaunch agents

A Programme Director and eleven specialists on Google ADK, with a durable task engine,
a policy gate in code, and demo / live adapters. A minimal web UI exists in
`sportlaunch/ui.py` (FastAPI + Uvicorn); run it with
`uvicorn sportlaunch.ui:app --port 8000` for approvals/status. The CLI below is the
primary interface.

## Database: one PostgreSQL for all programmes

SportLaunch stores everything in a single PostgreSQL database (SQLAlchemy +
Alembic + Psycopg 3). Many programmes coexist in it; every record carries a
`programme_id` foreign key and the engine scopes all reads/writes to the
active programme, so programmes cannot see each other's tasks, approvals,
finances or participants.

Local setup:

    docker compose up -d                      # PostgreSQL on localhost:5434
    # .env: POSTGRES_PASSWORD=... and
    # DATABASE_URL=postgresql+psycopg://sportlaunch:...@localhost:5434/sportlaunch
    python -m sportlaunch migrate             # apply Alembic migrations once

`Store(path)` with a plain file path still works as a SQLite test/dev adapter
(tests use it); normal operation uses `DATABASE_URL`.

## Run
    python3 -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env    # add your key + DATABASE_URL, then: source .env
    python -m pytest -q     # offline, no key needed

    python -m sportlaunch start "Organise one Under-16 cricket tournament in Pune" --budget 200000
    python -m sportlaunch --programme <id> approvals
    python -m sportlaunch --programme <id> approve <approval-id>
    python -m sportlaunch --programme <id> resume
    python -m sportlaunch --programme <id> event "Demo Coach A has cancelled"   # then resume
    python -m sportlaunch --programme <id> answer <question-id> "Pune"
    python -m sportlaunch --programme <id> log

`--programme` goes before the subcommand. With exactly one programme in the
database it is optional; with several it is required for resume/status/worker.
Each `start` creates a new programme in the same database — no per-run files.
Start with one tournament: five use many more model calls and can hit free-tier limits.

### Web dashboard

    python -m sportlaunch.ui --port 8000     # http://127.0.0.1:8000

The dashboard lists programmes from the `programmes` table (no `.db` files),
and tasks/questions/approvals/interactions/audit are scoped to the selected
programme.

### React frontend (`/app`)

A full React + TypeScript + Tailwind frontend ships in `frontend/` and is
served by the same FastAPI process at **`/app`** (the legacy operator page
stays at `/`, and `/dashboard` redirects to `/app`). It talks to the existing
`/api/*` endpoints with cookie sessions — no separate login or database.

Build it once (output is committed to `frontend/dist` and picked up
automatically on server start):

    cd frontend && npm install && npm run build

For live-reload development instead:

    cd frontend && npm run dev     # Vite on :5173, proxies /api to :8000

Screens: sign-in with admin TOTP enrolment, programme overview with per-agent
live status, agents & tasks with execution notes, approval centre with full
evidence, agent questions, communications (mailboxes, routing, outbox, inbox,
suppressions) and audit log. Data refreshes by polling; every state-changing
action calls the same authenticated backend endpoints as the CLI.

### Importing legacy SQLite databases

Old per-file `*.db` databases can be merged into PostgreSQL without deleting
them:

    python -m sportlaunch import-sqlite [--dry-run] [file.db ...]

Each file's programme is recreated with its own `programme_id`, legacy ids are
preserved (collisions are suffixed and references rewritten), `uniq` rows
become `idempotency_keys`, and re-running is safe (already-imported records
are skipped).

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

All outbound mail flows through the durable outbox — agents never call a mail
provider directly:

`agent tool -> campaign approval -> email_outbox (queued) -> worker claim -> provider -> sent / failed / unknown`

- `mail_accounts` holds each connected mailbox (OAuth token JSON stored in a
  `0600` file under `~/.config/sportlaunch/mail/`, optionally Fernet-encrypted
  with `SPORTLAUNCH_CREDENTIAL_KEY`; the DB stores only the path).
- `agent_mailbox_routes` maps agent (or `default`) + programme to a mailbox;
  the resolved sender is part of the campaign approval digest, so a message
  approved for one sender can never go out from another.
- `python -m sportlaunch mail-connect --name venue` connects an extra Gmail
  account; `mail-accounts`, `mail-route --agent venue --account mail-xxx`
  (`--programme` scopes it), `mail-disconnect <id>` (revokes, keeps history),
  `mail-outbox`, `mail-retry <id>` manage the fleet. The web UI shows the same
  under **Mail**, including connect/disconnect and per-programme routes.
- **Tenancy:** `programme_id` on `mail_accounts`, routes, campaigns, outbox and
  suppressions is the tenant boundary — each programme (club workspace) sees
  and manages its tenant's mailboxes plus global ones. A tenant's programmes
  **inherit each other's mailboxes**: an account or route attached to one
  programme of a club resolves for all of that club's programmes, while other
  tenants see none of it. The dashboard scopes every `/api/mail*` read/write
  to the selected programme.
- **Send caps:** each mailbox has `daily_limit`; additionally a per-tenant
  daily ceiling (`SPORTLAUNCH_PROGRAMME_DAILY_LIMIT`, default 500, 0 disables)
  counts all of a club's programmes' sent mail so one tenant cannot exhaust
  shared provider quota.
- **Quarantine release:** unmatched inbound mail lands in `email_inbox_messages`
  as `quarantined`; `POST /api/mail/reprocess` (or the *Reprocess* button in
  the Mail dashboard) re-runs correlation on the stored parse — use it after
  fixing headers or once the matching outbound interaction appears.
- **Hosted connect:** the dashboard's *Connect Gmail mailbox* button uses the
  web OAuth flow (`/api/mail/oauth/start` + `/callback`, single-use state).
  It accepts a `web`-type client secret for any deployment, or the Desktop
  client when the UI is served on localhost (Google only allows loopback
  redirects for installed-app clients). Set `GMAIL_CLIENT_SECRET_WEB_FILE` to
  use a dedicated Web client; `mail-connect` remains the CLI path.
- The worker claims `queued` rows with an atomic conditional UPDATE (safe for
  concurrent workers), retries transient errors with backoff, parks ambiguous
  outcomes in `unknown` and reconciles them against Gmail (`rfc822msgid:`)
  before any retry — never a blind resend.
- Inbound: each account has its own `mail_sync_states` history cursor;
  messages are persisted to `email_inbox_messages` (received -> parsed ->
  correlated -> processed) with per-account dedupe, recursive MIME parsing and
  human/auto/bounce classification. Correlation order is exact RFC
  `In-Reply-To`/`References`, then thread id + expected sender (ambiguous
  threads are quarantined). Bounces and auto-replies never wake a task.
- `python -m sportlaunch mail-worker --interval 15` runs the dedicated
  delivery+inbox loop as a separate supervised process; `python -m
  sportlaunch.email_worker` does the same. `worker` still runs the engine loop.
- Gmail push: `mail-watch`/the worker registers `users.watch` when
  `GMAIL_PUBSUB_TOPIC` is set. For near-instant inbound, create a Pub/Sub
  **push** subscription to `https://<ui-host>/api/mail/push?token=...` with
  `GMAIL_PUBSUB_PUSH_TOKEN` — the endpoint syncs only the notified mailbox
  (polling remains the fallback either way).
- `compose.yaml` now runs the whole stack supervised: `api` (UI + migrations),
  `mail-worker` (outbox/inbound) and `agent-worker` (engine loop), all with
  `restart: unless-stopped`, sharing the Postgres service and the host's
  `~/.config/sportlaunch` credential directory. `docker compose up -d --build`
  starts everything; the Dockerfile ships the app image.

Scopes are limited to `gmail.send` + `gmail.readonly`; production use needs
Google OAuth verification for those scopes.

### Authentication & tenancy

The web UI requires sign-in (PBKDF2 password auth, signed-cookie sessions).
**Tenants are clubs/workspaces**: a `member` user only sees programmes whose
`tenant_id` matches their tenant — and therefore only that tenant's mailboxes,
routes, campaigns, outbox and inbox. `admin` users (or any user with no tenant)
are platform operators and see everything. Enforcement is server-side on every
`/api/*` endpoint; the programme dropdown is filtered per user.

- Bootstrap: set `SPORTLAUNCH_ADMIN_EMAIL` + `SPORTLAUNCH_ADMIN_PASSWORD` and
  the first run creates a platform admin. Otherwise:
  `python -m sportlaunch tenant-add "Club Name"`,
  `python -m sportlaunch user-add member@club.com --password ... --tenant tenant-xxx`,
  `user-add admin@x.com --password ... --admin`, `user-list`.
- Programmes created via the UI are stamped with the creator's tenant;
  `Engine.start(..., tenant_id=...)` does the same for API/CLI launches.
- Session signing key: `SPORTLAUNCH_SECRET_KEY`, else auto-generated at
  `~/.config/sportlaunch/session.key` (0600).
- Mailbox management follows the same boundary: members can only connect,
  route, edit or disconnect mailboxes attached to programmes they own;
  global (unscoped) mailboxes are admin-managed. Members must select a
  programme for mail views and mutations.
- CLI commands (`mail-*`, `worker`, etc.) run as the local operator. On a
  shared host set `SPORTLAUNCH_OPERATOR_TOKEN` — every CLI command then
  requires `--token` (or the env var itself); state-changing commands warn
  when it is unset.
- `/api/login` is throttled per client-IP+email (state stored in the
  `login_throttle` table, so it is shared across workers and survives
  restarts): 5 failures in 5 minutes triggers an exponential lockout
  (30s → 5min cap). MFA verify attempts are throttled the same way.
- **Admin MFA (TOTP):** platform admins must complete a 6-digit
  authenticator code after their password — enrolment happens inline on
  first login (otpauth URI shown once). Members are not required to enrol.
  Lost device? `python -m sportlaunch user-mfa-reset <email>` clears the
  seed (operator-token protected like every CLI command).
- **Secure cookies:** set `SPORTLAUNCH_HTTPS=1` when TLS is terminated at
  your proxy and session cookies get the `Secure` flag.

### Outreach campaigns

R2 (outbound) approval is per **campaign**: exact recipient(s) + template + content
version, capped at `RT.max_campaign_messages` and expiring after `RT.campaign_days`.
The approval binds the actual recipient email, message content/version and campaign
limits; expired approvals are rejected at decision time. In live mode an explicit
recipient allowlist (`ALLOWED_RECIPIENTS`) is required.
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
- **Medical cover**: quote -> credentials -> human verification -> confirmed booking,
  all scoped to a specific tournament. `check_medical_coverage` requires a confirmed
  booking with verified credentials covering every match date *of that tournament*;
  a quote alone never satisfies `first_aid_cover`.
- **Staffing**: derived from workforce assignments scoped to the tournament. Every
  required role per sport (football: referee + assistant referees; cricket:
  umpires + scorer) backed by availability evidence on every match date,
  with human-verified qualifications where the sport requires them.
- **Safeguarding**: participants are registered against a tournament and team.
  Age eligibility is computed against the tournament's first match date;
  `verify_participant_age` and `verify_guardian_consent` are human-only checks
  bound to the real DOB source and the guardian's actual reply. Approval is
  refused until both verifications pass for that tournament.
- **Weather**: `record_weather_check` stores the Open-Meteo forecast (live) or a
  labelled simulation *for each event date*. Sign-off requires a check retrieved
  within 14 days of the relevant event date; dates outside the forecast window must
  be rechecked and `create_run_sheet` re-verifies readiness at generation time.
- **Emergency contacts**: contacts and the event lead are designated per tournament.
  Incident escalation notifies only that tournament's authorised contacts, and
  sign-off is blocked unless a valid emergency lead is designated for the event.
- **Evidence**: confirmations must cite an inbound reply from the expected contact
  (`evidence=`). `mark_booking_confirmed`, `verify_venue_documents` and
  `record_medical_booking` reject unrelated or wrong-sender replies, and each piece
  of evidence is bound to the expected action/date/terms before a human verifies it.
- **Incidents**: `escalate_safety_incident` records severity/location and notifies
  the tournament's designated `emergency_lead` contacts via `adapter.notify`
  (email + optional `EMERGENCY_SMS_WEBHOOK`). A human must `acknowledge_incident` and
  `record_incident_resolution`; unresolved critical incidents block sign-off.
- **Sign-off**: `request_safety_signoff` (human-only) captures the approver, event
  date and a fingerprint of the *full* safety assessment — risk assessments,
  incidents, medical bookings/credentials, venue documents, weather checks, plans,
  contacts, safeguarding and staffing. Any material change — or
  `invalidate_safety_signoff` — makes `create_run_sheet` refuse until a fresh
  sign-off.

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
    sportlaunch/models.py      SQLAlchemy schema (one table per domain area)
    sportlaunch/store.py       Store API over SQLAlchemy, programme-scoped
    sportlaunch/db.py          engine/session management (DATABASE_URL)
    sportlaunch/import_sqlite.py  legacy *.db -> PostgreSQL importer
    alembic/                   schema migrations

ADK runs each agent's model and tool loop. Ordering between agents is handled by
`engine.py`, not by ADK graph workflows.

## Limits
Live mode covers every tool with simulated results (labelled `simulated: true`).
In live mode, email (campaign-approved, to `ALLOWED_RECIPIENTS` when set), weather,
medical/venue discovery, distance calculation and emergency notification are real.
Sport handling is generic: equipment lists, supplier requests, simulated replies
and score recording adapt to the programme's sport.

**Not available (labelled as such, not working integrations):** live payments,
registration forms, WhatsApp/phone calls, and broad real-world discovery beyond
medical/venue/weather. SMS only via `EMERGENCY_SMS_WEBHOOK`.
A sender address match is not strong verification — replies must correlate to an
outgoing thread and the expected contact; evidence is additionally checked against
the expected contact, action, date and terms.
Use synthetic child data only.
# sportlaunch
