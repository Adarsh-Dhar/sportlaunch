"""Summarise a trace_driver run: per-agent request/response report.

Usage: ./.venv/bin/python trace_report.py /tmp/trace-run1.db
Reads /tmp/trace-<tag>-turns.jsonl, -tools.jsonl, -events.jsonl and the store,
then writes /tmp/trace-<tag>-report.md and prints a compact summary.
"""
import json
import os
import sys
from collections import defaultdict

DB = sys.argv[1]
TAG = os.path.basename(DB).replace(".db", "")
PREFIX = f"/tmp/trace-{TAG}"


def load(suffix):
    path = f"{PREFIX}-{suffix}.jsonl"
    if not os.path.exists(path):
        return []
    return [json.loads(l) for l in open(path) if l.strip()]


turns = load("turns")
tools = load("tools")
events = load("events")

by_agent = defaultdict(lambda: {"turns": 0, "tools": 0, "secs": 0.0})
for t in turns:
    a = by_agent[t["agent"]]
    a["turns"] += 1
    a["secs"] += t.get("seconds", 0)
for t in tools:
    by_agent[t["agent"]]["tools"] += 1

lines = ["# Agent run trace", "",
         f"Database: `{DB}`", "",
         "## Per-agent activity", "",
         "| agent | turns | tool calls | model time (s) |", "|---|---|---|---|"]
for agent, s in sorted(by_agent.items()):
    lines.append(f"| {agent} | {s['turns']} | {s['tools']} | {s['secs']:.0f} |")
lines += ["", f"Total tool executions: {len(tools)}", ""]

# Attach tool calls to the turn they happened in (approximate by time order).
lines += ["## Request / response log", ""]
ti = 0
for turn in turns:
    lines.append(f"### {turn['agent']} (task {turn['task'] or '-'}) — {turn['seconds']}s")
    lines.append("**Request** (prompt sent to model):")
    lines.append("```")
    lines.append(turn["request"][:3000])
    lines.append("```")
    # tool calls that occurred during this turn's time window
    calls = []
    while ti < len(tools) and tools[ti]["t"] <= turn["t"] + turn.get("seconds", 0) + 1:
        calls.append(tools[ti])
        ti += 1
    for c in calls:
        lines.append(f"- tool `{c['tool']}` args=`{json.dumps(c.get('args'), default=str)[:300]}` "
                     f"-> `{c.get('status')}` {str(c.get('error') or '')[:120]}")
    lines.append("**Response** (final model text):")
    lines.append("```")
    lines.append((turn["reply"] or "")[:2000])
    lines.append("```")
    lines.append("")

out = f"{PREFIX}-report.md"
open(out, "w").write("\n".join(lines))
print(f"wrote {out} ({len(turns)} turns, {len(tools)} tool calls, {len(events)} events)")
for agent, s in sorted(by_agent.items()):
    print(f"  {agent:14} turns={s['turns']:3} tools={s['tools']:3} secs={s['secs']:.0f}")
