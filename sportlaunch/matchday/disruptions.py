"""Disruption reporting and affected-match tracing.

A disruption is a persisted record (kind ``disruption`` -> generic records
table) describing a real-world event that puts matchday readiness at risk.
Reporting a disruption never executes anything: it records the event,
identifies affected matches and leaves recovery planning to
``matchday.recovery`` behind a human approval.
"""
import uuid

from ..runtime import RT
from ..store import now
from .readiness import _find, _get, _s, _tname, _tid

SCENARIOS = {
    "official_unavailable": {
        "label": "Official unavailable",
        "agent": "workforce",
        "severity": "high",
        "description": "A referee, umpire or other assigned official can no "
                       "longer cover a match or date.",
    },
    "venue_cancelled": {
        "label": "Venue cancelled",
        "agent": "venue",
        "severity": "critical",
        "description": "A confirmed venue booking was cancelled by the venue.",
    },
    "medical_cancelled": {
        "label": "Medical provider cancelled",
        "agent": "safety",
        "severity": "critical",
        "description": "Booked medical/first-aid cover was withdrawn.",
    },
    "weather_warning": {
        "label": "Weather warning",
        "agent": "safety",
        "severity": "high",
        "description": "A weather warning or alert affects match dates.",
    },
    "supplier_delayed": {
        "label": "Supplier delivery delayed",
        "agent": "procurement",
        "severity": "medium",
        "description": "A procurement delivery needed for match day is delayed.",
    },
}

ACTIVE_STATUSES = ("reported", "planning", "awaiting_approval", "executing")


def _match_brief(m):
    return {"match_id": m["id"], "date": m.get("date"), "slot": m.get("slot"),
            "stage": m.get("stage"), "team_a": m.get("team_a"),
            "team_b": m.get("team_b"), "status": m.get("status"),
            "tournament": m.get("tournament")}


def _matches_for(store, tname, on_date=None, match_id=None):
    matches = _find(store, "match", tournament=tname) if tname else _find(store, "match")
    if match_id:
        return [m for m in matches if m["id"] == match_id]
    if on_date:
        return [m for m in matches if m.get("date") == on_date]
    return matches


