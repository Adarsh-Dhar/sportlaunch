"""Matchday Control Tower, disruption recovery, rehearsal isolation,
evidence pack and public portal tests."""
import os

os.environ["SPORTLAUNCH_SECRET_KEY"] = "test-session-secret"

import pytest
from datetime import date, timedelta

import test_offline as T
from sportlaunch import policy, ui
from sportlaunch.matchday import disruptions, evidence, portal, readiness, recovery, rehearsal
from sportlaunch.runtime import PROGRAMME, RT
from sportlaunch.store import now
from sportlaunch.tools import domain as dm

fresh = T.fresh


@pytest.fixture()
def env(tmp_path):
    store, engine = fresh(tmp_path)
    ui._STORE = store
    ui._bootstrapped = True
    yield store, engine
    ui._STORE = None


def scoped(pid):
    return PROGRAMME.set(pid)


TNAME = "Spring Cup"
MDATE = (date.today() + timedelta(days=7)).isoformat()


def seed(store):
    """Programme + tournament + two teams + one match."""
    pid = store.add("programme", goal="Youth football festival", budget=100000,
                    mode="demo")["id"]
    tok = scoped(pid)
    try:
        t = store.add("tournament", name=TNAME, canonical_name=TNAME,
                      sport="football", start_date=MDATE, end_date=MDATE,
                      status="scheduled")
        store.add("team", tournament=TNAME, tournament_id=t["id"], name="Rovers")
        store.add("team", tournament=TNAME, tournament_id=t["id"], name="Wanderers")
        m = store.add("match", tournament=TNAME, tournament_id=t["id"],
                      stage="Group A", team_a="Rovers", team_b="Wanderers",
                      date=MDATE, slot=1, status="scheduled",
                      required_roles={"referee": 1, "assistant_referee": 1},
                      qualified_roles=["referee", "assistant_referee"])
    finally:
        PROGRAMME.reset(tok)
    return pid, t["id"], m["id"]


def _avail_reply(store, contact_id, on_date, role, tname=TNAME):
    out = store.add("interaction", direction="out", contact=contact_id,
                    subject="Availability request",
                    body=f"Are you available as {role} on {on_date} for tournament '{tname}'?",
                    task="")
    return store.add("interaction", direction="in", contact=contact_id,
                     source=contact_id + "@example.com",
                     reply_to_interaction_id=out["id"], text="Yes, available.", task="")


def official(store, pid, name, role, on_date=MDATE, tname=TNAME, match_id=None):
    tok = scoped(pid)
    try:
        c = store.add("contact", name=name, category="official",
                      email=f"{name.split()[0].lower()}@example.com",
                      qualified_roles=[role], qualification_verified_by="human",
                      role="official")
        store.add("staff_credential", contact=c["id"], contact_name=name, role=role,
                  document="licence-1", verified=True)
        ev = _avail_reply(store, c["id"], on_date, role, tname)
        return store.add("assignment", contact=c["id"], date=on_date, role=role,
                         tournament=tname, match=match_id or "", status="assigned",
                         evidence=ev["id"])
    finally:
        PROGRAMME.reset(tok)


def venue_and_docs(store, pid):
    tok = scoped(pid)
    try:
        v = store.add("venue", name="Riverside Ground", city="Pune", stage="booked")
        c = store.add("contact", name="Ground Manager", category="venue",
                      email="ground@example.com")
        store.update(v["id"], contact=c["id"])
        store.add("booking", venue=v["id"], date=MDATE, amount=5000,
                  tournament=TNAME, status="confirmed", confirmed_at=now(),
                  confirmed_by="human")
        for i, kind in enumerate(("safety", "insurance", "fire")):
            store.add("venue_doc", tournament=TNAME, venue=v["id"], name=f"doc-{kind}",
                      doc_type=kind, expires_at="2028-01-01", verified=True,
                      verified_by="human", verified_at=now())
        return v["id"]
    finally:
        PROGRAMME.reset(tok)


def medical(store, pid):
    tok = scoped(pid)
    try:
        c = store.add("contact", name="City Clinic", category="medical",
                      email="clinic@example.com", role="representative",
                      opted_out=False)
        b = store.add("medical_booking", provider="City Clinic", provider_contact=c["id"],
                      on_date=MDATE, coverage="First aid cover", tournament=TNAME,
                      status="confirmed", human_confirmed=True, credentials_verified=True,
                      evidence="interaction-med-1")
        store.add("medical_credential", booking=b["id"], document="paramedic-card",
                  verified=True, verified_by="human", expires_at="2028-01-01")
        return b["id"]
    finally:
        PROGRAMME.reset(tok)


def weather(store, pid):
    tok = scoped(pid)
    try:
        return store.add("weather_check", tournament=TNAME, city="Pune", on_date=MDATE,
                         retrieved_at=now(), simulated=True,
                         forecast={"date": MDATE, "source": "sim", "alerts": []})
    finally:
        PROGRAMME.reset(tok)


def emergency(store, pid):
    tok = scoped(pid)
    try:
        store.add("emergency_plan", tournament=TNAME, location="Riverside Ground",
                  entrance="Main gate", coordinator="Event Lead",
                  first_aid_contact="City Clinic", medical_facility="City Hospital",
                  access="Stewards at gate", evacuation="Gather at Gate B",
                  comms="WhatsApp group", escalation="Call 108",
                  recording="Incident log at desk")
        store.add("emergency_contacts", tournament=TNAME,
                  contacts=[{"name": "Event Lead", "role": "event_lead",
                             "phone_or_email": "lead@example.com"},
                            {"name": "City Clinic", "role": "first_aid",
                             "phone_or_email": "clinic@example.com"}],
                  event_lead="lead@example.com")
        for check in ("emergency_plan", "emergency_contacts"):
            store.add("safety", tournament=TNAME, check=check, status="verified",
                      verified_by="human", verified_at=now())
    finally:
        PROGRAMME.reset(tok)


