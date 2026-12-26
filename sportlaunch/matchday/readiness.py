"""Deterministic matchday readiness scoring.

Every match is evaluated against the fourteen operational requirements from
the matchday control tower spec. Mandatory safety requirements can never be
overridden: any mandatory failure forces NO_GO regardless of anything else.

All functions accept ``store=None`` (defaults to ``runtime.RT.store``) so the
same logic runs against the live Store or an isolated rehearsal
SnapshotStore. Only ``find``/``get`` are used, so any store-shaped object
works.
"""
import re
from datetime import date

from ..runtime import RT
from ..store import now
from ..tools.domain import (FRESH_DAYS, STAFFING, FINANCIAL_APPROVAL_TOOLS,
                            _reply_confirms_availability)

# Requirement keys -> (display requirement, responsible agent, mandatory)
REQUIREMENTS = {
    "teams_schedule": ("Correct teams and schedule", "tournament", True),
    "venue_confirmed": ("Confirmed venue", "venue", True),
    "venue_documents": ("Venue safety documentation", "venue", True),
    "risk_assessment": ("Current human-approved risk assessment", "safety", True),
    "participant_eligibility": ("Participant eligibility and safeguarding",
                                "safeguarding", True),
    "staffing": ("Required officials assigned and covered", "workforce", True),
    "staffing_qualification": ("Qualifications and availability verified",
                               "workforce", True),
    "medical_booking": ("Medical booking for the exact match date",
                        "safety", True),
    "medical_credentials": ("Medical credential verification", "safety", True),
    "weather": ("Weather verification", "safety", True),
    "equipment": ("Equipment availability", "procurement", False),
    "spending_approval": ("Applicable spending approval", "finance", False),
    "emergency_plan": ("Emergency plan and contacts", "safety", True),
    "run_sheet": ("Valid run sheet", "operations", True),
}

PLACEHOLDERS = {"", "tbd", "tbc", "to be decided", "to be confirmed", "?",
                "winner sf1", "winner sf2", "winner sf3", "1st", "2nd", "3rd", "4th"}

# Disruption statuses that still put readiness at risk. Mirrors
# disruptions.ACTIVE_STATUSES (kept local to avoid a circular import).
_ACTIVE_DISRUPTIONS = ("reported", "planning", "awaiting_approval", "executing")

# Document types a venue must evidence before it can host a match. A single
# "a document exists" check is not enough — each required kind needs its own
# verified, unexpired record for the booked venue.
REQUIRED_VENUE_DOC_TYPES = ("safety", "insurance", "fire")

# Tier-3+ pending approvals for tools that commit money or contractual spend
# (canonical set lives in domain.FINANCIAL_APPROVAL_TOOLS so the safety digest
# covers the same records). A pending financial approval means committed spend
# is not yet authorised, so the spending check must fail rather than note it.
SPEND_APPROVAL_TOOLS = FINANCIAL_APPROVAL_TOOLS


def _s(store):
    return store or RT.store


def _find(store, kind, **match):
    return _s(store).find(kind, **match)


def _get(store, rid):
    return _s(store).get(rid) if rid else None


# -- tournament resolution (store-param equivalents of domain._tname/_tid) ----

def _tournament_rec(store, ref):
    if not ref:
        return None
    recs = _find(store, "tournament")
    for rec in recs:
        if ref in (rec.get("id"), rec.get("name"), rec.get("canonical_name")) \
                or ref in (rec.get("aliases") or []):
            return rec
    return recs[0] if len(recs) == 1 else None


def _tname(store, ref):
    rec = _tournament_rec(store, ref)
    return (rec.get("name") or rec.get("canonical_name") or rec["id"]) if rec else ref


def _tid(store, ref):
    rec = _tournament_rec(store, ref)
    return rec["id"] if rec else ""


def _sport(store):
    goal = (_find(store, "programme") or [{}])[0].get("goal", "").lower()
    return "cricket" if "cricket" in goal else "football"


def _first_match_date(store, tname):
    dates = sorted(m.get("date", "") for m in _find(store, "match", tournament=tname)
                   if m.get("date"))
    return dates[0] if dates else None


def _configured_age_limit(store, tname):
    """Age ceiling configured on the tournament record (``max_age`` /
    ``age_limit`` integer, or an ``age_group``/``category`` label like
    'U16', 'under-18', 'U-14'). Returns None when nothing is configured —
    callers then fall back to the stored check's ``under`` and finally 16."""
    rec = _tournament_rec(store, tname) or {}
    for key in ("max_age", "age_limit"):
        try:
            if rec.get(key) is not None:
                return int(rec[key])
        except (TypeError, ValueError):
            pass
    label = str(rec.get("age_group") or rec.get("category") or "").strip().lower()
    m = re.match(r"^u-?(\d{1,2})$", label) or re.match(r"^under[- ]?(\d{1,2})$", label)
    return int(m.group(1)) if m else None


def _age_check_for(p, on_date):
    """Return the stored eligibility check for one exact match date."""
    for check in (p.get("age_checks") or []):
        if isinstance(check, dict) and check.get("on_date") == on_date:
            return check
    check = p.get("age_check") or {}
    return check if check.get("on_date") == on_date else {}


def _age_eligible_on(store, p, tname, on_date):
    check = _age_check_for(p, on_date)
    if not check:
        return False
    if not (p.get("dob") and on_date):
        return bool(check.get("eligible"))
    try:
        born = date.fromisoformat(str(p["dob"]))
        day = date.fromisoformat(str(on_date))
    except (TypeError, ValueError):
        return False
    age = day.year - born.year - ((day.month, day.day) < (born.month, born.day))
    # The configured competition category wins over the stored check's `under`
    # and its `eligible` flag (both computed under the old limit), so a
    # tournament re-categorised e.g. U16 -> U18 re-evaluates correctly.
    limit = _configured_age_limit(store, tname) or check.get("under") or 16
    return age < limit


def _participant_cleared(store, p, tname, on_date=None):
    # Guardian consent is required for every registered participant unless the
    # record explicitly marks the participant as not requiring it (e.g. an
    # adult self-consenting entrant).
    consent_ok = p.get("consent") == "verified" and p.get("consent_verified_at")
    if p.get("consent_required") is False:
        consent_ok = True
    if not (p.get("approved") and consent_ok and p.get("dob_verified_at")):
        return False
    day = on_date or _first_match_date(store, tname)
    return bool(day) and _age_eligible_on(store, p, tname, day)


# Minimum roster sizes by sport when neither the tournament nor the team
# configures one. Football requires seven players to start a match; cricket
# requires eleven. These are the competition-rule floor, not a target.
DEFAULT_MIN_ROSTER = {"football": 7, "cricket": 11}


def _roster_min(ctx, team_name=None):
    """Configured roster minimum: tournament record wins, then the team
    record, then the sport default. Returns None only when explicitly
    disabled (0/None configured values are ignored, not honoured)."""
    trec = _tournament_rec(ctx["store"], ctx["tname"]) or {}
    team_rec = next((t for t in ctx["teams"] if t.get("name") == team_name), {})
    for rec in (trec, team_rec or {}):
        for key in ("min_roster", "squad_size", "players_per_team", "min_players",
                    "team_size"):
            try:
                if rec.get(key) is not None:
                    return max(0, int(rec[key]))
            except (TypeError, ValueError):
                pass
    return DEFAULT_MIN_ROSTER.get(ctx.get("sport") or "football", 1)


