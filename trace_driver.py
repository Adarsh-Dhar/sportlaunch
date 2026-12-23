"""Trace driver: runs the simulated demo and records every agent request and
response to JSONL so the run can be audited like an API log.

Usage: ./.venv/bin/python trace_driver.py [db_path] [programme_id]

Outputs (next to the db path, or /tmp):
  <tag>-turns.jsonl  - one record per agent turn: {agent, task, request, reply}
  <tag>-tools.jsonl  - one record per tool call: {agent, task, tool, args, result}
  <tag>-events.jsonl - approval/question/driver decisions
"""
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, "/Users/adarsh/Documents/sportlaunch-forgehacks")
os.chdir("/Users/adarsh/Documents/sportlaunch-forgehacks")

from sportlaunch.store import Store
from sportlaunch.adapters import Simulator
from sportlaunch.engine import Engine
from sportlaunch import policy
from sportlaunch.runtime import PROGRAMME, AGENT, TASK

DB = sys.argv[1] if len(sys.argv) > 1 else None
PID = sys.argv[2] if len(sys.argv) > 2 else None
GOAL = "Organise one Under-16 football tournament in Mumbai"
BUDGET = 500000

TAG = os.path.basename(DB or "default").replace(".db", "") if DB else "default"
OUT = f"/tmp/trace-{TAG}"
os.makedirs(OUT, exist_ok=True)
TURN_LOG = open(f"{OUT}-turns.jsonl", "a")
TOOL_LOG = open(f"{OUT}-tools.jsonl", "a")
EVT_LOG = open(f"{OUT}-events.jsonl", "a")


def ev(kind, **kw):
    EVT_LOG.write(json.dumps({"t": time.time(), "kind": kind, **kw}, default=str) + "\n")
    EVT_LOG.flush()


store = Store(DB)
engine = Engine(store, Simulator(store), programme_id=PID)

# --- trace hooks -----------------------------------------------------------
_orig_ask = engine.ask


async def traced_ask(name, prompt, task_id=""):
    t0 = time.time()
    reply = await _orig_ask(name, prompt, task_id)
    TURN_LOG.write(json.dumps({
        "t": t0, "agent": name, "task": task_id,
        "request": prompt, "reply": reply,
        "seconds": round(time.time() - t0, 1),
    }, default=str) + "\n")
    TURN_LOG.flush()
    return reply


engine.ask = traced_ask

_orig_execute = policy.execute


def traced_execute(name, args, nonce=""):
    result = _orig_execute(name, args, nonce=nonce)
    TOOL_LOG.write(json.dumps({
        "t": time.time(), "agent": AGENT.get(), "task": TASK.get(),
        "tool": name, "args": args,
        "status": (result or {}).get("status"),
        "data": (result or {}).get("data"),
        "error": (result or {}).get("error"),
    }, default=str) + "\n")
    TOOL_LOG.flush()
    return result


# policy.execute is looked up as policy.execute at call sites inside policy._guarded
policy.execute = traced_execute

# --- human operator helpers (same as demo_driver) ---------------------------

def context_answer(q):
    teams = store.find("team")
    matches = store.find("match")
    tournaments = sorted({t.get("tournament") for t in teams + matches if t.get("tournament")})
    names = [t["name"] for t in teams]
    guardians = [c for c in store.find("contact") if c.get("role") == "guardian"]
    contacts = store.find("contact")
    text = q.get("text", "")
    parts = []
    if tournaments:
        parts.append(f"Tournament: {', '.join(tournaments)}.")
    if names:
        parts.append(f"Teams: {', '.join(names)}.")
    if guardians:
        g = guardians[0]
        parts.append(f"Guardian contact: {g['id']} ({g.get('name')}, {g.get('email')}).")
    elif contacts:
        c = contacts[0]
        parts.append(f"Use contact {c['id']} ({c.get('name')}, {c.get('email')}).")
    if "weather" in text.lower() or "forecast" in text.lower():
        parts.append("Proceed; recheck weather inside the reliable window before sign-off.")
    parts.append("Proceed with the recommended option using the records above.")
    return " ".join(parts)


