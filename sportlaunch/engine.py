"""Durable task engine and event router. Specialists never call each other."""
import asyncio, json, os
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
        """One fresh ADK session per turn; all memory comes from the database."""
        AGENT.set(name)
        TASK.set(task_id)
        RT.calls[task_id] = 0
        runner = InMemoryRunner(agent=agents.build(name, self.model), app_name="sportlaunch")
        session = await runner.session_service.create_session(app_name="sportlaunch", user_id="local")
        message = types.Content(role="user", parts=[types.Part(text=prompt)])
        async for _ in runner.run_async(user_id="local", session_id=session.id, new_message=message,
                                        run_config=RunConfig(max_llm_calls=20)):
            pass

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

    def route(self):
        """Attach replies to their task and reopen it. Returns replies with no open task."""
        orphans = []
        for e in self.adapter.poll():
            item = self.store.add("interaction", direction="in", source=e["source"], text=e["text"],
                                  task=e["task"], contact=e.get("contact", ""), simulated=e["simulated"])
            self.store.update(e["id"], handled=True)
            task = self.store.get(e["task"]) if e["task"] else None
            if task and task["status"] in ("waiting", "running", "pending"):
                self.store.update(task["id"], status="pending", attempts=0)
            elif not task or task["status"] != "needs_approval":
                orphans.append(item)
        return orphans

    async def run(self, max_rounds=20):
        for task in self.store.find("task", status="running"):     # recover after a crash
            self.store.update(task["id"], status="pending")
        for _ in range(max_rounds):
            orphans = self.route()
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
