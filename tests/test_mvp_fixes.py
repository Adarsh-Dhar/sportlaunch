"""Regression tests for the MVP correctness and safety fixes.

Reuses the fixtures/helpers in test_offline.py. Every test verifies stored
records and that invalid operations are actually blocked — not just envelopes.
"""
from datetime import date, timedelta

import test_offline as T
from sportlaunch import policy
from sportlaunch.runtime import AGENT, RT
from sportlaunch.tools import core, domain

fresh = T.fresh
_contact = T._contact
_inbound = T._inbound
_reply = T._reply
_outbound = T._outbound
_approve_if_needed = T._approve_if_needed
_send_and_reply = T._send_and_reply
_make_tournament = T._make_tournament
_verify_all = T._verify_all
_signed_off = T._signed_off


def _programme(store, budget=100000):
    store.add("programme", goal="g", budget=budget, mode="demo")


def _guardian(store, email="guardian@example.org"):
    return store.add("contact", name="Parent", category="guardian", email=email,
                     role="guardian", opted_out=False)


def _teams_fixtures(store, tournament="t", start=None):
    start = start or (date.today() + timedelta(days=5)).isoformat()
    domain.create_teams(tournament, ["A", "B", "C", "D"])
    return domain.generate_fixtures(tournament, start, 2)["data"]


# --- Safeguarding ------------------------------------------------------------

def _send_guardian(store, engine, guardian_id):
    """Guardian outreach is restricted to the safeguarding agent context."""
    token = AGENT.set("safeguarding")
    try:
        return _send_and_reply(store, engine, guardian_id, domain.send_guardian_form,
                               {"guardian_contact_id": guardian_id, "message": "consent?"})
    finally:
        AGENT.reset(token)


