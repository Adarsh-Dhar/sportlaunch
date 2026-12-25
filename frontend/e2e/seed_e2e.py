"""Idempotent seed for Playwright E2E: an "E2E Club" tenant, a member login,
and one tenant-tagged programme so the member sees real workspace data."""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from sportlaunch.store import Store, now
from sportlaunch import auth
from sportlaunch.runtime import PROGRAMME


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

    # Tag the programme with the most tasks so the member login lands on
    # the richest workspace. Admins still see every programme.
    tasks = st.find("task")
    counts = {}
    for t in tasks:
        counts[t.get("programme_id")] = counts.get(t.get("programme_id"), 0) + 1
    target = None
    for p in st.find("programme"):
        n = counts.get(p["id"], 0)
        if target is None or n > target[1]:
            target = (p, n)
    if target:
        prog = dict(target[0])
        prog.pop("programme_id", None)
        prog["tenant_id"] = tid
        st.add("programme", **prog)
        ensure_tournament_record(st, prog["id"])
        ensure_order_fixture(st, prog["id"])
        print(f"seeded tenant={tid} programme={prog['id']} tasks={target[1]}")
    else:
        print(f"seeded tenant={tid} (no programme found to tag)")


if __name__ == "__main__":
    main()
