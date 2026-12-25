"""Event evidence pack: one exportable JSON document assembling every
verified artefact behind a programme's event, each item labelled
verified / provisional / simulated / missing so nothing is overstated.

Every pack carries provenance (generator identity, timestamp, programme)
and a ``content_sha256`` fingerprint over the canonical payload so an
exported file can be checked for later tampering.
"""
import hashlib
import json
from datetime import date

from ..runtime import RT
from ..store import now
from ..tools.domain import STAFFING, _reply_confirms_availability
from .readiness import (_find, _get, _s, _tname, _tid, _participant_cleared,
                        _ctx, _assessment_version, _credential_valid_on,
                        _reply_covers, _sport)
from .portal import _verified_score

VERIFIED = "verified"
PROVISIONAL = "provisional"
SIMULATED = "simulated"
MISSING = "missing"


def _item(kind, rid, label, status, detail=None, at=None):
    return {"kind": kind, "id": rid, "label": label, "status": status,
            "detail": detail or {}, "at": at}


def _section(title, items, missing_notes=None):
    counts = {VERIFIED: 0, PROVISIONAL: 0, SIMULATED: 0, MISSING: 0}
    for i in items:
        counts[i["status"]] = counts.get(i["status"], 0) + 1
    return {"title": title, "items": items, "counts": counts,
            "missing": missing_notes or [i["label"] for i in items if i["status"] == MISSING]}


def _ctx_for(st, tname, cache):
    """Lazily built readiness context per tournament name (for version and
    staffing checks). Returns None when the tournament can't be resolved."""
    if tname not in cache:
        try:
            cache[tname] = _ctx(st, tname) if tname else None
        except Exception:
            cache[tname] = None
    return cache[tname]


def _assignment_verified(st, ctx, a):
    """An assignment is verified evidence of cover only when the stored
    availability reply actually confirms availability for this person, date
    and role, and — for sport-qualified roles — the contact's qualification
    is human-verified with a credential valid on the shift date. Mirrors the
    readiness staffing rules; a bare evidence id is not enough."""
    if a.get("status") != "assigned" or not a.get("evidence"):
        return False
    ev = _get(st, a.get("evidence"))
    if not ev or ev.get("direction") != "in":
        return False
    if not _reply_confirms_availability(ev):
        return False
    tname = a.get("tournament") or (ctx or {}).get("tname") or ""
    if not _reply_covers(st, ev.get("reply_to_interaction_id"),
                         a.get("contact"), a.get("date"), a.get("role"), tname):
        return False
    qualified = set((STAFFING.get((ctx or {}).get("sport") or _sport(st),
                                  STAFFING["football"])["qualified_roles"]))
    if a.get("role") in qualified:
        contact = _get(st, a.get("contact") or "")
        if not contact or a["role"] not in (contact.get("qualified_roles") or []):
            return False
        if contact.get("qualification_verified_by") != "human":
            return False
        if not _credential_valid_on(st, a.get("contact"), a.get("role"),
                                    a.get("date")):
            return False
    return True


def _signoff_current(st, s, cache):
    """A sign-off counts as verified evidence only while it is neither
    invalidated nor stale: its stored assessment_version must equal the
    version recomputed from the tournament's CURRENT safety evidence."""
    if s.get("invalidated") or s.get("approved_by") != "human":
        return False
    tname = s.get("tournament") or ""
    if not tname or not s.get("assessment_version"):
        return False
    ctx = _ctx_for(st, tname, cache)
    if ctx is None:
        return False
    return s.get("assessment_version") == _assessment_version(ctx=ctx)


