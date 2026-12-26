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

from ..runtime import PROGRAMME, RT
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

    def __init__(self, snapshot=None, programme_id=None):
        # snapshot: {kind: [record, ...]}
        self.programme_id = programme_id
        self.snapshot = {k: [dict(r) for r in (v or [])]
                         for k, v in (snapshot or {}).items()}
        self._by_id = {}
        for kind, rows in self.snapshot.items():
            for r in rows:
                # NB: do not stamp "kind" onto the record — live Store records
                # don't carry it, and safety digests must match byte-for-byte.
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
        if rec.get("programme_id") is None:
            rec["programme_id"] = self.programme_id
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


def create_rehearsal(name, store=None, created_by="human", programme_id=None):
    """Snapshot the whole programme into an isolated rehearsal record.

    The snapshot is pinned to a single programme: records from other
    programmes are never copied in, even when the caller is not inside a
    ``scoped(pid)`` block (Store.find returns every programme unscoped)."""
    st = _live_store(store)
    pid = programme_id or PROGRAMME.get()
    snapshot = {}
    for kind in SNAPSHOT_KINDS:
        rows = st.find(kind)
        if pid is not None:
            # mirror Store.find visibility: own programme plus unscoped rows
            rows = [r for r in rows if r.get("programme_id") in (None, pid)]
        snapshot[kind] = rows
    if pid is None:
        pids = {r.get("programme_id") for rows in snapshot.values() for r in rows
                if r.get("programme_id")}
        if len(pids) > 1:
            raise ValueError("programme scope required: snapshot would mix "
                             f"{len(pids)} programmes")
        pid = next(iter(pids), None)
    # baseline readiness BEFORE any injection, computed on the snapshot itself
    # so compare_rehearsal has a true before/after rather than a guess.
    baseline = {}
    snap0 = SnapshotStore(snapshot, programme_id=pid)
    for t in sorted({m.get("tournament") for m in snap0.find("match")
                     if m.get("tournament")}):
        try:
            r = readiness.calculate_tournament_readiness(t, store=snap0,
                                                         live_mode=False)
            baseline[t] = _trim_readiness(r)
        except Exception:
            baseline[t] = None
    return st.add("rehearsal", name=name or "Rehearsal",
                  status="active", simulated=True,
                  snapshot=snapshot, programme_id=pid,
                  baseline_readiness=baseline,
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


def _trim_readiness(r):
    """Compact readiness payload: per-match status plus blocker detail, without
    the full checks array. Safe to persist as a baseline and to return from
    compare — small enough for the rehearsal record, rich enough for a
    human-readable before/after."""
    if not isinstance(r, dict):
        return r
    return {
        "status": r.get("status"),
        "summary": r.get("summary"),
        "matches": [{
            "match_id": m.get("match_id"), "date": m.get("date"),
            "slot": m.get("slot"), "stage": m.get("stage"),
            "team_a": m.get("team_a"), "team_b": m.get("team_b"),
            "match_status": m.get("match_status"),
            "status": m.get("status"),
            "blockers": [{
                "key": b.get("key"), "requirement": b.get("requirement"),
                "mandatory": b.get("mandatory"), "reason": b.get("reason"),
                "responsible_agent": b.get("responsible_agent"),
                "recommended_action": b.get("recommended_action"),
            } for b in (m.get("blockers") or [])],
        } for m in (r.get("matches") or [])],
    }


def _snap(rehearsal, store=None):
    return SnapshotStore((rehearsal.get("snapshot") or {}),
                         programme_id=rehearsal.get("programme_id"))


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
    its actions through the SAME approval path production uses — recovery
    approval records are created and decided inside the snapshot, so the
    rehearsal exercises the real flow while remaining fully isolated. Tool-
    backed actions are always simulated."""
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
                    ap = recovery.request_recovery_approval(
                        plan["id"], key, store=snap, requested_by="rehearsal")
                    res = recovery.decide_recovery_approval(
                        ap["id"], True, store=snap, decided_by="rehearsal")
                    results.append({"action_key": key,
                                    "decision": res.get("decision"),
                                    **(res.get("result") or {})})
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
    """Compare three readiness figures for the same tournament: the recorded
    baseline (snapshot state at rehearsal creation), the current rehearsed
    state (after injected disruptions and recovery), and the live programme.
    Live records are never touched by anything the rehearsal did."""
    st = _live_store(store)
    rec = get_rehearsal(rehearsal_id, store=st)
    snap = _snap(rec)
    disruptions_now = snap.find("disruption")
    plans = snap.find("recovery_plan")
    baseline = rec.get("baseline_readiness") or {}
    live = None
    if tournament:
        try:
            live = readiness.calculate_tournament_readiness(tournament, store=st)
        except KeyError:
            live = None
    rehearsed = rehearsal_readiness(rehearsal_id, tournament=tournament, store=st)
    if isinstance(rehearsed, dict) and "matches" in rehearsed:
        rehearsed = _trim_readiness(rehearsed)
    elif isinstance(rehearsed, dict):
        rehearsed = {name: _trim_readiness(r) for name, r in rehearsed.items()}
    return {
        "rehearsal_id": rehearsal_id,
        "simulated": True,
        "tournament": tournament,
        "baseline_readiness": baseline.get(tournament) if tournament else baseline,
        "rehearsed_readiness": rehearsed,
        "live_readiness_status": (live or {}).get("status"),
        "live_summary": (live or {}).get("summary"),
        "live_readiness": _trim_readiness(live) if live else None,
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
