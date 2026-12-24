"""The policy gate. Every tool goes through here; prompts cannot override it.

R0 read, R1 internal write, R2 outbound (approved once per OutreachCampaign:
exact recipient + template + content version, capped and expiring),
R3 money/booking/terms (approval of the exact arguments), R4 human decision.
"""
import functools, hashlib, inspect, json, os
from datetime import datetime, timedelta, timezone

from . import leases, mail
from .runtime import AGENT, CALL, LEASE, PROGRAMME, TASK, RT
from .store import DuplicateKey, now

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


def _lease_precondition(tier):
    """A worker executing under a task lease must still own it before any
    side effect. Returns a blocked envelope when the lease was lost — the
    agent may keep calling tools, but nothing may be written."""
    if tier < 1:
        return None                          # R0 reads need no lease
    lease = LEASE.get()
    if not lease or not lease.get("task_id"):
        return None                          # no lease context (human/CLI path)
    if lease["task_id"] != TASK.get():
        return None
    if not leases.still_owns(RT.store, lease["task_id"],
                             lease.get("attempt_id"),
                             lease.get("fencing_token"),
                             owner=lease.get("owner")):
        return envelope("blocked",
                        error="Task lease lost; refusing further side effects.")
    return None


def execute(name, args, nonce=""):
    """Run an already authorised call exactly once, and audit it.

    ``nonce`` distinguishes executions authorised by different approvals: a
    human approving the same tool call a second time (e.g. re-verifying a
    safety check that was re-opened) must actually re-run the tool, not replay
    the first approval's cached result. For R1 writes the nonce is folded
    into the operation key for the same reason.

    Idempotency: R2+ keys include the campaign identity (unchanged);
    R1 internal writes are keyed on tenant programme + task + tool +
    canonical arguments + logical operation key, so a provider retry that
    replays the same tool call cannot duplicate assignments, organisations
    or other internal records. R0 reads are never recorded."""
    fn, tier = REGISTRY[name]
    held = _lease_precondition(tier)
    if held is not None:
        return held
    pid = PROGRAMME.get() or "global"
    task_id = TASK.get() or ""
    logical = ""
    if tier == 1:
        # Reserved, non-signature key: an explicit new logical operation is
        # the ONLY way to intentionally repeat an identical R1 write.
        logical = str(args.pop("logical_operation_key", "") or "")
    if tier >= 2:
        # The campaign (recipients + template + content + sender mailbox) is
        # part of the action identity: the same tool call approved under a
        # different campaign must actually run, not replay a cached result.
        try:
            key = _digest(name, args, campaign(args, name)["campaign_id"])
        except Exception:
            key = _digest(name, args)
    elif tier == 1:
        canonical = json.dumps(args, sort_keys=True, default=str)
        key = _digest("r1", pid, task_id, name, canonical, logical, nonce)
    else:
        key = None
    # Action ids are globally unique, so include the programme: identical calls
    # in two programmes must not collide on the same action record.
    action_id = f"action-{pid}-{key}" if key else None
    if key:
        # Atomic claim: the action id is claimed through the idempotency_keys
        # table (unique per programme+scope+key) or, for a safe retry of a
        # 'failed' action, through a conditional UPDATE on state. Two workers
        # racing the same call can never both pass — the loser re-reads the
        # record the winner just created and replays/blocks instead of
        # executing the side effect twice.
        claimed = False
        for _ in range(5):
            prior = RT.store.get(action_id)
            # A new human approval (different nonce) authorises re-execution even
            # when an identical call already succeeded — e.g. a safety check that
            # was verified, re-opened and approved for verification again. A prior
            # run authorised by nobody (authorised_by=None, e.g. executed through
            # an already-live approval) must also yield to a fresh approval nonce;
            # only an empty nonce (repeat call under the same live approval)
            # replays the stored result.
            reapproved = bool(nonce) and prior is not None \
                and prior.get("authorised_by") != nonce
            if prior is not None and not reapproved:
                state = prior.get("state")
                if state == "succeeded":
                    return prior["result"]
                if state != "failed":
                    # started / unknown / abandoned: never blindly re-run.
                    return envelope(
                        "blocked",
                        error="Outcome of an earlier attempt is unknown. A human must reconcile it.",
                        action_id=action_id, idempotency_key=key)
                # state == "failed": the write never landed; claim a safe retry.
            if prior is not None and reapproved:
                RT.store.add("action", id=action_id, state="started",
                             authorised_by=nonce)
                claimed = True
                break
            if prior is None:
                try:
                    RT.store.add_unique(
                        "action", action_id, id=action_id, state="started",
                        authorised_by=nonce or None)
                    claimed = True
                    break
                except DuplicateKey:
                    continue                    # lost the insert race; re-read
            else:
                won = RT.store.update_where(
                    action_id, {"state": "failed"}, state="started",
                    authorised_by=nonce or None)
                if won is not None:
                    claimed = True
                    break
                # lost the retry race; loop re-reads the new state
        if not claimed:
            return envelope(
                "blocked",
                error="Outcome of an earlier attempt is unknown. A human must reconcile it.",
                action_id=action_id, idempotency_key=key)
    try:
        result = envelope("succeeded", fn(**args), action_id=action_id, idempotency_key=key)
    except (Blocked, KeyError, ValueError) as exc:
        result = envelope("blocked", error=str(exc), action_id=action_id, idempotency_key=key)
    except Exception as exc:     # e.g. network error: outcome unknown, so the action stays "started"
        RT.store.add("audit", agent=AGENT.get(), task=TASK.get(), tool=name, args=args, result={"status": "failed"})
        if key:
            RT.store.update(action_id, state="unknown")
        return envelope("failed", error=f"{type(exc).__name__}: {exc}", action_id=action_id, idempotency_key=key)
    entry = RT.store.add("audit", agent=AGENT.get(), task=TASK.get(), tool=name, args=args, result=result)
    result["audit_entry_id"] = entry["id"]
    if key:
        RT.store.update(action_id, state="succeeded" if result["ok"] else "failed", result=result)
    return result


