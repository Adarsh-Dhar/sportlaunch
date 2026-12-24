"""Durable leases: atomic task claiming and programme-level mutual exclusion.

Task ownership lives in the ``task_leases`` table (one row per task, never
deleted): every claim gets a fresh ``attempt_id`` and a monotonically
increasing ``fencing_token``. Claim, heartbeat, recovery and release are all
single conditional SQL statements, so two workers racing on the same task
can never both win — only the first UPDATE/INSERT sees rowcount 1.

The task record's ``data`` payload mirrors the lease fields
(``claimed_by``, ``lease_until``, ``heartbeat_at``, ``attempt_id``,
``fencing_token``, ``next_attempt_at``, ``last_error``, ``infra_retries``)
for readability and for tasks created before the lease table existed; the
lease row is authoritative whenever it exists.
"""
import os
import socket
import uuid
from datetime import datetime, timedelta, timezone

import sqlalchemy as sa
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from .models import MODELS, Lease, TaskLease

Task = MODELS["tasks"]

# Core table handles for the conditional DML below: executing UPDATE/DELETE
# through the ORM would make SQLAlchemy re-evaluate the WHERE clause in
# Python against session objects, which breaks on naive/aware datetime
# mixes (SQLite stores naive, binds are aware). Core DML skips that.
_TaskLease = TaskLease.__table__
_Task = Task.__table__
_Lease = Lease.__table__

TASK_LEASE_SECONDS = int(os.environ.get("SPORTLAUNCH_TASK_LEASE", "300"))
PROGRAMME_LEASE_SECONDS = int(os.environ.get("SPORTLAUNCH_PROGRAMME_LEASE", "600"))


class LeaseLost(Exception):
    """This worker no longer holds the lease it was working under. Any
    in-flight agent turn must be cancelled and no further writes made."""


def utcnow():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.isoformat()


def _aware(dt):
    """SQLite returns naive datetimes; normalise to aware UTC for compares."""
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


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


def _acquire_cas(s, task_id, owner, attempt_id, now, expires, lr):
    """Take over an existing lease row via compare-and-swap on the exact
    owner/attempt/expiry this caller observed: if any other worker touched
    the row first, rowcount is 0 and we lose. Works for expired leases and
    for stale leases left behind by a finished turn. Returns the new fencing
    token, or None when someone else won."""
    res = s.execute(update(_TaskLease).where(
        _TaskLease.c.task_id == task_id,
        _TaskLease.c.owner == lr.owner,
        _TaskLease.c.attempt_id == lr.attempt_id,
        _TaskLease.c.expires_at == lr.expires_at,
    ).values(owner=owner, attempt_id=attempt_id,
             fencing_token=_TaskLease.c.fencing_token + 1,
             expires_at=expires, heartbeat_at=now))
    if res.rowcount != 1:
        return None
    return s.execute(select(TaskLease.fencing_token).where(
        TaskLease.task_id == task_id)).scalar()


