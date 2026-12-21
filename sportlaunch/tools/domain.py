"""Specialist tools. Arithmetic, fixtures, age checks and money live in code, not the model."""
from datetime import date, timedelta
from itertools import combinations

from ..policy import tool, Blocked, _digest
from ..runtime import TASK, RT
from ..store import now
from .core import dispatch


def _need(rid, kind):
    item = RT.store.get(rid)
    if not item or not rid.startswith(kind + "-"):
        raise Blocked(f"unknown {kind} id {rid}")
    return item


def _evidence(interaction_id, contact_id=None):
    """An inbound reply, optionally bound to the contact it must come from."""
    item = _need(interaction_id, "interaction")
    if item["direction"] != "in":
        raise Blocked("Evidence must be a reply that was actually received.")
    if contact_id and item.get("contact") and item["contact"] != contact_id:
        raise Blocked("The reply is not from the expected contact.")
    return interaction_id


def _contact_for(name):
    """Resolve a free-text provider/supplier name to a CRM contact, if any."""
    found = RT.store.find("contact", name=name)
    return found[0]["id"] if found else None


def _sport():
    """Sport for this programme, inferred from the goal (default football)."""
    goal = (RT.store.find("programme") or [{}])[0].get("goal", "").lower()
    return "cricket" if "cricket" in goal else "football"


def _money():
    total = sum(b["amount"] for b in RT.store.find("budget"))
    spent = sum(c["amount"] for c in RT.store.find("commitment"))
    return {"budget": total, "committed": spent, "remaining": total - spent}


def _commit(amount, label):
    if amount <= 0 or amount > _money()["remaining"]:
        raise Blocked(f"Amount {amount} is not within the remaining budget {_money()['remaining']}.")
    RT.store.add("commitment", amount=amount, label=label)


# Venues
@tool(1)
def save_venue(name: str, contact_id: str) -> dict:
    """Start tracking a venue (stage: identified)."""
    old = RT.store.find("venue", name=name)
    return old[0] if old else RT.store.add("venue", name=name, contact=contact_id, stage="identified")


@tool(2)
def request_quote(venue_id: str, on_date: str) -> dict:
    """Ask a venue for price and availability (YYYY-MM-DD)."""
    v = _need(venue_id, "venue")
    dispatch(v["contact"], "Ground quote request",
             f"Is your ground free on {on_date} for an Under-16 {_sport()} tournament? Please quote.")
    return RT.store.update(venue_id, stage="contacted")


@tool(1)
def record_venue_quote(venue_id: str, amount: float, evidence_id: str) -> dict:
    """Record a quote, citing the reply that contains it."""
    _need(venue_id, "venue")
    v = RT.store.get(venue_id)
    return RT.store.update(venue_id, stage="quoted", quote=amount,
                           evidence=_evidence(evidence_id, v.get("contact")))


@tool(0)
def compare_quotes() -> list:
    """Quoted venues, cheapest first."""
    return sorted((v for v in RT.store.find("venue") if "quote" in v), key=lambda v: v["quote"])


def _can_book(venue_id, on_date, amount):
    if _need(venue_id, "venue").get("quote") != amount:
        raise Blocked("Amount does not match the recorded quote.")
    if amount > _money()["remaining"]:
        raise Blocked("Not enough budget left.")


@tool(3, check=_can_book)
def confirm_booking(venue_id: str, on_date: str, amount: float) -> dict:
    """Request a booking. Needs approval of this exact venue, date and price."""
    v = _need(venue_id, "venue")
    if v.get("quote") != amount:
        raise Blocked("Amount does not match the recorded quote.")
    if RT.store.find("booking", venue=venue_id, date=on_date, status="requested"):
        raise Blocked("Already requested.")
    if amount > _money()["remaining"]:
        raise Blocked("Not enough budget left for this booking.")
    dispatch(v["contact"], "Booking request", f"Please confirm our booking on {on_date} at INR {amount}.")
    _commit(amount, f"venue {v['name']} {on_date}")
    return RT.store.add("booking", venue=venue_id, date=on_date, amount=amount, status="requested")


@tool(1)
def mark_booking_confirmed(booking_id: str, evidence_id: str) -> dict:
    """Mark confirmed only when the venue's reply confirms it."""
    b = _need(booking_id, "booking")
    v = RT.store.get(b.get("venue") or "") or {}
    return RT.store.update(booking_id, status="confirmed",
                           evidence=_evidence(evidence_id, v.get("contact")))


@tool(3)
def cancel_booking(booking_id: str, reason: str) -> dict:
    """Cancel a booking."""
    b = _need(booking_id, "booking")
    if b["status"] != "cancelled":
        RT.store.add("commitment", amount=-b["amount"], label=f"released {booking_id}")
    return RT.store.update(booking_id, status="cancelled", reason=reason)


# Sponsorship
STAGES = ["identified", "proposal_sent", "interest_expressed"]


@tool(1)
def save_sponsor(name: str, contact_id: str, fit_reason: str) -> dict:
    """Add a sponsor or grant to the pipeline."""
    old = RT.store.find("sponsor", name=name)
    return old[0] if old else RT.store.add("sponsor", name=name, contact=contact_id, fit=fit_reason, stage="identified")


@tool(2)
def submit_application(sponsor_id: str, proposal_text: str) -> dict:
    """Send a sponsorship proposal or grant application."""
    s = _need(sponsor_id, "sponsor")
    dispatch(s["contact"], "Sponsorship proposal", proposal_text)
    return RT.store.update(sponsor_id, stage="proposal_sent")


@tool(1)
def record_interest(sponsor_id: str, evidence_id: str) -> dict:
    """Record interest, citing the sponsor's reply. This is not secured funding."""
    _need(sponsor_id, "sponsor")
    s = RT.store.get(sponsor_id)
    return RT.store.update(sponsor_id, stage=STAGES[2],
                           evidence=_evidence(evidence_id, s.get("contact")))


@tool(4)
def record_pledge(sponsor_id: str, amount: float, money_received: bool) -> dict:
    """Human confirms a signed agreement or money received."""
    _need(sponsor_id, "sponsor")
    return RT.store.update(sponsor_id, amount=amount, stage="money_received" if money_received else "agreement_signed")


