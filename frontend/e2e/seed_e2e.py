"""Idempotent seed for Playwright E2E: an "E2E Club" tenant, member + admin
logins, and a dedicated ``programme-e2e`` programme.

The E2E programme is built by *cloning* the richest existing programme's
records into the E2E tenant — record ids are remapped (``e2e-<old id>``) and
every cross-reference inside record payloads is rewritten, so the source
programme is never modified. This script MUST run against a disposable E2E
database (E2E_DATABASE_URL); global-setup refuses to run otherwise.
"""
import copy
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from sportlaunch.store import Store, now
from sportlaunch import auth
from sportlaunch.models import KIND_TABLE, GLOBAL_KINDS
from sportlaunch.runtime import PROGRAMME

E2E_PROGRAMME_ID = "programme-e2e"
E2E_ID_PREFIX = "e2e-"

# Every record kind except 'programme' itself and global system state.
CLONE_KINDS = sorted((set(KIND_TABLE) | {"record"}) - GLOBAL_KINDS - {"programme"})


def _remap(value, idmap):
    """Recursively rewrite any string that is a known old record id."""
    if isinstance(value, str):
        return idmap.get(value, value)
    if isinstance(value, list):
        return [_remap(v, idmap) for v in value]
    if isinstance(value, dict):
        return {k: _remap(v, idmap) for k, v in value.items()}
    return value


def ensure_order_fixture(st, pid):
    """A delivered supplier order so the supplier-delayed disruption scenario
    has a real target. Idempotent."""
    tok = PROGRAMME.set(pid)
    try:
        if st.find("order"):
            return
        matches = [m for m in st.find("match") if m.get("date")]
        if not matches:
            return
        tname = matches[0].get("tournament") or ""
        st.add("order", supplier="E2E Kit Supplier", items="bib set",
               amount=500, tournament=tname,
               match_ids=[m["id"] for m in matches[:2]],
               status="delivered", expected_delivery=matches[0]["date"],
               delivered_at=now(), delivery_note="signed delivery note")
    finally:
        PROGRAMME.reset(tok)


def ensure_tournament_record(st, pid):
    """Matchday/portal features resolve a canonical tournament *record*; demo
    programmes often only have matches/teams referencing a tournament name.
    Create the record when missing so E2E journeys exercise real paths."""
    tok = PROGRAMME.set(pid)
    try:
        if st.find("tournament"):
            return
        names = {m.get("tournament") for m in st.find("match") if m.get("tournament")}
        names |= {t.get("tournament") for t in st.find("team") if t.get("tournament")}
        name = sorted(names)[0] if names else "Tournament"
        dates = sorted(m.get("date") for m in st.find("match") if m.get("date"))
        st.add("tournament", name=name, canonical_name=name, status="scheduled",
               aliases=[], start_date=dates[0] if dates else "",
               end_date=dates[-1] if dates else "")
    finally:
        PROGRAMME.reset(tok)


def ensure_assignment_fixtures(st, pid):
    """Top up 'assigned' shift records so the official_unavailable disruption
    scenario always has a real assignment to hit.

    Recovery legitimately CANCELS the assignment it replaces, so each run
    consumes fixtures — this runs in global-setup every time and is
    idempotent: it only adds a referee assignment for a (match, role) slot
    that has no active assignment yet."""
    tok = PROGRAMME.set(pid)
    try:
        matches = [m for m in st.find("match") if m.get("date")]
        if not matches:
            return
        contacts = st.find("contact")
        if not contacts:
            return
        active = {(a.get("match"), a.get("role"))
                  for a in st.find("assignment") if a.get("status") == "assigned"}
        added = 0
        for m in matches[:12]:
            for role in ("referee", "assistant_referee"):
                if (m["id"], role) in active or added >= 8:
                    continue
                # Prefer a contact not already working that match date.
                busy = {a.get("contact") for a in st.find("assignment")
                        if a.get("status") == "assigned" and a.get("date") == m.get("date")}
                contact = next((c for c in contacts if c["id"] not in busy), contacts[0])
                st.add("assignment", contact=contact["id"], role=role,
                       date=m["date"], match=m["id"],
                       tournament=m.get("tournament") or "",
                       status="assigned")
                active.add((m["id"], role))
                added += 1
            if added >= 8:
                break
    finally:
        PROGRAMME.reset(tok)


