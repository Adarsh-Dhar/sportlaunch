"""Specialist tools. Arithmetic, fixtures, age checks and money live in code, not the model."""
import re
import uuid
from datetime import date, timedelta
from itertools import combinations

from ..policy import tool, Blocked, _digest, _request_approval
from ..runtime import TASK, RT
from ..store import DuplicateKey, now
from .core import dispatch

# Tools whose pending tier-3+ approvals represent unapproved financial
# commitments. Matchday readiness treats a pending approval for one of these
# as a spending blocker, and the safety digest covers their state so a
# decided/changed financial approval invalidates stale sign-offs.
FINANCIAL_APPROVAL_TOOLS = {
    "confirm_booking", "mark_booking_confirmed", "cancel_booking", "hold_booking",
    "record_pledge", "execute_payment", "place_order", "create_purchase_order",
    "record_medical_booking", "book_medical_coverage", "record_commitment",
    "record_invoice", "reconcile_invoice",
}


def _need(rid, kind):
    item = RT.store.get(rid)
    # kind_of is authoritative: record ids do not have to carry a
    # "<kind>-" prefix (clones, imports and legacy rows may not).
    if not item or RT.store.kind_of(rid) != kind:
        raise Blocked(f"unknown {kind} id {rid}")
    return item


def _evidence(interaction_id, contact_id, request=None, request_subject=None):
    """An inbound reply bound to the exact contact and the outgoing request it answers.

    Requires: a real inbound interaction, an exact expected contact id, a sender
    address matching that contact's email, and a reply_to link to an outbound
    message sent to the same contact (optionally a specific request id or a
    subject substring). Missing contact or sender information is rejected.
    """
    item = _need(interaction_id, "interaction")
    if item["direction"] != "in":
        raise Blocked("Evidence must be a reply that was actually received.")
    if not contact_id:
        raise Blocked("Evidence requires the expected contact id.")
    contact = RT.store.get(contact_id)
    if not contact:
        raise Blocked(f"unknown contact {contact_id}")
    if item.get("contact") != contact_id:
        raise Blocked("The reply is not from the expected contact.")
    src = (item.get("source") or "").strip().lower()
    email = (contact.get("email") or "").strip().lower()
    if not src or not email or src != email:
        raise Blocked("The reply sender does not match the expected contact's email.")
    out_id = item.get("reply_to_interaction_id")
    if not out_id:
        raise Blocked("The reply is not correlated to an outgoing request.")
    out = RT.store.get(out_id)
    if not out or out.get("direction") != "out" or out.get("contact") != contact_id:
        raise Blocked("The reply is not correlated to this contact's outgoing request.")
    if request is not None and out_id != request:
        raise Blocked("The reply answers a different request than the one being verified.")
    if request_subject and request_subject not in (out.get("subject") or ""):
        raise Blocked(f"The reply does not answer a '{request_subject}' request.")
    return interaction_id


def _request_for(contact_id, *needles, subject=""):
    """Id of the latest outbound interaction to a contact matching subject/body needles."""
    cands = [i for i in RT.store.find("interaction", direction="out", contact=contact_id)
             if (not subject or subject in (i.get("subject") or ""))
             and all(n in ((i.get("subject") or "") + " " + (i.get("body") or "")) for n in needles)]
    return cands[-1]["id"] if cands else None


def _must_request(contact_id, *needles, subject="", what="request"):
    rid = _request_for(contact_id, *needles, subject=subject)
    if not rid:
        raise Blocked(f"No outgoing {what} found for this contact; send one first.")
    return rid


def _sport():
    """Sport for this programme, inferred from the goal (default football)."""
    goal = (RT.store.find("programme") or [{}])[0].get("goal", "").lower()
    return "cricket" if "cricket" in goal else "football"


# Tournament identity. Agents may still pass a display name, but records are
# linked through the tournament record's stable id; the name is only a label.
TOURNAMENT_SCOPED_KINDS = (
    "team", "match", "participant", "booking", "medical_quote", "medical_booking",
    "assignment", "safety", "risk_assessment", "venue_doc", "weather_check",
    "weather_decision", "emergency_plan", "emergency_contacts", "incident",
    "run_sheet", "signoff", "checkin",
)


def _exact_tournament(ref):
    if not ref:
        return None
    for rec in RT.store.find("tournament"):
        if ref in (rec.get("id"), rec.get("name"), rec.get("canonical_name")) \
                or ref in (rec.get("aliases") or []):
            return rec
    return None


def _canonical_tournament(ref):
    """Resolve an id/name/alias. In a single-tournament programme an unknown
    label is treated as an alias of the canonical tournament; with several
    tournaments only an exact id/name matches."""
    if not ref:
        return None
    rec = _exact_tournament(ref)
    if rec:
        return rec
    recs = RT.store.find("tournament")
    return recs[0] if len(recs) == 1 else None


def _tname(ref):
    rec = _canonical_tournament(ref)
    return (rec.get("name") or rec.get("canonical_name") or rec["id"]) if rec else ref


def _tid(ref):
    rec = _canonical_tournament(ref)
    return rec["id"] if rec else ""


def _tfields(ref):
    rec = _canonical_tournament(ref)
    if not rec:
        return {"tournament": ref, "tournament_id": ""}
    return {"tournament": rec.get("name") or rec.get("canonical_name") or rec["id"],
            "tournament_id": rec["id"]}


def _adopt_legacy_tournaments(rec, first=False):
    """Attach records written before the tournament record existed. The first
    tournament in a programme adopts every unlinked tournament-scoped record;
    later tournaments adopt only records already labelled with that name."""
    names = {rec.get("name"), rec.get("canonical_name"), rec["id"], *(rec.get("aliases") or [])}
    for kind in TOURNAMENT_SCOPED_KINDS:
        for row in RT.store.find(kind):
            label = row.get("tournament")
            if not label or row.get("tournament_id"):
                continue
            if first or label in names:
                RT.store.update(row["id"], tournament=rec.get("name") or rec["id"],
                                tournament_id=rec["id"])


def _ensure_tournament(ref):
    """Exact id/name wins; otherwise create a new tournament record. Unlike
    _canonical_tournament this never collapses an unknown name into an existing
    tournament, so genuinely separate events can coexist."""
    rec = _exact_tournament(ref)
    if rec:
        return rec
    recs = RT.store.find("tournament")
    rec = RT.store.add("tournament", name=ref, canonical_name=ref, status="active",
                       start_date="", end_date="", aliases=[])
    _adopt_legacy_tournaments(rec, first=not recs)
    return rec


def _money():
    total = sum(b["amount"] for b in RT.store.find("budget"))
    spent = sum(c["amount"] for c in RT.store.find("commitment"))
    return {"budget": total, "committed": spent, "remaining": total - spent}


# Record kinds a commitment may legitimately pay for. source_type must equal the
# linked record's actual kind, so a commitment can never point at the wrong type.
COMMITMENT_SOURCES = {"booking", "order", "invoice", "obligation", "medical_booking"}


def _commit(amount, label, source_type="", source_id=""):
    """Record a financial commitment exactly once per source obligation.

    EVERY commitment must reference a real obligation record via source_type
    and source_id: the pair dedupes, so the same obligation can never be
    committed twice even under a different label or amount. source_type must
    equal the linked record's actual kind. Money that is not tied to a booking,
    order or invoice must first be declared with create_obligation and then
    committed against that obligation's id (source_type='obligation') — the
    system never invents an obligation on the caller's behalf. The check runs
    before a unique-keyed insert, so retries cannot double-commit even under
    concurrency, and tier>=2 idempotency prevents re-execution anyway.
    """
    commitments = RT.store.find("commitment")
    if source_id and not source_type:
        raise Blocked("source_id requires source_type.")
    if not source_id:
        raise Blocked("A commitment must reference the obligation it pays for. Call "
                      "create_obligation first, then pass source_type='obligation' and "
                      "source_id=<obligation id> — or link the booking, order or invoice.")
    kind = RT.store.kind_of(source_id)
    if kind is None:
        raise Blocked(f"Unknown source record {source_id}; a commitment must link to "
                      "the booking, order, obligation or other record it pays for.")
    if kind != source_type or source_type not in COMMITMENT_SOURCES:
        raise Blocked(f"{source_id} is a {kind!r} record, not a payable {source_type!r} "
                      f"obligation; source_type must match the record type "
                      f"({', '.join(sorted(COMMITMENT_SOURCES))}).")
    existing = next((c for c in commitments
                     if c.get("source_type") == source_type and c.get("source_id") == source_id), None)
    key = f"{source_type}:{source_id}"
    if existing:
        if existing["amount"] != amount:
            raise Blocked(f"A commitment for {label} already exists with amount "
                          f"{existing['amount']}, not {amount}.")
        return existing
    if amount <= 0 or amount > _money()["remaining"]:
        raise Blocked(f"Amount {amount} is not within the remaining budget {_money()['remaining']}.")
    try:
        return RT.store.add_unique("commitment", key, amount=amount, label=label,
                                   source_type=source_type, source_id=source_id)
    except DuplicateKey:
        again = next((c for c in RT.store.find("commitment")
                      if c.get("source_type") == source_type and c.get("source_id") == source_id), None)
        if again and again["amount"] == amount:
            return again
        raise Blocked(f"A commitment for {label} already exists with a different amount.")


# Venues
@tool(1)
def save_venue(name: str, contact_id: str, city: str = "", capacity: int = None) -> dict:
    """Start tracking a venue (stage: identified)."""
    old = RT.store.find("venue", name=name)
    if old:
        return old[0]
    data = {"name": name, "contact": contact_id, "stage": "identified", "task": TASK.get()}
    if city:
        data["city"] = city
    if capacity is not None:
        if capacity < 0:
            raise Blocked("capacity cannot be negative")
        data["capacity"] = capacity
    return RT.store.add("venue", **data)


@tool(1)
def update_venue_details(venue_id: str, name: str = None, contact_id: str = None,
                         city: str = None, capacity: int = None) -> dict:
    """Update editable venue details without changing pipeline state."""
    v = _need(venue_id, "venue")
    patch = {k: val for k, val in (("name", name), ("contact", contact_id),
                                   ("city", city), ("capacity", capacity))
             if val is not None}
    if not patch:
        return v
    if patch.get("contact"):
        _need(patch["contact"], "contact")
    if patch.get("capacity") is not None and patch["capacity"] < 0:
        raise Blocked("capacity cannot be negative")
    if patch.get("name") and any(o["id"] != venue_id and o.get("name") == patch["name"]
                                 for o in RT.store.find("venue")):
        raise Blocked("Another venue already uses that name.")
    return RT.store.update(venue_id, **patch)


@tool(2)
def request_quote(venue_id: str, on_date: str) -> dict:
    """Ask a venue for price and availability (YYYY-MM-DD)."""
    v = _need(venue_id, "venue")
    out = dispatch(v["contact"], "Ground quote request",
                   f"Is your ground free on {on_date} for an Under-16 {_sport()} tournament? Please quote.")
    return RT.store.update(venue_id, stage="contacted", quote_request_id=out["id"],
                           quote_request_date=on_date)


@tool(1)
def record_venue_quote(venue_id: str, amount: float, evidence_id: str) -> dict:
    """Record a quote, citing the reply to this venue's quote request."""
    _need(venue_id, "venue")
    v = RT.store.get(venue_id)
    if not v.get("quote_request_id"):
        raise Blocked("No quote request on file for this venue; send request_quote first.")
    return RT.store.update(venue_id, stage="quoted", quote=amount,
                           evidence=_evidence(evidence_id, v.get("contact"),
                                              request=v["quote_request_id"]))


@tool(0)
def compare_quotes() -> list:
    """Quoted venues, cheapest first."""
    return sorted((v for v in RT.store.find("venue") if "quote" in v), key=lambda v: v["quote"])


def _can_book(venue_id, on_date, amount, tournament=""):
    if _need(venue_id, "venue").get("quote") != amount:
        raise Blocked("Amount does not match the recorded quote.")
    if amount > _money()["remaining"]:
        raise Blocked("Not enough budget left.")


