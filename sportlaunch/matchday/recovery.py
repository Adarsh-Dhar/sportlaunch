"""Recovery planning and approval-gated execution for disruptions.

A recovery plan lists deterministic alternatives. Nothing executes until a
human approves the specific action through ``request_recovery_approval`` /
``decide_recovery_approval``. Execution goes through this module's validated
handlers (staff replacement, match rescheduling, order updates) or through
the existing policy-gated domain tools (venue booking, medical cover,
weather decisions, supplier outreach) which themselves demand R2-R4
approvals — consequential bookings, payments and communications are never
automated.

All functions take ``store=None`` (default ``runtime.RT.store``); the same
code runs against the live Store or a rehearsal SnapshotStore. On a snapshot
store, tool-backed actions return a simulated result and snapshot-safe
writes mutate only the snapshot.
"""
import re
import uuid
from datetime import date, timedelta

from ..runtime import RT
from ..store import now
from ..tools.domain import _reply_confirms_availability
from . import disruptions
from .readiness import (_find, _get, _s, _tname, _tid, _usable_assignment,
                        _covering_assignments, _ctx)

STAFF_CATEGORIES = {"staff", "coach", "umpire", "volunteer", "official",
                    "referee", "officials"}
MEDICAL_CATEGORIES = {"medical", "doctor", "clinic", "first_aid", "paramedic"}


def _is_snapshot(store):
    return bool(getattr(store, "is_snapshot", False))


def _brief(m):
    return {"match_id": m["id"], "date": m.get("date"), "slot": m.get("slot"),
            "stage": m.get("stage"), "team_a": m.get("team_a"),
            "team_b": m.get("team_b"), "tournament": m.get("tournament")}


# -- candidate validation -----------------------------------------------------

def _contact_qualified(store, contact, role, on_date=""):
    """Contact may cover `role` on `on_date`: role in qualified_roles (when the
    role is a qualified one) with human-verified qualification and a verified
    credential that has not expired before the shift date."""
    if not contact:
        return False, "unknown contact"
    qualified_roles = contact.get("qualified_roles") or []
    if role not in qualified_roles:
        return False, f"{role} not in contact's qualified roles"
    if contact.get("qualification_verified_by") != "human":
        return False, "qualification not human-verified"
    if not _credential_valid_on(store, contact["id"], role, on_date):
        return False, "no verified credential for this role valid on the shift date"
    return True, ""


def _credential_valid_on(store, contact_id, role, on_date):
    creds = _find(store, "staff_credential", contact=contact_id, role=role)
    return any(c.get("verified")
               and (not c.get("expires_at") or c["expires_at"] >= (on_date or ""))
               for c in creds)


def _has_availability_reply(store, contact_id, on_date, role, tname):
    """A real inbound reply answering an availability request for exactly
    this contact, date, role and tournament."""
    for i in _find(store, "interaction", direction="in", contact=contact_id):
        out = _get(store, i.get("reply_to_interaction_id") or "")
        if not out or out.get("direction") != "out" or out.get("contact") != contact_id:
            continue
        if "Availability" not in (out.get("subject") or ""):
            continue
        body = out.get("body") or ""
        if on_date not in body:
            continue
        if not re.search(r"(?<!\w)" + re.escape(role) + r"(?!\w)", body):
            continue
        named = re.findall(r"tournament '([^']+)'", body) or re.findall(r"tournament ([\w-]+)", body)
        if named:
            if tname and tname not in named:
                continue
        elif tname:
            continue
        # the reply must actually confirm availability, not merely exist
        if not _reply_confirms_availability(i):
            continue
        return i["id"]
    return ""