def reconcile_action(action_id, outcome, result=None):
    """Human-only: resolve an action record stuck in 'started'/'unknown' after
    a crash or ambiguous failure. outcome: 'succeeded' (with the stored
    result), 'failed' (safe to retry) or 'abandoned' (never retry this key)."""
    a = RT.store.get(action_id)
    if not a:
        raise ValueError("unknown action id")
    if a.get("state") not in ("started", "unknown"):
        raise ValueError(f"action is {a.get('state')}, not reconcilable")
    RT.store.update(action_id, state=outcome, result=result)
    return RT.store.get(action_id)


def _resolve_email(ref):
    """A contact id or an email address -> lowercase email, or None."""
    if not ref:
        return None
    ref = str(ref)
    if "@" in ref:
        return ref.lower()
    c = RT.store.get(ref)
    return ((c or {}).get("email") or "").lower() or None


def _recipients(args):
    """Every real destination address an R2 call will reach, sorted and deduplicated."""
    out = []
    ids = args.get("contact_ids")
    if isinstance(ids, list):
        for i in ids:
            e = _resolve_email(i)
            if e:
                out.append(e)
    for key in ("contact_id", "guardian_contact_id"):
        e = _resolve_email(args.get(key))
        if e:
            out.append(e)
    for key in ("venue_id", "sponsor_id"):
        rec = RT.store.get(args.get(key) or "")
        if rec:
            e = _resolve_email(rec.get("contact"))
            if e:
                out.append(e)
    for key in ("email", "to"):
        e = _resolve_email(args.get(key))
        if e:
            out.append(e)
    return sorted(set(out))


def campaign(args, name):
    """The OutreachCampaign an outbound (R2) call belongs to.

    Approval is scoped to the exact recipient address(es), the message template
    and the content version, so one approval can never cover a different
    recipient or materially different message.
    """
    recipients = _recipients(args)
    template_id = args.get("subject") or name
    version = _digest(name, args)
    body = args.get("body") or args.get("message") or args.get("proposal_text") or ""
    # The sender mailbox is part of the approval digest: approving a campaign
    # bound to mailbox A can never cover the same message sent from mailbox B.
    sender = mail.resolve_sender(RT.store, agent=AGENT.get(),
                                 programme_id=PROGRAMME.get()) \
        if RT.store is not None else None
    sender_id = (sender or {}).get("id") or "none"
    return {
        "campaign_id": _digest("campaign", name, recipients, template_id, version,
                               sender_id),
        "recipients": recipients,
        "approved_recipients": list(recipients),
        "approved_template_id": template_id,
        "template_version": version,
        "tool": name,
        "subject": args.get("subject", ""),
        "body_digest": _digest(body) if body else "",
        "max_messages": RT.max_campaign_messages,
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=RT.campaign_days)).isoformat(timespec="seconds"),
        "approved_by": None,
        "mail_account_id": (sender or {}).get("id"),
        "sender_email": (sender or {}).get("email"),
    }


def _live(campaign_rec):
    return (campaign_rec or {}).get("decision") == "approved" and \
        campaign_rec.get("expires_at", "") > now()


