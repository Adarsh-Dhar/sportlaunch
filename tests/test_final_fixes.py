"""Regression tests for the final MVP fixes:

- financial commitment idempotency (source_type/source_id dedupe)
- deterministic task-completion validation behind submit_result("done")
- match completion states: no official results before the match date,
  simulated scores never count as completed
- automatic resumption of waiting tasks from stored replies
- mandatory human-verified qualifications for football officials
"""
import asyncio
from datetime import date, timedelta

import test_offline as T
from sportlaunch import policy
from sportlaunch.adapters import Simulator
from sportlaunch.engine import Engine
from sportlaunch.runtime import AGENT, RT, TASK
from sportlaunch.tools import core, domain

fresh = T.fresh
_contact = T._contact
_inbound = T._inbound
_reply = T._reply
_outbound = T._outbound
_approve_if_needed = T._approve_if_needed
_send_and_reply = T._send_and_reply
_make_tournament = T._make_tournament
_signed_off = T._signed_off


def _programme(store, budget=100000):
    store.add("programme", goal="g", budget=budget, mode="demo")


def _teams_fixtures(store, tournament="t"):
    start = (date.today() + timedelta(days=5)).isoformat()
    domain.create_teams(tournament, ["A", "B", "C", "D"])
    return domain.generate_fixtures(tournament, start, 2)["data"]


def _submit(store, agent, status="done", summary="ok", objective="x"):
    """Call submit_result as `agent` inside a real task context."""
    task = store.add("task", agent=agent, objective=objective, depends_on=[],
                     status="running", notes=[], attempts=1, summary="")
    token = TASK.set(task["id"])
    try:
        res = core.submit_result(status, summary)
    finally:
        TASK.reset(token)
    return res, store.get(task["id"])


# --- 1. Financial commitment idempotency -------------------------------------

def _venue_quoted(store, engine, amount=5000, on_date="2027-01-10"):
    _programme(store)
    domain.create_budget("all", 50000)
    v = _contact(store, "venue@example.org")
    vid = domain.save_venue("Ground", v["id"])["data"]["id"]
    _send_and_reply(store, engine, v["id"], domain.request_quote,
                    {"venue_id": vid, "on_date": on_date})
    domain.record_venue_quote(vid, amount, _reply(store, v["id"]))
    return vid, v


def test_commitment_booking_created_once_and_deduped(tmp_path):
    store, engine = fresh(tmp_path)
    vid, _ = _venue_quoted(store, engine)
    booking = _approve_if_needed(domain.confirm_booking(vid, "2027-01-10", 5000))
    assert booking["status"] == "succeeded"
    bid = booking["data"]["id"]
    commitments = store.find("commitment")
    assert len(commitments) == 1
    assert commitments[0]["source_type"] == "booking" and commitments[0]["source_id"] == bid

    # A manual entry with no obligation record is refused; it cannot silently
    # create or duplicate money.
    res = _approve_if_needed(domain.record_commitment("venue Ground 2027-01-10", 5000))
    assert res["status"] == "blocked" and "obligation" in res["error"]
    assert len(store.find("commitment")) == 1
    assert domain._money()["committed"] == 5000

    # Same source with a different amount is rejected.
    res = _approve_if_needed(domain.record_commitment(
        "venue Ground 2027-01-10", 7000, source_type="booking", source_id=bid))
    assert res["status"] == "blocked"
    # Same source with the same amount is a no-op.
    res = _approve_if_needed(domain.record_commitment(
        "dup", 5000, source_type="booking", source_id=bid))
    assert res["status"] == "succeeded"
    assert len(store.find("commitment")) == 1