def _official_double_booked(store, contact_id, on_date, match_id, tname):
    """True when `contact_id` already holds an active assignment covering a
    DIFFERENT match at the same date and slot (or, for a date-wide shift, any
    match that day). One official cannot be in two places at once."""
    matches = _find(store, "match", tournament=tname)
    by_id = {m["id"]: m for m in matches}
    target = by_id.get(match_id or "")
    for a in _find(store, "assignment"):
        if a.get("status") != "assigned" or a.get("contact") != contact_id:
            continue
        if a.get("match"):
            covered = [by_id[a["match"]]] if a["match"] in by_id else []
        else:
            covered = [m for m in matches
                       if m.get("date") == a.get("date")
                       and (not a.get("tournament") or a.get("tournament") == tname)]
        for om in covered:
            if om.get("date") != on_date or om["id"] == (match_id or ""):
                continue
            if target is None or om.get("slot") == target.get("slot"):
                return True
    return False


def _replacement_candidates(store, role, on_date, tname, exclude_contact=""):
    """Contacts that satisfy qualification AND availability for the shift."""
    out = []
    for c in _find(store, "contact"):
        if c["id"] == exclude_contact:
            continue
        category = (c.get("category") or "").lower()
        if category not in STAFF_CATEGORIES and not (c.get("qualified_roles") or []):
            continue
        ok, why = _contact_qualified(store, c, role, on_date)
        availability = _has_availability_reply(store, c["id"], on_date, role, tname)
        out.append({
            "contact_id": c["id"], "name": c.get("name"), "category": c.get("category"),
            "qualified": ok, "qualification_problem": why,
            "availability_evidence": availability,
            "eligible": ok and bool(availability),
        })
    return out


def _team_day_conflicts(store, tname, team, on_date, exclude_match=""):
    """True when `team` already has >2 matches on `on_date` (schedule rule)."""
    count = 0
    for m in _find(store, "match", tournament=tname):
        if m["id"] == exclude_match or m.get("date") != on_date:
            continue
        if team in (m.get("team_a"), m.get("team_b")):
            count += 1
    return count >= 2


def _valid_new_date(store, m, new_date):
    problems = []
    try:
        d = date.fromisoformat(new_date)
    except (TypeError, ValueError):
        return ["new_date must be an ISO date (YYYY-MM-DD)"]
    if d < date.today():
        problems.append("new_date is in the past")
    tname = _tname(store, m.get("tournament") or m.get("tournament_id"))
    for side in ("team_a", "team_b"):
        team = m.get(side)
        if team and _team_day_conflicts(store, tname, team, new_date, exclude_match=m["id"]):
            problems.append(f"{team} would exceed 2 matches on {new_date}")
    return problems


# -- plan generation ------------------------------------------------------------

def _alt(key, summary, actions, est_budget=0.0, est_days=0.0, agent=""):
    return {"key": key, "summary": summary, "actions": actions,
            "estimated_budget_delta": est_budget,
            "estimated_schedule_delta_days": est_days,
            "responsible_agent": agent,
            "requires_human_approval": True}


