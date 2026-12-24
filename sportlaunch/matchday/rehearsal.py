"""Rehearsal mode: an isolated simulation of the live programme.

A rehearsal snapshots every record kind the matchday engine reads, then runs
disruption reporting, recovery planning and readiness scoring against the
snapshot through the SAME code paths as production — via SnapshotStore, a
drop-in store-shaped object marked ``is_snapshot = True``. Nothing in a
rehearsal can send email, create approvals, book venues or touch live
records: tool-backed recovery actions return simulated results, and the only
writes that ever happen are updates to the rehearsal record itself.
"""
import uuid

from ..runtime import RT
from ..store import now
from . import disruptions, readiness, recovery

# Every kind readiness/disruption/recovery reads. Kept explicit so a rehearsal
# is a faithful copy of what matchday actually sees.
SNAPSHOT_KINDS = [
    "programme", "tournament", "team", "match", "participant",
    "organisation", "contact", "venue", "booking", "venue_doc",
    "staff_credential", "assignment", "interaction", "safety", "signoff",
    "risk_assessment", "medical_booking", "medical_credential", "medical_quote",
    "weather_check", "weather_decision", "emergency_plan", "emergency_contacts",
    "incident", "run_sheet", "budget", "obligation", "commitment", "order", "po",
    "invoice", "approval", "task", "question", "event", "audit",
    "guardian_consent", "sponsor", "outreach_campaign", "report",
    "calendar_event", "availability_request", "form", "proposal",
    "deliverable", "note", "checkin", "disruption", "recovery_plan",
]


class SnapshotStore:
    """In-memory store implementing the read/write surface matchday uses:
    find/get/kind_of/add/update/delete. Records are the same dicts Store
    returns, so snapshot fidelity is exact."""

    is_snapshot = True

    def __init__(self, snapshot=None):
        # snapshot: {kind: [record, ...]}
        self.snapshot = {k: [dict(r) for r in (v or [])]
                         for k, v in (snapshot or {}).items()}
        self._by_id = {}
        for kind, rows in self.snapshot.items():
            for r in rows:
                r.setdefault("kind", kind)
                self._by_id[r["id"]] = (kind, r)

    # -- reads -----------------------------------------------------------------
    def get(self, rid):
        hit = self._by_id.get(rid)
        return dict(hit[1]) if hit else None

    def kind_of(self, rid):
        hit = self._by_id.get(rid)
        return hit[0] if hit else None

    def find(self, kind, **match):
        rows = self.snapshot.get(kind, [])
        out = []
        for r in rows:
            if all(r.get(k) == v for k, v in match.items()):
                out.append(dict(r))
        return sorted(out, key=lambda r: (r.get("created") or "", r.get("id") or ""))

    # -- writes (snapshot only — never touches the database) --------------------
    def _index(self, kind, rec):
        self.snapshot.setdefault(kind, []).append(rec)
        self._by_id[rec["id"]] = (kind, rec)

    def add(self, kind, **data):
        rid = data.pop("id", None) or f"{kind}-{uuid.uuid4().hex[:8]}"
        created = data.pop("created", None) or now()
        rec = dict(data)
        rec.update(id=rid, created=created)
        rec.setdefault("programme_id", data.get("programme_id"))
        # upsert semantics like Store.add
        hit = self._by_id.get(rid)
        if hit:
            old_kind, old = hit
            if old_kind == kind:
                old.clear()
                old.update(rec)
                return dict(old)
            self.snapshot[old_kind].remove(old)
            del self._by_id[rid]
        self._index(kind, rec)
        return dict(rec)

    def update(self, rid, **changes):
        hit = self._by_id.get(rid)
        if hit is None:
            raise KeyError(f"unknown id {rid}")
        kind, rec = hit
        changes.pop("id", None)
        changes.pop("created", None)
        changes.pop("programme_id", None)
        rec.update(changes)
        return dict(rec)

    def update_where(self, rid, match, **changes):
        rec = self.get(rid)
        if rec is None or not all(rec.get(k) == v for k, v in match.items()):
            return None
        return self.update(rid, **changes)

    def delete(self, rid):
        hit = self._by_id.get(rid)
        if hit:
            kind, rec = hit
            self.snapshot[kind].remove(rec)
            del self._by_id[rid]

    def to_dict(self):
        return {k: [dict(r) for r in v] for k, v in self.snapshot.items()}


# -- lifecycle --------------------------------------------------------------------

def _live_store(store=None):
    return store or RT.store


def create_rehearsal(name, store=None, created_by="human"):
    """Snapshot the whole programme into an isolated rehearsal record."""
    st = _live_store(store)
    snapshot = {kind: st.find(kind) for kind in SNAPSHOT_KINDS}
    pid = next((p.get("programme_id") for rows in snapshot.values() for p in rows
                if p.get("programme_id")), None)
    return st.add("rehearsal", name=name or "Rehearsal",
                  status="active", simulated=True,
                  snapshot=snapshot, programme_id=pid,
                  created_by=created_by, created_at=now(),
                  timeline=[{"at": now(), "event": "created", "by": created_by}])


def get_rehearsal(rehearsal_id, store=None):
    st = _live_store(store)
    rec = st.get(rehearsal_id)
    if not rec or st.kind_of(rehearsal_id) != "rehearsal" or rec.get("status") == "discarded":
        raise KeyError(f"unknown rehearsal {rehearsal_id!r}")
    return rec


