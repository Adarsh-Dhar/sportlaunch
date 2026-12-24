# SportLaunch reliability overhaul — implementation report (2026-12-24)

Implements the "Agent Runtime Reliability and Complete Orchestration" brief.
All work is in the working tree (uncommitted) on `main`.

## What changed, by brief section

### P0-1 Gemini/API retry handling — `sportlaunch/engine.py`, `sportlaunch/runtime.py`

- `SPORTLAUNCH_MAX_LLM_CALLS` global default (40) plus per-agent budgets via
  `SPORTLAUNCH_LLM_CALLS_<AGENT>` and `_AGENT_LLM_DEFAULTS` (workforce/safety 80,
  safeguarding 60, tournament/operations 40, director 30). `llm_call_budget()`
  feeds `RunConfig.max_llm_calls` per turn.
- `classify_llm_error()` separates `quota_daily` / `rate_limited` /
  `overloaded` / `transport` / `permanent`. Permanent errors still fail fast.
- Per-model circuit breakers (`_BREAKERS`): daily quota opens the breaker for
  `SPORTLAUNCH_QUOTA_COOLDOWN` (1h); repeated transient failures open it for
  `SPORTLAUNCH_TRANSIENT_COOLDOWN` (2m). `_pick_model` skips open breakers and
  never rotates blindly after daily-quota exhaustion.
- `PacedGemini` spaces `generate_content` calls per model
  (`SPORTLAUNCH_MIN_INTERVAL`, default 4.2s) so parallel tasks cannot burst
  past the free-tier per-minute quota.
- One overall `SPORTLAUNCH_TURN_DEADLINE` (30m) covers all retry attempts;
  each provider call is still bounded by `SPORTLAUNCH_TURN_TIMEOUT` (6m).
- Provider failures raise `ProviderOutage`; `work()` moves the task to
  `retry_wait` with persisted `next_attempt_at` (exponential backoff + jitter,
  capped by `SPORTLAUNCH_MAX_RETRY_WAIT`) and restores `attempts` —
  infrastructure outages never consume the 3 business attempts.
- Task status lifecycle now includes `retry_wait`; `leases.retry_wait_due()`
  revives due tasks each engine round.

### P0-2 Deterministic bootstrap — `engine.py`

- `REQUIRED_AGENTS` (all 11 specialists), `DEFAULT_DEP_AGENTS`,
  `DEFAULT_OBJECTIVES`.
- `Engine.ensure_required_tasks()`: creates any missing specialist task
  (idempotent, no duplicates), applies default deps only to engine-created
  tasks, drops dependency refs that don't exist, DFS cycle detection removes
  back edges, and persists a `planning` record. Runs before AND after the
  Director's planning turn in `start()`, and at the top of every `run()` —
  planning state survives restarts; manual DB insertion is never required.

### P0-3 Hard/soft dependencies — `engine.py`, `tools/core.py`

- `depends_on` = hard (only `done` satisfies); new `soft_depends_on` requires
  an audited `dependency_waiver` record AND a terminal dep state.
- `_apply_dependency_blocks()`: pending task with a hard dep in
  blocked/failed/cancelled → `blocked` + `dep_blocked` flag; recovers when all
  hard deps reach `done`. Director gets `set_task_dependencies`,
  `waive_dependency`, remediation via `create_task`/`assign_task`.
- `update_task` resets `attempts`/`revived_waiting` on reopen.

### P0-4 Durable task leases — `sportlaunch/leases.py` (new), `models.py`, `engine.py`

- `claim_task`: conditional UPDATE re-asserting status/lease precondition —
  two workers can never claim the same task (verified: 8-way race → 1 winner
  on PostgreSQL).
- `heartbeat_task` renews `lease_until`/`heartbeat_at` only for the current
  `attempt_id`; `owns()` guards all task writes (`_guarded_update`).
- `recover_expired` returns only expired-lease running tasks to pending —
  never a blanket reset. `retry_wait_due` revives due retries.
- Task fields (in record `data`): `claimed_by`, `lease_until`,
  `heartbeat_at`, `attempt_id`, `next_attempt_at`, `last_error`,
  `infra_retries`.

### P0-5 Mail routing & delivery recovery — `sportlaunch/mail.py`

- `_route_lookup` fails closed: removed the arbitrary first-account fallback;
  last resort is only explicitly unscoped (shared) accounts, never another
  tenant's programme-owned mailbox.
- Demo isolation enforced twice: `enqueue` strips a Gmail account binding for
  demo programmes, and `_transmit` resolves programme mode before any provider
  — demo mail can never reach Gmail.