def ensure_booking_fixtures(st, pid):
    """Top up confirmed venue bookings aligned with fixture match dates.

    The venue_cancelled disruption legitimately CANCELS the booking it hits,
    so each run consumes fixtures — this runs in global-setup every time and
    is idempotent per (tournament, date)."""
    tok = PROGRAMME.set(pid)
    try:
        matches = [m for m in st.find("match") if m.get("date")]
        if not matches:
            return
        venues = [v for v in st.find("venue")
                  if v.get("quote") is not None or v.get("quote_amount") is not None]
        if not venues:
            return
        covered = {(b.get("tournament"), b.get("date"))
                   for b in st.find("booking") if b.get("status") == "confirmed"}
        added = 0
        seen = set()
        for m in matches:
            key = (m.get("tournament") or "", m["date"])
            if key in covered or key in seen or added >= 6:
                continue
            seen.add(key)
            v = venues[added % len(venues)]
            amount = v.get("quote") if v.get("quote") is not None else v.get("quote_amount")
            st.add("booking", venue=v["id"], tournament=key[0] or "",
                   date=m["date"], amount=amount, status="confirmed",
                   confirmed_at=now())
            covered.add(key)
            added += 1
            if added >= 6:
                break
    finally:
        PROGRAMME.reset(tok)


def ensure_medical_fixtures(st, pid):
    """Top up confirmed medical bookings for fixture match dates — same
    consumption/idempotency contract as ensure_booking_fixtures."""
    tok = PROGRAMME.set(pid)
    try:
        matches = [m for m in st.find("match") if m.get("date")]
        if not matches:
            return
        contacts = [c for c in st.find("contact")
                    if (c.get("category") or "").lower() in
                    ("medical", "health", "first_aid", "ambulance")]
        contact_id = contacts[0]["id"] if contacts else ""
        covered = {(b.get("tournament"), b.get("on_date"))
                   for b in st.find("medical_booking") if b.get("status") == "confirmed"}
        added = 0
        seen = set()
        for m in matches:
            key = (m.get("tournament") or "", m["date"])
            if key in covered or key in seen or added >= 6:
                continue
            seen.add(key)
            st.add("medical_booking", contact=contact_id or None,
                   tournament=key[0] or "", on_date=m["date"],
                   coverage=f"First aid cover for {key[0] or 'tournament'} on {m['date']}",
                   status="confirmed", confirmed_at=now())
            covered.add(key)
            added += 1
            if added >= 6:
                break
    finally:
        PROGRAMME.reset(tok)


def pause_agents(st, pid):
    """Pause every specialist + the director for the E2E programme.

    The E2E worker must route replies and execute approved verifications, but
    must NOT start LLM task turns: those need Gemini credentials, burn quota
    and make browser tests nondeterministic. Paused agents leave pending tasks
    queued while route()/approvals keep working — exactly the human-driven
    posture the specs exercise. Idempotent: latest control record wins."""
    from sportlaunch.tools.core import SPECIALISTS
    tok = PROGRAMME.set(pid)
    try:
        for name in SPECIALISTS + ["director"]:
            rows = st.find("agent_control", agent=name)
            rec = rows[-1] if rows else None
            if rec and rec.get("paused"):
                continue
            patch = {"agent": name, "paused": True,
                     "reason": "E2E deterministic run", "actor": "e2e-seed",
                     "updated_at": now()}
            if rec:
                st.update(rec["id"], **patch)
            else:
                st.add("agent_control", **patch)
    finally:
        PROGRAMME.reset(tok)


def _richest_programme(st):
    """The existing programme with the most tasks — the clone source."""
    counts = {}
    for t in st.find("task"):
        counts[t.get("programme_id")] = counts.get(t.get("programme_id"), 0) + 1
    best = None
    for p in st.find("programme"):
        n = counts.get(p["id"], 0)
        if best is None or n > best[1]:
            best = (p, n)
    return best[0] if best else None


def clone_programme(st, src, tid):
    """Copy every programme-scoped record of ``src`` into E2E_PROGRAMME_ID.

    New ids are deterministic (``e2e-<old>``) so re-runs upsert cleanly; the
    old programme and its records are only ever read.
    """
    src_pid = src["id"]
    existing = st.get(E2E_PROGRAMME_ID)
    if existing is not None:
        assert existing.get("tenant_id") == tid, (
            "E2E programme belongs to an unexpected tenant"
        )
        return E2E_PROGRAMME_ID

    # Collect the source records first (scoped reads), then build the full
    # id map so cross-references resolve regardless of copy order.
    tok = PROGRAMME.set(src_pid)
    try:
        source = {}
        for kind in CLONE_KINDS:
            rows = [r for r in st.find(kind) if r.get("programme_id") == src_pid]
            if rows:
                source[kind] = rows
    finally:
        PROGRAMME.reset(tok)

    idmap = {src_pid: E2E_PROGRAMME_ID}
    for rows in source.values():
        for r in rows:
            idmap[r["id"]] = E2E_ID_PREFIX + r["id"]

    prog = dict(src)
    goal = prog.pop("goal", None) or "E2E Tournament"
    budget = prog.pop("budget", None) or 500000
    for k in ("id", "created", "programme_id", "mode", "status", "tenant_id"):
        prog.pop(k, None)
    st.add("programme", id=E2E_PROGRAMME_ID, **prog,
           goal=goal, budget=budget, mode="demo", status="running",
           tenant_id=tid)

    for kind, rows in source.items():
        for r in rows:
            data = _remap(copy.deepcopy(r), idmap)
            new_id = idmap[r["id"]]
            data.pop("id", None)
            data.pop("programme_id", None)
            data["programme_id"] = E2E_PROGRAMME_ID
            st.add(kind, id=new_id, **data)

    return E2E_PROGRAMME_ID