# Tournament
@tool(1)
def create_teams(tournament: str, team_names: list[str]) -> list:
    """Register teams (4 to 16) for a tournament."""
    if not 4 <= len(set(team_names)) <= 16 or len(set(team_names)) != len(team_names):
        raise Blocked("Need 4 to 16 distinct team names.")
    if RT.store.find("team", tournament=tournament):
        raise Blocked("Teams already exist for this tournament.")
    return [RT.store.add("team", tournament=tournament, name=n) for n in team_names]


def schedule(teams, start, per_day):
    """Groups plus semi-finals and final for 8+ teams; round robin plus final otherwise."""
    groups = [teams[0::2], teams[1::2]] if len(teams) >= 8 else [teams]
    stage = [(f"Group {'AB'[i]}", a, b) for i, g in enumerate(groups) for a, b in combinations(g, 2)]
    ko = ([("Semi-final 1", "A1", "B2"), ("Semi-final 2", "B1", "A2"), ("Final", "Winner SF1", "Winner SF2")]
          if len(groups) == 2 else [("Final", "1st", "2nd")])
    matches, day, slot, busy = [], 0, 0, {}
    queue = list(stage)
    while queue:
        pick = next((m for m in queue if busy.get(m[1], 0) < 2 and busy.get(m[2], 0) < 2), None)
        if pick is None or slot == per_day:
            day, slot, busy = day + 1, 0, {}
            continue
        queue.remove(pick)
        busy[pick[1]] = busy.get(pick[1], 0) + 1
        busy[pick[2]] = busy.get(pick[2], 0) + 1
        slot += 1
        matches.append((*pick, day, slot))
    day += 1                                   # knock-outs start on a fresh day
    for i, m in enumerate(ko):
        d = day + (1 if m[0] == "Final" else 0)
        matches.append((*m, d, i + 1))
    first = date.fromisoformat(start)
    return [dict(stage=s, team_a=a, team_b=b, date=str(first + timedelta(d)), slot=sl) for s, a, b, d, sl in matches]


@tool(1)
def generate_fixtures(tournament: str, start_date: str, matches_per_day: int) -> list:
    """Create the match schedule (one ground, up to 2 games per team per day)."""
    teams = [t["name"] for t in RT.store.find("team", tournament=tournament)]
    if not teams or matches_per_day < 1:
        raise Blocked("Create teams first and use at least 1 match per day.")
    if RT.store.find("match", tournament=tournament):
        raise Blocked("Fixtures already exist.")
    return [RT.store.add("match", tournament=tournament, officials_needed=3, **m)
            for m in schedule(teams, start_date, matches_per_day)]


def _score(m):
    """Generic score pair; legacy runs_a/runs_b records still read."""
    return (m.get("score_a", m.get("runs_a")), m.get("score_b", m.get("runs_b")))


@tool(1)
def record_score(match_id: str, score_a: int = None, score_b: int = None,
                 runs_a: int = None, runs_b: int = None) -> dict:
    """Record a result. score_a/score_b are sport-neutral; runs_a/runs_b accepted for legacy callers."""
    _need(match_id, "match")
    a, b = score_a if score_a is not None else runs_a, score_b if score_b is not None else runs_b
    if a is None or b is None:
        raise Blocked("Provide both scores (score_a, score_b).")
    return RT.store.update(match_id, score_a=a, score_b=b)


@tool(0)
def calculate_standings(tournament: str) -> list:
    """Points (win 2, tie 1) then run difference, group matches only."""
    table = {}
    for m in RT.store.find("match", tournament=tournament):
        if _score(m)[0] is None or not m["stage"].startswith("Group"):
            continue
        for me, mine, theirs in ((m["team_a"], *_score(m)), (m["team_b"], _score(m)[1], _score(m)[0])):
            row = table.setdefault(me, {"team": me, "group": m["stage"], "points": 0, "run_diff": 0})
            row["points"] += 2 if mine > theirs else 1 if mine == theirs else 0
            row["run_diff"] += mine - theirs
    return sorted(table.values(), key=lambda r: (r["group"], -r["points"], -r["run_diff"]))


@tool(1)
def generate_bracket(tournament: str) -> list:
    """Fill semi-finals and the final from standings and recorded scores."""
    matches = RT.store.find("match", tournament=tournament)
    groups = [m for m in matches if m["stage"].startswith("Group")]
    if not groups or any(_score(m)[0] is None for m in groups):
        raise Blocked("All group matches need scores first.")
    ranks, seen = {}, {}
    for row in calculate_standings(tournament)["data"]:
        letter = row["group"][-1]
        seen[letter] = seen.get(letter, 0) + 1
        ranks[f"{letter}{seen[letter]}"] = row["team"]
        if len(matches) - len(groups) == 1 and seen[letter] < 3:     # single group: final only
            ranks[["1st", "2nd"][seen[letter] - 1]] = row["team"]
    for i, m in enumerate((m for m in matches if m["stage"].startswith("Semi")), 1):
        a, b = _score(m)
        if a is not None and a != b:
            ranks[f"Winner SF{i}"] = m["team_a"] if a > b else m["team_b"]
    return [RT.store.update(m["id"], team_a=ranks.get(m["team_a"], m["team_a"]), team_b=ranks.get(m["team_b"], m["team_b"]))
            for m in matches if not m["stage"].startswith("Group")]


# Workforce
@tool(2)
def request_availability(contact_id: str, on_date: str, role: str) -> dict:
    """Ask a coach, umpire or volunteer whether they are free."""
    return dispatch(contact_id, "Availability request", f"Are you available as {role} on {on_date}?")


@tool(1)
def assign_shift(contact_id: str, on_date: str, role: str, evidence_id: str,
                 tournament: str = "", match_id: str = "") -> dict:
    """Assign someone who replied that they are available. Scope to a tournament/match."""
    if match_id:
        m = _need(match_id, "match")
        tournament = tournament or m.get("tournament", "")
    return RT.store.add("assignment", contact=contact_id, date=on_date, role=role,
                        tournament=tournament, match=match_id, status="assigned",
                        evidence=_evidence(evidence_id, contact_id))


@tool(1)
def cancel_assignment(assignment_id: str, reason: str) -> dict:
    """Record a cancellation so a replacement can be found."""
    _need(assignment_id, "assignment")
    return RT.store.update(assignment_id, status="cancelled", reason=reason)