def run_sheet(store, pid, tname=TNAME):
    tok = scoped(pid)
    try:
        ctx = readiness._ctx(store, tname)
        fp = readiness._fingerprint(ctx=ctx)
        av = readiness._assessment_version(ctx=ctx)
        signoff = store.add("signoff", tournament=tname, event_date=MDATE,
                            fingerprint=fp, assessment_version=av,
                            approved_by="human", approved_at=now())
        return store.add("run_sheet", tournament=tname, signoff_id=signoff["id"],
                         match_ids=[m["id"] for m in ctx["matches"]],
                         assessment_version=signoff.get("assessment_version"))
    finally:
        PROGRAMME.reset(tok)


def order(store, pid):
    tok = scoped(pid)
    try:
        match_id = store.find("match", tournament=TNAME)[0]["id"]
        return store.add("order", supplier="Kit Co", items="bib set", amount=2000,
                         tournament=TNAME, match_ids=[match_id], status="delivered",
                         expected_delivery=MDATE, delivered_at=now(),
                         delivery_note="signed delivery note received")
    finally:
        PROGRAMME.reset(tok)


def fully_ready(store, pid):
    store.add("budget", label="programme", amount=100000)
    venue_and_docs(store, pid)
    store.add("participant", tournament=TNAME, team="Rovers", name="Player One",
              dob=(date.today() - timedelta(days=365 * 14)).isoformat(),
              approved=True, consent="verified", consent_verified_at=now(),
              dob_verified_at=now(), age_check={"eligible": True, "on_date": MDATE})
    medical(store, pid)
    weather(store, pid)
    emergency(store, pid)
    order(store, pid)
    official(store, pid, "Ref One", "referee")
    official(store, pid, "AR One", "assistant_referee")
    official(store, pid, "AR Two", "assistant_referee")
    # sign-off and run sheet come last: the assessment version covers every
    # piece of evidence, so they must be created after all of it exists
    run_sheet(store, pid)


# -- readiness -----------------------------------------------------------------

def test_match_readiness_no_go_on_empty_evidence(env):
    store, _ = env
    pid, _, mid = seed(store)
    tok = scoped(pid)
    try:
        r = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    assert r["status"] == "NO_GO"
    keys = {c["key"] for c in r["blockers"]}
    assert {"venue_confirmed", "venue_documents", "staffing", "medical_booking",
            "weather", "emergency_plan"} <= keys
    for c in r["blockers"]:
        for field in ("requirement", "reason", "responsible_agent",
                      "required_evidence", "current_status", "recommended_action",
                      "evidence_freshness"):
            assert field in c