def test_safeguarding_full_approval_path(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _teams_fixtures(store)
    guardian = _guardian(store)
    child = domain.register_participant("Kid", "2013-01-01", "A", guardian["id"], "t")["data"]["id"]

    # Registration validation: team must belong to the tournament, guardian must
    # be an adult guardian contact.
    assert domain.register_participant("X", "2013-01-01", "ZZZ", guardian["id"], "t")["status"] == "blocked"
    rep = _contact(store, "rep@example.org")
    assert domain.register_participant("Y", "2013-01-01", "A", rep["id"], "t")["status"] == "blocked"

    # Age check persists eligibility against the first match date.
    res = domain.check_age(child)
    assert res["data"]["eligible"] is True
    p = store.get(child)
    assert p["age_check"]["eligible"] and p["age_check"]["on_date"] == res["data"]["on_date"]

    # Approval is refused at every missing step.
    assert _approve_if_needed(domain.approve_participant(child))["status"] == "blocked"   # no DOB verification
    _approve_if_needed(domain.verify_participant_age(child, "birth certificate sighted"))
    assert _approve_if_needed(domain.approve_participant(child))["status"] == "blocked"   # no consent

    _send_guardian(store, engine, guardian["id"])
    consent_reply = _reply(store, guardian["id"])
    domain.record_consent(child, consent_reply)
    assert _approve_if_needed(domain.approve_participant(child))["status"] == "blocked"   # consent not verified
    _approve_if_needed(domain.verify_guardian_consent(child, consent_reply))
    # Eligibility must be checked on every match date, not just the first.
    for day in sorted({m["date"] for m in store.find("match", tournament="t") if m.get("date")}):
        domain.check_age(child, on_date=day)
    ok = _approve_if_needed(domain.approve_participant(child))
    assert ok["status"] == "succeeded"
    assert store.get(child)["approved"] is True


def test_safeguarding_over_age_and_wrong_guardian(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _teams_fixtures(store)
    guardian = _guardian(store)
    other = _guardian(store, "other-guardian@example.org")
    grown = domain.register_participant("Veteran", "2005-06-01", "A", guardian["id"], "t")["data"]["id"]
    assert domain.check_age(grown)["data"]["eligible"] is False
    _approve_if_needed(domain.verify_participant_age(grown, "passport"))
    _send_guardian(store, engine, guardian["id"])
    reply = _reply(store, guardian["id"])
    domain.record_consent(grown, reply)
    _approve_if_needed(domain.verify_guardian_consent(grown, reply))
    assert _approve_if_needed(domain.approve_participant(grown))["status"] == "blocked"   # over age

    # A reply from a different guardian must not verify this child's consent.
    child = domain.register_participant("Kid", "2013-01-01", "B", guardian["id"], "t")["data"]["id"]
    _send_guardian(store, engine, other["id"])
    wrong = _reply(store, other["id"])
    assert _approve_if_needed(domain.verify_guardian_consent(child, wrong))["status"] == "blocked"


def test_safeguarding_cross_tournament_blocked(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _teams_fixtures(store, "t")
    _teams_fixtures(store, "t2")
    guardian = _guardian(store)
    p1 = domain.register_participant("Kid", "2013-01-01", "A", guardian["id"], "t2")["data"]["id"]
    domain.check_age(p1)
    _approve_if_needed(domain.verify_participant_age(p1, "birth certificate"))
    _send_guardian(store, engine, guardian["id"])
    reply = _reply(store, guardian["id"])
    domain.record_consent(p1, reply)
    _approve_if_needed(domain.verify_guardian_consent(p1, reply))
    # Fully cleared for t2, but cannot be approved for tournament t.
    res = _approve_if_needed(domain.approve_participant(p1, tournament="t"))
    assert res["status"] == "blocked"
    # And t2's safeguarding view does not see t's participants.
    assert domain._derived_checks("t")["safeguarding_clearance"] == "not_applicable"


# --- Evidence integrity --------------------------------------------------------

def test_evidence_rejects_uncorrelated_and_wrong_sender(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    venue = _contact(store, "venue@example.org")
    domain.create_budget("all", 50000)
    vid = domain.save_venue("Ground", venue["id"])["data"]["id"]
    _send_and_reply(store, engine, venue["id"], domain.request_quote,
                    {"venue_id": vid, "on_date": "2027-01-10"})
    good = _reply(store, venue["id"])

    # Reply with no correlation to any outgoing request.
    orphan = store.add("interaction", direction="in", source=venue["email"], text="hi",
                       contact=venue["id"], simulated=True)["id"]
    assert domain.record_venue_quote(vid, 5000, orphan)["status"] == "blocked"

    # Right contact id but the sender address does not match the CRM email.
    forged = store.add("interaction", direction="in", source="attacker@evil.org", text="hi",
                       contact=venue["id"], reply_to_interaction_id=
                       _outbound(store, venue["id"])[-1]["id"], simulated=True)["id"]
    res = domain.record_venue_quote(vid, 5000, forged)
    assert res["status"] == "blocked" and "sender" in res["error"]

    # A reply to a different request is not evidence for this quote.
    other = _contact(store, "other@example.org", name="Other", category="venue")
    _send_and_reply(store, engine, other["id"], domain.request_quote,
                    {"venue_id": domain.save_venue("Other Ground", other["id"])["data"]["id"],
                     "on_date": "2027-01-11"})
    wrong_request = store.add("interaction", direction="in", source=venue["email"],
                              text="sure", contact=venue["id"],
                              reply_to_interaction_id=_outbound(store, other["id"])[-1]["id"],
                              simulated=True)["id"]
    res = domain.record_venue_quote(vid, 5000, wrong_request)
    assert res["status"] == "blocked"

    # The genuine reply works.
    assert domain.record_venue_quote(vid, 5000, good)["status"] == "succeeded"


# --- Medical coverage -----------------------------------------------------------

def _one_medical_day(store, engine):
    """Quote + confirmed booking + credentials for exactly one match date."""
    matches, medic, _ = _make_tournament(store, engine)
    d = sorted({m["date"] for m in matches})[0]
    _send_and_reply(store, engine, medic["id"], domain.request_medical_quote,
                    {"contact_id": medic["id"], "on_date": d})
    evid = _reply(store, medic["id"])
    domain.record_medical_quote(medic["id"], d, 3000, evid, tournament="t")
    booking = _approve_if_needed(domain.record_medical_booking(
        medic["id"], d, "first aid team", evid, tournament="t"))
    return matches, medic, d, booking["data"]["id"]


def test_medical_expired_credentials_block_coverage(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _contact(store, "venue@example.org")
    matches, medic, d, booking_id = _one_medical_day(store, engine)
    domain.record_medical_credentials(booking_id, "certs", _reply(store, medic["id"]),
                                      expires_at="2020-01-01")
    assert _approve_if_needed(domain.verify_medical_credentials(booking_id))["status"] == "blocked"
    cov = domain.check_medical_coverage("t")["data"]
    assert cov["covered"] is False
    assert any("expired" in r for g in cov["gaps"] for r in g["reasons"])


def test_medical_coverage_reasons(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _contact(store, "venue@example.org")
    matches, medic, d, booking_id = _one_medical_day(store, engine)
    cov = domain.check_medical_coverage("t")["data"]
    # Only one date covered; every other date reports why.
    assert cov["covered"] is False
    uncovered = [g for g in cov["gaps"] if g["date"] != d]
    assert uncovered and all(g["reasons"] for g in uncovered)
    # The covered date still lacks human-verified credentials.
    covered_gap = [g for g in cov["gaps"] if g["date"] == d]
    assert covered_gap and any("credentials" in r for r in covered_gap[0]["reasons"])

    # Credentials attached but not yet human-verified -> still a gap.
    domain.record_medical_credentials(booking_id, "certs", _reply(store, medic["id"]),
                                      expires_at="2099-01-01")
    cov = domain.check_medical_coverage("t")["data"]
    assert any("unverified" in r or "human" in r
               for g in cov["gaps"] if g["date"] == d for r in g["reasons"])

    _approve_if_needed(domain.verify_medical_credentials(booking_id))
    cov = domain.check_medical_coverage("t")["data"]
    assert d not in {g["date"] for g in cov["gaps"]}


def test_medical_wrong_tournament_and_date(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _contact(store, "venue@example.org")
    matches, medic, d, booking_id = _one_medical_day(store, engine)
    domain.record_medical_credentials(booking_id, "certs", _reply(store, medic["id"]))
    _approve_if_needed(domain.verify_medical_credentials(booking_id))
    # A booking for another tournament must not satisfy this one.
    _send_and_reply(store, engine, medic["id"], domain.request_medical_quote,
                    {"contact_id": medic["id"], "on_date": d})
    evid = _reply(store, medic["id"])
    domain.record_medical_quote(medic["id"], d, 3000, evid, tournament="t2")
    other = _approve_if_needed(domain.record_medical_booking(
        medic["id"], d, "first aid team", evid, tournament="t2"))
    assert other["status"] == "succeeded"
    # t's own verified booking still covers d; t2's booking does not leak across.
    cov_t = domain.check_medical_coverage("t")["data"]
    assert d not in {g["date"] for g in cov_t["gaps"]}
    cov_t2 = domain.check_medical_coverage("t2")["data"]
    assert cov_t2["covered"] is False


# --- Staffing -------------------------------------------------------------------

def _staffed(store, engine):
    _programme(store)
    matches = _teams_fixtures(store)
    officials = []
    for i, role in enumerate(("referee", "assistant_referee", "assistant_referee")):
        c = _contact(store, f"off{i}@example.org", category="umpire", name=f"Off{i}")
        domain.record_staff_credential(c["id"], role, f"cert-{role}-{i}")
        _approve_if_needed(domain.verify_staff_qualification(c["id"], role))
        officials.append((c, role))
    for d in sorted({m["date"] for m in matches}):
        for c, role in officials:
            _send_and_reply(store, engine, c["id"], domain.request_availability,
                            {"contact_id": c["id"], "on_date": d, "role": role, "tournament": "t"})
            domain.assign_shift(c["id"], d, role, _reply(store, c["id"]), tournament="t")
    return matches, officials


def test_staffing_roles_not_headcount(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    matches = _teams_fixtures(store)
    # Three umpires but no referee/assistant roles: roles are not interchangeable.
    people = []
    for i in range(3):
        c = _contact(store, f"u{i}@example.org", category="umpire", name=f"U{i}")
        _send_and_reply(store, engine, c["id"], domain.request_availability,
                        {"contact_id": c["id"], "on_date": matches[0]["date"], "role": "umpire",
                         "tournament": "t"})
        people.append(c)
    d = matches[0]["date"]
    for c in people:
        domain.assign_shift(c["id"], d, "umpire", _reply(store, c["id"]), tournament="t")
    gaps = domain._derived_checks("t")["staffing_gaps"]
    assert any("missing" in g and ("referee" in g or "assistant" in g) for g in gaps)


def test_staffing_cancelled_and_detailed_gaps(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    matches, officials = _staffed(store, engine)
    assert domain._derived_checks("t")["staffing"] == "verified"
    # Cancel one assistant on one date -> a detailed per-role gap appears.
    target = next(a for a in store.find("assignment", tournament="t")
                  if a["role"] == "assistant_referee")
    domain.cancel_assignment(target["id"], "ill")
    derived = domain._derived_checks("t")
    assert derived["staffing"] != "verified"
    assert any("missing 1 assistant_referee" in g for g in derived["staffing_gaps"])


def test_staffing_simultaneous_conflict(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    matches, officials = _staffed(store, engine)
    ref = officials[0][0]
    d = matches[0]["date"]
    # A second match at the same date+slot forces a real simultaneity conflict.
    twin = store.add("match", tournament="t", stage="Extra", team_a="A", team_b="B",
                     date=d, slot=matches[0]["slot"], required_roles={"referee": 1})
    # A fresh availability reply bound to this exact date/role/tournament.
    _send_and_reply(store, engine, ref["id"], domain.request_availability,
                    {"contact_id": ref["id"], "on_date": d, "role": "referee", "tournament": "t"})
    ev = _reply(store, ref["id"])
    domain.assign_shift(ref["id"], d, "referee", ev, tournament="t", match_id=matches[0]["id"])
    domain.assign_shift(ref["id"], d, "referee", ev, tournament="t", match_id=twin["id"])
    gaps = domain._derived_checks("t")["staffing_gaps"]
    assert any("simultaneous" in g for g in gaps)


# --- Weather ---------------------------------------------------------------------

def _weather_store(store, engine):
    _programme(store)
    _teams_fixtures(store)
    return sorted({m["date"] for m in store.find("match", tournament="t")})


def test_weather_per_date_independence_and_beyond_forecast(tmp_path):
    store, engine = fresh(tmp_path)
    dates = _weather_store(store, engine)
    domain.record_weather_check("t", "Pune")
    ok, _ = domain._weather_ok("t")
    assert ok
    # A stale latest forecast on ONE date fails even though others are fresh.
    w = store.find("weather_check", tournament="t", on_date=dates[0])[-1]
    store.update(w["id"], retrieved_at="2020-01-01T00:00:00+00:00")
    ok, why = domain._weather_ok("t")
    assert not ok and dates[0] in why


def test_weather_beyond_forecast_and_missing_data(tmp_path):
    store, engine = fresh(tmp_path)
    dates = _weather_store(store, engine)
    domain.record_weather_check("t", "Pune")
    # Latest record for one date says beyond the forecast window.
    w = store.find("weather_check", tournament="t", on_date=dates[-1])[-1]
    store.update(w["id"], beyond_forecast=True)
    ok, why = domain._weather_ok("t")
    assert not ok and "forecast window" in why
    store.update(w["id"], beyond_forecast=False)
    # Forecast data missing for that date.
    store.update(w["id"], forecast={"date": "1999-01-01", "alerts": [], "source": "x"})
    ok, why = domain._weather_ok("t")
    assert not ok


def test_weather_alert_needs_human_decision(tmp_path):
    store, engine = fresh(tmp_path)
    dates = _weather_store(store, engine)
    domain.record_weather_check("t", "Pune")
    w = store.find("weather_check", tournament="t", on_date=dates[0])[-1]
    store.update(w["id"], forecast={"date": dates[0], "alerts": ["rain_risk"],
                                    "source": "simulator", "simulated": True})
    ok, why = domain._weather_ok("t")
    assert not ok and "mitigation" in why
    _approve_if_needed(domain.record_weather_decision(
        "t", dates[0], "mitigate", "cover and delay start"))
    ok, _ = domain._weather_ok("t")
    assert ok


def test_weather_simulated_rejected_in_live_mode(tmp_path):
    store, engine = fresh(tmp_path)
    _weather_store(store, engine)
    domain.record_weather_check("t", "Pune")
    RT.adapter.simulated = False                     # pretend live programme
    try:
        ok, why = domain._weather_ok("t")
        assert not ok and "simulated" in why
    finally:
        RT.adapter.simulated = True


# --- Sign-off invalidation ---------------------------------------------------------

def test_signoff_invalidated_by_each_evidence_category(tmp_path):
    def mutate(store, kind):
        if kind == "incident":
            domain.record_incident("x", tournament="t")
        elif kind == "weather":
            store.add("weather_check", tournament="t", on_date="2027-01-01",
                      retrieved_at="2027-01-01T00:00:00+00:00",
                      forecast={"date": "2027-01-01", "alerts": [], "source": "x"})
        elif kind == "venue_doc":
            store.add("venue_doc", tournament="t", name="d", verified=False)
        elif kind == "staffing":
            c = store.find("contact")[0]
            store.add("assignment", contact=c["id"], date="2027-01-01", role="referee",
                      tournament="t", status="assigned", evidence="x")
        elif kind == "participant":
            g = _guardian(store, f"g{kind}@example.org")
            domain.register_participant("Kid", "2013-01-01", "A", g["id"], "t")
        elif kind == "emergency":
            store.add("emergency_plan", tournament="t", location="x")
        elif kind == "medical":
            store.add("medical_quote", tournament="t", provider="p", on_date="2027-01-01")

    for kind in ("incident", "weather", "venue_doc", "staffing", "participant",
                 "emergency", "medical"):
        sub = tmp_path / kind
        sub.mkdir()
        store = _signed_off(sub)
        mutate(store, kind)
        assert domain.create_run_sheet(
            "t", logical_operation_key=f"check-{kind}")["status"] == "blocked", kind


# --- Emergency contacts ------------------------------------------------------------

def _two_tournaments(store):
    _programme(store)
    for t, email in (("t1", "lead1@example.org"), ("t2", "lead2@example.org")):
        _teams_fixtures(store, t, start="2027-03-01")
        lead = _contact(store, email, name=f"Lead {t}")
        medic = _contact(store, f"medic-{t}@example.org", category="medical", name=f"Med {t}")
        domain.record_emergency_contacts(t, [
            {"name": "L", "role": "event_lead", "contact_id": lead["id"]},
            {"name": "F", "role": "first_aid", "contact_id": medic["id"]}])
        store._leads = getattr(store, "_leads", {})
        store._leads[t] = lead
    return store._leads


def test_emergency_lead_scoping_and_failure(tmp_path):
    store, engine = fresh(tmp_path)
    leads = _two_tournaments(store)
    domain.escalate_safety_incident("t1", "serious", "Gate", "injury")
    notes = store.find("notification")
    assert notes and all(n["to"] == leads["t1"]["email"] for n in notes)
    assert not any(n["to"] == leads["t2"]["email"] for n in notes)

    # A failed notification stays visible and is not counted as success.
    def boom(to, subject, body):
        raise RuntimeError("smtp down")
    RT.adapter.notify = boom
    try:
        domain.escalate_safety_incident("t1", "minor", "Gate", "second")
    finally:
        del RT.adapter.notify                      # restore the Simulator method
    inc = store.find("incident", description="second")[0]
    assert all(n["ok"] is False for n in inc["notifications"])
    assert store.find("alert", alert_kind="notify_failed")


# --- R2 recipient binding ---------------------------------------------------------

def test_r2_campaign_binds_real_recipients(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    venue_c = _contact(store, "venue@example.org")
    sponsor_c = _contact(store, "sponsor@example.org", category="sponsor", name="Sponsor")
    venue = domain.save_venue("Ground", venue_c["id"])["data"]["id"]
    sponsor = domain.save_sponsor("S", sponsor_c["id"], "fit")["data"]["id"]

    for call in (lambda: domain.request_quote(venue, "2027-01-10"),
                 lambda: domain.submit_application(sponsor, "proposal")):
        res = call()
        assert res["status"] == "needs_approval"
        a = store.find("approval", decision="pending")[-1]
        assert a["campaign"]["approved_recipients"], a["campaign"]

    quote_ap = [a for a in store.find("approval", decision="pending")
                if a["tool"] == "request_quote"][-1]
    assert quote_ap["campaign"]["approved_recipients"] == ["venue@example.org"]
    app_ap = [a for a in store.find("approval", decision="pending")
              if a["tool"] == "submit_application"][-1]
    assert app_ap["campaign"]["approved_recipients"] == ["sponsor@example.org"]


def test_r2_recipient_change_needs_new_approval(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    v1 = _contact(store, "v1@example.org")
    v2 = _contact(store, "v2@example.org", name="V2")
    venue = domain.save_venue("Ground", v1["id"])["data"]["id"]
    first = domain.request_quote(venue, "2027-01-10")
    assert first["status"] == "needs_approval"
    policy.decide(first["data"]["approval_id"], True)
    # The venue's contact changed after approval: the old approval must not be reused.
    store.update(venue, contact=v2["id"])
    second = domain.request_quote(venue, "2027-01-10")
    assert second["status"] == "needs_approval"
    a = store.find("approval", decision="pending")[-1]
    assert a["campaign"]["approved_recipients"] == ["v2@example.org"]


def test_r2_broadcast_stores_individual_recipients(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    a = _contact(store, "a@example.org")
    b = _contact(store, "b@example.org", name="B")
    res = domain.broadcast_update([a["id"], b["id"]], "schedule change")
    assert res["status"] == "needs_approval"
    approval = store.find("approval", decision="pending")[-1]
    assert sorted(approval["campaign"]["approved_recipients"]) == ["a@example.org", "b@example.org"]


# --- Finance and standings ---------------------------------------------------------

def test_finance_budget_lines_cannot_exceed_programme(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store, budget=1000)
    assert domain.create_budget("a", 800)["status"] == "succeeded"
    assert domain.create_budget("b", 300)["status"] == "blocked"
    bal = domain.get_budget_balance()["data"]
    assert bal["within_budget"] and bal["lines_total"] == 800


def _group_scores(store, pairs):
    """pairs: {frozenset({team_a_name, team_b_name}): {team: goals}}."""
    for m in store.find("match", tournament="t"):
        if not m["stage"].startswith("Group"):
            continue
        scores = pairs.get(frozenset((m["team_a"], m["team_b"])))
        if scores:
            domain.record_score(m["id"], score_a=scores[m["team_a"]], score_b=scores[m["team_b"]],
                                simulated=True)


def test_football_standings_3_1_0_and_tiebreaks(tmp_path):
    store, engine = fresh(tmp_path)
    _programme(store)
    _teams_fixtures(store)
    _group_scores(store, {
        frozenset(("A", "B")): {"A": 2, "B": 1}, frozenset(("A", "C")): {"A": 0, "C": 0},
        frozenset(("B", "C")): {"B": 1, "C": 1}, frozenset(("A", "D")): {"A": 3, "D": 0},
        frozenset(("B", "D")): {"B": 2, "D": 2}, frozenset(("C", "D")): {"C": 0, "D": 2},
    })
    table = domain.calculate_standings("t")["data"]
    rows = {r["team"]: r for r in table}
    assert rows["A"]["points"] == 7          # two wins (3+3) + a draw (1)
    assert rows["B"]["points"] == 2 and rows["C"]["points"] == 2
    order = [r["team"] for r in table]
    assert order.index("B") < order.index("C")   # tied on points; B has better goal difference


def test_cricket_uses_cricket_scoring(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="Cricket tournament in Pune", budget=100000, mode="demo")
    _teams_fixtures(store)
    _group_scores(store, {frozenset(("A", "B")): {"A": 250, "B": 200}})
    rows = {r["team"]: r for r in domain.calculate_standings("t")["data"]}
    assert rows["A"]["points"] == 4 and rows["B"]["points"] == 0     # cricket 4/0, not football 3/0


def test_live_payment_execution_remains_blocked(tmp_path):
    """Live mode must never execute real payments: execute_payment is
    simulated-only and stays blocked even for an authorised call."""
    store, _engine = fresh(tmp_path)
    _programme(store)
    inv = store.add("invoice", supplier="Kit Co", amount=100, paid=False)
    RT.adapter.simulated = False                     # pretend live programme
    try:
        res = policy.execute("execute_payment",
                             {"invoice_id": inv["id"], "amount": 100})
        assert res["status"] == "blocked"
        assert "not implemented" in res["error"]
        assert store.get(inv["id"]).get("paid") in (None, False)
    finally:
        RT.adapter.simulated = True
