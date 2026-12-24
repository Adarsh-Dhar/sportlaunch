"""Matchday Control Tower, disruption recovery, rehearsal isolation,
evidence pack and public portal tests."""
import os

os.environ["SPORTLAUNCH_SECRET_KEY"] = "test-session-secret"

import pytest
from datetime import date, timedelta

import test_offline as T
from sportlaunch import ui
from sportlaunch.matchday import disruptions, evidence, portal, readiness, recovery, rehearsal
from sportlaunch.runtime import PROGRAMME, RT
from sportlaunch.store import now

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
                  tournament=TNAME, status="confirmed")
        for i, kind in enumerate(("safety", "insurance", "fire")):
            store.add("venue_doc", tournament=TNAME, name=f"doc-{kind}", doc_type=kind,
                      expires_at="2028-01-01", verified=True, verified_by="human",
                      verified_at=now())
        return v["id"]
    finally:
        PROGRAMME.reset(tok)


def medical(store, pid):
    tok = scoped(pid)
    try:
        c = store.add("contact", name="City Clinic", category="medical",
                      email="clinic@example.com")
        b = store.add("medical_booking", provider="City Clinic", provider_contact=c["id"],
                      on_date=MDATE, coverage="First aid cover", tournament=TNAME,
                      status="confirmed", human_confirmed=True, credentials_verified=True)
        store.add("medical_credential", booking=b["id"], document="paramedic-card",
                  verified=True, expires_at="2028-01-01")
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
        store.add("emergency_plan", tournament=TNAME, plan={"evacuation": "Gate B"})
        store.add("emergency_contacts", tournament=TNAME,
                  contacts=[{"name": "Event Lead", "phone": "999"}])
    finally:
        PROGRAMME.reset(tok)


def run_sheet(store, pid, tname=TNAME):
    tok = scoped(pid)
    try:
        ctx = readiness._ctx(store, tname)
        fp = readiness._fingerprint(ctx=ctx)
        signoff = store.add("signoff", tournament=tname, event_date=MDATE,
                            fingerprint=fp, assessment_version="v1",
                            approved_by="human", approved_at=now())
        return store.add("run_sheet", tournament=tname, signoff_id=signoff["id"],
                         match_ids=[m["id"] for m in ctx["matches"]])
    finally:
        PROGRAMME.reset(tok)


def order(store, pid):
    tok = scoped(pid)
    try:
        return store.add("order", supplier="Kit Co", items="bib set", amount=2000,
                         tournament=TNAME, status="delivered")
    finally:
        PROGRAMME.reset(tok)


def fully_ready(store, pid):
    venue_and_docs(store, pid)
    medical(store, pid)
    weather(store, pid)
    emergency(store, pid)
    run_sheet(store, pid)
    order(store, pid)
    official(store, pid, "Ref One", "referee")
    official(store, pid, "AR One", "assistant_referee")
    official(store, pid, "AR Two", "assistant_referee")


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
        assert store.get(a["id"])["status"] == "assigned"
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


def engine_adapter(store):
    from sportlaunch.adapters import Simulator
    return Simulator(store)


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
        # verified score path
        store.add("result_verification", match=mid, verified_by="human")
        store.update(mid, result_pending_verification=False)
        pub2 = portal.public_tournament(token, store=store)
        assert pub2["fixtures"][0]["score_verified"] is True
        assert pub2["fixtures"][0]["score_a"] == 2
        assert pub2["standings"]
        # revoke -> 404 behaviour
        portal.revoke_public_token(tid, store=store)
        assert portal.public_tournament(token, store=store) is None
    finally:
        PROGRAMME.reset(tok)


def test_public_portal_unknown_token(env):
    store, _ = env
    tok = scoped(None)
    try:
        assert portal.public_tournament("nope", store=store) is None
    finally:
        PROGRAMME.reset(tok)
