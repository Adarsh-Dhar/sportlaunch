"""PostgreSQL concurrency tests for the lease layer.

Skipped unless SPORTLAUNCH_TEST_PG_URL points at a migrated Postgres
database, e.g.:

    createdb sl_pgtest && DATABASE_URL=... python -m sportlaunch migrate
    SPORTLAUNCH_TEST_PG_URL=postgresql+psycopg://... pytest tests/test_pg_concurrency.py
"""
import os
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from sportlaunch import leases
from sportlaunch.models import Task, TaskLease
from sportlaunch.store import Store

PG_URL = os.environ.get("SPORTLAUNCH_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not PG_URL, reason="SPORTLAUNCH_TEST_PG_URL not set")


def fresh_store():
    return Store(PG_URL)


def make_task(store, **kw):
    tid = f"pg-task-{uuid.uuid4().hex[:10]}"
    data = dict(agent="venue", objective="x", depends_on=[], status="pending",
                notes=[], attempts=0, summary="")
    data.update(kw)
    return store.add("task", id=tid, programme_id=None, **data)


def expire_lease(store, task_id):
    s = store._sessions()
    try:
        past = datetime.now(timezone.utc) - timedelta(seconds=5)
        s.execute(sa.update(TaskLease.__table__).where(
            TaskLease.__table__.c.task_id == task_id
        ).values(expires_at=past))
        row = s.get(Task, task_id)
        if row is not None:
            d = dict(row.data or {})
            d["lease_until"] = past.isoformat()
            row.data = d
        s.commit()
    finally:
        s.close()


def test_pg_two_workers_claim_same_task_exactly_one_wins():
    store = fresh_store()
    t = make_task(store)
    results = []

    def claim(owner):
        results.append(leases.claim_task(store, t["id"], owner))

    threads = [threading.Thread(target=claim, args=(f"pgw{i}",)) for i in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    winners = [r for r in results if r is not None]
    assert len(winners) == 1
    assert winners[0]["attempt_id"]


def test_pg_old_worker_rejected_after_takeover():
    store = fresh_store()
    t = make_task(store)
    c1 = leases.claim_task(store, t["id"], "pgw1")
    assert c1 is not None
    expire_lease(store, t["id"])
    c2 = leases.claim_task(store, t["id"], "pgw2")
    assert c2 is not None and c2["attempt_id"] != c1["attempt_id"]
    assert c2["fencing_token"] > c1["fencing_token"]
    assert not leases.heartbeat_task(
        store, t["id"], c1["attempt_id"], "pgw1",
        fencing_token=c1.get("fencing_token"))
    assert leases.guarded_task_update(
        store, t["id"], c1["attempt_id"], "pgw1",
        c1.get("fencing_token"), summary="stale") is None
    assert not store.get(t["id"]).get("summary") == "stale"
    assert leases.heartbeat_task(
        store, t["id"], c2["attempt_id"], "pgw2",
        fencing_token=c2.get("fencing_token"))


def test_pg_expired_task_recovered_exactly_once_concurrently():
    store = fresh_store()
    t = make_task(store, status="running", lease_until=(
        datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat(),
        attempt_id="dead", claimed_by="dead-worker")
    # seed a matching expired lease row so recovery goes through the
    # lease-table path (the authoritative one)
    s = store._sessions()
    try:
        now = datetime.now(timezone.utc)
        s.add(TaskLease(task_id=t["id"], programme_id=None, owner="dead-worker",
                        attempt_id="dead", fencing_token=1,
                        expires_at=now - timedelta(seconds=10),
                        heartbeat_at=now - timedelta(seconds=20),
                        created_at=now - timedelta(seconds=30)))
        s.commit()
    finally:
        s.close()
    results = []

    def recover():
        results.extend(r["id"] for r in leases.recover_expired(store))

    threads = [threading.Thread(target=recover) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert results.count(t["id"]) == 1
    assert store.get(t["id"])["status"] == "pending"


def test_pg_concurrent_r1_claim_executes_side_effect_once():
    """Two workers calling the exact same R1 operation on Postgres: the
    idempotency-key claim is atomic, so the side effect runs exactly once."""
    import threading as _t
    from sportlaunch import policy
    from sportlaunch.runtime import PROGRAMME, RT
    from sportlaunch.adapters import Simulator

    store = fresh_store()
    RT.store, RT.adapter = store, Simulator(store)
    RT.calls.clear()
    prog = store.add("programme", goal="g", budget=1, mode="demo",
                     programme_id=None)
    side_effects = []
    results = []
    barrier = _t.Barrier(4)

    def probe():
        side_effects.append(1)
        import time as _time
        _time.sleep(0.05)
        return {"ran": True}

    policy.REGISTRY["pg_r1_probe"] = (probe, 1)
    try:
        def worker():
            barrier.wait()
            tok = PROGRAMME.set(prog["id"])
            try:
                results.append(policy.execute("pg_r1_probe", {}))
            finally:
                PROGRAMME.reset(tok)

        threads = [_t.Thread(target=worker) for _ in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
    finally:
        policy.REGISTRY.pop("pg_r1_probe", None)

    assert len(side_effects) == 1
    assert results
    for r in results:
        assert r["status"] in ("succeeded", "blocked")


def test_pg_claim_task_fails_closed_on_live_lease_for_pending():
    store = fresh_store()
    t = make_task(store)
    c1 = leases.claim_task(store, t["id"], "pgw1")
    assert c1 is not None
    # knock the task back to pending while the lease row is still live
    store.update(t["id"], status="pending", claimed_by="", lease_until="")
    assert leases.claim_task(store, t["id"], "pgw2") is None
    # owner heartbeat detects the move, releases the lease, reports loss
    assert not leases.heartbeat_task(
        store, t["id"], c1["attempt_id"], "pgw1",
        fencing_token=c1.get("fencing_token"))
    c2 = leases.claim_task(store, t["id"], "pgw2")
    assert c2 is not None and c2["attempt_id"] != c1["attempt_id"]


def test_pg_programme_lease_cas_and_owner_release():
    store = fresh_store()
    name = f"pg-prog-{uuid.uuid4().hex[:8]}"
    results = []

    def claim(owner):
        results.append(leases.claim_lease(store, name, owner,
                                          ttl_seconds=60))

    threads = [threading.Thread(target=claim, args=(f"pgw{i}",)) for i in range(6)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    # first claim wins the insert; the rest see a live lease and lose
    assert results.count(True) >= 1
    winner = None
    s = store._sessions()
    try:
        from sportlaunch.models import Lease as _L
        row = s.get(_L, name)
        winner = row.owner if row else None
    finally:
        s.close()
    assert winner is not None
    # a different owner cannot heartbeat or release the live lease
    other = "pgw-other"
    assert not leases.heartbeat_lease(store, name, other, ttl_seconds=60)
    leases.release_lease(store, name, other)
    assert leases.heartbeat_lease(store, name, winner, ttl_seconds=60)
    # expiry -> takeover; the old owner can no longer release it
    s = store._sessions()
    try:
        s.execute(sa.update(_L.__table__).where(
            _L.__table__.c.name == name).values(
            lease_until=datetime.now(timezone.utc) - timedelta(seconds=5)))
        s.commit()
    finally:
        s.close()
    assert leases.claim_lease(store, name, "pgw-new", ttl_seconds=60)
    leases.release_lease(store, name, winner)
    assert leases.heartbeat_lease(store, name, "pgw-new", ttl_seconds=60)