# -- evidence helpers ---------------------------------------------------------

def _freshness(*timestamps, fresh_days=FRESH_DAYS):
    """freshness label from evidence timestamps (ISO strings)."""
    stamps = [t for t in timestamps if t]
    if not stamps:
        return "missing", None
    latest = max(stamps)
    try:
        age = (date.today() - date.fromisoformat(latest[:10])).days
    except (ValueError, TypeError):
        return "unknown", latest
    return ("fresh" if age <= fresh_days else "stale"), latest


def _chk(key, ok, reason="", evidence=None, evidence_at=None, freshness=None,
         action="", mandatory=None, applicability=None):
    requirement, agent, mand = REQUIREMENTS[key]
    if mandatory is not None:
        mand = mandatory
    if freshness is None:
        freshness, _ = _freshness(evidence_at)
    return {
        "key": key,
        "requirement": requirement,
        "status": "pass" if ok else "fail",
        "applicability": applicability or "applicable",
        "mandatory": mand,
        "reason": reason,
        "responsible_agent": agent,
        "required_evidence": evidence or "",
        "current_status": "verified" if ok else "missing",
        "recommended_action": action,
        "evidence_freshness": freshness,
        "evidence_at": evidence_at,
    }


# -- per-tournament context ---------------------------------------------------

def _ctx(store, tname):
    st = _s(store)
    ctx_tid = _tid(store, tname)
    matches = sorted(_find(store, "match", tournament=tname),
                     key=lambda m: (m.get("date", ""), m.get("slot", 0), m["id"]))
    match_ids = {m["id"] for m in matches}
    match_dates = {m.get("date") for m in matches if m.get("date")}
    bookings = [b for b in _find(store, "booking")
                if b.get("tournament") == tname
                or (not b.get("tournament") and b.get("date") in match_dates)
                or any(d in match_dates for d in (b.get("dates") or []))]
    return {
        "store": st,
        "tname": tname,
        "tid": ctx_tid,
        "matches": matches,
        "match_ids": match_ids,
        "match_dates": match_dates,
        "bookings": bookings,
        "risk_assessments": _find(store, "risk_assessment", tournament=tname),
        "teams": [t for t in _find(store, "team")
                  if t.get("tournament") == tname or t.get("tournament_id") == ctx_tid],
        "venue_docs": _find(store, "venue_doc", tournament=tname),
        "participants": _find(store, "participant", tournament=tname),
        "assignments": [a for a in _find(store, "assignment")
                        if a.get("tournament") == tname or a.get("match") in match_ids],
        "medical": _find(store, "medical_booking"),
        "medical_credentials": _find(store, "medical_credential"),
        "weather": _find(store, "weather_check", tournament=tname),
        "weather_decisions": _find(store, "weather_decision", tournament=tname),
        "emergency_plans": _find(store, "emergency_plan", tournament=tname),
        "emergency_contacts": _find(store, "emergency_contacts", tournament=tname),
        "incidents": _find(store, "incident", tournament=tname),
        "run_sheets": _find(store, "run_sheet", tournament=tname),
        "signoffs": _find(store, "signoff", tournament=tname),
        "orders": [o for k in ("order", "po") for o in _find(store, k)
                  if o.get("tournament") in (tname, None, "")
                  or o.get("tournament_id") == ctx_tid
                  or match_ids & set(o.get("match_ids") or [])],
        "equipment_requirements": [r for r in _find(store, "equipment_requirement")
                                   if r.get("tournament") in (tname, None, "")
                                   or r.get("tournament_id") == ctx_tid
                                   or r.get("match_id") in match_ids],
        "budget": _find(store, "budget"),
        "commitments": _find(store, "commitment"),
        "approvals": _find(store, "approval"),
        "interactions": _find(store, "interaction"),
        "disruptions": [d for d in _find(store, "disruption")
                        if d.get("status") in _ACTIVE_DISRUPTIONS],
        "contacts": {c["id"]: c for c in _find(store, "contact")},
        "venues": {v["id"]: v for v in _find(store, "venue")},
        "sport": _sport(store),
    }


# -- individual requirement evaluations ---------------------------------------

def _booking_dates(b):
    return {d for d in {b.get("date"), *(b.get("dates") or [])} if d}


def _bookings_covering_date(ctx, on_date):
    return [b for b in ctx["bookings"]
            if b.get("status") == "confirmed" and on_date in _booking_dates(b)]


def _booking_conflicts(ctx, booking, on_date):
    """Confirmed bookings for the same venue covering the same match date."""
    venue = booking.get("venue")
    return [b["id"] for b in _bookings_covering_date(ctx, on_date)
            if b["id"] != booking.get("id") and b.get("venue") == venue]


def _select_venue_booking(ctx, m):
    """Choose the confirmed booking for this match. A match may pin a venue;
    otherwise the tournament's confirmed booking for the date is used. Returns
    (booking, problems)."""
    covering = _bookings_covering_date(ctx, m.get("date"))
    wanted = m.get("venue")
    candidates = [b for b in covering if not wanted or b.get("venue") == wanted]
    if not candidates:
        return None, []
    booking = candidates[0]
    problems = []
    venue = ctx["venues"].get(booking.get("venue")) or _get(ctx["store"], booking.get("venue"))
    if not venue:
        problems.append("booking references an unknown venue")
    elif venue.get("stage") in ("cancelled", "lost", "blocked"):
        problems.append(f"venue stage is {venue.get('stage')}")
    conflicts = _booking_conflicts(ctx, booking, m.get("date"))
    if conflicts:
        problems.append(f"conflicting confirmed booking(s): {', '.join(conflicts)}")
    if not (booking.get("confirmed_at") and booking.get("confirmed_by")):
        problems.append("booking lacks human confirmation evidence")
    return booking, problems


def _booking_covers_date(ctx, on_date):
    """First confirmed venue booking covering this match date (compat helper)."""
    rows = _bookings_covering_date(ctx, on_date)
    return rows[0] if rows else None


def _check_teams_schedule(ctx, m):
    problems = []
    names = {}
    for side in ("team_a", "team_b"):
        name = (m.get(side) or "").strip()
        names[side] = name
        if name.lower() in PLACEHOLDERS:
            problems.append(f"{side} is not a confirmed team ({name or 'empty'})")
    ta, tb = names["team_a"], names["team_b"]
    if ta and tb and ta.lower() != "" and ta.lower() == tb.lower():
        problems.append("team_a and team_b are the same team")
    # Both teams must be registered in THIS tournament — a name that merely
    # appears on the fixture is not evidence of membership.
    registered = {t.get("name") for t in ctx["teams"] if t.get("name")}
    if not registered:
        problems.append("tournament has no registered teams on file")
    else:
        for side, name in names.items():
            if name and name.lower() not in PLACEHOLDERS and name not in registered:
                problems.append(f"{side} '{name}' is not registered in this tournament")
    try:
        day = date.fromisoformat(m.get("date") or "")
    except ValueError:
        day = None
        problems.append("match date is missing or invalid")
    trec = _tournament_rec(ctx["store"], ctx["tname"]) or {}
    for bound, label in ((trec.get("start_date"), "start"), (trec.get("end_date"), "end")):
        if bound and day and ((label == "start" and day < date.fromisoformat(bound))
                              or (label == "end" and day > date.fromisoformat(bound))):
            problems.append(f"match date is outside the tournament {label} date {bound}")
    if m.get("status") in ("cancelled", "postponed"):
        problems.append(f"match status is {m.get('status')}")
    # Fixture conflicts: the same team cannot play two matches at the same
    # date and slot (simultaneous fixtures are impossible).
    for side, name in names.items():
        if not name or name.lower() in PLACEHOLDERS:
            continue
        for other in ctx["matches"]:
            if other["id"] == m["id"] or other.get("status") == "cancelled":
                continue
            if other.get("date") == m.get("date") and other.get("slot") == m.get("slot") \
                    and name in (other.get("team_a"), other.get("team_b")):
                problems.append(f"{name} is double-booked: {m['id']} and {other['id']} "
                                "are simultaneous")
    ok = not problems
    return _chk("teams_schedule", ok, "; ".join(problems),
                evidence=m["id"], evidence_at=m.get("created"),
                action="Confirm teams and reschedule via the tournament schedule.")


