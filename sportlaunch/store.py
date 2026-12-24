"""Record store. The database, not agent chat memory, is the source of truth.

Backed by SQLAlchemy: PostgreSQL in normal operation (DATABASE_URL), with a
SQLite file adapter for tests and offline demos. Every record belongs to a
programme (``programme_id`` foreign key); the active programme comes from
``runtime.PROGRAMME`` and scopes every read and write, so one programme's
agents can never see another programme's records.
"""
import contextlib
import threading
import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from . import db as _db
from .models import (Base, GLOBAL_KINDS, IdempotencyKey, KIND_TABLE, MODELS,
                     PROGRAMME_COLUMNS, RecordLocator)
from .runtime import PROGRAMME


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class DuplicateKey(ValueError):
    """A unique (programme, kind, key) constraint rejected an insert."""


class Store:
    def __init__(self, path=None):
        self.url = _db.resolve_url(path)
        self.engine = _db.engine_for(self.url)
        _db.ensure_schema(self.engine)
        self._sessions = _db.session_factory(self.url)
        self._local = threading.local()

    # -- session / transaction plumbing ------------------------------------
    def _session(self):
        s = getattr(self._local, "session", None)
        if s is None:
            s = self._sessions()
            self._local.session = s
        return s

    def _depth(self):
        return getattr(self._local, "tx_depth", 0)

    @contextlib.contextmanager
    def _atomic(self):
        """One write (or a few) committed together; joins an open tx() as a
        SAVEPOINT so a failure cannot leave half a write behind."""
        s = self._session()
        if self._depth() == 0:
            s.rollback()    # clear any leftover read tx or failed-commit state
            s.begin()
            try:
                yield s
                s.commit()
            except Exception:
                s.rollback()
                raise
        else:
            # Inside tx(): join the outer transaction. SQLAlchemy's
            # begin_nested() "takes over" and commits early when the outer
            # transaction has no flushed work yet, so plain participation is
            # both safer and still atomic (any error rolls back the whole tx).
            yield s

    @contextlib.contextmanager
    def tx(self):
        """Atomic multi-write: everything inside commits together or not at all,
        so e.g. a booking and its financial commitment can never diverge."""
        s = self._session()
        depth = self._depth()
        self._local.tx_depth = depth + 1
        try:
            if depth == 0:
                s.rollback()
                s.begin()
                try:
                    yield
                    s.commit()
                except Exception:
                    s.rollback()
                    raise
            else:
                yield
        finally:
            self._local.tx_depth = depth

    # -- programme scoping ---------------------------------------------------
    def _scope(self):
        return PROGRAMME.get()

    def _pid_for(self, kind, explicit=None):
        if kind == "programme":
            return explicit  # set by caller to the new record's own id
        if kind in GLOBAL_KINDS:
            return None
        return explicit or self._scope()

    def _visible(self, programme_id):
        scope = self._scope()
        return scope is None or programme_id is None or programme_id == scope

    # -- helpers -------------------------------------------------------------
    @staticmethod
    def _table_for(kind):
        return MODELS[KIND_TABLE.get(kind, "records")]

    @staticmethod
    def _row_dict(row):
        data = dict(row.data or {})
        data.update(id=row.id, created=row.created)
        if row.programme_id is not None:
            data["programme_id"] = row.programme_id
        return data

    def _programme_cols(self, model, data):
        if model.__tablename__ != "programmes":
            return {}
        return {c: data.get(c) for c in PROGRAMME_COLUMNS}

    def _insert(self, s, kind, rid, pid, data, created):
        model = self._table_for(kind)
        row = model(id=rid, kind=kind, programme_id=pid, data=data, created=created,
                    **self._programme_cols(model, data))
        s.add(row)
        s.add(RecordLocator(id=rid, table_name=model.__tablename__, programme_id=pid))
        s.flush()
        return self._row_dict(row)

    @staticmethod
    def _clean(s):
        """A failed flush/commit leaves the Session needing rollback before any
        further use; reads must not trip over that state."""
        if not s.is_active:
            s.rollback()

    def _release_read(self):
        """Read-only calls leave the Session's transaction open, which pins a
        pooled connection for the lifetime of the thread. Roll it back so the
        connection returns to the pool — but never inside tx()/_atomic, where
        the open transaction is the caller's."""
        if self._depth() == 0:
            s = getattr(self._local, "session", None)
            if s is not None:
                s.rollback()

    def _locate(self, rid):
        s = self._session()
        self._clean(s)
        loc = s.get(RecordLocator, rid)
        if loc is None:
            return None, None
        row = s.get(MODELS[loc.table_name], rid)
        return loc, row

    # -- public API (same shape as the old SQLite store) ----------------------
    def add(self, kind, **data):
        rid = data.pop("id", None) or f"{kind}-{uuid.uuid4().hex[:8]}"
        created = data.pop("created", None) or _now()
        pid = self._pid_for(kind, data.pop("programme_id", None))
        if kind == "programme":
            pid = rid
        with self._atomic() as s:
            # add() is an upsert, matching the old "insert or replace" semantics:
            # deterministic ids (safety-*, gmail-sync, bookings) get overwritten.
            loc, old = self._locate(rid)
            table = self._table_for(kind)
            if old is not None and loc.table_name == table.__tablename__:
                old.data = data
                old.created = created
                old.programme_id = pid
                old.kind = kind
                for c, v in self._programme_cols(table, data).items():
                    setattr(old, c, v)
                loc.programme_id = pid
                s.flush()
                return self._row_dict(old)
            if old is not None:
                s.delete(old)
                s.delete(loc)
                s.flush()
            return self._insert(s, kind, rid, pid, data, created)

    def add_unique(self, kind, key, **data):
        """Insert guarded by a unique (programme, kind, key) row — database-level
        idempotency. Raises DuplicateKey when the key already exists."""
        rid = data.pop("id", None) or f"{kind}-{uuid.uuid4().hex[:8]}"
        created = data.pop("created", None) or _now()
        pid = self._pid_for(kind, data.pop("programme_id", None))
        if kind == "programme":
            pid = rid
        try:
            with self._atomic() as s:
                s.add(IdempotencyKey(programme_id=pid or "", scope=kind, key=key,
                                     record_id=rid, created=created))
                return self._insert(s, kind, rid, pid, data, created)
        except IntegrityError as exc:
            raise DuplicateKey(str(exc))

    def get(self, rid):
        _, row = self._locate(rid)
        out = None
        if row is not None and self._visible(row.programme_id):
            out = self._row_dict(row)
        self._release_read()
        return out

    def kind_of(self, rid):
        _, row = self._locate(rid)
        out = row.kind if row is not None and self._visible(row.programme_id) else None
        self._release_read()
        return out

    def update_where(self, rid, match, **changes):
        """Atomically update a record only while its data still matches every
        ``match`` field -> value pair. The WHERE clause — not a prior read —
        decides, so two workers can never both win a state transition (e.g.
        failed -> started). Returns the updated row dict, or None when the
        precondition no longer holds."""
        changes.pop("id", None)
        changes.pop("created", None)
        changes.pop("programme_id", None)
        with self._atomic() as s:
            loc, row = self._locate(rid)
            if row is None or not self._visible(row.programme_id):
                return None
            table = MODELS[loc.table_name].__table__
            data = dict(row.data or {})
            data.update(changes)
            conds = [table.c.id == rid]
            for k, v in match.items():
                conds.append(table.c.data[k].as_string() == str(v))
            res = s.execute(sa.update(table).where(*conds).values(data=data))
            if res.rowcount != 1:
                s.rollback()
                return None
            s.flush()
        return self.get(rid)

    def update(self, rid, **changes):
        changes.pop("id", None)
        changes.pop("created", None)
        changes.pop("programme_id", None)
        with self._atomic() as s:
            _, row = self._locate(rid)
            if row is None or not self._visible(row.programme_id):
                raise KeyError(f"unknown id {rid}")
            data = dict(row.data or {})
            data.update(changes)
            row.data = data
            for c in PROGRAMME_COLUMNS:
                if hasattr(row, c):
                    setattr(row, c, data.get(c))
            s.flush()
            return self._row_dict(row)

    def delete(self, rid):
        with self._atomic() as s:
            loc, row = self._locate(rid)
            if row is not None:
                s.delete(row)
            if loc is not None:
                s.delete(loc)

    def find(self, kind, **match):
        model = self._table_for(kind)
        s = self._session()
        self._clean(s)
        q = sa.select(model).where(model.kind == kind)
        scope = None if kind in GLOBAL_KINDS else self._scope()
        if scope is not None:
            q = q.where(sa.or_(model.programme_id == scope, model.programme_id.is_(None)))
        rows = s.scalars(q.order_by(model.created, model.id)).all()
        items = [self._row_dict(r) for r in rows]
        self._release_read()
        return [i for i in items if all(i.get(k) == v for k, v in match.items())]

    # -- programme helpers ----------------------------------------------------
    def programmes(self):
        return self.find("programme")