def _acquire(s, task_id, programme_id, owner, attempt_id, now, ttl, lr):
    """Insert a fresh lease row or CAS-take an existing one. Returns the
    fencing token, or None when the CAS lost."""
    expires = now + timedelta(seconds=ttl)
    if lr is None:
        s.add(TaskLease(task_id=task_id, programme_id=programme_id,
                        owner=owner, attempt_id=attempt_id, fencing_token=1,
                        expires_at=expires, heartbeat_at=now, created_at=now))
        try:
            s.flush()
        except IntegrityError:
            s.rollback()                    # lost the insert race
            lr = s.get(TaskLease, task_id)
            if lr is None:
                return None
            return _acquire_cas(s, task_id, owner, attempt_id, now, expires, lr)
        return 1
    return _acquire_cas(s, task_id, owner, attempt_id, now, expires, lr)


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
        lr = s.get(TaskLease, task_id)
        if lr is not None:
            exp = _aware(lr.expires_at)
            if exp is not None and exp > now:
                # A live lease row means a worker still owns this task —
                # fail closed whatever the task's data status says. The only
                # way through is the owner releasing the lease (which expires
                # the row) or the lease lapsing on its own.
                return None
            # An expired lease row is claimable for any claimable status; the
            # CAS below re-asserts the exact row we observed.
        attempt_id = uuid.uuid4().hex[:12]
        token = _acquire(s, task_id, row.programme_id, owner, attempt_id,
                         now, lease_seconds, lr)
        if token is None:
            return None
        new_data = dict(data)
        new_data.update(status="running", claimed_by=owner,
                        lease_until=_iso(now + timedelta(seconds=lease_seconds)),
                        heartbeat_at=now_iso, attempt_id=attempt_id,
                        fencing_token=token)
        cond = [_Task.c.id == task_id,
                _Task.c.data["status"].as_string() == status]
        if status == "retry_wait":
            cond.append(sa.or_(_Task.c.data["next_attempt_at"].as_string().is_(None),
                               _Task.c.data["next_attempt_at"].as_string() <= now_iso))
        elif status == "running":
            cond.append(_Task.c.data["lease_until"].as_string() < now_iso)
        res = s.execute(update(_Task).where(*cond).values(data=new_data))
        if res.rowcount != 1:
            s.rollback()                    # lease insert/cas rolled back too
            return None
        s.commit()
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
                   fencing_token=None, lease_seconds=TASK_LEASE_SECONDS):
    """Renew a lease. The UPDATE itself re-asserts task id, owner, attempt id,
    fencing token and an unexpired lease — returns False the moment ownership
    is lost so the caller can cancel the agent turn immediately."""
    s = _fresh(store)
    try:
        now = utcnow()
        expires = now + timedelta(seconds=lease_seconds)
        cond = [_TaskLease.c.task_id == task_id,
                _TaskLease.c.owner == owner,
                _TaskLease.c.attempt_id == attempt_id,
                _TaskLease.c.expires_at > now]
        if fencing_token is not None:
            cond.append(_TaskLease.c.fencing_token == fencing_token)
        res = s.execute(update(_TaskLease).where(*cond).values(
            heartbeat_at=now, expires_at=expires))
        if res.rowcount != 1:
            s.rollback()
            return False
        row = s.get(Task, task_id)
        data = dict(row.data or {}) if row is not None else {}
        owned = row is not None and data.get("status") == "running" \
            and data.get("attempt_id") == attempt_id \
            and data.get("claimed_by") == owner \
            and (fencing_token is None
                 or data.get("fencing_token") == fencing_token)
        if not owned:
            # The task moved on without us (e.g. a decision written through
            # an unguarded path). We verified above that the lease ROW is
            # still ours, so expire it now — an explicit release — instead of
            # leaving a dead lease that would block the pending task.
            s.execute(update(_TaskLease).where(
                _TaskLease.c.task_id == task_id,
                _TaskLease.c.owner == owner,
                _TaskLease.c.attempt_id == attempt_id,
            ).values(expires_at=now))
            s.commit()
            return False                    # task moved on; lease is moot
        data["lease_until"] = _iso(expires)
        data["heartbeat_at"] = _iso(now)
        # Conditional UPDATE: the WHERE clause re-asserts status, attempt,
        # owner and fencing token so a concurrent writer cannot be
        # overwritten with this stale snapshot.
        conds = [_Task.c.id == task_id,
                 _Task.c.data["status"].as_string() == "running",
                 _Task.c.data["attempt_id"].as_string() == attempt_id,
                 _Task.c.data["claimed_by"].as_string() == owner]
        if fencing_token is not None:
            conds.append(_Task.c.data["fencing_token"].as_integer()
                         == fencing_token)
        res = s.execute(update(_Task).where(*conds).values(data=data))
        if res.rowcount != 1:
            # Lost a race between the read and the write: release our lease
            # row and fail closed rather than resurrect stale state.
            s.execute(update(_TaskLease).where(
                _TaskLease.c.task_id == task_id,
                _TaskLease.c.owner == owner,
                _TaskLease.c.attempt_id == attempt_id,
            ).values(expires_at=now))
            s.commit()
            return False
        s.commit()
        return True
    finally:
        s.close()


def release_task(store, task_id, attempt_id, owner, fencing_token=None):
    """Owner-initiated release: expire our own lease row so the task can be
    claimed immediately instead of waiting out the TTL. Conditional on
    owner/attempt/(fencing token) — a stale worker cannot release a lease it
    no longer holds. Returns True when this worker's lease was released."""
    s = _fresh(store)
    try:
        now = utcnow()
        cond = [_TaskLease.c.task_id == task_id,
                _TaskLease.c.owner == owner,
                _TaskLease.c.attempt_id == attempt_id,
                _TaskLease.c.expires_at > now]
        if fencing_token is not None:
            cond.append(_TaskLease.c.fencing_token == fencing_token)
        res = s.execute(update(_TaskLease).where(*cond).values(expires_at=now))
        s.commit()
        return res.rowcount == 1
    finally:
        s.close()


def owns(store, task_id, attempt_id):
    """True while `attempt_id` still holds the task's lease (legacy data-only
    check, kept for callers without a fencing token)."""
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