# Safeguarding
@tool(1)
def register_participant(synthetic_name: str, dob: str, team: str, guardian_contact_id: str) -> dict:
    """Add a participant record. Minimal data; synthetic names in demo mode."""
    return RT.store.add("participant", name=synthetic_name, dob=dob, team=team,
                        guardian=guardian_contact_id, consent="missing", approved=False)


@tool(0)
def check_age(participant_id: str, on_date: str, under: int) -> dict:
    """Is the participant younger than the limit on that date?"""
    born, on = date.fromisoformat(_need(participant_id, "participant")["dob"]), date.fromisoformat(on_date)
    age = on.year - born.year - ((on.month, on.day) < (born.month, born.day))
    return {"age": age, "eligible": age < under}


@tool(2)
def send_guardian_form(guardian_contact_id: str, message: str) -> dict:
    """Send a registration and consent request to a guardian."""
    return dispatch(guardian_contact_id, "Registration and consent", message)


@tool(4)
def approve_participant(participant_id: str, consent_seen: bool) -> dict:
    """A human verifies consent and approves a child. Agents can only ask."""
    _need(participant_id, "participant")
    if not consent_seen:
        raise Blocked("No approval without consent.")
    return RT.store.update(participant_id, consent="verified", approved=True)


@tool(1)
def flag_record(participant_id: str, concern: str) -> dict:
    """Flag a record for human review."""
    _need(participant_id, "participant")
    return RT.store.add("flag", participant=participant_id, concern=concern)


# Finance and procurement
@tool(1)
def create_budget(label: str, amount: float) -> dict:
    """Set a budget line. The total cannot exceed the programme budget."""
    limit = RT.store.find("programme")[0]["budget"]
    others = sum(b["amount"] for b in RT.store.find("budget") if b["label"] != label)
    if amount < 0 or others + amount > limit:
        raise Blocked(f"Budget lines would exceed the programme budget of {limit}.")
    return RT.store.add("budget", id=f"budget-{label}", label=label, amount=amount)


@tool(0)
def get_budget_balance() -> dict:
    """Budget, committed and remaining, with a per-line breakdown."""
    s = RT.store
    lines = [{"label": b["label"], "amount": b["amount"]} for b in s.find("budget")]
    committed = {}
    for c in s.find("commitment"):
        committed[c.get("label", "?")] = committed.get(c.get("label", "?"), 0) + c["amount"]
    return {**_money(), "lines": lines, "committed_by_label": committed,
            "programme_budget": (s.find("programme") or [{}])[0].get("budget")}


@tool(1)
def record_invoice(supplier: str, amount: float) -> dict:
    """Record an invoice."""
    return RT.store.add("invoice", supplier=supplier, amount=amount, paid=False)


@tool(3)
def execute_payment(invoice_id: str, amount: float) -> dict:
    """Pay an invoice. Simulated only; real payments are not implemented."""
    inv = _need(invoice_id, "invoice")
    if not RT.adapter.simulated:
        raise Blocked("Live payments are not implemented.")
    if inv["paid"] or inv["amount"] != amount:
        raise Blocked("Already paid or amount mismatch.")
    return RT.store.update(invoice_id, paid=True)


@tool(0)
def calculate_equipment(teams: int, matches: int, sport: str = "") -> dict:
    """Estimated kit and match equipment for the programme's sport."""
    sport = sport or _sport()
    if sport == "cricket":
        return {"sport": "cricket", "kit_sets": teams, "balls": matches * 2,
                "stump_sets": 2, "first_aid_kits": 1}
    return {"sport": "football", "kit_sets": teams, "footballs": matches * 2,
            "match_balls": 2, "cones": teams, "first_aid_kits": 1}


@tool(2)
def request_supplier_quote(contact_id: str, items: str) -> dict:
    """Ask a supplier for a quote."""
    return dispatch(contact_id, "Quote request", f"Please quote for: {items}")


@tool(3)
def place_order(supplier: str, items: str, amount: float) -> dict:
    """Order goods or transport."""
    _commit(amount, f"order {supplier}")
    return RT.store.add("order", supplier=supplier, items=items, amount=amount, status="ordered")


# Event safety — evidence-based readiness
#
# Every mandatory check is a record with a status:
#   not_started -> in_progress -> pending_verification -> verified | failed | expired
# Evidence (quotes, documents, bookings, forecasts) is stored in its own records;
# a human verifies it through tier-4 tools. A quote is never coverage.

CHECKS = ["risk_assessment", "first_aid_cover", "venue_documents", "weather",
          "emergency_plan", "emergency_contacts"]
DERIVED = ["safeguarding_clearance", "staffing"]
ALL_CHECKS = CHECKS + DERIVED
STATUSES = ("not_started", "in_progress", "pending_verification", "verified", "failed", "expired")
SEVERITIES = ("minor", "serious", "critical")
FRESH_DAYS = 14          # weather forecast is only trusted this close to the event


def _check(tournament, check):
    return RT.store.get(f"safety-{tournament}-{check}")


def _set_check(tournament, check, status, **extra):
    if status not in STATUSES:
        raise Blocked(f"status must be one of {STATUSES}")
    rid = f"safety-{tournament}-{check}"
    old = RT.store.get(rid)
    data = dict(tournament=tournament, check=check, status=status, details=old.get("details", "") if old else "",
                evidence=old.get("evidence", "") if old else "", verified_by=old.get("verified_by") if old else None,
                verified_at=old.get("verified_at") if old else None, expires_at=old.get("expires_at") if old else None)
    data.update(extra)
    if status != "verified":
        data["verified_by"], data["verified_at"] = None, None
    return RT.store.add("safety", id=rid, **data)


def _event_date(tournament):
    dates = sorted(m["date"] for m in RT.store.find("match", tournament=tournament))
    return dates[0] if dates else None


@tool(1)
def update_safety_check(tournament: str, check: str, status: str, note: str = "") -> dict:
    """Move a check to in_progress, pending_verification or failed, with a reason."""
    if check not in CHECKS:
        raise Blocked(f"check must be one of {CHECKS}")
    if status not in ("in_progress", "pending_verification", "failed", "expired"):
        raise Blocked("Agents cannot mark a check verified; a human must.")
    return _set_check(tournament, check, status, details=note)


