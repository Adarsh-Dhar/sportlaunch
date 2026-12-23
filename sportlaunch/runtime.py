"""Shared context: which store, adapter, agent and task a tool call belongs to."""
from contextvars import ContextVar

AGENT: ContextVar[str] = ContextVar("agent", default="human")
TASK: ContextVar[str] = ContextVar("task", default="")
CALL: ContextVar[tuple] = ContextVar("call", default=(None, {}))
PROGRAMME: ContextVar[str | None] = ContextVar("programme", default=None)


class RT:
    store = None
    adapter = None
    max_messages = 150      # per programme: officials alone need one availability
                            # request per person/role/date, so 60 is too low for
                            # a real tournament schedule
    max_tool_calls = 40     # per task run
    max_campaign_messages = 25   # per approved outreach campaign
    campaign_days = 7             # campaign approval lifetime
    calls: dict = {}
