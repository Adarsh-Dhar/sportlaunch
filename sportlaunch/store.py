"""SQLite record store. The database, not agent chat memory, is the source of truth."""
import json, sqlite3, uuid
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path="sportlaunch.db"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("create table if not exists rec(id text primary key, kind text, data text)")

    def add(self, kind, **data):
        rid = data.pop("id", None) or f"{kind}-{uuid.uuid4().hex[:8]}"
        data.update(id=rid, created=now())
        self.db.execute("insert or replace into rec values(?,?,?)", (rid, kind, json.dumps(data)))
        self.db.commit()
        return data

    def get(self, rid):
        row = self.db.execute("select data from rec where id=?", (rid,)).fetchone()
        return json.loads(row[0]) if row else None

    def update(self, rid, **changes):
        data = self.get(rid)
        if data is None:
            raise KeyError(f"unknown id {rid}")
        data.update(changes)
        self.db.execute("update rec set data=? where id=?", (json.dumps(data), rid))
        self.db.commit()
        return data

    def find(self, kind, **match):
        rows = self.db.execute("select data from rec where kind=? order by rowid", (kind,))
        items = (json.loads(r[0]) for r in rows)
        return [i for i in items if all(i.get(k) == v for k, v in match.items())]
