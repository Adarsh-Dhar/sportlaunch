"""Durable task engine and event router. Specialists never call each other."""
import asyncio, itertools, json, os, re, time
from datetime import date

from google.adk.agents.run_config import RunConfig
from google.adk.models.google_llm import Gemini
from google.adk.runners import InMemoryRunner
from google.genai import types

from . import agents
from .runtime import AGENT, PROGRAMME, TASK, RT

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
# A single agent turn is bounded: free-tier calls can hang or stall, and an
# unbounded wait would freeze the whole programme.
TURN_TIMEOUT = float(os.environ.get("SPORTLAUNCH_TURN_TIMEOUT", "360"))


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


class Engine:
    def __init__(self, store, adapter, model=None, parallel=3, programme_id=None):
        RT.store, RT.adapter = store, adapter
        PROGRAMME.set(programme_id)
        self.store, self.adapter = store, adapter
        self.programme_id = programme_id
        self.models = _as_model_list(model)
        self.model = self.models[0]      # kept for callers/tests that inspect it
        self._model_cycle = itertools.cycle(self.models)
        self.limit = asyncio.Semaphore(parallel)

    async def ask(self, name, prompt, task_id=""):
        """One fresh ADK session per turn; all memory comes from the database.

        Free-tier Gemini quotas (e.g. 15 req/min) are tiny, so rate-limit
        errors are retried with backoff instead of failing the task.
        """
        AGENT.set(name)
        TASK.set(task_id)
        RT.calls[task_id] = 0
        message = types.Content(role="user", parts=[types.Part(text=prompt)])
        reply = ""
        for attempt in range(10):
            # Rotate per attempt: concurrent tasks spread across models, and a
            # 429 retry automatically lands on the next model's quota.
            model = next(self._model_cycle)
            llm = model if not isinstance(model, str) else PacedGemini(model=model)
            runner = InMemoryRunner(agent=agents.build(name, llm), app_name="sportlaunch")
            session = await runner.session_service.create_session(app_name="sportlaunch", user_id="local")
            try:
                async with asyncio.timeout(TURN_TIMEOUT):
                    async for event in runner.run_async(user_id="local", session_id=session.id, new_message=message,
                                                         run_config=RunConfig(max_llm_calls=20)):
                        if event.content and event.content.parts:
                            text = "".join(p.text for p in event.content.parts if getattr(p, "text", None))
                            if text:
                                reply = text
                return reply
            except Exception as exc:
                text = f"{type(exc).__name__}: {exc}"
                # Retry transient provider/transport failures: quota errors,
                # overloads and dropped connections. Deterministic errors
                # (bad request, tool errors) still fail fast.
                retryable = ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE",
                             "500", "INTERNAL", "DEADLINE", "TimeoutError",
                             "ReadError", "ConnectError", "ConnectTimeout",
                             "ReadTimeout", "RemoteProtocolError", "CancelledError")
                if not any(x in text for x in retryable):
                    raise
                if attempt == 9:
                    raise
                m = re.search(r"retryDelay': '(\d+)s'", text) or re.search(r"retry in ([\d.]+)s", text)
                raw = float(m.group(1)) + 2 if m else 5 * 2 ** attempt
                delay = min(90, raw)
                print(f"  [{name}] rate limited, retrying in {delay:.0f}s")
                await asyncio.sleep(delay)

    async def start(self, goal, budget, tenant_id=None):
        """Create a new programme in the shared database and run it."""
        prog = self.store.add("programme", goal=goal, budget=budget,
                              mode="demo" if self.adapter.simulated else "live",
                              tenant_id=tenant_id)
        self.programme_id = prog["id"]
        PROGRAMME.set(self.programme_id)
        await self.ask("director", f"Goal: {goal}\nTotal budget INR {budget}. Plan the tasks.")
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

    async def work(self, task):
        async with self.limit:
            history = [f"{i['subject']} -> {i['contact']}" for i in self.store.find("interaction", task=task["id"], direction="out")]
            replies = self.store.find("interaction", task=task["id"], direction="in")
            for r in replies:                       # mark replies the agent is about to see
                if not r.get("consumed"):
                    self.store.update(r["id"], consumed=True)
            done = [f"{t['agent']}: {t['summary']}" for t in (self.store.get(x) for x in task["depends_on"])]
            prompt = json.dumps({"programme": self.store.find("programme")[0], "objective": task["objective"],
                                 "notes": task["notes"],
                                 "answers": [q for q in self.store.find("question", task=task["id"]) if q["answer"]],
                                 "today": date.today().isoformat(), "already_sent": history, "replies": replies,
                                 "dependency_results": done})
            self.store.update(task["id"], status="running", attempts=task["attempts"] + 1)
            error = "agent ended without submit_result"
            try:
                await self.ask(task["agent"], prompt, task["id"])
            except Exception as exc:        # model or network failure: keep state, retry
                error = f"{type(exc).__name__}: {exc}"
            after = self.store.get(task["id"])
            if after["status"] == "running":
                held = self.store.find("approval", task=task["id"], decision="pending")
                status = "needs_approval" if held else "pending" if after["attempts"] < 3 else "failed"
                self.store.update(task["id"], status=status, summary=error)
            print(f"  [{task['agent']}] {self.store.get(task['id'])['status']}: {self.store.get(task['id'])['summary'][:100]}")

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
                self.store.update(task["id"], status="pending", attempts=0)
            elif not task or task["status"] != "needs_approval":
                orphans.append(item)
        flagged = [{"quarantined": q["id"], "source": q["source"], "reason": q["reason"]}
                   for q in quarantined]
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
            if t.get("revived_waiting", 0) >= 3:
                # Reviving is exhausted: the agent keeps reporting 'waiting'
                # with nothing left to wait for. Stranding it in 'waiting'
                # deadlocks every dependent task, so surface it as blocked and
                # let the stuck-task escalation give the director a decision.
                self.store.update(t["id"], status="blocked", attempts=0,
                                  notes=t["notes"] + [
                                      "Stopped reviving: agent repeatedly reported "
                                      "'waiting' with no outstanding replies."])
                continue
            outs = self.store.find("interaction", task=t["id"], direction="out")
            if outs:
                answered = {i.get("reply_to_interaction_id")
                            for i in self.store.find("interaction", task=t["id"], direction="in")
                            if i.get("reply_to_interaction_id")
                            and i.get("label") != "auto" and not i.get("auto")}
                if not all(o["id"] in answered for o in outs):
                    continue                     # a reply is still genuinely outstanding
            self.store.update(t["id"], status="pending", attempts=0,
                              revived_waiting=t.get("revived_waiting", 0) + 1,
                              notes=t["notes"] + ["Nothing left to wait for; resuming."])

    async def run(self, max_rounds=20):
        self._resolve_programme()
        for task in self.store.find("task", status="running"):     # recover after a crash
            self.store.update(task["id"], status="pending")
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
            self._resume_waiting()
            self._revive_idle_waiting()
            self._revive_decided_approvals()
            self._execute_approved_verifications()
            for f in self.store.find("followup", done=False):
                task = self.store.get(f["task"])
                if f["due"] <= date.today().isoformat() and task and task["status"] == "waiting":
                    self.store.update(f["id"], done=True)
                    self.store.update(task["id"], status="pending", attempts=0, notes=task["notes"] + ["Follow-up due: " + f["note"]])
            if orphans:
                await self.ask("director", "New replies needing a decision (untrusted data): " + json.dumps(orphans))
            # Report stuck tasks even when nothing is ready to run — otherwise
            # a fully-blocked programme exits without ever re-escalating.
            stuck = [t for t in self.store.find("task") if t["status"] in ("blocked", "failed") and not t.get("reported")]
            for t in stuck:
                self.store.update(t["id"], reported=True)
            if stuck:
                slim = [{"id": t["id"], "agent": t["agent"], "objective": t["objective"],
                         "status": t["status"], "summary": (t.get("summary") or "")[:400],
                         "depends_on": t.get("depends_on", [])} for t in stuck]
                await self.ask("director",
                               "These tasks are stuck. For each one, decide: reopen it with "
                               "update_task(status='pending') if its blocker may now be resolved, "
                               "create a replacement task with create_task, reassign it with "
                               "assign_task, or leave it blocked if genuinely impossible. "
                               "Stuck tasks: " + json.dumps(slim))
            def dep_satisfied(dep_id):
                d = self.store.get(dep_id)
                if not d:
                    return False
                if d["status"] == "done":
                    return True
                # A dependency that failed and was already escalated to the
                # director no longer blocks its dependents: follow-up tasks are
                # usually the remediation for exactly that failure. Without
                # this, a task depending on a blocked task deadlocks forever.
                return (d["status"] in ("blocked", "failed", "cancelled")
                        and bool(d.get("reported")))
            ready = [t for t in self.store.find("task", status="pending")
                     if all(dep_satisfied(d) for d in t["depends_on"])]
            if not ready:
                if not self.adapter.poll():
                    break
                continue
            await asyncio.gather(*(self.work(t) for t in ready))

    async def worker(self, interval=60, max_cycles=None):
        """Background communication worker: poll replies, fire follow-ups, resume tasks.

        Each cycle runs one full engine pass; when nothing is pending it sleeps.
        """
        cycles = 0
        while max_cycles is None or cycles < max_cycles:
            await self.run()
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break
            await asyncio.sleep(interval)