def list_rehearsals(store=None, status=None):
    rows = _live_store(store).find("rehearsal")
    if status:
        rows = [r for r in rows if r.get("status") == status]
    return sorted(rows, key=lambda r: r.get("created_at") or "", reverse=True)


def discard_rehearsal(rehearsal_id, store=None):
    """Discard the entire rehearsal. The snapshot is dropped; nothing it
    simulated ever touched live records."""
    st = _live_store(store)
    rec = get_rehearsal(rehearsal_id, store=st)
    st.update(rehearsal_id, status="discarded", discarded_at=now(),
              timeline=(rec.get("timeline") or []) + [{"at": now(), "event": "discarded"}])
    return st.get(rehearsal_id)


def _snap(rehearsal, store=None):
    return SnapshotStore((rehearsal.get("snapshot") or {}))


def _save(rehearsal_id, snap, store=None, event=None):
    st = _live_store(store)
    rec = st.get(rehearsal_id)
    timeline = list(rec.get("timeline") or [])
    if event:
        timeline.append({"at": now(), **event})
    st.update(rehearsal_id, snapshot=snap.to_dict(), timeline=timeline)
    return st.get(rehearsal_id)


def inject_disruption(rehearsal_id, kind, store=None, reported_by="human", **fields):
    """Report a disruption inside the rehearsal snapshot only."""
    st = _live_store(store)
    rec = get_rehearsal(rehearsal_id, store=st)
    snap = _snap(rec)
    d = disruptions.report_disruption(kind, store=snap, reported_by=reported_by,
                                      rehearsal_id=rehearsal_id, **fields)
    return _save(rehearsal_id, snap, store=st,
                 event={"event": "disruption_injected", "kind": kind, "disruption_id": d["id"]}), d


def rehearse_recovery(rehearsal_id, disruption_id, store=None, approve=True):
    """Generate a recovery plan inside the rehearsal and (optionally) execute
    its snapshot-safe actions. Tool-backed actions are always simulated."""
    st = _live_store(store)
    rec = get_rehearsal(rehearsal_id, store=st)
    snap = _snap(rec)
    plan = recovery.generate_recovery_plan(disruption_id, store=snap)
    results = []
    if approve:
        for alt in plan.get("alternatives") or []:
            for i, action in enumerate(alt.get("actions") or []):
                key = f"{alt['key']}:{i}"
                try:
                    results.append({"action_key": key,
                                    **recovery.execute_recovery_action(plan["id"], key, store=snap)})
                except Exception as exc:
                    results.append({"action_key": key, "ok": False,
                                    "status": "failed", "error": str(exc)})
    rec = _save(rehearsal_id, snap, store=st,
                event={"event": "recovery_rehearsed", "disruption_id": disruption_id,
                       "plan_id": plan["id"], "actions": len(results)})
    # reload plan from snapshot (it was mutated there)
    plan = snap.get(plan["id"]) or plan
    return rec, plan, results


def rehearsal_readiness(rehearsal_id, tournament=None, store=None):
    """Readiness computed purely against the rehearsal snapshot."""
    st = _live_store(store)
    rec = get_rehearsal(rehearsal_id, store=st)
    snap = _snap(rec)
    if tournament:
        return readiness.calculate_tournament_readiness(tournament, store=snap, live_mode=False)
    # whole-programme: readiness for every tournament found in the snapshot
    names = sorted({m.get("tournament") for m in snap.find("match") if m.get("tournament")})
    return {t: readiness.calculate_tournament_readiness(t, store=snap, live_mode=False)
            for t in names}


def compare_rehearsal(rehearsal_id, tournament=None, store=None):
    """Original (pre-rehearsal is approximated by discarding injected
    disruptions is not possible) — instead compare current snapshot readiness
    against the live programme readiness for the same tournament."""
    st = _live_store(store)
    rec = get_rehearsal(rehearsal_id, store=st)
    snap = _snap(rec)
    disruptions_now = snap.find("disruption")
    plans = snap.find("recovery_plan")
    live = None
    if tournament:
        try:
            live = readiness.calculate_tournament_readiness(tournament, store=st)
        except KeyError:
            live = None
    rehearsed = rehearsal_readiness(rehearsal_id, tournament=tournament, store=st)
    if isinstance(rehearsed, dict) and "matches" in rehearsed:
        rehearsed = {"status": rehearsed["status"], "summary": rehearsed["summary"],
                     "matches": [{"match_id": m["match_id"], "status": m["status"],
                                  "blockers": [b["requirement"] for b in m["blockers"]]}
                                 for m in rehearsed["matches"]]}
    return {
        "rehearsal_id": rehearsal_id,
        "simulated": True,
        "tournament": tournament,
        "rehearsed_readiness": rehearsed,
        "live_readiness_status": (live or {}).get("status"),
        "live_summary": (live or {}).get("summary"),
        "injected_disruptions": [{"id": d["id"], "kind": d.get("scenario"),
                                  "label": d.get("label"), "status": d.get("status")}
                                 for d in disruptions_now],
        "recovery_plans": [{"id": p["id"], "disruption_id": p.get("disruption_id"),
                            "status": p.get("status"),
                            "executed": list((p.get("executed") or {}).keys())}
                           for p in plans],
        "note": "All figures are simulated inside the rehearsal snapshot; "
                "no live records, emails, bookings or payments were affected.",
    }
