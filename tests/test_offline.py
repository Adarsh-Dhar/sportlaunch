"""Runs the real ADK runner, tools, gate and engine with a scripted model (no API key)."""
import asyncio, json

from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from sportlaunch import agents, policy
from sportlaunch.adapters import Simulator
from sportlaunch.engine import Engine
from sportlaunch.runtime import RT
from sportlaunch.store import Store
from sportlaunch.tools import domain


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
    return store, Engine(store, Simulator(store), model=Fake())


def test_approval_pause_and_resume(tmp_path):
    store, engine = fresh(tmp_path)
    asyncio.run(engine.start("One tournament", 100000))
    assert store.find("task")[0]["status"] == "needs_approval"
    assert not store.find("interaction", direction="out")          # nothing left the system
    approval = store.find("approval", decision="pending")[0]
    assert policy.decide(approval["id"], True)["status"] == "succeeded"
    asyncio.run(engine.run())
    assert store.find("task")[0]["status"] == "done"
    assert len(store.find("interaction", direction="out")) == 1    # not sent twice
    assert len(store.find("interaction", direction="in")) == 1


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
                domain.record_score(m["id"], 80, 60)
        ko = domain.generate_bracket(t)["data"]
        assert len(ko) == final_count and ko[0]["team_a"] in names
