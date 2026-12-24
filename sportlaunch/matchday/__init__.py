"""Matchday operations: readiness scoring, disruption recovery, rehearsal
simulation, evidence packs and the public tournament portal.

Everything here is deterministic and store-driven — no model judgement can
flip a safety requirement. Functions accept an optional ``store`` so the same
code runs against the live programme Store or an isolated rehearsal
SnapshotStore.
"""