@tool(4)
def verify_safety_check(tournament: str, check: str, note: str = "") -> dict:
    """A human verifies the evidence behind a check. This is the only path to 'verified'."""
    if check not in CHECKS:
        raise Blocked(f"check must be one of {CHECKS}")
    return _set_check(tournament, check, "verified", verified_by="human", verified_at=now(),
                      details=note or (_check(tournament, check) or {}).get("details", ""))


@tool(0)
def create_safety_checklist(tournament: str) -> dict:
    """Status of every mandatory check plus derived safeguarding/staffing checks."""
    out = {c: (_check(tournament, c) or {}).get("status", "not_started") for c in CHECKS}
    out.update(_derived_checks(tournament))
    return out


def _derived_checks(tournament):
    """Checks computed from other agents' records; they cannot be hand-verified."""
    teams = {t["name"] for t in RT.store.find("team", tournament=tournament)}
    kids = [p for p in RT.store.find("participant") if p.get("team") in teams]
    safeguarding = ("not_applicable" if not kids else
                    "verified" if all(p["approved"] and p["consent"] == "verified" for p in kids) else "failed")
    matches = RT.store.find("match", tournament=tournament)
    match_ids = {m["id"] for m in matches}
    active = [a for a in RT.store.find("assignment") if a["status"] == "assigned"
              and (a.get("tournament") == tournament or a.get("match") in match_ids)]

    def covers(a, m):
        return a.get("match") == m["id"] or (not a.get("match") and a["date"] == m["date"])

    gaps = [f"{m['id']} {m['date']}: needs {m.get('officials_needed', 3)} officials, "
            f"has {len({a['contact'] for a in active if covers(a, m)})}"
            for m in matches
            if len({a["contact"] for a in active if covers(a, m)}) < m.get("officials_needed", 3)]
    staffing = ("not_applicable" if not matches else
                "verified" if not gaps else ("in_progress" if active else "failed"))
    return {"safeguarding_clearance": safeguarding, "staffing": staffing,
            "staffing_gaps": gaps}


# Structured risk assessment
@tool(1)
def create_event_risk_assessment(tournament: str, hazards: list) -> dict:
    """Record a structured risk assessment. hazards: list of dicts with hazard, likelihood,
    severity, controls, residual_risk, owner. The LLM drafts; a human verifies."""
    required = ("hazard", "likelihood", "severity", "controls", "residual_risk", "owner")
    if not isinstance(hazards, list) or not hazards:
        raise Blocked("hazards must be a non-empty list.")
    for h in hazards:
        missing = [k for k in required if k not in h]
        if missing:
            raise Blocked(f"each hazard needs {required}; missing {missing}")
    record = RT.store.add("risk_assessment", tournament=tournament, hazards=hazards,
                          review_status="pending_human_review")
    _set_check(tournament, "risk_assessment", "pending_verification",
               details=f"{len(hazards)} hazards recorded", evidence=record["id"])
    return record


# Medical cover
@tool(0)
def search_medical_providers(city: str) -> list:
    """Local first aid and ambulance services."""
    return RT.adapter.search("medical", city)


@tool(2)
def request_medical_quote(contact_id: str, on_date: str, details: str = "") -> dict:
    """Ask a medical provider to quote for cover."""
    return dispatch(contact_id, "Medical cover", f"Can you provide first aid cover on {on_date}? Please quote. {details}")


@tool(1)
def record_medical_quote(provider: str, on_date: str, amount: float, evidence_id: str,
                         details: str = "", tournament: str = "") -> dict:
    """Store a quotation for a tournament. A quote is not coverage."""
    return RT.store.add("medical_quote", provider=provider, on_date=on_date, amount=amount,
                        tournament=tournament, details=details,
                        evidence=_evidence(evidence_id, _contact_for(provider)), status="received")


@tool(1)
def record_medical_credentials(booking_id: str, document: str, evidence_id: str,
                               expires_at: str = "") -> dict:
    """Attach qualification/service documentation to a booking for human review."""
    booking = _need(booking_id, "medical_booking")
    return RT.store.add("medical_credential", booking=booking_id, document=document,
                        evidence=_evidence(evidence_id, _contact_for(booking.get("provider", ""))),
                        expires_at=expires_at, verified=False)


@tool(1)
def record_medical_booking(provider: str, on_date: str, coverage: str, evidence_id: str,
                           reference: str = "", tournament: str = "") -> dict:
    """Record confirmed first-aid coverage for a tournament. Requires the provider's
    confirmation reply from that provider's contact."""
    quote = RT.store.find("medical_quote", provider=provider, on_date=on_date,
                          tournament=tournament)
    if not quote:
        raise Blocked("No recorded quote from this provider for that date and tournament; "
                      "request and record one first.")
    return RT.store.add("medical_booking", provider=provider, on_date=on_date, coverage=coverage,
                        tournament=tournament, reference=reference,
                        evidence=_evidence(evidence_id, _contact_for(provider)), status="confirmed",
                        credentials_verified=False)


@tool(4)
def verify_medical_credentials(booking_id: str, note: str = "") -> dict:
    """A human verifies the provider's qualifications and service documents."""
    _need(booking_id, "medical_booking")
    creds = RT.store.find("medical_credential", booking=booking_id)
    if not creds:
        raise Blocked("No credentials on file for this booking.")
    for c in creds:
        RT.store.update(c["id"], verified=True, verified_by="human", verified_at=now())
    return RT.store.update(booking_id, credentials_verified=True)


@tool(0)
def check_medical_coverage(tournament: str) -> dict:
    """Does this tournament have confirmed cover for every match date? Quotes do not count."""
    dates = sorted({m["date"] for m in RT.store.find("match", tournament=tournament)})
    bookings = [b for b in RT.store.find("medical_booking", status="confirmed")
                if b.get("tournament") == tournament]
    covered = {b["on_date"] for b in bookings if b.get("credentials_verified")}
    return {"match_dates": dates, "covered_dates": sorted(covered),
            "gaps": [d for d in dates if d not in covered], "covered": all(d in covered for d in dates)}