def still_owns(store, task_id, attempt_id, fencing_token=None, owner=None):
    """Side-effect precondition: the lease row must be live and match this
    worker's attempt/fencing token, and the task must still be running under
    the same attempt. Used by the policy gate before any side-effecting tool."""
    if not attempt_id:
        return True
    s = _fresh(store)
    try:
        lr = s.get(TaskLease, task_id)
        if lr is None:
            return owns(store, task_id, attempt_id)   # pre-migration lease
        if lr.attempt_id != attempt_id \
                or _aware(lr.expires_at) is None \
                or _aware(lr.expires_at) <= utcnow():
            return False
        if fencing_token is not None and lr.fencing_token != fencing_token:
            return False
        if owner is not None and lr.owner != owner:
            return False
        row = s.get(Task, task_id)
        data = (row.data or {}) if row is not None else {}
        # The lease row is authoritative, but the task's mirrored fields must
        # agree too — a data payload claiming a different owner or fencing
        # token means this worker is stale even if the row looks right.
        return data.get("status") == "running" \
            and data.get("attempt_id") == attempt_id \
            and (owner is None or data.get("claimed_by") == owner) \
            and (fencing_token is None
                 or data.get("fencing_token") == fencing_token)
    finally:
        s.close()


def guarded_task_update(store, task_id, attempt_id, owner,
                        fencing_token=None, **changes):
    """Atomic task-state write for the lease holder.

    The UPDATE's WHERE clause re-asserts running status, attempt id and owner,
    and the lease row is re-checked in the same transaction — a stale worker
    gets None instead of silently overwriting the new owner's task. When the
    new status leaves ``running``, the lease row is expired in the same
    transaction so the next claim can take over immediately (the fencing
    token keeps increasing — the row is never deleted)."""
    s = _fresh(store)
    try:
        row = s.get(Task, task_id)
        if row is None or row.kind != "task":
            return None
        now = utcnow()
        # Lock the lease row for the rest of this transaction (Postgres;
        # SQLite ignores FOR UPDATE): a concurrent claim/heartbeat CAS on the
        # same row waits until our task write commits, so a takeover can never
        # interleave between the ownership check and the protected UPDATE.
        lr = s.get(TaskLease, task_id, with_for_update=True)
        if lr is None or lr.owner != owner or lr.attempt_id != attempt_id \
                or _aware(lr.expires_at) is None \
                or _aware(lr.expires_at) <= now \
                or (fencing_token is not None
                    and lr.fencing_token != fencing_token):
            return None
        data = dict(row.data or {})
        if data.get("status") != "running" \
                or data.get("attempt_id") != attempt_id \
                or data.get("claimed_by") != owner:
            return None
        new_data = dict(data)
        new_data.update(changes)
        res = s.execute(update(_Task).where(
            _Task.c.id == task_id,
            _Task.c.data["status"].as_string() == "running",
            _Task.c.data["attempt_id"].as_string() == attempt_id,
            _Task.c.data["claimed_by"].as_string() == owner,
        ).values(data=new_data))
        if res.rowcount != 1:
            s.rollback()
            return None
        if new_data.get("status", "running") != "running":
            s.execute(update(_TaskLease).where(
                _TaskLease.c.task_id == task_id,
                _TaskLease.c.attempt_id == attempt_id,
                _TaskLease.c.owner == owner,
            ).values(expires_at=now))
        s.commit()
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


