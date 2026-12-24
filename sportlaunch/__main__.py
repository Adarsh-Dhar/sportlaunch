"""Command line: the human side of the system."""
import argparse, asyncio, json, os, sys

from .adapters import Live, Simulator
from .engine import Engine
from .policy import decide
from .runtime import PROGRAMME
from .store import Store


def _programmes(store):
    return store.find("programme")


def _pick_programme(store, pid):
    """Resolve which programme CLI commands act on. Returns the id or None
    (unscoped / global)."""
    if pid:
        if not store.get(pid):
            raise SystemExit(f"unknown programme {pid!r}")
        return pid
    progs = _programmes(store)
    if len(progs) == 1:
        return progs[0]["id"]
    return None


def _engine(store, pid=None, parallel=3):
    progs = _programmes(store)
    if pid is None and len(progs) == 1:
        pid = progs[0]["id"]
    prog = store.get(pid) if pid else None
    live = bool(prog and prog.get("mode") == "live")
    return Engine(store, Live(store) if live else Simulator(store),
                  parallel=parallel, programme_id=pid)


def _chat_context(store):
    progs = _programmes(store)
    prog = progs[0] if progs else {}
    tasks = [{"agent": t["agent"], "status": t["status"], "objective": t["objective"][:80]}
             for t in store.find("task")]
    approvals = store.find("approval", decision="pending")
    questions = [q for q in store.find("question") if not q["answer"]]
    return json.dumps({"programme": {k: prog.get(k) for k in ("goal", "budget", "mode")},
                       "tasks": tasks,
                       "pending_approvals": [{"id": a["id"], "tool": a["tool"]} for a in approvals],
                       "open_questions": [q["text"][:120] for q in questions]})


async def _chat(engine, store, budget, parallel):
    """Codex-style REPL: talk to the Programme Director, /run executes tasks."""
    import asyncio as _aio
    engine.limit = _aio.Semaphore(parallel)
    progs = _programmes(store)
    multi = len(progs) > 1 and engine.programme_id is None
    if multi:
        print("Multiple programmes — pick one with /use ID, start another with /new GOAL, "
              "or /programmes to list. Messages are ignored until you pick.")
        for x in progs:
            print(f"  {x['id']}  {x.get('goal', '')[:70]}")
    if engine.programme_id is None and len(progs) == 1:
        engine.programme_id = progs[0]["id"]
    if engine.programme_id:
        PROGRAMME.set(engine.programme_id)
    print("SportLaunch chat — talk to the Programme Director.")
    print("Commands: /run execute tasks, /status, /approvals, /new GOAL start another programme, "
          "/programmes list, /use ID switch, /quit")
    if engine.programme_id is None:
        print("No programme yet — your first message becomes the goal.")
    while True:
        try:
            line = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        if line in ("/quit", "/exit"):
            break
        if line.startswith("/new"):
            goal = line[4:].strip()
            if not goal:
                print("usage: /new <goal>")
                continue
            await engine.start(goal, budget)
            multi = False
            print(f"director> New programme {engine.programme_id} created — planning and "
                  "execution started. Use /status, /approvals, /run as needed.")
            continue
        if line == "/programmes":
            for x in _programmes(store):
                mark = "*" if x["id"] == engine.programme_id else " "
                print(f" {mark} {x['id']}  {x.get('goal', '')[:70]}")
            continue
        if line.startswith("/use"):
            pid = line[4:].strip()
            if store.get(pid):
                engine.programme_id = pid
                PROGRAMME.set(pid)
                multi = False
                print(f"Switched to {pid}")
            else:
                print("unknown programme id — see /programmes")
            continue
        if line == "/run":
            await engine.run()
            continue
        if line == "/status":
            for t in store.find("task"):
                print(f"  {t['agent']:12} {t['status']:15} {t['objective'][:60]}")
            continue
        if line == "/approvals":
            for x in store.find("approval", decision="pending"):
                print(f"  {x['id']}  R{x['tier']} {x['tool']} {json.dumps(x['args'])[:200]}")
            continue
        if multi and not line.startswith("/"):
            print("Pick a programme first: /use ID, /new GOAL, or /programmes.")
            continue
        if engine.programme_id is None:
            await engine.start(line, budget)
            multi = False
            print("director> Programme created — the specialist tasks are planned. "
                  "Type /run to execute them, or keep chatting to adjust the plan.")
            continue
        reply = await engine.ask("director",
                                 f"Human operator message: {line}\n\nContext: {_chat_context(store)}")
        print(f"director> {reply or '(no reply)'}")


# Commands that only read state; everything else mutates or has side effects.
_READ_ONLY = {"status", "approvals", "log", "mail-accounts", "mail-outbox",
              "user-list", "gmail-status"}