def _first_aid_ok(tournament):
    """This tournament's confirmed, credential-verified cover must exist for every match date."""
    dates = sorted({m["date"] for m in RT.store.find("match", tournament=tournament)})
    if not dates:
        event = _event_date(tournament)
        dates = [event] if event else []
    bookings = [b for b in RT.store.find("medical_booking", status="confirmed")
                if b.get("tournament") == tournament]
    if not dates:
        return bool(bookings)
    covered = {b["on_date"] for b in bookings if b.get("credentials_verified")}
    return all(d in covered for d in dates)


def _venue_contact_for(tournament):
    """Contact of the venue booked for this tournament's matches, if known."""
    match_dates = {m["date"] for m in RT.store.find("match", tournament=tournament)}
    for b in RT.store.find("booking", status="confirmed"):
        if b.get("date") in match_dates:
            v = RT.store.get(b.get("venue") or "")
            if v:
                return v.get("contact")
    return None


# Venue safety documents
@tool(1)
def record_venue_documents_received(tournament: str, documents: list, evidence_id: str) -> dict:
    """Record that venue safety documents arrived. documents: list of dicts with name,
    kind (safety|insurance|fire|emergency_contacts|access|inspection), expires_at."""
    if not isinstance(documents, list) or not documents:
        raise Blocked("documents must be a non-empty list.")
    reply = _evidence(evidence_id, _venue_contact_for(tournament))
    ids = []
    for d in documents:
        ids.append(RT.store.add("venue_doc", tournament=tournament, name=d.get("name", "document"),
                                doc_type=d.get("kind", "safety"), expires_at=d.get("expires_at", ""),
                                evidence=reply, verified=False)["id"])
    _set_check(tournament, "venue_documents", "pending_verification",
               details=f"{len(ids)} documents received", evidence=reply)
    return {"document_ids": ids}


@tool(4)
def verify_venue_documents(tournament: str, document_ids: list, note: str = "") -> dict:
    """A human verifies the received documents are genuine, current and applicable."""
    docs = []
    for did in document_ids:
        doc = _need(did, "venue_doc")
        if doc["tournament"] != tournament:
            raise Blocked(f"{did} belongs to another tournament.")
        if doc.get("expires_at") and doc["expires_at"] < date.today().isoformat():
            raise Blocked(f"{did} is expired.")
        docs.append(RT.store.update(did, verified=True, verified_by="human", verified_at=now()))
    return {"verified": [d["id"] for d in docs]}


# Weather — one stored check per event date; each day needs a fresh forecast
def _match_dates(tournament):
    dates = sorted({m["date"] for m in RT.store.find("match", tournament=tournament)})
    if not dates and _event_date(tournament):
        dates = [_event_date(tournament)]
    return dates


@tool(1)
def record_weather_check(tournament: str, city: str, on_date: str = "") -> dict:
    """Fetch and store forecasts. With no on_date, checks every match date; pass a
    single date for a rolling recheck. Re-check within FRESH_DAYS of each event day."""
    dates = [on_date] if on_date else _match_dates(tournament)
    if not dates:
        raise Blocked("No match dates for this tournament yet.")
    records = []
    for d in dates:
        date.fromisoformat(d)
        forecast = RT.adapter.weather(city, d)
        horizon = (date.fromisoformat(d) - date.today()).days
        rec = RT.store.add("weather_check", tournament=tournament, city=city, on_date=d,
                           retrieved_at=now(), forecast=forecast, simulated=RT.adapter.simulated,
                           beyond_forecast=horizon > FRESH_DAYS)
        records.append(rec)
    stale = [r["on_date"] for r in records
             if (date.fromisoformat(r["on_date"]) - date.today()).days > FRESH_DAYS]
    _set_check(tournament, "weather", "pending_verification",
               details=f"forecast for {city} on {len(records)} date(s)" +
                       (f"; {len(stale)} beyond reliable window, recheck needed" if stale else ""),
               evidence=records[-1]["id"])
    return {"checks": len(records), "beyond_forecast": stale, "ids": [r["id"] for r in records]}


def _weather_ok(tournament):
    """Every event day needs a forecast retrieved within FRESH_DAYS before it."""
    dates = _match_dates(tournament)
    checks = RT.store.find("weather_check", tournament=tournament)
    if not checks:
        return False, "no weather check recorded"
    if checks[-1].get("simulated") and RT.adapter.simulated is False:
        return False, "weather data is simulated"
    for d in dates:
        day_checks = [c for c in checks if c["on_date"] == d]
        if not day_checks:
            return False, f"no weather check for {d}"
        latest = max(day_checks, key=lambda c: c["retrieved_at"])
        gap = (date.fromisoformat(d) - date.fromisoformat(latest["retrieved_at"][:10])).days
        if gap > FRESH_DAYS:
            return False, f"weather check for {d} is {gap} days before the event; recheck within {FRESH_DAYS} days"
        if gap < 0:
            return False, f"weather check for {d} was retrieved after the event date"
    return True, ""


# Emergency response plan and contacts
@tool(1)
def create_emergency_response_plan(tournament: str, plan: dict) -> dict:
    """Record the event-specific emergency plan. plan needs: location, entrance, coordinator,
    first_aid_contact, medical_facility, access, evacuation, comms, escalation, recording."""
    required = ("location", "entrance", "coordinator", "first_aid_contact", "medical_facility",
                "access", "evacuation", "comms", "escalation", "recording")
    missing = [k for k in required if not plan.get(k)]
    if missing:
        raise Blocked(f"emergency plan missing: {missing}")
    rec = RT.store.add("emergency_plan", tournament=tournament, **{k: plan[k] for k in required})
    _set_check(tournament, "emergency_plan", "pending_verification",
               details=f"plan for {plan['location']}", evidence=rec["id"])
    return rec


@tool(1)
def record_emergency_contacts(tournament: str, contacts: list) -> dict:
    """Record named emergency contacts. contacts: list of {name, role, phone_or_email,
    contact_id?}. Must include an event_lead and a first_aid contact. The event_lead
    entry should carry contact_id (or an email matching a CRM contact) so alerts reach
    a real, authorised person."""
    roles = {c.get("role") for c in contacts}
    if "event_lead" not in roles or "first_aid" not in roles:
        raise Blocked("Emergency contacts must name an event_lead and a first_aid contact.")
    lead = next(c for c in contacts if c.get("role") == "event_lead")
    rec = RT.store.add("emergency_contacts", tournament=tournament, contacts=contacts,
                       event_lead=lead.get("contact_id") or lead.get("phone_or_email", ""))
    _set_check(tournament, "emergency_contacts", "pending_verification",
               details=f"{len(contacts)} contacts", evidence=rec["id"])
    return rec


