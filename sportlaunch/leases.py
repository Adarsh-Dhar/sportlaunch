"""Durable leases: atomic task claiming and programme-level mutual exclusion.

Tasks are generic records (``data`` JSONB), so claiming is a conditional
UPDATE that re-asserts the status/lease precondition in the WHERE clause —
portable across PostgreSQL and the SQLite test adapter, and safe for two
workers racing on the same row: only the first UPDATE sees rowcount 1.

Task lease fields live inside the record's ``data`` payload:
``claimed_by``, ``lease_until``, ``heartbeat_at``, ``attempt_id``,
``next_attempt_at``, ``last_error``, ``infra_retries``.
"""
import os
import socket
import uuid
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .models import MODELS, Lease

Task = MODELS["tasks"]

TASK_LEASE_SECONDS = int(os.environ.get("SPORTLAUNCH_TASK_LEASE", "300"))
PROGRAMME_LEASE_SECONDS = int(os.environ.get("SPORTLAUNCH_PROGRAMME_LEASE", "600"))


def utcnow():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.isoformat()


def worker_id():
    return f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"


def _fresh(store):
    return store._sessions()


def _claimable(data, now_iso):
    """Whether a task row's data payload may be claimed right now."""
    status = data.get("status")
    if status == "pending":
        return True
    if status == "retry_wait":
        naa = data.get("next_attempt_at") or ""
        return not naa or naa <= now_iso
    if status == "running":
        lu = data.get("lease_until") or ""
        return bool(lu) and lu < now_iso
    return False


def claim_task(store, task_id, owner, lease_seconds=TASK_LEASE_SECONDS):
    """Atomically claim a runnable task. Returns the claimed task dict, or
    None when another worker owns it or it is no longer runnable."""
    s = _fresh(store)
    try:
        row = s.get(Task, task_id)
        if row is None or row.kind != "task":
            return None
        data = dict(row.data or {})
        status = data.get("status")
        now = utcnow()
        now_iso = _iso(now)
        if not _claimable(data, now_iso):
            return None
        attempt_id = uuid.uuid4().hex[:12]
        new_data = dict(data)
        new_data.update(status="running", claimed_by=owner,
                        lease_until=_iso(now + timedelta(seconds=lease_seconds)),
                        heartbeat_at=now_iso, attempt_id=attempt_id)
        cond = [Task.id == task_id, Task.data["status"].as_string() == status]
        if status == "retry_wait":
            cond.append(sa.or_(Task.data["next_attempt_at"].as_string().is_(None),
                               Task.data["next_attempt_at"].as_string() <= now_iso))
        elif status == "running":
            cond.append(Task.data["lease_until"].as_string() < now_iso)
        res = s.execute(update(Task).where(*cond).values(data=new_data))
        s.commit()
        if res.rowcount != 1:
            return None
        # The thread-local session may hold a stale copy of this row.
        try:
            store._session().expire_all()
        except Exception:
            pass
        out = dict(new_data)
        out.update(id=task_id, created=row.created,
                   programme_id=row.programme_id)
        return out
    finally:
        s.close()


def heartbeat_task(store, task_id, attempt_id, owner,
                   lease_seconds=TASK_LEASE_SECONDS):
    """Renew a lease. Returns False when the lease was lost (expired and
    reclaimed, or the task moved on) — the caller should stop working."""
    s = _fresh(store)
    try:
        row = s.get(Task, task_id)
        if row is None:
            return False
        data = dict(row.data or {})
        if data.get("status") != "running" \
                or data.get("attempt_id") != attempt_id \
                or data.get("claimed_by") != owner:
            return False
        now = utcnow()
        data["lease_until"] = _iso(now + timedelta(seconds=lease_seconds))
        data["heartbeat_at"] = _iso(now)
        res = s.execute(update(Task).where(
            Task.id == task_id,
            Task.data["attempt_id"].as_string() == attempt_id,
        ).values(data=data))
        s.commit()
        return res.rowcount == 1
    finally:
        s.close()