@tool(3, check=_can_book)
def confirm_booking(venue_id: str, on_date: str, amount: float, tournament: str = "") -> dict:
    """Request a booking. Needs approval of this exact venue, date and price."""
    v = _need(venue_id, "venue")
    if v.get("quote") != amount:
        raise Blocked("Amount does not match the recorded quote.")
    if RT.store.find("booking", venue=venue_id, date=on_date, status="requested"):
        raise Blocked("Already requested.")
    if amount > _money()["remaining"]:
        raise Blocked("Not enough budget left for this booking.")
    out = dispatch(v["contact"], "Booking request",
                   f"Please confirm our booking on {on_date} at INR {amount}.")
    bid = f"booking-{uuid.uuid4().hex[:8]}"
    with RT.store.tx():
        # Booking and its financial commitment commit atomically: a crash
        # between the two writes leaves neither behind, so a retry is clean.
        booking = RT.store.add("booking", id=bid, venue=venue_id, date=on_date, amount=amount,
                               tournament=_tname(tournament), tournament_id=_tid(tournament),
                               request_interaction=out["id"], status="requested")
        _commit(amount, f"venue {v['name']} {on_date}", source_type="booking", source_id=bid)
        return booking


@tool(4)
def mark_booking_confirmed(booking_id: str, evidence_id: str) -> dict:
    """A human marks a booking confirmed, citing the venue's reply to the exact
    booking request (venue, date and price)."""
    b = _need(booking_id, "booking")
    if not b.get("request_interaction"):
        raise Blocked("This booking has no recorded request to verify against.")
    v = _need(b.get("venue") or "", "venue")
    return RT.store.update(booking_id, status="confirmed",
                           confirmed_at=now(), confirmed_by="human",
                           evidence=_evidence(evidence_id, v.get("contact"),
                                              request=b["request_interaction"]))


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
    return old[0] if old else RT.store.add("sponsor", name=name, contact=contact_id,
                                           fit=fit_reason, stage="identified",
                                           task=TASK.get())


@tool(2)
def submit_application(sponsor_id: str, proposal_text: str) -> dict:
    """Send a sponsorship proposal or grant application."""
    s = _need(sponsor_id, "sponsor")
    out = dispatch(s["contact"], "Sponsorship proposal", proposal_text)
    return RT.store.update(sponsor_id, stage="proposal_sent", proposal_request_id=out["id"])


@tool(1)
def record_interest(sponsor_id: str, evidence_id: str) -> dict:
    """Record interest, citing the sponsor's reply to the proposal. This is not secured funding."""
    _need(sponsor_id, "sponsor")
    s = RT.store.get(sponsor_id)
    if not s.get("proposal_request_id"):
        raise Blocked("No proposal request on file for this sponsor; submit_application first.")
    return RT.store.update(sponsor_id, stage=STAGES[2],
                           evidence=_evidence(evidence_id, s.get("contact"),
                                              request=s["proposal_request_id"]))


@tool(4)
def record_pledge(sponsor_id: str, amount: float, money_received: bool) -> dict:
    """Human confirms a signed agreement or money received."""
    _need(sponsor_id, "sponsor")
    return RT.store.update(sponsor_id, amount=amount, stage="money_received" if money_received else "agreement_signed")


@tool(1)
def update_sponsor(sponsor_id: str, name: str = None, contact_id: str = None,
                   fit_reason: str = None) -> dict:
    """Edit a sponsor prospect's details. Stage progression stays with the
    pipeline tools (submit_application, record_interest, record_pledge)."""
    s = _need(sponsor_id, "sponsor")
    patch = {k: v for k, v in (("name", name), ("contact", contact_id),
                               ("fit", fit_reason)) if v is not None}
    if not patch:
        return s
    if patch.get("name") and any(o["id"] != sponsor_id and o.get("name") == patch["name"]
                                 for o in RT.store.find("sponsor")):
        raise Blocked("Another sponsor already uses that name.")
    if patch.get("contact") and not RT.store.get(patch["contact"]):
        raise Blocked("unknown contact id")
    return RT.store.update(sponsor_id, **patch)


# Tournament
@tool(1)
def create_teams(tournament: str, team_names: list[str]) -> list:
    """Register teams (4 to 16) for a tournament."""
    if not 4 <= len(set(team_names)) <= 16 or len(set(team_names)) != len(team_names):
        raise Blocked("Need 4 to 16 distinct team names.")
    rec = _ensure_tournament(tournament)
    tname = rec.get("name") or rec.get("canonical_name") or rec["id"]
    if RT.store.find("team", tournament=tname):
        raise Blocked("Teams already exist for this tournament.")
    return [RT.store.add("team", tournament=tname, tournament_id=rec["id"], name=n)
            for n in team_names]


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


# Sport-specific match official requirements. Roles are validated per match;
# a headcount of warm bodies is not enough.
STAFFING = {
    "football": {"roles": {"referee": 1, "assistant_referee": 2},
                 "qualified_roles": ["referee", "assistant_referee"]},
    "cricket": {"roles": {"umpire": 2, "scorer": 1}, "qualified_roles": []},
}


@tool(1)
def update_team(team_id: str, name: str = None, organisation: str = None,
                contact: str = None, status: str = None) -> dict:
    """Edit an existing team's editable fields. Tournament membership and
    generated fixtures are not changed here — reassigning a team to another
    tournament means recreating it before fixtures exist."""
    team = _need(team_id, "team")
    patch = {k: v for k, v in (("name", name), ("organisation", organisation),
                               ("contact", contact), ("status", status))
             if v is not None}
    if not patch:
        return team
    if patch.get("name"):
        others = [t for t in RT.store.find("team", tournament=team.get("tournament"))
                  if t["id"] != team_id]
        if any(t.get("name") == patch["name"] for t in others):
            raise Blocked("Another team in this tournament already uses that name.")
    return RT.store.update(team_id, **patch)


@tool(1)
def generate_fixtures(tournament: str, start_date: str, matches_per_day: int) -> list:
    """Create the match schedule (one ground, up to 2 games per team per day)."""
    tname, tid = _tname(tournament), _tid(tournament)
    teams = [t["name"] for t in RT.store.find("team", tournament=tname)]
    if not teams or matches_per_day < 1:
        raise Blocked("Create teams first and use at least 1 match per day.")
    if RT.store.find("match", tournament=tname):
        raise Blocked("Fixtures already exist.")
    cfg = STAFFING.get(_sport(), STAFFING["football"])
    created = [RT.store.add("match", tournament=tname, tournament_id=tid, status="scheduled",
                            officials_needed=sum(cfg["roles"].values()),
                            required_roles=dict(cfg["roles"]),
                            qualified_roles=list(cfg["qualified_roles"]), **m)
               for m in schedule(teams, start_date, matches_per_day)]
    rec = _exact_tournament(tname) or _canonical_tournament(tournament)
    if rec:
        dates = sorted(m["date"] for m in created)
        RT.store.update(rec["id"], start_date=dates[0], end_date=dates[-1],
                        status="scheduled")
    return created


MATCH_STATUSES = ("scheduled", "in_progress", "postponed", "completed", "cancelled")


@tool(1)
def update_match(match_id: str, new_date: str = None, slot: int = None,
                 status: str = None, reason: str = "") -> dict:
    """Reschedule, postpone or cancel a fixture. A completed or human-verified
    result is immutable; everything else can move, and the change is recorded
    on the match. Cancelled matches drop out of coverage calculations
    (venue, medical, staffing, weather), so cancelling is also how an
    operator removes a fixture that will not be played."""
    m = _need(match_id, "match")
    if m.get("status") == "completed" or m.get("result_verified_by"):
        raise Blocked("Completed matches cannot be rescheduled or cancelled; "
                      "record a correction instead.")
    if status is not None and status not in MATCH_STATUSES:
        raise Blocked(f"status must be one of {MATCH_STATUSES}")
    if status == "completed":
        raise Blocked("Use record_score + verify_match_result to complete a match.")
    if new_date is not None:
        date.fromisoformat(new_date)
    if slot is not None and (not isinstance(slot, int) or slot < 0):
        raise Blocked("slot must be a non-negative integer.")
    patch = {}
    if new_date is not None and new_date != m.get("date"):
        patch["previous_date"] = m.get("date")
        patch["date"] = new_date
        patch["rescheduled_at"] = now()
    if slot is not None and slot != m.get("slot"):
        patch["slot"] = slot
        patch["rescheduled_at"] = now()
    if status is not None and status != m.get("status"):
        patch["status"] = status
        patch["status_changed_at"] = now()
    if reason:
        patch["schedule_note"] = reason
    if not patch:
        return m
    updated = RT.store.update(match_id, **patch)
    # Keep the tournament window honest: recompute from matches that still count.
    tname = m.get("tournament") or ""
    if _canonical_tournament(tname):
        dates = sorted(x["date"] for x in _live_matches(tname) if x.get("date"))
        if dates:
            rec = _canonical_tournament(tname)
            RT.store.update(rec["id"], start_date=dates[0], end_date=dates[-1])
    return updated


def _live_matches(tournament):
    """Matches that still need coverage: postponed matches keep their (new)
    date, cancelled ones drop out of every coverage calculation."""
    return [m for m in RT.store.find("match", tournament=_tname(tournament))
            if m.get("status") != "cancelled"]


def _score(m):
    """Generic score pair; legacy runs_a/runs_b records still read."""
    return (m.get("score_a", m.get("runs_a")), m.get("score_b", m.get("runs_b")))


def _evidence_text(rec):
    """All human-readable text fields of a stored evidence record."""
    parts = []
    for k in ("subject", "body", "text", "note", "notes", "description", "document",
              "title", "name", "details", "coverage", "items"):
        v = rec.get(k)
        if isinstance(v, str):
            parts.append(v)
        elif isinstance(v, list):
            parts += [str(x) for x in v]
    return " ".join(parts)