def _lead_contacts(tournament):
    """Contacts authorised to receive this tournament's emergency alerts:
    the event_lead recorded for the tournament, plus any contact a human has
    globally designated via designate_event_lead."""
    out = {}
    recs = RT.store.find("emergency_contacts", tournament=tournament)
    for rec in recs:
        lead_ref = rec.get("event_lead")
        if not lead_ref:
            continue
        c = RT.store.get(lead_ref) or next(
            (x for x in RT.store.find("contact") if x.get("email") == lead_ref), None)
        if c:
            out[c["id"]] = c
    for c in RT.store.find("contact", emergency_lead=True):
        out[c["id"]] = c
    return list(out.values())


# Incidents and real notification
@tool(1)
def escalate_safety_incident(tournament: str, severity: str, location: str, description: str) -> dict:
    """Report a safety incident. Creates a record and notifies the pre-authorised event lead.
    The AI supports the response; a human acknowledges and takes over."""
    if severity not in SEVERITIES:
        raise Blocked(f"severity must be one of {SEVERITIES}")
    incident = RT.store.add("incident", tournament=tournament, severity=severity, location=location,
                            description=description, task=TASK.get(), status="open",
                            acknowledged_by=None, resolved=False, created=now())
    _notify_lead(incident)
    return incident


def _notify_lead(incident):
    """Notify only this tournament's authorised emergency contacts."""
    leads = _lead_contacts(incident.get("tournament", ""))
    sent = []
    if not leads:
        RT.store.add("alert", alert_kind="no_event_lead", incident=incident["id"],
                     text="No event lead designated; a human must be told directly.")
        print(f"\n!!! SAFETY ESCALATION [{incident['severity'].upper()}] at {incident['location']}: "
              f"{incident['description']}\n!!! Call emergency services if anyone is at risk.\n")
        return sent
    subject = f"SAFETY INCIDENT [{incident['severity'].upper()}] {incident['tournament']}"
    body = (f"Incident {incident['id']} at {incident['location']}: {incident['description']}\n"
            f"Reported {incident['created']}. Acknowledge with acknowledge_incident.")
    for lead in leads:
        try:
            RT.adapter.notify(lead["email"], subject, body)
            sent.append({"contact": lead["id"], "channel": "email", "ok": True})
        except Exception as exc:
            RT.store.add("alert", alert_kind="notify_failed", incident=incident["id"], contact=lead["id"],
                         error=str(exc))
            sent.append({"contact": lead["id"], "channel": "email", "ok": False, "error": str(exc)})
    RT.store.update(incident["id"], notifications=sent)
    return sent


@tool(4)
def designate_event_lead(contact_id: str) -> dict:
    """A human authorises a contact as an emergency notification destination."""
    c = _need(contact_id, "contact")
    return RT.store.update(contact_id, emergency_lead=True, name=c["name"])


@tool(1)
def notify_event_lead(incident_id: str) -> dict:
    """Re-send the emergency notification for an incident."""
    incident = _need(incident_id, "incident")
    return {"notifications": _notify_lead(incident)}


@tool(0)
def get_incident_status(incident_id: str) -> dict:
    """Current status of an incident."""
    i = _need(incident_id, "incident")
    return {k: i.get(k) for k in ("id", "tournament", "severity", "location", "status",
                                 "acknowledged_by", "resolved", "created", "notifications")}


@tool(4)
def acknowledge_incident(incident_id: str, note: str = "") -> dict:
    """A human acknowledges the incident and takes over the response."""
    i = _need(incident_id, "incident")
    if i.get("resolved"):
        raise Blocked("Incident already resolved.")
    return RT.store.update(incident_id, status="acknowledged", acknowledged_by="human",
                           acknowledged_at=now(), ack_note=note)


@tool(1)
def escalate_unacknowledged_incident(incident_id: str) -> dict:
    """Re-notify and raise the alarm if a serious/critical incident is still unacknowledged."""
    i = _need(incident_id, "incident")
    if i.get("status") == "acknowledged" or i.get("resolved"):
        return {"incident": incident_id, "action": "none", "reason": "already acknowledged"}
    sent = _notify_lead(i)
    action = "renotified"
    if i.get("severity") in ("serious", "critical"):
        action = "escalated"
        RT.store.add("alert", alert_kind="unacknowledged_incident", incident=incident_id,
                     severity=i.get("severity"), text="Human event lead has not acknowledged.")
        print(f"\n!!! UNACKNOWLEDGED {(i.get('severity') or 'incident').upper()} INCIDENT {incident_id}: "
              f"{i['description']}\n")
    return {"incident": incident_id, "action": action, "notifications": sent}


@tool(1)
def record_incident_resolution(incident_id: str, resolution: str) -> dict:
    """Record the human-led resolution. Requires prior acknowledgement."""
    i = _need(incident_id, "incident")
    if i.get("status") != "acknowledged":
        raise Blocked("A human must acknowledge the incident before it can be resolved.")
    return RT.store.update(incident_id, status="resolved", resolved=True,
                           resolution=resolution, resolved_at=now())


# Sign-off — current-version only
def _assessment_version(tournament):
    """Digest of every piece of safety evidence a sign-off depends on. Any change —
    new incident, booking, credential, document, forecast, plan, contact or staffing
    assignment — produces a different version and invalidates the sign-off."""
    s = RT.store
    teams = {t["name"] for t in s.find("team", tournament=tournament)}
    parts = {
        "checks": sorted((c["check"], c.get("verified_at"), c.get("status"))
                         for c in s.find("safety", tournament=tournament)),
        "risk": sorted((r["id"], r.get("review_status")) for r in s.find("risk_assessment", tournament=tournament)),
        "medical_quotes": sorted((q["id"], q.get("tournament"), q["on_date"]) for q in s.find("medical_quote")),
        "medical_bookings": sorted((b["id"], b.get("tournament"), b["on_date"], b["status"],
                                    b.get("credentials_verified")) for b in s.find("medical_booking")),
        "credentials": sorted((c["id"], c.get("verified"), c.get("expires_at"))
                              for c in s.find("medical_credential")),
        "venue_docs": sorted((d["id"], d.get("verified"), d.get("expires_at"))
                             for d in s.find("venue_doc", tournament=tournament)),
        "weather": sorted((w["id"], w["on_date"], w["retrieved_at"]) for w in s.find("weather_check", tournament=tournament)),
        "plans": sorted(p["id"] for p in s.find("emergency_plan", tournament=tournament)) +
                 sorted(e["id"] for e in s.find("emergency_contacts", tournament=tournament)),
        "incidents": sorted((i["id"], i.get("severity"), i.get("status"), i.get("resolved"))
                            for i in s.find("incident", tournament=tournament)),
        "staffing": sorted((a["id"], a.get("status"), a["date"], a.get("match"))
                           for a in s.find("assignment")
                           if a.get("tournament") == tournament or
                           a.get("match") in {m["id"] for m in s.find("match", tournament=tournament)}),
        "participants": sorted((p["id"], p.get("approved"), p.get("consent"))
                               for p in s.find("participant") if p.get("team") in teams),
    }
    return _digest("assessment", tournament, parts)