- `_gmail_find_sent` returns tri-state `found` / `confirmed_absent` /
  `inconclusive`. Only `confirmed_absent` may requeue, and only after
  `SPORTLAUNCH_RECONCILE_WINDOW` (5m). Search failures → `inconclusive`, row
  stays `unknown` with backoff.
- Outbox worker lease: `claimed_by`, `lease_until`, `last_heartbeat` columns;
  `claim_next` does a conditional UPDATE; `recover_expired_sending` moves
  expired `sending` rows to `unknown` for reconciliation, never blind resend.

### P0-6 Worker supervision — `engine.py`

- `Engine.worker()` and `ProgrammeScheduler.run_forever()` catch and classify
  cycle exceptions, log, back off exponentially (cap 300s), persist
  `worker_health` records, and survive provider outages. `CancelledError`
  propagates for graceful shutdown.

### P0-7 Multi-programme scheduling — `sportlaunch/scheduler.py` (new), `__main__.py`, `compose.yaml`

- `ProgrammeScheduler`: per cycle, for each programme with runnable work —
  acquire `programme:<id>` lease (named `leases` table, heartbeat while running,
  release after), build a scoped `Engine`, run one bounded pass, continue.
  `worker` CLI now runs the scheduler globally; `--programme` scopes it.
- Compose: new one-shot `migrate` service; `api`, `mail-worker`, `agent-worker`
  all `depends_on: migrate (service_completed_successfully)`. No more
  concurrent Alembic races.

### P1-8 Workforce deterministic pipeline — `tools/domain.py`, `agents.py`

- New tools: `build_staffing_matrix`, `prepare_staffing_requests`,
  `process_availability_responses`, `assign_available_staff`.
- `_staffing_plan` computes per-(date, role) demand vs. verified supply;
  coverage requires inbound evidence linked to the exact outbound request
  (`_availability_request_ok` checks contact/date/role/tournament) plus
  human-verified credentials for qualified roles — a bare inbound
  interaction no longer satisfies a slot.
- Workforce prompt rewritten: the model handles exceptions/recruitment, not
  per-slot arithmetic.

### P1-9 Safety readiness — `tools/domain.py`, `agents.py`

- `safety_readiness_plan(tournament)`: deterministic list of missing medical
  bookings per match date, expired/missing credentials, venue documents,
  weather gaps, emergency items, staffing/safeguarding deps and outstanding
  approvals.
- `book_medical_coverage(tournament, contact_id, amount, evidence_id)`: one
  human approval books every uncovered match date (no duplicate coverage).
- Prompt requires working the readiness list each turn; `needs_approval`
  holds while verifications pend (`_revive_decided_approvals`,
  `_execute_approved_verifications` re-run approved-but-unexecuted checks).

### P1-10 Task-scoped validation — `tools/core.py`

- `_task_linked`, `_rec_in_scope`, `_scope_ids`: evidence must belong to the
  task's tournament scope and (for programme-level records) not be stamped
  with a different task id. Venue "done" now requires bookings/venue progress
  linked to THIS task; stale requested/hold bookings fully covered by
  confirmed dates no longer block completion.

### P1-11 Drivers — `demo_driver.py`, `trace_driver.py`

- Both now take `--mode manual|scripted` (manual default), `--db`,
  `--programme`, `--goal`, `--budget`, `--out`; hardcoded absolute paths
  removed.
- Manual mode prints full approval/question text and requires operator
  y/n per decision. Scripted mode uses deterministic fixtures, prefixes every
  decision `[SIMULATED]`, sets `SPORTLAUNCH_OPERATOR=scripted-simulated`
  (recorded as `decided_by`), and prints an explicit note that it cannot
  demonstrate human-in-the-loop.
- `demo_driver.acceptance()`: hard assertions — all 11 agents present, each
  has a `done` task, no pending approvals/questions; exit code reflects it.

## Migration

`alembic/versions/0006_task_and_outbox_leases.py`
- `email_outbox` += `claimed_by`, `lease_until`, `last_heartbeat`
- new `leases` table (name PK, owner, lease_until, heartbeat_at, created)
- Idempotent column/table checks; verified `upgrade head` on empty Postgres
  and re-run is a no-op.

`alembic/versions/0007_task_leases.py` (second round)
- new `task_leases` table: authoritative per-task worker leases with
  monotonically increasing `fencing_token`; verified `upgrade head`
  0001→0007 on empty Postgres and on the compose database.

## Tests

```
./.venv/bin/python -m pytest tests/ -x -q
190 passed, 6 skipped (PG file) in ~61s   (196 collected total)
```

With `SPORTLAUNCH_TEST_PG_URL` pointed at a migrated PostgreSQL database:

```
pytest tests/test_pg_concurrency.py -x -q
6 passed in ~1s
```