def _plan_official_unavailable(store, d, fields):
    tname = _tname(store, fields.get("tournament"))
    role = fields.get("role") or ""
    on_date = fields.get("on_date") or ""
    contact = fields.get("contact_id") or ""
    match_id = fields.get("match_id") or ""
    affected = d.get("affected_matches") or []
    alts = []

    # current assignments being lost
    lost = []
    for m in affected:
        for a in _find(store, "assignment"):
            if a.get("status") != "assigned":
                continue
            covers = a.get("match") == m["match_id"] or (
                a.get("tournament") == m.get("tournament") and a.get("date") == m.get("date"))
            if covers and (not contact or a.get("contact") == contact) \
                    and (not role or a.get("role") == role):
                lost.append(a)
    lost = list({a["id"]: a for a in lost}.values())

    # group needed (date, role, match) shifts
    needed = {}
    for m in affected:
        roles = (_get(store, m["match_id"]) or {}).get("required_roles") or {}
        for r in (roles.keys() if not role else [role]):
            if role and r != role:
                continue
            key = (m.get("date"), r, m["match_id"])
            needed.setdefault(key, m.get("tournament") or tname)

    candidates_by_shift = {}
    for (dt, r, mid), tn in needed.items():
        cands = _replacement_candidates(store, r, dt, tn, exclude_contact=contact)
        eligible = [c for c in cands
                    if c["eligible"]
                    and not _official_double_booked(store, c["contact_id"], dt, mid, tn)]
        candidates_by_shift[(dt, r, mid)] = {"all": cands, "eligible": eligible}

    # Alternative 1: direct replacement where a fully eligible candidate exists
    if any(v["eligible"] for v in candidates_by_shift.values()):
        actions = []
        for a in lost:
            actions.append({"type": "cancel_assignment", "assignment_id": a["id"],
                            "reason": f"Disruption {d['id']}: official unavailable"})
        for (dt, r, mid), pack in candidates_by_shift.items():
            if not pack["eligible"]:
                continue
            pick = pack["eligible"][0]
            actions.append({"type": "assign_replacement", "contact_id": pick["contact_id"],
                            "role": r, "on_date": dt, "match_id": mid,
                            "tournament": _tname(store, needed[(dt, r, mid)]),
                            "evidence": pick["availability_evidence"]})
        alts.append(_alt("reassign_official",
                         "Cancel the unavailable official and assign verified "
                         "replacements for each affected shift.",
                         actions, agent="workforce"))

    # Alternative 2: availability outreach where nobody is eligible yet
    outreach = []
    for (dt, r, mid), pack in candidates_by_shift.items():
        for c in pack["all"]:
            if not c["eligible"] and (c["qualified"] or not c["availability_evidence"]):
                outreach.append({"type": "request_availability", "contact_id": c["contact_id"],
                                 "role": r, "on_date": dt,
                                 "tournament": _tname(store, needed[(dt, r, mid)])})
    if outreach or not alts:
        alts.append(_alt("request_availability",
                         "Ask qualified candidates for availability on the affected "
                         "dates, then re-run recovery planning.",
                         outreach[:10] or [{"type": "request_availability",
                                            "contact_id": contact, "role": role,
                                            "on_date": on_date, "tournament": tname}],
                         agent="workforce"))
    return alts


def _plan_venue_cancelled(store, d, fields):
    tname = _tname(store, fields.get("tournament"))
    affected = d.get("affected_matches") or []
    dates = sorted({m.get("date") for m in affected if m.get("date")})
    alts = []
    # candidate venues: known venues without a conflicting confirmed booking
    busy = {}
    for b in _find(store, "booking"):
        if b.get("status") == "confirmed":
            for dt in ({b.get("date"), *(b.get("dates") or [])} - {None}):
                busy.setdefault(b.get("venue"), set()).add(dt)
    for v in _find(store, "venue"):
        stage = (v.get("stage") or "").lower()
        if stage in ("rejected", "unavailable", "cancelled"):
            continue
        conflicts = sorted(busy.get(v["id"], set()) & set(dates))
        if conflicts:
            continue
        # confirm_booking requires the amount to equal the venue's recorded
        # quote — a venue without one can never be booked through the tool.
        amount = v.get("quote") if v.get("quote") is not None else v.get("quote_amount")
        if amount is None:
            continue
        actions = [{"type": "confirm_venue_booking", "venue_id": v["id"],
                    "dates": dates, "tournament": tname,
                    "amount": amount}]
        for dt in dates:
            actions.append({"type": "reschedule_check", "on_date": dt,
                            "note": "Re-verify staffing, medical and weather at the new venue"})
        alts.append(_alt(f"rebook_{v['id']}",
                         f"Book {v.get('name') or v['id']} for {', '.join(dates)}.",
                         actions, est_budget=float(amount),
                         agent="venue"))
    if not alts:
        alts.append(_alt("no_alternative_venue",
                         "No alternative venue is free on the affected dates; "
                         "escalate to the programme director for dates or format change.",
                         [{"type": "escalate", "reason": "no alternative venue available"}],
                         agent="venue"))
    return alts


