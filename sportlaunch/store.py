"""SQLite record store. The database, not agent chat memory, is the source of truth."""
import contextlib, json, sqlite3, uuid
from datetime import datetime, timezone


class DuplicateKey(ValueError):
    """A unique (kind, key) constraint rejected an insert."""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path="sportlaunch.db"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("create table if not exists rec(id text primary key, kind text, data text)")
        self.db.execute("create table if not exists uniq(scope text, key text, rid text,"
                        " primary key(scope, key))")
        self._tx_depth = 0

    @contextlib.contextmanager
    def tx(self):
        """Atomic multi-write: everything inside commits together or not at all,
        so e.g. a booking and its financial commitment can never diverge."""
        outer = self._tx_depth == 0
        self._tx_depth += 1
        if outer:
            self.db.execute("begin immediate")
        try:
            yield
        except Exception:
            self._tx_depth -= 1
            if outer:
                self.db.rollback()
            raise
        else:
            self._tx_depth -= 1
            if outer:
                self.db.commit()

    def add(self, kind, **data):
        rid = data.pop("id", None) or f"{kind}-{uuid.uuid4().hex[:8]}"
        data.update(id=rid, created=now())
        self.db.execute("insert or replace into rec values(?,?,?)", (rid, kind, json.dumps(data)))
        if self._tx_depth == 0:
            self.db.commit()
        return data

    def add_unique(self, kind, key, **data):
        """Insert guarded by a unique (kind, key) row — database-level idempotency.
        Raises DuplicateKey when the key already exists."""
        rid = data.pop("id", None) or f"{kind}-{uuid.uuid4().hex[:8]}"
        data.update(id=rid, created=now())
        try:
            self.db.execute("insert into uniq values(?,?,?)", (kind, key, rid))
            self.db.execute("insert into rec values(?,?,?)", (rid, kind, json.dumps(data)))
        except sqlite3.IntegrityError as exc:
            if self._tx_depth == 0:
                self.db.rollback()
            raise DuplicateKey(str(exc))
        if self._tx_depth == 0:
            self.db.commit()
        return data

    def get(self, rid):
        row = self.db.execute("select data from rec where id=?", (rid,)).fetchone()
        return json.loads(row[0]) if row else None

    def kind_of(self, rid):
        row = self.db.execute("select kind from rec where id=?", (rid,)).fetchone()
        return row[0] if row else None

    def update(self, rid, **changes):
        data = self.get(rid)
        if data is None:
            raise KeyError(f"unknown id {rid}")
        data.update(changes)
        self.db.execute("update rec set data=? where id=?", (json.dumps(data), rid))
        if self._tx_depth == 0:
            self.db.commit()
        return data

    def find(self, kind, **match):
        rows = self.db.execute("select data from rec where kind=? order by rowid", (kind,))
        items = (json.loads(r[0]) for r in rows)
        return [i for i in items if all(i.get(k) == v for k, v in match.items())]