def _check_venue(ctx, m):
    b, problems = _select_venue_booking(ctx, m)
    if b:
        return _chk("venue_confirmed", not problems,
                    f"Booking {b['id']} confirmed" if not problems
                    else f"Booking {b['id']}: " + "; ".join(problems),
                    evidence=b["id"], evidence_at=b.get("created"),
                    freshness=_freshness(b.get("confirmed_at"), b.get("created"))[0],
                    action="Resolve the venue booking problem before match day.")
    covering = _bookings_covering_date(ctx, m.get("date"))
    wanted = m.get("venue")
    if wanted and covering:
        reason = f"Confirmed booking(s) exist for {m.get('date')} but not for match venue {wanted}"
    elif wanted:
        reason = f"No confirmed booking for match venue {wanted} on {m.get('date')}"
    else:
        reason = f"No confirmed venue booking covers {m.get('date')}"
    outstanding = [x["id"] for x in ctx["bookings"]
                   if x.get("status") in ("requested", "hold_requested")
                   and m.get("date") in _booking_dates(x)]
    if outstanding:
        reason += f"; outstanding request(s): {', '.join(outstanding)}"
    return _chk("venue_confirmed", False, reason,
                action="Confirm a venue booking for this match date and venue.")


def _doc_type(d):
    return d.get("doc_type") or d.get("kind") or "safety"


def _check_venue_docs(ctx, m):
    booking, booking_problems = _select_venue_booking(ctx, m)
    venue_id = (booking or {}).get("venue")
    if not venue_id:
        return _chk("venue_documents", False,
                    "No confirmed venue booking identifies the venue for these documents",
                    action="Confirm the venue booking before verifying venue documents.")
    docs = [d for d in ctx["venue_docs"] if d.get("venue") == venue_id]
    # Expiry is judged against the MATCH date, not today: a document that
    # expires mid-tournament must already fail for later fixtures.
    horizon = m.get("date") or date.today().isoformat()
    verified = [d for d in docs if d.get("verified") and d.get("verified_by")]
    verified_ids = {d["id"] for d in verified}
    if not docs:
        return _chk("venue_documents", False, "No venue safety documents for this venue",
                    action="Obtain and verify venue safety documents for this venue.")
    unverified = [d["id"] for d in docs if d["id"] not in verified_ids]
    expired = [d["id"] for d in verified
               if d.get("expires_at") and d["expires_at"] < horizon]
    # Every required document type needs its own verified, unexpired record —
    # one certificate cannot stand in for the others.
    current_types = {_doc_type(d) for d in verified
                     if not (d.get("expires_at") and d["expires_at"] < horizon)}
    missing_types = [t for t in REQUIRED_VENUE_DOC_TYPES if t not in current_types]
    problems = []
    if unverified:
        problems.append(f"{len(unverified)} document(s) unverified")
    if expired:
        problems.append(f"{len(expired)} document(s) expired before {horizon}")
    if missing_types:
        problems.append("missing required document type(s): " + ", ".join(missing_types))
    latest = max((d.get("verified_at") or d.get("created") or "" for d in verified),
                 default="")
    return _chk("venue_documents", not problems, "; ".join(problems),
                evidence=",".join(d["id"] for d in docs), evidence_at=latest or None,
                action="Verify current venue safety documents for every required type.")


def _check_risk_assessment(ctx, m):
    """A current, completed, human-approved risk assessment must apply to this
    match. 'Applicable' means the assessment is tournament-wide or explicitly
    scoped to this match/date; approval means a human verified the
    risk_assessment safety check (which stamps review_status='approved') and
    the verification has not lapsed before the match date."""
    applicable = []
    for r in ctx["risk_assessments"]:
        mids = r.get("match_ids") or []
        dates = {r.get("on_date"), *(r.get("dates") or [])} - {None}
        if mids and m["id"] not in mids:
            continue
        if dates and m.get("date") not in dates:
            continue
        applicable.append(r)
    problems = []
    if not applicable:
        problems.append("no risk assessment recorded for this tournament/match")
    else:
        complete = [r for r in applicable if r.get("hazards")]
        if not complete:
            problems.append("risk assessment has no recorded hazards")
        elif not any(r.get("review_status") == "approved" for r in complete):
            problems.append("risk assessment is not human-approved")
    verified = _safety_check_verified(ctx, "risk_assessment", m.get("date"))
    if not verified:
        problems.append("risk_assessment safety check is not human-verified "
                        f"for {m.get('date') or 'the match date'}")
    latest = max([*(r.get("approved_at") or r.get("created") or ""
                    for r in applicable),
                  *((verified or {}).get("verified_at") or "")], default="")
    return _chk("risk_assessment", not problems, "; ".join(problems)
                or "Risk assessment current and human-approved",
                evidence=",".join(r["id"] for r in applicable[:3]) or None,
                evidence_at=latest or None,
                action="Record a structured risk assessment and have a human "
                       "verify the risk_assessment safety check.")


def _check_participants(ctx, m):
    """Each side's roster is validated independently: the team must have a
    non-empty registered roster that meets the configured competition minimum,
    and every registered participant must be cleared (approved, consent,
    verified DOB, age-eligible) for THIS match date. An empty or incomplete
    roster can never pass."""
    teams = [t for t in dict.fromkeys(
        [(m.get("team_a") or "").strip(), (m.get("team_b") or "").strip()])
        if t and t.lower() not in PLACEHOLDERS]
    if not teams:
        return _chk("participant_eligibility", False,
                    "Match teams are unresolved; no roster can be verified",
                    action="Confirm both teams before checking participant eligibility.")
    problems = []
    evidence_ids = []
    for team in teams:
        roster = [p for p in ctx["participants"]
                  if p.get("team") == team or p.get("team_id") == team]
        if not roster:
            problems.append(f"{team}: no registered roster")
            continue
        minimum = _roster_min(ctx, team)
        if minimum and len(roster) < minimum:
            problems.append(f"{team}: roster has {len(roster)} registered "
                            f"participant(s), minimum is {minimum}")
        uncleared = [p["id"] for p in roster
                     if not _participant_cleared(ctx["store"], p, ctx["tname"],
                                                 m.get("date"))]
        if uncleared:
            problems.append(f"{team}: {len(uncleared)} participant(s) not "
                            f"cleared for {m.get('date')}")
        evidence_ids.extend(p["id"] for p in roster[:5])
    ok = not problems
    return _chk("participant_eligibility", ok, "; ".join(problems)
                or "Both rosters registered and cleared for this match date",
                evidence=",".join(evidence_ids) or None,
                action="Complete registration, roster size, age verification, "
                       "guardian consent and approval for both teams.")