def _plan_medical_cancelled(store, d, fields):
    tname = _tname(store, fields.get("tournament"))
    affected = d.get("affected_matches") or []
    dates = sorted({m.get("date") for m in affected if m.get("date")})
    providers = [c for c in _find(store, "contact")
                 if (c.get("category") or "").lower() in MEDICAL_CATEGORIES]
    alts = []
    for c in providers[:5]:
        for dt in dates:
            alts.append(_alt(f"medical_{c['id']}_{dt}",
                             f"Request a medical quote from {c.get('name') or c['id']} "
                             f"for cover on {dt}; a human then books and verifies it.",
                             [{"type": "request_medical_quote", "contact_id": c["id"],
                               "on_date": dt, "details": f"First-aid/medical cover for {tname} on {dt}"}],
                             agent="safety"))
    if not alts:
        alts.append(_alt("no_medical_provider",
                         "No medical provider contacts on file; matches stay NO_GO "
                         "until verified cover exists.",
                         [{"type": "escalate", "reason": "no medical provider available"}],
                         agent="safety"))
    alts.append(_alt("keep_no_go",
                     "Leave affected matches NO_GO until new cover is booked, "
                     "credential-verified and human-confirmed.",
                     [{"type": "escalate", "reason": "medical cover gap — human decision required"}],
                     agent="safety"))
    return alts


def _plan_weather_warning(store, d, fields):
    tname = _tname(store, fields.get("tournament"))
    affected = d.get("affected_matches") or []
    alts = []
    for m in affected[:10]:
        rec = _get(store, m["match_id"]) or {}
        # propose postponement to the next day that keeps team conflicts legal
        current = date.fromisoformat(m["date"]) if m.get("date") else None
        options = []
        if current:
            for delta in range(1, 15):
                nd = (current + timedelta(days=delta)).isoformat()
                if not _valid_new_date(store, rec, nd):
                    options.append(nd)
                if len(options) >= 2:
                    break
        for nd in options:
            alts.append(_alt(f"postpone_{m['match_id']}_{nd}",
                             f"Postpone {m['match_id']} ({m.get('team_a')} v {m.get('team_b')}) "
                             f"from {m.get('date')} to {nd}.",
                             [{"type": "reschedule_match", "match_id": m["match_id"],
                               "new_date": nd, "reason": f"weather warning ({d['id']})"}],
                             est_days=(date.fromisoformat(nd) - current).days if current else 0,
                             agent="safety"))
        alts.append(_alt(f"weather_review_{m['match_id']}",
                         f"Human safety review of the weather alert for {m['match_id']} "
                         "(proceed with mitigation or postpone).",
                         [{"type": "record_weather_decision", "match_id": m["match_id"],
                           "on_date": m.get("date"), "decision": "mitigate",
                           "note": f"Recovery review for disruption {d['id']}"}],
                         agent="safety"))
    if not alts:
        alts.append(_alt("weather_escalate",
                         "No automated weather recovery; a human safety review is required.",
                         [{"type": "escalate", "reason": "weather decision required"}],
                         agent="safety"))
    return alts


def _plan_supplier_delayed(store, d, fields):
    order_id = fields.get("order_id") or ""
    order = _get(store, order_id) if order_id else None
    tname = _tname(store, (order or {}).get("tournament") or fields.get("tournament"))
    suppliers = [c for c in _find(store, "contact")
                 if (c.get("category") or "").lower() in ("supplier", "vendor")]
    alts = []
    if order_id:
        alts.append(_alt("mark_delayed",
                         f"Mark order {order_id} as delayed and re-plan dependent tasks.",
                         [{"type": "update_order", "order_id": order_id,
                           "status": "delayed",
                           "note": f"Delivery delayed (disruption {d['id']})"}],
                         agent="procurement"))
    for c in suppliers[:5]:
        if order and c["id"] == (order.get("contact") or order.get("supplier_contact")):
            continue
        alts.append(_alt(f"alt_supplier_{c['id']}",
                         f"Request a quote from alternative supplier {c.get('name') or c['id']} "
                         "for the delayed items.",
                         [{"type": "request_supplier_quote", "contact_id": c["id"],
                           "items": (order or {}).get("items") or "match-day supplies",
                           "tournament": tname}],
                         agent="procurement"))
    if not alts:
        alts.append(_alt("supplier_escalate",
                         "No supplier alternatives on file; escalate to procurement lead.",
                         [{"type": "escalate", "reason": "supplier delay unresolved"}],
                         agent="procurement"))
    return alts


