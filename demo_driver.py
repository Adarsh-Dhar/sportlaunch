"""Operator driver for a SportLaunch demo run (simulated adapters).

Two explicit modes:
  --mode manual    (default) prints every pending approval in full and requires
                   the operator to type y/n per decision; questions are answered
                   by the operator, never guessed.
  --mode scripted  deterministic test fixtures answer questions and approvals;
                   every decision is labelled SIMULATED and recorded as such —
                   a scripted run must never be reported as a human-in-the-loop
                   pass.

Usage: python demo_driver.py [--db PATH] [--programme ID] [--mode manual|scripted]
"""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sportlaunch.store import Store
from sportlaunch.adapters import Simulator
from sportlaunch.engine import Engine
from sportlaunch.policy import decide
from sportlaunch.runtime import PROGRAMME

REQUIRED_AGENTS = ["community", "venue", "sponsorship", "tournament", "workforce",
                   "safeguarding", "procurement", "finance", "operations",
                   "impact", "safety"]

parser = argparse.ArgumentParser()
parser.add_argument("--db", default=None, help="SQLite path (default: DATABASE_URL)")
parser.add_argument("--programme", default=None, help="programme id to resume")
parser.add_argument("--mode", choices=["manual", "scripted"], default="manual")
parser.add_argument("--goal", default="Organise one Under-16 football tournament in Mumbai")
parser.add_argument("--budget", type=float, default=500000)
args = parser.parse_args()

MODE = args.mode
store = Store(args.db)
engine = Engine(store, Simulator(store), programme_id=args.programme)


def context_answer(q):
    """SCRIPTED MODE ONLY: deterministic fixture answers built from real
    records. Never used in manual mode and never claimed as a human decision."""
    teams = store.find("team")
    matches = store.find("match")
    tournaments = sorted({t.get("tournament") for t in teams + matches if t.get("tournament")})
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


def _release_task(q, text):
    task = store.get(q["task"]) if q.get("task") else None
    if task and task["status"] in ("waiting", "blocked", "pending"):
        store.update(task["id"], status="pending", attempts=0,
                     notes=task["notes"] + [f"{q['text']} -> {text}"])


def answer_questions():
    n = 0
    for q in store.find("question"):
        if q.get("answer"):
            continue
        if MODE == "scripted":
            text = context_answer(q)
            store.update(q["id"], answer=text)
            _release_task(q, text)
            n += 1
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
        _release_task(q, text)
        n += 1
        print(f"  ANSWER {q['id']}: {text[:140]}")
    return n


def approve_pending():
    n = 0
    for a in store.find("approval", decision="pending"):
        if MODE == "scripted":
            os.environ["SPORTLAUNCH_OPERATOR"] = "scripted-simulated"
            try:
                decide(a["id"], True)
                n += 1
                print(f"  [SIMULATED] APPROVE {a['id']} R{a['tier']} {a['tool']} "
                      f"{json.dumps(a['args'])[:120]}")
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
                decide(a["id"], True)
                n += 1
                print(f"  APPROVED {a['id']}")
            except Exception as exc:
                print(f"  APPROVE-FAIL {a['id']}: {exc}")
        elif verdict.startswith("n"):
            try:
                decide(a["id"], False)
                print(f"  REJECTED {a['id']}")
            except Exception as exc:
                print(f"  REJECT-FAIL {a['id']}: {exc}")
    return n


def snapshot():
    return sorted((t["agent"], t["status"]) for t in store.find("task"))


def acceptance():
    """Hard acceptance assertions. A scripted run can never claim the
    human-in-the-loop milestones passed, and an agent only counts as complete
    when EVERY one of its tasks is done — one finished task cannot mask a
    blocked sibling."""
    from sportlaunch.matchday import readiness

    tasks = store.find("task")
    by_agent = {agent: [t for t in tasks if t.get("agent") == agent]
                for agent in REQUIRED_AGENTS}
    missing = [a for a in REQUIRED_AGENTS if not by_agent[a]]
    unfinished = [{"agent": t["agent"], "id": t["id"], "status": t["status"],
                   "summary": t.get("summary", "")}
                  for t in tasks
                  if t.get("agent") in REQUIRED_AGENTS
                  and t.get("status") != "done"]
    pending_approvals = store.find("approval", decision="pending")
    open_questions = [q for q in store.find("question") if not q.get("answer")]

    matches = [m for m in store.find("match") if m.get("status") != "cancelled"]
    readiness_failures = []
    for m in matches:
        try:
            result = readiness.calculate_match_readiness(
                m["id"], store=store, live_mode=False)
            if result["status"] != "GO":
                readiness_failures.append({
                    "match": m["id"], "status": result["status"],
                    "blockers": result.get("blockers", [])})
        except Exception as exc:
            readiness_failures.append({"match": m["id"], "status": "ERROR",
                                       "error": str(exc)})

    reports = [r for r in store.find("report") if r.get("metrics") is not None]
    human_approval_mode = MODE == "manual"

    checks = {
        "all_11_agents_exist": not missing,
        "all_specialist_tasks_complete": not unfinished,
        "no_pending_approvals": not pending_approvals,
        "no_unanswered_questions": not open_questions,
        "matches_exist": bool(matches),
        "every_match_GO": bool(matches) and not readiness_failures,
        "impact_report_exists": bool(reports),
        "human_approval_mode": human_approval_mode,
    }

    print("\n=== FINAL ACCEPTANCE ===")
    for name, passed in checks.items():
        print(f"  {name}: {'PASS' if passed else 'FAIL'}")
    if missing:
        print("  missing agents:", missing)
    if unfinished:
        print("  unfinished tasks:", unfinished)
    if readiness_failures:
        print("  readiness failures:", readiness_failures)
    if pending_approvals:
        print("  pending approvals:", len(pending_approvals))
    if open_questions:
        print("  open questions:", len(open_questions))
    if MODE == "scripted":
        print("  NOTE: approvals/questions were SIMULATED fixtures — this run does "
              "NOT demonstrate the human-in-the-loop experience.")
    for t in sorted(tasks, key=lambda x: x["agent"]):
        print(f"    {t['agent']:12} {t['status']:15} {(t.get('summary') or '')[:90]}")
    return all(checks.values())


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
        print("=== START ===", args.goal)
        try:
            await engine.start(args.goal, args.budget)
        except Exception as exc:
            # Provider outages leave tasks in retry_wait — the programme and
            # its deterministic task skeleton already exist; resume will pick
            # them up once next_attempt_at arrives.
            print(f"  start paused: {type(exc).__name__} {str(exc)[:120]}")
    if engine.programme_id:
        PROGRAMME.set(engine.programme_id)
        print(f"programme: {engine.programme_id}  mode: {MODE}")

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
        if not active and not pending_a and not open_q and not waiting_with_mail:
            break
        # Provider outages park tasks in retry_wait until next_attempt_at.
        # Rounds without runnable work are fast, so the stability counter would
        # trip long before the retry is due — wait instead of declaring the
        # run stalled.
        if any(t["status"] == "retry_wait" for t in tasks):
            stable = 0
            last = snap
            await asyncio.sleep(20)
            continue
        if snap == last:
            stable += 1
            if stable >= 3:
                break
        else:
            stable = 0
        last = snap

    ok = acceptance()
    sys.exit(0 if ok else 1)


asyncio.run(main())
