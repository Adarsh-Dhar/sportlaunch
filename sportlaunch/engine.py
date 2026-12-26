"""Durable task engine and event router. Specialists never call each other."""
import asyncio, itertools, json, os, random, re, time
from datetime import date, datetime, timedelta, timezone

from google.adk.agents.run_config import RunConfig
from google.adk.models.google_llm import Gemini
from google.adk.runners import InMemoryRunner
from google.genai import types

from . import agents, leases
from .runtime import AGENT, LEASE, PROGRAMME, TASK, RT, llm_call_budget

# Comma-separated list: free-tier quotas are per-model, so rotating across
# models multiplies the effective requests/minute.
MODELS = [m.strip() for m in os.environ.get(
    "SPORTLAUNCH_MODEL", "gemini-3.1-flash-lite,gemini-3.5-flash-lite").split(",") if m.strip()]


def _as_model_list(model):
    if model is None:
        return list(MODELS)
    if isinstance(model, str):
        return [m.strip() for m in model.split(",") if m.strip()]
    return [model]          # a BaseLlm instance (tests)


# Free tier allows ~15 requests/minute per model. Pace calls per model so the
# tool loop inside one agent turn can't burst past the quota no matter how
# many tasks run in parallel.
_PACE = {}                     # model name -> earliest next-call monotonic time
_PACE_LOCK = asyncio.Lock()
PACE_INTERVAL = float(os.environ.get("SPORTLAUNCH_MIN_INTERVAL", "4.2"))
# A single provider call inside a turn is bounded; the whole turn (all retry
# attempts) is bounded separately by TURN_DEADLINE.
TURN_TIMEOUT = float(os.environ.get("SPORTLAUNCH_TURN_TIMEOUT", "360"))
TURN_DEADLINE = float(os.environ.get("SPORTLAUNCH_TURN_DEADLINE", "1800"))
# Daily-quota circuit-breaker cooldown. Free-tier daily quotas reset on the
# provider's schedule; we pause the model for this long rather than hammering.
QUOTA_COOLDOWN = float(os.environ.get("SPORTLAUNCH_QUOTA_COOLDOWN", "3600"))
TRANSIENT_COOLDOWN = float(os.environ.get("SPORTLAUNCH_TRANSIENT_COOLDOWN", "120"))
# Cap on how far out a retry_wait task is scheduled.
MAX_RETRY_WAIT = float(os.environ.get("SPORTLAUNCH_MAX_RETRY_WAIT", "3600"))


class ProviderOutage(Exception):
    """Infrastructure failure (quota, provider outage, transport). The task is
    not at fault: it goes to retry_wait and resumes when the provider does."""

    def __init__(self, message, retry_after=60.0):
        super().__init__(message)
        self.retry_after = retry_after


# Per-model circuit breakers: {model_key: {"open_until": monotonic, "failures": n}}
_BREAKERS = {}


def _model_key(model):
    return model if isinstance(model, str) else getattr(model, "model", repr(model))


def _breaker(model):
    return _BREAKERS.setdefault(_model_key(model), {"open_until": 0.0, "failures": 0})


def _model_open(model):
    return _breaker(model)["open_until"] > time.monotonic()


def _model_fail(model, kind, retry_after=None):
    b = _breaker(model)
    if kind == "quota_daily":
        b["open_until"] = time.monotonic() + (retry_after or QUOTA_COOLDOWN)
        b["failures"] = 0
    else:
        b["failures"] += 1
        if b["failures"] >= 3:
            b["open_until"] = time.monotonic() + TRANSIENT_COOLDOWN


def _model_ok(model):
    b = _breaker(model)
    b["failures"] = 0
    b["open_until"] = 0.0


def _min_open_wait():
    waits = [b["open_until"] - time.monotonic() for b in _BREAKERS.values()
             if b["open_until"] > time.monotonic()]
    return min(waits) if waits else 60.0


def classify_llm_error(text):
    """Classify a provider error: quota_daily / rate_limited / overloaded /
    transport / permanent. Deterministic errors must fail fast."""
    t = (text or "").lower()
    if "per day" in t or "daily" in t and ("quota" in t or "limit" in t):
        return "quota_daily"
    if "resource_exhausted" in t or "429" in t or ("rate" in t and "limit" in t):
        return "rate_limited"
    if "503" in t or "unavailable" in t or "overloaded" in t or "520" in t \
            or "502" in t or "504" in t:
        return "overloaded"
    if "500" in t or "internal" in t:
        return "overloaded"
    if any(x in t for x in ("timeout", "timed out", "deadline", "connection",
                            "connecterror", "connecttimeout", "readerror",
                            "readtimeout", "remoteprotocol", "broken pipe",
                            "eof", "cancelled", "temporarily")):
        return "transport"
    return "permanent"


def _retry_delay_seconds(text, attempt):
    m = re.search(r"retryDelay': '(\d+)s'", text) or \
        re.search(r"retry in ([\d.]+)s", text) or \
        re.search(r"try again in ([\d.]+)", text)
    raw = float(m.group(1)) + 2 if m else min(90, 5 * 2 ** attempt)
    return min(90, raw) + random.uniform(0, 5)