def _result_evidence_ok(m, evidence_id, score_a, score_b):
    """The evidence behind an official result must be a real stored record with
    readable content that identifies THIS exact match: both team names AND the
    exact score must appear in it. The stored record's id is the traceable
    source reference carried onto the match and the human verification record.
    Evidence that only carries the match id, only the team names, or only a
    bare score like '2-1' is rejected — any of those could belong to a
    different fixture."""
    rec = RT.store.get(evidence_id)
    if not rec:
        raise Blocked(f"Unknown evidence record {evidence_id}.")
    text = _evidence_text(rec)
    if not text.strip():
        raise Blocked("The evidence record has no readable content; attach the actual "
                      "scorecard, report or message behind the result.")
    low = text.lower()
    teams = [t.lower() for t in (m.get("team_a"), m.get("team_b")) if t]
    team_hit = len(teams) == 2 and all(
        re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", low) for t in teams)
    score_hit = re.search(
        rf"(?<!\d){score_a}\s*[-:/]\s*{score_b}(?!\d)", text) is not None
    if not (team_hit and score_hit):
        raise Blocked("The evidence must identify this exact match: it has to name "
                      "both teams and the exact score.")


@tool(1)
def record_score(match_id: str, score_a: int = None, score_b: int = None,
                 runs_a: int = None, runs_b: int = None,
                 simulated: bool = False, source: str = "", evidence_id: str = "") -> dict:
    """Record a result. score_a/score_b are sport-neutral; runs_a/runs_b accepted for legacy callers.

    An official result is only accepted on or after the scheduled match date and
    MUST cite evidence_id — a stored record (scorecard, report, message) that
    identifies the match, both teams, the score and the result source. Official
    scores stay pending until a human runs verify_match_result; until then they
    feed standings but never count as completed matches. Pass simulated=True for
    sample/test scores: they are stored and usable for standings/brackets but
    labelled simulated and never count as officially completed matches. Once a
    human has verified a result it is immutable: record_score refuses to
    overwrite a verified or completed score."""
    m = _need(match_id, "match")
    if m.get("status") == "cancelled":
        raise Blocked(f"{match_id} is cancelled; cancelled matches cannot be scored.")
    a, b = score_a if score_a is not None else runs_a, score_b if score_b is not None else runs_b
    if a is None or b is None:
        raise Blocked("Provide both scores (score_a, score_b).")
    # A human-verified result is immutable: overwriting it would leave a
    # modified score marked as officially completed. Correct a verified
    # result outside the agent flow and record the correction explicitly.
    if m.get("result_verified_by") or m.get("status") == "completed" or m.get("completed_at"):
        raise Blocked(f"{match_id} already has a human-verified result "
                      f"({m.get('score_a')}-{m.get('score_b')}); verified results cannot be "
                      "overwritten. Unverified scores can still be re-recorded freely.")
    if simulated:
        return RT.store.update(match_id, score_a=a, score_b=b, result_source="simulated",
                               score_source=source or "simulated",
                               result_pending_verification=False)
    if date.fromisoformat(m["date"]) > date.today():
        raise Blocked(f"{match_id} is scheduled for {m['date']}; an official result cannot be "
                      "recorded before the match date. Pass simulated=True for sample data.")
    if not evidence_id:
        raise Blocked("Official results require evidence_id: a stored record identifying the "
                      "match, both teams, the score and the result source. Pass simulated=True "
                      "for sample data.")
    _result_evidence_ok(m, evidence_id, a, b)
    return RT.store.update(match_id, score_a=a, score_b=b, result_source="official",
                           score_source=source or "agent", score_evidence=evidence_id,
                           result_pending_verification=True)


@tool(4)
def verify_match_result(match_id: str) -> dict:
    """A human verifies an official result against its stored evidence. This is the
    only path to status='completed'; unverified and simulated scores never count
    as official outcomes."""
    m = _need(match_id, "match")
    if m.get("result_source") == "simulated":
        raise Blocked("Simulated results cannot be verified as official outcomes.")
    if m.get("result_verified_by"):
        raise Blocked("This result was already verified.")
    if m.get("score_a") is None or m.get("score_b") is None:
        raise Blocked("No score has been recorded for this match.")
    if m.get("result_source") != "official":
        raise Blocked("Only results recorded with result_source='official' can be verified.")
    evidence_id = m.get("score_evidence") or ""
    _result_evidence_ok(m, evidence_id, m["score_a"], m["score_b"])
    stamp = now()
    RT.store.add("result_verification", match=match_id, evidence=evidence_id,
                 team_a=m.get("team_a"), team_b=m.get("team_b"),
                 score_a=m["score_a"], score_b=m["score_b"],
                 source=m.get("score_source") or "", reviewer="human", verified_at=stamp)
    return RT.store.update(match_id, status="completed", completed_at=stamp,
                           result_verified_by="human", result_verified_at=stamp,
                           result_pending_verification=False)


# Points systems per sport. Football: 3/1/0. Cricket league: 4/2/0.
SCORING = {
    "football": {"win": 3, "tie": 1, "loss": 0},
    "cricket": {"win": 4, "tie": 2, "loss": 0},
}


@tool(0)
def calculate_standings(tournament: str) -> list:
    """Sport-specific points, then score difference, then score scored; group matches only."""
    rules = SCORING.get(_sport(), SCORING["football"])
    table = {}
    for m in RT.store.find("match", tournament=_tname(tournament)):
        if _score(m)[0] is None or not m["stage"].startswith("Group"):
            continue
        for me, mine, theirs in ((m["team_a"], *_score(m)), (m["team_b"], _score(m)[1], _score(m)[0])):
            row = table.setdefault(me, {"team": me, "group": m["stage"], "points": 0,
                                        "score_diff": 0, "runs_for": 0, "run_diff": 0})
            row["points"] += rules["win"] if mine > theirs else rules["tie"] if mine == theirs else rules["loss"]
            row["score_diff"] += mine - theirs
            row["runs_for"] += mine
            row["run_diff"] = row["score_diff"]      # legacy alias
    return sorted(table.values(), key=lambda r: (r["group"], -r["points"], -r["score_diff"], -r["runs_for"]))


@tool(1)
def generate_bracket(tournament: str) -> list:
    """Fill semi-finals and the final from standings and recorded scores."""
    matches = RT.store.find("match", tournament=_tname(tournament))
    groups = [m for m in _live_matches(tournament) if m["stage"].startswith("Group")]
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
def request_availability(contact_id: str, on_date: str, role: str, tournament: str = "") -> dict:
    """Ask a coach, umpire or volunteer whether they are free for a role on a date.
    Always pass the tournament: the reply can then only be bound to shifts for
    that exact date, role, person and tournament."""
    what = f"as {role} on {on_date}"
    if tournament:
        what += f" for tournament '{tournament}'"
    return dispatch(contact_id, "Availability request", f"Are you available {what}?")


_AVAILABILITY_NEGATIVE = ("not available", "unavailable", "can't", "cannot",
                          "won't", "no ", "decline")
_AVAILABILITY_POSITIVE = ("available", "yes", "sure", "confirmed", "i can")


def _reply_confirms_availability(item):
    """True only when the inbound reply text actually confirms availability —
    a reply that merely exists (or declines) does not count."""
    text = ((item or {}).get("text") or (item or {}).get("body") or "").lower()
    if not text:
        return False
    positive = any(w in text for w in _AVAILABILITY_POSITIVE)
    negative = any(w in text for w in _AVAILABILITY_NEGATIVE)
    return positive and not negative


def _availability_request_ok(out, contact_id, on_date, role, tournament):
    """The outbound request a reply answers must ask about THIS date, role,
    person and tournament — one reply cannot cover a different shift."""
    if not out or out.get("direction") != "out" or out.get("contact") != contact_id:
        raise Blocked("The reply does not answer an availability request to this contact.")
    if "Availability" not in (out.get("subject") or ""):
        raise Blocked("The reply does not answer an availability request.")
    body = out.get("body") or ""
    if on_date not in body:
        raise Blocked(f"The availability request was not for {on_date}; ask again for this date.")
    if not re.search(r"(?<!\w)" + re.escape(role) + r"(?!\w)", body):
        raise Blocked(f"The availability request was not for role {role!r}; ask again for this role.")
    named = re.findall(r"tournament '([^']+)'", body) or re.findall(r"tournament ([\w-]+)", body)
    if named:
        if not tournament or tournament not in named:
            raise Blocked("The availability request names a different tournament.")
    elif tournament:
        raise Blocked("The availability request does not name the tournament; "
                      "send request_availability with tournament set.")


@tool(1)
def assign_shift(contact_id: str, on_date: str, role: str, evidence_id: str,
                 tournament: str = "", match_id: str = "") -> dict:
    """Assign someone who replied that they are available. The reply must answer
    the availability request for this exact date, role, person and tournament —
    a single-date reply cannot cover other dates or roles. When match_id is
    given, the match must belong to that tournament, be played on on_date, and
    actually require this role."""
    if match_id:
        m = _need(match_id, "match")
        if tournament and m.get("tournament") != tournament:
            raise Blocked(f"{match_id} belongs to tournament {m.get('tournament')!r}, "
                          f"not {tournament!r}.")
        if m.get("date") != on_date:
            raise Blocked(f"{match_id} is played on {m.get('date')}, not {on_date}; "
                          "the availability reply does not cover that date.")
        roles = m.get("required_roles") or STAFFING.get(_sport(), STAFFING["football"])["roles"]
        if not roles.get(role):
            raise Blocked(f"{match_id} does not require a {role}; required roles are "
                          f"{sorted(roles)}.")
        tournament = tournament or m.get("tournament", "")
    _evidence(evidence_id, contact_id)
    reply = RT.store.get(evidence_id)
    if not _reply_confirms_availability(reply):
        raise Blocked("The reply does not confirm availability; a decline or "
                      "unclear answer cannot be used as evidence.")
    out = RT.store.get(reply.get("reply_to_interaction_id") or "")
    _availability_request_ok(out, contact_id, on_date, role, tournament)
    # One official cannot be in two places at once: reject the assignment when
    # this contact already holds an active assignment covering a match at the
    # same date and slot (or, for a date-wide assignment, any match that day).
    tname = _tname(tournament)
    matches = RT.store.find("match", tournament=tname)
    by_id = {m["id"]: m for m in matches}

    def covered(a):
        if a.get("match"):
            return [by_id[a["match"]]] if a["match"] in by_id else []
        return [m for m in matches
                if m.get("date") == a.get("date")
                and (not a.get("tournament") or a.get("tournament") == tname)]

    target = by_id.get(match_id) if match_id else None
    for other in RT.store.find("assignment"):
        if other.get("status") != "assigned" or other.get("contact") != contact_id:
            continue
        for om in covered(other):
            if om.get("date") != on_date:
                continue
            if target is not None:
                if om["id"] != target["id"] and om.get("slot") == target.get("slot"):
                    raise Blocked(f"{contact_id} is already assigned to {om['id']} "
                                  f"at the same date and slot; one official cannot cover "
                                  "two simultaneous matches.")
            elif match_id == "":
                # date-wide assignment: conflicts with any other cover that day
                if om.get("slot") is not None:
                    raise Blocked(f"{contact_id} is already assigned to {om['id']} "
                                  "on this date; one official cannot cover two matches.")
    return RT.store.add("assignment", contact=contact_id, date=on_date, role=role,
                        tournament=_tname(tournament), tournament_id=_tid(tournament),
                        match=match_id, status="assigned", evidence=evidence_id)


@tool(0)
def staffing_matrix(tournament: str) -> dict:
    """Deterministic per-match staffing matrix for this tournament. Call it
    before submitting done and keep assigning until missing is empty."""
    tname = _tname(tournament)
    matches = sorted(RT.store.find("match", tournament=tname),
                     key=lambda m: (m.get("date", ""), m.get("slot", 0), m["id"]))
    match_ids = {m["id"] for m in matches}
    active = [a for a in RT.store.find("assignment") if a["status"] == "assigned"
              and (a.get("tournament") == tname or a.get("match") in match_ids)]
    gaps = _staffing_gaps(tname, matches, match_ids)
    rows = []
    for m in matches:
        covering = [a for a in active
                    if (a.get("match") == m["id"]
                        or (not a.get("match") and a.get("tournament") == tname
                            and a.get("date") == m.get("date")))]
        assigned = {}
        for a in covering:
            assigned.setdefault(a.get("role", ""), []).append(a.get("contact", ""))
        missing = [g for g in gaps if g.startswith(m["id"] + " ")]
        rows.append({"match_id": m["id"], "date": m.get("date"), "slot": m.get("slot"),
                     "stage": m.get("stage"), "team_a": m.get("team_a"),
                     "team_b": m.get("team_b"), "required_roles": m.get("required_roles") or {},
                     "assigned": {r: sorted(set(v)) for r, v in assigned.items()},
                     "missing": missing})
    return {"tournament": tname, "tournament_id": _tid(tournament), "matches": rows,
            "uncovered": sum(1 for r in rows if r["missing"]),
            "gaps": gaps}


@tool(1)
def cancel_assignment(assignment_id: str, reason: str) -> dict:
    """Record a cancellation so a replacement can be found."""
    _need(assignment_id, "assignment")
    return RT.store.update(assignment_id, status="cancelled", reason=reason)


# -- deterministic workforce pipeline -----------------------------------------
# The model plans exceptions; these tools do the per-date/per-role arithmetic.

def _staffing_plan(tournament):
    """Per (date, role): simultaneous demand, sound coverage and deficit."""
    tname = _tname(tournament)
    matches = sorted(RT.store.find("match", tournament=tname),
                     key=lambda m: (m.get("date", ""), m.get("slot", 0), m["id"]))
    match_ids = {m["id"] for m in matches}
    cfg = STAFFING.get(_sport(), STAFFING["football"])["roles"]
    by_slot = {}
    for m in matches:
        for role, need in (m.get("required_roles") or cfg).items():
            by_slot.setdefault((m.get("date"), role), {}) \
                   .setdefault(m.get("slot", 0), 0)
            by_slot[(m.get("date"), role)][m.get("slot", 0)] += need
    demand = {k: max(v.values()) for k, v in by_slot.items()}
    active = [a for a in RT.store.find("assignment") if a["status"] == "assigned"
              and (a.get("tournament") == tname or a.get("match") in match_ids)]
    supply = {}
    for a in active:
        m = RT.store.get(a.get("match") or "") or {}
        qualified = a.get("role") in (m.get("qualified_roles") or [])
        if qualified:
            c = RT.store.get(a.get("contact") or "")
            if not c or a.get("role") not in (c.get("qualified_roles") or []) \
                    or c.get("qualification_verified_by") != "human" \
                    or not any(x.get("verified")
                               and (not x.get("expires_at")
                                    or x["expires_at"] >= (a.get("date") or ""))
                               for x in RT.store.find("staff_credential",
                                                     contact=a.get("contact"),
                                                     role=a.get("role"))):
                continue
        ev = RT.store.get(a.get("evidence") or "")
        if not ev or ev.get("direction") != "in" \
                or not _reply_confirms_availability(ev):
            continue
        out = RT.store.get(ev.get("reply_to_interaction_id") or "")
        try:
            _availability_request_ok(out, a.get("contact"), a.get("date"),
                                     a.get("role"), tname)
        except Blocked:
            continue
        supply.setdefault((a.get("date"), a.get("role")), set()).add(a.get("contact"))
    rows = []
    for (d, role), need in sorted(demand.items()):
        have = supply.get((d, role), set())
        deficit = max(0, need - len(have))
        rows.append({"date": d, "role": role, "needed": need,
                     "covered_by": sorted(have), "deficit": deficit})
    return tname, matches, match_ids, rows


def _staffing_candidates(tname, rows):
    """Eligible adult contacts per deficit row, preferring verified qualifiers."""
    pool = [c for c in RT.store.find("contact")
            if c.get("category") in ("coach", "umpire", "volunteer")
            and not c.get("opted_out")]
    out = {}
    for r in rows:
        if not r["deficit"]:
            continue
        cands = []
        for c in pool:
            if c["id"] in r["covered_by"]:
                continue
            creds = RT.store.find("staff_credential", contact=c["id"], role=r["role"])
            qualified = bool(c.get("qualified_roles") and r["role"] in c["qualified_roles"]
                             and c.get("qualification_verified_by") == "human"
                             and any(x.get("verified") for x in creds))
            cands.append({"contact_id": c["id"], "name": c.get("name"),
                          "qualified": qualified})
        cands.sort(key=lambda x: (not x["qualified"], x["contact_id"]))
        out[(r["date"], r["role"])] = cands
    return out


@tool(0)
def build_staffing_matrix(tournament: str) -> dict:
    """Deterministic staffing plan for a tournament: per-date/role demand,
    verified coverage, exact deficits and candidate contacts. Run this before
    requesting availability — the LLM handles exceptions, not the arithmetic."""
    tname, matches, match_ids, rows = _staffing_plan(tournament)
    cands = _staffing_candidates(tname, rows)
    for r in rows:
        r["candidates"] = cands.get((r["date"], r["role"]), [])[: r["deficit"] * 2]
    return {"tournament": tname, "tournament_id": _tid(tournament),
            "matches": len(matches), "needs": rows,
            "total_deficit": sum(r["deficit"] for r in rows),
            "gaps": _staffing_gaps(tname, matches, match_ids)}


def _availability_already_requested(contact_id, on_date, role, tname):
    for o in RT.store.find("interaction", direction="out"):
        if "Availability" not in (o.get("subject") or ""):
            continue
        if o.get("contact") != contact_id:
            continue
        body = o.get("body") or ""
        if on_date in body and re.search(r"(?<!\w)" + re.escape(role) + r"(?!\w)", body) \
                and tname.lower() in body.lower():
            return o["id"]
    return None


@tool(2)
def prepare_staffing_requests(tournament: str, contact_ids: list,
                              batch: int = 0) -> dict:
    """Send availability requests for every staffing deficit in one approved
    batch. contact_ids are the candidate adult contacts (from
    build_staffing_matrix). Replies bind to this exact date/role/tournament.
    `batch` separates approval campaigns when deficits exceed the message cap;
    re-run after approval — already-sent requests are skipped."""
    tname, _matches, _ids, rows = _staffing_plan(tournament)
    wanted = {c for c in (contact_ids or [])}
    if not wanted:
        raise Blocked("pass the candidate contact_ids from build_staffing_matrix")
    sent, skipped, failed = [], [], []
    for r in rows:
        if not r["deficit"]:
            continue
        cands = _staffing_candidates(tname, [r]).get((r["date"], r["role"]), [])
        need = r["deficit"]
        chosen = []
        for c in cands:
            if need <= 0:
                break
            cid = c["contact_id"]
            if cid not in wanted:
                continue
            if _availability_already_requested(cid, r["date"], r["role"], tname):
                skipped.append({"contact_id": cid, "date": r["date"],
                                "role": r["role"], "reason": "already requested"})
                continue
            try:
                dispatch(cid, "Availability request",
                         f"Are you available as {r['role']} on {r['date']} "
                         f"for tournament '{tname}'?")
                sent.append({"contact_id": cid, "date": r["date"],
                             "role": r["role"]})
                need -= 1
            except Blocked as exc:
                failed.append({"contact_id": cid, "date": r["date"],
                               "role": r["role"], "error": str(exc)[:200]})
                break                       # campaign cap/approval: stop this row
    return {"tournament": tname, "sent": sent, "skipped": skipped,
            "failed": failed,
            "remaining_deficit": sum(r["deficit"] for r in rows)
            - len(sent)}


@tool(1)
def process_availability_responses(tournament: str) -> dict:
    """Classify inbound replies to availability requests for this tournament
    into availability_response records (deduplicated by evidence)."""
    tname = _tname(tournament)
    done, pending = [], []
    for o in RT.store.find("interaction", direction="out"):
        if "Availability" not in (o.get("subject") or ""):
            continue
        body = o.get("body") or ""
        if tname.lower() not in body.lower():
            continue
        dm = re.search(r"as (\w[\w -]*?) on (\d{4}-\d{2}-\d{2})", body)
        if not dm:
            continue
        role, on_date = dm.group(1).strip(), dm.group(2)
        for ev in RT.store.find("interaction", direction="in",
                                reply_to_interaction_id=o["id"]):
            existing = RT.store.find("availability_response", evidence=ev["id"])
            if existing:
                continue
            available = _reply_confirms_availability(ev)
            rec = RT.store.add("availability_response", contact=o.get("contact"),
                               date=on_date, role=role, tournament=tname,
                               available=available, evidence=ev["id"],
                               task=TASK.get())
            (done if available else pending).append(rec["id"])
    return {"tournament": tname, "available": done, "unavailable_or_unclear": pending}


@tool(1)
def assign_available_staff(tournament: str) -> dict:
    """Deterministically assign verified-available staff to every remaining
    staffing deficit. Uses only availability_response records backed by an
    exact outbound request; qualified roles need human-verified credentials.
    Returns what was assigned and what is still missing."""
    tname, matches, match_ids, rows = _staffing_plan(tournament)
    assigned, still = [], []
    active = [a for a in RT.store.find("assignment") if a["status"] == "assigned"
              and (a.get("tournament") == tname or a.get("match") in match_ids)]
    busy = {}
    for a in active:
        busy.setdefault(a.get("contact"), set()).add(a.get("date"))
    for r in rows:
        if not r["deficit"]:
            continue
        need = r["deficit"]
        m_same = [m for m in matches if m.get("date") == r["date"]]
        qualified_needed = any(r["role"] in (m.get("qualified_roles") or [])
                               for m in m_same)
        for resp in RT.store.find("availability_response", tournament=tname,
                                  date=r["date"], role=r["role"], available=True):
            if need <= 0:
                break
            cid = resp.get("contact")
            if not cid or r["date"] in busy.get(cid, set()):
                continue
            if any(a.get("contact") == cid and a.get("date") == r["date"]
                   and a.get("role") == r["role"] and a["status"] == "assigned"
                   for a in active):
                continue
            if qualified_needed:
                c = RT.store.get(cid) or {}
                if r["role"] not in (c.get("qualified_roles") or []) \
                        or c.get("qualification_verified_by") != "human" \
                        or not any(x.get("verified")
                                   and (not x.get("expires_at")
                                        or x["expires_at"] >= (r["date"] or ""))
                                   for x in RT.store.find("staff_credential",
                                                         contact=cid, role=r["role"])):
                    continue
            ev = RT.store.get(resp.get("evidence") or "")
            if not ev or ev.get("direction") != "in" \
                    or not _reply_confirms_availability(ev):
                continue
            rec = RT.store.add("assignment", contact=cid, date=r["date"],
                               role=r["role"], tournament=tname,
                               tournament_id=_tid(tournament), match="",
                               status="assigned", evidence=ev["id"],
                               task=TASK.get())
            assigned.append(rec["id"])
            busy.setdefault(cid, set()).add(r["date"])
            need -= 1
        if need > 0:
            still.append({"date": r["date"], "role": r["role"], "missing": need})
    return {"tournament": tname, "assigned": assigned, "still_missing": still}


# Safeguarding
@tool(1)
def register_participant(synthetic_name: str, dob: str, team: str, guardian_contact_id: str,
                          tournament: str) -> dict:
    """Add a participant record for a tournament. Minimal data; synthetic names in demo mode.
    The team must belong to the tournament and the guardian must be an adult guardian contact."""
    date.fromisoformat(dob)
    teams = RT.store.find("team", tournament=_tname(tournament), name=team)
    if not teams:
        raise Blocked(f"Team {team!r} does not belong to tournament {tournament!r}.")
    guardian = _need(guardian_contact_id, "contact")
    if guardian.get("role") != "guardian":
        raise Blocked("guardian_contact_id must be an adult guardian contact (role 'guardian').")
    return RT.store.add("participant", name=synthetic_name, dob=dob, team=team,
                        tournament=_tname(tournament), tournament_id=_tid(tournament),
                        guardian=guardian_contact_id, consent="missing", approved=False)


def _first_match_date(tournament):
    dates = sorted(m["date"] for m in _live_matches(tournament))
    return dates[0] if dates else None


def _tournament_age_limit(ref):
    """Age ceiling configured on the tournament record: ``max_age`` /
    ``age_limit`` integer, or an ``age_group``/``category`` label like 'U16',
    'under-18'. Returns None when unconfigured (caller defaults to 16)."""
    rec = _canonical_tournament(ref) or {}
    for key in ("max_age", "age_limit"):
        try:
            if rec.get(key) is not None:
                return int(rec[key])
        except (TypeError, ValueError):
            pass
    label = str(rec.get("age_group") or rec.get("category") or "").strip().lower()
    m = re.match(r"^u-?(\d{1,2})$", label) or re.match(r"^under[- ]?(\d{1,2})$", label)
    return int(m.group(1)) if m else None


def _participant_age_check(p, on_date):
    for check in (p.get("age_checks") or []):
        if isinstance(check, dict) and check.get("on_date") == on_date:
            return check
    check = p.get("age_check") or {}
    return check if check.get("on_date") == on_date else {}


@tool(0)
def check_age(participant_id: str, on_date: str = "", under: int = 0) -> dict:
    """Age eligibility on one match date (default: the tournament's first).
    `under` defaults to the tournament's configured age category
    (max_age/age_limit/age_group), falling back to Under-16. Results are
    retained per date on the participant record."""
    p = _need(participant_id, "participant")
    tournament = p.get("tournament", "")
    on = on_date or _first_match_date(tournament)
    if not on:
        raise Blocked("No match date for this participant's tournament; create fixtures first.")
    under = under or _tournament_age_limit(tournament) or 16
    born, day = date.fromisoformat(p["dob"]), date.fromisoformat(on)
    age = day.year - born.year - ((day.month, day.day) < (born.month, born.day))
    result = {"on_date": on, "age": age, "under": under, "eligible": age < under,
              "checked_at": now()}
    checks = [c for c in (p.get("age_checks") or [])
              if isinstance(c, dict) and c.get("on_date") != on]
    checks.append(result)
    RT.store.update(participant_id, age_check=result, age_checks=checks)
    return {"participant": participant_id, **result}


@tool(4)
def verify_participant_age(participant_id: str, source_checked: str) -> dict:
    """A human verifies the source of the participant's date of birth.
    source_checked describes what was checked (e.g. 'birth certificate sighted')."""
    p = _need(participant_id, "participant")
    if not p.get("dob"):
        raise Blocked("Participant has no date of birth on file.")
    if not source_checked:
        raise Blocked("Record what was checked (e.g. document type and issuer).")
    return RT.store.update(participant_id, dob_source_checked=source_checked,
                           dob_verified_by="human", dob_verified_at=now())


@tool(2)
def send_guardian_form(guardian_contact_id: str, message: str) -> dict:
    """Send a registration and consent request to a guardian."""
    return dispatch(guardian_contact_id, "Registration and consent", message)


@tool(1)
def record_consent(participant_id: str, evidence_id: str) -> dict:
    """Record that this child's guardian replied to the consent form.
    A human still has to verify and approve."""
    p = _need(participant_id, "participant")
    reply = _evidence(evidence_id, p.get("guardian"), request_subject="Registration and consent")
    return RT.store.update(participant_id, consent="received", evidence=evidence_id)


@tool(4)
def verify_guardian_consent(participant_id: str, evidence_id: str) -> dict:
    """A human verifies the actual inbound reply from this child's registered
    guardian consenting to participation."""
    p = _need(participant_id, "participant")
    _evidence(evidence_id, p.get("guardian"), request_subject="Registration and consent")
    return RT.store.update(participant_id, consent="verified", consent_evidence=evidence_id,
                           consent_verified_by="human", consent_verified_at=now())


@tool(4)
def approve_participant(participant_id: str, tournament: str = "") -> dict:
    """A human approves a child for a tournament. Requires: verified date of birth,
    eligibility on the tournament's first match date, verified guardian consent,
    and the participant belonging to the specified tournament."""
    p = _need(participant_id, "participant")
    t = tournament or p.get("tournament", "")
    if not p.get("tournament") or p["tournament"] != t:
        raise Blocked("Participant does not belong to the specified tournament.")
    if not p.get("dob_verified_at"):
        raise Blocked("Date of birth has not been human-verified (verify_participant_age).")
    dates = sorted({m["date"] for m in RT.store.find("match", tournament=t)
                    if m.get("date")}) or ([_first_match_date(t)] if _first_match_date(t) else [])
    if not dates:
        raise Blocked("No match date for this tournament; create fixtures first.")
    for on in dates:
        check = _participant_age_check(p, on)
        if not check.get("eligible"):
            raise Blocked(f"No current eligibility check on {on}; run check_age for every match date.")
    if p.get("consent") != "verified" or not p.get("consent_verified_at"):
        raise Blocked("Guardian consent has not been human-verified (verify_guardian_consent).")
    return RT.store.update(participant_id, approved=True, approved_by="human", approved_at=now())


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
    balance = _money()
    programme_budget = (s.find("programme") or [{}])[0].get("budget")
    lines_total = sum(b["amount"] for b in s.find("budget"))
    return {**balance, "lines": lines, "committed_by_label": committed,
            "programme_budget": programme_budget, "lines_total": lines_total,
            "within_budget": programme_budget is None or lines_total <= programme_budget}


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


def _clean_order_lines(lines):
    """Normalise structured order lines: [{item, quantity, unit, sport}]."""
    out = []
    for ln in lines or []:
        if not isinstance(ln, dict) or not str(ln.get("item") or "").strip():
            raise Blocked("Each order line needs an item name.")
        try:
            qty = float(ln.get("quantity") or 0)
        except (TypeError, ValueError):
            raise Blocked("Order line quantities must be numbers.")
        if qty <= 0:
            raise Blocked("Order line quantities must be positive.")
        out.append({"item": str(ln["item"]).strip(), "quantity": qty,
                    "unit": str(ln.get("unit") or "").strip(),
                    "sport": str(ln.get("sport") or "").strip()})
    return out


@tool(3)
def place_order(supplier: str, items: str, amount: float, tournament: str = "",
                match_ids: list = None, expected_delivery: str = "",
                lines: list = None) -> dict:
    """Order goods or transport. Link the order to the tournament/matches it
    supports and the expected delivery date so readiness can verify coverage.
    `lines` optionally carries structured items [{item, quantity, unit,
    sport}] that receipt verification and equipment readiness match against
    declared requirements."""
    if expected_delivery:
        date.fromisoformat(expected_delivery)
    oid = f"order-{uuid.uuid4().hex[:8]}"
    with RT.store.tx():
        order = RT.store.add("order", id=oid, supplier=supplier, items=items, amount=amount,
                             tournament=_tname(tournament) if tournament else "",
                             tournament_id=_tid(tournament) if tournament else "",
                             match_ids=list(match_ids or []),
                             expected_delivery=expected_delivery,
                             lines=_clean_order_lines(lines),
                             status="ordered", task=TASK.get())
        _commit(amount, f"order {supplier}", source_type="order", source_id=oid)
        return order


@tool(1)
def record_equipment_requirement(tournament: str, item: str, quantity: float,
                                 unit: str = "", sport: str = "",
                                 match_id: str = "", mandatory: bool = True) -> dict:
    """Declare a structured equipment requirement for a match (match_id) or the
    whole tournament. Readiness only counts equipment as physically present
    when a linked order is delivered on time AND its receipt is human-verified
    with enough received quantity of this exact item."""
    if not str(item or "").strip():
        raise Blocked("An equipment requirement needs an item name.")
    try:
        qty = float(quantity)
    except (TypeError, ValueError):
        raise Blocked("Equipment requirement quantity must be a number.")
    if qty <= 0:
        raise Blocked("Equipment requirement quantity must be positive.")
    if match_id:
        _need(match_id, "match")
    return RT.store.add("equipment_requirement",
                        tournament=_tname(tournament), tournament_id=_tid(tournament),
                        match_id=match_id or "", item=str(item).strip(), quantity=qty,
                        unit=str(unit or "").strip(),
                        sport=str(sport or "").strip() or _sport(),
                        mandatory=bool(mandatory))


def _clean_received_lines(lines):
    """Normalise verified received quantities: [{item, quantity, unit, sport}]."""
    out = []
    for ln in lines or []:
        if not isinstance(ln, dict) or not str(ln.get("item") or "").strip():
            raise Blocked("Each received line needs an item name.")
        try:
            qty = float(ln.get("quantity") or 0)
        except (TypeError, ValueError):
            raise Blocked("Received quantities must be numbers.")
        if qty < 0:
            raise Blocked("Received quantities cannot be negative.")
        out.append({"item": str(ln["item"]).strip(), "quantity": qty,
                    "unit": str(ln.get("unit") or "").strip(),
                    "sport": str(ln.get("sport") or "").strip()})
    return out


@tool(1)
def update_order_status(order_id: str, status: str, note: str = "",
                         expected_delivery: str = "", received: str = "",
                         verify_receipt: bool = False,
                         received_lines: list = None) -> dict:
    """Track procurement status: ordered, confirmed, in_transit, delivered,
    partial, delayed or failed. `received` records what actually arrived
    (e.g. '8 of 10 kits'); `received_lines` records structured verified
    quantities [{item, quantity, unit, sport}] per order line. verify_receipt
    marks the delivery as human-checked against the order — readiness only
    counts delivered orders whose receipt was verified."""
    allowed = ("draft", "quoted", "ordered", "confirmed", "in_transit", "delivered",
               "partial", "delayed", "failed", "cancelled")
    if status not in allowed:
        raise Blocked(f"status must be one of {allowed}")
    if expected_delivery:
        date.fromisoformat(expected_delivery)
    o = _need(order_id, "order")
    patch = {"status": status, "delivery_note": note, "updated_at": now()}
    if expected_delivery:
        patch["expected_delivery"] = expected_delivery
    if received:
        patch["received"] = received
    if received_lines is not None:
        patch["received_lines"] = _clean_received_lines(received_lines)
    if status == "delivered":
        patch["delivered_at"] = now()
    if verify_receipt:
        if status not in ("delivered", "partial"):
            raise Blocked("Receipt verification needs a delivered or partial status.")
        patch["receipt_verified"] = True
        patch["receipt_verified_at"] = now()
    return RT.store.update(order_id, **patch)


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


def _check_key(tournament):
    return _tid(tournament) or re.sub(r"[^A-Za-z0-9_-]+", "-", _tname(tournament))


def _check(tournament, check):
    return RT.store.get(f"safety-{_check_key(tournament)}-{check}")


def _set_check(tournament, check, status, **extra):
    if status not in STATUSES:
        raise Blocked(f"status must be one of {STATUSES}")
    rid = f"safety-{_check_key(tournament)}-{check}"
    old = RT.store.get(rid)
    tname, tid = _tname(tournament), _tid(tournament)
    data = dict(tournament=tname, tournament_id=tid, check=check, status=status,
                details=old.get("details", "") if old else "",
                evidence=old.get("evidence", "") if old else "",
                verified_by=old.get("verified_by") if old else None,
                verified_at=old.get("verified_at") if old else None,
                expires_at=old.get("expires_at") if old else None)
    data.update(extra)
    if status != "verified":
        data["verified_by"], data["verified_at"] = None, None
    saved = RT.store.add("safety", id=rid, **data)
    if status == "pending_verification" and check in CHECKS:
        # Pending human verification is itself an approval gate: a live pending
        # approval must always exist for it. If a previously verified check
        # re-opens, or an earlier approval was already decided, those approvals
        # are superseded so a fresh human decision is required for the new
        # evidence — without this the check can sit pending forever.
        args = {"tournament": tname, "check": check}
        scope = f"exact:{_digest('verify_safety_check', args)}"
        found = RT.store.find("approval", scope=scope)
        live_pending = [a for a in found
                        if a["decision"] == "pending" and not a.get("superseded")]
        if not live_pending:
            for a in found:
                if a["decision"] in ("approved", "rejected") and not a.get("superseded"):
                    RT.store.update(a["id"], superseded=True)
            _request_approval("verify_safety_check", args, 4)
    return saved


def _event_date(tournament):
    dates = sorted(m["date"] for m in _live_matches(tournament))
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
    saved = _set_check(tournament, check, "verified", verified_by="human", verified_at=now(),
                       details=note or (_check(tournament, check) or {}).get("details", ""))
    if check == "risk_assessment":
        # Human verification of the risk-assessment check IS the approval of
        # the recorded assessment — stamp it so readiness can distinguish an
        # approved assessment from a merely recorded one.
        for rec in RT.store.find("risk_assessment", tournament=_tname(tournament)):
            if rec.get("review_status") != "approved":
                RT.store.update(rec["id"], review_status="approved",
                                approved_by="human", approved_at=now())
    return saved


@tool(0)
def create_safety_checklist(tournament: str) -> dict:
    """Status of every mandatory check plus derived safeguarding/staffing checks."""
    out = {c: (_check(tournament, c) or {}).get("status", "not_started") for c in CHECKS}
    out.update(_derived_checks(tournament))
    return out


def _participant_cleared(p, tournament):
    """Fully cleared for every match date: human-approved, verified consent,
    verified DOB and a current eligible age check on each fixture date."""
    if not (p.get("approved") and p.get("consent") == "verified" and p.get("consent_verified_at")
            and p.get("dob_verified_at")):
        return False
    dates = _match_dates(tournament) or ([_first_match_date(tournament)] if _first_match_date(tournament) else [])
    if not dates:
        return False
    for on in dates:
        check = _participant_age_check(p, on)
        if not check:
            return False
        try:
            born, day = date.fromisoformat(p["dob"]), date.fromisoformat(on)
        except (TypeError, ValueError, KeyError):
            return bool(check.get("eligible"))
        age = day.year - born.year - ((day.month, day.day) < (born.month, born.day))
        # configured category wins over the stored check's `under`/`eligible`,
        # which were computed under the limit in force at check time
        effective = _tournament_age_limit(tournament) or check.get("under") or 16
        if age >= effective:
            return False
    return True


def _staffing_gaps(tournament, matches, match_ids):
    """Per-match, per-role staffing gaps plus simultaneous-assignment conflicts."""
    active = [a for a in RT.store.find("assignment") if a["status"] == "assigned"
              and (a.get("tournament") == tournament or a.get("match") in match_ids)]
    by_id = {m["id"]: m for m in matches}

    def covers(a, m):
        if a.get("match"):
            return a["match"] == m["id"]
        return a.get("tournament") == tournament and a.get("date") == m["date"]

    def usable(a, m):
        ev = RT.store.get(a.get("evidence") or "")
        if not ev or ev.get("direction") != "in" \
                or not _reply_confirms_availability(ev):
            return False
        # The reply must answer the exact outbound availability request for
        # this contact, date, role and tournament — a bare inbound id or a
        # legacy/modified assignment is not sufficient evidence.
        out = RT.store.get(ev.get("reply_to_interaction_id") or "")
        try:
            _availability_request_ok(out, a.get("contact"), a.get("date"),
                                     a.get("role"), a.get("tournament") or tournament)
        except Blocked:
            return False
        if a.get("role") in (m.get("qualified_roles") or []):
            c = RT.store.get(a.get("contact") or "")
            if not c or a["role"] not in (c.get("qualified_roles") or []):
                return False
            if c.get("qualification_verified_by") != "human":
                return False
            creds = RT.store.find("staff_credential", contact=a.get("contact"), role=a["role"])
            if not any(x.get("verified")
                       and (not x.get("expires_at")
                            or x["expires_at"] >= (a.get("date") or m.get("date") or ""))
                       for x in creds):
                return False
        return True

    gaps = []
    for m in matches:
        covering = [a for a in active if covers(a, m) and usable(a, m)]
        for role, need in (m.get("required_roles") or STAFFING[_sport()]["roles"]).items():
            have = len({a["contact"] for a in covering if a.get("role") == role})
            if have < need:
                gaps.append(f"{m['id']} {m['date']}: missing {need - have} {role}")

    per_contact = {}
    for a in active:
        ms = ([by_id[a["match"]]] if a.get("match") in by_id else
              [m for m in matches if a.get("tournament") == tournament and m["date"] == a.get("date")])
        for m in ms:
            per_contact.setdefault(a["contact"], {}).setdefault(
                (m["date"], m.get("slot")), set()).add(m["id"])
    for contact, slots in per_contact.items():
        for (d, _slot), ids in sorted(slots.items()):
            if len(ids) > 1:
                a, b = sorted(ids)[:2]
                gaps.append(f"{a} and {b} {d}: {contact} is assigned to simultaneous matches")
    return gaps


def _derived_checks(tournament):
    """Checks computed from other agents' records; they cannot be hand-verified."""
    kids = RT.store.find("participant", tournament=_tname(tournament))
    safeguarding = ("not_applicable" if not kids else
                    "verified" if all(_participant_cleared(p, tournament) for p in kids) else "failed")
    matches = RT.store.find("match", tournament=_tname(tournament))
    match_ids = {m["id"] for m in matches}
    gaps = _staffing_gaps(tournament, matches, match_ids)
    active = [a for a in RT.store.find("assignment") if a["status"] == "assigned"
              and (a.get("tournament") == tournament or a.get("match") in match_ids)]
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
    record = RT.store.add("risk_assessment", tournament=_tname(tournament),
                          tournament_id=_tid(tournament), hazards=hazards,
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


def _medical_request(contact_id, on_date):
    return _must_request(contact_id, on_date, subject="Medical cover", what="medical quote request")


@tool(1)
def record_medical_quote(contact_id: str, on_date: str, amount: float, evidence_id: str,
                         details: str = "", tournament: str = "") -> dict:
    """Store a quotation for a tournament. A quote is not coverage. The evidence must be
    the provider's reply to the medical cover request for that date."""
    provider = _need(contact_id, "contact")
    req = _medical_request(contact_id, on_date)
    existing = [q for q in RT.store.find("medical_quote", provider_contact=contact_id,
                                       on_date=on_date, tournament=_tname(tournament))
                if q.get("status") == "received"]
    if existing:
        raise Blocked(f"A quote is already recorded for {on_date} "
                      f"({existing[0]['id']}); record coverage or request a different date.")
    return RT.store.add("medical_quote", provider=provider["name"], provider_contact=contact_id,
                        on_date=on_date, amount=amount, tournament=_tname(tournament),
                        tournament_id=_tid(tournament), details=details,
                        evidence=_evidence(evidence_id, contact_id, request=req), status="received")


@tool(1)
def record_medical_credentials(booking_id: str, document: str, evidence_id: str,
                               expires_at: str = "") -> dict:
    """Attach qualification/service documentation to a booking for human review.
    Evidence must come from the provider associated with the booking."""
    booking = _need(booking_id, "medical_booking")
    contact_id = booking.get("provider_contact")
    if not contact_id:
        raise Blocked("This booking has no resolvable provider contact.")
    return RT.store.add("medical_credential", booking=booking_id, document=document,
                        evidence=_evidence(evidence_id, contact_id),
                        expires_at=expires_at, verified=False)


@tool(4)
def record_medical_booking(contact_id: str, on_date: str, coverage: str, evidence_id: str,
                           reference: str = "", tournament: str = "") -> dict:
    """A human records confirmed first-aid coverage for a tournament. Requires the
    provider's reply to the exact medical cover request for that date, plus a prior quote."""
    provider = _need(contact_id, "contact")
    quote = RT.store.find("medical_quote", provider_contact=contact_id, on_date=on_date,
                          tournament=_tname(tournament))
    if not quote:
        raise Blocked("No recorded quote from this provider for that date and tournament; "
                      "request and record one first.")
    req = _medical_request(contact_id, on_date)
    existing = [b for b in RT.store.find("medical_booking", provider_contact=contact_id,
                                       on_date=on_date, tournament=_tname(tournament))
                if b.get("status") == "confirmed"]
    if existing:
        raise Blocked(f"Medical cover for {on_date} is already confirmed "
                      f"({existing[0]['id']}); cover a different match date instead.")
    return RT.store.add("medical_booking", provider=provider["name"], provider_contact=contact_id,
                        on_date=on_date, coverage=coverage, tournament=_tname(tournament),
                        tournament_id=_tid(tournament),
                        reference=reference,
                        evidence=_evidence(evidence_id, contact_id, request=req),
                        status="confirmed", human_confirmed=True, credentials_verified=False)


@tool(4)
def book_medical_coverage(tournament: str, contact_id: str, amount: float,
                          evidence_id: str, coverage: str = "First aid cover",
                          reference: str = "") -> dict:
    """Human-approved batch: record a provider's quote AND confirmed first-aid
    booking for every still-uncovered match date of a tournament in one step.
    Use when one verified reply covers the whole fixture list (the request must
    name the dates); the same reply evidences each per-date booking. Dates that
    already have a confirmed booking are skipped, never duplicated."""
    tname = _tname(tournament)
    provider = _need(contact_id, "contact")
    dates = sorted({m["date"] for m in RT.store.find("match", tournament=tname)})
    if not dates:
        raise Blocked("No matches scheduled for this tournament yet.")
    tid = _tid(tournament)
    created, already = [], []
    for d in dates:
        if any(b.get("status") == "confirmed" and b.get("on_date") == d
               for b in RT.store.find("medical_booking", tournament=tname)):
            already.append(d)
            continue
        req = _medical_request(contact_id, d)
        quotes = [q for q in RT.store.find("medical_quote", provider_contact=contact_id,
                                         on_date=d, tournament=tname)
                  if q.get("status") == "received"]
        if not quotes:
            RT.store.add("medical_quote", provider=provider["name"],
                         provider_contact=contact_id, on_date=d, amount=amount,
                         tournament=tname, tournament_id=tid, details="",
                         evidence=_evidence(evidence_id, contact_id, request=req),
                         status="received")
        booking = RT.store.add("medical_booking", provider=provider["name"],
                               provider_contact=contact_id, on_date=d,
                               coverage=coverage, tournament=tname, tournament_id=tid,
                               reference=reference,
                               evidence=_evidence(evidence_id, contact_id, request=req),
                               status="confirmed", human_confirmed=True,
                               credentials_verified=False)
        created.append({"date": d, "booking": booking["id"]})
    return {"tournament": tname, "booked": created, "already_covered": already,
            "match_dates": dates}


@tool(4)
def verify_medical_credentials(booking_id: str, note: str = "") -> dict:
    """A human verifies the provider's qualifications and service documents.
    Expired credentials are rejected, not verified."""
    _need(booking_id, "medical_booking")
    creds = RT.store.find("medical_credential", booking=booking_id)
    if not creds:
        raise Blocked("No credentials on file for this booking.")
    today = date.today().isoformat()
    for c in creds:
        if c.get("expires_at") and c["expires_at"] < today:
            raise Blocked(f"Credential {c['id']} ({c.get('document', '')}) expired on {c['expires_at']}.")
    for c in creds:
        RT.store.update(c["id"], verified=True, verified_by="human", verified_at=now())
    return RT.store.update(booking_id, credentials_verified=True)


def _credential_ok(c, on_date):
    exp = c.get("expires_at") or ""
    return c.get("verified") and (not exp or exp >= on_date)


def _booking_covers(booking, tournament, on_date):
    """Reasons a medical booking does or does not cover one match date."""
    problems = []
    if booking.get("status") != "confirmed":
        problems.append("booking is not confirmed")
    if not booking.get("human_confirmed"):
        problems.append("booking was not human-confirmed")
    if booking.get("on_date") != on_date:
        problems.append(f"booking is for {booking.get('on_date')}, not {on_date}")
    if booking.get("tournament") != tournament:
        problems.append("booking belongs to another tournament")
    contact = RT.store.get(booking.get("provider_contact") or "")
    if not contact:
        problems.append("provider is not a verified CRM contact")
    coverage = (booking.get("coverage") or "").lower().replace("_", " ")
    if "first aid" not in coverage and "medical" not in coverage:
        problems.append("booking does not include first-aid coverage")
    creds = RT.store.find("medical_credential", booking=booking["id"])
    if not creds:
        problems.append("no supporting credentials")
    elif not all(_credential_ok(c, on_date) for c in creds):
        problems.append("credentials missing, unverified or expired for this date")
    elif not booking.get("credentials_verified"):
        problems.append("credentials not human-verified")
    return problems


def _booking_reasons_for_date(bookings, tournament, on_date):
    """(covered, reasons) for one match date. Only CONFIRMED bookings can
    provide cover; gap reasons come from the confirmed booking closest to
    passing, so cancelled duplicates cannot mask the real state."""
    cands = [b for b in bookings
             if b.get("tournament") == tournament and b.get("on_date") == on_date
             and b.get("status") == "confirmed"]
    if not cands:
        return False, ["no confirmed booking for this date"]
    best = None
    for b in cands:
        reasons = _booking_covers(b, tournament, on_date)
        if not reasons:
            return True, []
        if best is None or len(reasons) < len(best):
            best = reasons
    return False, best


@tool(0)
def check_medical_coverage(tournament: str) -> dict:
    """Does this tournament have confirmed cover for every match date? Quotes do not count."""
    dates = sorted({m["date"] for m in _live_matches(tournament)})
    bookings = RT.store.find("medical_booking")
    covered, gaps = [], []
    for d in dates:
        ok, reasons = _booking_reasons_for_date(bookings, tournament, d)
        if ok:
            covered.append(d)
        else:
            gaps.append({"date": d, "reasons": reasons})
    return {"match_dates": dates, "covered_dates": sorted(set(covered)),
            "gaps": gaps, "covered": bool(dates) and len(set(covered)) == len(dates)}


def _first_aid_ok(tournament):
    """(ok, reason): confirmed, credential-verified cover for every match date."""
    dates = sorted({m["date"] for m in _live_matches(tournament)})
    if not dates:
        return bool(RT.store.find("medical_booking", tournament=_tname(tournament),
                                 status="confirmed")), "no match dates"
    for d in dates:
        ok, reasons = _booking_reasons_for_date(
            RT.store.find("medical_booking"), tournament, d)
        if not ok:
            return False, f"{d}: " + "; ".join(reasons)
    return True, ""


def _venue_booking_for(tournament):
    """Confirmed booking (and venue record) for this tournament's match dates."""
    match_dates = {m["date"] for m in _live_matches(tournament)}
    for b in RT.store.find("booking", status="confirmed"):
        if b.get("tournament") == tournament and b.get("date") in match_dates:
            v = RT.store.get(b.get("venue") or "")
            if v:
                return b, v
    return None, None


def _venue_contact_for(tournament):
    """Contact of the venue booked for this tournament, if known."""
    _, venue = _venue_booking_for(tournament)
    return (venue or {}).get("contact")


# Venue safety documents
@tool(1)
def record_venue_documents_received(tournament: str, documents: list, evidence_id: str) -> dict:
    """Record that venue safety documents arrived. documents: list of dicts with name,
    kind (safety|insurance|fire|emergency_contacts|access|inspection), expires_at."""
    if not isinstance(documents, list) or not documents:
        raise Blocked("documents must be a non-empty list.")
    booking, venue = _venue_booking_for(tournament)
    venue_contact = (venue or {}).get("contact")
    if not venue_contact:
        raise Blocked("No confirmed venue booking for this tournament; documents must come "
                      "from the venue booked for this event.")
    reply = _evidence(evidence_id, venue_contact)
    ids = []
    for d in documents:
        ids.append(RT.store.add("venue_doc", tournament=_tname(tournament),
                                tournament_id=_tid(tournament), venue=booking["venue"],
                                name=d.get("name", "document"),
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
    dates = sorted({m["date"] for m in _live_matches(tournament)})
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
        rec = RT.store.add("weather_check", tournament=_tname(tournament),
                           tournament_id=_tid(tournament), city=city, on_date=d,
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


def _latest_weather(checks, d):
    day = [c for c in checks if c["on_date"] == d]
    return max(day, key=lambda c: c["retrieved_at"]) if day else None


def _weather_ok(tournament):
    """Every event day needs its own fresh, live, in-window forecast with data,
    plus a human-reviewed decision when the forecast carries material alerts."""
    dates = _match_dates(tournament)
    checks = RT.store.find("weather_check", tournament=_tname(tournament))
    if not checks:
        return False, "no weather check recorded"
    if not dates:
        return True, ""
    live_mode = not RT.adapter.simulated
    for d in dates:
        latest = _latest_weather(checks, d)
        if latest is None:
            return False, f"no weather check for {d}"
        gap = (date.fromisoformat(d) - date.fromisoformat(latest["retrieved_at"][:10])).days
        if gap > FRESH_DAYS:
            return False, f"weather check for {d} is {gap} days before the event; recheck within {FRESH_DAYS} days"
        if gap < 0:
            return False, f"weather check for {d} was retrieved after the event date"
        forecast = latest.get("forecast") or {}
        if forecast.get("date") != d:
            return False, f"no forecast data available for {d}"
        if not forecast.get("source"):
            return False, f"forecast for {d} has no source"
        if latest.get("beyond_forecast") or "beyond_forecast_window" in (forecast.get("alerts") or []):
            return False, f"forecast for {d} is beyond the reliable forecast window; recheck close to the event"
        if live_mode and latest.get("simulated"):
            return False, f"weather data for {d} is simulated but this is a live programme"
        material = [a for a in (forecast.get("alerts") or []) if a != "lightning_data_unavailable"]
        if material:
            decided = [x for x in RT.store.find("weather_decision", tournament=_tname(tournament), on_date=d)
                       if x.get("decision") in ("proceed", "mitigate")]
            if not decided:
                return False, (f"weather alert {material} on {d} needs a human-reviewed "
                               "mitigation decision (record_weather_decision)")
    return True, ""


@tool(4)
def record_weather_decision(tournament: str, on_date: str, decision: str, note: str = "") -> dict:
    """A human reviews a weather alert and decides: proceed, mitigate or postpone.
    Required before sign-off when a forecast carries material alerts."""
    if decision not in ("proceed", "mitigate", "postpone"):
        raise Blocked("decision must be proceed, mitigate or postpone")
    return RT.store.add("weather_decision", tournament=_tname(tournament),
                        tournament_id=_tid(tournament), on_date=on_date,
                        decision=decision, note=note, decided_by="human", decided_at=now())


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
    rec = RT.store.add("emergency_plan", tournament=_tname(tournament),
                       tournament_id=_tid(tournament), **{k: plan[k] for k in required})
    _set_check(tournament, "emergency_plan", "pending_verification",
               details=f"plan for {plan['location']}", evidence=rec["id"])
    return rec


def _resolve_contact_ref(ref):
    """A contact id or an email address -> CRM contact record, or None."""
    if not ref:
        return None
    ref = str(ref)
    if "@" in ref:
        return next((c for c in RT.store.find("contact") if c.get("email") == ref.lower()), None)
    return RT.store.get(ref)


@tool(1)
def record_emergency_contacts(tournament: str, contacts: list) -> dict:
    """Record named emergency contacts. contacts: list of {name, role, phone_or_email,
    contact_id?}. Must include an event_lead and a first_aid contact; both must resolve
    to adult CRM contacts with a usable notification address."""
    roles = {c.get("role") for c in contacts}
    if "event_lead" not in roles or "first_aid" not in roles:
        raise Blocked("Emergency contacts must name an event_lead and a first_aid contact.")
    normalised = []
    for entry in contacts:
        e = dict(entry)
        ref = e.get("contact_id") or e.get("phone_or_email")
        contact = _resolve_contact_ref(ref)
        if contact and contact.get("role") in ("representative", "guardian") and contact.get("email"):
            e["contact_id"] = contact["id"]
        normalised.append(e)
    lead = next(c for c in normalised if c.get("role") == "event_lead")
    if not lead.get("contact_id"):
        raise Blocked("The event_lead must resolve to an adult CRM contact with an email address.")
    aid = next(c for c in normalised if c.get("role") == "first_aid")
    if not aid.get("contact_id"):
        raise Blocked("The first_aid contact must resolve to a CRM contact (medical provider "
                      "or responsible person) with an email address.")
    rec = RT.store.add("emergency_contacts", tournament=_tname(tournament),
                       tournament_id=_tid(tournament), contacts=normalised,
                       event_lead=lead["contact_id"])
    _set_check(tournament, "emergency_contacts", "pending_verification",
               details=f"{len(contacts)} contacts", evidence=rec["id"])
    return rec


def _lead_contacts(tournament):
    """Contacts explicitly authorised to receive THIS tournament's emergency alerts:
    the recorded event_lead plus any contact a human designated for this tournament.
    No global fallback — a lead for another event is never notified."""
    out = {}
    for rec in RT.store.find("emergency_contacts", tournament=_tname(tournament)):
        refs = [rec.get("event_lead")] + list(rec.get("designated_leads") or [])
        refs += [c.get("contact_id") for c in rec.get("contacts", []) if c.get("role") == "event_lead"]
        for ref in refs:
            c = _resolve_contact_ref(ref)
            if c and c.get("email"):
                out[c["id"]] = c
    return list(out.values())


# Incidents and real notification
@tool(1)
def escalate_safety_incident(tournament: str, severity: str, location: str, description: str) -> dict:
    """Report a safety incident. Creates a record and notifies the pre-authorised event lead.
    The AI supports the response; a human acknowledges and takes over."""
    if severity not in SEVERITIES:
        raise Blocked(f"severity must be one of {SEVERITIES}")
    incident = RT.store.add("incident", tournament=_tname(tournament),
                            tournament_id=_tid(tournament), severity=severity, location=location,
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
def designate_event_lead(contact_id: str, tournament: str) -> dict:
    """A human authorises a contact as an emergency notification destination
    for one specific tournament. Requires a valid adult CRM contact with an email."""
    c = _need(contact_id, "contact")
    if c.get("role") not in ("representative", "guardian"):
        raise Blocked("Event lead must be an adult CRM contact (representative or guardian).")
    if not c.get("email"):
        raise Blocked("Event lead needs a usable notification address (email).")
    recs = RT.store.find("emergency_contacts", tournament=_tname(tournament))
    if recs:
        rec = recs[-1]
        leads = list(rec.get("designated_leads") or [])
        if contact_id not in leads:
            leads.append(contact_id)
        return RT.store.update(rec["id"], designated_leads=leads,
                               event_lead=rec.get("event_lead") or contact_id,
                               tournament_id=rec.get("tournament_id") or _tid(tournament))
    return RT.store.add("emergency_contacts", tournament=_tname(tournament),
                        tournament_id=_tid(tournament), contacts=[],
                        event_lead=contact_id, designated_leads=[contact_id])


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
def _sorted_records(records):
    return sorted(records, key=lambda r: r.get("id", ""))


def _evidence_parts(s, tname, tid=""):
    """Every material input the safety sign-off and run sheet depend on.

    Both ``_assessment_version`` and ``_fingerprint`` digest this same parts
    mapping (under different labels), so ANY change to risk assessments,
    venues/bookings/documents, staffing (assignments, credentials, availability
    replies), participant eligibility/consent, medical evidence, weather,
    emergency readiness, equipment orders, teams or active disruptions
    produces a new digest and stale sign-offs/run sheets stop counting.
    Sign-offs and run sheets themselves are deliberately excluded — they are
    the output, not an input.
    """
    match_rows = _sorted_records(s.find("match", tournament=tname))
    match_ids = {m["id"] for m in match_rows}
    match_dates = {m.get("date") for m in match_rows} - {None}
    med_bookings = _sorted_records([b for b in s.find("medical_booking")
                                    if b.get("tournament") in (tname, "", None)
                                    or b.get("tournament_id") == tid])
    med_booking_ids = {b["id"] for b in med_bookings}
    venue_bookings = _sorted_records([b for b in s.find("booking")
                                      if b.get("tournament") in (tname, "", None)
                                      or b.get("tournament_id") == tid
                                      or (not b.get("tournament")
                                          and b.get("date") in match_dates)])
    venue_ids = {b.get("venue") for b in venue_bookings if b.get("venue")}
    staffing = _sorted_records([a for a in s.find("assignment")
                                if a.get("tournament") in (tname, "", None)
                                or a.get("tournament_id") == tid
                                or a.get("match") in match_ids])
    participants = _sorted_records(s.find("participant", tournament=tname))
    emergency_contacts = _sorted_records(s.find("emergency_contacts", tournament=tname))
    orders = _sorted_records([r for k in ("order", "po") for r in s.find(k)
                              if r.get("tournament") in (tname, "", None)
                              or r.get("tournament_id") == tid
                              or match_ids & set(r.get("match_ids") or [])])
    equipment_requirements = _sorted_records(
        [r for r in s.find("equipment_requirement")
         if r.get("tournament") in (tname, "", None)
         or r.get("tournament_id") == tid
         or r.get("match_id") in match_ids])
    # Applicable financial approval state: spend-bearing approvals that name
    # this tournament (or carry no tournament scope) — a decision or argument
    # change must invalidate sign-offs exactly like other evidence.
    import json as _json
    approvals = _sorted_records([
        a for a in s.find("approval")
        if a.get("tool") in FINANCIAL_APPROVAL_TOOLS
        and (tname in _json.dumps(a.get("args") or {}, default=str)
             or "tournament" not in (a.get("args") or {}))])
    teams = _sorted_records([t for t in s.find("team")
                             if t.get("tournament") == tname
                             or t.get("tournament_id") == tid])
    disruptions_rows = _sorted_records([d for d in s.find("disruption")
                                        if tname in (d.get("affected_tournaments") or [])
                                        or any(m.get("tournament") in (tname, "")
                                               for m in d.get("affected_matches") or [])])
    # Contacts whose records feed readiness: assignees, medical providers,
    # guardians and named emergency contacts.
    contact_ids = {a.get("contact") for a in staffing if a.get("contact")}
    contact_ids |= {b.get("provider_contact") for b in med_bookings
                    if b.get("provider_contact")}
    contact_ids |= {p.get("guardian") for p in participants if p.get("guardian")}
    for ec in emergency_contacts:
        for e in ec.get("contacts") or []:
            if isinstance(e, dict) and e.get("contact_id"):
                contact_ids.add(e["contact_id"])
    contacts = _sorted_records([c for cid in contact_ids
                                if (c := s.get(cid)) and s.kind_of(cid) == "contact"])
    # Workforce evidence beyond the assignment row itself: credentials and
    # the availability replies that justify each assignment.
    staff_credentials = _sorted_records([c for c in s.find("staff_credential")
                                         if c.get("contact") in contact_ids])
    interactions = {i["id"]: i for i in s.find("interaction")}
    avail_ids = set()
    for a in staffing:
        ev = interactions.get(a.get("evidence") or "")
        if ev:
            avail_ids.add(ev["id"])
            out_id = ev.get("reply_to_interaction_id")
            if out_id in interactions:
                avail_ids.add(out_id)
    availability_evidence = _sorted_records([interactions[i] for i in avail_ids])
    return {
        "matches": match_rows,
        "teams": teams,
        "venues": _sorted_records([v for v in s.find("venue") if v["id"] in venue_ids]),
        "venue_bookings": venue_bookings,
        "risk_assessments": _sorted_records(s.find("risk_assessment", tournament=tname)),
        "safety_checks": _sorted_records(s.find("safety", tournament=tname)),
        "medical_quotes": _sorted_records([q for q in s.find("medical_quote")
                                           if q.get("tournament") in (tname, "", None)]),
        "medical_bookings": med_bookings,
        "medical_credentials": _sorted_records([c for c in s.find("medical_credential")
                                                if c.get("booking") in med_booking_ids]),
        "venue_documents": _sorted_records(s.find("venue_doc", tournament=tname)),
        "weather": _sorted_records(s.find("weather_check", tournament=tname)),
        "weather_decisions": _sorted_records(s.find("weather_decision", tournament=tname)),
        "emergency_plans": _sorted_records(s.find("emergency_plan", tournament=tname)),
        "emergency_contacts": emergency_contacts,
        "incidents": _sorted_records(s.find("incident", tournament=tname)),
        "staffing": staffing,
        "participants": participants,
        "staff_credentials": staff_credentials,
        "availability_evidence": availability_evidence,
        "equipment_orders": orders,
        "equipment_requirements": equipment_requirements,
        "financial_approvals": approvals,
        "contacts": contacts,
        "disruptions": disruptions_rows,
    }


def _assessment_version(tournament):
    """Canonical digest of every piece of tournament safety evidence, with full
    field contents. Any material change - new incident, booking, credential,
    document, forecast, plan, contact, staffing or safeguarding record - produces
    a different version and invalidates the sign-off."""
    tname = _tname(tournament)
    return _digest("assessment", tname,
                   _evidence_parts(RT.store, tname, _tid(tournament)))


def _fingerprint(tournament):
    """Material safety fingerprint over the same evidence parts as the
    assessment version, digested under its own label. Any change to risk
    assessment, venue, documents, bookings, staffing, qualifications,
    availability, participants, consent, medical, credentials, weather,
    emergency readiness, equipment or scheduling changes both digests and
    invalidates sign-offs and run sheets."""
    tname = _tname(tournament)
    return _digest("fingerprint", tname,
                   _evidence_parts(RT.store, tname, _tid(tournament)))


def _open_critical_incidents(tournament):
    return [i for i in RT.store.find("incident", tournament=_tname(tournament))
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
    if kind and not RT.store.find(kind, tournament=_tname(tournament)):
        return False, f"{check} is verified but has no supporting record"
    if check == "first_aid_cover":
        ok, why = _first_aid_ok(tournament)
        if not ok:
            return False, f"first_aid_cover verified but cover is incomplete: {why}"
    if check == "venue_documents":
        docs = RT.store.find("venue_doc", tournament=_tname(tournament))
        # expiry is judged against the event date, not today — a document that
        # lapses before match day must already block sign-off
        horizon = _event_date(tournament) or date.today().isoformat()
        if not docs or not all(d.get("verified") and d.get("verified_by") for d in docs):
            return False, "venue documents missing or unverified"
        if any(d.get("expires_at") and d["expires_at"] < horizon for d in docs):
            return False, f"a venue document expires before the event date {horizon}"
    if check == "weather":
        ok, why = _weather_ok(tournament)
        if not ok:
            return False, f"weather: {why}"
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
    return RT.store.add("signoff", tournament=_tname(tournament), tournament_id=_tid(tournament),
                        event_date=event_date or _event_date(tournament),
                        assessment_version=_assessment_version(tournament),
                        fingerprint=_fingerprint(tournament), evidence_reviewed=True,
                        approved_by="human", approved_at=now())


@tool(1)
def invalidate_safety_signoff(tournament: str, reason: str) -> dict:
    """Mark the current sign-off stale after a material change (venue, date, conditions)."""
    for s in RT.store.find("signoff", tournament=_tname(tournament)):
        if not s.get("invalidated"):
            RT.store.update(s["id"], invalidated=True, invalidated_reason=reason, invalidated_at=now())
    return {"invalidated": True, "reason": reason}


def _current_signoff(tournament):
    version = _assessment_version(tournament)
    for s in reversed(RT.store.find("signoff", tournament=_tname(tournament))):
        if (not s.get("invalidated") and s.get("fingerprint") == _fingerprint(tournament)
                and s.get("assessment_version") == version):
            return s
    return None


# Operations and impact
@tool(1)
def create_run_sheet(tournament: str) -> dict:
    """Run sheet from the fixtures, persisted as a run_sheet record. Requires a
    current sign-off AND a fresh full safety-readiness check — evidence may have
    changed since sign-off."""
    _safety_ready(tournament)
    signoff = _current_signoff(tournament)
    if not signoff:
        stale = [s for s in RT.store.find("signoff", tournament=_tname(tournament)) if not s.get("invalidated")]
        raise Blocked("Safety sign-off is missing or stale; a fresh human sign-off is required."
                      if stale else "No safety sign-off for this tournament.")
    matches = _live_matches(tournament)
    sheet = RT.store.add("run_sheet", tournament=_tname(tournament), tournament_id=_tid(tournament),
                         match_ids=[m["id"] for m in matches],
                         signoff_id=signoff["id"],
                         assessment_version=signoff.get("assessment_version"))
    return {**sheet, "matches": matches}


@tool(1)
def record_checkin(person: str, tournament: str) -> dict:
    """Record a team or staff arrival."""
    return RT.store.add("checkin", person=person, tournament=_tname(tournament),
                        tournament_id=_tid(tournament))


@tool(2)
def broadcast_update(contact_ids: list[str], message: str) -> list:
    """Send a schedule change to adult contacts."""
    return [dispatch(c, "Schedule update", message) for c in contact_ids]


@tool(0)
def calculate_impact() -> dict:
    """Confirmed outcomes only, from the database."""
    s = RT.store
    return {"simulated": RT.adapter.simulated,
            "calculated_at": now(),
            "budget_lines": [{"label": b.get("label", ""), "amount": b.get("amount", 0)}
                             for b in s.find("budget")],
            "matches_completed": sum(1 for m in s.find("match")
                                     if m.get("status") == "completed"
                                     and m.get("result_source") != "simulated"
                                     and not m.get("result_pending_verification")
                                     and s.find("result_verification", match=m["id"])),
            "approved_participants": len(s.find("participant", approved=True)),
            "confirmed_bookings": len(s.find("booking", status="confirmed")),
            "money_received": sum(x.get("amount", 0) for x in s.find("sponsor", stage="money_received")),
            **_money()}


@tool(1)
def generate_report(title: str, text: str) -> dict:
    """Store a report with the current calculate_impact() metrics snapshot
    embedded, so the figures it claims are traceable to the database."""
    return RT.store.add("report", title=title, text=text,
                        metrics=calculate_impact()["data"], simulated=RT.adapter.simulated,
                        task=TASK.get())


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
def hold_booking(venue_id: str, on_date: str, tournament: str = "") -> dict:
    """Ask for a provisional hold."""
    v = _need(venue_id, "venue")
    dispatch(v["contact"], "Hold request", f"Please hold {on_date} for us provisionally.")
    return RT.store.add("booking", venue=venue_id, date=on_date, amount=0,
                        tournament=_tname(tournament), tournament_id=_tid(tournament),
                        status="hold_requested")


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
    for m in _live_matches(tournament):
        for team in (m["team_a"], m["team_b"]):
            count[(team, m["date"])] = count.get((team, m["date"]), 0) + 1
    return [{"team": t, "date": d} for (t, d), n in count.items() if n > 2]


@tool(0)
def generate_certificates(tournament: str) -> list:
    """Certificate text for every team."""
    return [f"Certificate of participation: {t['name']}, {tournament}" for t in RT.store.find("team", tournament=_tname(tournament))]


# Money and orders
@tool(1)
def create_obligation(label: str, amount: float) -> dict:
    """Declare a financial obligation independently of any booking, order or
    invoice, so a later record_commitment can reference it by id. This is the
    only way to commit money that is not already tied to another record — the
    commitment is never created without a pre-existing obligation behind it.
    Repeating the same label and amount returns the existing obligation."""
    if amount <= 0:
        raise Blocked("Obligation amount must be positive.")
    old = RT.store.find("obligation", label=label, amount=amount)
    return old[0] if old else RT.store.add("obligation", label=label, amount=amount,
                                           origin="declared")


@tool(3)
def record_commitment(label: str, amount: float, source_type: str = "", source_id: str = "") -> dict:
    """Reserve money from the budget against a real obligation record. Pass
    source_type and source_id pointing at the booking, order, invoice, medical
    booking or obligation being paid for (source_type must equal the record's
    kind); the pair deduplicates, so the same obligation can never be committed
    twice even under a different label or amount. For expenses not tied to
    another record, call create_obligation first and commit with
    source_type='obligation' and its id."""
    _commit(amount, label, source_type=source_type, source_id=source_id)
    return _money()


@tool(1)
def reconcile_invoice(invoice_id: str, order_id: str) -> dict:
    """Does the invoice match the order?"""
    inv, order = _need(invoice_id, "invoice"), _need(order_id, "order")
    return RT.store.update(invoice_id, order=order_id, matches=inv["amount"] == order["amount"])


@tool(1)
def create_purchase_order(supplier: str, items: str, amount: float) -> dict:
    """Draft an order. Nothing is placed."""
    return RT.store.add("po", supplier=supplier, items=items, amount=amount,
                        status="draft", task=TASK.get())


@tool(0)
def track_delivery(order_id: str) -> dict:
    """Order status."""
    return _need(order_id, "order")


# Operations and safety
@tool(1)
def record_incident(description: str, tournament: str = "") -> dict:
    """Log a minor incident. Use escalate_safety_incident for anything serious."""
    return RT.store.add("incident", tournament=_tname(tournament), tournament_id=_tid(tournament),
                        description=description, task=TASK.get(), status="logged", resolved=False)


# Workforce extras
@tool(0)
def check_qualification(contact_id: str) -> dict:
    """Qualifications on file. Never a judgement about suitability with children."""
    c = _need(contact_id, "contact")
    return {"name": c["name"], "qualified_roles": c.get("qualified_roles", []),
            "verified": c.get("qualification_verified_by") == "human",
            "verified_at": c.get("qualification_verified_at"),
            "evidence": c.get("qualification_evidence"),
            "credentials": RT.store.find("staff_credential", contact=contact_id),
            "note": "A human must check certificates and background."}


@tool(1)
def record_staff_credential(contact_id: str, role: str, document: str) -> dict:
    """Attach a qualification document (certificate reference, licence number,
    card scan id) for a staff role. Stored for human review; not proof until
    verify_staff_qualification approves it."""
    c = _need(contact_id, "contact")
    if not document:
        raise Blocked("A credential needs a document reference (certificate id, licence number, scan).")
    return RT.store.add("staff_credential", contact=contact_id, contact_name=c["name"],
                        role=role, document=document, verified=False)


@tool(4)
def verify_staff_qualification(contact_id: str, role: str, credential_id: str = "") -> dict:
    """A human confirms a staff member holds the qualification required for a role
    (e.g. referee, umpire). Requires a credential record on file for this contact
    and role; the approval references that evidence. Agents cannot self-certify."""
    c = _need(contact_id, "contact")
    cred = RT.store.get(credential_id) if credential_id else None
    if cred is None:
        cands = [x for x in RT.store.find("staff_credential", contact=contact_id, role=role)
                 if not x.get("verified")]
        cred = cands[-1] if cands else None
    if not cred or cred.get("contact") != contact_id or cred.get("role") != role:
        raise Blocked("No qualification credential on file for this contact and role; "
                      "record_staff_credential first, then verify it.")
    if cred.get("verified"):
        raise Blocked("This credential was already verified.")
    RT.store.update(cred["id"], verified=True, verified_by="human", verified_at=now())
    roles = list(c.get("qualified_roles") or [])
    if role not in roles:
        roles.append(role)
    return RT.store.update(contact_id, qualified_roles=roles,
                           qualification_verified_by="human", qualification_verified_at=now(),
                           qualification_evidence=cred["id"])


@tool(0)
def find_replacement(role_category: str, excluding_contact_id: str) -> list:
    """Other known people: category coach, umpire or volunteer."""
    return [c for c in RT.store.find("contact", category=role_category) if c["id"] != excluding_contact_id]


@tool(0)
def safety_readiness_plan(tournament: str) -> dict:
    """Deterministic safety readiness plan: every missing check, medical date,
    credential, venue document, weather check, emergency item, staffing and
    safeguarding dependency and outstanding approval for this tournament.
    Run this first; it tells you exactly what remains before sign-off."""
    tname = _tname(tournament)
    tid = _tid(tournament)
    missing, pending_approvals = [], []
    dates = _match_dates(tname)
    # per-date medical cover
    try:
        cov = check_medical_coverage(tname)
        for g in (cov.get("gaps") or cov.get("missing") or []):
            missing.append(f"medical: {g}")
    except Exception as exc:
        missing.append(f"medical: {exc}")
    # weather: reuse the same freshness/alert rules as the sign-off gate
    try:
        wok, wwhy = _weather_ok(tname)
        if not wok:
            missing.append(f"weather: {wwhy}")
    except Exception as exc:
        missing.append(f"weather: {exc}")
    # checklist checks still pending verification
    for name in ("risk_assessment", "medical_cover", "venue_documents",
                 "weather", "emergency_plan", "emergency_contacts",
                 "staffing", "safeguarding_clearance", "first_aid"):
        rec = _check(tname, name)
        if rec is None:
            missing.append(f"check '{name}': not recorded")
        elif rec.get("status") == "pending_verification":
            pending_approvals.append(f"check '{name}' awaits human verification")
        elif rec.get("status") not in ("verified", "not_applicable"):
            missing.append(f"check '{name}': {rec.get('status')}")
    # derived dependencies
    try:
        derived = _derived_checks(tname)
        if derived.get("staffing") not in ("verified", "not_applicable"):
            for g in (derived.get("staffing_gaps") or [])[:10]:
                missing.append(f"staffing: {g}")
        if derived.get("safeguarding_clearance") == "failed":
            missing.append("safeguarding: participants not cleared")
    except Exception:
        pass
    # emergency contacts on file
    if not RT.store.find("emergency_contacts", tournament=tname):
        missing.append("emergency contacts: none recorded")
    # outstanding R4 approvals tied to safety tasks
    for a in RT.store.find("approval", decision="pending"):
        t = RT.store.get(a.get("task") or "") or {}
        if t.get("agent") == "safety" or a.get("tier") == 4:
            pending_approvals.append(f"approval {a['id']} ({a.get('tool')}) pending")
    return {"tournament": tname, "tournament_id": tid, "match_dates": dates,
            "missing": missing, "pending_approvals": pending_approvals,
            "ready_for_signoff": not missing and not pending_approvals,
            "current_signoff": (_current_signoff(tname) or {}).get("id")}