_PLANNERS = {
    "official_unavailable": _plan_official_unavailable,
    "venue_cancelled": _plan_venue_cancelled,
    "medical_cancelled": _plan_medical_cancelled,
    "weather_warning": _plan_weather_warning,
    "supplier_delayed": _plan_supplier_delayed,
}


def generate_recovery_plan(disruption_id, store=None):
    """Build (or return the existing) recovery plan for a disruption."""
    st = _s(store)
    d = disruptions.get_disruption(disruption_id, store=st)
    existing = [p for p in _find(st, "recovery_plan") if p.get("disruption_id") == disruption_id]
    if existing:
        return existing[-1]
    fields = dict(d.get("fields") or {})
    for key in ("tournament", "on_date", "match_id", "contact_id", "role",
                "booking_id", "venue_id", "order_id", "alert", "description"):
        if d.get(key) and key not in fields:
            fields[key] = d[key]
    alternatives = _PLANNERS[d.get("scenario") or d.get("kind")](st, d, fields)
    plan = st.add(
        "recovery_plan",
        disruption_id=disruption_id,
        scenario=d.get("scenario"),
        affected_matches=d.get("affected_matches") or [],
        alternatives=alternatives,
        status="awaiting_approval",
        created_at=now(),
        executed={},
        timeline=[{"at": now(), "event": "plan_generated",
                   "alternatives": [a["key"] for a in alternatives]}],
    )
    st.update(disruption_id, status="awaiting_approval",
              timeline=(d.get("timeline") or []) + [{"at": now(), "event": "recovery_plan", "plan_id": plan["id"]}])
    return plan


def get_recovery_plan(plan_id, store=None):
    st = _s(store)
    p = st.get(plan_id)
    if not p or st.kind_of(plan_id) != "recovery_plan":
        raise KeyError(f"unknown recovery plan {plan_id!r}")
    return p


def list_recovery_plans(store=None, disruption_id=None):
    rows = _find(_s(store), "recovery_plan")
    if disruption_id:
        rows = [p for p in rows if p.get("disruption_id") == disruption_id]
    return sorted(rows, key=lambda p: p.get("created_at") or "", reverse=True)


# -- approvals -------------------------------------------------------------------

def request_recovery_approval(plan_id, action_key, store=None, requested_by="human"):
    """Create (or reuse) a pending approval for one recovery action."""
    st = _s(store)
    plan = get_recovery_plan(plan_id, store=st)
    action = _find_action(plan, action_key)
    if action is None:
        raise KeyError(f"unknown action {action_key!r} in plan {plan_id}")
    scope = f"recovery:{plan_id}:{action_key}"
    existing = [a for a in _find(st, "approval", scope=scope)
                if a.get("decision") == "pending" and not a.get("superseded")]
    if existing:
        return existing[-1]
    return st.add("approval", scope=scope, tool="recovery_action",
                  args={"plan_id": plan_id, "action_key": action_key,
                        "action": action},
                  tier=3, agent="matchday", task="", decision="pending",
                  requested_by=requested_by)


def _find_action(plan, action_key):
    for alt in plan.get("alternatives") or []:
        for i, a in enumerate(alt.get("actions") or []):
            key = f"{alt['key']}:{i}"
            if key == action_key or a.get("key") == action_key:
                return {**a, "_action_key": key, "_alternative": alt["key"]}
    return None


