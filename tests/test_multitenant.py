"""Multi-programme isolation on the shared database (SQLite test adapter —
same SQLAlchemy schema as PostgreSQL)."""
import asyncio

import pytest

from sportlaunch.runtime import PROGRAMME
from sportlaunch.store import DuplicateKey, Store
from sportlaunch.engine import Engine
from sportlaunch.adapters import Simulator


def fresh(tmp_path):
    return Store(str(tmp_path / "shared.db"))


def _prog(store, goal="g"):
    return store.add("programme", goal=goal, budget=1000, mode="demo")["id"]


def test_two_programmes_coexist(tmp_path):
    store = fresh(tmp_path)
    a = _prog(store, "programme A")
    b = _prog(store, "programme B")
    assert a != b
    assert {p["id"] for p in store.find("programme")} == {a, b}


def test_programme_scoping_isolates_records(tmp_path):
    store = fresh(tmp_path)
    a, b = _prog(store, "A"), _prog(store, "B")
    tok = PROGRAMME.set(a)
    try:
        t1 = store.add("task", agent="venue", objective="A work", depends_on=[],
                       status="pending", notes=[], attempts=0, summary="")
    finally:
        PROGRAMME.reset(tok)
    tok = PROGRAMME.set(b)
    try:
        t2 = store.add("task", agent="venue", objective="B work", depends_on=[],
                       status="pending", notes=[], attempts=0, summary="")
        # B cannot see or touch A's task
        assert all(t["id"] != t1["id"] for t in store.find("task"))
        assert store.get(t1["id"]) is None
        with pytest.raises(KeyError):
            store.update(t1["id"], status="done")
        assert store.kind_of(t1["id"]) is None
    finally:
        PROGRAMME.reset(tok)
    # Unscoped (human/CLI) sees both
    assert {t["id"] for t in store.find("task")} == {t1["id"], t2["id"]}
    assert store.get(t1["id"])["programme_id"] == a
    assert store.get(t2["id"])["programme_id"] == b


def test_programme_records_carry_foreign_key(tmp_path):
    store = fresh(tmp_path)
    a = _prog(store)
    tok = PROGRAMME.set(a)
    try:
        c = store.add("contact", name="X", category="venue", email="x@e.org",
                      role="representative", opted_out=False)
    finally:
        PROGRAMME.reset(tok)
    assert c["programme_id"] == a


def test_add_unique_is_programme_scoped(tmp_path):
    store = fresh(tmp_path)
    a, b = _prog(store, "A"), _prog(store, "B")
    for pid in (a, b):
        tok = PROGRAMME.set(pid)
        try:
            store.add_unique("commitment", "obligation:o1", amount=5, label="x",
                             source_type="obligation", source_id="o1")
        finally:
            PROGRAMME.reset(tok)
    # Same (kind, key) allowed once per programme
    tok = PROGRAMME.set(a)
    try:
        with pytest.raises(DuplicateKey):
            store.add_unique("commitment", "obligation:o1", amount=5, label="x",
                             source_type="obligation", source_id="o1")
    finally:
        PROGRAMME.reset(tok)


def test_tx_rolls_back(tmp_path):
    store = fresh(tmp_path)
    a = _prog(store)
    tok = PROGRAMME.set(a)
    try:
        with pytest.raises(RuntimeError):
            with store.tx():
                store.add("note", text="kept?", contact="")
                raise RuntimeError("boom")
        assert store.find("note") == []
        with store.tx():
            store.add("note", text="committed", contact="")
        assert len(store.find("note")) == 1
    finally:
        PROGRAMME.reset(tok)


def test_engine_starts_two_programmes_in_one_db(tmp_path):
    store = fresh(tmp_path)

    # Scripted model: no tool calls, so start() creates the programme and the
    # engine finds no tasks.
    from google.adk.models.base_llm import BaseLlm
    from google.adk.models.llm_response import LlmResponse
    from google.genai import types

    class Fake(BaseLlm):
        model: str = "fake"

        async def generate_content_async(self, llm_request, stream=False):
            yield LlmResponse(content=types.Content(role="model",
                                                    parts=[types.Part(text="ok")]))

    async def go():
        e1 = Engine(store, Simulator(store), model=Fake())
        await e1.start("First programme", 1000)
        e2 = Engine(store, Simulator(store), model=Fake(), programme_id=None)
        await e2.start("Second programme", 2000)
        return e1, e2

    e1, e2 = asyncio.run(go())
    assert e1.programme_id != e2.programme_id
    progs = store.find("programme")
    assert {p["id"] for p in progs} == {e1.programme_id, e2.programme_id}
    # Each engine's run was scoped to its own programme
    tok = PROGRAMME.set(e1.programme_id)
    try:
        assert all(t.get("programme_id") in (e1.programme_id, None)
                   for t in store.find("task"))
    finally:
        PROGRAMME.reset(tok)


def test_records_land_in_typed_tables(tmp_path):
    store = fresh(tmp_path)
    a = _prog(store)
    tok = PROGRAMME.set(a)
    try:
        store.add("match", tournament="t", team_a="A", team_b="B", date="2027-01-01")
        store.add("note", text="misc", contact="")   # catch-all records table
    finally:
        PROGRAMME.reset(tok)
    import sqlalchemy as sa
    from sportlaunch.models import MODELS
    s = store._session()
    assert s.scalar(sa.select(sa.func.count()).select_from(MODELS["matches"])) == 1
    assert s.scalar(sa.select(sa.func.count()).select_from(MODELS["records"])) == 1
    # locator resolves both
    assert store.kind_of(store.find("match")[0]["id"]) == "match"
    assert store.kind_of(store.find("note")[0]["id"]) == "note"