def answer_questions():
    n = 0
    for q in store.find("question"):
        if q.get("answer"):
            continue
        text = context_answer(q)
        store.update(q["id"], answer=text)
        task = store.get(q["task"]) if q.get("task") else None
        if task and task["status"] in ("waiting", "blocked", "pending"):
            store.update(task["id"], status="pending", attempts=0,
                         notes=task["notes"] + [f"{q['text']} -> {text}"])
        n += 1
        ev("answer", question=q["id"], text=text[:200])
        print(f"  ANSWER {q['id']}: {text[:140]}")
    return n


def approve_pending():
    n = 0
    for a in store.find("approval", decision="pending"):
        try:
            policy.decide(a["id"], True)
            n += 1
            ev("approve", approval=a["id"], tier=a["tier"], tool=a["tool"],
               args=a.get("args"))
            print(f"  APPROVE {a['id']} R{a['tier']} {a['tool']} {json.dumps(a.get('args'))[:120]}")
        except Exception as exc:
            print(f"  APPROVE-FAIL {a['id']}: {exc}")
    return n


def snapshot():
    return sorted((t["agent"], t["status"]) for t in store.find("task"))


async def main():
    if PID:
        print("=== RESUME ===", PID)
        prog = (store.find("programme") or [{}])[0]
        try:
            await engine.ask(
                "director",
                "Review the current programme state and existing tasks. "
                f"Goal: {prog.get('goal', GOAL)}\n"
                f"Total budget INR {prog.get('budget', BUDGET)}. "
                "Create any missing specialist tasks needed to complete the goal. "
                "For every blocked or failed task, reopen it with update_task "
                "(status='pending') if its blocker may now be resolved, or create "
                "a replacement task; do not leave recoverable work blocked. "
                "Never cancel a task to close it out: cancellation is only for work that is "
                "genuinely impossible or superseded, and a cancelled task's completion is never "
                "verified. Check get_programme_state before deciding a task's work is complete. "
                "Do not duplicate tasks that already exist or are done.")
        except Exception as exc:
            print(f"  director planning failed: {exc}")
        try:
            await engine.run()
        except Exception as exc:
            print(f"  engine round failed: {exc}")
    else:
        print("=== START ===")
        await engine.start(GOAL, BUDGET)
    if engine.programme_id:
        PROGRAMME.set(engine.programme_id)
        ev("start", programme=engine.programme_id, db=DB)

    stable = 0
    last = None
    for i in range(40):
        approve_pending()
        answer_questions()
        try:
            await engine.run()
        except Exception as exc:
            print(f"  engine round failed: {exc}")
        approve_pending()
        answer_questions()

        tasks = store.find("task")
        open_q = [q for q in store.find("question") if not q.get("answer")]
        pending_a = store.find("approval", decision="pending")
        active = [t for t in tasks if t["status"] in ("pending", "running", "needs_approval")]
        waiting_with_mail = [t for t in tasks if t["status"] == "waiting"
                             and engine.adapter.poll()]
        snap = snapshot()
        print(f"--- round {i}: active={len(active)} approvals={len(pending_a)} questions={len(open_q)}")
        for t in tasks:
            print(f"    {t['agent']:12} {t['status']:15} {t['summary'][:80]}")
        ev("round", i=i, active=len(active), approvals=len(pending_a),
           questions=len(open_q), tasks=snap)
        if not active and not pending_a and not open_q and not waiting_with_mail:
            break
        if snap == last:
            stable += 1
            if stable >= 3:
                break
        else:
            stable = 0
        last = snap

    print("=== FINAL ===")
    for t in store.find("task"):
        print(f"{t['agent']:12} {t['status']:15} {t['objective'][:70]}")
        if t.get("summary"):
            print(f"{'':12} -> {t['summary'][:200]}")
    ev("final", tasks=snapshot())


asyncio.run(main())