def owns(store, task_id, attempt_id):
    """True while `attempt_id` still holds the task's lease."""
    if not attempt_id:
        return True
    s = _fresh(store)
    try:
        row = s.get(Task, task_id)
        data = (row.data or {}) if row is not None else {}
        return data.get("attempt_id") == attempt_id \
            and data.get("status") == "running"
    finally:
        s.close()


def recover_expired(store, programme_id=None):
    """Running tasks whose lease expired go back to pending — never a blanket
    reset: a live lease is left alone. Returns recovered task dicts."""
    now_iso = _iso(utcnow())
    recovered = []
    for t in store.find("task", status="running"):
        if programme_id and t.get("programme_id") not in (programme_id, None):
            continue
        lu = t.get("lease_until") or ""
        if lu and lu >= now_iso:
            continue                       # lease still live — another worker owns it
        notes = list(t.get("notes") or [])
        notes.append("Lease expired; recovered for retry.")
        store.update(t["id"], status="pending", claimed_by="", lease_until="",
                     heartbeat_at=t.get("heartbeat_at"), next_attempt_at="",
                     notes=notes)
        recovered.append(store.get(t["id"]))
    return recovered


def retry_wait_due(store, programme_id=None):
    """retry_wait tasks whose next_attempt_at has arrived -> pending."""
    now_iso = _iso(utcnow())
    revived = []
    for t in store.find("task", status="retry_wait"):
        if programme_id and t.get("programme_id") not in (programme_id, None):
            continue
        naa = t.get("next_attempt_at") or ""
        if naa and naa > now_iso:
            continue
        store.update(t["id"], status="pending", next_attempt_at="")
        revived.append(store.get(t["id"]))
    return revived


def has_runnable_work(store, programme_id):
    """Cheap check for the scheduler: does this programme have anything a
    worker cycle could advance (pending/due work, waiting replies, live
    leases, unhandled events)?"""
    from .runtime import PROGRAMME
    token = PROGRAMME.set(programme_id)
    try:
        for t in store.find("task"):
            st = t.get("status")
            if st in ("pending", "waiting", "needs_approval", "running"):
                return True
            if st == "retry_wait":
                naa = t.get("next_attempt_at") or ""
                if not naa or naa <= _iso(utcnow()):
                    return True
        return bool(store.find("event", handled=False))
    finally:
        PROGRAMME.reset(token)


# ---------------------------------------------------------------------------
# Named leases (programme scheduler, singletons)
# ---------------------------------------------------------------------------

def claim_lease(store, name, owner, ttl_seconds=PROGRAMME_LEASE_SECONDS):
    """Take or renew a named lease. True when `owner` holds it afterwards."""
    s = _fresh(store)
    try:
        now = utcnow()
        row = s.get(Lease, name)
        if row is None:
            row = Lease(name=name, owner=owner,
                        lease_until=now + timedelta(seconds=ttl_seconds),
                        heartbeat_at=now, created=now)
            s.add(row)
            try:
                s.commit()
                return True
            except IntegrityError:
                s.rollback()
                return False                    # lost the insert race
        lu = row.lease_until
        if lu is not None and lu.tzinfo is None:
            lu = lu.replace(tzinfo=timezone.utc)
        if row.owner != owner and lu is not None and lu > now:
            return False
        row.owner = owner
        row.lease_until = now + timedelta(seconds=ttl_seconds)
        row.heartbeat_at = now
        s.commit()
        return True
    finally:
        s.close()


def heartbeat_lease(store, name, owner, ttl_seconds=PROGRAMME_LEASE_SECONDS):
    s = _fresh(store)
    try:
        row = s.get(Lease, name)
        if row is None or row.owner != owner:
            return False
        now = utcnow()
        row.lease_until = now + timedelta(seconds=ttl_seconds)
        row.heartbeat_at = now
        s.commit()
        return True
    finally:
        s.close()


def release_lease(store, name, owner):
    s = _fresh(store)
    try:
        row = s.get(Lease, name)
        if row is not None and row.owner == owner:
            s.delete(row)
            s.commit()
    finally:
        s.close()