def decide_recovery_approval(approval_id, approve, store=None, decided_by="human"):
    """Human decision on a recovery approval. On approve, executes the action
    exactly once (idempotent via plan.executed)."""
    st = _s(store)
    a = st.get(approval_id)
    if not a or st.kind_of(approval_id) != "approval":
        raise KeyError(f"unknown approval {approval_id!r}")
    if a.get("decision") != "pending":
        raise ValueError(f"approval already {a.get('decision')}")
    args = a.get("args") or {}
    plan_id, action_key = args.get("plan_id"), args.get("action_key")
    plan = get_recovery_plan(plan_id, store=st)
    st.update(approval_id, decision="approved" if approve else "rejected",
              decided=now(), decided_by=decided_by)
    if not approve:
        return {"ok": False, "decision": "rejected"}
    result = execute_recovery_action(plan_id, action_key, store=st)
    return {"ok": True, "decision": "approved", "result": result}


# -- execution ---------------------------------------------------------------------

def _tool_call(store, fn_name, *args, **kwargs):
    """Invoke an existing policy-gated domain tool. Returns its envelope;
    needs_approval results carry the approval_id for the human to decide."""
    from ..tools import domain as d
    fn = getattr(d, fn_name, None)
    if fn is None:
        return {"ok": False, "status": "failed", "error": f"unknown tool {fn_name}"}
    res = fn(*args, **kwargs)
    return res if isinstance(res, dict) else {"ok": True, "status": "succeeded", "data": res}


def _invalidate_safety(store, tname, reason):
    """Mirror of domain.invalidate_safety_signoff, store-param safe."""
    if not tname:
        return
    for s in _find(store, "signoff", tournament=tname):
        if not s.get("invalidated"):
            store.update(s["id"], invalidated=True, invalidated_reason=reason,
                         invalidated_at=now())
    for s in _find(store, "run_sheet", tournament=tname):
        if not s.get("invalidated"):
            store.update(s["id"], invalidated=True,
                         invalidated_reason=reason, invalidated_at=now())


def _audit(store, action, result):
    store.add("audit", agent="matchday", task="", tool="recovery_execute",
              args={"type": action.get("type"), "action": action},
              result=result)
    store.add("event", source="matchday",
              text=f"Recovery action {action.get('type')} -> {result.get('status')}",
              handled=False, simulated=_is_snapshot(store))


def _exec_cancel_assignment(store, a, ctx):
    rec = _get(store, a["assignment_id"])
    if not rec:
        return {"ok": False, "status": "failed", "error": "unknown assignment"}
    if rec.get("status") == "cancelled":
        return {"ok": True, "status": "succeeded", "data": {"assignment_id": rec["id"],
                                                             "already": True}}
    store.update(rec["id"], status="cancelled", reason=a.get("reason") or "recovery")
    return {"ok": True, "status": "succeeded", "data": {"assignment_id": rec["id"]}}


