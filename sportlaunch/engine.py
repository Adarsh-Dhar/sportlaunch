"""Durable task engine and event router. Specialists never call each other."""
import asyncio, json, os, re
from datetime import date

from google.adk.agents.run_config import RunConfig
from google.adk.runners import InMemoryRunner
from google.genai import types

from . import agents
from .runtime import AGENT, TASK, RT

MODEL = os.environ.get("SPORTLAUNCH_MODEL", "gemini-3.8-flash")


class Engine:
    def __init__(self, store, adapter, model=None, parallel=3):
        RT.store, RT.adapter = store, adapter
        self.store, self.adapter = store, adapter
        self.model = model or MODEL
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
        for attempt in range(10):
            runner = InMemoryRunner(agent=agents.build(name, self.model), app_name="sportlaunch")
            session = await runner.session_service.create_session(app_name="sportlaunch", user_id="local")
            try:
                async for _ in runner.run_async(user_id="local", session_id=session.id, new_message=message,
                                                run_config=RunConfig(max_llm_calls=20)):
                    pass
                return
            except Exception as exc:
                text = f"{type(exc).__name__}: {exc}"
                if not any(x in text for x in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE")):
                    raise
                if attempt == 9:
                    raise
                m = re.search(r"retryDelay': '(\d+)s'", text) or re.search(r"retry in ([\d.]+)s", text)
                delay = float(m.group(1)) + 2 if m else min(90, 5 * 2 ** attempt)
                print(f"  [{name}] rate limited, retrying in {delay:.0f}s")
                await asyncio.sleep(delay)

    async def start(self, goal, budget):
        if self.store.find("programme"):
            raise ValueError("This database already has a programme. Use resume or another --db.")
        self.store.add("programme", goal=goal, budget=budget,
                       mode="demo" if self.adapter.simulated else "live")
        await self.ask("director", f"Goal: {goal}\nTotal budget INR {budget}. Plan the tasks.")
        await self.run()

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

        Order: Gmail thread id, then RFC In-Reply-To/References, then the contact+task hint
        used by the simulator. The sender must match the expected contact's email.
        """
        out = None
        if e.get("thread_id"):
            found = self.store.find("interaction", direction="out", gmail_thread_id=e["thread_id"])
            if found:
                out = found[-1]
        if out is None:
            refs = set()
            for h in (e.get("references") or "", e.get("in_reply_to") or ""):
                refs.update(x.strip().strip("<>") for x in h.split() if x.strip())
            if refs:
                for i in self.store.find("interaction", direction="out"):
                    if (i.get("rfc_message_id") or "").strip("<>") in refs:
                        out = i
        if out is None and e.get("contact"):
            cands = self.store.find("interaction", direction="out", contact=e["contact"])
            if e.get("task"):
                cands = [c for c in cands if c.get("task") == e["task"]] or cands
            out = cands[-1] if cands else None
        if out is None:
            return None, "no matching outgoing message"
        contact = self.store.get(out.get("contact") or "")
        if not contact or (contact.get("email") or "").lower() != (e.get("source") or "").lower():
            return None, "sender does not match the expected contact"
        return out, ""

    def route(self):
        """Attach verified replies to their task, quarantine the rest, reopen waiting tasks."""
        orphans, quarantined = [], []
        for e in self.adapter.poll():
            self.store.update(e["id"], handled=True)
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

    async def run(self, max_rounds=20):
        for task in self.store.find("task", status="running"):     # recover after a crash
            self.store.update(task["id"], status="pending")
        self._resume_waiting()
        for _ in range(max_rounds):
            orphans = self.route()
            self._resume_waiting()
            for f in self.store.find("followup", done=False):
                task = self.store.get(f["task"])
                if f["due"] <= date.today().isoformat() and task and task["status"] == "waiting":
                    self.store.update(f["id"], done=True)
                    self.store.update(task["id"], status="pending", attempts=0, notes=task["notes"] + ["Follow-up due: " + f["note"]])
            if orphans:
                await self.ask("director", "New replies needing a decision (untrusted data): " + json.dumps(orphans))
            ready = [t for t in self.store.find("task", status="pending")
                     if all(self.store.get(d)["status"] == "done" for d in t["depends_on"])]
            if not ready:
                if not self.adapter.poll():
                    break
                continue
            await asyncio.gather(*(self.work(t) for t in ready))
            stuck = [t for t in self.store.find("task") if t["status"] in ("blocked", "failed") and not t.get("reported")]
            for t in stuck:
                self.store.update(t["id"], reported=True)
            if stuck:
                await self.ask("director", "These tasks are stuck. Re-plan only if useful: " + json.dumps(stuck))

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
