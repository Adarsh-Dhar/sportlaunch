"""Shared context: which store, adapter, agent and task a tool call belongs to."""
from contextvars import ContextVar

AGENT: ContextVar[str] = ContextVar("agent", default="human")
TASK: ContextVar[str] = ContextVar("task", default="")


class RT:
    store = None
    adapter = None
    max_messages = 60       # per programme
    max_tool_calls = 40     # per task run
    calls: dict = {}
