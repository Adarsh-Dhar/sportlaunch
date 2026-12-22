"""Import legacy per-file SQLite databases into the shared database.

Each old ``*.db`` file held exactly one programme in generic ``rec``/``uniq``
tables. This tool reads every record, creates (or reuses) the programme it
belonged to, and re-inserts the records with the correct ``programme_id``.

- Legacy record ids are preserved so internal references keep working.
- On an id collision with a *different* source, the record gets a suffixed id
  and every string reference to the old id inside imported payloads is
  rewritten.
- Idempotent: records already imported from the same file are skipped, and
  ``uniq`` rows become ``idempotency_keys`` rows guarded by their PK.
- ``--dry-run`` reports counts without writing anything.
- Source files are never modified or deleted.
"""
import hashlib
import json
import sqlite3
from pathlib import Path

from .models import IdempotencyKey
from .runtime import PROGRAMME
from .store import Store, now


def _legacy_rows(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        if "rec" not in tables:
            return [], []
        recs = [{"id": r[0], "kind": r[1], "data": json.loads(r[2] or "{}")}
                for r in con.execute("select id, kind, data from rec order by rowid")]
        uniq = con.execute("select scope, key, rid from uniq").fetchall() if "uniq" in tables else []
        return recs, uniq
    finally:
        con.close()


def _remap(obj, mapping):
    """Deep-copy obj replacing exact string matches of remapped ids."""
    if isinstance(obj, str):
        return mapping.get(obj, obj)
    if isinstance(obj, list):
        return [_remap(x, mapping) for x in obj]
    if isinstance(obj, dict):
        return {k: _remap(v, mapping) for k, v in obj.items()}
    return obj


def _is_dup(store, rid, fname):
    cur = store.get(rid)
    return cur is not None and cur.get("legacy_source") == fname


def import_file(path, store, dry_run=False):
    path = Path(path)
    fname = path.name
    recs, uniq = _legacy_rows(path)
    report = {"file": fname, "imported": 0, "duplicates": 0, "remapped": 0,
              "skipped": 0, "failed": 0, "records": len(recs), "uniq": len(uniq)}
    if not recs:
        report["note"] = "no rec table or empty"
        return report

    token = PROGRAMME.set(None)          # unscoped probes while deciding ids
    try:
        prog_rows = [r for r in recs if r["kind"] == "programme"]
        first_prog = prog_rows[0] if prog_rows else None
        existing_prog = next((p for p in store.find("programme")
                              if p.get("legacy_source") == fname), None)

        # Pass 1: decide the final id of every record.
        id_map = {}
        for r in recs:
            rid = r["id"]
            if _is_dup(store, rid, fname):
                continue
            cur = store.get(rid)
            if cur is None:
                id_map[rid] = rid
            else:
                suffix = hashlib.sha1(fname.encode()).hexdigest()[:6]
                new_id, n = f"{rid}~{suffix}", 2
                while store.get(new_id) is not None:
                    new_id, n = f"{rid}~{suffix}{n}", n + 1
                id_map[rid] = new_id
                report["remapped"] += 1

        if dry_run:
            report["duplicates"] = sum(1 for r in recs if _is_dup(store, r["id"], fname))
            report["imported"] = report["records"] - report["duplicates"] - len(prog_rows[1:])
            return report

        # The programme row itself (created once, reused on re-runs).
        if existing_prog:
            pid = existing_prog["id"]
        elif first_prog is not None:
            fields = {k: v for k, v in first_prog["data"].items() if k != "id"}
            prog = store.add("programme", id=id_map.get(first_prog["id"], first_prog["id"]),
                             legacy_source=fname, legacy_id=first_prog["id"],
                             **_remap(fields, id_map))
            pid = prog["id"]
            id_map[first_prog["id"]] = pid
        else:
            pid = store.add("programme", goal=f"Imported {fname}", budget=0,
                            mode="imported", legacy_source=fname)["id"]

        done_prog = first_prog["id"] if first_prog else None
        PROGRAMME.set(pid)
        for r in recs:
            rid = r["id"]
            if rid == done_prog:
                continue                  # programme row handled above
            if _is_dup(store, rid, fname):
                report["duplicates"] += 1
                continue
            if r["kind"] == "programme":
                report["skipped"] += 1    # extra programme rows: not expected
                continue
            fields = {k: v for k, v in r["data"].items() if k != "id"}
            new_id = id_map.get(rid, rid)
            try:
                store.add(r["kind"], id=new_id, legacy_source=fname,
                          legacy_id=rid if new_id != rid else "",
                          **_remap(fields, id_map))
                report["imported"] += 1
            except Exception as exc:
                report["failed"] += 1
                report.setdefault("errors", []).append(f"{rid}: {exc}")

        # uniq rows -> idempotency_keys (PK-guarded, so re-runs skip them)
        s = store._session()
        for scope, key, rid in uniq:
            try:
                with store._atomic() as sess:
                    sess.add(IdempotencyKey(programme_id=pid, scope=scope, key=key,
                                            record_id=id_map.get(rid, rid), created=now()))
            except Exception:
                report["duplicates"] += 1
        return report
    finally:
        PROGRAMME.reset(token)


def import_files(paths=None, dry_run=False, store=None):
    store = store or Store()
    if paths is None:
        paths = sorted(Path.cwd().glob("*.db"))
    reports = [import_file(p, store, dry_run=dry_run) for p in paths]
    for r in reports:
        print(f"{r['file']}: imported={r['imported']} duplicates={r['duplicates']} "
              f"remapped={r['remapped']} skipped={r['skipped']} failed={r['failed']} "
              f"(of {r['records']} records, {r['uniq']} keys)")
        for e in r.get("errors", [])[:10]:
            print(f"   ! {e}")
    total = {k: sum(r[k] for r in reports) for k in
             ("imported", "duplicates", "remapped", "skipped", "failed")}
    print("TOTAL:", total)
    return reports