New `tests/test_reliability.py` (18 tests) covers: 11-task bootstrap,
cycle breaking, default deps, hard-dep blocking, soft-dep waiver, exclusive
claim, expired-vs-live lease recovery, retry_wait revival, error
classification, ProviderOutage→retry_wait (not failed), turn deadline/breaker,
cross-tenant route fail-closed, demo/Gmail isolation, tri-state sent-search,
inconclusive reconcile stays unknown, expired outbox lease→unknown,
multi-programme scheduler, programme lease exclusion, unrelated-record
validator rejection, impact report task matching.

`tests/test_execution_safety.py` covers the second audit round: atomic task
claims (4–8 thread races), stale-worker heartbeat/update rejection, agent
cancellation on lease loss, hard+soft dependencies, R1 idempotency
(including concurrent identical writes and concurrent failed-retry claims),
live-lease fail-closed on non-running tasks, owner-only `release_task`,
conditional heartbeat writes, mirrored owner/fencing validation in
`still_owns`, and guarded-update/takeover race coherence.

## PostgreSQL verification (real DB, not SQLite)

`tests/test_pg_concurrency.py` runs the lease/idempotency suite against real
PostgreSQL when `SPORTLAUNCH_TEST_PG_URL` is set (verified 2026-12-24 against
a scratch `sl_pgtest` database on the compose Postgres, migrations 0001→0007
applied via `python -m sportlaunch migrate`):

- 8-thread `claim_task` race on one task → exactly 1 winner.
- `heartbeat_task`/`guarded_task_update` honour `attempt_id` + fencing token;
  stale worker rejected after takeover; `FOR UPDATE` row lock on the lease
  row serialises takeover vs protected writes.
- `claim_task` fails closed on a live lease row even when the task data says
  `pending`; the owner's heartbeat releases the lease on detecting the move.
- Concurrent identical R1 `policy.execute` calls → side effect runs exactly
  once (atomic claim via `idempotency_keys` unique constraint).
- Expired task recovered exactly once across 4 concurrent recoverers.
- `claim_lease`/`heartbeat_lease`/`release_lease` mutual exclusion and
  owner-only release.

## Second audit round — concurrency hardening (2026-12-24)

Independent audit follow-ups, all implemented and tested:

- **Atomic R1 idempotency** (`policy.py`, `store.py`): the check-then-insert
  race is closed. First execution claims via `Store.add_unique` (unique
  `idempotency_keys` row); `failed`→`started` retries go through the new
  `Store.update_where` conditional UPDATE. `started`/`unknown`/`abandoned`
  states block instead of re-running.
- **Task lease edge cases** (`leases.py`): `heartbeat_task`'s task-data
  UPDATE is conditional on status/attempt/owner/fencing token and releases
  the lease row when the task moved on; `claim_task` fails closed on any
  live lease row (explicit release or expiry required); new
  `release_task()` for owner-initiated release.
- **Lease consistency** (`leases.py`): `still_owns()` also validates the
  mirrored `claimed_by`/`fencing_token`; `guarded_task_update()` reads the
  lease row `WITH FOR UPDATE` so a takeover cannot interleave with a
  protected write.
- **SQLite concurrency** (`db.py`): `busy_timeout`, WAL journal mode and
  `synchronous=NORMAL` so multi-worker SQLite doesn't hit
  `database is locked`.

## Changed files

```
 M compose.yaml                     M sportlaunch/engine.py
 M demo_driver.py                   M sportlaunch/mail.py
 M sportlaunch/__main__.py          M sportlaunch/models.py
 M sportlaunch/agents.py            M sportlaunch/runtime.py
 M sportlaunch/tools/core.py        M sportlaunch/tools/domain.py
 M tests/test_all_tools.py          M tests/test_mail.py
 M tests/test_offline.py            M trace_driver.py
?? alembic/versions/0006_task_and_outbox_leases.py
?? sportlaunch/leases.py            ?? sportlaunch/scheduler.py
?? tests/test_reliability.py        ?? AGENT-RUN-REPORT-RELIABILITY-2026-12-24.md
```

## Remaining blockers / not done

- **No live end-to-end run was performed.** The full 11-agent tournament run
  requires `GOOGLE_API_KEY` and real time; the scripted driver exists for
  that (`python demo_driver.py --mode scripted`). Free-tier daily quota
  remains an external capacity limit — the system now pauses via
  `retry_wait` + circuit breakers instead of failing tasks, but a full run
  may still take hours or span a quota reset.
- Real ten-account Gmail delivery remains unexercised (needs live
  credentials/infra), as do staffing coverage, safety sign-off, run-sheet
  generation and impact reporting on a live programme.
- Changes are uncommitted; review `git diff` before committing.