class PacedGemini(Gemini):
    """Gemini wrapper that spaces generate_content calls per model."""

    async def generate_content_async(self, llm_request, stream=False):
        key = llm_request.model or self.model
        async with _PACE_LOCK:
            now = time.monotonic()
            start = max(now, _PACE.get(key, 0.0))
            _PACE[key] = start + PACE_INTERVAL
            delay = start - now
        if delay > 0:
            await asyncio.sleep(delay)
        async for response in super().generate_content_async(llm_request, stream=stream):
            yield response


# ---------------------------------------------------------------------------
# Deterministic programme bootstrap
# ---------------------------------------------------------------------------

REQUIRED_AGENTS = ["community", "venue", "sponsorship", "tournament", "workforce",
                   "safeguarding", "procurement", "finance", "operations",
                   "impact", "safety"]

# Default dependency plan used only for tasks the engine had to create itself
# (agent -> specialist agents that must finish first). The Director still owns
# detailed objectives and may re-plan; this guarantees the skeleton exists.
DEFAULT_DEP_AGENTS = {
    "tournament": [],
    "venue": ["tournament"],
    "safety": ["tournament", "venue"],
    "workforce": ["tournament"],
    "safeguarding": ["tournament"],
    "procurement": ["tournament"],
    "impact": ["tournament"],
    "operations": ["tournament", "safety"],
    "finance": [],
    "community": [],
    "sponsorship": [],
}

DEFAULT_OBJECTIVES = {
    "community": "Find schools and NGOs, invite adult representatives and record interest",
    "venue": "Find grounds, collect quotes and confirm a booking for every match date",
    "sponsorship": "Find funders, send proposals and track sponsorship stages",
    "tournament": "Create teams and the full fixture schedule for the tournament",
    "workforce": "Recruit officials and volunteers and cover every match's staffing matrix",
    "safeguarding": "Register participants, verify guardian consent and clear eligibility",
    "procurement": "Source equipment and transport with quotes, orders and delivery tracking",
    "finance": "Create budget lines, track commitments, invoices and warn of overspend",
    "operations": "Produce the tournament run sheet once safety sign-off is current",
    "impact": "Produce the final impact report from verified outcomes only",
    "safety": "Complete the event safety and medical readiness package and obtain sign-off",
}