def test_match_readiness_go_when_complete(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        r = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
        t = readiness.calculate_tournament_readiness(TNAME, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    assert r["status"] == "GO", [c for c in r["checks"] if c["status"] == "fail"]
    assert t["status"] == "GO"
    assert t["summary"]["go"] == 1


def test_match_readiness_at_risk_nonmandatory(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        # remove the only order -> equipment becomes the sole failure (AT_RISK)
        for o in store.find("order"):
            store.delete(o["id"])
        r = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    assert r["status"] == "AT_RISK"
    assert [c["key"] for c in r["blockers"]] == ["equipment"]


def test_readiness_rejects_cross_venue_documents_and_unconfirmed_booking(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        venue = store.find("venue")[0]
        booking = store.find("booking")[0]
        other = store.add("venue", name="Other Ground", city="Pune")
        store.update(booking["id"], status="requested", confirmed_at=None, confirmed_by=None)
        for doc in store.find("venue_doc"):
            store.update(doc["id"], venue=other["id"])
        r = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    failed = {c["key"] for c in r["blockers"]}
    assert {"venue_confirmed", "venue_documents"} <= failed
    assert r["status"] == "NO_GO"


def test_readiness_rejects_empty_participant_roster(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        for p in store.find("participant"):
            store.delete(p["id"])
        r = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    check = next(c for c in r["checks"] if c["key"] == "participant_eligibility")
    assert check["status"] == "fail" and check["mandatory"]
    assert r["status"] == "NO_GO"


def test_participant_age_is_checked_against_each_match_date(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    later = (date.today() + timedelta(days=21)).isoformat()
    tok = scoped(pid)
    try:
        t = store.find("tournament")[0]
        store.update(t["id"], end_date=later)
        store.add("match", tournament=TNAME, tournament_id=t["id"],
                  stage="Group A", team_a="Rovers", team_b="Wanderers",
                  date=later, slot=2, status="scheduled",
                  required_roles={"referee": 1, "assistant_referee": 1},
                  qualified_roles=["referee", "assistant_referee"])
        p = store.find("participant")[0]
        for match in store.find("match", tournament=TNAME):
            check_date = match["date"]
            store.update(p["id"], dob=(date.today() - timedelta(days=365 * 16)).isoformat(),
                         age_check={"eligible": True, "on_date": check_date})
            r = readiness.calculate_match_readiness(match["id"], store=store, live_mode=False)
            assert any(c["key"] == "participant_eligibility" and c["status"] == "fail"
                       for c in r["checks"])
    finally:
        PROGRAMME.reset(tok)
    assert r["status"] == "NO_GO"


def test_stale_weather_alert_requires_human_decision(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        for w in store.find("weather_check"):
            store.update(w["id"], forecast={"date": MDATE, "source": "sim",
                                             "alerts": ["storm_warning"]})
        r = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    weather = next(c for c in r["checks"] if c["key"] == "weather")
    assert weather["status"] == "fail" and weather["mandatory"]
    assert "human safety decision" in weather["reason"]
    assert r["status"] == "NO_GO"


def test_staffing_assignment_for_wrong_date_does_not_count(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        for a in store.find("assignment"):
            store.update(a["id"], date="2020-01-01")
        r = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    staffing = next(c for c in r["checks"] if c["key"] == "staffing")
    assert staffing["status"] == "fail" and staffing["mandatory"]
    assert r["status"] == "NO_GO"


def test_conflicting_venue_booking_is_no_go(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        b = store.find("booking")[0]
        store.add("booking", venue=b["venue"], date=MDATE, amount=1,
                  tournament=TNAME, status="confirmed", confirmed_at=now(),
                  confirmed_by="human")
        r = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    venue = next(c for c in r["checks"] if c["key"] == "venue_confirmed")
    assert venue["status"] == "fail" and "conflicting" in venue["reason"]
    assert r["status"] == "NO_GO"


def test_weather_decision_must_postdate_latest_forecast(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        for w in store.find("weather_check"):
            store.update(w["id"], forecast={"date": MDATE, "source": "sim",
                                             "alerts": ["storm_warning"]})
        store.add("weather_decision", tournament=TNAME, on_date=MDATE,
                  decision="proceed", decided_by="human",
                  decided_at="2000-01-01T00:00:00+00:00")
        r = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    weather = next(c for c in r["checks"] if c["key"] == "weather")
    assert weather["status"] == "fail" and "predates" in weather["reason"]
    assert r["status"] == "NO_GO"


def test_unlinked_or_undated_equipment_order_is_not_ready(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        for o in store.find("order"):
            store.update(o["id"], tournament="", match_ids=[], expected_delivery="")
        r = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    equipment = next(c for c in r["checks"] if c["key"] == "equipment")
    assert equipment["status"] == "fail" and "not linked" in equipment["reason"]
    assert r["status"] == "AT_RISK"


def test_incomplete_emergency_plan_is_no_go(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        plan = store.find("emergency_plan")[0]
        store.update(plan["id"], evacuation="")
        r = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    emergency_check = next(c for c in r["checks"] if c["key"] == "emergency_plan")
    assert emergency_check["status"] == "fail" and emergency_check["mandatory"]
    assert r["status"] == "NO_GO"


def test_run_sheet_must_cover_the_match(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        t = store.find("tournament")[0]
        other = store.add("match", tournament=TNAME, tournament_id=t["id"],
                          stage="Group A", team_a="Rovers", team_b="Wanderers",
                          date=MDATE, slot=2, status="scheduled",
                          required_roles={"referee": 1, "assistant_referee": 1},
                          qualified_roles=["referee", "assistant_referee"])
        r = readiness.calculate_match_readiness(other["id"], store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    sheet = next(c for c in r["checks"] if c["key"] == "run_sheet")
    assert sheet["status"] == "fail" and "this match" in sheet["reason"]


def test_medical_failure_is_no_go(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        for b in store.find("medical_booking"):
            store.update(b["id"], status="cancelled")
        r = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    assert r["status"] == "NO_GO"
    assert any(c["key"] == "medical_booking" and c["mandatory"] for c in r["blockers"])


def test_tournament_summary_critical_blockers(env):
    store, _ = env
    pid, _, _ = seed(store)
    tok = scoped(pid)
    try:
        s = readiness.get_tournament_readiness_summary(TNAME, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)
    assert s["status"] == "NO_GO"
    assert s["summary"]["total"] == 1
    assert s["critical_blockers"]


# -- disruptions -----------------------------------------------------------------

def test_report_official_disruption(env):
    store, _ = env
    pid, _, mid = seed(store)
    a = official(store, pid, "Ref One", "referee")
    tok = scoped(pid)
    try:
        d = disruptions.report_disruption(
            "official_unavailable", store=store, contact_id=a["contact"],
            role="referee", on_date=MDATE, tournament=TNAME,
            dedupe_key="ref-one-out")
        again = disruptions.report_disruption(
            "official_unavailable", store=store, contact_id=a["contact"],
            role="referee", on_date=MDATE, tournament=TNAME,
            dedupe_key="ref-one-out")
    finally:
        PROGRAMME.reset(tok)
    assert d["affected_matches"] and d["affected_matches"][0]["match_id"] == mid
    assert again["id"] == d["id"] and again.get("deduplicated")


def test_venue_disruption_affects_match_dates(env):
    store, _ = env
    pid, _, mid = seed(store)
    venue_and_docs(store, pid)
    tok = scoped(pid)
    try:
        booking = store.find("booking", status="confirmed")[0]
        d = disruptions.report_disruption("venue_cancelled", store=store,
                                          booking_id=booking["id"], tournament=TNAME)
    finally:
        PROGRAMME.reset(tok)
    assert [m["match_id"] for m in d["affected_matches"]] == [mid]


# -- recovery ---------------------------------------------------------------------

def _eligible_replacement(store, pid):
    tok = scoped(pid)
    try:
        c = store.add("contact", name="Ref Two", category="official",
                      email="ref2@example.com", qualified_roles=["referee"],
                      qualification_verified_by="human")
        store.add("staff_credential", contact=c["id"], role="referee",
                  document="licence-2", verified=True)
        _avail_reply(store, c["id"], MDATE, "referee")
        return c["id"]
    finally:
        PROGRAMME.reset(tok)


def test_recovery_reassign_official_approved_and_idempotent(env):
    store, _ = env
    pid, _, mid = seed(store)
    a = official(store, pid, "Ref One", "referee")
    repl = _eligible_replacement(store, pid)
    tok = scoped(pid)
    try:
        d = disruptions.report_disruption(
            "official_unavailable", store=store, contact_id=a["contact"],
            role="referee", on_date=MDATE, tournament=TNAME)
        plan = recovery.generate_recovery_plan(d["id"], store=store)
        assert plan["alternatives"]
        # approve cancel_assignment then assign_replacement, in order
        keys = []
        for alt in plan["alternatives"]:
            for i, act in enumerate(alt["actions"]):
                if act["type"] in ("cancel_assignment", "assign_replacement"):
                    keys.append(f"{alt['key']}:{i}")
        assert keys
        for key in keys:
            approval = recovery.request_recovery_approval(plan["id"], key, store=store)
            res = recovery.decide_recovery_approval(approval["id"], True, store=store)
            assert res["ok"], res
        new = store.find("assignment", source="recovery")
        assert new and new[0]["contact"] == repl
        assert store.get(a["id"])["status"] == "cancelled"
        # idempotent: executing again returns the stored result
        again = recovery.execute_recovery_action(plan["id"], keys[-1], store=store)
        assert again.get("deduplicated")
    finally:
        PROGRAMME.reset(tok)


def test_recovery_rejected_does_nothing(env):
    store, _ = env
    pid, _, _ = seed(store)
    a = official(store, pid, "Ref One", "referee")
    _eligible_replacement(store, pid)
    tok = scoped(pid)
    try:
        d = disruptions.report_disruption(
            "official_unavailable", store=store, contact_id=a["contact"],
            role="referee", on_date=MDATE, tournament=TNAME)
        plan = recovery.generate_recovery_plan(d["id"], store=store)
        approval = recovery.request_recovery_approval(
            plan["id"], f"{plan['alternatives'][0]['key']}:0", store=store)
        res = recovery.decide_recovery_approval(approval["id"], False, store=store)
        assert res["ok"] is False
        assert not store.find("assignment", source="recovery")
        # reporting the disruption already marked the assignment cancelled;
        # rejecting recovery must not create a replacement or resurrect it
        assert store.get(a["id"])["status"] == "cancelled"
    finally:
        PROGRAMME.reset(tok)


def test_weather_recovery_needs_tool_approval(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        RT.store, RT.adapter = store, engine_adapter(store)
        d = disruptions.report_disruption(
            "weather_warning", store=store, on_date=MDATE, tournament=TNAME,
            alert="storm_warning")
        plan = recovery.generate_recovery_plan(d["id"], store=store)
        # find the record_weather_decision action and execute it: it must go
        # through the policy gate and come back needs_approval, not execute.
        key = None
        for alt in plan["alternatives"]:
            for i, act in enumerate(alt["actions"]):
                if act["type"] == "record_weather_decision":
                    key = f"{alt['key']}:{i}"
        assert key
        res = recovery.execute_recovery_action(plan["id"], key, store=store)
        assert res["status"] in ("needs_approval", "blocked")
        assert not store.find("weather_decision")
    finally:
        PROGRAMME.reset(tok)


def test_venue_recovery_rebooks_and_checks(env):
    store, _ = env
    pid, _, mid = seed(store)
    venue_and_docs(store, pid)
    tok = scoped(pid)
    try:
        # a second, unbooked venue so the planner can offer rebooking
        store.add("budget", label="programme", amount=100000)
        vc = store.add("contact", name="Backup Manager", category="venue",
                       email="backup@example.com")
        v = store.add("venue", name="Backup Ground", city="Pune", stage="booked",
                      quote=4000)
        store.update(v["id"], contact=vc["id"])
        RT.store, RT.adapter = store, engine_adapter(store)
        booking = store.find("booking", status="confirmed")[0]
        d = disruptions.report_disruption("venue_cancelled", store=store,
                                          booking_id=booking["id"], tournament=TNAME)
        plan = recovery.generate_recovery_plan(d["id"], store=store)
        bkey = next(f"{alt['key']}:{i}" for alt in plan["alternatives"]
                    for i, act in enumerate(alt["actions"])
                    if act["type"] == "confirm_venue_booking")
        approval = recovery.request_recovery_approval(plan["id"], bkey, store=store)
        res = recovery.decide_recovery_approval(approval["id"], True, store=store)
        # the nested policy approval must surface, not fake success
        assert res["result"]["status"] == "needs_approval"
        assert store.find("approval", decision="pending")
        # the post-move verification reminder executes cleanly and idempotently
        ckey = next(f"{alt['key']}:{i}" for alt in plan["alternatives"]
                    for i, act in enumerate(alt["actions"])
                    if act["type"] == "reschedule_check")
        a2 = recovery.request_recovery_approval(plan["id"], ckey, store=store)
        res2 = recovery.decide_recovery_approval(a2["id"], True, store=store)
        assert res2["result"]["status"] == "succeeded"
        again = recovery.execute_recovery_action(plan["id"], ckey, store=store)
        assert again.get("deduplicated")
    finally:
        PROGRAMME.reset(tok)


def test_medical_recovery_requests_quote(env):
    store, _ = env
    pid, _, mid = seed(store)
    booking_id = medical(store, pid)
    tok = scoped(pid)
    try:
        RT.store, RT.adapter = store, engine_adapter(store)
        d = disruptions.report_disruption("medical_cancelled", store=store,
                                          booking_id=booking_id, tournament=TNAME)
        plan = recovery.generate_recovery_plan(d["id"], store=store)
        qkey = next(f"{alt['key']}:{i}" for alt in plan["alternatives"]
                    for i, act in enumerate(alt["actions"])
                    if act["type"] == "request_medical_quote")
        approval = recovery.request_recovery_approval(plan["id"], qkey, store=store)
        res = recovery.decide_recovery_approval(approval["id"], True, store=store)
        # outbound quote request is policy-gated: needs_approval, not sent
        assert res["result"]["status"] == "needs_approval"
        # keep_no_go escalation succeeds without side effects
        ekey = next(f"{alt['key']}:{i}" for alt in plan["alternatives"]
                    for i, act in enumerate(alt["actions"])
                    if act["type"] == "escalate")
        a2 = recovery.request_recovery_approval(plan["id"], ekey, store=store)
        res2 = recovery.decide_recovery_approval(a2["id"], True, store=store)
        assert res2["result"]["status"] == "succeeded"
        assert store.find("question")
    finally:
        PROGRAMME.reset(tok)


def test_supplier_recovery_marks_order_delayed(env):
    store, _ = env
    pid, _, mid = seed(store)
    oid = order(store, pid)["id"]
    tok = scoped(pid)
    try:
        d = disruptions.report_disruption("supplier_delayed", store=store,
                                          order_id=oid, tournament=TNAME)
        plan = recovery.generate_recovery_plan(d["id"], store=store)
        ukey = next(f"{alt['key']}:{i}" for alt in plan["alternatives"]
                    for i, act in enumerate(alt["actions"])
                    if act["type"] == "update_order")
        approval = recovery.request_recovery_approval(plan["id"], ukey, store=store)
        res = recovery.decide_recovery_approval(approval["id"], True, store=store)
        assert res["result"]["status"] == "succeeded"
        assert store.get(oid)["status"] == "delayed"
        again = recovery.execute_recovery_action(plan["id"], ukey, store=store)
        assert again.get("deduplicated")
        # no second write happened
        assert store.get(oid)["status"] == "delayed"
    finally:
        PROGRAMME.reset(tok)


def engine_adapter(store):
    from sportlaunch.adapters import Simulator
    return Simulator(store)


def _approve_plan(store, plan, alt_prefix=None):
    """Approve recovery actions through the real approval flow; returns
    {action_key: decision-result}. ``alt_prefix`` limits to one alternative."""
    results = {}
    for alt in plan.get("alternatives") or []:
        if alt_prefix and not str(alt.get("key", "")).startswith(alt_prefix):
            continue
        for i, _act in enumerate(alt.get("actions") or []):
            key = f"{alt['key']}:{i}"
            ap = recovery.request_recovery_approval(plan["id"], key, store=store)
            res = recovery.decide_recovery_approval(ap["id"], True, store=store)
            results[key] = res
    return results


def _settle_envelope(res, guard=10):
    """Follow needs_approval envelopes through the real policy gate until the
    held domain call actually executes. Handles batched/nested results."""
    if isinstance(res, list):
        return [_settle_envelope(r, guard) for r in res]
    if not isinstance(res, dict):
        return res
    if res.get("status") != "needs_approval":
        return res

    def _approval_id(node):
        if isinstance(node, dict):
            if node.get("approval_id"):
                return node["approval_id"]
            return _approval_id(node.get("data"))
        if isinstance(node, list):
            for it in node:
                aid = _approval_id(it)
                if aid:
                    return aid
        return None

    aid = _approval_id(res)
    if not aid or not guard:
        return res
    return _settle_envelope(policy.decide(aid, True), guard - 1)


def _readiness(store, pid, mid):
    tok = scoped(pid)
    try:
        return readiness.calculate_match_readiness(mid, store=store, live_mode=False)
    finally:
        PROGRAMME.reset(tok)


def _domain(store, pid, fn, *args, **kwargs):
    """Call a policy-gated domain tool as the operator and settle any nested
    approval it raises."""
    RT.store, RT.adapter = store, engine_adapter(store)
    tok = scoped(pid)
    try:
        return _settle_envelope(fn(*args, **kwargs))
    finally:
        PROGRAMME.reset(tok)


def _resolve_incidents(store, pid):
    """Acknowledge and resolve open critical incidents (required before a
    human can sign off safety again after a critical disruption)."""
    for i in store.find("incident"):
        if i.get("severity") == "critical" and not i.get("resolved"):
            _domain(store, pid, dm.acknowledge_incident, i["id"], "acknowledged by operator")
            _domain(store, pid, dm.record_incident_resolution, i["id"],
                    "disruption handled; cover/venue restored")


def test_official_disruption_recovers_to_go(env):
    """official_unavailable: report degrades readiness, approved replacement
    plus safety re-validation restores GO."""
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    ref = next(a for a in store.find("assignment") if a.get("role") == "referee")
    _eligible_replacement(store, pid)
    assert _readiness(store, pid, mid)["status"] == "GO"
    tok = scoped(pid)
    try:
        d = disruptions.report_disruption(
            "official_unavailable", store=store, contact_id=ref["contact"],
            role="referee", on_date=MDATE, tournament=TNAME)
        gone = _readiness(store, pid, mid)
        assert gone["status"] == "NO_GO"
        assert "staffing" in {c["key"] for c in gone["blockers"]}
        # the report itself cancelled the assignment — reality, not recovery
        assert store.get(ref["id"])["status"] == "cancelled"
        plan = recovery.generate_recovery_plan(d["id"], store=store)
        results = _approve_plan(store, plan, alt_prefix="reassign_official")
        assert any(r.get("ok") for r in results.values()), results
        repl = store.find("assignment", source="recovery")
        assert repl and repl[0]["role"] == "referee"
        # stale sign-off/run-sheet must be revalidated before GO returns
        run_sheet(store, pid)
        back = _readiness(store, pid, mid)
        assert back["status"] == "GO", \
            [c for c in back["checks"] if c["status"] == "fail"]
    finally:
        PROGRAMME.reset(tok)


def test_venue_disruption_recovers_to_go(env):
    """venue_cancelled: booking cancelled at report, alternative venue booked
    through the nested policy approval, reply-verified, docs added, GO."""
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    store.add("budget", label="topup", amount=50000)
    vc = store.add("contact", name="Backup Manager", category="venue",
                   email="backup@example.com", role="representative",
                   opted_out=False)
    v2 = store.add("venue", name="Backup Ground", city="Pune", stage="identified",
                   quote=4000)
    store.update(v2["id"], contact=vc["id"])
    booking = store.find("booking", status="confirmed")[0]
    assert _readiness(store, pid, mid)["status"] == "GO"
    tok = scoped(pid)
    try:
        d = disruptions.report_disruption("venue_cancelled", store=store,
                                          booking_id=booking["id"], tournament=TNAME)
        assert store.get(booking["id"])["status"] == "cancelled"
        gone = _readiness(store, pid, mid)
        assert gone["status"] == "NO_GO"
        assert "venue_confirmed" in {c["key"] for c in gone["blockers"]}
        plan = recovery.generate_recovery_plan(d["id"], store=store)
        bkey = next(f"{alt['key']}:{i}" for alt in plan["alternatives"]
                    for i, act in enumerate(alt["actions"])
                    if act["type"] == "confirm_venue_booking")
        ap = recovery.request_recovery_approval(plan["id"], bkey, store=store)
        res = recovery.decide_recovery_approval(ap["id"], True, store=store)
        # the real booking call is itself policy-gated
        assert res["result"]["status"] == "needs_approval"
        _settle_envelope(res["result"])
        b2 = store.find("booking", venue=v2["id"])[0]
        assert b2["status"] == "requested"
        # venue replies to the exact booking request; a human confirms it
        reply = store.add("interaction", direction="in", contact=vc["id"],
                          source="backup@example.com",
                          reply_to_interaction_id=b2.get("request_interaction"),
                          text="Confirmed — Backup Ground is yours on match day.")
        conf = _domain(store, pid, dm.mark_booking_confirmed, b2["id"], reply["id"])
        assert conf.get("status") in ("succeeded", "done") or conf.get("ok"), conf
        assert store.get(b2["id"])["status"] == "confirmed"
        # venue documents for the NEW venue, all required types, verified
        for kind in ("safety", "insurance", "fire"):
            store.add("venue_doc", tournament=TNAME, venue=v2["id"],
                      name=f"backup-doc-{kind}", doc_type=kind,
                      expires_at="2028-01-01", verified=True,
                      verified_by="human", verified_at=now())
        _resolve_incidents(store, pid)
        run_sheet(store, pid)
        back = _readiness(store, pid, mid)
        assert back["status"] == "GO", \
            [c for c in back["checks"] if c["status"] == "fail"]
    finally:
        PROGRAMME.reset(tok)


def test_weather_disruption_postpones_and_revalidates(env):
    """weather_warning: warning degrades weather check; approved postponement
    moves the match and every date-bound requirement must be revalidated —
    readiness stays NO_GO until the operator re-evidences the new date."""
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    assert _readiness(store, pid, mid)["status"] == "GO"
    tok = scoped(pid)
    try:
        d = disruptions.report_disruption(
            "weather_warning", store=store, on_date=MDATE, tournament=TNAME,
            alert="storm_warning")
        gone = _readiness(store, pid, mid)
        assert gone["status"] == "NO_GO"
        assert "weather" in {c["key"] for c in gone["blockers"]}
        plan = recovery.generate_recovery_plan(d["id"], store=store)
        pkey = next(f"{alt['key']}:{i}" for alt in plan["alternatives"]
                    for i, act in enumerate(alt["actions"])
                    if act["type"] == "reschedule_match")
        ap = recovery.request_recovery_approval(plan["id"], pkey, store=store)
        res = recovery.decide_recovery_approval(ap["id"], True, store=store)
        assert res["result"]["status"] == "succeeded"
        new_date = store.get(mid)["date"]
        assert new_date != MDATE
        # every date-bound requirement now fails until re-evidenced
        after = _readiness(store, pid, mid)
        assert after["status"] == "NO_GO"
        failed = {c["key"] for c in after["blockers"]}
        assert {"weather", "venue_confirmed", "medical_booking",
                "staffing"} & failed
        # operator revalidates the new date: move date-bound evidence forward
        for b in store.find("booking"):
            if b.get("date") == MDATE:
                store.update(b["id"], date=new_date, dates=[new_date])
        for w in store.find("weather_check"):
            if w.get("on_date") == MDATE:
                store.update(w["id"], on_date=new_date,
                             forecast={**(w.get("forecast") or {}), "date": new_date})
        for mb in store.find("medical_booking"):
            if mb.get("on_date") == MDATE:
                store.update(mb["id"], on_date=new_date)
        for a in store.find("assignment"):
            if a.get("date") == MDATE:
                store.update(a["id"], date=new_date)
        # availability replies are date-specific: each assignee must confirm
        # the NEW date before staffing counts again
        for a in store.find("assignment"):
            if a.get("date") == new_date and a.get("status") == "assigned":
                ev = _avail_reply(store, a["contact"], new_date, a["role"])
                store.update(a["id"], evidence=ev["id"])
        for p in store.find("participant"):
            if (p.get("age_check") or {}).get("on_date") == MDATE:
                store.update(p["id"], age_check={"eligible": True, "on_date": new_date})
        store.update(d["id"], status="resolved")
        run_sheet(store, pid)
        back = _readiness(store, pid, mid)
        assert back["status"] == "GO", \
            [c for c in back["checks"] if c["status"] == "fail"]
    finally:
        PROGRAMME.reset(tok)


def test_supplier_disruption_recovers_delivery(env):
    """supplier_delayed: order marked delayed, alternative quote requested,
    replacement order placed and delivered with receipt -> equipment GO."""
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    # degrade equipment first: mark the seeded order delayed via disruption
    oid = store.find("order")[0]["id"]
    # an in-transit order still satisfies equipment; the delay disruption
    # must pull it out of coverage
    store.update(oid, status="in_transit")
    sup = store.add("contact", name="Alt Supplies", category="supplier",
                    email="alt@example.com", role="representative",
                    opted_out=False)
    assert _readiness(store, pid, mid)["status"] == "GO"
    tok = scoped(pid)
    try:
        d = disruptions.report_disruption("supplier_delayed", store=store,
                                          order_id=oid, tournament=TNAME)
        assert store.get(oid)["status"] == "delayed"
        plan = recovery.generate_recovery_plan(d["id"], store=store)
        results = _approve_plan(store, plan, alt_prefix="alt_supplier")
        assert any(r.get("ok") for r in results.values()), results
        # operator places and receives the replacement order
        RT.store, RT.adapter = store, engine_adapter(store)
        new_order = _domain(store, pid, dm.place_order, "Alt Supplies",
                            "bib set replacement", 2000, TNAME,
                            match_ids=[mid], expected_delivery=MDATE)
        oid2 = (new_order.get("data") or new_order).get("id") \
            if isinstance(new_order, dict) else None
        assert oid2, new_order
        _domain(store, pid, dm.update_order_status, oid2, "delivered",
                "replacement delivered, receipt signed")
        assert store.get(oid2)["status"] == "delivered"
        store.update(d["id"], status="resolved")
        run_sheet(store, pid)
        back = _readiness(store, pid, mid)
        eq = next(c for c in back["checks"] if c["key"] == "equipment")
        assert eq["status"] == "pass", eq
    finally:
        PROGRAMME.reset(tok)


def test_medical_disruption_recovers_to_go(env):
    """medical_cancelled: provider cover withdrawn; full replacement path —
    quote request, provider reply, quote, booking, credentials, incident
    resolution — restores readiness."""
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    booking_id = store.find("medical_booking")[0]["id"]
    tok = scoped(pid)
    try:
        booking = store.get(booking_id)
        provider = booking["provider_contact"]
        d = disruptions.report_disruption("medical_cancelled", store=store,
                                          booking_id=booking_id, tournament=TNAME)
        assert store.get(booking_id)["status"] == "cancelled"
        gone = _readiness(store, pid, mid)
        assert gone["status"] == "NO_GO"
        assert "medical_booking" in {c["key"] for c in gone["blockers"]}
        plan = recovery.generate_recovery_plan(d["id"], store=store)
        qkey = next(f"{alt['key']}:{i}" for alt in plan["alternatives"]
                    for i, act in enumerate(alt["actions"])
                    if act["type"] == "request_medical_quote"
                    and act.get("contact_id") == provider)
        ap = recovery.request_recovery_approval(plan["id"], qkey, store=store)
        res = recovery.decide_recovery_approval(ap["id"], True, store=store)
        _settle_envelope(res["result"])
        # provider replies to the quote request with a real quotation
        out = next(i for i in store.find("interaction", direction="out",
                                         contact=provider)
                   if "Medical cover" in (i.get("subject") or ""))
        reply = store.add("interaction", direction="in", contact=provider,
                          source="clinic@example.com",
                          reply_to_interaction_id=out["id"],
                          text=f"Quote for first aid cover on {MDATE}: INR 8000.")
        q = _domain(store, pid, dm.record_medical_quote, provider, MDATE, 8000,
                    reply["id"], "", TNAME)
        assert q.get("status") in ("succeeded", "done") or q.get("ok"), q
        bk = _domain(store, pid, dm.record_medical_booking, provider, MDATE,
                     "First aid cover", reply["id"], "", TNAME)
        assert bk.get("status") in ("succeeded", "done") or bk.get("ok"), bk
        new_bid = (bk.get("data") or bk).get("id") if isinstance(bk, dict) else None
        assert new_bid, bk
        _domain(store, pid, dm.record_medical_credentials, new_bid,
                "paramedic-card", reply["id"], "2028-01-01")
        _domain(store, pid, dm.verify_medical_credentials, new_bid)
        _resolve_incidents(store, pid)
        run_sheet(store, pid)
        back = _readiness(store, pid, mid)
        assert back["status"] == "GO", \
            [c for c in back["checks"] if c["status"] == "fail"]
    finally:
        PROGRAMME.reset(tok)


# -- rehearsal ---------------------------------------------------------------------

def test_rehearsal_isolation(env):
    store, _ = env
    pid, _, mid = seed(store)
    official(store, pid, "Ref One", "referee")
    tok = scoped(pid)
    try:
        rec = rehearsal.create_rehearsal("Demo rehearsal", store=store)
        rid = rec["id"]
        _, d = rehearsal.inject_disruption(
            rid, "official_unavailable", store=store, contact_id=None,
            role="referee", on_date=MDATE, tournament=TNAME)
        _, plan, results = rehearsal.rehearse_recovery(rid, d["id"], store=store)
        # live store untouched
        assert not store.find("disruption")
        assert not store.find("recovery_plan")
        assert not store.find("assignment", source="recovery")
        cmp_ = rehearsal.compare_rehearsal(rid, tournament=TNAME, store=store)
        assert cmp_["simulated"] is True
        assert cmp_["injected_disruptions"]
        rehearsal.discard_rehearsal(rid, store=store)
        with pytest.raises(KeyError):
            rehearsal.get_rehearsal(rid, store=store)
    finally:
        PROGRAMME.reset(tok)


def test_rehearsal_readiness_matches_live_logic(env):
    store, _ = env
    pid, _, mid = seed(store)
    fully_ready(store, pid)
    tok = scoped(pid)
    try:
        live = readiness.calculate_match_readiness(mid, store=store, live_mode=False)
        rec = rehearsal.create_rehearsal("Ready rehearsal", store=store)
        rep = rehearsal.rehearsal_readiness(rec["id"], tournament=TNAME, store=store)
        assert rep["status"] == live["status"] == "GO"
    finally:
        PROGRAMME.reset(tok)


def test_rehearsal_baseline_and_programme_isolation(env):
    store, _ = env
    pid, tid, mid = seed(store)
    fully_ready(store, pid)
    # a second programme must never leak into the snapshot
    pid2 = store.add("programme", goal="Other programme", budget=1, mode="demo")["id"]
    tok2 = scoped(pid2)
    try:
        store.add("match", tournament="Other Cup", team_a="A", team_b="B",
                  date=MDATE, slot=1)
    finally:
        PROGRAMME.reset(tok2)
    # unscoped creation across two programmes is refused, not mixed
    with pytest.raises(ValueError):
        rehearsal.create_rehearsal("unscoped", store=store)
    tok = scoped(pid)
    try:
        rec = rehearsal.create_rehearsal("Scoped rehearsal", store=store)
        assert rec["programme_id"] == pid
        assert all(m.get("tournament") == TNAME for m in rec["snapshot"]["match"])
        # baseline readiness is recorded at creation for before/after compare
        assert rec["baseline_readiness"][TNAME]["status"] == "GO"
        cmp_ = rehearsal.compare_rehearsal(rec["id"], tournament=TNAME, store=store)
        assert cmp_["baseline_readiness"]["status"] == "GO"
        # injected records inherit the rehearsal's programme
        _, d = rehearsal.inject_disruption(rec["id"], "weather_warning",
                                           store=store, on_date=MDATE,
                                           tournament=TNAME, alert="storm")
        assert d.get("programme_id") == pid
        # recovery runs through the real approval path inside the snapshot
        _, plan, results = rehearsal.rehearse_recovery(rec["id"], d["id"], store=store)
        assert results and all(r.get("decision") == "approved" for r in results)
        assert any(r.get("status") == "simulated" for r in results)
        # live store still untouched
        assert not store.find("disruption")
        assert not store.find("recovery_plan")
    finally:
        PROGRAMME.reset(tok)


# -- evidence pack ---------------------------------------------------------------------

def test_evidence_pack_labels(env):
    store, _ = env
    pid, tid, mid = seed(store)
    venue_and_docs(store, pid)
    medical(store, pid)
    tok = scoped(pid)
    try:
        pack = evidence.build_evidence_pack(store=store, tournament=TNAME)
    finally:
        PROGRAMME.reset(tok)
    assert pack["tournament"] == TNAME
    secs = pack["sections"]
    assert secs["venue_confirmations"]["items"]
    assert secs["medical"]["counts"]["verified"] >= 1
    assert secs["safety_signoff"]["counts"]["missing"] == 1
    blob = str(pack)
    assert "dob" not in blob.lower() or "date of birth" not in blob.lower()


def test_evidence_pack_provenance_and_hash(env):
    import hashlib
    import json as _json
    store, _ = env
    pid, tid, mid = seed(store)
    tok = scoped(pid)
    try:
        pack = evidence.build_evidence_pack(store=store, tournament=TNAME,
                                            generated_by="op@example.com")
        assert pack["generated_by"] == "op@example.com"
        assert pack["generated_at"] and pack["programme_id"] == pid
        assert pack["content_sha256"]

        def digest(p):
            body = {k: v for k, v in p.items() if k != "content_sha256"}
            return hashlib.sha256(
                _json.dumps(body, sort_keys=True, default=str)
                .encode("utf-8")).hexdigest()

        assert digest(pack) == pack["content_sha256"]
        tampered = dict(pack)
        tampered["tournament"] = "Tampered Cup"
        assert digest(tampered) != pack["content_sha256"]
    finally:
        PROGRAMME.reset(tok)


# -- public portal -------------------------------------------------------------------------

def test_public_portal_token_and_privacy(env):
    store, _ = env
    pid, tid, mid = seed(store)
    fully_ready(store, pid)
    # an unverified score must not appear; a verified one must
    tok = scoped(pid)
    try:
        store.update(mid, score_a=2, score_b=1, result_source="official",
                     result_pending_verification=True, status="completed")
        rec = portal.ensure_public_token(tid, store=store)
        token = rec["public_token"]
        pub = portal.public_tournament(token, store=store)
        assert pub and pub["name"] == TNAME
        fx = pub["fixtures"][0]
        assert fx["score_verified"] is False
        assert fx["score_a"] is None
        blob = str(pub).lower()
        for forbidden in ("guardian", "dob", "date_of_birth", "medical", "safeguard",
                          "contact", "phone", "email"):
            assert forbidden not in blob
        # verified score path — the verification must name a human reviewer
        # and carry the same score that is published
        store.add("result_verification", match=mid, reviewer="human",
                  score_a=2, score_b=1)
        store.update(mid, result_pending_verification=False)
        pub2 = portal.public_tournament(token, store=store)
        assert pub2["fixtures"][0]["score_verified"] is True
        assert pub2["fixtures"][0]["score_a"] == 2
        assert pub2["standings"]
        # a verification of a DIFFERENT score must not publish the current one
        store.update(mid, score_a=3)   # hypothetical drift; verified score is stale
        pub3 = portal.public_tournament(token, store=store)
        assert pub3["fixtures"][0]["score_verified"] is False
        store.update(mid, score_a=2)
        # revoke -> 404 behaviour
        portal.revoke_public_token(tid, store=store)
        assert portal.public_tournament(token, store=store) is None
    finally:
        PROGRAMME.reset(tok)


def test_public_portal_token_rotation(env):
    store, _ = env
    pid, tid, mid = seed(store)
    tok = scoped(pid)
    try:
        rec = portal.ensure_public_token(tid, store=store)
        old = rec["public_token"]
        rotated = portal.rotate_public_token(tid, store=store)
        new = rotated["public_token"]
        assert new and new != old
        assert rotated["public_token_rotations"] == 1
        # old link dead, new link live
        assert portal.public_tournament(old, store=store) is None
        assert portal.public_tournament(new, store=store)["name"] == TNAME
        # rotating again bumps the counter and kills the previous token
        again = portal.rotate_public_token(tid, store=store)
        assert again["public_token_rotations"] == 2
        assert portal.public_tournament(new, store=store) is None
        assert portal.public_tournament(again["public_token"], store=store)
    finally:
        PROGRAMME.reset(tok)


def test_public_portal_venue_requires_tournament_link(env):
    store, _ = env
    pid, tid, mid = seed(store)
    venue_and_docs(store, pid)
    tok = scoped(pid)
    try:
        # an untagged confirmed booking on the same dates must not leak venues
        v2 = store.add("venue", name="Secret Ground", city="Pune")
        store.add("booking", venue=v2["id"], date=MDATE, amount=1,
                  tournament="", status="confirmed", confirmed_at=now(),
                  confirmed_by="human")
        rec = portal.ensure_public_token(tid, store=store)
        pub = portal.public_tournament(rec["public_token"], store=store)
        names = [v["name"] for v in pub["venues"]]
        assert "Riverside Ground" in names
        assert "Secret Ground" not in names
    finally:
        PROGRAMME.reset(tok)


def test_public_portal_unknown_token(env):
    store, _ = env
    tok = scoped(None)
    try:
        assert portal.public_tournament("nope", store=store) is None
    finally:
        PROGRAMME.reset(tok)
