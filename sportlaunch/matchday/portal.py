"""Public tournament portal payload.

Read-only, unauthenticated view keyed by the tournament's ``public_token``.
Only explicitly public fields are exposed: tournament identity, public venue
names, fixtures, groupings, standings and verified scores. Child contact
details, guardian data, dates of birth, medical information, safeguarding
records and internal notes are never included — and cannot be, because this
function only reads the whitelisted fields below.
"""
import secrets

from ..store import now
from .readiness import _find, _get, _s, _tournament_rec

PUBLIC_MATCH_FIELDS = ("id", "stage", "team_a", "team_b", "date", "slot",
                       "status", "score_a", "score_b")


def _verified_score(m, store):
    """A score is public only when officially verified: non-simulated,
    not pending verification, and a result_verification record exists whose
    reviewer is human AND whose recorded score still matches the match's
    current score — a verification of a different score must not publish."""
    if not (m.get("status") == "completed"
            and m.get("result_source") != "simulated"
            and not m.get("result_pending_verification")):
        return False
    for v in _find(store, "result_verification", match=m["id"]):
        if (str(v.get("reviewer") or "") == "human"
                and v.get("score_a") == m.get("score_a")
                and v.get("score_b") == m.get("score_b")):
            return True
    return False


def ensure_public_token(tournament_ref, store=None):
    """Return the tournament's public token, generating one if absent."""
    st = _s(store)
    rec = _tournament_rec(store, tournament_ref)
    if not rec:
        raise KeyError(f"unknown tournament {tournament_ref!r}")
    token = rec.get("public_token")
    if not token:
        token = secrets.token_urlsafe(24)
        st.update(rec["id"], public_token=token, public_token_created=now())
        rec = st.get(rec["id"])
    return rec


def revoke_public_token(tournament_ref, store=None):
    st = _s(store)
    rec = _tournament_rec(store, tournament_ref)
    if not rec:
        raise KeyError(f"unknown tournament {tournament_ref!r}")
    st.update(rec["id"], public_token="", public_token_revoked=now())
    return st.get(rec["id"])


def rotate_public_token(tournament_ref, store=None):
    """Issue a fresh public token, immediately invalidating the old link.
    The previous token is not stored — lookup is by current token only, so
    rotation and revocation have the same effect on old links."""
    st = _s(store)
    rec = _tournament_rec(store, tournament_ref)
    if not rec:
        raise KeyError(f"unknown tournament {tournament_ref!r}")
    rotations = int(rec.get("public_token_rotations") or 0) + 1
    st.update(rec["id"], public_token=secrets.token_urlsafe(24),
              public_token_created=now(), public_token_rotated_at=now(),
              public_token_rotations=rotations)
    return st.get(rec["id"])


def public_tournament(token, store=None):
    """The shareable public view. Returns None when the token is unknown or
    revoked — callers must treat that as 404, never as an empty payload."""
    st = _s(store)
    if not token:
        return None
    rec = next((t for t in _find(st, "tournament")
                if t.get("public_token")
                and secrets.compare_digest(str(t["public_token"]), str(token))), None)
    if not rec:
        return None
    tid, tname = rec["id"], rec.get("name") or rec.get("canonical_name") or rec["id"]

    matches = sorted(
        (m for m in _find(st, "match")
         if m.get("tournament") == tname or m.get("tournament_id") == tid),
        key=lambda m: (m.get("date", ""), m.get("slot", 0), m["id"]))
    fixtures = []
    for m in matches:
        verified = _verified_score(m, st)
        fixtures.append({
            "id": m["id"], "stage": m.get("stage"), "date": m.get("date"),
            "slot": m.get("slot"), "status": "completed" if verified else m.get("status"),
            "team_a": m.get("team_a"), "team_b": m.get("team_b"),
            "score_a": m.get("score_a") if verified else None,
            "score_b": m.get("score_b") if verified else None,
            "score_verified": verified,
        })

    # standings: only verified results count
    table = {}
    for m in matches:
        if not _verified_score(m, st):
            continue
        a, b = m.get("score_a"), m.get("score_b")
        if a is None or b is None:
            continue
        for team, gf, ga, pts in ((m.get("team_a"), a, b, 3 if a > b else 1 if a == b else 0),
                                  (m.get("team_b"), b, a, 3 if b > a else 1 if a == b else 0)):
            row = table.setdefault(team, {"team": team, "played": 0, "won": 0,
                                          "drawn": 0, "lost": 0, "points": 0,
                                          "for": 0, "against": 0})
            row["played"] += 1
            row["for"] += gf
            row["against"] += ga
            row["points"] += pts
            row["won" if pts == 3 else "drawn" if pts == 1 else "lost"] += 1
    standings = sorted(table.values(),
                       key=lambda r: (-r["points"], -(r["for"] - r["against"]), -r["for"]))

    # public venue names only (from confirmed bookings -> venue records)
    match_dates = {m.get("date") for m in matches}
    venues = []
    for b in _find(st, "booking"):
        if b.get("status") != "confirmed":
            continue
        # only bookings explicitly tied to THIS tournament — an untagged or
        # other-tournament booking on the same dates must not leak venue names
        if b.get("tournament") != tname and b.get("tournament_id") != tid:
            continue
        dates = {b.get("date"), *(b.get("dates") or [])} - {None}
        if not (dates & match_dates):
            continue
        v = _get(st, b.get("venue") or "")
        if v and v.get("name"):
            entry = {"name": v["name"], "dates": sorted(dates & match_dates)}
            if v.get("city"):
                entry["city"] = v["city"]
            if entry not in venues:
                venues.append(entry)

    # Real group membership: the teams that actually play in each group-stage
    # fixture, not just the stage label. Knockout placeholder names ("A1",
    # "Winner SF1") never appear because only "Group *" stages are read.
    groups = []
    for stage in sorted({m.get("stage") for m in matches
                         if str(m.get("stage") or "").startswith("Group")},
                        key=str):
        members = sorted({t for m in matches if m.get("stage") == stage
                          for t in (m.get("team_a"), m.get("team_b")) if t})
        groups.append({"name": stage, "teams": members})
    return {
        "name": rec.get("name") or rec.get("canonical_name") or tname,
        "sport": (rec.get("sport") or ""),
        "start_date": rec.get("start_date"),
        "end_date": rec.get("end_date"),
        "status": rec.get("status"),
        "venues": venues,
        "fixtures": fixtures,
        "groups": groups,
        "standings": standings,
        "generated_at": now(),
    }