def _affected_matches(store, kind, fields):
    """Deterministically resolve which matches a disruption hits."""
    tname = _tname(store, fields.get("tournament"))
    tid = _tid(store, fields.get("tournament"))
    out = []

    if kind == "official_unavailable":
        contact = fields.get("contact_id") or ""
        role = fields.get("role") or ""
        on_date = fields.get("on_date") or ""
        match_id = fields.get("match_id") or ""
        candidates = _matches_for(store, tname, on_date=on_date, match_id=match_id)
        for m in candidates:
            roles = m.get("required_roles") or {}
            if role and not roles.get(role):
                continue
            covering = [a for a in _find(store, "assignment")
                        if a.get("status") == "assigned"
                        and (a.get("match") == m["id"]
                             or (a.get("tournament") == tname and a.get("date") == m.get("date")))
                        and (not contact or a.get("contact") == contact)
                        and (not role or a.get("role") == role)]
            if contact or role or match_id:
                if covering:
                    out.append(_match_brief(m))
            else:
                out.append(_match_brief(m))
        if not out and not (contact or role or match_id or on_date):
            out = [_match_brief(m) for m in candidates]

    elif kind == "venue_cancelled":
        booking_id = fields.get("booking_id") or ""
        booking = _get(store, booking_id) if booking_id else None
        if booking and booking.get("tournament"):
            tname = _tname(store, booking["tournament"])
        dates = set()
        if booking:
            dates = {booking.get("date"), *(booking.get("dates") or [])} - {None}
        if fields.get("on_date"):
            dates.add(fields["on_date"])
        venue_id = fields.get("venue_id") or (booking or {}).get("venue") or ""
        for m in _matches_for(store, tname):
            if dates and m.get("date") not in dates:
                continue
            # when a venue is named, only matches whose confirmed/requested
            # booking sits on that venue are affected
            if venue_id:
                covers = [b for b in _find(store, "booking")
                          if b.get("venue") == venue_id
                          and m.get("date") in ({b.get("date"), *(b.get("dates") or [])} - {None})]
                if not covers:
                    continue
            out.append(_match_brief(m))

    elif kind == "medical_cancelled":
        booking_id = fields.get("booking_id") or ""
        booking = _get(store, booking_id) if booking_id else None
        on_date = fields.get("on_date") or (booking or {}).get("on_date") or ""
        if booking and booking.get("tournament"):
            tname = _tname(store, booking["tournament"])
        out = [_match_brief(m) for m in _matches_for(store, tname, on_date=on_date)]

    elif kind == "weather_warning":
        on_date = fields.get("on_date") or ""
        alert = fields.get("alert") or ""
        out = [_match_brief(m) for m in _matches_for(store, tname, on_date=on_date)]
        if alert:
            for b in out:
                b["alert"] = alert

    elif kind == "supplier_delayed":
        order_id = fields.get("order_id") or ""
        order = _get(store, order_id) if order_id else None
        if order and order.get("tournament"):
            tname = _tname(store, order["tournament"])
        today = fields.get("today") or ""
        out = [_match_brief(m) for m in _matches_for(store, tname)
               if not today or (m.get("date") or "") >= today]

    # downstream task dependencies: tasks whose objective/notes name an
    # affected match id or the tournament and are not done/cancelled
    affected_ids = {m["match_id"] for m in out}
    tnames = {m.get("tournament") for m in out} - {None}
    downstream = []
    for t in _find(store, "task"):
        if t.get("status") in ("done", "cancelled"):
            continue
        text = " ".join([t.get("objective") or ""] + [str(n) for n in (t.get("notes") or [])])
        if any(mid in text for mid in affected_ids) or any(tn and tn in text for tn in tnames):
            downstream.append({"task_id": t["id"], "agent": t.get("agent"),
                               "objective": t.get("objective"), "status": t.get("status")})
    return out, sorted(tnames), downstream


def report_disruption(kind, store=None, reported_by="human", **fields):
    """Persist a disruption event and its blast radius. Idempotent per
    (kind, dedupe_key): reporting the same disruption twice returns the
    existing record."""
    if kind not in SCENARIOS:
        raise ValueError(f"unknown disruption kind {kind!r}; expected one of {sorted(SCENARIOS)}")
    st = _s(store)
    dedupe = fields.get("dedupe_key") or ""
    if dedupe:
        existing = [d for d in _find(st, "disruption")
                    if d.get("scenario") == kind and d.get("dedupe_key") == dedupe]
        if existing:
            _reflect_on_records(st, kind, fields, existing[-1])
            return {**existing[-1], "deduplicated": True}
    matches, tournaments, downstream = _affected_matches(st, kind, fields)
    rec = st.add(
        "disruption",
        scenario=kind, label=SCENARIOS[kind]["label"], severity=SCENARIOS[kind]["severity"],
        responsible_agent=SCENARIOS[kind]["agent"],
        description=fields.get("description") or SCENARIOS[kind]["description"],
        fields={k: v for k, v in fields.items() if k != "dedupe_key"},
        dedupe_key=dedupe,
        affected_matches=matches,
        affected_tournaments=sorted(tournaments),
        downstream_tasks=downstream,
        status="reported",
        reported_by=reported_by,
        reported_at=now(),
        timeline=[{"at": now(), "event": "reported", "by": reported_by}],
    )
    st.add("event", source="matchday", text=f"Disruption reported: {rec['label']} ({rec['id']})",
           disruption_id=rec["id"], handled=False, simulated=False)
    if SCENARIOS[kind]["severity"] == "critical":
        st.add("incident", tournament=(matches[0].get("tournament") if matches else ""),
               description=f"Disruption {rec['label']}: {rec['description']}",
               severity="critical", status="open", resolved=False,
               disruption_id=rec["id"], task="")
    # Reflect the reported reality on the primary artefact so readiness cannot
    # show GO against a booking/cover/assignment the operator says is gone.
    # This records what happened; it does NOT perform recovery.
    _reflect_on_records(st, kind, fields, rec)
    return rec


