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
from sportlaunch.runtime import RT, TASK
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
    start = (date.today() + timedelta(days=10)).isoformat()
    domain.create_teams(tournament, ["A", "B", "C", "D"])
    return domain.generate_fixtures(tournament, start, 2)["data"]


def _submit(store, agent, status="done", summary="ok"):
    """Call submit_result as `agent` inside a real task context."""
    task = store.add("task", agent=agent, objective="x", depends_on=[],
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

    # Re-recording the same obligation by label does not add money.
    res = _approve_if_needed(domain.record_commitment("venue Ground 2027-01-10", 5000))
    assert res["status"] == "succeeded"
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

    # A plain repeated manual commitment is also idempotent.
    _approve_if_needed(domain.record_commitment("misc", 100))
    _approve_if_needed(domain.record_commitment("misc", 100))
    assert len([c for c in store.find("commitment") if c["label"] == "misc"]) == 1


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
    _send_and_reply(store, engine, c["id"], domain.request_availability,
                    {"contact_id": c["id"], "on_date": matches[0]["date"], "role": "referee"})
    _approve_if_needed(domain.verify_staff_qualification(c["id"], "referee"))
    for d in sorted({m["date"] for m in matches}):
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


def test_safeguarding_done_requires_approved_participants(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    g = store.add("contact", name="P", category="guardian", email="g@x.org",
                  role="guardian", opted_out=False)
    p = domain.register_participant("Kid", "2013-01-01", "A", g["id"], "t")
    # register_participant needs teams; fall back to a bare record if blocked
    if p["status"] != "succeeded":
        p = store.add("participant", name="Kid", dob="2013-01-01", team="A",
                      tournament="t", guardian=g["id"], consent="missing", approved=False)
    else:
        p = p["data"]
    _, task = _submit(store, "safeguarding")
    assert task["status"] == "blocked"
    store.update(p["id"], approved=True)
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


def test_past_match_records_official_completion(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    start = (date.today() - timedelta(days=10)).isoformat()
    domain.create_teams("t", ["A", "B", "C", "D"])
    matches = domain.generate_fixtures("t", start, 2)["data"]
    m = matches[0]
    res = domain.record_score(m["id"], score_a=3, score_b=0, source="scoreboard")
    assert res["status"] == "succeeded"
    m = store.get(m["id"])
    assert m["status"] == "completed" and m["result_source"] == "official"
    assert m["completed_at"] and m["score_source"] == "scoreboard"
    assert domain.calculate_impact()["data"]["matches_completed"] == 1


# --- 4. Automatic resumption of waiting tasks ------------------------------------

def _waiting_task(store, agent="venue"):
    return store.add("task", agent=agent, objective="x", depends_on=[],
                     status="waiting", notes=[], attempts=1, summary="")


def _inbound_for(store, task_id, contact=None):
    c = contact or _contact(store, f"r{task_id[-4:]}@example.org")
    return store.add("interaction", direction="in", source=c["email"], text="yes",
                     contact=c["id"], task=task_id, simulated=True)["id"]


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
        _send_and_reply(store, engine, c["id"], domain.request_availability,
                        {"contact_id": c["id"], "on_date": matches[0]["date"], "role": role})
        people.append((c, role))
    for d in sorted({m["date"] for m in matches}):
        for c, role in people:
            domain.assign_shift(c["id"], d, role, _reply(store, c["id"]), tournament="t")
    derived = domain._derived_checks("t")
    assert derived["staffing"] != "verified"                  # unverified quals do not count
    for c, role in people:
        _approve_if_needed(domain.verify_staff_qualification(c["id"], role))
    assert domain._derived_checks("t")["staffing"] == "verified"