class Engine:
    def __init__(self, store, adapter, model=None, parallel=3, programme_id=None,
                 worker_id=None):
        RT.store, RT.adapter = store, adapter
        PROGRAMME.set(programme_id)
        self.store, self.adapter = store, adapter
        self.programme_id = programme_id
        self.worker_id = worker_id or leases.worker_id()
        self.models = _as_model_list(model)
        self.model = self.models[0]      # kept for callers/tests that inspect it
        self._model_cycle = itertools.cycle(self.models)
        self.limit = asyncio.Semaphore(parallel)

    def _log(self, level, agent, message, **fields):
        """Append a line to the programme's run log (kind "run_log", generic
        records table) for the Live Logs view. Best-effort: logging must
        never break a run."""
        try:
            self.store.add("run_log", level=level, agent=agent or "",
                           message=str(message)[:2000],
                           programme_id=self.programme_id, **fields)
        except Exception:
            pass

    # -- model turn ---------------------------------------------------------

    def _pick_model(self):
        """Next model whose circuit breaker is closed. None when all open."""
        for _ in range(len(self.models)):
            m = next(self._model_cycle)
            if not _model_open(m):
                return m
        return None

    async def _heartbeat(self, task, attempt_id, fencing_token, stop):
        """Renew the task lease while the agent turn runs.

        Returns False the moment ownership is lost (or after a bounded grace
        period of consecutive database errors — transient failures are not
        proof of ownership, but a dead database must not run forever either).
        The caller races this against the agent turn and cancels it on loss.
        """
        every = max(1.0, leases.TASK_LEASE_SECONDS / 3)
        errors = 0
        grace = 3
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=every)
            except asyncio.TimeoutError:
                pass
            if stop.is_set():
                return True
            try:
                ok = leases.heartbeat_task(
                    self.store, task["id"], attempt_id, self.worker_id,
                    fencing_token=fencing_token)
            except Exception:
                errors += 1
                if errors >= grace:
                    return False            # fail closed after bounded grace
                continue
            errors = 0
            if not ok:
                return False                # lease lost; cancel the turn
        return True

    async def ask(self, name, prompt, task_id=""):
        """One fresh ADK session per turn; all memory comes from the database.

        One overall deadline covers every retry attempt. Transient provider
        failures are retried with backoff across healthy models; quota and
        outage conditions open per-model circuit breakers and surface as
        ProviderOutage so the task pauses (retry_wait) instead of failing.
        """
        AGENT.set(name)
        TASK.set(task_id)
        RT.calls[task_id] = 0
        message = types.Content(role="user", parts=[types.Part(text=prompt)])
        reply = ""
        deadline = time.monotonic() + TURN_DEADLINE
        attempt = 0
        last_text = ""
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProviderOutage(
                    f"agent turn deadline ({TURN_DEADLINE:.0f}s) exceeded",
                    retry_after=60)
            model = self._pick_model()
            if model is None:
                wait = min(MAX_RETRY_WAIT, max(30.0, _min_open_wait()))
                raise ProviderOutage("all models circuit-open", retry_after=wait)
            llm = model if not isinstance(model, str) else PacedGemini(model=model)
            runner = InMemoryRunner(agent=agents.build(name, llm), app_name="sportlaunch")
            session = await runner.session_service.create_session(app_name="sportlaunch", user_id="local")
            try:
                async with asyncio.timeout(min(TURN_TIMEOUT, remaining)):
                    async for event in runner.run_async(
                            user_id="local", session_id=session.id, new_message=message,
                            run_config=RunConfig(max_llm_calls=llm_call_budget(name))):
                        if event.content and event.content.parts:
                            text = "".join(p.text for p in event.content.parts
                                           if getattr(p, "text", None))
                            if text:
                                reply = text
                _model_ok(model)
                self._log("info", name,
                          f"turn complete: {(reply or '')[:300]}",
                          task=task_id)
                return reply
            except Exception as exc:
                text = f"{type(exc).__name__}: {exc}"
                last_text = text
                kind = classify_llm_error(text)
                if kind == "permanent":
                    raise
                retry_after = None
                m = re.search(r"retryDelay': '(\d+)s'", text) or \
                    re.search(r"retry in ([\d.]+)s", text)
                if m:
                    retry_after = float(m.group(1)) + 2
                _model_fail(model, kind, retry_after)
                attempt += 1
                # Not enough deadline left for another meaningful attempt.
                if deadline - time.monotonic() < 15:
                    break
                delay = _retry_delay_seconds(text, attempt)
                if kind == "quota_daily":
                    # Daily quota: pause this model for the long cooldown and
                    # let the loop try a different healthy model — or surface
                    # ProviderOutage when every model is limited.
                    delay = max(delay, min(QUOTA_COOLDOWN, retry_after or 300))
                if deadline - time.monotonic() - delay < 5:
                    break
                print(f"  [{name}] {kind} on {_model_key(model)}, "
                      f"retrying in {delay:.0f}s")
                self._log("warn", name,
                          f"{kind} on {_model_key(model)}; retrying in {delay:.0f}s",
                          task=task_id, error=kind)
                await asyncio.sleep(delay)
        wait = min(MAX_RETRY_WAIT, max(30.0, _min_open_wait()))
        raise ProviderOutage(last_text or "provider unavailable",
                             retry_after=wait) from None

    # -- deterministic bootstrap ---------------------------------------------

    def ensure_required_tasks(self):
        """Guarantee every specialist has a task; validate the dependency
        graph. Idempotent and restart-safe: the Director's own tasks and
        objectives are used wherever they exist; only genuinely missing
        coverage is created, with the default plan as a safety net."""
        self._resolve_programme()
        tasks = self.store.find("task")
        by_agent = {}
        for t in tasks:
            by_agent.setdefault(t.get("agent"), []).append(t)
        created, warnings = [], []

        # Pass 1: coverage — one live task per required agent.
        for agent in REQUIRED_AGENTS:
            active = [t for t in by_agent.get(agent, []) if t.get("status") != "cancelled"]
            if active:
                continue
            t = self.store.add(
                "task", agent=agent, objective=DEFAULT_OBJECTIVES[agent],
                depends_on=[], status="pending",
                notes=["auto-created by ensure_required_tasks"],
                attempts=0, summary="", auto_created=True)
            by_agent.setdefault(agent, []).append(t)
            tasks.append(t)
            created.append(t["id"])

        # Pass 2: default dependencies for engine-created tasks only.
        ids_by_agent = {a: [t["id"] for t in ts if t.get("status") != "cancelled"]
                        for a, ts in by_agent.items()}
        for tid in created:
            t = self.store.get(tid)
            deps = []
            for dep_agent in DEFAULT_DEP_AGENTS.get(t["agent"], []):
                deps.extend(ids_by_agent.get(dep_agent, []))
            deps = sorted(set(deps) - {tid})
            if deps:
                self.store.update(tid, depends_on=deps)
                t = self.store.get(tid)
                t["depends_on"] = deps

        # Pass 3: repair invalid references and cycles across ALL tasks.
        all_ids = {t["id"] for t in tasks}
        graph = {}
        for t in tasks:
            deps = [d for d in (t.get("depends_on") or []) if d in all_ids]
            soft = [d for d in (t.get("soft_depends_on") or []) if d in all_ids]
            dropped = [d for d in (t.get("depends_on") or []) if d not in all_ids] + \
                      [d for d in (t.get("soft_depends_on") or []) if d not in all_ids]
            if dropped or deps != (t.get("depends_on") or []) or \
                    soft != (t.get("soft_depends_on") or []):
                note = f"ensure_required_tasks removed unknown dependency refs: {dropped}"
                self.store.update(t["id"], depends_on=deps, soft_depends_on=soft,
                                  notes=list(t.get("notes") or []) + [note])
                if dropped:
                    warnings.append(f"{t['id']}: dropped unknown deps {dropped}")
                t = self.store.get(t["id"])
                t["depends_on"], t["soft_depends_on"] = deps, soft
            graph[t["id"]] = list(deps) + list(soft)

        # Cycle check: deterministic DFS in task-creation order. The edge that
        # closes a cycle (a back edge to a task already on the DFS stack) is
        # removed and recorded.
        state = {}

        def visit(nid, stack):
            state[nid] = 1
            stack.append(nid)
            for dep in list(graph.get(nid, [])):
                if dep not in graph:
                    continue
                if state.get(dep) == 1:
                    self._drop_dependency(nid, dep)
                    graph[nid] = [d for d in graph[nid] if d != dep]
                    warnings.append(f"dependency cycle via {nid}->{dep}; edge removed")
                    continue
                if state.get(dep) is None:
                    visit(dep, stack)
            stack.pop()
            state[nid] = 2

        for t in sorted(tasks, key=lambda x: (x.get("created") or "", x["id"])):
            if state.get(t["id"]) is None:
                visit(t["id"], [])

        if created or warnings:
            self.store.add("planning", programme_id=self.programme_id,
                           phase="ensured", task_ids=created, warnings=warnings,
                           at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        return {"created": created, "warnings": warnings}

    def _drop_dependency(self, task_id, dep_id):
        t = self.store.get(task_id)
        if not t:
            return
        deps = [d for d in (t.get("depends_on") or []) if d != dep_id]
        soft = [d for d in (t.get("soft_depends_on") or []) if d != dep_id]
        self.store.update(task_id, depends_on=deps, soft_depends_on=soft,
                          notes=list(t.get("notes") or []) +
                          [f"ensure_required_tasks removed cyclic dependency {dep_id}"])

    # -- lifecycle ------------------------------------------------------------

    async def start(self, goal, budget, tenant_id=None):
        """Create a new programme in the shared database and run it."""
        prog = self.store.add("programme", goal=goal, budget=budget,
                              mode="demo" if self.adapter.simulated else "live",
                              tenant_id=tenant_id)
        self.programme_id = prog["id"]
        PROGRAMME.set(self.programme_id)
        self._log("info", "system",
                  f"Programme started — goal: {goal} | budget: {budget} | "
                  f"mode: {prog.get('mode')}")
        # Skeleton first: even if the Director dies mid-plan, every specialist
        # task exists and the run can proceed.
        self.ensure_required_tasks()
        await self.ask("director", f"Goal: {goal}\nTotal budget INR {budget}. "
                                 "Review existing tasks, refine objectives and "
                                 "dependencies, create any additional tasks needed.")
        self.ensure_required_tasks()
        await self.run()

    def _resolve_programme(self):
        """The programme this engine runs. One programme per database used to be
        the rule; now several coexist, so an engine must know which is its own."""
        if self.programme_id:
            PROGRAMME.set(self.programme_id)
            return
        PROGRAMME.set(None)
        progs = self.store.find("programme")
        if len(progs) != 1:
            raise ValueError("This database holds "
                             f"{len(progs)} programmes; pass programme_id to Engine "
                             "(CLI: --programme ID).")
        self.programme_id = progs[0]["id"]
        PROGRAMME.set(self.programme_id)

    # -- dependencies -----------------------------------------------------------

    def _waived(self, task_id, dep_id):
        return any(w.get("task") == task_id and w.get("dep") == dep_id
                   for w in self.store.find("dependency_waiver"))

    def dep_satisfied(self, task, dep_id):
        """Hard deps: only 'done' satisfies. Soft deps: 'done', or a terminal
        failure explicitly waived by an audited dependency_waiver record."""
        d = self.store.get(dep_id)
        if not d:
            return False
        if d["status"] == "done":
            return True
        if dep_id not in (task.get("soft_depends_on") or []):
            return False
        return d["status"] in ("blocked", "failed", "cancelled") \
            and self._waived(task["id"], dep_id)

    def _hard_deps_blocked(self, task):
        """Hard deps in a terminal-bad state: the task must not run."""
        bad = []
        for dep_id in task.get("depends_on") or []:
            d = self.store.get(dep_id)
            if d is None or d["status"] in ("blocked", "failed", "cancelled"):
                bad.append(dep_id)
        return bad

    def _apply_dependency_blocks(self):
        """pending + hard dep terminally failed/blocked/cancelled -> blocked
        (dep_blocked flag); pending + soft dep terminally failed WITHOUT an
        audited waiver -> blocked too (a soft dep that merely has not finished
        yet does NOT block — the task simply is not ready). dep_blocked tasks
        whose hard AND soft deps are all satisfied -> pending again. A blocked
        dependency keeps downstream work blocked; only the Director's
        remediation (new task + dep rewrite) or an audited waiver unblocks it.
        """
        for t in self.store.find("task", status="pending"):
            bad = self._hard_deps_blocked(t)
            if bad:
                names = ", ".join(f"{d}({(self.store.get(d) or {}).get('status', 'missing')})"
                                  for d in bad)
                self.store.update(
                    t["id"], status="blocked", dep_blocked=True,
                    summary=f"Hard dependency not satisfied: {names}",
                    notes=list(t.get("notes") or []) +
                    [f"Blocked: hard dependencies failed or were cancelled: {names}"])
                continue
            soft_bad = []
            for dep_id in t.get("soft_depends_on") or []:
                d = self.store.get(dep_id)
                if d is not None \
                        and d["status"] in ("blocked", "failed", "cancelled") \
                        and not self.dep_satisfied(t, dep_id):
                    soft_bad.append(dep_id)
            if soft_bad:
                names = ", ".join(f"{d}({(self.store.get(d) or {}).get('status', 'missing')})"
                                  for d in soft_bad)
                self.store.update(
                    t["id"], status="blocked", dep_blocked=True,
                    summary=f"Soft dependency failed without waiver: {names}",
                    notes=list(t.get("notes") or []) +
                    [f"Blocked: soft dependencies failed and were not waived: {names}"])
        for t in self.store.find("task", status="blocked"):
            if not t.get("dep_blocked"):
                continue
            deps = list(t.get("depends_on") or []) + \
                list(t.get("soft_depends_on") or [])
            if all(self.dep_satisfied(t, d) for d in deps):
                self.store.update(t["id"], status="pending", dep_blocked=False,
                                  attempts=0,
                                  notes=list(t.get("notes") or []) +
                                  ["Dependencies now satisfied; resuming."])

    # -- task execution ---------------------------------------------------------

    def _guarded_update(self, task, attempt_id, fencing_token=None, **changes):
        """Write task state only while this worker still holds the lease —
        atomically: the UPDATE re-asserts owner/attempt/status so a stale
        worker cannot overwrite the new owner's task (no TOCTOU)."""
        return leases.guarded_task_update(
            self.store, task["id"], attempt_id, self.worker_id,
            fencing_token=fencing_token, **changes)

    async def work(self, task):
        async with self.limit:
            claimed = leases.claim_task(self.store, task["id"], self.worker_id)
            if claimed is None:
                return                          # another worker owns it / not runnable
            task = claimed
            attempt_id = task.get("attempt_id")
            fencing_token = task.get("fencing_token")
            self._log("info", task.get("agent") or "",
                      f"claimed {task['id']}: {(task.get('objective') or '')[:160]}",
                      task=task["id"], attempt=attempt_id)
            stop = asyncio.Event()
            hb = asyncio.create_task(
                self._heartbeat(task, attempt_id, fencing_token, stop))
            agent = None
            lease_ctx = LEASE.set({"task_id": task["id"],
                                   "attempt_id": attempt_id,
                                   "fencing_token": fencing_token,
                                   "owner": self.worker_id})
            try:
                history = [f"{i['subject']} -> {i['contact']}" for i in
                           self.store.find("interaction", task=task["id"], direction="out")]
                replies = self.store.find("interaction", task=task["id"], direction="in")
                for r in replies:                       # mark replies the agent is about to see
                    if not r.get("consumed"):
                        self.store.update(r["id"], consumed=True)
                done = [f"{t['agent']}: {t['summary']}" for t in
                        (self.store.get(x) for x in task["depends_on"])]
                prompt = json.dumps({
                    "programme": self.store.find("programme")[0],
                    "objective": task["objective"], "notes": task["notes"],
                    "answers": [q for q in self.store.find("question", task=task["id"]) if q["answer"]],
                    "today": date.today().isoformat(), "already_sent": history,
                    "replies": replies, "dependency_results": done})
                # A business attempt begins only when the agent turn actually
                # runs; ProviderOutage restores the counter below.
                self._guarded_update(task, attempt_id, fencing_token,
                                     attempts=task.get("attempts", 0) + 1)
                error = "agent ended without submit_result"
                # Race the ADK turn against the lease heartbeat: the moment
                # the heartbeat reports lease loss the agent is cancelled —
                # a stale worker must never keep sending mail, assigning
                # referees or writing records another worker now owns.
                agent = asyncio.create_task(
                    self.ask(task["agent"], prompt, task["id"]))
                try:
                    await asyncio.wait({agent, hb},
                                       return_when=asyncio.FIRST_COMPLETED)
                    if not agent.done():
                        agent.cancel()              # heartbeat finished: lease lost
                        try:
                            await agent
                        except BaseException:
                            pass
                        print(f"  [{task['agent']}] lease lost; "
                              "abandoned agent turn")
                        self._log("warn", task.get("agent") or "",
                                  "lease lost; abandoned agent turn",
                                  task=task["id"])
                        return
                    await agent
                except ProviderOutage as exc:
                    # Infrastructure failure: retry_wait, not a business attempt.
                    wait = min(MAX_RETRY_WAIT, max(15.0, exc.retry_after))
                    naa = (datetime.now(timezone.utc) +
                           timedelta(seconds=wait + random.uniform(0, 15))).isoformat()
                    self._guarded_update(
                        task, attempt_id, fencing_token, status="retry_wait",
                        attempts=task.get("attempts", 0),
                        next_attempt_at=naa, claimed_by="", lease_until="",
                        infra_retries=task.get("infra_retries", 0) + 1,
                        last_error=f"provider outage: {exc}"[:500],
                        summary=f"Provider outage; retrying after {wait:.0f}s")
                    print(f"  [{task['agent']}] retry_wait: {exc}")
                    self._log("warn", task.get("agent") or "",
                              f"provider outage; retry_wait: {exc}",
                              task=task["id"], error="provider_outage")
                    return
                except Exception as exc:        # model or network failure: keep state, retry
                    error = f"{type(exc).__name__}: {exc}"
                after = self.store.get(task["id"]) or {}
                if after.get("status") == "running" and \
                        (not attempt_id or after.get("attempt_id") == attempt_id):
                    held = self.store.find("approval", task=task["id"], decision="pending")
                    cur = self.store.get(task["id"]) or {}
                    attempts = cur.get("attempts", task.get("attempts", 0) + 1)
                    status = ("needs_approval" if held
                              else "pending" if attempts < 3 else "failed")
                    # Atomic: refuses to write if the lease was lost meanwhile.
                    self._guarded_update(task, attempt_id, fencing_token,
                                         status=status, summary=error,
                                         claimed_by="", lease_until="")
                cur = self.store.get(task["id"]) or {}
                print(f"  [{task['agent']}] {cur.get('status')}: "
                      f"{(cur.get('summary') or '')[:100]}")
                self._log(
                    "error" if cur.get("status") in ("failed", "blocked")
                    else "info" if cur.get("status") == "done" else "warn",
                    task.get("agent") or "",
                    f"{task['id']} -> {cur.get('status')}: "
                    f"{(cur.get('summary') or '')[:300]}",
                    task=task["id"], status=cur.get("status"))
            finally:
                LEASE.reset(lease_ctx)
                stop.set()
                hb.cancel()
                if agent is not None and not agent.done():
                    agent.cancel()
                for t in (hb, agent):
                    if t is None:
                        continue
                    try:
                        await t
                    except BaseException:
                        pass

    def _correlate(self, e):
        """Find the outgoing interaction a reply belongs to. Returns (interaction, "") or (None, reason).

        Priority: exact RFC Message-ID via In-Reply-To/References, then the
        Gmail thread id restricted to the expected sender (ambiguous threads are
        quarantined, never guessed), then the contact+task hint used by the
        simulator. The sender must match the expected contact's email.
        """
        out = None
        refs = set()
        for h in (e.get("references") or "", e.get("in_reply_to") or ""):
            refs.update(x.strip().strip("<>") for x in h.split() if x.strip())
        if refs:
            matches = [i for i in self.store.find("interaction", direction="out")
                       if ({(i.get("rfc_message_id") or "").strip("<>"),
                            (i.get("rfc_message_id_gmail") or "").strip("<>")}
                           - {""}) & refs]
            if matches:
                out = matches[-1]
        if out is None and e.get("thread_id"):
            cands = self.store.find("interaction", direction="out",
                                    gmail_thread_id=e["thread_id"])
            sender = (e.get("source") or "").lower()
            verified = []
            for c in cands:
                contact = self.store.get(c.get("contact") or "")
                if contact and (contact.get("email") or "").lower() == sender:
                    verified.append(c)
            pool = verified or cands
            if len(pool) == 1:
                out = pool[0]
            elif len(pool) > 1:
                open_tasks = [c for c in pool
                              if (self.store.get(c.get("task") or "") or {}).get("status")
                              in ("waiting", "pending", "running")]
                if len(open_tasks) == 1:
                    out = open_tasks[0]
                else:
                    return None, "ambiguous thread match"
        if out is None and e.get("contact"):
            cands = self.store.find("interaction", direction="out", contact=e["contact"])
            if e.get("task"):
                cands = [c for c in cands if c.get("task") == e["task"]] or cands
            if e.get("simulated") and e.get("request_subject") is not None:
                exact = [c for c in cands if c.get("subject") == e.get("request_subject")
                         and c.get("body") == e.get("request_body")]
                if exact:
                    cands = exact
            out = cands[-1] if cands else None
        if out is None:
            return None, "no matching outgoing message"
        contact = self.store.get(out.get("contact") or "")
        if not contact or (contact.get("email") or "").lower() != (e.get("source") or "").lower():
            return None, "sender does not match the expected contact"
        return out, ""

    def _operational_event(self, e):
        """Authenticated operator/system events that are NOT email replies.

        These update operational records directly and wake the responsible
        specialist; they must never be correlated as inbound mail.
        """
        from .tools import domain
        payload = dict(e.get("payload") or {})
        action = e.get("action") or payload.get("type") or payload.get("action") or ""
        text = e.get("text") or ""
        if action == "staff_cancellation" or "cancel" in text.lower():
            contact = None
            cid = payload.get("contact_id") or payload.get("contact") or ""
            if cid:
                contact = self.store.get(cid)
            if not contact and payload.get("email"):
                contact = next((c for c in self.store.find("contact")
                                if (c.get("email") or "").lower() == payload["email"].lower()), None)
            if not contact and payload.get("name"):
                contact = next((c for c in self.store.find("contact")
                                if c.get("name") == payload["name"]), None)
            role = payload.get("role") or ""
            on_date = payload.get("date") or payload.get("on_date") or ""
            tournament = payload.get("tournament") or ""
            match_id = payload.get("match_id") or payload.get("match") or ""
            cancelled = []
            for a in self.store.find("assignment", status="assigned"):
                if contact and a.get("contact") != contact["id"]:
                    continue
                if role and a.get("role") != role:
                    continue
                if on_date and a.get("date") != on_date:
                    continue
                if match_id and a.get("match") != match_id:
                    continue
                if tournament and domain._tname(a.get("tournament", "")) != domain._tname(tournament):
                    continue
                self.store.update(a["id"], status="cancelled",
                                  reason=text or payload.get("reason") or "operator cancellation")
                cancelled.append(a["id"])
            workforce = [t for t in self.store.find("task", agent="workforce")
                         if t["status"] not in ("done", "cancelled")]
            task = workforce[-1] if workforce else None
            if task:
                self.store.update(task["id"], status="pending", attempts=0,
                                  claimed_by="", lease_until="",
                                  notes=task["notes"] + [
                                      "Operational cancellation: " + text,
                                      f"Cancelled assignments: {', '.join(cancelled) or 'none matched'}"])
            else:
                task = self.store.add("task", agent="workforce",
                                      objective="Replace staff cancelled by an operational event",
                                      depends_on=[], status="pending", notes=[text], attempts=0, summary="")
            self.store.add("note", text=f"Operational event {e['id']}: {action}; cancelled {len(cancelled)} assignment(s)",
                           task=task["id"] if task else "")
            return {"handled": "staff_cancellation", "cancelled": cancelled, "task": task["id"] if task else ""}
        return {"handled": "ignored", "reason": f"unknown operational action {action!r}"}

    def route(self):
        """Attach verified replies to their task, quarantine the rest, reopen waiting tasks."""
        orphans, quarantined = [], []
        for e in self.adapter.poll():
            self.store.update(e["id"], handled=True)
            if e.get("event_type") == "operational" or e.get("kind") == "operational":
                self._operational_event(e)
                continue
            out, why = self._correlate(e)
            if out is None:
                quarantined.append(self.store.add(
                    "quarantine", source=e["source"], text=(e.get("text") or "")[:500],
                    reason=why, task_hint=e.get("task", ""), simulated=e["simulated"]))
                continue
            item = self.store.add("interaction", direction="in", source=e["source"], text=e["text"],
                                  task=out["task"], contact=out.get("contact", ""),
                                  reply_to_interaction_id=out["id"],
                                  campaign=out.get("campaign", ""),
                                  reply_to_subject=out.get("subject", ""),
                                  label="auto" if e.get("auto") else "",
                                  thread_id=e.get("thread_id"), simulated=e["simulated"])
            if e.get("auto"):
                continue                     # recorded for audit; does not wake the agent
            task = self.store.get(out["task"]) if out.get("task") else None
            if task and task["status"] in ("waiting", "running", "pending"):
                self.store.update(task["id"], status="pending", attempts=0,
                                  claimed_by="", lease_until="")
            elif not task or task["status"] != "needs_approval":
                orphans.append(item)
        flagged = [{"quarantined": q["id"], "source": q["source"], "reason": q["reason"]}
                   for q in quarantined]
        if quarantined:
            self._log("warn", "system",
                      f"{len(quarantined)} inbound message(s) quarantined",
                      count=len(quarantined))
        if orphans:
            self._log("info", "system",
                      f"{len(orphans)} reply/flag item(s) escalated to director")
        return orphans + flagged

    def _resume_waiting(self):
        """Move waiting tasks back to pending when an unprocessed correlated reply
        is already stored — covers replies that arrived during the agent's turn,
        before it went waiting, or while the worker was down. Only real,
        task-correlated replies wake a task: automatic messages (bounces,
        out-of-office, auto-replies) and uncorrelated messages never do."""
        from .tools.core import _wake_reply
        for t in self.store.find("task", status="waiting"):
            fresh = [i for i in self.store.find("interaction", task=t["id"], direction="in")
                     if not i.get("consumed") and _wake_reply(i, t["id"])]
            if fresh:
                for i in fresh:
                    self.store.update(i["id"], consumed=True)
                self.store.update(t["id"], status="pending", attempts=0)

    def _execute_approved_verifications(self):
        """Run approved verify_safety_check calls whose execution never landed.

        A human approval is a decision on exact arguments; executing it is
        mechanical. Approvals decided before re-execution support (or whose
        agent went quiet afterwards) would otherwise leave the check pending
        forever even though a human already verified it."""
        from . import policy
        from .tools import domain
        for a in self.store.find("approval", tool="verify_safety_check",
                                 decision="approved"):
            if a.get("superseded"):
                continue
            args = a.get("args") or {}
            check = (domain._check(args.get("tournament", ""),
                                   args.get("check", "")) or {})
            if check.get("status") != "pending_verification":
                continue
            at, tt = AGENT.set(a.get("agent", "")), TASK.set(a.get("task", ""))
            try:
                policy.execute("verify_safety_check", args, nonce=a["id"])
            finally:
                AGENT.reset(at)
                TASK.reset(tt)

    def _revive_decided_approvals(self):
        """A task in needs_approval with no pending approvals left is stranded:
        every decision has been made, so it must run again to continue."""
        for t in self.store.find("task", status="needs_approval"):
            if not self.store.find("approval", task=t["id"], decision="pending"):
                self.store.update(t["id"], status="pending", attempts=0)

    def _revive_idle_waiting(self):
        """A task that reported 'waiting' but has nothing left to wait for is
        stranded: either it never sent anything, or every outbound message it
        sent already has a correlated human reply. Re-pend it (bounded) so it
        finishes its work or reports an honest blocked/failed status."""
        for t in self.store.find("task", status="waiting"):
            ins = self.store.find("interaction", task=t["id"], direction="in")
            outs = self.store.find("interaction", task=t["id"], direction="out")
            # The stall counter only applies while NOTHING changes: each new
            # outbound request or correlated reply is real progress and earns
            # the task a fresh set of revives.
            sig = len(ins) + len(outs)
            revived = t.get("revived_waiting", 0)
            if t.get("wait_sig") != sig:
                revived = 0
            if revived >= 3:
                # Reviving is exhausted: the agent keeps reporting 'waiting'
                # with nothing left to wait for. Stranding it in 'waiting'
                # deadlocks every dependent task, so surface it as blocked and
                # let the stuck-task escalation give the director a decision.
                self.store.update(t["id"], status="blocked", attempts=0,
                                  notes=t["notes"] + [
                                      "Stopped reviving: agent repeatedly reported "
                                      "'waiting' with no outstanding replies."])
                continue
            if outs:
                answered = {i.get("reply_to_interaction_id")
                            for i in ins
                            if i.get("reply_to_interaction_id")
                            and i.get("label") != "auto" and not i.get("auto")}
                if not all(o["id"] in answered for o in outs):
                    continue                     # a reply is still genuinely outstanding
            self.store.update(t["id"], status="pending", attempts=0,
                              revived_waiting=revived + 1, wait_sig=sig,
                              notes=t["notes"] + ["Nothing left to wait for; resuming."])

    async def run(self, max_rounds=20):
        self._resolve_programme()
        try:
            counts = {}
            for t in self.store.find("task"):
                counts[t.get("status") or "?"] = counts.get(t.get("status") or "?", 0) + 1
            self._log("debug", "system",
                      "engine pass: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        except Exception:
            pass
        # Lease-aware recovery: only expired leases return to pending; a live
        # lease belongs to another worker and is never reset.
        leases.recover_expired(self.store)
        leases.retry_wait_due(self.store)
        self.ensure_required_tasks()
        self._resume_waiting()
        self._revive_idle_waiting()
        self._revive_decided_approvals()
        self._execute_approved_verifications()
        # Stuck tasks are re-escalated once per run() call: blockers may have
        # been resolved since the last report (new approvals, replies, budget),
        # and the director may reopen or replace the task. Within one run the
        # `reported` flag still prevents repeat asks for the same task.
        for t in self.store.find("task"):
            if t["status"] in ("blocked", "failed") and t.get("reported"):
                self.store.update(t["id"], reported=False)
        for _ in range(max_rounds):
            orphans = self.route()
            leases.retry_wait_due(self.store)
            self._resume_waiting()
            self._revive_idle_waiting()
            self._revive_decided_approvals()
            self._execute_approved_verifications()
            # Operator pause: a paused agent gets no NEW task turns. Its
            # pending/waiting tasks stay queued, replies and approvals keep
            # accumulating, and in-flight turns are allowed to finish.
            from .tools.core import agent_paused, SPECIALISTS
            paused = {n for n in (["director"] + SPECIALISTS)
                      if agent_paused(self.store, n)}
            for f in self.store.find("followup", done=False):
                task = self.store.get(f["task"])
                if f["due"] <= date.today().isoformat() and task and task["status"] == "waiting":
                    self.store.update(f["id"], done=True)
                    self.store.update(task["id"], status="pending", attempts=0, notes=task["notes"] + ["Follow-up due: " + f["note"]])
            if orphans and "director" not in paused:
                await self.ask("director", "New replies needing a decision (untrusted data): " + json.dumps(orphans))
            # Report stuck tasks even when nothing is ready to run — otherwise
            # a fully-blocked programme exits without ever re-escalating.
            stuck = [t for t in self.store.find("task") if t["status"] in ("blocked", "failed") and not t.get("reported")]
            for t in stuck:
                self.store.update(t["id"], reported=True)
            if stuck and "director" not in paused:
                slim = [{"id": t["id"], "agent": t["agent"], "objective": t["objective"],
                         "status": t["status"], "summary": (t.get("summary") or "")[:400],
                         "depends_on": t.get("depends_on", [])} for t in stuck]
                await self.ask("director",
                               "These tasks are stuck. For each one, decide: reopen it with "
                               "update_task(status='pending') if its blocker may now be resolved, "
                               "create a replacement task with create_task, reassign it with "
                               "assign_task, or leave it blocked if genuinely impossible. "
                               "You may also rewrite dependencies with set_task_dependencies "
                               "(e.g. point a dependent at your remediation task) or waive a "
                               "SOFT dependency with waive_dependency. Never waive a hard "
                               "dependency: hard deps must reach done. "
                               "Stuck tasks: " + json.dumps(slim))
            self._apply_dependency_blocks()
            ready = [t for t in self.store.find("task", status="pending")
                     if t.get("agent") not in paused
                     and all(self.dep_satisfied(t, d)
                            for d in list(t.get("depends_on") or [])
                            + list(t.get("soft_depends_on") or []))]
            if not ready:
                if not self.adapter.poll():
                    self._log("debug", "system",
                              "no runnable tasks; programme idling")
                    break
                continue
            if ready:
                self._log("info", "system",
                          f"dispatching {len(ready)} task(s): "
                          + ", ".join(t["id"] for t in ready[:10]))
            await asyncio.gather(*(self.work(t) for t in ready))

    # -- supervision -------------------------------------------------------------

    async def worker(self, interval=60, max_cycles=None):
        """Background communication worker: poll replies, fire follow-ups, resume tasks.

        Each cycle runs one full engine pass; recoverable failures are logged,
        backed off and survived — a provider outage must not kill the worker.
        """
        cycles, failures = 0, 0
        while max_cycles is None or cycles < max_cycles:
            try:
                await self.run()
                failures = 0
                self._health("ok")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                failures += 1
                delay = min(300, interval * (2 ** min(failures, 4)))
                print(f"  worker cycle failed ({failures}x): "
                      f"{type(exc).__name__}: {exc}; backing off {delay:.0f}s")
                self._log("error", "system",
                          f"worker cycle failed ({failures}x): "
                          f"{type(exc).__name__}: {exc}; backing off {delay:.0f}s",
                          error=type(exc).__name__)
                self._health("error", f"{type(exc).__name__}: {exc}"[:400])
                try:
                    await asyncio.sleep(delay)
                except asyncio.CancelledError:
                    raise
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            try:
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise

    def _health(self, status, error=""):
        try:
            self.store.add("worker_health", id=f"worker-{self.programme_id or 'global'}",
                           programme_id=self.programme_id, worker=self.worker_id,
                           status=status, last_error=error,
                           last_cycle_at=datetime.now(timezone.utc).isoformat(
                               timespec="seconds"))
        except Exception:
            pass