def _request_approval(name, args, tier):
    """Returns ``(held_envelope, authorising_approval_id)``.

    ``held_envelope`` is a needs_approval/blocked envelope when a fresh human
    decision is required, else None. ``authorising_approval_id`` is the id of
    the already-approved approval that covers this exact call, so the caller
    can execute with it as the nonce — that both attributes the action to the
    approval and keeps repeat calls under the same approval idempotent while
    letting a later re-approval re-execute."""
    camp = campaign(args, name) if tier == 2 else None
    scope = f"campaign:{camp['campaign_id']}" if camp else f"exact:{_digest(name, args)}"
    found = RT.store.find("approval", scope=scope)
    if tier == 2:
        live = [a for a in found if _live(a)]
        if live:
            return None, live[-1]["id"]
    else:
        approved = [a for a in found
                    if a["decision"] == "approved" and not a.get("superseded")]
        if approved:
            return None, approved[-1]["id"]
    if any(a["decision"] == "rejected" and not a.get("superseded") for a in found):
        return envelope("blocked", error="A human rejected this action."), None
    pending = [a for a in found if a["decision"] == "pending"
               and not a.get("superseded") and a["args"] == args]
    extra = {"expires_at": camp["expires_at"], "campaign": camp} if camp else {}
    approval = pending[0] if pending else RT.store.add(
        "approval", scope=scope, tool=name, args=args, tier=tier,
        agent=AGENT.get(), task=TASK.get(), decision="pending", **extra)
    return envelope("needs_approval", data={"approval_id": approval["id"]}), None


def decide(approval_id, approve):
    """Human-only entry point (CLI). Never exposed to an agent."""
    a = RT.store.get(approval_id)
    if not a or a["decision"] != "pending":
        raise ValueError("No pending approval with that id")
    pid = a.get("programme_id")
    token = PROGRAMME.set(pid) if pid else None
    try:
        return _decide_scoped(a, approve)
    finally:
        if token is not None:
            PROGRAMME.reset(token)


def _decide_scoped(a, approve):
    approval_id = a["id"]
    if a.get("expires_at") and a["expires_at"] <= now():
        RT.store.update(approval_id, decision="rejected", decided=now())
        raise ValueError("Approval expired; request a fresh one.")
    decided_by = os.environ.get("SPORTLAUNCH_OPERATOR", "human")
    RT.store.update(approval_id, decision="approved" if approve else "rejected",
                    decided=now(), decided_by=decided_by)
    if approve and a.get("campaign"):
        RT.store.update(approval_id, campaign={**a["campaign"], "approved_by": "human"})
        mail.record_campaign_approved(
            RT.store, {**a["campaign"], "approved_by": "human"},
            programme_id=a.get("programme_id") or PROGRAMME.get(),
            task_id=a.get("task"), agent=a.get("agent"), tool=a.get("tool"))
    result = None
    if approve:
        token, ttoken = AGENT.set(a["agent"]), TASK.set(a["task"])
        ctoken = CALL.set((a["tool"], a["args"]))
        try:
            result = execute(a["tool"], a["args"], nonce=approval_id)   # run the exact approved call
        finally:
            CALL.reset(ctoken)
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
            kw = dict(kw)
            # Reserved escape hatch for R1 idempotency: an intentional repeat
            # of an identical internal write must pass a NEW logical operation
            # key, or the policy gate replays the stored result instead.
            logical = kw.pop("logical_operation_key", None) if tier == 1 else None
            args = dict(inspect.signature(fn).bind(*a, **kw).arguments)
            if logical is not None:
                args["logical_operation_key"] = logical
            token = CALL.set((name, args))
            try:
                return _guarded(fn, name, args, tier, check)
            finally:
                CALL.reset(token)

        def _guarded(fn, name, args, tier, check):
            if name not in ("create_teams", "request_availability") and args.get("tournament"):
                try:
                    from .tools.domain import _tname
                    args["tournament"] = _tname(args["tournament"])
                except Exception:
                    pass
            task = TASK.get()
            # The per-task call cap bounds agent loops. Server-side human/API
            # calls run with no task context ("") and must not drain a shared
            # counter — after max_tool_calls of them every read would block.
            if task:
                RT.calls[task] = RT.calls.get(task, 0) + 1
                if RT.calls[task] > RT.max_tool_calls:
                    return envelope("blocked", error="Tool call limit reached for this task.")
            authorised_by = ""
            if tier >= 2:
                if tier == 2 and len(RT.store.find("interaction", direction="out")) >= RT.max_messages:
                    return envelope("blocked", error="Programme message limit reached.")
                if check:
                    try:
                        check(**args)
                    except (Blocked, KeyError, ValueError) as exc:
                        return envelope("blocked", error=str(exc))
                held, authorised_by = _request_approval(name, args, tier)
                if held:
                    return held
            return execute(name, args, nonce=authorised_by or "")

        guarded.__annotations__ = {**fn.__annotations__, "return": dict}
        return guarded
    return wrap