def _reply_covers(store, out_id, contact_id, on_date, role, tname):
    """Mirror of domain._availability_request_ok for store-param use."""
    out = _get(store, out_id)
    if not out or out.get("direction") != "out" or out.get("contact") != contact_id:
        return False
    if "Availability" not in (out.get("subject") or ""):
        return False
    body = out.get("body") or ""
    if on_date not in body:
        return False
    if not re.search(r"(?<!\w)" + re.escape(role) + r"(?!\w)", body):
        return False
    named = re.findall(r"tournament '([^']+)'", body) or re.findall(r"tournament ([\w-]+)", body)
    if named:
        return bool(tname) and tname in named
    return not tname


def _credential_valid_on(store, contact_id, role, on_date):
    """A verified staff credential that has not expired before the shift date."""
    creds = _find(store, "staff_credential", contact=contact_id, role=role)
    return any(x.get("verified")
               and (not x.get("expires_at") or x["expires_at"] >= (on_date or ""))
               for x in creds)


def _usable_assignment(store, ctx, a, m):
    """Assignment counts only with a real availability reply that actually
    confirms availability, and for qualified roles a human-verified
    qualification plus a credential valid on the match date."""
    if a.get("match"):
        if a["match"] != m["id"] or a.get("date") != m.get("date"):
            return False
    elif not (a.get("tournament") == ctx["tname"] and a.get("date") == m.get("date")):
        return False
    ev = _get(store, a.get("evidence") or "")
    if not ev or ev.get("direction") != "in":
        return False
    if not _reply_confirms_availability(ev):
        return False
    if not _reply_covers(store, ev.get("reply_to_interaction_id"),
                         a.get("contact"), a.get("date"), a.get("role"),
                         a.get("tournament") or ctx["tname"]):
        return False
    if a.get("role") in (m.get("qualified_roles") or []):
        c = ctx["contacts"].get(a.get("contact")) or _get(store, a.get("contact"))
        if not c or a["role"] not in (c.get("qualified_roles") or []):
            return False
        if c.get("qualification_verified_by") != "human":
            return False
        if not _credential_valid_on(store, a.get("contact"), a["role"], m.get("date")):
            return False
    return True


def _covering_assignments(store, ctx, m):
    return [a for a in ctx["assignments"]
            if a.get("status") == "assigned" and _usable_assignment(store, ctx, a, m)]


def _simultaneous_conflicts(store, ctx, m):
    """Contacts whose usable assignments cover two matches at the same date
    and slot — one official cannot be in two places at once. Mirrors the
    conflict detection in domain._staffing_gaps but only counts assignments
    that are actually usable (verified availability + qualifications).
    Conflicts are scoped to the matches they actually affect: an unrelated
    fixture elsewhere in the tournament is not penalised."""
    per_contact = {}
    for om in ctx["matches"]:
        for a in _covering_assignments(store, ctx, om):
            key = (a.get("contact"), om.get("date"), om.get("slot"))
            per_contact.setdefault(key, set()).add(om["id"])
    return [f"{contact} is assigned to simultaneous matches "
            f"{', '.join(sorted(ids))} on {d} slot {slot}"
            for (contact, d, slot), ids in sorted(per_contact.items(), key=str)
            if len(ids) > 1 and m["id"] in ids]


def _check_staffing(store, ctx, m):
    roles = m.get("required_roles") or STAFFING.get(ctx["sport"], STAFFING["football"])["roles"]
    covering = _covering_assignments(store, ctx, m)
    problems = _simultaneous_conflicts(store, ctx, m)
    for role, need in roles.items():
        have = len({a["contact"] for a in covering if a.get("role") == role})
        if have < need:
            problems.append(f"{role}: need {need}, have {have}")
    latest = max((a.get("created") or "" for a in covering), default="")
    ok = not problems
    return [_chk("staffing", ok, "; ".join(problems) or "All required roles covered",
                 evidence=",".join(sorted({a["id"] for a in covering})) or None,
                 evidence_at=latest or None,
                 action="Assign officials for every required role on this date.")]


def _check_staffing_qualification(store, ctx, m):
    """Every covering assignee in a qualified role must hold a verified
    human qualification and a verified credential for that role."""
    qualified_roles = set(m.get("qualified_roles") or [])
    covering = _covering_assignments(store, ctx, m)
    problems = []
    for a in covering:
        role = a.get("role")
        if role not in qualified_roles:
            continue
        c = ctx["contacts"].get(a.get("contact")) or _get(store, a.get("contact"))
        name = (c or {}).get("name") or a.get("contact")
        if not c or role not in (c.get("qualified_roles") or []):
            problems.append(f"{name}: {role} not in qualified roles")
        elif c.get("qualification_verified_by") != "human":
            problems.append(f"{name}: {role} qualification not human-verified")
        else:
            if not _credential_valid_on(store, a.get("contact"), role, m.get("date")):
                problems.append(f"{name}: no verified {role} credential valid on {m.get('date')}")
    latest = max((a.get("created") or "" for a in covering), default="")
    return [_chk("staffing_qualification", not problems,
                 "; ".join(problems) or "Qualifications verified",
                 evidence=",".join(sorted({a["id"] for a in covering})) or None,
                 evidence_at=latest or None,
                 action="Verify staff credentials and re-assign qualified officials.")]


def _credential_ok(c, on_date):
    exp = c.get("expires_at") or ""
    return c.get("verified") and (not exp or exp >= on_date)


def _medical_problems(store, ctx, booking, on_date):
    """Mirror of domain._booking_covers for store-param use."""
    problems = []
    if booking.get("status") != "confirmed":
        problems.append("booking is not confirmed")
    if not booking.get("human_confirmed"):
        problems.append("booking was not human-confirmed")
    if booking.get("on_date") != on_date:
        problems.append(f"booking is for {booking.get('on_date')}, not {on_date}")
    if booking.get("tournament") != ctx["tname"]:
        problems.append("booking belongs to another tournament")
    contact = _get(store, booking.get("provider_contact") or "")
    if not contact:
        problems.append("provider is not a verified CRM contact")
    coverage = (booking.get("coverage") or "").lower().replace("_", " ")
    if "first aid" not in coverage and "medical" not in coverage:
        problems.append("booking does not include first-aid coverage")
    creds = [c for c in ctx["medical_credentials"] if c.get("booking") == booking["id"]]
    if not creds:
        problems.append("no supporting credentials")
    elif not all(_credential_ok(c, on_date) for c in creds):
        problems.append("credentials missing, unverified or expired for this date")
    elif not booking.get("credentials_verified"):
        problems.append("credentials not human-verified")
    return problems


