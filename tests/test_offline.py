"""Runs the real ADK runner, tools, gate and engine with a scripted model (no API key)."""
import asyncio, json
from datetime import date, timedelta

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from sportlaunch import agents, policy
from sportlaunch.adapters import Simulator
from sportlaunch.engine import Engine
from sportlaunch.runtime import RT
from sportlaunch.store import Store
from sportlaunch.tools import core, domain


def results(req, name):
    return [p.function_response.response for c in req.contents for p in c.parts or []
            if p.function_response and p.function_response.name == name]


def script(req):
    text = req.config.system_instruction
    if "Programme Director of" in text:
        if not results(req, "create_task"):
            return "create_task", {"agent": "venue", "objective": "Get a ground quote", "depends_on": []}
        return None
    if results(req, "submit_result"):
        return None
    if not json.loads(req.contents[0].parts[0].text)["already_sent"]:
        if not results(req, "find_contacts"):
            return "find_contacts", {"name": "Demo Ground River", "category": "venue"}
        contact = results(req, "find_contacts")[0]["data"]["id"]
        if not results(req, "save_venue"):
            return "save_venue", {"name": "Demo Ground River", "contact_id": contact}
        if not results(req, "request_quote"):
            return "request_quote", {"venue_id": results(req, "save_venue")[0]["data"]["id"], "on_date": "2027-01-10"}
        held = results(req, "request_quote")[0]["status"] == "needs_approval"
        return "submit_result", {"status": "needs_approval" if held else "waiting", "summary": "quote requested"}
    return "submit_result", {"status": "done", "summary": "quote received"}


class Fake(BaseLlm):
    model: str = "fake"

    async def generate_content_async(self, llm_request, stream=False):
        call = script(llm_request)
        part = types.Part(function_call=types.FunctionCall(name=call[0], args=call[1])) if call else types.Part(text="ok")
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


def fresh(tmp_path):
    store = Store(str(tmp_path / "t.db"))
    RT.calls.clear()
    RT.max_tool_calls = 500          # direct tool calls in tests are not agent loops
    return store, Engine(store, Simulator(store), model=Fake())


def test_approval_pause_and_resume(tmp_path):
    store, engine = fresh(tmp_path)
    asyncio.run(engine.start("One tournament", 100000))
    # The deterministic bootstrap guarantees all 11 specialist tasks exist.
    agents_done = {t["agent"] for t in store.find("task")}
    assert {"community", "venue", "sponsorship", "tournament", "workforce",
            "safeguarding", "procurement", "finance", "operations",
            "impact", "safety"} <= agents_done
    # Two venue tasks can exist: the auto-created skeleton (blocked behind the
    # failed tournament dep) and the director's own. Pick the director's.
    venue_task = next(t for t in store.find("task", agent="venue")
                      if t["objective"] == "Get a ground quote")
    assert venue_task["status"] == "needs_approval"
    venue_out = [i for i in store.find("interaction", direction="out")
                 if i.get("task") == venue_task["id"]]
    assert not venue_out                                   # nothing left the system
    approval = next(a for a in store.find("approval", decision="pending")
                    if a.get("task") == venue_task["id"])
    assert policy.decide(approval["id"], True)["status"] == "succeeded"
    asyncio.run(engine.run())
    assert store.get(venue_task["id"])["status"] == "done"
    venue_out = [i for i in store.find("interaction", direction="out")
                 if i.get("task") == venue_task["id"]]
    venue_in = [i for i in store.find("interaction", direction="in")
                if i.get("task") == venue_task["id"]]
    assert len(venue_out) == 1                             # not sent twice
    assert len(venue_in) == 1


def test_gate_money_and_safety(tmp_path):
    store, _ = fresh(tmp_path)
    store.add("programme", goal="g", budget=1000, mode="demo")
    domain.create_budget("venue", 1000)
    held = domain.place_order("Demo", "balls", 5000)
    assert held["status"] == "needs_approval"
    assert policy.decide(held["data"]["approval_id"], True)["status"] == "blocked"   # over budget
    assert domain.request_safety_signoff("t1")["status"] == "blocked"    # refused before asking a human
    assert domain.create_budget("extra", 1)["status"] == "blocked"