def test_commitment_order_dedup_and_manual_repeat(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    domain.create_budget("all", 50000)
    order = _approve_if_needed(domain.place_order("Sup", "kit", 1000))
    assert order["status"] == "succeeded"
    oid = order["data"]["id"]
    assert len(store.find("commitment")) == 1
    assert store.find("commitment")[0]["source_id"] == oid

    # Retrying the identical order call replays the stored result: no second order.
    again = _approve_if_needed(domain.place_order("Sup", "kit", 1000))
    assert again["status"] == "succeeded"
    assert len(store.find("order")) == 1 and len(store.find("commitment")) == 1

    # Linking a manual commitment to the order dedupes; a different amount blocks.
    res = _approve_if_needed(domain.record_commitment(
        "order Sup", 1000, source_type="order", source_id=oid))
    assert res["status"] == "succeeded" and len(store.find("commitment")) == 1
    res = _approve_if_needed(domain.record_commitment(
        "order Sup", 1200, source_type="order", source_id=oid))
    assert res["status"] == "blocked"
    assert len(store.find("commitment")) == 1

    # A plain repeated manual commitment is also idempotent — via a declared
    # obligation record, never an auto-created one.
    ob = domain.create_obligation("misc", 100)["data"]["id"]
    _approve_if_needed(domain.record_commitment(
        "misc", 100, source_type="obligation", source_id=ob))
    _approve_if_needed(domain.record_commitment(
        "misc", 100, source_type="obligation", source_id=ob))
    assert len([c for c in store.find("commitment") if c["source_id"] == ob]) == 1


# --- 2. Task completion validation --------------------------------------------

def test_workforce_done_blocked_by_staffing_gaps(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _teams_fixtures(store)                       # matches exist, nobody assigned
    res, task = _submit(store, "workforce")
    assert res["status"] == "succeeded"            # the call ran; the task was downgraded
    assert task["status"] == "blocked"
    assert "referee" in task["summary"]


def test_workforce_done_blocked_by_missing_assistant(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    matches = _teams_fixtures(store)
    # Only a verified referee; the two assistant referees are missing.
    c = _contact(store, "ref@example.org", category="umpire")
    domain.record_staff_credential(c["id"], "referee", "ref-cert")
    _approve_if_needed(domain.verify_staff_qualification(c["id"], "referee"))
    for d in sorted({m["date"] for m in matches}):
        _send_and_reply(store, engine, c["id"], domain.request_availability,
                        {"contact_id": c["id"], "on_date": d, "role": "referee", "tournament": "t"})
        domain.assign_shift(c["id"], d, "referee", _reply(store, c["id"]), tournament="t")
    _, task = _submit(store, "workforce")
    assert task["status"] == "blocked"
    assert "assistant_referee" in task["summary"]


def test_operations_done_requires_stored_run_sheet(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _contact(store, "venue@example.org")
    _make_tournament(store, engine)
    _, task = _submit(store, "operations")
    assert task["status"] == "blocked" and "run sheet" in task["summary"]
    # A real generated run sheet (post-sign-off) permits completion.
    sub = tmp_path / "signed"
    sub.mkdir()
    signed = _signed_off(sub)
    sheet = domain.create_run_sheet("t")
    assert sheet["status"] == "succeeded" and signed.find("run_sheet", tournament="t")
    _, task2 = _submit(signed, "operations")
    assert task2["status"] == "done"


def test_venue_done_requires_confirmed_booking(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    store.add("booking", venue="v", date="2027-01-10", amount=100, status="requested")
    _, task = _submit(store, "venue")
    assert task["status"] == "blocked" and "awaiting confirmation" in task["summary"]
    store.update(store.find("booking")[0]["id"], status="confirmed")
    _, task = _submit(store, "venue")
    assert task["status"] == "done"


def _guardian(store, email="guardian@example.org"):
    return store.add("contact", name="Parent", category="guardian", email=email,
                     role="guardian", opted_out=False)


def _clear_participant(store, engine, p_id, guardian_id):
    """Drive a participant through every safeguarding gate to approved."""
    tournament = store.get(p_id).get("tournament", "")
    dates = sorted({m["date"] for m in store.find("match", tournament=tournament)
                    if m.get("date")})
    for day in dates or [""]:
        domain.check_age(p_id, on_date=day)
    _approve_if_needed(domain.verify_participant_age(p_id, "birth certificate sighted"))
    token = AGENT.set("safeguarding")
    try:
        _send_and_reply(store, engine, guardian_id, domain.send_guardian_form,
                        {"guardian_contact_id": guardian_id, "message": "consent?"})
    finally:
        AGENT.reset(token)
    reply = _reply(store, guardian_id)
    domain.record_consent(p_id, reply)
    _approve_if_needed(domain.verify_guardian_consent(p_id, reply))
    res = _approve_if_needed(domain.approve_participant(p_id))
    assert res["status"] == "succeeded", res


def test_safeguarding_done_requires_approved_participants(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _teams_fixtures(store)
    g = _guardian(store)
    p = domain.register_participant("Kid", "2013-01-01", "A", g["id"], "t")
    # register_participant needs teams; fall back to a bare record if blocked
    if p["status"] != "succeeded":
        p = store.add("participant", name="Kid", dob="2013-01-01", team="A",
                      tournament="t", guardian=g["id"], consent="missing", approved=False)
    else:
        p = p["data"]
    _, task = _submit(store, "safeguarding")
    assert task["status"] == "blocked"
    # The approved flag alone is NOT sufficient: every verification gate must pass.
    store.update(p["id"], approved=True)
    _, task = _submit(store, "safeguarding")
    assert task["status"] == "blocked"
    _clear_participant(store, engine, p["id"], g["id"])
    _, task = _submit(store, "safeguarding")
    assert task["status"] == "done"


def test_safety_done_requires_signoff(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _contact(store, "venue@example.org")
    _make_tournament(store, engine)
    _, task = _submit(store, "safety")
    assert task["status"] == "blocked"
    sub = tmp_path / "signed"
    sub.mkdir()
    signed = _signed_off(sub)
    _, task2 = _submit(signed, "safety")
    assert task2["status"] == "done"


def test_sponsorship_interest_is_not_blocked_but_funding_needs_amount(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    c = _contact(store, "s@x.org", category="sponsor")
    sp = domain.save_sponsor("S", c["id"], "fit")["data"]["id"]
    # A prospect record alone is not enough: outreach must reach a funder.
    _, task = _submit(store, "sponsorship")
    assert task["status"] == "blocked"
    _approve_if_needed(domain.submit_application(sp, "Please support our tournament"))
    store.update(sp, stage="interest_expressed")               # interest alone is fine
    _, task = _submit(store, "sponsorship")
    assert task["status"] == "done"
    store.update(sp, stage="money_received", amount=None)      # claims money, no amount
    _, task = _submit(store, "sponsorship")
    assert task["status"] == "blocked"


# --- 3. Match completion integrity ----------------------------------------------

def test_future_match_cannot_be_officially_completed(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    matches = _teams_fixtures(store)                          # start = today + 10d
    m = matches[0]
    res = domain.record_score(m["id"], score_a=2, score_b=1)
    assert res["status"] == "blocked" and "before the match date" in res["error"]
    # Sample scores are allowed but labelled and never counted as completed.
    res = domain.record_score(m["id"], score_a=2, score_b=1, simulated=True)
    assert res["status"] == "succeeded"
    m = store.get(m["id"])
    assert m["result_source"] == "simulated" and m.get("status") != "completed"
    assert domain.calculate_impact()["data"]["matches_completed"] == 0
    # Standings may still use the sample score.
    assert domain.calculate_standings("t")["data"]


def _scorecard(store, m, score_a, score_b, source="scoreboard"):
    """A stored evidence record identifying the match, both teams and the score."""
    return store.add("scorecard", match=m["id"],
                     text=f"{m['id']} {m['team_a']} {score_a} - {score_b} {m['team_b']} ({source})")["id"]


def test_past_match_records_official_completion(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    start = (date.today() - timedelta(days=10)).isoformat()
    domain.create_teams("t", ["A", "B", "C", "D"])
    matches = domain.generate_fixtures("t", start, 2)["data"]
    m = matches[0]
    # An official score with no evidence is refused outright.
    res = domain.record_score(m["id"], score_a=3, score_b=0, source="scoreboard")
    assert res["status"] == "blocked" and "evidence" in res["error"]
    # With evidence it is recorded but stays pending: not completed, not in impact.
    ev = _scorecard(store, m, 3, 0)
    res = domain.record_score(m["id"], score_a=3, score_b=0, source="scoreboard", evidence_id=ev)
    assert res["status"] == "succeeded"
    m = store.get(m["id"])
    assert m["result_source"] == "official" and m["score_source"] == "scoreboard"
    assert m["status"] != "completed" and m["result_pending_verification"]
    assert domain.calculate_impact()["data"]["matches_completed"] == 0
    # Only a human verification completes it and counts it.
    res = _approve_if_needed(domain.verify_match_result(m["id"]))
    assert res["status"] == "succeeded", res
    m = store.get(m["id"])
    assert m["status"] == "completed" and m["result_verified_by"] == "human"
    assert m["result_verified_at"] and m["completed_at"]
    ver = store.find("result_verification", match=m["id"])[0]
    assert ver["evidence"] == ev and ver["reviewer"] == "human" and ver["verified_at"]
    assert ver["team_a"] == m["team_a"] and ver["team_b"] == m["team_b"]
    assert (ver["score_a"], ver["score_b"]) == (3, 0)
    assert domain.calculate_impact()["data"]["matches_completed"] == 1
    # A match already marked verified cannot be verified again (fresh args).
    m2 = matches[1]
    ev2 = _scorecard(store, m2, 1, 1)
    domain.record_score(m2["id"], score_a=1, score_b=1, evidence_id=ev2)
    store.update(m2["id"], result_verified_by="human")
    assert _approve_if_needed(domain.verify_match_result(m2["id"]))["status"] == "blocked"


def test_official_score_rejects_unrelated_evidence(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    start = (date.today() - timedelta(days=10)).isoformat()
    domain.create_teams("t", ["A", "B", "C", "D"])
    m = domain.generate_fixtures("t", start, 2)["data"][0]
    # Evidence about a different match does not count.
    other = store.add("scorecard", text="unrelated fixture notes")["id"]
    res = domain.record_score(m["id"], score_a=1, score_b=0, evidence_id=other)
    assert res["status"] == "blocked" and "identify" in res["error"]
    # Simulated scores still need no evidence and never verify as official.
    res = domain.record_score(m["id"], score_a=1, score_b=0, simulated=True)
    assert res["status"] == "succeeded"
    assert _approve_if_needed(domain.verify_match_result(m["id"]))["status"] == "blocked"


# --- 4. Automatic resumption of waiting tasks ------------------------------------

def _waiting_task(store, agent="venue"):
    return store.add("task", agent=agent, objective="x", depends_on=[],
                     status="waiting", notes=[], attempts=1, summary="")


def _inbound_for(store, task_id, contact=None, **extra):
    """A correlated inbound reply for a task: requires a real reply_to link."""
    c = contact or _contact(store, f"r{task_id[-4:]}@example.org")
    out = store.add("interaction", direction="out", contact=c["id"], task=task_id,
                    subject="Availability request", simulated=True)["id"]
    return store.add("interaction", direction="in", source=c["email"], text="yes",
                     contact=c["id"], task=task_id, reply_to_interaction_id=out,
                     simulated=True, **extra)["id"]


def test_waiting_task_resumes_from_stored_reply(tmp_path):
    store, engine = fresh(tmp_path)
    task = _waiting_task(store)
    rid = _inbound_for(store, task["id"])
    engine._resume_waiting()                                  # e.g. worker restart
    assert store.get(task["id"])["status"] == "pending"
    assert store.get(rid)["consumed"] is True
    engine._resume_waiting()                                  # idempotent: no re-trigger
    assert store.get(task["id"])["status"] == "pending"


def test_reply_during_turn_blocks_waiting(tmp_path):
    store, engine = fresh(tmp_path)
    task = store.add("task", agent="venue", objective="x", depends_on=[],
                     status="running", notes=[], attempts=1, summary="")
    _inbound_for(store, task["id"])
    token = TASK.set(task["id"])
    try:
        core.submit_result("waiting", "sent, awaiting reply")
    finally:
        TASK.reset(token)
    t = store.get(task["id"])
    assert t["status"] == "pending" and "resuming" in t["summary"]


def test_waiting_accepted_when_no_unprocessed_reply(tmp_path):
    store, engine = fresh(tmp_path)
    task = _waiting_task(store)
    rid = _inbound_for(store, task["id"])
    store.update(rid, consumed=True)                          # agent already saw it
    engine._resume_waiting()
    assert store.get(task["id"])["status"] == "waiting"
    token = TASK.set(task["id"])
    try:
        core.submit_result("waiting", "still waiting")
    finally:
        TASK.reset(token)
    assert store.get(task["id"])["status"] == "waiting"


def test_run_cycle_resumes_waiting_task(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    task = _waiting_task(store)
    _inbound_for(store, task["id"])

    async def noop(t):
        return None
    engine.work = noop                                       # isolate reconciliation
    asyncio.run(engine.run(max_rounds=2))
    assert store.get(task["id"])["status"] == "pending"


# --- 5. Qualification enforcement -----------------------------------------------

def test_football_officials_need_verified_qualifications(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    matches = _teams_fixtures(store)
    people = []
    for i, role in enumerate(("referee", "assistant_referee", "assistant_referee")):
        c = _contact(store, f"q{i}@example.org", category="umpire", name=f"Q{i}")
        people.append((c, role))
    for d in sorted({m["date"] for m in matches}):
        for c, role in people:
            _send_and_reply(store, engine, c["id"], domain.request_availability,
                            {"contact_id": c["id"], "on_date": d, "role": role, "tournament": "t"})
            domain.assign_shift(c["id"], d, role, _reply(store, c["id"]), tournament="t")
    derived = domain._derived_checks("t")
    assert derived["staffing"] != "verified"                  # unverified quals do not count
    for c, role in people:
        domain.record_staff_credential(c["id"], role, f"cert-{role}")
        _approve_if_needed(domain.verify_staff_qualification(c["id"], role))
    assert domain._derived_checks("t")["staffing"] == "verified"


def test_verify_qualification_requires_credential(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    c = _contact(store, "nocert@example.org", category="umpire")
    # No credential on file: the human verification is refused.
    res = _approve_if_needed(domain.verify_staff_qualification(c["id"], "referee"))
    assert res["status"] == "blocked" and "credential" in res["error"]
    domain.record_staff_credential(c["id"], "referee", "AIFF-12345")
    res = _approve_if_needed(domain.verify_staff_qualification(c["id"], "referee"))
    assert res["status"] == "succeeded"
    p = store.get(c["id"])
    assert p["qualification_evidence"] and "referee" in p["qualified_roles"]
    cred = store.get(p["qualification_evidence"])
    assert cred["verified"] and cred["verified_by"] == "human" and cred["document"] == "AIFF-12345"
    # A credential for a different role does not verify this one.
    c2 = _contact(store, "other@example.org", category="umpire")
    domain.record_staff_credential(c2["id"], "assistant_referee", "cert-x")
    res = _approve_if_needed(domain.verify_staff_qualification(c2["id"], "referee"))
    assert res["status"] == "blocked"


# --- 6. Financial idempotency, second pass -------------------------------------

def test_same_obligation_different_label_single_commitment(tmp_path):
    store, engine = fresh(tmp_path)
    vid, _ = _venue_quoted(store, engine, amount=12000, on_date="2027-01-10")
    booking = _approve_if_needed(domain.confirm_booking(vid, "2027-01-10", 12000))
    assert booking["status"] == "succeeded"
    assert len(store.find("commitment")) == 1
    # A manual entry with no obligation record cannot touch the committed money.
    res = _approve_if_needed(domain.record_commitment("ground rental fee", 12000))
    assert res["status"] == "blocked"
    assert len(store.find("commitment")) == 1
    assert domain._money()["committed"] == 12000
    # And linking to the booking explicitly is a no-op, not a second commitment.
    res = _approve_if_needed(domain.record_commitment(
        "anything", 12000, source_type="booking", source_id=booking["data"]["id"]))
    assert res["status"] == "succeeded" and len(store.find("commitment")) == 1


def test_commitment_requires_real_source_record(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    domain.create_budget("all", 50000)
    # source_type without source_id, and source_id without source_type, are refused.
    assert _approve_if_needed(domain.record_commitment("x", 100, source_type="booking"))["status"] == "blocked"
    assert _approve_if_needed(domain.record_commitment("x", 100, source_id="booking-nope"))["status"] == "blocked"
    # A source_id that does not resolve to a stored record is refused.
    res = _approve_if_needed(domain.record_commitment(
        "x", 100, source_type="booking", source_id="booking-ghost"))
    assert res["status"] == "blocked"
    # A manual commitment with no obligation record is refused outright.
    assert _approve_if_needed(domain.record_commitment("misc", 100))["status"] == "blocked"
    # Once a real obligation exists, committing against it works.
    ob = domain.create_obligation("misc", 100)["data"]["id"]
    assert _approve_if_needed(domain.record_commitment(
        "misc", 100, source_type="obligation", source_id=ob))["status"] == "succeeded"


def test_booking_commitment_atomic_with_booking(tmp_path):
    store, engine = fresh(tmp_path)
    vid, _ = _venue_quoted(store, engine)
    # Force the commitment write to fail after the booking id is chosen: the
    # booking must not survive without its commitment (or vice versa).
    orig = domain._commit
    def boom(*a, **kw):
        raise domain.Blocked("simulated crash")
    domain._commit = boom
    try:
        res = _approve_if_needed(domain.confirm_booking(vid, "2027-01-10", 5000))
    finally:
        domain._commit = orig
    assert res["status"] == "blocked"
    assert not store.find("booking") and not store.find("commitment")


# --- 7. Task completion: scoping and stale evidence ----------------------------

def test_venue_done_scoped_to_tournament(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _teams_fixtures(store, "t")
    _teams_fixtures(store, "t2")
    # Only tournament t has a confirmed booking.
    store.add("booking", venue="v", date="2027-01-06", amount=100,
              tournament="t", status="confirmed")
    task = store.add("task", agent="venue", objective="book venue for t2",
                     depends_on=[], status="running", notes=[], attempts=1, summary="")
    token = TASK.set(task["id"])
    try:
        core.submit_result("done", "ok")
    finally:
        TASK.reset(token)
    t = store.get(task["id"])
    assert t["status"] == "blocked" and "t2" in t["summary"]


def test_operations_done_rejects_stale_run_sheet(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _contact(store, "venue@example.org")
    _make_tournament(store, engine)
    sub = tmp_path / "s1"
    sub.mkdir()
    signed = _signed_off(sub)
    domain.create_run_sheet("t")
    # A material change after the run sheet was generated invalidates it.
    domain.record_incident("stray ball", tournament="t")
    _, task = _submit(signed, "operations")
    assert task["status"] == "blocked"


def test_workforce_done_blocked_without_matches(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _, task = _submit(store, "workforce")
    assert task["status"] == "blocked" and "no tournament" in task["summary"]


# --- 8. Availability evidence binding -------------------------------------------

def _availability(store, engine, contact_id, on_date, role, tournament="t"):
    _send_and_reply(store, engine, contact_id, domain.request_availability,
                    {"contact_id": contact_id, "on_date": on_date, "role": role,
                     "tournament": tournament})
    return _reply(store, contact_id)


def test_assign_shift_rejects_wrong_date_role_tournament(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _teams_fixtures(store)
    c = _contact(store, "w@example.org", category="umpire")
    d1 = sorted({m["date"] for m in store.find("match", tournament="t")})[0]
    d2 = sorted({m["date"] for m in store.find("match", tournament="t")})[1]
    ev = _availability(store, engine, c["id"], d1, "umpire")
    # Wrong date: the reply answers the d1 request, not d2.
    res = domain.assign_shift(c["id"], d2, "umpire", ev, tournament="t")
    assert res["status"] == "blocked" and "2027" in res["error"] or "date" in res["error"]
    # Wrong role.
    res = domain.assign_shift(c["id"], d1, "referee", ev, tournament="t")
    assert res["status"] == "blocked"
    # Wrong tournament: ask for t2, assign to t.
    ev2 = _availability(store, engine, c["id"], d1, "umpire", tournament="t2")
    res = domain.assign_shift(c["id"], d1, "umpire", ev2, tournament="t")
    assert res["status"] == "blocked"
    # The correct binding works, and one reply cannot be stretched across dates.
    assert domain.assign_shift(c["id"], d1, "umpire", ev, tournament="t")["status"] == "succeeded"
    assert domain.assign_shift(c["id"], d2, "umpire", ev, tournament="t")["status"] == "blocked"
    assert not store.find("assignment", date=d2)


# --- 9. Resumption ignores automatic and uncorrelated replies -------------------

def test_waiting_task_ignores_auto_and_uncorrelated_replies(tmp_path):
    store, engine = fresh(tmp_path)
    task = _waiting_task(store)
    c = _contact(store, "auto@example.org")
    out = store.add("interaction", direction="out", contact=c["id"], task=task["id"],
                    subject="Availability request", simulated=True)["id"]
    # Auto-reply (bounce / out-of-office) correlated to the task's outbound.
    store.add("interaction", direction="in", source=c["email"], text="auto reply",
              contact=c["id"], task=task["id"], reply_to_interaction_id=out,
              label="auto", simulated=True)
    engine._resume_waiting()
    assert store.get(task["id"])["status"] == "waiting"
    # Uncorrelated inbound (no reply_to) stored directly.
    store.add("interaction", direction="in", source=c["email"], text="hello?",
              contact=c["id"], task=task["id"], simulated=True)
    engine._resume_waiting()
    assert store.get(task["id"])["status"] == "waiting"
    # A reply correlated to ANOTHER task's outbound must not wake this one.
    other = _waiting_task(store, agent="workforce")
    out2 = store.add("interaction", direction="out", contact=c["id"], task=other["id"],
                     subject="x", simulated=True)["id"]
    store.add("interaction", direction="in", source=c["email"], text="yes",
              contact=c["id"], task=task["id"], reply_to_interaction_id=out2,
              simulated=True)
    engine._resume_waiting()
    assert store.get(task["id"])["status"] == "waiting"
    # A genuine correlated reply does resume it.
    rid = _inbound_for(store, task["id"], contact=c)
    engine._resume_waiting()
    assert store.get(task["id"])["status"] == "pending"
    assert store.get(rid)["consumed"] is True


# --- 10. Second-pass review fixes -------------------------------------------------

def test_manual_commitment_backed_by_obligation_record(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    domain.create_budget("all", 50000)
    # The obligation is declared independently BEFORE any money is committed.
    ob = domain.create_obligation("misc", 100)["data"]
    res = _approve_if_needed(domain.record_commitment(
        "misc", 100, source_type="obligation", source_id=ob["id"]))
    assert res["status"] == "succeeded"
    c = store.find("commitment")[0]
    assert c["label"] == "misc" and c["amount"] == 100
    assert c["source_type"] == "obligation" and c["source_id"] == ob["id"]
    assert store.get(c["source_id"]) == ob
    # Repeating the same obligation dedupes; it does not pile up commitments.
    _approve_if_needed(domain.record_commitment(
        "misc", 100, source_type="obligation", source_id=ob["id"]))
    assert len(store.find("commitment")) == 1 and len(store.find("obligation")) == 1
    # A genuinely different obligation is a separate commitment.
    ob2 = domain.create_obligation("other misc", 100)["data"]
    assert ob2["id"] != ob["id"]
    _approve_if_needed(domain.record_commitment(
        "other misc", 100, source_type="obligation", source_id=ob2["id"]))
    assert len(store.find("commitment")) == 2


def test_commitment_rejects_wrong_source_type(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    domain.create_budget("all", 50000)
    vid, _ = _venue_quoted(store, engine)
    booking = _approve_if_needed(domain.confirm_booking(vid, "2027-01-10", 5000))
    bid = booking["data"]["id"]
    # source_type must equal the linked record's actual kind.
    res = _approve_if_needed(domain.record_commitment(
        "x", 5000, source_type="order", source_id=bid))
    assert res["status"] == "blocked" and "booking" in res["error"]
    # A non-payable record kind is refused even when the type string matches.
    m = store.add("match", tournament="t", stage="Group A", team_a="A", team_b="B",
                  date="2027-01-01", slot=1)
    res = _approve_if_needed(domain.record_commitment(
        "x", 100, source_type="match", source_id=m["id"]))
    assert res["status"] == "blocked"
    assert len(store.find("commitment")) == 1      # only the booking's own


def test_done_blocked_when_no_records_exist(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    for agent in ("operations", "safety", "venue", "safeguarding"):
        _, task = _submit(store, agent)
        assert task["status"] == "blocked", (agent, task["status"])
    assert "booking" in store.find("task", agent="venue")[-1]["summary"]
    assert "participant" in store.find("task", agent="safeguarding")[-1]["summary"]


def test_verified_result_cannot_be_overwritten(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    start = (date.today() - timedelta(days=10)).isoformat()
    domain.create_teams("t", ["A", "B", "C", "D"])
    m = domain.generate_fixtures("t", start, 2)["data"][0]
    ev = _scorecard(store, m, 2, 1)
    domain.record_score(m["id"], score_a=2, score_b=1, evidence_id=ev)
    # Still pending: the score can be corrected freely before verification.
    ev2 = _scorecard(store, m, 3, 1)
    assert domain.record_score(m["id"], score_a=3, score_b=1, evidence_id=ev2)["status"] == "succeeded"
    assert _approve_if_needed(domain.verify_match_result(m["id"]))["status"] == "succeeded"
    assert store.get(m["id"])["status"] == "completed"
    # Once verified, official AND simulated overwrites are refused outright.
    res = domain.record_score(m["id"], score_a=1, score_b=0, evidence_id=ev)
    assert res["status"] == "blocked" and "verified" in res["error"]
    res = domain.record_score(m["id"], score_a=9, score_b=9, simulated=True)
    assert res["status"] == "blocked"
    m2 = store.get(m["id"])
    assert m2["status"] == "completed" and (m2["score_a"], m2["score_b"]) == (3, 1)
    assert domain.calculate_impact()["data"]["matches_completed"] == 1


def test_empty_evidence_record_rejected(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    start = (date.today() - timedelta(days=10)).isoformat()
    domain.create_teams("t", ["A", "B", "C", "D"])
    m = domain.generate_fixtures("t", start, 2)["data"][0]
    empty = store.add("scorecard")["id"]                    # record with no content
    res = domain.record_score(m["id"], score_a=1, score_b=0, evidence_id=empty)
    assert res["status"] == "blocked" and "content" in res["error"]
    # Verification re-checks the evidence too: swapped-in empty evidence fails.
    ev = _scorecard(store, m, 1, 0)
    domain.record_score(m["id"], score_a=1, score_b=0, evidence_id=ev)
    store.update(m["id"], score_evidence=empty)
    res = _approve_if_needed(domain.verify_match_result(m["id"]))
    assert res["status"] == "blocked" and "content" in res["error"]


def test_assign_shift_validates_match_link(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    matches = _teams_fixtures(store)
    _teams_fixtures(store, "t2")
    c = _contact(store, "s@example.org", category="umpire")
    d1 = sorted({m["date"] for m in matches})[0]
    d2 = sorted({m["date"] for m in matches})[1]
    m1 = next(m for m in matches if m["date"] == d1)
    m2 = next(m for m in matches if m["date"] == d2)
    other = store.find("match", tournament="t2")[0]
    ev = _availability(store, engine, c["id"], d1, "referee")
    # A match from another tournament cannot be covered by this reply.
    res = domain.assign_shift(c["id"], d1, "referee", ev, tournament="t", match_id=other["id"])
    assert res["status"] == "blocked" and "tournament" in res["error"]
    # The match must be played on the shift date.
    res = domain.assign_shift(c["id"], d1, "referee", ev, tournament="t", match_id=m2["id"])
    assert res["status"] == "blocked"
    # The role must actually be required by that match.
    res = domain.assign_shift(c["id"], d1, "umpire", ev, tournament="t", match_id=m1["id"])
    assert res["status"] == "blocked"
    # The correct binding works.
    assert domain.assign_shift(c["id"], d1, "referee", ev, tournament="t",
                               match_id=m1["id"])["status"] == "succeeded"


# --- 11. Audit fixes: exact-match evidence, verified impact, obligation-linked
#     commitments and per-agent completion validation -------------------------

def _past_matches(store, tournament="t"):
    start = (date.today() - timedelta(days=10)).isoformat()
    domain.create_teams(tournament, ["A", "B", "C", "D"])
    return domain.generate_fixtures(tournament, start, 2)["data"]


def test_result_evidence_requires_both_teams_and_score(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    m = _past_matches(store)[0]
    # A bare score like '2-1' could belong to any fixture: rejected.
    only_score = store.add("scorecard", text="final score 2-1")["id"]
    res = domain.record_score(m["id"], score_a=2, score_b=1, evidence_id=only_score)
    assert res["status"] == "blocked" and "both teams" in res["error"]
    # Both teams but no score: rejected.
    only_teams = store.add("scorecard", text=f"{m['team_a']} vs {m['team_b']} — great game")["id"]
    res = domain.record_score(m["id"], score_a=2, score_b=1, evidence_id=only_teams)
    assert res["status"] == "blocked"
    # The match id alone: rejected.
    only_id = store.add("scorecard", text=f"result for {m['id']}")["id"]
    res = domain.record_score(m["id"], score_a=2, score_b=1, evidence_id=only_id)
    assert res["status"] == "blocked"
    # Evidence for a DIFFERENT match's teams and score: rejected.
    other = store.add("scorecard", text="X 4 - 0 Y (scoreboard)")["id"]
    res = domain.record_score(m["id"], score_a=2, score_b=1, evidence_id=other)
    assert res["status"] == "blocked"
    # Both teams AND the exact score together: accepted.
    ev = _scorecard(store, m, 2, 1)
    assert domain.record_score(m["id"], score_a=2, score_b=1, evidence_id=ev)["status"] == "succeeded"


def test_impact_counts_only_human_verified_results(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    m1, m2 = _past_matches(store)[:2]
    # m1: full official flow ending in human verification.
    ev1 = _scorecard(store, m1, 2, 1)
    domain.record_score(m1["id"], score_a=2, score_b=1, evidence_id=ev1)
    _approve_if_needed(domain.verify_match_result(m1["id"]))
    # m2: marked completed without a stored verification record — must not count.
    ev2 = _scorecard(store, m2, 1, 0)
    domain.record_score(m2["id"], score_a=1, score_b=0, evidence_id=ev2)
    store.update(m2["id"], status="completed", completed_at="2020-01-01T00:00:00+00:00",
                 result_source="official", result_pending_verification=False)
    assert domain.calculate_impact()["data"]["matches_completed"] == 1
    # A stored result_verification record is what makes it count.
    store.add("result_verification", match=m2["id"], evidence=ev2, reviewer="human",
              verified_at="2020-01-01T00:00:00+00:00")
    assert domain.calculate_impact()["data"]["matches_completed"] == 2


def test_commitment_requires_preexisting_obligation(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    domain.create_budget("all", 50000)
    # No source at all: refused, and nothing is written.
    res = _approve_if_needed(domain.record_commitment("misc", 100))
    assert res["status"] == "blocked" and "obligation" in res["error"]
    assert not store.find("commitment") and not store.find("obligation")
    # The obligation is declared independently, then committed against its id.
    ob = domain.create_obligation("misc", 100)["data"]
    res = _approve_if_needed(domain.record_commitment(
        "misc", 100, source_type="obligation", source_id=ob["id"]))
    assert res["status"] == "succeeded"
    c = store.find("commitment")[0]
    assert c["source_type"] == "obligation" and c["source_id"] == ob["id"]
    # The same obligation can never be committed twice, even relabelled.
    res = _approve_if_needed(domain.record_commitment(
        "renamed", 100, source_type="obligation", source_id=ob["id"]))
    assert res["status"] == "succeeded" and len(store.find("commitment")) == 1
    # A different amount against the same obligation is refused.
    res = _approve_if_needed(domain.record_commitment(
        "misc", 150, source_type="obligation", source_id=ob["id"]))
    assert res["status"] == "blocked"
    # create_obligation is idempotent for an identical declaration.
    assert domain.create_obligation("misc", 100)["data"]["id"] == ob["id"]


def test_community_done_requires_organisations_and_outreach(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _, task = _submit(store, "community")
    assert task["status"] == "blocked"
    core.upsert_organisation("School", "school", "Pune")
    _, task = _submit(store, "community")
    assert task["status"] == "blocked"            # organisations alone are not outreach
    # An unrelated outbound email (venue contact, different task) does not count.
    unrelated = _contact(store, "v@example.org", category="venue")
    _approve_if_needed(core.send_email(unrelated["id"], "hi", "there"))
    _, task = _submit(store, "community")
    assert task["status"] == "blocked"
    # Outreach to the organisation's own contact category counts.
    c = _contact(store, "s@example.org", category="school")
    _approve_if_needed(core.send_email(c["id"], "hi", "there"))
    _, task = _submit(store, "community")
    assert task["status"] == "done"


def test_tournament_done_requires_teams_fixtures_clean_schedule(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _, task = _submit(store, "tournament")
    assert task["status"] == "blocked"
    domain.create_teams("t", ["A", "B", "C", "D"])
    _, task = _submit(store, "tournament", objective="fixtures for t")
    assert task["status"] == "blocked"            # teams but no fixtures yet
    domain.generate_fixtures("t", "2027-01-10", 2)
    _, task = _submit(store, "tournament", objective="fixtures for t")
    assert task["status"] == "done"
    # A schedule that makes one team play three times in a day cannot be done.
    for extra in store.find("match", tournament="t")[:3]:
        store.update(extra["id"], date="2027-01-10", team_a="A", team_b="B")
    _, task = _submit(store, "tournament", objective="fixtures for t")
    assert task["status"] == "blocked" and "conflict" in task["summary"]


def test_finance_done_requires_budget_and_reconciliation(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _, task = _submit(store, "finance")
    assert task["status"] == "blocked"            # no budget records
    domain.create_budget("all", 50000)
    _, task = _submit(store, "finance")
    assert task["status"] == "done"
    # An invoice that fails reconciliation blocks completion.
    inv = domain.record_invoice("S", 100)["data"]["id"]
    store.update(inv, matches=False)
    _, task = _submit(store, "finance")
    assert task["status"] == "blocked" and "reconciled" in task["summary"]
    store.update(inv, matches=True)
    _, task = _submit(store, "finance")
    assert task["status"] == "done"
    # Commitments beyond the budget also block: commit first, then shrink the line.
    ob = domain.create_obligation("big", 40000)["data"]["id"]
    _approve_if_needed(domain.record_commitment(
        "big", 40000, source_type="obligation", source_id=ob))
    _, task = _submit(store, "finance")
    assert task["status"] == "done"
    domain.create_budget("all", 10000)
    _, task = _submit(store, "finance")
    assert task["status"] == "blocked"


def test_procurement_done_scoped_to_task(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    domain.create_budget("all", 50000)
    _, task = _submit(store, "procurement", objective="research suppliers")
    assert task["status"] == "blocked"            # nothing on file at all
    core.upsert_organisation("Supplier Co", "supplier", "Pune")
    _, task = _submit(store, "procurement", objective="research suppliers")
    assert task["status"] == "done"               # research does not need orders
    # A task that calls for a purchase needs an actual order record.
    _, task = _submit(store, "procurement", objective="order kit for the tournament")
    assert task["status"] == "blocked"
    order = _approve_if_needed(domain.place_order("S", "kit", 100))
    assert order["status"] == "succeeded"
    _, task = _submit(store, "procurement", objective="order kit for the tournament")
    assert task["status"] == "done"


def test_impact_done_requires_report_with_metrics(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _, task = _submit(store, "impact")
    assert task["status"] == "blocked"
    # Free text — even with numbers — is not a calculated metrics snapshot.
    store.add("report", title="r", text="8 teams played 15 matches, INR 0 received")
    _, task = _submit(store, "impact")
    assert task["status"] == "blocked"
    # generate_report embeds the real calculate_impact() snapshot.
    domain.generate_report("impact", "first reporting pass")
    rep = store.find("report", title="impact")[-1]
    assert rep["metrics"]["matches_completed"] == 0
    assert "remaining" in rep["metrics"]
    _, task = _submit(store, "impact")
    assert task["status"] == "done"


def test_community_outreach_must_link_to_organisation_or_task(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    core.upsert_organisation("School", "school", "Pune")
    # Outreach sent under a DIFFERENT task to an unrelated contact: not this task's work.
    other = store.add("task", agent="venue", objective="book a ground", depends_on=[],
                      status="running", notes=[], attempts=1, summary="")
    unrelated = _contact(store, "v@example.org", category="venue")
    token = TASK.set(other["id"])
    try:
        _approve_if_needed(core.send_email(unrelated["id"], "hi", "there"))
    finally:
        TASK.reset(token)
    _, task = _submit(store, "community", objective="invite schools")
    assert task["status"] == "blocked"
    # Outreach sent under THIS task id counts as its own work.
    token = TASK.set(task["id"])
    try:
        _approve_if_needed(core.send_email(unrelated["id"], "hi again", "there"))
    finally:
        TASK.reset(token)
    token = TASK.set(task["id"])
    try:
        core.submit_result("done", "outreach done")
    finally:
        TASK.reset(token)
    assert store.get(task["id"])["status"] == "done"


def test_procurement_order_must_belong_to_task(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    domain.create_budget("all", 50000)
    # An order placed under a different task does not satisfy this one.
    other = store.add("task", agent="procurement", objective="old purchase", depends_on=[],
                      status="done", notes=[], attempts=1, summary="")
    token = TASK.set(other["id"])
    try:
        res = _approve_if_needed(domain.place_order("S", "kit", 100))
    finally:
        TASK.reset(token)
    assert res["status"] == "succeeded"
    _, task = _submit(store, "procurement", objective="order more kit")
    assert task["status"] == "blocked"
    # An order placed under THIS task does.
    token = TASK.set(task["id"])
    try:
        _approve_if_needed(domain.place_order("S", "balls", 50))
        core.submit_result("done", "ordered")
    finally:
        TASK.reset(token)
    assert store.get(task["id"])["status"] == "done"


def test_sponsorship_done_needs_prospect_and_outreach(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _, task = _submit(store, "sponsorship")
    assert task["status"] == "blocked"            # no prospects at all
    c = _contact(store, "s@x.org", category="sponsor")
    sp = domain.save_sponsor("S", c["id"], "fit")["data"]["id"]
    _, task = _submit(store, "sponsorship")
    assert task["status"] == "blocked"            # prospect but no outreach
    _approve_if_needed(domain.submit_application(sp, "Please support us"))
    token = TASK.set(task["id"])
    try:
        core.submit_result("done", "proposal sent")
    finally:
        TASK.reset(token)
    assert store.get(task["id"])["status"] == "done"


# --- 10. Canonical tournament identity -----------------------------------------

def test_tournament_scoped_records_use_canonical_identity(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    domain.create_teams("Canonical Cup", ["A", "B", "C", "D"])
    matches = domain.generate_fixtures("Canonical Cup", "2027-02-01", 2)["data"]
    match_date = sorted({m["date"] for m in matches})[0]
    venue = _contact(store, "venue@example.org")
    vid = domain.save_venue("Ground", venue["id"])["data"]["id"]
    _send_and_reply(store, engine, venue["id"], domain.request_quote,
                    {"venue_id": vid, "on_date": match_date})
    domain.record_venue_quote(vid, 5000, _reply(store, venue["id"]))
    domain.create_budget("all", 50000)
    booking = _approve_if_needed(domain.confirm_booking(
        vid, match_date, 5000, tournament="wrong free-text label"))
    assert booking["status"] == "succeeded", booking
    rec = booking["data"]
    tournament = store.find("tournament", name="Canonical Cup")[0]
    assert rec["tournament"] == "Canonical Cup"
    assert rec["tournament_id"] == tournament["id"]
    assert not store.find("booking", tournament="wrong free-text label")


# --- 11. Safety pending verification raises the human gate ---------------------

def test_pending_safety_check_raises_verify_approval(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _make_tournament(store, engine)
    res = domain.update_safety_check("t", "risk_assessment", "pending_verification", "draft ready")
    assert res["status"] == "succeeded", res
    approvals = store.find("approval", tool="verify_safety_check", decision="pending")
    assert approvals and approvals[0]["args"]["check"] == "risk_assessment"
    decided = policy.decide(approvals[0]["id"], True)
    assert decided["status"] == "succeeded", decided
    assert store.find("safety", check="risk_assessment")[0]["status"] == "verified"


def test_reapproval_reexecutes_when_prior_run_was_unauthenticated(tmp_path):
    """A check verified via approval, re-opened and approved again must really
    re-run verify_safety_check — even when the stored action was authorised by
    a live approval (authorised_by=None) rather than a decide() nonce."""
    store, engine = fresh(tmp_path)
    _programme(store)
    _make_tournament(store, engine)
    domain.update_safety_check("t", "weather", "pending_verification", "forecast")
    a1 = store.find("approval", tool="verify_safety_check", decision="pending")[0]
    policy.decide(a1["id"], True)
    assert store.find("safety", check="weather")[0]["status"] == "verified"

    # Legacy/live-approval executions carry no nonce: simulate that row state.
    action = [a for a in store.find("action")
              if isinstance(((a.get("result") or {}).get("data") or {}), dict)
              and ((a.get("result") or {}).get("data") or {}).get("check") == "weather"]
    assert action
    store.update(action[0]["id"], authorised_by=None)

    # Re-open the check: the decided approval is superseded and a fresh one raised.
    domain.update_safety_check("t", "weather", "pending_verification", "forecast refreshed")
    assert store.find("safety", check="weather")[0]["status"] == "pending_verification"
    a2 = [a for a in store.find("approval", tool="verify_safety_check", decision="pending")
          if a["args"]["check"] == "weather"]
    assert a2, "re-opening a verified check must raise a fresh approval"
    policy.decide(a2[0]["id"], True)
    assert store.find("safety", check="weather")[0]["status"] == "verified"
    verifies = [e for e in store.find("audit")
                if e.get("tool") == "verify_safety_check"
                and (e.get("args") or {}).get("check") == "weather"]
    assert len(verifies) == 2, "the second approval must re-execute, not replay"


# --- 12. Operational cancellation path ------------------------------------------

def test_operational_staff_cancellation_reopens_workforce(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    matches, _, _ = _make_tournament(store, engine)
    d = sorted({m["date"] for m in matches})[0]
    ref = store.find("contact", email="off0@example.org")[0]
    assignment = store.find("assignment", contact=ref["id"], date=d, role="referee")[0]
    workforce = store.add("task", agent="workforce", objective="staff the tournament",
                          depends_on=[], status="waiting", notes=[], attempts=1, summary="")
    store.add("event", source="operator", event_type="operational",
              action="staff_cancellation",
              payload={"contact_id": ref["id"], "role": "referee", "date": d,
                       "tournament": "t", "reason": "official unavailable"},
              text="Official cancelled", task="", handled=False, simulated=True)
    engine.route()
    assert store.get(assignment["id"])["status"] == "cancelled"
    task = store.get(workforce["id"])
    assert task["status"] == "pending"
    assert any("Operational cancellation" in n for n in task["notes"])
    matrix = domain.staffing_matrix("t")
    assert matrix["status"] == "succeeded"
    assert any(d in g for g in matrix["data"]["gaps"])
    assert not store.find("event", handled=False)


def test_simulated_replies_correlate_to_exact_request(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _teams_fixtures(store)
    c = _contact(store, "multi@example.org", category="umpire")
    d1 = sorted({m["date"] for m in store.find("match", tournament="t")})[0]
    ref = _approve_if_needed(domain.request_availability(
        c["id"], d1, "referee", tournament="t"))
    ar = _approve_if_needed(domain.request_availability(
        c["id"], d1, "assistant_referee", tournament="t"))
    assert ref["status"] == ar["status"] == "succeeded"
    engine.route()
    replies = store.find("interaction", direction="in", contact=c["id"])
    assert {r["reply_to_interaction_id"] for r in replies} == {
        ref["data"]["id"], ar["data"]["id"]}