def _check_medical(store, ctx, m):
    on_date = m.get("date")
    cands = [b for b in ctx["medical"]
             if b.get("tournament") == ctx["tname"] and b.get("on_date") == on_date
             and b.get("status") == "confirmed"]
    best = None
    for b in cands:
        problems = _medical_problems(store, ctx, b, on_date)
        if not problems:
            latest = max((c.get("verified_at") or c.get("created") or ""
                          for c in ctx["medical_credentials"]
                          if c.get("booking") == b["id"]), default=b.get("created") or "")
            fresh, _ = _freshness(latest)
            return (
                _chk("medical_booking", True, f"Booking {b['id']} covers {on_date}",
                     evidence=b["id"], evidence_at=latest or None, freshness=fresh),
                _chk("medical_credentials", True, "Credentials verified",
                     evidence=b["id"], evidence_at=latest or None, freshness=fresh),
            )
        if best is None or len(problems) < len(best[1]):
            best = (b, problems)
    if best:
        b, problems = best
        return (
            _chk("medical_booking", False, f"{on_date}: " + "; ".join(problems),
                 evidence=b["id"], evidence_at=b.get("created"),
                 action="Re-book and verify medical cover for this date."),
            _chk("medical_credentials", False, "; ".join(problems),
                 evidence=b["id"], evidence_at=b.get("created"),
                 action="Verify medical provider credentials."),
        )
    reason = f"No confirmed medical booking for {on_date}"
    return (
        _chk("medical_booking", False, reason,
             action="Book and verify medical coverage for this match date."),
        _chk("medical_credentials", False, reason,
             action="Book and verify medical coverage for this match date."),
    )


def _active_disruption(ctx, m, scenario):
    """An unresolved disruption of `scenario` that covers this match — by
    stored affected-match id, or by tournament+date for date-scoped alerts."""
    for d in ctx.get("disruptions") or []:
        if (d.get("scenario") or d.get("kind")) != scenario:
            continue
        for am in d.get("affected_matches") or []:
            if am.get("match_id") == m["id"]:
                return d
        ddate = d.get("on_date") or (d.get("fields") or {}).get("on_date")
        if ddate and ddate == m.get("date"):
            tnames = set(d.get("affected_tournaments") or [])
            if not tnames or ctx["tname"] in tnames \
                    or any(am.get("tournament") == ctx["tname"]
                           for am in d.get("affected_matches") or []):
                return d
    return None


def _check_weather(store, ctx, m, live_mode):
    d = m.get("date")
    checks = [c for c in ctx["weather"] if c.get("on_date") == d]
    disruption = _active_disruption(ctx, m, "weather_warning")
    if disruption and not checks:
        return _chk("weather", False,
                    f"Active weather warning ({disruption['id']}); no weather check for {d}",
                    action="Record a fresh weather check and a human safety decision, or postpone.")
    if not checks:
        return _chk("weather", False, f"No weather check recorded for {d}",
                    action="Record a weather check for this match date.")
    latest = max(checks, key=lambda c: c.get("retrieved_at") or "")
    gap = None
    try:
        gap = (date.fromisoformat(d) - date.fromisoformat(
            (latest.get("retrieved_at") or "")[:10])).days
    except ValueError:
        pass
    forecast = latest.get("forecast") or {}
    problems = []
    if gap is None or gap > FRESH_DAYS:
        problems.append(f"forecast is stale (retrieved {(latest.get('retrieved_at') or '')[:10]})")
    if gap is not None and gap < 0:
        problems.append("forecast retrieved after the match date")
    if latest.get("beyond_forecast") or "beyond_forecast_window" in (forecast.get("alerts") or []):
        problems.append("forecast beyond the reliable window")
    if forecast.get("date") != d or not forecast.get("source"):
        problems.append("no forecast data for this date")
    if live_mode and latest.get("simulated"):
        problems.append("weather data is simulated on a live programme")
    material = [a for a in (forecast.get("alerts") or []) if a != "lightning_data_unavailable"]
    if disruption:
        problems.append(f"active weather warning disruption {disruption['id']} "
                        "needs a human safety decision or postponement")
    if material:
        decision = next((x for x in ctx["weather_decisions"]
                         if x.get("on_date") == d
                         and x.get("decision") in ("proceed", "mitigate", "postpone")), None)
        if not decision:
            problems.append(f"weather alert {material} needs a human safety decision")
        elif decision.get("decision") == "postpone":
            problems.append("human safety decision is to postpone this match date")
        elif (decision.get("decided_at") or "") < (latest.get("retrieved_at") or ""):
            problems.append("human weather decision predates the latest forecast; review again")
    fresh, _ = _freshness(latest.get("retrieved_at"))
    return _chk("weather", not problems, "; ".join(problems) or "Weather verified",
                evidence=latest["id"], evidence_at=latest.get("retrieved_at"),
                freshness=fresh if not problems else "stale",
                action="Re-check weather and record a human safety decision.")


def _equipment_linked(ctx, o, m):
    """An order counts only when it is explicitly scoped to this tournament or
    this match — a generic procurement record cannot satisfy every fixture."""
    match_ids = o.get("match_ids") or []
    if match_ids and m["id"] not in match_ids:
        return False
    if o.get("tournament"):
        return o.get("tournament") == ctx["tname"]
    return bool(match_ids)


