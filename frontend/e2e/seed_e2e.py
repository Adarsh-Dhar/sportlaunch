"""Idempotent seed for Playwright E2E: an "E2E Club" tenant, a member login,
and one tenant-tagged programme so the member sees real workspace data."""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from sportlaunch.store import Store
from sportlaunch import auth


def main():
    st = Store()

    tenants = {t["name"]: t for t in auth.list_tenants(st)}
    tenant = tenants.get("E2E Club")
    tid = tenant["id"] if tenant else auth.create_tenant(st, "E2E Club")["id"]

    email = "e2e@sportlaunch.local"
    try:
        auth.create_user(st, email=email, password="e2e-password-123",
                         display_name="E2E User", tenant_id=tid, role="member")
    except ValueError:
        pass  # already exists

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
        print(f"seeded tenant={tid} programme={prog['id']} tasks={target[1]}")
    else:
        print(f"seeded tenant={tid} (no programme found to tag)")


if __name__ == "__main__":
    main()