def test_fixtures():
    matches = domain.schedule([f"T{i}" for i in range(8)], "2027-01-10", 4)
    assert len(matches) == 15 and matches[-1]["stage"] == "Final"
    for day in {m["date"] for m in matches}:
        names = [n for m in matches if m["date"] == day and m["stage"].startswith("Group") for n in (m["team_a"], m["team_b"])]
        assert all(names.count(n) <= 2 for n in names)
    assert len(domain.schedule(list("ABCD"), "2027-01-10", 2)) == 7


def test_every_agent_builds_with_valid_tool_schemas():
    for name in ["director", *agents.SPECS]:
        for fn in agents.build(name, "gemini-3.8-flash").tools:
            from google.adk.tools.function_tool import FunctionTool
            assert FunctionTool(fn)._get_declaration().name == fn.__name__


def test_tournament_to_final(tmp_path):
    fresh(tmp_path)
    for names, final_count in ((list("ABCDEFGH"), 3), (list("WXYZ"), 1)):
        t = names[0]
        domain.create_teams(t, names)
        domain.generate_fixtures(t, "2027-01-10", 4)
        for m in RT.store.find("match", tournament=t):
            if m["stage"].startswith("Group"):
                domain.record_score(m["id"], 80, 60, simulated=True)
        ko = domain.generate_bracket(t)["data"]
        assert len(ko) == final_count and ko[0]["team_a"] in names


# --- Campaign approvals, threading and quarantine -------------------------

def _contact(store, email, **kw):
    return store.add("contact", name=kw.pop("name", "Rep"), category=kw.pop("category", "venue"),
                     email=email, role="representative", opted_out=False, **kw)


def _approve(result):
    assert result["status"] == "needs_approval", result
    return policy.decide(result["data"]["approval_id"], True)


