#!/usr/bin/env python3
"""Manual smoke test for the live (non-simulated) adapters.

Verifies real retrieval from Open-Meteo (weather) and OpenStreetMap (place
discovery). This proves the adapters reach the services and return labelled,
non-simulated data — it does NOT prove venue availability, medical coverage
or any booking outcome, which still require human verification and evidence.

Requires DATABASE_URL (or a local store) and outbound network access.
Run:  python scripts/live_adapter_smoke.py
"""
import os
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sportlaunch.adapters import Live          # noqa: E402
from sportlaunch.store import Store            # noqa: E402


def main() -> int:
    store = Store()
    adapter = Live(store)

    test_date = (date.today() + timedelta(days=5)).isoformat()

    print("\n=== WEATHER ===")
    weather = adapter.weather("Mumbai", test_date)
    print(weather)
    assert weather.get("simulated") is False, "weather came from the simulator"
    assert weather.get("source") == "open-meteo"
    assert weather.get("retrieved_at")
    assert not weather.get("beyond_forecast"), (
        f"{test_date} is outside the forecast window — pick a nearer date")

    print("\n=== MEDICAL DISCOVERY ===")
    medical = adapter.search("medical", "Mumbai")
    print(medical[:10])
    assert isinstance(medical, list) and medical, "no medical places returned"
    assert all(m.get("name") for m in medical)

    print("\n=== VENUE DISCOVERY ===")
    venues = adapter.search("venue", "Mumbai")
    print(venues[:10])
    assert isinstance(venues, list) and venues, "no venues returned"
    assert all(v.get("name") for v in venues)

    print("\nLIVE ADAPTER SMOKE TEST COMPLETE")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"\nSMOKE TEST FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
