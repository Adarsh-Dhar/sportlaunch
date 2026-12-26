"""Every agent calls every one of its tools through the real ADK runner (scripted model)."""
import asyncio
from datetime import date, timedelta

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from sportlaunch import agents, policy
from sportlaunch.adapters import Simulator
from sportlaunch.engine import Engine
from sportlaunch.runtime import RT
from sportlaunch.store import Store


class OneCall(BaseLlm):
    model: str = "fake"
    call: tuple = ()
    seen: list = []

    async def generate_content_async(self, llm_request, stream=False):
        replies = [p.function_response.response for c in llm_request.contents for p in c.parts or [] if p.function_response]
        self.seen[:] = replies
        part = types.Part(text="ok") if replies else types.Part(
            function_call=types.FunctionCall(name=self.call[0], args=self.call[1]))
        yield LlmResponse(content=types.Content(role="model", parts=[part]))


def test_every_tool_on_every_agent(tmp_path):
    store = Store(str(tmp_path / "a.db"))
    model = OneCall()
    engine = Engine(store, Simulator(store), model=model)
    store.add("programme", goal="g", budget=500000, mode="demo")
    used = set()

    def run(agent, tool, /, **args):
        used.add((agent, tool))
        task = store.add("task", agent=agent, objective=tool, depends_on=[], status="running", notes=[], attempts=0, summary="")
        model.call = (tool, args)
        asyncio.run(engine.ask(agent, "go", task["id"]))
        result = model.seen[0]
        if result["status"] == "needs_approval":
            result = policy.decide(result["data"]["approval_id"], True)
        assert result["status"] == "succeeded", (agent, tool, result["error"])
        engine.route()
        return result["data"]

    def reply(contact):
        return [i for i in store.find("interaction", direction="in") if i["contact"] == contact][-1]["id"]

    run("director", "create_task", agent="venue", objective="x", depends_on=[])
    run("director", "update_task", task_id=store.find("task", agent="venue")[0]["id"], status="cancelled", note="n")
    run("director", "request_user_input", question="Which city?")
    run("director", "get_programme_state")

    def outreach(agent, category):
        run(agent, "search_organisations", category=category, city="Pune")
        cid = run(agent, "find_contacts", name=f"Demo {agent} {category}", category=category)["id"]
        run(agent, "find_contact_email", organisation=f"Demo {agent} {category}")
        run(agent, "upsert_contact", name="Rep", category=category, email=f"{agent}@example.org", role="representative")
        run(agent, "send_email", contact_id=cid, subject="Hello", body="Hi")
        run(agent, "read_inbox")
        run(agent, "search_crm", category=category)
        return cid

    school = outreach("community", "school")
    ground = outreach("venue", "venue")
    funder = outreach("sponsorship", "sponsor")
    person = outreach("workforce", "umpire")
    shop = outreach("procurement", "supplier")
    medic = outreach("safety", "medical")

    run("finance", "create_budget", label="all", amount=400000)
    venue = run("venue", "save_venue", name="G", contact_id=ground)["id"]
    run("venue", "request_quote", venue_id=venue, on_date="2027-01-10")
    run("venue", "record_venue_quote", venue_id=venue, amount=12000, evidence_id=reply(ground))
    run("venue", "compare_quotes")
    early = run("venue", "confirm_booking", venue_id=venue, on_date="2027-01-10", amount=12000)["id"]
    run("venue", "mark_booking_confirmed", booking_id=early, evidence_id=reply(ground))
    run("venue", "cancel_booking", booking_id=early, reason="rain")

    sponsor = run("sponsorship", "save_sponsor", name="S", contact_id=funder, fit_reason="local")["id"]
    run("sponsorship", "submit_application", sponsor_id=sponsor, proposal_text="Please support us")
    run("sponsorship", "record_interest", sponsor_id=sponsor, evidence_id=reply(funder))
    run("sponsorship", "record_pledge", sponsor_id=sponsor, amount=1000, money_received=True)

    start = (date.today() + timedelta(days=5)).isoformat()
    run("tournament", "create_teams", tournament="t", team_names=list("ABCDEFGH"))
    matches = run("tournament", "generate_fixtures", tournament="t", start_date=start, matches_per_day=4)
    run("workforce", "staffing_matrix", tournament="t")
    for m in matches[:12]:
        run("tournament", "record_score", match_id=m["id"], runs_a=80, runs_b=60, simulated=True)
    run("tournament", "calculate_standings", tournament="t")
    run("tournament", "generate_bracket", tournament="t")
    for m in matches[12:14]:
        run("operations", "record_score", match_id=m["id"], runs_a=90, runs_b=50, simulated=True)
    final = run("tournament", "generate_bracket", tournament="t")[-1]
    assert "Winner" not in final["team_a"] + final["team_b"]

    run("workforce", "request_availability", contact_id=person, on_date="2027-01-10", role="umpire")
    shift = run("workforce", "assign_shift", contact_id=person, on_date="2027-01-10", role="umpire", evidence_id=reply(person))["id"]
    run("workforce", "record_staff_credential", contact_id=person, role="umpire", document="umpire cert")
    run("workforce", "verify_staff_qualification", contact_id=person, role="umpire")
    run("workforce", "cancel_assignment", assignment_id=shift, reason="ill")

    guardian = run("safeguarding", "upsert_contact", name="Parent", category="guardian", email="p@example.org", role="guardian")["id"]
    child = run("safeguarding", "register_participant", synthetic_name="Test Child", dob="2013-01-01",
                team="A", guardian_contact_id=guardian, tournament="t")["id"]
    run("safeguarding", "read_inbox")
    run("safeguarding", "search_crm", category="guardian")
    for day in sorted({m["date"] for m in matches}):
        run("safeguarding", "check_age", participant_id=child, on_date=day)
    run("safeguarding", "verify_participant_age", participant_id=child,
        source_checked="birth certificate sighted")
    run("safeguarding", "send_guardian_form", guardian_contact_id=guardian, message="Consent form")
    run("safeguarding", "record_consent", participant_id=child, evidence_id=reply(guardian))
    run("safeguarding", "verify_guardian_consent", participant_id=child, evidence_id=reply(guardian))
    run("safeguarding", "approve_participant", participant_id=child)
    run("safeguarding", "flag_record", participant_id=child, concern="c")

    run("procurement", "calculate_equipment", teams=8, matches=15)
    run("procurement", "request_supplier_quote", contact_id=shop, items="kit")
    run("procurement", "get_budget_balance")
    run("procurement", "place_order", supplier="S", items="kit", amount=18000)
    run("procurement", "record_equipment_requirement", tournament="t",
        item="match footballs", quantity=4, unit="balls")
    invoice = run("finance", "record_invoice", supplier="S", amount=18000)["id"]
    run("finance", "get_budget_balance")
    run("finance", "execute_payment", invoice_id=invoice, amount=18000)

    # Safety: full evidence workflow. Quotes are not coverage; humans verify.
    match_days = sorted({m["date"] for m in matches})
    tournament_date = match_days[0]
    # The venue booked for this tournament (on a real match date) is what venue
    # safety documents must come from.
    tour_booking = run("venue", "confirm_booking", venue_id=venue, on_date=tournament_date,
                       amount=12000, tournament="t")["id"]
    run("venue", "mark_booking_confirmed", booking_id=tour_booking, evidence_id=reply(ground))
    run("safety", "search_medical_providers", city="Pune")
    for day in match_days:
        run("safety", "request_medical_quote", contact_id=medic, on_date=day)
        run("safety", "record_medical_quote", contact_id=medic, on_date=day,
            amount=3000, evidence_id=reply(medic), details="first aid team", tournament="t")
        booking_med = run("safety", "record_medical_booking", contact_id=medic,
                          on_date=day, coverage="first aid team", evidence_id=reply(medic),
                          reference=f"BK-{day}", tournament="t")["id"]
        run("safety", "record_medical_credentials", booking_id=booking_med, document="first aid certificates",
            evidence_id=reply(medic), expires_at="2028-01-01")
        run("safety", "verify_medical_credentials", booking_id=booking_med, note="checked")
    run("safety", "check_medical_coverage", tournament="t")
    # Batch coverage tool: every date already has a confirmed booking, so this
    # must succeed as a no-op rather than duplicating coverage.
    run("safety", "book_medical_coverage", tournament="t", contact_id=medic,
        amount=3000, evidence_id=reply(medic))
    run("safety", "create_event_risk_assessment", tournament="t", hazards=[
        {"hazard": "heat", "likelihood": "medium", "severity": "high", "controls": "shade, water",
         "residual_risk": "low", "owner": "event lead"}])
    run("safety", "update_safety_check", tournament="t", check="first_aid_cover",
        status="pending_verification", note="booking confirmed")
    run("safety", "verify_safety_check", tournament="t", check="risk_assessment", note="reviewed")
    run("safety", "verify_safety_check", tournament="t", check="first_aid_cover", note="booking verified")
    docs = run("safety", "record_venue_documents_received", tournament="t", evidence_id=reply(ground),
               documents=[{"name": "public liability", "kind": "insurance", "expires_at": "2028-01-01"},
                          {"name": "evacuation plan", "kind": "fire"}])["document_ids"]
    run("safety", "verify_venue_documents", tournament="t", document_ids=docs, note="genuine")
    run("safety", "verify_safety_check", tournament="t", check="venue_documents", note="ok")
    run("safety", "record_weather_check", tournament="t", city="Pune")
    run("safety", "record_weather_decision", tournament="t", on_date=match_days[0],
        decision="proceed", note="forecast reviewed, no material alerts")
    run("safety", "verify_safety_check", tournament="t", check="weather", note="fresh forecast")
    run("safety", "create_emergency_response_plan", tournament="t", plan={
        "location": "Demo Ground River", "entrance": "Gate B", "coordinator": "Event Lead",
        "first_aid_contact": "Demo First Aid Unit", "medical_facility": "Demo Hospital",
        "access": "gate B", "evacuation": "north field", "comms": "whatsapp group",
        "escalation": "call 108", "recording": "incident book"})
    run("safety", "verify_safety_check", tournament="t", check="emergency_plan", note="ok")
    run("safety", "record_emergency_contacts", tournament="t", contacts=[
        {"name": "Lead", "role": "event_lead", "phone_or_email": "lead@example.org",
         "contact_id": person},
        {"name": "Medic", "role": "first_aid", "phone_or_email": store.get(medic)["email"]}])
    run("safety", "verify_safety_check", tournament="t", check="emergency_contacts", note="ok")
    # Staffing: football needs 1 referee + 2 assistant referees per match, all
    # with human-verified qualifications backed by credential records. Each
    # shift needs an availability reply for that exact date, role and tournament.
    run("workforce", "record_staff_credential", contact_id=person, role="referee", document="ref cert")
    run("workforce", "verify_staff_qualification", contact_id=person, role="referee")
    officials = [(person, "referee")]
    for i, role in enumerate(("assistant_referee", "assistant_referee")):
        cid = run("workforce", "upsert_contact", name=f"Official {i}", category="umpire",
                  email=f"official{i}@example.org", role="representative")
        run("workforce", "record_staff_credential", contact_id=cid["id"], role=role,
            document=f"assistant cert {i}")
        run("workforce", "verify_staff_qualification", contact_id=cid["id"], role=role)
        officials.append((cid["id"], role))
    for d in match_days:
        for cid, role in officials:
            run("workforce", "request_availability", contact_id=cid, on_date=d, role=role,
                tournament="t")
            run("workforce", "assign_shift", contact_id=cid, on_date=d, role=role,
                tournament="t", evidence_id=reply(cid))
    run("safety", "create_safety_checklist", tournament="t")
    run("safety", "designate_event_lead", contact_id=person, tournament="t")
    incident = run("safety", "escalate_safety_incident", tournament="t", severity="minor",
                   location="Boundary", description="child slipped")
    run("safety", "notify_event_lead", incident_id=incident["id"])
    run("safety", "get_incident_status", incident_id=incident["id"])
    run("safety", "escalate_unacknowledged_incident", incident_id=incident["id"])
    run("safety", "acknowledge_incident", incident_id=incident["id"], note="on site")
    run("safety", "record_incident_resolution", incident_id=incident["id"], resolution="first aid given")
    run("safety", "request_safety_signoff", tournament="t")
    run("safety", "safety_readiness_plan", tournament="t")

    run("operations", "create_run_sheet", tournament="t")
    run("safety", "invalidate_safety_signoff", tournament="t", reason="test")
    run("operations", "record_checkin", person="Team A", tournament="t")
    run("operations", "broadcast_update", contact_ids=[school], message="Time change")
    run("operations", "escalate_safety_incident", tournament="t", severity="minor",
        location="Gate", description="test 2")
    run("operations", "search_crm", category="school")
    # Official results: evidence-backed score, then human verification.
    for i, agent in enumerate(("tournament", "operations")):
        pm = store.add("match", tournament="t", stage="Extra", team_a="A", team_b="B",
                       date=f"2020-01-0{i + 1}", slot=90 + i, status="scheduled",
                       required_roles={"referee": 0})
        ev = store.add("scorecard", match=pm["id"], text=f"{pm['id']} A 2 - 1 B (scoreboard)")
        run(agent, "record_score", match_id=pm["id"], score_a=2, score_b=1,
            source="scoreboard", evidence_id=ev["id"])
        run(agent, "verify_match_result", match_id=pm["id"])
    run("impact", "calculate_impact")
    run("impact", "calculate_standings", tournament="t")
    run("impact", "generate_report", title="r", text="x")

    run("director", "assign_task", task_id=store.find("task", agent="venue")[0]["id"], agent="venue")
    dep_task = store.add("task", agent="venue", objective="dep check",
                         depends_on=[], status="pending", notes=[], attempts=0, summary="")
    run("director", "set_task_dependencies", task_id=dep_task["id"],
        depends_on=[], soft_depends_on=[store.find("task", agent="venue")[0]["id"]])
    run("director", "waive_dependency", task_id=dep_task["id"],
        dep_id=store.find("task", agent="venue")[0]["id"], reason="test waiver")
    run("director", "request_approval", action="a", details="d")
    for agent, cid in [("community", school), ("venue", ground), ("sponsorship", funder), ("workforce", person),
                       ("procurement", shop), ("safety", medic)]:
        run(agent, "draft_message", contact_id=cid, subject="s", body="b")
        run(agent, "classify_reply", interaction_id=reply(cid), label="other")
        run(agent, "schedule_follow_up", contact_id=cid, due_date="2027-01-01", note="n")
        org = run(agent, "upsert_organisation", name=agent, category="school", city="Pune")["id"]
        run(agent, "update_organisation", organisation_id=org, category="club", city="Mumbai")
        run(agent, "log_interaction", contact_id=cid, note="n")
        run(agent, "set_pipeline_stage", organisation_id=org, stage="interested", evidence_id=reply(cid))
    for agent in ("community", "venue"):
        run(agent, "web_search", query="q")
        run(agent, "search_places", query="ground", city="Pune")
        run(agent, "get_place_details", name="G")
        run(agent, "calculate_distance", lat1=18.5, lon1=73.8, lat2=18.6, lon2=73.9)
        run(agent, "get_weather", city="Pune", on_date="2027-01-10")
    for agent in ("sponsorship", "workforce", "procurement"):
        run(agent, "web_search", query="q")
    run("venue", "check_availability", venue_id=venue)
    run("venue", "hold_booking", venue_id=venue, on_date="2027-01-11")
    run("venue", "create_calendar_event", title="t", on_date="2027-01-10")
    run("operations", "create_calendar_event", title="u", on_date="2027-01-11")
    run("sponsorship", "score_sponsor_fit", supports_youth=True, supports_sport=True, local=False)
    run("sponsorship", "check_grant_eligibility", required=["a"], we_have=["a"])
    run("sponsorship", "generate_proposal", sponsor_id=sponsor, ask_amount=5000, benefits="logo")
    run("sponsorship", "track_deliverable", sponsor_id=sponsor, item="banner", delivered=False)
    run("tournament", "recommend_format", teams=8)
    run("tournament", "check_conflicts", tournament="t")
    run("tournament", "generate_certificates", tournament="t")
    form = run("safeguarding", "create_form", title="f", fields=["name", "dob"])["id"]
    run("safeguarding", "get_responses", form_id=form)
    run("safeguarding", "record_consent", participant_id=child, evidence_id=reply(guardian))
    run("safeguarding", "check_documents", participant_id=child)
    run("workforce", "check_qualification", contact_id=person)
    run("workforce", "find_replacement", role_category="umpire", excluding_contact_id=person)
    run("workforce", "build_staffing_matrix", tournament="t")
    run("workforce", "prepare_staffing_requests", tournament="t", contact_ids=[person])
    run("workforce", "process_availability_responses", tournament="t")
    run("workforce", "assign_available_staff", tournament="t")
    order = store.find("order")[0]["id"]
    run("procurement", "create_purchase_order", supplier="S", items="kit", amount=100)
    run("procurement", "track_delivery", order_id=order)
    run("procurement", "update_order_status", order_id=order, status="in_transit",
        note="dispatched", expected_delivery="2027-01-12")
    obligation = run("finance", "create_obligation", label="x", amount=100)["id"]
    run("finance", "record_commitment", label="x", amount=100,
        source_type="obligation", source_id=obligation)
    run("finance", "reconcile_invoice", invoice_id=invoice, order_id=order)
    run("operations", "record_incident", description="minor")
    for agent in ("community", "venue", "sponsorship", "workforce", "procurement", "safety"):
        run(agent, "opt_out_contact", contact_id=store.find("contact", email=f"{agent}@example.org")[0]["id"])

    for name in agents.SPECS:                       # shared tools on every specialist
        run(name, "get_programme_state")
        run(name, "request_user_input", question="q")
        run(name, "submit_result", status="done", summary="ok")

    wired = {(a, f.__name__) for a in ["director", *agents.SPECS] for f in agents.build(a, "x").tools}
    assert not wired - used, sorted(wired - used)