def _fingerprint(tournament):
    """Material conditions the sign-off depends on: dates, venue, bookings."""
    matches = sorted((m["date"], m["stage"]) for m in RT.store.find("match", tournament=tournament))
    venues = sorted((v["id"], v["name"], v.get("stage")) for v in RT.store.find("venue"))
    bookings = sorted((b["venue"], b["date"], b["status"]) for b in RT.store.find("booking"))
    return _digest("fingerprint", tournament, matches, venues, bookings)


def _open_critical_incidents(tournament):
    return [i for i in RT.store.find("incident", tournament=tournament)
            if i.get("severity") == "critical" and not i.get("resolved")]


CHECK_EVIDENCE = {"risk_assessment": "risk_assessment", "emergency_plan": "emergency_plan",
                  "emergency_contacts": "emergency_contacts"}


def _check_ready(tournament, check):
    """Return (ok, reason) for one mandatory check."""
    rec = _check(tournament, check)
    status = (rec or {}).get("status", "not_started")
    if status != "verified":
        return False, f"{check} is {status}"
    kind = CHECK_EVIDENCE.get(check)
    if kind and not RT.store.find(kind, tournament=tournament):
        return False, f"{check} is verified but has no supporting record"
    if check == "first_aid_cover" and not _first_aid_ok(tournament):
        return False, "first_aid_cover verified but no confirmed, credential-verified booking covers the match dates"
    if check == "venue_documents":
        docs = RT.store.find("venue_doc", tournament=tournament)
        today = date.today().isoformat()
        if not docs or not all(d.get("verified") for d in docs):
            return False, "venue documents missing or unverified"
        if any(d.get("expires_at") and d["expires_at"] < today for d in docs):
            return False, "a venue document is expired"
    if check == "weather":
        ok, why = _weather_ok(tournament)
        if not ok:
            return False, why
    if check == "emergency_contacts":
        if not _lead_contacts(tournament):
            return False, "emergency_contacts verified but no authorised event lead can be notified"
    return True, ""


def _safety_ready(tournament, **_):
    problems = []
    for c in CHECKS:
        ok, why = _check_ready(tournament, c)
        if not ok:
            problems.append(why)
    for c, status in _derived_checks(tournament).items():
        if status == "failed":
            problems.append(f"{c} failed")
        elif status == "in_progress":
            problems.append(f"{c} still in progress")
    critical = _open_critical_incidents(tournament)
    if critical:
        problems.append(f"{len(critical)} unresolved critical incident(s)")
    if problems:
        raise Blocked("Safety sign-off blocked: " + "; ".join(problems))


@tool(4, check=_safety_ready)
def request_safety_signoff(tournament: str, event_date: str = "") -> dict:
    """A human signs off event safety. Requires every check verified with valid evidence,
    no unresolved critical incidents, and a current weather review."""
    _safety_ready(tournament)
    return RT.store.add("signoff", tournament=tournament, event_date=event_date or _event_date(tournament),
                        assessment_version=_assessment_version(tournament),
                        fingerprint=_fingerprint(tournament), evidence_reviewed=True,
                        approved_by="human", approved_at=now())


@tool(1)
def invalidate_safety_signoff(tournament: str, reason: str) -> dict:
    """Mark the current sign-off stale after a material change (venue, date, conditions)."""
    for s in RT.store.find("signoff", tournament=tournament):
        if not s.get("invalidated"):
            RT.store.update(s["id"], invalidated=True, invalidated_reason=reason, invalidated_at=now())
    return {"invalidated": True, "reason": reason}


def _current_signoff(tournament):
    version = _assessment_version(tournament)
    for s in reversed(RT.store.find("signoff", tournament=tournament)):
        if (not s.get("invalidated") and s.get("fingerprint") == _fingerprint(tournament)
                and s.get("assessment_version") == version):
            return s
    return None


# Operations and impact
@tool(1)
def create_run_sheet(tournament: str) -> list:
    """Run sheet from the fixtures. Requires a current sign-off AND a fresh full
    safety-readiness check — evidence may have changed since sign-off."""
    _safety_ready(tournament)
    signoff = _current_signoff(tournament)
    if not signoff:
        stale = [s for s in RT.store.find("signoff", tournament=tournament) if not s.get("invalidated")]
        raise Blocked("Safety sign-off is missing or stale; a fresh human sign-off is required."
                      if stale else "No safety sign-off for this tournament.")
    return RT.store.find("match", tournament=tournament)


@tool(1)
def record_checkin(person: str, tournament: str) -> dict:
    """Record a team or staff arrival."""
    return RT.store.add("checkin", person=person, tournament=tournament)


@tool(2)
def broadcast_update(contact_ids: list[str], message: str) -> list:
    """Send a schedule change to adult contacts."""
    return [dispatch(c, "Schedule update", message) for c in contact_ids]


@tool(0)
def calculate_impact() -> dict:
    """Confirmed outcomes only, from the database."""
    s = RT.store
    return {"simulated": RT.adapter.simulated,
            "matches_completed": sum(_score(m)[0] is not None for m in s.find("match")),
            "approved_participants": len(s.find("participant", approved=True)),
            "confirmed_bookings": len(s.find("booking", status="confirmed")),
            "money_received": sum(x.get("amount", 0) for x in s.find("sponsor", stage="money_received")),
            **_money()}


