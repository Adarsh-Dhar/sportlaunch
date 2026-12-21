"""The policy gate. Every tool goes through here; prompts cannot override it.

R0 read, R1 internal write, R2 outbound (approved once per tool = campaign),
R3 money/booking/terms (approval of the exact arguments), R4 human decision.
"""
import functools, hashlib, inspect, json

from .runtime import AGENT, TASK, RT
from .store import now

REGISTRY = {}


class Blocked(Exception):
    pass


def envelope(status, data=None, error=None, **extra):
    base = dict(ok=status not in ("blocked", "failed"), status=status, data=data, error=error,
                simulated=RT.adapter.simulated, action_id=None, idempotency_key=None,
                approval_required=status == "needs_approval", audit_entry_id=None,
                source_refs=[], timestamp=now())
    base.update(extra)
    return base


def _digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


def execute(name, args):
    """Run an already authorised call exactly once, and audit it."""
    fn, tier = REGISTRY[name]
    key = _digest(name, args) if tier >= 2 else None
    action_id = f"action-{key}" if key else None
    if key:
        prior = RT.store.get(action_id)
        if prior and prior["state"] == "succeeded":
            return prior["result"]
        if prior and prior["state"] == "started":
            return envelope("blocked", error="Outcome of an earlier attempt is unknown. A human must check.",
                            action_id=action_id, idempotency_key=key)
        RT.store.add("action", id=action_id, state="started")
    try:
        result = envelope("succeeded", fn(**args), action_id=action_id, idempotency_key=key)
    except (Blocked, KeyError, ValueError) as exc:
        result = envelope("blocked", error=str(exc), action_id=action_id, idempotency_key=key)
    except Exception as exc:     # e.g. network error: outcome unknown, so the action stays "started"
        RT.store.add("audit", agent=AGENT.get(), task=TASK.get(), tool=name, args=args, result={"status": "failed"})
        return envelope("failed", error=f"{type(exc).__name__}: {exc}", action_id=action_id, idempotency_key=key)
    entry = RT.store.add("audit", agent=AGENT.get(), task=TASK.get(), tool=name, args=args, result=result)
    result["audit_entry_id"] = entry["id"]
    if key:
        RT.store.update(action_id, state="succeeded" if result["ok"] else "failed", result=result)
    return result


def _request_approval(name, args, tier):
    scope = f"campaign:{name}" if tier == 2 else f"exact:{_digest(name, args)}"
    found = RT.store.find("approval", scope=scope)
    if tier == 2 and any(a["decision"] == "approved" for a in found):
        return None
    if any(a["decision"] == "rejected" for a in found):
        return envelope("blocked", error="A human rejected this action.")
    pending = [a for a in found if a["decision"] == "pending" and a["args"] == args]
    approval = pending[0] if pending else RT.store.add(
        "approval", scope=scope, tool=name, args=args, tier=tier,
        agent=AGENT.get(), task=TASK.get(), decision="pending")
    return envelope("needs_approval", data={"approval_id": approval["id"]})


def decide(approval_id, approve):
    """Human-only entry point (CLI). Never exposed to an agent."""
    a = RT.store.get(approval_id)
    if not a or a["decision"] != "pending":
        raise ValueError("No pending approval with that id")
    RT.store.update(approval_id, decision="approved" if approve else "rejected", decided=now())
    result = None
    if approve:
        token, ttoken = AGENT.set(a["agent"]), TASK.set(a["task"])
        try:
            result = execute(a["tool"], a["args"])   # the system runs the exact approved call
        finally:
            AGENT.reset(token)
            TASK.reset(ttoken)
    task = RT.store.get(a["task"]) if a["task"] else None
    if task:
        note = f"Human {'approved' if approve else 'rejected'} {a['tool']}. Result: {json.dumps(result)[:600]}"
        still = RT.store.find("approval", task=a["task"], decision="pending")
        RT.store.update(a["task"], notes=task["notes"] + [note],
                        status="needs_approval" if still else "pending")
    return result


def tool(tier, check=None):
    def wrap(fn):
        name = fn.__name__
        REGISTRY[name] = (fn, tier)

        @functools.wraps(fn)
        def guarded(*a, **kw):
            args = dict(inspect.signature(fn).bind(*a, **kw).arguments)
            task = TASK.get()
            RT.calls[task] = RT.calls.get(task, 0) + 1
            if RT.calls[task] > RT.max_tool_calls:
                return envelope("blocked", error="Tool call limit reached for this task.")
            if tier >= 2:
                if tier == 2 and len(RT.store.find("interaction", direction="out")) >= RT.max_messages:
                    return envelope("blocked", error="Programme message limit reached.")
                if check:
                    try:
                        check(**args)
                    except (Blocked, KeyError, ValueError) as exc:
                        return envelope("blocked", error=str(exc))
                held = _request_approval(name, args, tier)
                if held:
                    return held
            return execute(name, args)

        guarded.__annotations__ = {**fn.__annotations__, "return": dict}
        return guarded
    return wrap
