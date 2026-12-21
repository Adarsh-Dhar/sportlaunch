"""Specialist tools. Arithmetic, fixtures, age checks and money live in code, not the model."""
from datetime import date, timedelta
from itertools import combinations

from ..policy import tool, Blocked
from ..runtime import TASK, RT
from .core import dispatch


def _need(rid, kind):
    item = RT.store.get(rid)
    if not item or not rid.startswith(kind + "-"):
        raise Blocked(f"unknown {kind} id {rid}")
    return item


def _evidence(interaction_id):
    item = _need(interaction_id, "interaction")
    if item["direction"] != "in":
        raise Blocked("Evidence must be a reply that was actually received.")
    return interaction_id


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
    dispatch(v["contact"], "Ground quote request", f"Is your ground free on {on_date} for an Under-16 cricket tournament? Please quote.")
    return RT.store.update(venue_id, stage="contacted")


@tool(1)
def record_venue_quote(venue_id: str, amount: float, evidence_id: str) -> dict:
    """Record a quote, citing the reply that contains it."""
    _need(venue_id, "venue")
    return RT.store.update(venue_id, stage="quoted", quote=amount, evidence=_evidence(evidence_id))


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
    _need(booking_id, "booking")
    return RT.store.update(booking_id, status="confirmed", evidence=_evidence(evidence_id))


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
    return RT.store.update(sponsor_id, stage=STAGES[2], evidence=_evidence(evidence_id))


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


@tool(1)
def record_score(match_id: str, runs_a: int, runs_b: int) -> dict:
    """Record a result."""
    _need(match_id, "match")
    return RT.store.update(match_id, runs_a=runs_a, runs_b=runs_b)


@tool(0)
def calculate_standings(tournament: str) -> list:
    """Points (win 2, tie 1) then run difference, group matches only."""
    table = {}
    for m in RT.store.find("match", tournament=tournament):
        if "runs_a" not in m or not m["stage"].startswith("Group"):
            continue
        for me, mine, theirs in ((m["team_a"], m["runs_a"], m["runs_b"]), (m["team_b"], m["runs_b"], m["runs_a"])):
            row = table.setdefault(me, {"team": me, "group": m["stage"], "points": 0, "run_diff": 0})
            row["points"] += 2 if mine > theirs else 1 if mine == theirs else 0
            row["run_diff"] += mine - theirs
    return sorted(table.values(), key=lambda r: (r["group"], -r["points"], -r["run_diff"]))


@tool(1)
def generate_bracket(tournament: str) -> list:
    """Fill semi-finals and the final from standings and recorded scores."""
    matches = RT.store.find("match", tournament=tournament)
    groups = [m for m in matches if m["stage"].startswith("Group")]
    if not groups or any("runs_a" not in m for m in groups):
        raise Blocked("All group matches need scores first.")
    ranks, seen = {}, {}
    for row in calculate_standings(tournament)["data"]:
        letter = row["group"][-1]
        seen[letter] = seen.get(letter, 0) + 1
        ranks[f"{letter}{seen[letter]}"] = row["team"]
        if len(matches) - len(groups) == 1 and seen[letter] < 3:     # single group: final only
            ranks[["1st", "2nd"][seen[letter] - 1]] = row["team"]
    for i, m in enumerate((m for m in matches if m["stage"].startswith("Semi")), 1):
        if "runs_a" in m and m["runs_a"] != m["runs_b"]:
            ranks[f"Winner SF{i}"] = m["team_a"] if m["runs_a"] > m["runs_b"] else m["team_b"]
    return [RT.store.update(m["id"], team_a=ranks.get(m["team_a"], m["team_a"]), team_b=ranks.get(m["team_b"], m["team_b"]))
            for m in matches if not m["stage"].startswith("Group")]


# Workforce
@tool(2)
def request_availability(contact_id: str, on_date: str, role: str) -> dict:
    """Ask a coach, umpire or volunteer whether they are free."""
    return dispatch(contact_id, "Availability request", f"Are you available as {role} on {on_date}?")


@tool(1)
def assign_shift(contact_id: str, on_date: str, role: str, evidence_id: str) -> dict:
    """Assign someone who replied that they are available."""
    return RT.store.add("assignment", contact=contact_id, date=on_date, role=role,
                        status="assigned", evidence=_evidence(evidence_id))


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
    """Budget, committed and remaining."""
    return _money()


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
def calculate_equipment(teams: int, matches: int) -> dict:
    """Estimated kit and balls."""
    return {"kit_sets": teams, "balls": matches * 2, "stump_sets": 2, "first_aid_kits": 1}


