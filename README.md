# SportLaunch agents

A Programme Director and eleven specialists on Google ADK, with a durable task engine,
a policy gate in code, and demo / live adapters. No frontend.

## Run
    python3 -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env    # add your key, then: source .env
    python -m pytest -q     # offline, no key needed

    python -m sportlaunch start "Organise one Under-16 cricket tournament in Pune" --budget 200000
    python -m sportlaunch approvals
    python -m sportlaunch approve <approval-id>
    python -m sportlaunch resume
    python -m sportlaunch event "Demo Coach A has cancelled"   # then resume
    python -m sportlaunch answer <question-id> "Pune"
    python -m sportlaunch log

Repeat approve / resume until no work is left. Use a new `--db` file for a fresh run.
Start with one tournament: five use many more model calls and can hit free-tier limits.

## Layout
    sportlaunch/agents.py      the 12 agents and their tool lists
    sportlaunch/engine.py      tasks, dependencies, retries, reply routing
    sportlaunch/policy.py      approval tiers, idempotency, audit
    sportlaunch/adapters.py    simulator and Gmail
    sportlaunch/tools/         tool functions
    sportlaunch/store.py       SQLite

ADK runs each agent's model and tool loop. Ordering between agents is handled by
`engine.py`, not by ADK graph workflows.

## Limits
Demo mode covers every tool with simulated results. In live mode, only email (to
`ALLOWED_RECIPIENTS`) and distance calculation are real; search, place details, weather,
forms and payments are blocked. No WhatsApp, phone or MCP servers. Follow-ups fire only
when you run `resume`. A sender address match is not strong verification.
Use synthetic child data only.
# sportlaunch
