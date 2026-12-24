"""Shared context: which store, adapter, agent and task a tool call belongs to."""
import os
from contextvars import ContextVar

AGENT: ContextVar[str] = ContextVar("agent", default="human")
TASK: ContextVar[str] = ContextVar("task", default="")
CALL: ContextVar[tuple] = ContextVar("call", default=(None, {}))
PROGRAMME: ContextVar[str | None] = ContextVar("programme", default=None)
# Set by Engine.work while a task lease is held: {"task_id", "attempt_id",
# "fencing_token", "owner"}. The policy gate refuses side effects when the
# lease has been lost, even if the agent keeps calling tools.
LEASE: ContextVar[dict | None] = ContextVar("lease", default=None)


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


# ---------------------------------------------------------------------------
# Model-call budgets. ADK's RunConfig.max_llm_calls caps LLM calls inside ONE
# agent turn; specialists like Workforce and Safety legitimately need far more
# than a research agent. Budgets are configurable per agent so a long
# specialist turn is not killed by the generic default.
# ---------------------------------------------------------------------------

# Global default for every agent (SPORTLAUNCH_MAX_LLM_CALLS).
MAX_LLM_CALLS = int(os.environ.get("SPORTLAUNCH_MAX_LLM_CALLS", "40"))

# Agents whose workflows fan out over many dates/roles/checks get a higher
# default; each can still be overridden individually.
_AGENT_LLM_DEFAULTS = {
    "director": 30,
    "workforce": 80,
    "safety": 80,
    "operations": 40,
    "tournament": 40,
    "safeguarding": 60,
}


def llm_call_budget(agent: str) -> int:
    """LLM calls allowed inside one turn for `agent`.

    Resolution order: SPORTLAUNCH_LLM_CALLS_<AGENT> env, per-agent default,
    then SPORTLAUNCH_MAX_LLM_CALLS."""
    env = os.environ.get(f"SPORTLAUNCH_LLM_CALLS_{(agent or '').upper()}")
    if env:
        try:
            return max(1, int(env))
        except ValueError:
            pass
    return _AGENT_LLM_DEFAULTS.get(agent or "", MAX_LLM_CALLS)
