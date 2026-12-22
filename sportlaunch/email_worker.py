"""Dedicated mail worker: outbox delivery, unknown-send reconciliation and
per-account inbound sync — independent of the agent engine.

Run separately from the API/agent process::

    DATABASE_URL=postgresql+psycopg://... python -m sportlaunch.email_worker --interval 15

Claims queued ``email_outbox`` rows with a database row lock, sends through the
bound mailbox (or the programme's live/simulated adapter), reconciles ``unknown``
sends against the provider, then polls every connected Gmail account for replies.
"""
import argparse
import time

from . import mail
from .store import Store


def run_cycle(store):
    mail.process_outbox(store)
    mail.reconcile_unknown(store)
    mail.renew_watches(store)      # no-op unless GMAIL_PUBSUB_TOPIC is set
    mail.sync_inbound(store)


def main():
    p = argparse.ArgumentParser(prog="sportlaunch-email-worker")
    p.add_argument("--interval", type=int, default=15,
                   help="seconds between cycles")
    p.add_argument("--once", action="store_true", help="run a single cycle and exit")
    p.add_argument("--cycles", type=int, default=0, help="0 = forever")
    p.add_argument("--db", help="SQLite file path (test/dev adapter)")
    args = p.parse_args()

    store = Store(args.db)
    cycles = 0
    while True:
        try:
            run_cycle(store)
        except Exception as exc:
            print(f"mail worker cycle failed: {type(exc).__name__}: {exc}")
        cycles += 1
        if args.once or (args.cycles and cycles >= args.cycles):
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