def build_evidence_pack(store=None, tournament=None, generated_by=""):
    """Assemble the evidence pack. When `tournament` is given the pack is
    scoped to that tournament; otherwise the whole programme."""
    st = _s(store)
    tname = _tname(store, tournament) if tournament else None
    tid = _tid(store, tournament) if tournament else None

    programmes = _find(st, "programme")
    # programme record visible in this scope (first match is the scoped one)
    prog = programmes[0] if programmes else {}

    tournaments = _find(st, "tournament")
    if tname:
        tournaments = [t for t in tournaments
                       if t.get("id") == tid or t.get("name") == tname
                       or t.get("canonical_name") == tname]

    sections = {}

    # -- programme details -----------------------------------------------------
    # A stored record is not independent verification: programme and
    # tournament metadata are self-declared, so they are PROVISIONAL.
    items = []
    for p in programmes[:1]:
        items.append(_item("programme", p["id"], p.get("goal") or p["id"], PROVISIONAL,
                           {"goal": p.get("goal"), "budget": p.get("budget"),
                            "mode": p.get("mode"), "status": p.get("status"),
                            "note": "Self-declared programme record; not independently verified."},
                           p.get("created")))
    if not items:
        items.append(_item("programme", "", "Programme record", MISSING))
    sections["programme"] = _section("Programme details", items)

    # -- tournaments -------------------------------------------------------------
    items = [_item("tournament", t["id"], t.get("name") or t.get("canonical_name") or t["id"],
                   PROVISIONAL, {"start_date": t.get("start_date"),
                                 "end_date": t.get("end_date"),
                                 "status": t.get("status"),
                                 "note": "Self-declared tournament record; not independently verified."},
                   t.get("created"))
             for t in tournaments]
    if not items:
        items.append(_item("tournament", "", "Tournament record", MISSING))
    sections["tournaments"] = _section("Tournaments", items)

    scopes = [tname] if tname else sorted({t.get("name") or t.get("canonical_name")
                                           for t in tournaments} - {None})

    # -- venue confirmations -----------------------------------------------------
    # "confirmed" alone is not proof: verified requires the human confirmation
    # markers (confirmed_by/confirmed_at) AND the stored reply evidence.
    items = []
    for b in _find(st, "booking"):
        if tname and b.get("tournament") not in (tname, None, ""):
            continue
        human_ok = bool(b.get("confirmed_by") == "human" and b.get("confirmed_at")
                        and b.get("evidence"))
        status = (VERIFIED if b.get("status") == "confirmed" and human_ok
                  else PROVISIONAL if b.get("status") in ("confirmed", "requested",
                                                         "hold_requested")
                  else MISSING)
        items.append(_item("booking", b["id"],
                           f"Venue booking {b.get('venue') or ''} on {b.get('date') or ''}".strip(),
                           status, {"venue": b.get("venue"), "date": b.get("date"),
                                    "dates": b.get("dates"), "amount": b.get("amount"),
                                    "status": b.get("status"),
                                    "confirmed_by": b.get("confirmed_by"),
                                    "has_reply_evidence": bool(b.get("evidence")),
                                    "note": ("" if status == VERIFIED else
                                             "Status alone is not confirmation; human confirmation and reply evidence required.")},
                           b.get("confirmed_at") or b.get("created")))
    if not items:
        items.append(_item("booking", "", "Venue confirmation", MISSING,
                           {"note": "No venue bookings recorded"}))
    sections["venue_confirmations"] = _section("Venue confirmations", items)

    # -- tournament schedule -------------------------------------------------------
    items = []
    for m in _find(st, "match"):
        if tname and m.get("tournament") != tname and m.get("tournament_id") != tid:
            continue
        verified_score = _verified_score(m, st)
        status = VERIFIED if verified_score else (
            SIMULATED if m.get("result_source") == "simulated" else PROVISIONAL)
        items.append(_item("match", m["id"],
                           f"{m.get('stage') or 'Match'} {m.get('team_a')} v {m.get('team_b')} on {m.get('date')}",
                           status, {"date": m.get("date"), "slot": m.get("slot"),
                                    "stage": m.get("stage"), "status": m.get("status"),
                                    "score": [m.get("score_a"), m.get("score_b")]
                                    if verified_score else None,
                                    "result_source": m.get("result_source")},
                           m.get("created")))
    if not items:
        items.append(_item("match", "", "Tournament schedule", MISSING))
    sections["schedule"] = _section("Tournament schedule and results", items)

    # -- workforce ------------------------------------------------------------------
    # Verified only when the availability reply actually confirms cover and
    # qualified-role credentials check out — an evidence id alone is not proof.
    ctx_cache = {}
    items = []
    for a in _find(st, "assignment"):
        if tname and a.get("tournament") not in (tname, None, "") and a.get("match") not in {
                m["id"] for m in _find(st, "match", tournament=tname)}:
            continue
        atname = a.get("tournament") or ""
        if not atname and a.get("match"):
            mm = _get(st, a["match"]) or {}
            atname = mm.get("tournament") or ""
        ctx = _ctx_for(st, atname or tname or "", ctx_cache)
        ok = _assignment_verified(st, ctx, a)
        status = VERIFIED if ok else (
            PROVISIONAL if a.get("status") == "assigned" else MISSING)
        items.append(_item("assignment", a["id"],
                           f"{a.get('role')} on {a.get('date')} ({a.get('contact')})",
                           status, {"role": a.get("role"), "date": a.get("date"),
                                    "contact": a.get("contact"), "match": a.get("match"),
                                    "status": a.get("status"),
                                    "evidence": a.get("evidence"),
                                    "note": ("" if ok else
                                             "Assignment recorded but availability/qualification evidence is incomplete.")},
                           a.get("created")))
    if not items:
        items.append(_item("assignment", "", "Workforce assignments", MISSING))
    sections["workforce"] = _section("Workforce assignments", items)

    # -- participant clearance (counts only — no personal data) ---------------------
    for scope in scopes or [None]:
        kids = _find(st, "participant", tournament=scope) if scope else _find(st, "participant")
        cleared = sum(1 for p in kids if _participant_cleared(st, p, scope or ""))
        sections.setdefault("participants", _section("Participant clearance", []))
        sections["participants"]["items"].append(_item(
            "participant_summary", scope or "all",
            f"{scope or 'Programme'}: {cleared}/{len(kids)} participants cleared",
            VERIFIED if kids and cleared == len(kids) else (PROVISIONAL if kids else MISSING),
            {"cleared": cleared, "total": len(kids),
             "note": "Counts only; no names, DOB or guardian details included."},
            None))
    if "participants" not in sections:
        sections["participants"] = _section("Participant clearance",
                                            [_item("participant_summary", "", "Participants", MISSING)])

    # -- medical verification ---------------------------------------------------------
    # Verified requires: human-confirmed booking, human-verified credentials
    # flag, reply evidence, and every linked credential verified by a human
    # and unexpired on the coverage date.
    items = []
    med_ids = set()
    for b in _find(st, "medical_booking"):
        if tname and b.get("tournament") not in (tname, None, ""):
            continue
        med_ids.add(b["id"])
        on_date = b.get("on_date") or ""
        creds = _find(st, "medical_credential", booking=b["id"])
        creds_ok = bool(creds) and all(
            c.get("verified") and c.get("verified_by") == "human"
            and (not c.get("expires_at") or c["expires_at"] >= on_date)
            for c in creds)
        ok = (b.get("status") == "confirmed" and b.get("human_confirmed")
              and b.get("credentials_verified") and b.get("evidence") and creds_ok)
        status = VERIFIED if ok else (
            PROVISIONAL if b.get("status") == "confirmed" else MISSING)
        items.append(_item("medical_booking", b["id"],
                           f"Medical cover {b.get('provider')} on {b.get('on_date')}",
                           status, {"provider": b.get("provider"), "on_date": b.get("on_date"),
                                    "coverage": b.get("coverage"), "status": b.get("status"),
                                    "human_confirmed": bool(b.get("human_confirmed")),
                                    "credentials_verified": bool(b.get("credentials_verified")),
                                    "has_reply_evidence": bool(b.get("evidence")),
                                    "credential_count": len(creds),
                                    "credentials_current": creds_ok},
                           b.get("created")))
    for c in _find(st, "medical_credential"):
        if c.get("booking") in med_ids:
            continue
        today = date.today().isoformat()
        cred_ok = bool(c.get("verified") and c.get("verified_by") == "human"
                       and (not c.get("expires_at") or c["expires_at"] >= today))
        items.append(_item("medical_credential", c["id"],
                           f"Medical credential {c.get('document') or c['id']}",
                           VERIFIED if cred_ok else PROVISIONAL,
                           {"document": c.get("document"), "verified": c.get("verified"),
                            "verified_by": c.get("verified_by"),
                            "expires_at": c.get("expires_at")}, c.get("created")))
    if not items:
        items.append(_item("medical_booking", "", "Medical verification", MISSING))
    sections["medical"] = _section("Medical verification", items)

    # -- safety sign-off ----------------------------------------------------------------
    # Verified only while the sign-off is current: not invalidated, human
    # approved, and its assessment_version still matches the tournament's
    # recomputed safety-evidence version.
    items = []
    ctx_cache = {}
    for s in _find(st, "signoff"):
        if tname and s.get("tournament") not in (tname, None, ""):
            continue
        current = _signoff_current(st, s, ctx_cache)
        status = VERIFIED if current else (
            PROVISIONAL if not s.get("invalidated") else MISSING)
        items.append(_item("signoff", s["id"],
                           f"Safety sign-off for {s.get('tournament')} on {s.get('event_date')}",
                           status, {"event_date": s.get("event_date"),
                                    "approved_by": s.get("approved_by"),
                                    "current_assessment": current,
                                    "invalidated": bool(s.get("invalidated")),
                                    "invalidated_reason": s.get("invalidated_reason"),
                                    "assessment_version": s.get("assessment_version"),
                                    "note": ("" if current else
                                             "Sign-off is stale or invalidated; safety evidence has changed since.")},
                           s.get("approved_at") or s.get("created")))
    if not items:
        items.append(_item("signoff", "", "Safety sign-off", MISSING))
    sections["safety_signoff"] = _section("Safety sign-off", items)

    # -- finance -------------------------------------------------------------------------
    # A commitment records intent, not settled expenditure; an invoice is only
    # verified once payment has actually been executed against it.
    items = []
    for c in _find(st, "commitment"):
        items.append(_item("commitment", c["id"], f"Commitment {c.get('label')}",
                           PROVISIONAL, {"label": c.get("label"), "amount": c.get("amount"),
                                         "source_type": c.get("source_type"),
                                         "source_id": c.get("source_id"),
                                         "note": "Recorded commitment; settlement evidenced on the linked invoice/order."},
                           c.get("created")))
    for i in _find(st, "invoice"):
        paid = bool(i.get("paid"))
        items.append(_item("invoice", i["id"], f"Invoice {i.get('supplier') or i['id']}",
                           VERIFIED if paid else PROVISIONAL,
                           {"supplier": i.get("supplier"), "amount": i.get("amount"),
                            "matches": i.get("matches"), "status": i.get("status"),
                            "paid": paid,
                            "note": "" if paid else "Invoice recorded but not yet paid."},
                           i.get("created")))
    if not items:
        items.append(_item("commitment", "", "Expenditure and commitments", MISSING))
    sections["finance"] = _section("Approved expenditure and commitments", items)

    # -- procurement -----------------------------------------------------------------------
    items = []
    for k in ("order", "po"):
        for o in _find(st, k):
            if tname and o.get("tournament") not in (tname, None, ""):
                continue
            delivered = (o.get("status") == "delivered" and o.get("delivered_at")
                         and (o.get("delivery_note") or o.get("receipt")))
            status = VERIFIED if delivered else PROVISIONAL
            items.append(_item(k, o["id"],
                               f"Order {o.get('supplier') or ''} {o.get('items') or ''}".strip(),
                               status, {"supplier": o.get("supplier"), "items": o.get("items"),
                                        "amount": o.get("amount"), "status": o.get("status"),
                                        "delivered_at": o.get("delivered_at"),
                                        "delivery_note": o.get("delivery_note"),
                                        "note": ("" if delivered else
                                                 "Order confirmed/placed is not delivery; receipt evidence required.")},
                               o.get("delivered_at") or o.get("created")))
    if not items:
        items.append(_item("order", "", "Procurement confirmations", MISSING))
    sections["procurement"] = _section("Procurement confirmations", items)

    # -- incidents -----------------------------------------------------------------------------
    items = []
    for i in _find(st, "incident"):
        if tname and i.get("tournament") not in (tname, None, ""):
            continue
        items.append(_item("incident", i["id"], i.get("description") or i["id"],
                           VERIFIED, {"severity": i.get("severity"),
                                      "status": i.get("status"),
                                      "resolved": bool(i.get("resolved")),
                                      "resolution": i.get("resolution")}, i.get("created")))
    if not items:
        items.append(_item("incident", "", "Incident register", PROVISIONAL,
                           {"note": "No incidents recorded"}))
    sections["incidents"] = _section("Incident register", items)

    # -- approvals --------------------------------------------------------------------------------
    items = []
    for a in _find(st, "approval"):
        if a.get("decision") == "pending":
            continue
        items.append(_item("approval", a["id"], f"{a.get('tool')} ({a.get('decision')})",
                           VERIFIED, {"tool": a.get("tool"), "tier": a.get("tier"),
                                      "decision": a.get("decision"),
                                      "decided_by": a.get("decided_by"),
                                      "decided": a.get("decided")}, a.get("decided") or a.get("created")))
    if not items:
        items.append(_item("approval", "", "Human approvals", MISSING))
    sections["approvals"] = _section("Human approvals", items)

    # -- audit references ------------------------------------------------------------------------------
    audits = _find(st, "audit")
    sections["audit"] = _section("Audit references", [
        _item("audit", a["id"], f"{a.get('agent')}/{a.get('tool')}", VERIFIED,
              {"agent": a.get("agent"), "tool": a.get("tool"),
               "task": a.get("task"), "result_status": (a.get("result") or {}).get("status")
               if isinstance(a.get("result"), dict) else None}, a.get("created"))
        for a in audits[-200:]] or [_item("audit", "", "Audit trail", MISSING)])

    # -- impact metrics -----------------------------------------------------------------------------------
    completed = [m for m in _find(st, "match")
                 if (not tname or m.get("tournament") == tname or m.get("tournament_id") == tid)
                 and _verified_score(m, st)]
    approved_kids = [p for p in _find(st, "participant")
                     if (not tname or p.get("tournament") == tname)
                     and p.get("approved")]
    budget = sum(b.get("amount", 0) for b in _find(st, "budget"))
    committed = sum(c.get("amount", 0) for c in _find(st, "commitment"))
    money_received = sum(s.get("amount", 0) for s in _find(st, "sponsor")
                         if s.get("stage") == "money_received")
    sections["impact"] = _section("Impact calculations", [
        _item("impact", "matches_completed", "Verified completed matches", VERIFIED,
              {"value": len(completed)}),
        _item("impact", "approved_participants", "Approved participants", VERIFIED,
              {"value": len(approved_kids)}),
        _item("impact", "confirmed_bookings", "Confirmed bookings", VERIFIED,
              {"value": sum(1 for b in _find(st, "booking") if b.get("status") == "confirmed")}),
        _item("impact", "money_received", "Sponsorship money received", VERIFIED,
              {"value": money_received}),
        _item("impact", "budget", "Budget / committed / remaining", VERIFIED,
              {"budget": budget, "committed": committed, "remaining": budget - committed}),
    ])

    pack = {
        "generated_at": now(),
        "generated_by": generated_by or None,
        "programme_id": prog.get("id") if prog else None,
        "tournament": tname,
        "tournament_id": tid,
        "sections": sections,
        "legend": {VERIFIED: "Backed by a verified record or human sign-off.",
                   PROVISIONAL: "Recorded but pending verification or confirmation.",
                   SIMULATED: "Simulated/demo data — not an official outcome.",
                   MISSING: "No evidence found."},
    }
    # fingerprint the exact payload (hash field itself excluded)
    canonical = json.dumps(pack, sort_keys=True, default=str)
    pack["content_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return pack


def build_event_report(pack):
    """Human-readable Markdown event report rendered from an evidence pack.
    Every section leads with its verified/provisional/simulated/missing
    counts so gaps are visible at a glance, followed by the item detail."""
    lines = [
        f"# Event Report — {pack.get('tournament') or 'Programme'}",
        "",
        f"- Generated: {pack.get('generated_at')}",
        f"- Generated by: {pack.get('generated_by') or 'system'}",
        f"- Programme: {pack.get('programme_id') or 'n/a'}",
        f"- Pack fingerprint (SHA-256): `{pack.get('content_sha256') or 'n/a'}`",
        "",
        "## Legend",
        "",
    ]
    for status, meaning in (pack.get("legend") or {}).items():
        lines.append(f"- **{status}** — {meaning}")
    lines.append("")
    for key, sec in (pack.get("sections") or {}).items():
        counts = sec.get("counts") or {}
        tally = ", ".join(f"{n} {s}" for s, n in counts.items() if n) or "0 items"
        lines += [f"## {sec.get('title') or key}", "", f"_{tally}_", ""]
        missing = sec.get("missing") or []
        if missing:
            lines.append("Missing evidence:")
            lines += [f"- {m}" for m in missing[:20]]
            lines.append("")
        for it in (sec.get("items") or [])[:100]:
            detail = it.get("detail") or {}
            note = detail.get("note")
            suffix = f" — {note}" if note else ""
            lines.append(f"- [{it.get('status')}] {it.get('label')}{suffix}")
        items = sec.get("items") or []
        if len(items) > 100:
            lines.append(f"- … and {len(items) - 100} more (see JSON export)")
        lines.append("")
    return "\n".join(lines)
