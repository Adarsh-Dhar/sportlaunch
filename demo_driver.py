"""Human-operator driver for a fresh SportLaunch demo run (simulated adapters).

Approves every pending approval and answers agent questions, then resumes the
engine until no work remains. Mirrors what the human operator did for
mumbai-final.db / mumbai-final2.db.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, "/Users/adarsh/Documents/sportlaunch-forgehacks")
os.chdir("/Users/adarsh/Documents/sportlaunch-forgehacks")

from sportlaunch.store import Store
from sportlaunch.adapters import Simulator
from sportlaunch.engine import Engine
from sportlaunch.policy import decide
from sportlaunch.runtime import PROGRAMME

# argv[1]: optional SQLite path (test adapter); default DATABASE_URL (PostgreSQL).
# argv[2]: optional programme id to resume; default starts a new programme.
DB = sys.argv[1] if len(sys.argv) > 1 else None
PID = sys.argv[2] if len(sys.argv) > 2 else None
GOAL = "Organise one Under-16 football tournament in Mumbai"
BUDGET = 500000

store = Store(DB)
engine = Engine(store, Simulator(store), programme_id=PID)


def context_answer(q):
    """Answer an agent question using real records where we can identify them."""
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
        print(f"  ANSWER {q['id']}: {text[:140]}")
    return n


def approve_pending():
    n = 0
    for a in store.find("approval", decision="pending"):
        try:
            decide(a["id"], True)
            n += 1
            print(f"  APPROVE {a['id']} R{a['tier']} {a['tool']} {json.dumps(a['args'])[:120]}")
        except Exception as exc:
            print(f"  APPROVE-FAIL {a['id']}: {exc}")
    return n


def snapshot():
    return sorted((t["agent"], t["status"]) for t in store.find("task"))


async def main():
    if PID:
        print("=== RESUME ===", PID)
        await engine.run()
    else:
        print("=== START ===")
        await engine.start(GOAL, BUDGET)
    if engine.programme_id:
        PROGRAMME.set(engine.programme_id)

    stable = 0
    last = None
    for i in range(40):
        approve_pending()
        answer_questions()
        await engine.run()
        approve_pending()
        answer_questions()

        tasks = store.find("task")
        open_q = [q for q in store.find("question") if not q.get("answer")]
        pending_a = store.find("approval", decision="pending")
        active = [t for t in tasks if t["status"] in ("pending", "running", "needs_approval")]
        snap = snapshot()
        print(f"--- round {i}: active={len(active)} approvals={len(pending_a)} questions={len(open_q)}")
        for t in tasks:
            print(f"    {t['agent']:12} {t['status']:15} {t['summary'][:80]}")
        if not active and not pending_a and not open_q:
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


asyncio.run(main())