def test_campaign_approval_isolation(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    a = _contact(store, "a@example.org")
    b = _contact(store, "b@example.org", name="Other", category="sponsor")

    first = core.send_email(a["id"], "Hello", "body one")
    assert first["status"] == "needs_approval"
    assert _approve(first)["status"] == "succeeded"

    # Same recipient + same content reuses the campaign (idempotent, no resend)
    again = core.send_email(a["id"], "Hello", "body one")
    assert again["status"] == "succeeded"
    assert len(store.find("interaction", direction="out")) == 1

    # A different recipient needs its own approval
    other = core.send_email(b["id"], "Hello", "body one")
    assert other["status"] == "needs_approval"
    # A materially different message needs its own approval
    changed = core.send_email(a["id"], "Hello", "body two")
    assert changed["status"] == "needs_approval"


def test_opt_out_blocks_sending(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    c = _contact(store, "o@example.org")
    ok = _approve(core.send_email(c["id"], "Hi", "x"))
    assert ok["status"] == "succeeded"
    core.opt_out_contact(c["id"])
    blocked = _approve(core.send_email(c["id"], "Hi again", "y"))
    assert blocked["status"] == "blocked"
    assert "opted out" in blocked["error"]
    assert len(store.find("interaction", direction="out")) == 1


def test_reply_threading_and_quarantine(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    c = _contact(store, "venue@example.org")
    task = store.add("task", agent="venue", objective="book", depends_on=[],
                     status="waiting", notes=[], attempts=0, summary="")
    store.add("interaction", direction="out", contact=c["id"], task=task["id"],
              subject="Quote", body="...", gmail_thread_id="thr-1",
              rfc_message_id="<orig@sportlaunch>", simulated=False)

    # Correct reply via thread id wakes the task
    store.add("event", source="venue@example.org", text="confirmed", task="", contact="",
              thread_id="thr-1", in_reply_to="<orig@sportlaunch>", references="",
              handled=False, simulated=False)
    engine.route()
    assert store.get(task["id"])["status"] == "pending"
    ins = store.find("interaction", direction="in")
    assert len(ins) == 1 and ins[0]["task"] == task["id"] and ins[0]["contact"] == c["id"]

    # Duplicate delivery is not processed twice
    store.add("event", source="venue@example.org", text="confirmed again", task=task["id"],
              contact=c["id"], handled=False, simulated=True)
    engine.route()
    assert len(store.find("interaction", direction="in")) == 2   # simulator path adds one
    store.update(store.find("event", handled=False)[0]["id"], handled=True) if store.find("event", handled=False) else None

    # Unknown sender cannot update the task even with a forged task tag
    store.add("event", source="stranger@evil.org", text="yes confirmed", task=task["id"],
              contact="", thread_id="thr-1", handled=False, simulated=False)
    engine.route()
    assert store.get(task["id"])["status"] == "pending"         # unchanged by quarantine
    assert store.find("quarantine") and not store.find("interaction", direction="in", source="stranger@evil.org")

    # Right thread, wrong sender is also quarantined
    store.add("event", source="other@example.org", text="hi", task="", contact="",
              thread_id="thr-1", handled=False, simulated=False)
    engine.route()
    assert len(store.find("quarantine")) == 2


# --- Safety evidence model -------------------------------------------------

def _reply(store, contact_id):
    return store.find("interaction", direction="in", contact=contact_id)[-1]["id"]


def _outbound(store, contact_id, subject=""):
    return [i for i in store.find("interaction", direction="out", contact=contact_id)
            if not subject or subject in (i.get("subject") or "")]


def _inbound(store, contact_id, text="ok", request=None):
    """A simulated inbound reply, correlated to the contact's latest outbound
    (or the given request interaction id). Source is the contact's real email."""
    c = store.get(contact_id)
    if request is None:
        outs = _outbound(store, contact_id)
        request = outs[-1]["id"] if outs else ""
    return store.add("interaction", direction="in", source=c["email"], text=text,
                     contact=contact_id, reply_to_interaction_id=request,
                     simulated=True)["id"]


def _approve_if_needed(result):
    if result["status"] == "needs_approval":
        return policy.decide(result["data"]["approval_id"], True)
    return result


def _send_and_reply(store, engine, contact_id, tool, kwargs, subject=""):
    """Run an R2 tool through approval, then import the simulator's reply."""
    res = _approve_if_needed(tool(**kwargs))
    assert res["status"] == "succeeded", res
    engine.route()
    return res


def _make_tournament(store, engine, days_ahead=5):
    """Teams, fixtures and a fully staffed match day (football: 1 referee +
    2 assistant referees per match date)."""
    start = (date.today() + timedelta(days=days_ahead)).isoformat()
    prog = store.find("programme")[0]
    store.update(prog["id"], budget=max(prog.get("budget", 0), 200000))
    domain.create_teams("t", ["A", "B", "C", "D"])
    matches = domain.generate_fixtures("t", start, 2)["data"]
    domain.create_budget("all", 150000)
    medic = _contact(store, "medic@example.org", category="medical", name="MedCo")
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
    return matches, medic, officials[0][0]


def _book_venue(store, engine, tournament, on_date, amount=12000):
    """Full venue flow: quote request -> quote -> booking -> confirmed booking."""
    venue = store.find("contact", email="venue@example.org")[0]
    vid = domain.save_venue("Game Ground", venue["id"])["data"]["id"]
    _send_and_reply(store, engine, venue["id"], domain.request_quote,
                    {"venue_id": vid, "on_date": on_date})
    domain.record_venue_quote(vid, amount, _reply(store, venue["id"]))
    booking = _approve_if_needed(domain.confirm_booking(vid, on_date, amount,
                                                        tournament=tournament))
    assert booking["status"] == "succeeded", booking
    engine.route()
    res = _approve_if_needed(domain.mark_booking_confirmed(
        booking["data"]["id"], _reply(store, venue["id"])))
    assert res["status"] == "succeeded", res
    return vid, booking["data"]["id"]


def _verify_all(store, engine, t="t"):
    """Drive every mandatory check to verified with real evidence."""
    matches = store.find("match", tournament=t)
    match_date = sorted({m["date"] for m in matches})[0]
    medic = store.find("contact", email="medic@example.org")[0]
    _book_venue(store, engine, t, match_date)
    for d in sorted({m["date"] for m in matches}):
        _send_and_reply(store, engine, medic["id"], domain.request_medical_quote,
                        {"contact_id": medic["id"], "on_date": d})
        evid = _reply(store, medic["id"])
        domain.record_medical_quote(medic["id"], d, 3000, evid, tournament=t)
        booking = _approve_if_needed(domain.record_medical_booking(
            medic["id"], d, "first aid team", evid, tournament=t))
        assert booking["status"] == "succeeded", booking
        domain.record_medical_credentials(booking["data"]["id"], "certificates", evid)
        _approve_if_needed(domain.verify_medical_credentials(booking["data"]["id"]))
    domain.update_safety_check(t, "first_aid_cover", "pending_verification")
    venue = store.find("contact", email="venue@example.org")[0]
    docs = domain.record_venue_documents_received(
        t, [{"name": "insurance", "kind": "insurance"}], _reply(store, venue["id"]))["data"]["document_ids"]
    _approve_if_needed(domain.verify_venue_documents(t, docs))
    domain.record_weather_check(t, "Pune")
    domain.create_emergency_response_plan(t, {k: "x" for k in
        ("location", "entrance", "coordinator", "first_aid_contact", "medical_facility",
         "access", "evacuation", "comms", "escalation", "recording")})
    domain.record_emergency_contacts(t, [
        {"name": "L", "role": "event_lead", "phone_or_email": "l@x.org",
         "contact_id": store.find("contact", email="off0@example.org")[0]["id"]},
        {"name": "F", "role": "first_aid", "phone_or_email": "medic@example.org"}])
    domain.create_event_risk_assessment(t, [{"hazard": "heat", "likelihood": "m", "severity": "h",
                                             "controls": "water", "residual_risk": "l", "owner": "lead"}])
    for c in domain.CHECKS:
        _approve_if_needed(domain.verify_safety_check(t, c))
    return store.find("medical_booking", tournament=t)[0]


def test_safety_signoff_requires_verified_evidence(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    _contact(store, "venue@example.org")
    _make_tournament(store, engine)

    # Nothing recorded: blocked before a human is even asked
    assert domain.request_safety_signoff("t")["status"] == "blocked"
    assert domain.create_run_sheet("t")["status"] == "blocked"

    _verify_all(store, engine)
    held = domain.request_safety_signoff("t")
    assert held["status"] == "needs_approval"
    signoff = policy.decide(held["data"]["approval_id"], True)
    assert signoff["status"] == "succeeded"
    assert signoff["data"]["approved_by"] == "human"
    assert signoff["data"]["fingerprint"]
    assert domain.create_run_sheet("t")["status"] == "succeeded"


def test_safety_quote_is_not_coverage(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    _contact(store, "venue@example.org")
    matches, medic, person = _make_tournament(store, engine)
    d0 = matches[0]["date"]
    _send_and_reply(store, engine, medic["id"], domain.request_medical_quote,
                    {"contact_id": medic["id"], "on_date": d0})
    domain.record_medical_quote(medic["id"], d0, 100, _reply(store, medic["id"]),
                                tournament="t")                    # quote only
    # verify everything else quickly by faking the remaining checks
    for c in ("risk_assessment", "venue_documents", "weather", "emergency_plan", "emergency_contacts"):
        domain._set_check("t", c, "verified")
    domain.update_safety_check("t", "first_aid_cover", "pending_verification")
    _approve_if_needed(domain.verify_safety_check("t", "first_aid_cover"))
    blocked = domain.request_safety_signoff("t")
    assert blocked["status"] == "blocked" and "first_aid" in blocked["error"]


def test_safety_unverified_document_blocks_signoff(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    venue = _contact(store, "venue@example.org")
    _make_tournament(store, engine)
    _verify_all(store, engine)
    # A new unverified document arrival re-opens the check
    domain.record_venue_documents_received("t", [{"name": "new insurance"}],
                                          _reply(store, venue["id"]))
    assert domain.request_safety_signoff("t")["status"] == "blocked"


def test_safety_signoff_invalidated_by_change(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    _contact(store, "venue@example.org")
    _make_tournament(store, engine)
    _verify_all(store, engine)
    held = domain.request_safety_signoff("t")
    policy.decide(held["data"]["approval_id"], True)
    assert domain.create_run_sheet("t")["status"] == "succeeded"
    # An unrelated venue does NOT invalidate this tournament's sign-off
    store.add("venue", name="Brand New Ground", contact="x", stage="identified")
    assert domain.create_run_sheet(
        "t", logical_operation_key="after-unrelated-venue")["status"] == "succeeded"
    # A material change to this tournament's evidence does
    domain.record_incident("stray ball", tournament="t")
    assert domain.create_run_sheet(
        "t", logical_operation_key="after-incident")["status"] == "blocked"
    domain.invalidate_safety_signoff("t", "incident")
    assert domain.create_run_sheet(
        "t", logical_operation_key="after-invalidate")["status"] == "blocked"


def test_safety_critical_incident_blocks_signoff(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    _contact(store, "venue@example.org")
    _make_tournament(store, engine)
    _verify_all(store, engine)
    lead = store.find("contact", email="off0@example.org")[0]
    _approve_if_needed(domain.designate_event_lead(lead["id"], "t"))
    domain.escalate_safety_incident("t", "critical", "Pitch", "child collapsed")
    assert store.find("notification")                          # lead was notified
    blocked = domain.request_safety_signoff("t")
    assert blocked["status"] == "blocked" and "critical" in blocked["error"]
    inc = store.find("incident", severity="critical")[0]
    _approve_if_needed(domain.acknowledge_incident(inc["id"]))
    domain.record_incident_resolution(inc["id"], "hospital, stable")
    held = domain.request_safety_signoff("t")
    assert held["status"] == "needs_approval"


def test_worker_cycle(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=1000, mode="demo")
    asyncio.run(engine.worker(interval=0, max_cycles=1))   # one poll cycle, no work pending


# --- Audit fixes: sign-off versioning, per-date weather, scoping, evidence ---------

def _signed_off(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    _contact(store, "venue@example.org")
    _make_tournament(store, engine)
    _verify_all(store, engine)
    held = domain.request_safety_signoff("t")
    assert held["status"] == "needs_approval", held
    assert policy.decide(held["data"]["approval_id"], True)["status"] == "succeeded"
    assert domain.create_run_sheet("t")["status"] == "succeeded"
    return store


def test_signoff_invalidated_by_new_evidence(tmp_path):
    store = _signed_off(tmp_path)
    # A new incident after sign-off changes the assessment version.
    domain.record_incident("stray ball", tournament="t")
    assert domain.create_run_sheet(
        "t", logical_operation_key="post-incident")["status"] == "blocked"


def test_signoff_rechecks_readiness(tmp_path):
    store = _signed_off(tmp_path)
    # Un-verifying a check after sign-off blocks the run sheet even with matching ids.
    domain._set_check("t", "emergency_plan", "failed")
    assert domain.create_run_sheet(
        "t", logical_operation_key="post-unverify")["status"] == "blocked"


def test_weather_needs_every_event_date(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    _contact(store, "venue@example.org")
    _make_tournament(store, engine, days_ahead=20)  # beyond the 14-day window
    _verify_all(store, engine)
    blocked = domain.request_safety_signoff("t")
    assert blocked["status"] == "blocked" and "weather" in blocked["error"]


def test_weather_rolling_recheck_per_date(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    _contact(store, "venue@example.org")
    matches, *_ = _make_tournament(store, engine)
    res = domain.record_weather_check("t", "Pune")
    assert res["data"]["checks"] == len({m["date"] for m in matches})
    # Drop the forecast for one date: that day is no longer covered.
    last = sorted({m["date"] for m in matches})[-1]
    for w in store.find("weather_check", tournament="t", on_date=last):
        store.delete(w["id"])
    ok, why = domain._weather_ok("t")
    assert not ok and last in why


def test_medical_coverage_is_tournament_scoped(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    _contact(store, "venue@example.org")
    _make_tournament(store, engine)
    _verify_all(store, engine)
    domain.create_teams("t2", ["W", "X", "Y", "Z"])
    domain.generate_fixtures("t2", "2027-02-01", 2)
    cov = domain.check_medical_coverage("t2")
    assert cov["data"]["covered"] is False and cov["data"]["gaps"]


def test_staffing_is_tournament_scoped(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    domain.create_teams("t", ["A", "B", "C", "D"])
    matches = domain.generate_fixtures("t", "2027-02-01", 2)["data"]
    c = _contact(store, "ump@example.org", category="umpire")
    for d in sorted({m["date"] for m in matches}):
        _send_and_reply(store, engine, c["id"], domain.request_availability,
                        {"contact_id": c["id"], "on_date": d, "role": "umpire",
                         "tournament": "other-event"})
        domain.assign_shift(c["id"], d, "umpire", _reply(store, c["id"]),
                            tournament="other-event")
    derived = domain._derived_checks("t")
    assert derived["staffing"] != "verified"      # another event's staff do not count


def test_booking_evidence_must_be_from_venue(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    venue = _contact(store, "venue@example.org")
    other = _contact(store, "other@example.org", name="Other", category="venue")
    domain.create_budget("all", 10000)
    vid = domain.save_venue("Ground", venue["id"])["data"]["id"]
    _approve(domain.request_quote(vid, "2027-01-10"))
    engine.route()                                   # import the simulator's reply
    domain.record_venue_quote(vid, 5000, _reply(store, venue["id"]))
    booking = _approve(domain.confirm_booking(vid, "2027-01-10", 5000))["data"]["id"]
    engine.route()
    wrong = _inbound(store, other["id"], "sure, confirmed")
    res = _approve_if_needed(domain.mark_booking_confirmed(booking, wrong))
    assert res["status"] == "blocked" and "expected contact" in res["error"]
    right = _inbound(store, venue["id"], "confirmed")
    assert _approve_if_needed(domain.mark_booking_confirmed(booking, right))["status"] == "succeeded"


def test_campaign_approval_binds_recipient_email(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=1000, mode="demo")
    c = _contact(store, "venue@example.org")
    held = core.send_email(c["id"], "Hi", "body")
    assert held["status"] == "needs_approval"
    a = store.find("approval", decision="pending")[0]
    assert a["campaign"]["approved_recipients"] == ["venue@example.org"]


def test_expired_campaign_cannot_be_approved(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=1000, mode="demo")
    c = _contact(store, "venue@example.org")
    held = core.send_email(c["id"], "Hi", "body")
    a = store.find("approval", decision="pending")[0]
    store.update(a["id"], expires_at="2000-01-01T00:00:00+00:00")
    try:
        policy.decide(a["id"], True)
        assert False, "expired approval was granted"
    except ValueError:
        pass
    assert store.get(a["id"])["decision"] == "rejected"


def test_sport_neutral_equipment_and_scores(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="Cricket tournament in Pune", budget=10000, mode="demo")
    assert domain.calculate_equipment(8, 15)["data"]["sport"] == "cricket"
    assert "stump_sets" in domain.calculate_equipment(8, 15)["data"]
    store.update(store.find("programme")[0]["id"], goal="Football tournament in Mumbai")
    eq = domain.calculate_equipment(8, 15)["data"]
    assert eq["sport"] == "football" and "footballs" in eq and "stump_sets" not in eq
    domain.create_teams("t", list("ABCD"))
    m = domain.generate_fixtures("t", "2027-02-01", 2)["data"][0]
    domain.record_score(m["id"], score_a=2, score_b=1, simulated=True)
    assert domain.calculate_standings("t")["data"]


def test_signoff_accepts_event_date_arg(tmp_path):
    store, engine = fresh(tmp_path)
    store.add("programme", goal="g", budget=10000, mode="demo")
    res = domain.request_safety_signoff("t", event_date="2027-01-01")
    assert res["status"] == "blocked"      # readiness fails cleanly, no TypeError