def _norm_item(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _order_delivery_problems(ctx, o, m):
    """Why an order is NOT physically present for this match. Only a
    'delivered' order carrying delivery evidence, a human-verified receipt
    and an on-time expected delivery counts — ordered, confirmed or
    in-transit stock is never on the pitch."""
    problems = []
    if o.get("status") != "delivered":
        problems.append(f"status '{o.get('status') or 'unknown'}' is not delivered")
    if not (o.get("delivered_at") or o.get("delivery_note")):
        problems.append("marked delivered without delivery evidence")
    if not o.get("receipt_verified"):
        problems.append("receipt not human-verified")
    on = m.get("date") or ""
    if not o.get("expected_delivery"):
        problems.append("no expected delivery date")
    elif on and o["expected_delivery"] > on:
        problems.append(f"expected delivery {o['expected_delivery']} is after match date {on}")
    if o.get("sport") and ctx.get("sport") and o["sport"] != ctx["sport"]:
        problems.append(f"sport '{o['sport']}' incompatible with '{ctx['sport']}'")
    return problems


def _order_usable(ctx, o, m, sport=""):
    """Order-level compatibility for quantity accounting: recognised status,
    linked scope and sport compatibility (order vs programme vs requirement)."""
    if o.get("status") in ("failed", "cancelled", "draft", "quoted"):
        return False
    if o.get("sport") and ctx.get("sport") and o["sport"] != ctx["sport"]:
        return False
    if sport and o.get("sport") and o["sport"] != sport:
        return False
    return True


def _line_qty(lines, item, unit="", sport=""):
    """Sum quantities on structured lines matching the item; unit and sport
    are enforced only when both sides declare them."""
    want, wunit = _norm_item(item), _norm_item(unit)
    wsport = (sport or "").strip().lower()
    total = 0.0
    for ln in lines or []:
        if not isinstance(ln, dict) or _norm_item(ln.get("item")) != want:
            continue
        lunit = _norm_item(ln.get("unit"))
        if wunit and lunit and lunit != wunit:
            continue
        lsport = str(ln.get("sport") or "").strip().lower()
        if wsport and lsport and lsport != wsport:
            continue
        try:
            total += float(ln.get("quantity") or 0)
        except (TypeError, ValueError):
            continue
    return total


def _req_quantities(ctx, req, m):
    """(ordered_qty, received_qty) for one requirement across linked orders.
    Ordered quantity comes from order `lines`; received quantity comes only
    from `received_lines` on orders that are physically delivered, on time
    and receipt-verified for this match."""
    item, unit, sport = req.get("item"), req.get("unit") or "", req.get("sport") or ""
    ordered = received = 0.0
    for o in ctx["orders"]:
        if not _equipment_linked(ctx, o, m) or not _order_usable(ctx, o, m, sport):
            continue
        ordered += _line_qty(o.get("lines"), item, unit, sport)
        if not _order_delivery_problems(ctx, o, m):
            received += _line_qty(o.get("received_lines"), item, unit, sport)
    return ordered, received


def _equipment_requirements(ctx, m):
    """Structured requirements applicable to this match: records scoped to
    this match plus tournament-wide records (no match binding)."""
    out = []
    for r in ctx.get("equipment_requirements") or []:
        mid = r.get("match_id") or ""
        mids = r.get("match_ids") or []
        if (mid and mid != m["id"]) or (mids and m["id"] not in mids):
            continue
        out.append(r)
    return out


def _check_structured_equipment(ctx, m, reqs):
    """Every declared requirement needs sufficient ORDERED quantity and
    sufficient human-verified RECEIVED quantity of the exact item. A
    mandatory requirement that is not physically satisfied fails the check;
    only non-mandatory shortfalls degrade the match to AT_RISK."""
    problems, warnings, evidence_ids = [], [], []
    for r in reqs:
        need = float(r.get("quantity") or 0)
        ordered, received = _req_quantities(ctx, r, m)
        label = r.get("item") or "?"
        if ordered < need:
            msg = f"'{label}': ordered {ordered:g} < required {need:g}"
        elif received < need:
            msg = f"'{label}': verified received {received:g} < required {need:g}"
        else:
            evidence_ids.append(r["id"])
            continue
        (problems if r.get("mandatory", True) else warnings).append(msg)
    mandatory = any(r.get("mandatory", True) for r in reqs)
    ok = not problems
    reason = "; ".join(problems + warnings) or \
        "All equipment requirements ordered, delivered on time and receipt-verified"
    chk = _chk("equipment", ok, reason,
               evidence=",".join(evidence_ids) or None, mandatory=mandatory,
               action="Order, deliver on time and human-verify receipt for "
                      "every required item.")
    if ok and warnings:
        chk["warning"] = True
    return chk


def _equipment_requirement(ctx, m):
    """Whether equipment is required for this match. Explicit flags on the
    match or tournament win; otherwise the existence of linked procurement
    orders means equipment was needed. Returns (required, reason)."""
    trec = _tournament_rec(ctx["store"], ctx["tname"]) or {}
    for src, label in ((m, "match"), (trec, "tournament")):
        for key in ("equipment_required", "requires_equipment"):
            v = src.get(key)
            if v is True or (isinstance(v, str) and v.strip().lower() in ("true", "yes", "required")):
                return True, f"equipment required by {label} record"
            if v is False or (isinstance(v, str) and v.strip().lower() in ("false", "no", "none")):
                return False, f"equipment explicitly not required by {label} record"
    linked = [o for o in ctx["orders"] if _equipment_linked(ctx, o, m)]
    if linked:
        return True, "procurement orders are linked to this match/tournament"
    return False, "no equipment requirement configured for this match"


def _check_equipment(ctx, m):
    reqs = _equipment_requirements(ctx, m)
    if reqs:
        return _check_structured_equipment(ctx, m, reqs)
    required, why_required = _equipment_requirement(ctx, m)
    orders = [o for o in ctx["orders"] if _equipment_linked(ctx, o, m)]
    ready = [o for o in orders if not _order_delivery_problems(ctx, o, m)]
    problems = []
    for o in orders:
        probs = _order_delivery_problems(ctx, o, m)
        if probs and o.get("status") not in ("failed", "cancelled", "draft", "quoted"):
            problems.append(f"{o['id']}: {'; '.join(probs[:3])}")
    if not required:
        return _chk("equipment", True, f"Not applicable: {why_required}",
                    applicability="not_applicable", mandatory=False,
                    action="")
    return _chk("equipment", bool(ready),
                f"{len(ready)} linked procurement order(s) delivered and "
                f"receipt-verified ({why_required})" if ready
                else "No compatible equipment order delivered and receipt-verified" +
                     (f"; issues: {'; '.join(problems[:4])}" if problems else "; no orders on file"),
                evidence=",".join(o["id"] for o in ready[:5]) or None,
                evidence_at=max((o.get("delivered_at") or o.get("created") or ""
                                 for o in ready), default="") or None,
                mandatory=True,
                action="Link an order to this match, deliver it on time and "
                       "human-verify the receipt.")


def _check_spending(ctx, m):
    total = sum(b.get("amount", 0) for b in ctx["budget"])
    committed = sum(c.get("amount", 0) for c in ctx["commitments"])
    remaining = total - committed
    pending = [a for a in ctx["approvals"]
               if a.get("decision") == "pending" and not a.get("superseded")
               and (a.get("tier") or 0) >= 3]
    pending_spend = [a for a in pending if a.get("tool") in SPEND_APPROVAL_TOOLS]
    # Financial approval is mandatory only when a relevant expenditure exists:
    # a recorded budget, commitments, spend-bearing orders or pending spend
    # approvals. A programme with no money movement at all is not_applicable.
    relevant = bool(ctx["budget"] or ctx["commitments"] or pending_spend
                    or any((o.get("amount") or 0) > 0 for o in ctx["orders"]))
    problems = []
    if relevant and not total:
        problems.append("no programme budget recorded")
    elif relevant and remaining < 0:
        problems.append(f"committed {committed} exceeds budget {total}")
    if committed and not total:
        problems.append("commitments exist without a recorded budget")
    if pending_spend:
        problems.append(f"{len(pending_spend)} financial approval(s) still pending "
                        f"({', '.join(sorted({a.get('tool') for a in pending_spend}))})")
    ok = not problems
    reason = "; ".join(problems) if problems else (
        f"Budget healthy (remaining {remaining:.0f})" if total
        else "No budget recorded")
    other_pending = len(pending) - len(pending_spend)
    if other_pending:
        reason += f"; {other_pending} non-financial approval(s) still pending"
    if not relevant:
        return _chk("spending_approval", True,
                    "Not applicable: no budget, commitments, orders or pending "
                    "financial approvals", applicability="not_applicable",
                    mandatory=False, action="")
    chk = _chk("spending_approval", ok, reason,
               evidence=",".join(a["id"] for a in pending_spend[:5]) or None,
               mandatory=True,
               action="Record the budget, resolve pending financial approvals and reduce overspending.")
    if ok and other_pending:
        # Pending non-financial approvals are warnings, not blockers.
        chk["warning"] = True
    return chk


EMERGENCY_PLAN_FIELDS = ("location", "entrance", "coordinator", "first_aid_contact",
                         "medical_facility", "access", "evacuation", "comms",
                         "escalation", "recording")


def _safety_check_verified(ctx, check, on_date=None):
    """A safety check counts only when a HUMAN verified it and the verification
    has not expired before the match date."""
    horizon = on_date or date.today().isoformat()
    rows = [r for r in _find(ctx["store"], "safety", tournament=ctx["tname"], check=check)
            if r.get("status") == "verified"
            and r.get("verified_by") == "human" and r.get("verified_at")
            and (not r.get("expires_at") or r["expires_at"] >= horizon)]
    return rows[-1] if rows else None


_CONTACT_DETAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _emergency_entry_reachable(ctx, e):
    """An emergency contact entry is only reachable when it points at a real
    contact record or carries a plausible phone number / email address."""
    if not isinstance(e, dict):
        return False
    cid = e.get("contact_id")
    if cid:
        return bool(_get(ctx["store"], cid))
    detail = str(e.get("phone_or_email") or e.get("email") or e.get("phone") or "").strip()
    if not detail:
        return False
    if "@" in detail:
        return bool(_CONTACT_DETAIL_RE.match(detail))
    return len(re.sub(r"\D", "", detail)) >= 7


def _check_emergency(ctx, m):
    plans = ctx["emergency_plans"]
    contacts = ctx["emergency_contacts"]
    on_date = m.get("date")
    problems = []
    plan = None
    plan_notes = []
    for p in plans:
        nested = p.get("plan") or {}
        missing = [k for k in EMERGENCY_PLAN_FIELDS
                   if not (p.get(k) or nested.get(k))]
        if not missing:
            plan = p
            break
        plan_notes.append(f"plan {p['id']} missing {', '.join(missing)}")
    if plan is None:
        problems.extend(plan_notes)
    if not plans:
        problems.append("no emergency response plan")
    contact_rec = None
    contact_notes = []
    for c in contacts:
        entries = c.get("contacts") or []
        roles = {e.get("role") for e in entries if isinstance(e, dict)}
        reachable = [e for e in entries if _emergency_entry_reachable(ctx, e)]
        if not ({"event_lead", "first_aid"} <= roles and reachable):
            contact_notes.append(
                f"contacts {c['id']} lack authorised event_lead/first_aid reachability")
            continue
        # the designated roles themselves must each be reachable
        bad = [e.get("role") for e in entries
               if isinstance(e, dict) and e.get("role") in ("event_lead", "first_aid")
               and not _emergency_entry_reachable(ctx, e)]
        if bad:
            contact_notes.append(
                f"contacts {c['id']} have unreachable {', '.join(sorted(set(bad)))} entries")
            continue
        contact_rec = c
        break
    if contact_rec is None:
        problems.extend(contact_notes)
    if not contacts:
        problems.append("no emergency contacts recorded")
    evidence_rows = []
    for check in ("emergency_plan", "emergency_contacts"):
        rec = _safety_check_verified(ctx, check, on_date)
        if not rec:
            problems.append(f"{check} is not human-verified for {on_date or 'the match date'}")
        else:
            evidence_rows.append(rec)
    latest = max([*(p.get("verified_at") or p.get("created") or "" for p in plans),
                  *(c.get("verified_at") or c.get("created") or "" for c in contacts),
                  *(r.get("verified_at") or r.get("created") or "" for r in evidence_rows)],
                 default="")
    ok = plan is not None and contact_rec is not None and not problems
    return _chk("emergency_plan", ok, "; ".join(problems) or "Plan and contacts verified",
                evidence=",".join([x["id"] for x in ([plan] if plan else []) +
                                          ([contact_rec] if contact_rec else []) +
                                          evidence_rows[:2]]) or None,
                evidence_at=latest or None,
                action="Complete and human-verify the emergency plan and contacts.")


def _run_sheet_covers(sheet, m):
    ids = sheet.get("match_ids") or []
    if ids:
        return m["id"] in ids
    return sheet.get("match_id") == m["id"]


def _check_run_sheet(ctx, m):
    sheets = [s for s in ctx["run_sheets"] if not s.get("invalidated")]
    fingerprint = _fingerprint(store=ctx["store"], ctx=ctx)
    version = _assessment_version(ctx=ctx)
    # A sign-off is current only when BOTH its material fingerprint and the
    # full assessment version (which covers medical, staffing, participant,
    # weather, venue-document and incident evidence) still match. Any change
    # to that evidence produces a new version and stale sign-offs/sheets fail.
    current = [s for s in ctx["signoffs"]
               if not s.get("invalidated") and s.get("fingerprint") == fingerprint
               and s.get("assessment_version") == version]
    current_ids = {x["id"]: x for x in current}
    valid = [s for s in sheets
             if s.get("signoff_id") in current_ids
             and _run_sheet_covers(s, m)
             and (not s.get("assessment_version")
                  or s.get("assessment_version") == current_ids[s["signoff_id"]].get("assessment_version"))]
    if valid:
        s = valid[-1]
        return _chk("run_sheet", True, f"Run sheet {s['id']} covers this match and current sign-off",
                    evidence=s["id"], evidence_at=s.get("created"),
                    action="")
    covering = [s for s in sheets if _run_sheet_covers(s, m)]
    evidence_id = (covering or sheets or ctx["run_sheets"] or [{}])[-1].get("id")
    if ctx["run_sheets"] and not sheets:
        reason = "All run sheets invalidated by a material change"
    elif covering:
        reason = "Run sheet is not linked to the current safety sign-off"
    else:
        reason = "No run sheet covers this match"
    return _chk("run_sheet", False, reason, evidence=evidence_id,
                action="Re-validate safety and generate a fresh run sheet for this match.")


def _evidence_parts(store, ctx):
    """Single source of truth for the safety digest inputs — delegates to
    ``domain._evidence_parts`` so the live store and rehearsal snapshots
    compute byte-identical digests."""
    from ..tools import domain as _domain
    return _domain._evidence_parts(ctx["store"], ctx["tname"], ctx["tid"])


def _fingerprint(store=None, ctx=None):
    """Material safety fingerprint: same evidence parts as the assessment
    version under its own digest label (see domain._fingerprint)."""
    if ctx is None:
        return ""
    from ..policy import _digest
    return _digest("fingerprint", ctx["tname"], _evidence_parts(store, ctx))


def _assessment_version(store=None, ctx=None):
    """Assessment version over the same evidence parts (see
    domain._assessment_version). Any material change to risk assessment,
    venue, documents, bookings, staffing, credentials, availability,
    participants, consent, medical, weather, emergency, equipment, teams,
    contacts or active disruptions yields a new version and stale
    sign-offs/run sheets stop counting."""
    if ctx is None:
        return ""
    from ..policy import _digest
    return _digest("assessment", ctx["tname"], _evidence_parts(store, ctx))


def match_checks(store, ctx, m, live_mode=None):
    """All requirement checks for one match."""
    if live_mode is None:
        adapter = getattr(RT, "adapter", None)
        live_mode = bool(adapter is not None and not getattr(adapter, "simulated", True))
    checks = []
    checks.append(_check_teams_schedule(ctx, m))
    checks.append(_check_venue(ctx, m))
    checks.append(_check_venue_docs(ctx, m))
    checks.append(_check_risk_assessment(ctx, m))
    checks.append(_check_participants(ctx, m))
    checks.extend(_check_staffing(store, ctx, m))
    checks.extend(_check_staffing_qualification(store, ctx, m))
    checks.extend(_check_medical(store, ctx, m))
    checks.append(_check_weather(store, ctx, m, live_mode))
    checks.append(_check_equipment(ctx, m))
    checks.append(_check_spending(ctx, m))
    checks.append(_check_emergency(ctx, m))
    checks.append(_check_run_sheet(ctx, m))
    return checks


def _warnings(checks):
    """Non-blocking warnings: a check that passes but rests on stale evidence,
    or that explicitly flags a warning (e.g. pending non-financial
    approvals)."""
    return [c for c in checks
            if c["status"] == "pass"
            and (c.get("evidence_freshness") == "stale" or c.get("warning"))]


def _rollup(checks):
    # A score never overrides a hard blocker: any failed mandatory
    # requirement is NO_GO regardless of everything else.
    if any(c["mandatory"] and c["status"] == "fail" for c in checks):
        return "NO_GO"
    if any(c["status"] == "fail" for c in checks) or _warnings(checks):
        return "AT_RISK"
    return "GO"


def _blockers(checks):
    return [c for c in checks if c["status"] == "fail"]


# -- public API ----------------------------------------------------------------

def calculate_match_readiness(match_id, store=None, live_mode=None):
    """Full readiness evaluation for one match."""
    st = _s(store)
    m = st.get(match_id)
    if not m or st.kind_of(match_id) != "match":
        raise KeyError(f"unknown match {match_id!r}")
    tname = _tname(store, m.get("tournament") or m.get("tournament_id"))
    ctx = _ctx(store, tname)
    checks = match_checks(store, ctx, m, live_mode=live_mode)
    return {
        "match_id": match_id,
        "tournament": tname,
        "tournament_id": ctx["tid"],
        "date": m.get("date"),
        "slot": m.get("slot"),
        "stage": m.get("stage"),
        "team_a": m.get("team_a"),
        "team_b": m.get("team_b"),
        "status": _rollup(checks),
        "checks": checks,
        "blockers": _blockers(checks),
        "computed_at": now(),
    }


def get_match_readiness_blockers(match_id, store=None, live_mode=None):
    return calculate_match_readiness(match_id, store=store, live_mode=live_mode)["blockers"]


def _tournament_matches(store, tournament):
    tname = _tname(store, tournament)
    tid = _tid(store, tournament)
    if not tname and not tid:
        return None, None, []
    matches = sorted(_find(store, "match", tournament=tname),
                     key=lambda m: (m.get("date", ""), m.get("slot", 0), m["id"]))
    # adopt matches linked by tournament_id even if the name differs
    extra = [m for m in _find(store, "match")
             if m.get("tournament_id") == tid and m.get("tournament") != tname]
    seen = {m["id"] for m in matches}
    matches += [m for m in extra if m["id"] not in seen]
    matches.sort(key=lambda m: (m.get("date", ""), m.get("slot", 0), m["id"]))
    return tname, tid, matches


def calculate_tournament_readiness(tournament, store=None, live_mode=None):
    """Aggregate readiness for every match in a tournament."""
    st = _s(store)
    tname, tid, matches = _tournament_matches(store, tournament)
    if tname is None:
        raise KeyError(f"unknown tournament {tournament!r}")
    if not matches:
        trec = _tournament_rec(store, tournament) or {}
        return {
            "tournament": tname, "tournament_id": tid or trec.get("id", ""),
            "status": "NO_GO", "matches": [], "summary": _summary([]),
            "sections": _sections(st, tname or tournament, tid or trec.get("id", "")),
            "computed_at": now(),
        }
    ctx = _ctx(store, tname)
    per = []
    for m in matches:
        checks = match_checks(store, ctx, m, live_mode=live_mode)
        per.append({
            "match_id": m["id"], "date": m.get("date"), "slot": m.get("slot"),
            "stage": m.get("stage"), "team_a": m.get("team_a"),
            "team_b": m.get("team_b"), "match_status": m.get("status"),
            "status": _rollup(checks), "checks": checks, "blockers": _blockers(checks),
        })
    statuses = [p["status"] for p in per]
    overall = "NO_GO" if "NO_GO" in statuses else ("AT_RISK" if "AT_RISK" in statuses else "GO")
    return {
        "tournament": tname, "tournament_id": tid or ctx["tid"],
        "status": overall, "matches": per, "summary": _summary(per),
        "sections": _sections(st, tname, ctx["tid"]),
        "computed_at": now(),
    }


def _summary(per):
    return {
        "total": len(per),
        "go": sum(1 for p in per if p["status"] == "GO"),
        "at_risk": sum(1 for p in per if p["status"] == "AT_RISK"),
        "no_go": sum(1 for p in per if p["status"] == "NO_GO"),
        "critical_blockers": sum(1 for p in per for c in p["blockers"] if c["mandatory"]),
        "blockers": sum(len(p["blockers"]) for p in per),
        "next_match": next((p["match_id"] for p in per
                            if p.get("date") and p["date"] >= date.today().isoformat()),
                           per[0]["match_id"] if per else None),
    }


def _sections(store, tname, tid):
    """Control-tower rollups: staffing, medical, venue, weather, safeguarding,
    equipment and outstanding approvals — all from real records."""
    ctx = _ctx(store, tname)
    staffing_gaps = []
    medical_gaps = []
    weather_alerts = []
    venue_dates = set()
    for m in ctx["matches"]:
        for c in match_checks(store, ctx, m):
            if c["status"] == "fail":
                if c["key"] == "staffing":
                    staffing_gaps.append({"match_id": m["id"], "date": m.get("date"),
                                          "reason": c["reason"]})
                if c["key"] in ("medical_booking", "medical_credentials"):
                    medical_gaps.append({"match_id": m["id"], "date": m.get("date"),
                                         "reason": c["reason"]})
                if c["key"] == "weather":
                    weather_alerts.append({"match_id": m["id"], "date": m.get("date"),
                                           "reason": c["reason"]})
        b = _booking_covers_date(ctx, m.get("date"))
        if b:
            venue_dates.add(m.get("date"))
    uncleared = [p["id"] for p in ctx["participants"]
                 if not _participant_cleared(store, p, tname)]
    pending = [a for a in ctx["approvals"]
               if a.get("decision") == "pending" and not a.get("superseded")]
    open_incidents = [i for i in ctx["incidents"]
                      if i.get("severity") == "critical" and not i.get("resolved")]
    return {
        "staffing": {"gaps": staffing_gaps,
                     "covered_matches": len(ctx["matches"]) - len({g["match_id"] for g in staffing_gaps}),
                     "total_matches": len(ctx["matches"])},
        "medical": {"gaps": medical_gaps},
        "venue": {"confirmed_dates": sorted(d for d in venue_dates if d),
                  "match_dates": sorted(ctx["match_dates"])},
        "weather": {"alerts": weather_alerts},
        "safeguarding": {"uncleared_participants": uncleared,
                         "total_participants": len(ctx["participants"])},
        "equipment": {"orders": [{"id": o["id"], "status": o.get("status"),
                                  "supplier": o.get("supplier") or o.get("contact")}
                                 for o in ctx["orders"]]},
        "approvals": {"pending": [{"id": a["id"], "tool": a.get("tool"),
                                   "tier": a.get("tier"), "agent": a.get("agent")}
                                  for a in pending]},
        "incidents": {"open_critical": [{"id": i["id"], "description": i.get("description")}
                                        for i in open_incidents]},
    }


def get_tournament_readiness_summary(tournament, store=None, live_mode=None):
    full = calculate_tournament_readiness(tournament, store=store, live_mode=live_mode)
    per = full["matches"]
    upcoming = [p for p in per if p.get("date") and p["date"] >= date.today().isoformat()]
    return {
        "tournament": full["tournament"],
        "tournament_id": full["tournament_id"],
        "status": full["status"],
        "summary": full["summary"],
        "critical_blockers": [
            {"match_id": p["match_id"], "date": p["date"],
             "team_a": p["team_a"], "team_b": p["team_b"],
             "blocker": c["requirement"], "reason": c["reason"],
             "agent": c["responsible_agent"], "action": c["recommended_action"]}
            for p in per for c in p["blockers"] if c["mandatory"]
        ][:50],
        "next_upcoming": upcoming[0]["match_id"] if upcoming else None,
        "computed_at": full["computed_at"],
    }