def main():
    st = Store()

    tenants = {t["name"]: t for t in auth.list_tenants(st)}
    tenant = tenants.get("E2E Club")
    tid = tenant["id"] if tenant else auth.create_tenant(st, "E2E Club")["id"]

    email = "e2e@sportlaunch.local"
    # The member drives every operator journey, so it holds all capabilities
    # except 'safeguarding' — the redaction spec asserts restricted data stays
    # hidden for non-privileged members.
    caps = sorted(c for c in auth.KNOWN_CAPABILITIES if c != "safeguarding")
    try:
        auth.create_user(st, email=email, password="e2e-password-123",
                         display_name="E2E User", tenant_id=tid, role="member",
                         capabilities=caps)
    except ValueError:
        existing = next((u for u in auth.list_users(st) if u["email"] == email), None)
        if existing:
            auth.set_user_capabilities(st, existing["id"], caps)

    # Platform admin for the admin.spec.ts journey. A fixed TOTP seed lets the
    # spec compute valid codes; it is test-only and never used outside E2E.
    admin_email = "e2e-admin@sportlaunch.local"
    admin_secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"  # base32, test-only
    try:
        admin = auth.create_user(st, email=admin_email, password="e2e-admin-123",
                                 display_name="E2E Admin", role="admin")
        auth.set_mfa_secret(st, admin["id"], admin_secret)
    except ValueError:
        existing = next((u for u in auth.list_users(st) if u["email"] == admin_email), None)
        if existing and not auth.get_mfa_secret(st, existing["id"]):
            auth.set_mfa_secret(st, existing["id"], admin_secret)

    src = _richest_programme(st)
    if src is not None and src["id"] != E2E_PROGRAMME_ID:
        pid = clone_programme(st, src, tid)
        ensure_tournament_record(st, pid)
        ensure_order_fixture(st, pid)
        ensure_assignment_fixtures(st, pid)
        ensure_booking_fixtures(st, pid)
        ensure_medical_fixtures(st, pid)
        pause_agents(st, pid)
        print(f"seeded tenant={tid} cloned {src['id']} -> {pid}")
    elif st.get(E2E_PROGRAMME_ID) is not None:
        ensure_tournament_record(st, E2E_PROGRAMME_ID)
        ensure_order_fixture(st, E2E_PROGRAMME_ID)
        ensure_assignment_fixtures(st, E2E_PROGRAMME_ID)
        ensure_booking_fixtures(st, E2E_PROGRAMME_ID)
        ensure_medical_fixtures(st, E2E_PROGRAMME_ID)
        pause_agents(st, E2E_PROGRAMME_ID)
        print(f"seeded tenant={tid} programme={E2E_PROGRAMME_ID} (existing)")
    else:
        # Fresh E2E database with no programmes to clone: create the dedicated
        # programme so member journeys at least land somewhere. Matchday
        # specs skip gracefully when there is no match data.
        st.add("programme", id=E2E_PROGRAMME_ID,
               goal="E2E Under-16 Football Tournament", budget=500000,
               mode="demo", status="running", tenant_id=tid)
        ensure_tournament_record(st, E2E_PROGRAMME_ID)
        ensure_order_fixture(st, E2E_PROGRAMME_ID)
        ensure_assignment_fixtures(st, E2E_PROGRAMME_ID)
        ensure_booking_fixtures(st, E2E_PROGRAMME_ID)
        ensure_medical_fixtures(st, E2E_PROGRAMME_ID)
        pause_agents(st, E2E_PROGRAMME_ID)
        print(f"seeded tenant={tid} programme={E2E_PROGRAMME_ID} (empty)")


if __name__ == "__main__":
    main()