def _exec_assign_replacement(store, a, ctx):
    tname = _tname(store, a.get("tournament"))
    role, on_date = a.get("role"), a.get("on_date")
    contact_id = a.get("contact_id")
    # deterministic id -> idempotent retries
    rid = f"assignment-recovery-{ctx['disruption_id']}-{contact_id}-{role}-{on_date}-{a.get('match_id') or 'x'}"
    existing = store.get(rid)
    if existing and store.kind_of(rid) == "assignment":
        return {"ok": True, "status": "succeeded", "data": existing, "deduplicated": True}
    # re-validate at execution time: qualification + availability must still hold
    c = _get(store, contact_id)
    ok, why = _contact_qualified(store, c, role, on_date)
    if not ok:
        return {"ok": False, "status": "blocked", "error": f"replacement not qualified: {why}"}
    avail = a.get("evidence") or _has_availability_reply(store, contact_id, on_date, role, tname)
    ev = _get(store, avail) if avail else None
    if not ev or ev.get("direction") != "in" \
            or not _reply_confirms_availability(ev):
        return {"ok": False, "status": "blocked",
                "error": "availability evidence missing or no longer confirms availability"}
    if _official_double_booked(store, contact_id, on_date, a.get("match_id"), tname):
        return {"ok": False, "status": "blocked",
                "error": "replacement is already assigned to a simultaneous match"}
    rec = store.add("assignment", id=rid, contact=contact_id, date=on_date, role=role,
                    tournament=tname, tournament_id=_tid(store, tname),
                    match=a.get("match_id") or "", status="assigned",
                    evidence=avail, source="recovery", disruption_id=ctx["disruption_id"])
    _invalidate_safety(store, tname, f"official replacement after {ctx['disruption_id']}")
    return {"ok": True, "status": "succeeded", "data": rec}


def _exec_reschedule_match(store, a, ctx):
    m = _get(store, a["match_id"])
    if not m or store.kind_of(a["match_id"]) != "match":
        return {"ok": False, "status": "failed", "error": "unknown match"}
    problems = _valid_new_date(store, m, a.get("new_date"))
    if problems:
        return {"ok": False, "status": "blocked", "error": "; ".join(problems)}
    if m.get("date") == a.get("new_date"):
        return {"ok": True, "status": "succeeded", "data": {"match_id": m["id"], "already": True}}
    store.update(m["id"], date=a["new_date"], rescheduled_from=m.get("date"),
                 reschedule_reason=a.get("reason") or "", rescheduled_at=now())
    tname = _tname(store, m.get("tournament") or m.get("tournament_id"))
    _invalidate_safety(store, tname, f"match {m['id']} rescheduled ({ctx['disruption_id']})")
    return {"ok": True, "status": "succeeded",
            "data": {"match_id": m["id"], "old_date": m.get("date"), "new_date": a["new_date"]}}


def _exec_update_order(store, a, ctx):
    o = _get(store, a["order_id"])
    if not o:
        return {"ok": False, "status": "failed", "error": "unknown order"}
    store.update(o["id"], status=a.get("status") or "delayed",
                 delay_note=a.get("note") or "", updated_at=now())
    return {"ok": True, "status": "succeeded", "data": {"order_id": o["id"]}}


def _exec_escalate(store, a, ctx):
    store.add("question", text=f"Recovery escalation ({ctx['disruption_id']}): "
               f"{a.get('reason') or 'human decision required'}",
              task="", answer="")
    return {"ok": True, "status": "succeeded", "data": {"escalated": True}}


def _exec_reschedule_check(store, a, ctx):
    """Post-move verification reminder: staffing, medical and weather evidence
    must be re-checked at the new venue/date before readiness can go GO again."""
    store.add("event", source="matchday",
              text=f"Recovery reschedule check ({ctx['disruption_id']}): "
                   f"{a.get('note') or a.get('on_date') or ''}",
              handled=False, simulated=_is_snapshot(store))
    return {"ok": True, "status": "succeeded",
            "data": {"note": a.get("note"), "on_date": a.get("on_date")}}


_TOOL_ACTIONS = {
    "confirm_venue_booking": ("confirm_booking", "venue_id", "on_date", "amount", "tournament"),
    "request_availability": ("request_availability", "contact_id", "on_date", "role", "tournament"),
    "request_medical_quote": ("request_medical_quote", "contact_id", "on_date", "details"),
    "record_weather_decision": ("record_weather_decision", "tournament", "on_date", "decision", "note"),
    "request_supplier_quote": ("request_supplier_quote", "contact_id", "items"),
}