@tool(2)
def request_supplier_quote(contact_id: str, items: str) -> dict:
    """Ask a supplier for a quote."""
    return dispatch(contact_id, "Quote request", f"Please quote for: {items}")


@tool(3)
def place_order(supplier: str, items: str, amount: float) -> dict:
    """Order goods or transport."""
    _commit(amount, f"order {supplier}")
    return RT.store.add("order", supplier=supplier, items=items, amount=amount, status="ordered")


# Event safety
CHECKS = ["risk_assessment", "first_aid_cover", "venue_documents", "weather", "emergency_plan", "emergency_contacts"]


@tool(1)
def create_safety_record(tournament: str, check: str, details: str, evidence_id: str) -> dict:
    """check: one of risk_assessment, first_aid_cover, venue_documents, weather, emergency_plan,
    emergency_contacts. evidence_id is a received reply id, required for first aid and venue documents."""
    if check not in CHECKS:
        raise Blocked(f"check must be one of {CHECKS}")
    if check in ("first_aid_cover", "venue_documents"):
        _evidence(evidence_id)
    return RT.store.add("safety", id=f"safety-{tournament}-{check}", tournament=tournament,
                        check=check, details=details, evidence=evidence_id)


@tool(2)
def request_medical_quote(contact_id: str, on_date: str) -> dict:
    """Ask a medical provider to quote for cover."""
    return dispatch(contact_id, "Medical cover", f"Can you provide first aid cover on {on_date}? Please quote.")


@tool(0)
def check_weather_alerts(city: str, on_date: str) -> dict:
    """Weather and heat risks."""
    return RT.adapter.weather(city, on_date)


def _checks_complete(tournament):
    have = {r["check"] for r in RT.store.find("safety", tournament=tournament)}
    missing = [c for c in CHECKS if c not in have]
    if missing:
        raise Blocked(f"Missing checks: {missing}")


@tool(4, check=_checks_complete)
def request_safety_signoff(tournament: str) -> dict:
    """A human signs off event safety once every check is recorded."""
    have = {r["check"] for r in RT.store.find("safety", tournament=tournament)}
    missing = [c for c in CHECKS if c not in have]
    if missing:
        raise Blocked(f"Missing checks: {missing}")
    return RT.store.add("signoff", tournament=tournament)


@tool(1)
def escalate_safety_incident(description: str) -> dict:
    """Alert the human event lead at once. No approval needed."""
    print(f"\n!!! SAFETY ESCALATION: {description}\n!!! Call emergency services if anyone is at risk.\n")
    return RT.store.add("incident", description=description, task=TASK.get(), resolved=False)


# Operations and impact
@tool(1)
def create_run_sheet(tournament: str) -> list:
    """Run sheet from the fixtures. Requires a safety sign-off."""
    if not RT.store.find("signoff", tournament=tournament):
        raise Blocked("No safety sign-off for this tournament.")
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
            "matches_completed": sum("runs_a" in m for m in s.find("match")),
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
def record_incident(description: str) -> dict:
    """Log a minor incident. Use escalate_safety_incident for anything serious."""
    return RT.store.add("incident", description=description, task=TASK.get(), resolved=False)


def _record(tournament, check, details, evidence_id=""):
    return RT.store.add("safety", id=f"safety-{tournament}-{check}", tournament=tournament,
                        check=check, details=details, evidence=evidence_id)


@tool(1)
def create_event_risk_assessment(tournament: str, risks_and_controls: str) -> dict:
    """Record the risk assessment."""
    return _record(tournament, "risk_assessment", risks_and_controls)


@tool(1)
def verify_venue_safety_documents(tournament: str, details: str, evidence_id: str) -> dict:
    """Record documents received from the venue, citing its reply."""
    return _record(tournament, "venue_documents", details, _evidence(evidence_id))


@tool(1)
def create_emergency_response_plan(tournament: str, plan: str) -> dict:
    """Record the emergency plan."""
    return _record(tournament, "emergency_plan", plan)


@tool(0)
def create_safety_checklist(tournament: str) -> dict:
    """Which safety checks are done or missing."""
    have = {r["check"] for r in RT.store.find("safety", tournament=tournament)}
    return {c: c in have for c in CHECKS}


@tool(0)
def search_medical_providers(city: str) -> list:
    """Local first aid and ambulance services."""
    return RT.adapter.search("medical", city)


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