def _check_operator_token(args):
    """CLI auth for shared hosts. Set SPORTLAUNCH_OPERATOR_TOKEN and every
    command then requires --token (or the env var itself). Unset = trusted-host
    mode: state-changing commands print a one-line warning."""
    token = os.environ.get("SPORTLAUNCH_OPERATOR_TOKEN", "")
    if token:
        if getattr(args, "token", None) != token:
            print("error: SPORTLAUNCH_OPERATOR_TOKEN is set — pass --token "
                  "with the operator token", file=sys.stderr)
            raise SystemExit(2)
    elif args.cmd not in _READ_ONLY:
        print("warning: SPORTLAUNCH_OPERATOR_TOKEN is not set — CLI commands "
              "run unauthenticated (trusted hosts only)", file=sys.stderr)


def main():
    p = argparse.ArgumentParser(prog="sportlaunch")
    p.add_argument("--token", help="operator token (required when "
                                 "SPORTLAUNCH_OPERATOR_TOKEN is set)")
    p.add_argument("--db", help="SQLite file path (test/dev adapter). "
                                "Normal operation uses DATABASE_URL (PostgreSQL).")
    p.add_argument("--programme", help="programme id to act on (default: the only programme, if just one)")
    p.add_argument("--live", action="store_true", help="real Gmail (see .env.example)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start"); s.add_argument("goal"); s.add_argument("--budget", type=float, default=1_000_000)
    for name in ("resume", "status", "approvals", "log"):
        sub.add_parser(name)
    sub.choices["start"].add_argument("--parallel", type=int, default=3,
                                      help="max concurrent agent tasks (free tier: keep <=3)")
    sub.choices["resume"].add_argument("--parallel", type=int, default=3,
                                       help="max concurrent agent tasks (free tier: keep <=3)")
    for name in ("approve", "reject"):
        sub.add_parser(name).add_argument("id")
    q = sub.add_parser("answer"); q.add_argument("id"); q.add_argument("text")
    a = sub.add_parser("add-contact")
    for field in ("name", "category", "email"):
        a.add_argument(field)
    e = sub.add_parser("event", help="inject a demo event, e.g. a cancellation")
    e.add_argument("text", nargs="?", default="")
    e.add_argument("--type", dest="event_type", default="email",
                   choices=["email", "operational"],
                   help="email reply simulation (default) or authenticated operational event")
    e.add_argument("--action", default="", help="operational action, e.g. staff_cancellation")
    e.add_argument("--contact", default="", help="contact id, email or name for staff_cancellation")
    e.add_argument("--role", default="")
    e.add_argument("--date", default="", help="YYYY-MM-DD")
    e.add_argument("--tournament", default="")
    e.add_argument("--match", dest="match_id", default="")
    e.add_argument("--reason", default="")
    for name in ("gmail-auth", "gmail-status", "gmail-disconnect"):
        sub.add_parser(name)
    mc = sub.add_parser("mail-connect", help="connect an additional Gmail mailbox")
    mc.add_argument("--name", default="", help="display name / department label")
    mc.add_argument("--programme", dest="mail_programme", default="",
                    help="owning programme id (default: unscoped/global)")
    sub.add_parser("mail-accounts", help="list connected mailboxes")
    mr = sub.add_parser("mail-route", help="route an agent (or 'default') to a mailbox")
    mr.add_argument("--agent", required=True)
    mr.add_argument("--account", required=True, help="mail account id ('none' clears)")
    mr.add_argument("--programme", dest="route_programme", default="",
                    help="programme id (default: global route)")
    md = sub.add_parser("mail-disconnect", help="revoke a mailbox (keeps audit history)")
    md.add_argument("id")
    mo = sub.add_parser("mail-outbox", help="list outbox messages")
    mo.add_argument("--status", default="", choices=["", "queued", "sending", "sent",
                                                     "delivery_failed", "unknown"])
    mo.add_argument("--limit", type=int, default=50)
    mrt = sub.add_parser("mail-retry", help="requeue a failed/unknown outbox message")
    mrt.add_argument("id")
    mw = sub.add_parser("mail-worker", help="run the dedicated mail worker loop")
    mw.add_argument("--interval", type=int, default=15)
    mw.add_argument("--once", action="store_true")
    mwt = sub.add_parser("mail-watch", help="register/renew Gmail Pub/Sub watches")
    mwt.add_argument("account", nargs="?", default="", help="one account id (default: all)")
    msp = sub.add_parser("mail-suppress", help="suppress an address (opt-out/bounce/complaint)")
    msp.add_argument("email")
    msp.add_argument("--reason", default="opt_out",
                     choices=["opt_out", "hard_bounce", "complaint", "manual"])
    msp.add_argument("--programme", dest="sup_programme", default="")
    ta = sub.add_parser("tenant-add", help="create a club/workspace (tenant)")
    ta.add_argument("name")
    ua = sub.add_parser("user-add", help="create a login user")
    ua.add_argument("email")
    ua.add_argument("--password", required=True)
    ua.add_argument("--name", dest="display_name", default="")
    ua.add_argument("--tenant", default="", help="tenant id (required for members)")
    ua.add_argument("--admin", action="store_true", help="platform admin (no tenant)")
    sub.add_parser("user-list", help="list users")
    umr = sub.add_parser("user-mfa-reset", help="clear a user's TOTP secret (lockout recovery)")
    umr.add_argument("email")
    m = sub.add_parser("migrate", help="apply Alembic migrations to DATABASE_URL")
    m.add_argument("--db", dest="migrate_db", help="SQLite file to migrate instead of DATABASE_URL")
    i = sub.add_parser("import-sqlite", help="import legacy *.db files into the database")
    i.add_argument("paths", nargs="*", help="SQLite files (default: all *.db in cwd)")
    i.add_argument("--dry-run", action="store_true")
    w = sub.add_parser("worker", help="background poller: replies, follow-ups, resume")
    w.add_argument("--interval", type=int, default=60)
    w.add_argument("--cycles", type=int, default=0, help="0 = forever")
    w.add_argument("--parallel", type=int, default=3,
                   help="max concurrent agent tasks (free tier: keep <=3)")
    ch = sub.add_parser("chat", help="interactive chat with the Programme Director")
    ch.add_argument("--budget", type=float, default=1_000_000)
    ch.add_argument("--parallel", type=int, default=3,
                    help="max concurrent agent tasks when /run executes (free tier: keep <=3)")
    args = p.parse_args()
    _check_operator_token(args)

    if args.cmd == "migrate":
        if args.migrate_db:
            os.environ["DATABASE_URL"] = "sqlite:///" + os.path.abspath(args.migrate_db)
        from alembic import command
        from alembic.config import Config
        cfg = Config("alembic.ini")
        command.upgrade(cfg, "head")
        print("migrations applied")
        return
    if args.cmd == "import-sqlite":
        from .import_sqlite import import_files
        import_files(args.paths or None, dry_run=args.dry_run, store=Store(args.db))
        return
    if args.cmd == "gmail-auth":
        from . import gmail
        print(json.dumps(gmail.complete_gmail_oauth(), indent=2))
        return
    if args.cmd == "gmail-status":
        from . import gmail
        print(json.dumps(gmail.get_gmail_connection(), indent=2))
        return
    if args.cmd == "gmail-disconnect":
        from . import gmail
        print(json.dumps(gmail.disconnect_gmail(), indent=2))
        return

    # -- tenancy / auth commands (need a Store but no engine) -----------------
    if args.cmd in ("tenant-add", "user-add", "user-list", "user-mfa-reset"):
        from . import auth as _auth
        store = Store(args.db)
        if args.cmd == "tenant-add":
            print(json.dumps(_auth.create_tenant(store, args.name), indent=2))
        elif args.cmd == "user-add":
            role = "admin" if args.admin else "member"
            tenant_id = None if args.admin else (args.tenant or None)
            try:
                print(json.dumps(_auth.create_user(
                    store, email=args.email, password=args.password,
                    display_name=args.display_name, tenant_id=tenant_id,
                    role=role), indent=2))
            except ValueError as exc:
                print(f"error: {exc}")
                raise SystemExit(1)
        elif args.cmd == "user-mfa-reset":
            user = _auth.get_user_by_email(store, args.email)
            if user is None:
                print(f"error: no user {args.email}", file=sys.stderr)
                raise SystemExit(1)
            _auth.clear_mfa_secret(store, user["id"])
            print(json.dumps({"mfa_reset": user["email"]}, indent=2))
        else:
            print(json.dumps(_auth.list_users(store), indent=2, default=str))
        return

    # -- mailbox management commands (need a Store but no engine) -------------
    if args.cmd in ("mail-connect", "mail-accounts", "mail-route",
                    "mail-disconnect", "mail-outbox", "mail-retry", "mail-worker",
                    "mail-watch", "mail-suppress"):
        from . import mail as _mail
        store = Store(args.db)
        if args.cmd == "mail-connect":
            from . import gmail
            acct = gmail.connect_account(store, display_name=args.name,
                                         programme_id=args.mail_programme or None)
            print(json.dumps({"connected": True, **(acct or {})}, indent=2, default=str))
        elif args.cmd == "mail-accounts":
            print(json.dumps(_mail.list_accounts(store), indent=2, default=str))
        elif args.cmd == "mail-route":
            acct = None if args.account in ("", "none") else args.account
            print(json.dumps(_mail.set_route(
                store, args.agent, acct, args.route_programme or None), indent=2))
        elif args.cmd == "mail-disconnect":
            from . import gmail
            acct = _mail.get_account(store, args.id)
            if not acct:
                raise SystemExit(f"unknown mail account {args.id!r}")
            gmail.revoke_account(acct)
            s = store._sessions()
            try:
                from sportlaunch.models import MailAccount
                row = s.get(MailAccount, args.id)
                if row is not None:
                    row.status = "revoked"
                    s.commit()
            finally:
                s.close()
            print(json.dumps({"disconnected": args.id}, indent=2))
        elif args.cmd == "mail-outbox":
            print(json.dumps(_mail.list_outbox(store, status=args.status or None,
                                               limit=args.limit),
                             indent=2, default=str))
        elif args.cmd == "mail-retry":
            row = _mail.retry_outbox(store, args.id)
            if row is None:
                raise SystemExit(f"unknown outbox id {args.id!r}")
            print(json.dumps(row, indent=2, default=str))
        elif args.cmd == "mail-watch":
            if args.account:
                print(json.dumps(_mail.register_watch(store, args.account),
                                 indent=2, default=str))
            else:
                print(json.dumps(_mail.renew_watches(store), indent=2, default=str))
        elif args.cmd == "mail-suppress":
            from .runtime import PROGRAMME as _P
            tok = _P.set(args.sup_programme or None)
            try:
                sid = _mail.suppress(store, args.email, reason=args.reason)
            finally:
                _P.reset(tok)
            print(json.dumps({"suppressed": args.email, "id": sid}, indent=2))
        elif args.cmd == "mail-worker":
            from .email_worker import run_cycle
            if args.once:
                run_cycle(store)
                print("cycle complete")
            else:
                import time
                while True:
                    try:
                        run_cycle(store)
                    except Exception as exc:
                        print(f"mail worker cycle failed: {type(exc).__name__}: {exc}")
                    time.sleep(args.interval)
        return

    store = Store(args.db)
    pid = _pick_programme(store, args.programme)
    multi = len(_programmes(store)) > 1
    if args.cmd in ("resume", "status", "approvals", "log", "answer") and pid is None and multi:
        p.error("Multiple programmes in this database; pass --programme ID. "
                + ", ".join(f"{x['id']} ({x.get('goal', '')[:40]})" for x in _programmes(store)))
    if args.cmd == "event" and pid is None and multi:
        p.error("Multiple programmes; pass --programme ID so the event reaches the right one.")

    scoped_cmds = ("resume", "worker", "event", "answer", "status", "approvals", "log")
    # worker is global by design: the ProgrammeScheduler advances every
    # programme (or just --programme when given). Other commands stay scoped.
    engine_pid = pid if args.cmd == "resume" else None
    engine = _engine(store, engine_pid, parallel=getattr(args, "parallel", 3))
    if pid and args.cmd in scoped_cmds:
        PROGRAMME.set(pid)
    if args.live:
        engine.adapter = Live(store)
        from .runtime import RT
        RT.adapter = engine.adapter

    if args.cmd in ("start", "resume", "worker", "chat") and not (os.environ.get("GOOGLE_API_KEY") or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI")):
        p.error("Set GOOGLE_API_KEY first (from Google AI Studio).")
    if args.cmd == "chat":
        asyncio.run(_chat(engine, store, args.budget, args.parallel))
    elif args.cmd == "start":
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
        if args.event_type == "operational":
            payload = {k: v for k, v in {
                "contact_id": args.contact, "role": args.role, "date": args.date,
                "tournament": args.tournament, "match_id": args.match_id,
                "reason": args.reason}.items() if v}
            store.add("event", source="operator", text=args.text,
                      event_type="operational", action=args.action or "staff_cancellation",
                      payload=payload, task="", handled=False,
                      simulated=engine.adapter.simulated)
        else:
            store.add("event", source="human", text=args.text, task="", handled=False,
                      simulated=True)
    elif args.cmd == "worker":
        from .scheduler import ProgrammeScheduler
        sched = ProgrammeScheduler(store, parallel=getattr(args, "parallel", 3),
                                   programme_ids=[pid] if pid else None)
        asyncio.run(sched.run_forever(interval=args.interval,
                                      max_cycles=args.cycles or None))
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


if __name__ == "__main__":
    main()