def _reflect_on_records(st, kind, fields, rec):
    """Idempotently mark the disrupted artefact so dependent checks fail."""
    stamp = now()
    if kind == "venue_cancelled" and fields.get("booking_id"):
        b = _get(st, fields["booking_id"])
        if b and b.get("status") not in ("cancelled",):
            st.update(b["id"], status="cancelled",
                      cancel_reason=f"venue cancelled ({rec['id']})",
                      cancelled_at=stamp, disruption_id=rec["id"])
    elif kind == "medical_cancelled" and fields.get("booking_id"):
        b = _get(st, fields["booking_id"])
        if b and st.kind_of(b["id"]) == "medical_booking" \
                and b.get("status") not in ("cancelled",):
            st.update(b["id"], status="cancelled",
                      cancel_reason=f"provider cancelled ({rec['id']})",
                      cancelled_at=stamp, disruption_id=rec["id"])
    elif kind == "official_unavailable":
        contact, role, on_date = (fields.get("contact_id") or "",
                                  fields.get("role") or "", fields.get("on_date") or "")
        tname = _tname(st, fields.get("tournament"))
        affected = rec.get("affected_matches") or []
        affected_ids = {m["match_id"] for m in affected}
        affected_dates = {m.get("date") for m in affected} - {None}
        if on_date:
            affected_dates.add(on_date)
        for a in _find(st, "assignment"):
            if a.get("status") != "assigned":
                continue
            covers = a.get("match") in affected_ids or (
                a.get("tournament") == tname and a.get("date") in affected_dates)
            if not covers:
                continue
            if contact and a.get("contact") != contact:
                continue
            if role and a.get("role") != role:
                continue
            st.update(a["id"], status="cancelled",
                      cancel_reason=f"official unavailable ({rec['id']})",
                      cancelled_at=stamp, disruption_id=rec["id"])
    elif kind == "supplier_delayed" and fields.get("order_id"):
        o = _get(st, fields["order_id"])
        if o and o.get("status") not in ("delayed", "cancelled", "delivered"):
            st.update(o["id"], status="delayed",
                      delay_note=f"delivery delayed ({rec['id']})",
                      disruption_id=rec["id"], updated_at=stamp)


def get_disruption(disruption_id, store=None):
    st = _s(store)
    rec = st.get(disruption_id)
    if not rec or st.kind_of(disruption_id) != "disruption":
        raise KeyError(f"unknown disruption {disruption_id!r}")
    return rec


def list_disruptions(store=None, status=None, tournament=None):
    rows = _find(_s(store), "disruption")
    if status:
        rows = [d for d in rows if d.get("status") == status]
    if tournament:
        tname = _tname(_s(store), tournament)
        rows = [d for d in rows
                if tname in (d.get("affected_tournaments") or [])
                or any(m.get("tournament") == tname for m in d.get("affected_matches") or [])]
    return sorted(rows, key=lambda d: d.get("reported_at") or d.get("created") or "", reverse=True)


def affected_match_ids(disruption, store=None):
    """Re-resolve affected matches live (schedule may have changed since the
    disruption was reported)."""
    st = _s(store)
    kind = disruption.get("scenario")
    fields = dict(disruption.get("fields") or {})
    for key in ("tournament", "on_date", "match_id", "contact_id", "role",
                "booking_id", "venue_id", "order_id", "alert"):
        if disruption.get(key) and key not in fields:
            fields[key] = disruption[key]
    matches, _, _ = _affected_matches(st, kind, fields)
    return matches