def recover_expired(store, programme_id=None):
    """Running tasks whose lease expired go back to pending — never a blanket
    reset: a live lease is left alone. Returns recovered task dicts."""
    now = utcnow()
    now_iso = _iso(now)
    recovered = []
    s = _fresh(store)
    try:
        # 1) Tasks with a lease row: fence out the stale owner atomically —
        #    the conditional UPDATE only lands while the SAME owner/attempt
        #    still holds the expired lease, so a worker that was already
        #    reclaimed can never be "recovered" over the new owner.
        expired = s.scalars(select(TaskLease).where(
            TaskLease.expires_at <= now)).all()
        for lr in expired:
            if programme_id and lr.programme_id not in (programme_id, None):
                continue
            res = s.execute(update(_TaskLease).where(
                _TaskLease.c.task_id == lr.task_id,
                _TaskLease.c.owner == lr.owner,
                _TaskLease.c.attempt_id == lr.attempt_id,
                _TaskLease.c.expires_at <= now,
            ).values(fencing_token=_TaskLease.c.fencing_token + 1))
            if res.rowcount != 1:
                continue                        # already reclaimed — leave it
            t_row = s.get(Task, lr.task_id)
            tdata = dict(t_row.data or {}) if t_row is not None else {}
            if t_row is None or tdata.get("status") != "running" \
                    or tdata.get("attempt_id") != lr.attempt_id:
                continue
            new_data = dict(tdata)
            new_data.update(status="pending", claimed_by="", lease_until="",
                            next_attempt_at="",
                            notes=list(tdata.get("notes") or []) +
                            ["Lease expired; recovered for retry."])
            res2 = s.execute(update(_Task).where(
                _Task.c.id == lr.task_id,
                _Task.c.data["status"].as_string() == "running",
                _Task.c.data["attempt_id"].as_string() == lr.attempt_id,
            ).values(data=new_data))
            if res2.rowcount == 1:
                recovered.append(dict(new_data, id=lr.task_id,
                                      created=t_row.created,
                                      programme_id=t_row.programme_id))
        s.commit()
        # 2) Legacy running tasks with an expired data-level lease and no
        #    lease row (pre-migration rows). The conditional UPDATE re-asserts
        #    the expiry so two recoverers cannot both win.
        for t in store.find("task", status="running"):
            if programme_id and t.get("programme_id") not in (programme_id, None):
                continue
            lr = s.get(TaskLease, t["id"])
            if lr is not None and _aware(lr.expires_at) is not None \
                    and _aware(lr.expires_at) > now:
                continue                        # live lease: leave it alone
            t_row = s.get(Task, t["id"])
            if t_row is None:
                continue
            tdata = dict(t_row.data or {})
            lu = tdata.get("lease_until") or ""
            if lu and lu >= now_iso:
                continue                        # lease still live
            new_data = dict(tdata)
            new_data.update(status="pending", claimed_by="", lease_until="",
                            next_attempt_at="",
                            notes=list(tdata.get("notes") or []) +
                            ["Lease expired; recovered for retry."])
            res = s.execute(update(_Task).where(
                _Task.c.id == t["id"],
                _Task.c.data["status"].as_string() == "running",
                sa.or_(_Task.c.data["lease_until"].as_string().is_(None),
                       _Task.c.data["lease_until"].as_string() == "",
                       _Task.c.data["lease_until"].as_string() < now_iso),
            ).values(data=new_data))
            if res.rowcount == 1:
                recovered.append(dict(new_data, id=t["id"],
                                      created=t_row.created,
                                      programme_id=t_row.programme_id))
        s.commit()
        # The thread-local session may hold stale copies of recovered rows.
        try:
            store._session().expire_all()
        except Exception:
            pass
        return recovered
    finally:
        s.close()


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
    """Take or renew a named lease. True when `owner` holds it afterwards.

    The take-over is a compare-and-swap: the UPDATE only lands while the row
    still carries the owner/expiry this caller observed, so two workers can
    never both claim an expired lease."""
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
                s.rollback()                # lost the insert race
                row = s.get(Lease, name)
                if row is None:
                    return False
        lu = _aware(row.lease_until)
        if row.owner != owner and lu is not None and lu > now:
            return False
        res = s.execute(update(_Lease).where(
            _Lease.c.name == name,
            _Lease.c.owner == row.owner,
            _Lease.c.lease_until == row.lease_until,
        ).values(owner=owner,
                 lease_until=now + timedelta(seconds=ttl_seconds),
                 heartbeat_at=now))
        s.commit()
        return res.rowcount == 1
    finally:
        s.close()


def heartbeat_lease(store, name, owner, ttl_seconds=PROGRAMME_LEASE_SECONDS):
    """Renew a named lease. False when `owner` no longer holds it — including
    an expired lease that must not be silently resurrected."""
    s = _fresh(store)
    try:
        now = utcnow()
        row = s.get(Lease, name)
        if row is None or row.owner != owner:
            return False
        lu = _aware(row.lease_until)
        if lu is not None and lu <= now:
            return False                    # expired: fail closed
        res = s.execute(update(_Lease).where(
            _Lease.c.name == name,
            _Lease.c.owner == owner,
            _Lease.c.lease_until == row.lease_until,
        ).values(lease_until=now + timedelta(seconds=ttl_seconds),
                 heartbeat_at=now))
        s.commit()
        return res.rowcount == 1
    finally:
        s.close()


def release_lease(store, name, owner):
    """Delete a named lease — only ever the caller's own (owner in WHERE)."""
    s = _fresh(store)
    try:
        s.execute(delete(_Lease).where(_Lease.c.name == name,
                                       _Lease.c.owner == owner))
        s.commit()
    finally:
        s.close()
