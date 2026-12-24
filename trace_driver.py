"""Trace driver: runs the simulated demo and records every agent request and
response to JSONL so the run can be audited like an API log.

Modes mirror demo_driver.py:
  --mode manual    operator reviews and decides each approval/question
  --mode scripted  deterministic fixtures; decisions labelled SIMULATED

Usage: python trace_driver.py [--db PATH] [--programme ID] [--mode manual|scripted]
Outputs <tag>-{turns,tools,events}.jsonl under --out (default /tmp).
"""
import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sportlaunch.store import Store
from sportlaunch.adapters import Simulator
from sportlaunch.engine import Engine
from sportlaunch import policy
from sportlaunch.runtime import PROGRAMME, AGENT, TASK

parser = argparse.ArgumentParser()
parser.add_argument("--db", default=None)
parser.add_argument("--programme", default=None)
parser.add_argument("--mode", choices=["manual", "scripted"], default="manual")
parser.add_argument("--goal", default="Organise one Under-16 football tournament in Mumbai")
parser.add_argument("--budget", type=float, default=500000)
parser.add_argument("--out", default="/tmp")
args = parser.parse_args()

MODE = args.mode
TAG = os.path.basename(args.db or "default").replace(".db", "") if args.db else "default"
OUT = args.out
os.makedirs(OUT, exist_ok=True)
TURN_LOG = open(f"{OUT}/trace-{TAG}-turns.jsonl", "a")
TOOL_LOG = open(f"{OUT}/trace-{TAG}-tools.jsonl", "a")
EVT_LOG = open(f"{OUT}/trace-{TAG}-events.jsonl", "a")


def ev(kind, **kw):
    EVT_LOG.write(json.dumps({"t": time.time(), "kind": kind, **kw},
                             default=str) + "\n")
    EVT_LOG.flush()


store = Store(args.db)
engine = Engine(store, Simulator(store), programme_id=args.programme)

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


def traced_execute(name, args_, nonce=""):
    result = _orig_execute(name, args_, nonce=nonce)
    TOOL_LOG.write(json.dumps({
        "t": time.time(), "agent": AGENT.get(), "task": TASK.get(),
        "tool": name, "args": args_,
        "status": (result or {}).get("status"),
        "data": (result or {}).get("data"),
        "error": (result or {}).get("error"),
    }, default=str) + "\n")
    TOOL_LOG.flush()
    return result


policy.execute = traced_execute


def context_answer(q):
    teams = store.find("team")
    matches = store.find("match")
    tournaments = sorted({t.get("tournament") for t in teams + matches
                          if t.get("tournament")})
    guardians = [c for c in store.find("contact") if c.get("role") == "guardian"]
    contacts = store.find("contact")
    text = q.get("text", "")
    parts = []
    if tournaments:
        parts.append(f"Tournament: {', '.join(tournaments)}.")
    if teams:
        parts.append(f"Teams: {', '.join(t['name'] for t in teams)}.")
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
        if MODE == "scripted":
            text = context_answer(q)
            store.update(q["id"], answer=text)
            task = store.get(q["task"]) if q.get("task") else None
            if task and task["status"] in ("waiting", "blocked", "pending"):
                store.update(task["id"], status="pending", attempts=0,
                             notes=task["notes"] + [f"{q['text']} -> {text}"])
            n += 1
            ev("answer", question=q["id"], text=text[:200], simulated=True)
            print(f"  [SIMULATED] ANSWER {q['id']}: {text[:140]}")
            continue
        print("\n=== QUESTION (manual review required) ===")
        print(f"  id: {q['id']}  task: {q.get('task')}")
        print(f"  {q.get('text')}")
        try:
            text = input("  your answer (or 'skip'): ").strip()
        except (EOFError, KeyboardInterrupt):
            text = "skip"
        if text.lower() == "skip":
            continue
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
        if MODE == "scripted":
            os.environ["SPORTLAUNCH_OPERATOR"] = "scripted-simulated"
            try:
                policy.decide(a["id"], True)
                n += 1
                ev("approve", approval=a["id"], tier=a["tier"], tool=a["tool"],
                   args=a.get("args"), simulated=True)
                print(f"  [SIMULATED] APPROVE {a['id']} R{a['tier']} {a['tool']} "
                      f"{json.dumps(a.get('args'))[:120]}")
            except Exception as exc:
                print(f"  [SIMULATED] APPROVE-FAIL {a['id']}: {exc}")
            continue
        print("\n=== APPROVAL (manual review required) ===")
        print(f"  id: {a['id']}  tier: R{a['tier']}  tool: {a['tool']}")
        print(f"  agent: {a.get('agent')}  task: {a.get('task')}")
        print(f"  args: {json.dumps(a.get('args'), indent=2, default=str)[:2000]}")
        camp = a.get("campaign") or {}
        if camp.get("approved_recipients") or camp.get("recipients"):
            print(f"  recipients: {camp.get('approved_recipients') or camp.get('recipients')}")
        try:
            verdict = input("  approve? [y]es / [n]o / [s]kip: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            verdict = "s"
        if verdict.startswith("y"):
            try:
                policy.decide(a["id"], True)
                n += 1
                ev("approve", approval=a["id"], tier=a["tier"], tool=a["tool"],
                   args=a.get("args"))
                print(f"  APPROVED {a['id']}")
            except Exception as exc:
                print(f"  APPROVE-FAIL {a['id']}: {exc}")
        elif verdict.startswith("n"):
            try:
                policy.decide(a["id"], False)
                ev("reject", approval=a["id"], tool=a["tool"])
                print(f"  REJECTED {a['id']}")
            except Exception as exc:
                print(f"  REJECT-FAIL {a['id']}: {exc}")
    return n


def snapshot():
    return sorted((t["agent"], t["status"]) for t in store.find("task"))


async def main():
    if args.programme:
        print("=== RESUME ===", args.programme)
        prog = (store.find("programme") or [{}])[0]
        try:
            await engine.ask(
                "director",
                "Review the current programme state and existing tasks. "
                f"Goal: {prog.get('goal', args.goal)}\n"
                f"Total budget INR {prog.get('budget', args.budget)}. "
                "Create any missing specialist tasks needed to complete the goal. "
                "For every blocked or failed task, reopen it with update_task "
                "(status='pending') if its blocker may now be resolved, or create "
                "a replacement task; do not leave recoverable work blocked. "
                "Never cancel a task to close it out. Do not duplicate tasks "
                "that already exist or are done.")
        except Exception as exc:
            print(f"  director planning failed: {exc}")
        try:
            await engine.run()
        except Exception as exc:
            print(f"  engine round failed: {exc}")
    else:
        print("=== START ===", args.goal, "mode:", MODE)
        await engine.start(args.goal, args.budget)
    if engine.programme_id:
        PROGRAMME.set(engine.programme_id)
        ev("start", programme=engine.programme_id, db=args.db, mode=MODE)

    stable, last = 0, None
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
        active = [t for t in tasks if t["status"] in ("pending", "running",
                                                    "needs_approval", "retry_wait")]
        waiting_with_mail = [t for t in tasks if t["status"] == "waiting"
                             and engine.adapter.poll()]
        snap = snapshot()
        print(f"--- round {i}: active={len(active)} approvals={len(pending_a)} "
              f"questions={len(open_q)}")
        for t in tasks:
            print(f"    {t['agent']:12} {t['status']:15} {(t.get('summary') or '')[:80]}")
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
    ev("final", tasks=snapshot(), mode=MODE)
    if MODE == "scripted":
        print("NOTE: scripted run — approvals were simulated fixtures, not human decisions.")


asyncio.run(main())