@tool(1)
def generate_report(title: str, text: str) -> dict:
    """Store a report."""
    return RT.store.add("report", title=title, text=text, simulated=RT.adapter.simulated)


# Registration
@tool(1)
def create_form(title: str, fields: list[str]) -> dict:
    """Create a registration form. Ask only for what is needed."""
    return RT.store.add("form", title=title, fields=fields)


@tool(0)
def get_responses(form_id: str) -> list:
    """Form responses (synthetic in demo mode)."""
    _need(form_id, "form")
    if not RT.adapter.simulated:
        raise Blocked("Live forms are not connected.")
    return [{"synthetic_name": f"Demo Child {i}", "dob": "2013-01-01"} for i in range(1, 4)]


@tool(1)
def record_consent(participant_id: str, evidence_id: str) -> dict:
    """Record that a guardian's reply arrived. A human still has to verify and approve."""
    p = _need(participant_id, "participant")
    reply = RT.store.get(_evidence(evidence_id))
    if reply["contact"] != p["guardian"]:
        raise Blocked("The reply is not from this child's guardian.")
    return RT.store.update(participant_id, consent="received", evidence=evidence_id)


@tool(0)
def check_documents(participant_id: str) -> dict:
    """What is still missing."""
    p = _need(participant_id, "participant")
    return {"missing": [] if p["consent"] != "missing" else ["guardian consent"], "approved": p["approved"]}


# Venue extras
@tool(0)
def check_availability(venue_id: str) -> dict:
    """What we know from the venue's replies."""
    v = _need(venue_id, "venue")
    replies = RT.store.find("interaction", direction="in", contact=v["contact"])
    return {"venue": v["name"], "stage": v["stage"], "latest_reply": replies[-1]["text"] if replies else None}


@tool(3)
def hold_booking(venue_id: str, on_date: str) -> dict:
    """Ask for a provisional hold."""
    v = _need(venue_id, "venue")
    dispatch(v["contact"], "Hold request", f"Please hold {on_date} for us provisionally.")
    return RT.store.add("booking", venue=venue_id, date=on_date, amount=0, status="hold_requested")


@tool(1)
def create_calendar_event(title: str, on_date: str) -> dict:
    """Add to the programme calendar."""
    date.fromisoformat(on_date)
    return RT.store.add("calendar", title=title, date=on_date)


# Funding extras
@tool(0)
def score_sponsor_fit(supports_youth: bool, supports_sport: bool, local: bool) -> dict:
    """Simple fit score out of 100."""
    return {"score": 40 * supports_youth + 40 * supports_sport + 20 * local}


@tool(0)
def check_grant_eligibility(required: list[str], we_have: list[str]) -> dict:
    """Compare a grant's requirements with what we have."""
    missing = [r for r in required if r not in we_have]
    return {"eligible": not missing, "missing": missing}


@tool(1)
def generate_proposal(sponsor_id: str, ask_amount: float, benefits: str) -> dict:
    """Build a proposal draft from recorded facts."""
    s, p = _need(sponsor_id, "sponsor"), RT.store.find("programme")[0]
    text = f"Dear {s['name']},\n{p['goal']}. We request INR {ask_amount:.0f}. In return: {benefits}."
    return RT.store.add("proposal", sponsor=sponsor_id, text=text)


@tool(1)
def track_deliverable(sponsor_id: str, item: str, delivered: bool) -> dict:
    """Track what we owe a sponsor."""
    _need(sponsor_id, "sponsor")
    return RT.store.add("deliverable", id=f"deliverable-{sponsor_id}-{item}", sponsor=sponsor_id, item=item, delivered=delivered)


# Tournament extras
@tool(0)
def recommend_format(teams: int) -> dict:
    """Suggested format and match count."""
    if not 4 <= teams <= 16:
        raise Blocked("4 to 16 teams supported")
    count = len(schedule([str(i) for i in range(teams)], "2027-01-01", 4))
    return {"format": "two groups and knock-outs" if teams >= 8 else "round robin and final", "matches": count}


@tool(0)
def check_conflicts(tournament: str) -> list:
    """Teams with more than two matches on a day."""
    count = {}
    for m in RT.store.find("match", tournament=tournament):
        for team in (m["team_a"], m["team_b"]):
            count[(team, m["date"])] = count.get((team, m["date"]), 0) + 1
    return [{"team": t, "date": d} for (t, d), n in count.items() if n > 2]


@tool(0)
def generate_certificates(tournament: str) -> list:
    """Certificate text for every team."""
    return [f"Certificate of participation: {t['name']}, {tournament}" for t in RT.store.find("team", tournament=tournament)]


# Money and orders
@tool(3)
def record_commitment(label: str, amount: float) -> dict:
    """Reserve money from the budget."""
    _commit(amount, label)
    return _money()


@tool(1)
def reconcile_invoice(invoice_id: str, order_id: str) -> dict:
    """Does the invoice match the order?"""
    inv, order = _need(invoice_id, "invoice"), _need(order_id, "order")
    return RT.store.update(invoice_id, order=order_id, matches=inv["amount"] == order["amount"])


@tool(1)
def create_purchase_order(supplier: str, items: str, amount: float) -> dict:
    """Draft an order. Nothing is placed."""
    return RT.store.add("po", supplier=supplier, items=items, amount=amount, status="draft")


@tool(0)
def track_delivery(order_id: str) -> dict:
    """Order status."""
    return _need(order_id, "order")


# Operations and safety
@tool(1)
def record_incident(description: str, tournament: str = "") -> dict:
    """Log a minor incident. Use escalate_safety_incident for anything serious."""
    return RT.store.add("incident", tournament=tournament, description=description,
                        task=TASK.get(), status="logged", resolved=False)


# Workforce extras
@tool(0)
def check_qualification(contact_id: str) -> dict:
    """Qualifications on file. Never a judgement about suitability with children."""
    c = _need(contact_id, "contact")
    return {"name": c["name"], "verified": False, "note": "A human must check certificates and background."}


@tool(0)
def find_replacement(role_category: str, excluding_contact_id: str) -> list:
    """Other known people: category coach, umpire or volunteer."""
    return [c for c in RT.store.find("contact", category=role_category) if c["id"] != excluding_contact_id]
