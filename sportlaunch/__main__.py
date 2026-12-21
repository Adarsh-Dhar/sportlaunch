"""Command line: the human side of the system."""
import argparse, asyncio, json, os

from .adapters import Live, Simulator
from .engine import Engine
from .policy import decide
from .store import Store


def main():
    p = argparse.ArgumentParser(prog="sportlaunch")
    p.add_argument("--db", default="sportlaunch.db")
    p.add_argument("--live", action="store_true", help="real Gmail (see .env.example)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start"); s.add_argument("goal"); s.add_argument("--budget", type=float, default=1_000_000)
    for name in ("resume", "status", "approvals", "log"):
        sub.add_parser(name)
    for name in ("approve", "reject"):
        sub.add_parser(name).add_argument("id")
    q = sub.add_parser("answer"); q.add_argument("id"); q.add_argument("text")
    a = sub.add_parser("add-contact")
    for field in ("name", "category", "email"):
        a.add_argument(field)
    e = sub.add_parser("event", help="inject a demo event, e.g. a cancellation")
    e.add_argument("text")
    for name in ("gmail-auth", "gmail-status", "gmail-disconnect"):
        sub.add_parser(name)
    w = sub.add_parser("worker", help="background poller: replies, follow-ups, resume")
    w.add_argument("--interval", type=int, default=60)
    w.add_argument("--cycles", type=int, default=0, help="0 = forever")
    args = p.parse_args()

    store = Store(args.db)
    existing = store.find("programme")
    live = args.live or bool(existing and existing[0]["mode"] == "live")
    engine = Engine(store, Live(store) if live else Simulator(store))

    if args.cmd in ("start", "resume", "worker") and not (os.environ.get("GOOGLE_API_KEY") or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI")):
        p.error("Set GOOGLE_API_KEY first (from Google AI Studio).")
    if args.cmd == "start":
        asyncio.run(engine.start(args.goal, args.budget))
    elif args.cmd == "resume":
        asyncio.run(engine.run())
    elif args.cmd in ("approve", "reject"):
        print(json.dumps(decide(args.id, args.cmd == "approve"), indent=2))
    elif args.cmd == "answer":
        q = store.update(args.id, answer=args.text)
        task = store.get(q["task"]) if q["task"] else None
        if task:
            store.update(task["id"], status="pending", attempts=0, notes=task["notes"] + [f"{q['text']} -> {args.text}"])
        else:
            store.add("event", source="human", text=f"{q['text']} -> {args.text}", task="", handled=False,
                      simulated=engine.adapter.simulated)
    elif args.cmd == "add-contact":
        print(store.add("contact", name=args.name, category=args.category, email=args.email,
                        role="representative", opted_out=False))
    elif args.cmd == "event":
        store.add("event", source="human", text=args.text, task="", handled=False, simulated=True)
    elif args.cmd == "gmail-auth":
        from . import gmail
        print(json.dumps(gmail.complete_gmail_oauth(), indent=2))
    elif args.cmd == "gmail-status":
        from . import gmail
        print(json.dumps(gmail.get_gmail_connection(), indent=2))
    elif args.cmd == "gmail-disconnect":
        from . import gmail
        print(json.dumps(gmail.disconnect_gmail(), indent=2))
    elif args.cmd == "worker":
        cycles = args.cycles or None
        asyncio.run(engine.worker(interval=args.interval, max_cycles=cycles))
    elif args.cmd == "log":
        for x in store.find("audit"):
            print(x["created"], x["agent"], x["tool"], x["result"]["status"])
    if args.cmd in ("start", "resume", "status", "approvals"):
        for t in store.find("task"):
            print(f"{t['id']}  {t['agent']:12} {t['status']:15} {t['objective'][:60]}")
        for q in store.find("question"):
            print("QUESTION:", q["id"], q["text"], "->", q["answer"] or "(use: answer ID TEXT)")
        for x in store.find("approval", decision="pending"):
            print(f"APPROVE? {x['id']}  R{x['tier']} {x['tool']} {json.dumps(x['args'])[:300]}")


main()