def _exec_tool_action(store, a, ctx):
    """Run an existing domain tool. On the live store this returns the policy
    envelope (usually needs_approval — the human then approves through the
    normal approvals flow). On a snapshot store nothing real can run, so the
    action is reported as simulated."""
    if _is_snapshot(store):
        return {"ok": True, "status": "simulated",
                "data": {"tool": a["type"], "args": {k: v for k, v in a.items() if k != "type"}},
                "note": "Rehearsal: no real booking, payment or message was made."}
    spec = _TOOL_ACTIONS.get(a["type"])
    if not spec:
        return {"ok": False, "status": "failed", "error": f"no executor for {a['type']}"}
    fn_name = spec[0]
    kwargs = {}
    for key in spec[1:]:
        if key == "on_date" and a.get("dates") and not a.get("on_date"):
            continue
        if a.get(key) is not None:
            kwargs[key] = a[key]
    if a["type"] == "confirm_venue_booking":
        # one booking per affected date
        results = []
        for dt in (a.get("dates") or [a.get("on_date")]):
            if not dt:
                continue
            r = _tool_call(store, fn_name, a["venue_id"], dt,
                           a.get("amount") or 0, a.get("tournament") or "")
            results.append(r)
        # The policy gate answers needs_approval for a fresh consequential
        # booking — that is not success. Propagate it so the plan and the
        # disruption stay 'executing' until a human approves the real call.
        statuses = [r.get("status") for r in results]
        if any(s == "needs_approval" for s in statuses):
            status = "needs_approval"
        elif results and all(r.get("ok") for r in results):
            status = "succeeded"
        else:
            status = "blocked"
        return {"ok": status == "succeeded", "status": status, "data": results}
    if a["type"] == "record_weather_decision":
        tname = _tname(store, a.get("tournament"))
        on_date = a.get("on_date") or ""
        if not on_date and a.get("match_id"):
            on_date = (_get(store, a["match_id"]) or {}).get("date") or ""
        return _tool_call(store, fn_name, tname, on_date,
                          a.get("decision") or "mitigate", a.get("note") or "")
    return _tool_call(store, fn_name, **kwargs)


_EXEC = {
    "cancel_assignment": _exec_cancel_assignment,
    "assign_replacement": _exec_assign_replacement,
    "reschedule_match": _exec_reschedule_match,
    "reschedule_check": _exec_reschedule_check,
    "update_order": _exec_update_order,
    "escalate": _exec_escalate,
}


def execute_recovery_action(plan_id, action_key, store=None):
    """Execute one approved recovery action. Idempotent: a repeated call for
    an already-executed action returns the stored result."""
    st = _s(store)
    plan = get_recovery_plan(plan_id, store=st)
    executed = dict(plan.get("executed") or {})
    if action_key in executed:
        return {**executed[action_key], "deduplicated": True}
    action = _find_action(plan, action_key)
    if action is None:
        raise KeyError(f"unknown action {action_key!r} in plan {plan_id}")
    d = disruptions.get_disruption(plan.get("disruption_id"), store=st)
    ctx = {"disruption_id": d["id"], "disruption": d}
    handler = _EXEC.get(action.get("type"))
    if handler:
        result = handler(st, action, ctx)
    else:
        result = _exec_tool_action(st, action, ctx)
    result = {**result, "executed_at": now(), "action_key": action_key,
              "plan_id": plan_id, "simulated": _is_snapshot(st)}
    _audit(st, action, result)
    executed[action_key] = {k: v for k, v in result.items() if k != "deduplicated"}
    timeline = list(plan.get("timeline") or [])
    timeline.append({"at": now(), "event": "action_executed", "action_key": action_key,
                     "status": result.get("status")})
    st.update(plan_id, executed=executed, timeline=timeline,
              status="executing" if result.get("status") == "needs_approval" else plan.get("status"))
    st.update(d["id"], status="executing" if result.get("status") == "needs_approval"
              else ("resolved" if result.get("ok") else "reported"),
              timeline=(d.get("timeline") or []) + [{"at": now(), "event": "action_executed",
                                                     "action_key": action_key,
                                                     "status": result.get("status")}])
    return result
