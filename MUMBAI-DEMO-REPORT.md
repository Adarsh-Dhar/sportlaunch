# SportLaunch demo run — Mumbai U-16 Football Tournament

Date: 2026-12-21 · Database: `mumbai-fresh.db` · Mode: demo (simulated adapters, no real email)

## What was asked

```
python -m sportlaunch --db mumbai-fresh.db start \
  "Organise one Under-16 football tournament in Mumbai" --budget 500000
```

The Programme Director decomposed the goal into 11 specialist tasks, each run by a
Google ADK agent (Gemini) with a durable SQLite task engine, a policy gate
(approval tiers R2–R4), and a simulated outreach adapter.

## How the agents answered — final task status

| Agent | Task | Result |
|---|---|---|
| community | Outreach to schools/NGOs | **done** — invited Demo Public School, Demo Municipal School, Demo Child Trust, Demo Youth NGO; replies classified as interested |
| venue | Find and book a ground | **done** — Demo Ground River booked for 2027-01-20 @ ₹12,000 (Demo Ground North was unavailable) |
| sponsorship | Find sponsors | **done** — researched Example Steel CSR (declined) and Example Sports Foundation (interested) |
| finance | Budget ₹5,00,000 | **done** — venue/logistics ₹2,00,000; equipment/kits/medals ₹1,50,000; operations ₹1,00,000; workforce ₹80,000; safety ₹50,000; ₹50,000 contingency |
| tournament | Format & fixtures | **done** — two groups + knockouts, 8 teams, 15 matches, 2027-01-20 → 2027-01-27, no conflicts |
| workforce | Staff & volunteers | **done** — coaches, umpires and volunteers recruited; umpire shifts assigned for every match date |
| safeguarding | Child-safety protocols | **done** — consent protocols, guardian forms, minor-safety guidelines |
| procurement | Equipment & kits | **done** — order placed with Demo Sports Mumbai @ ₹18,000 |
| impact | Measurement & reporting | **done** — metrics, pre/post surveys, reporting framework |
| safety | Medical & safety readiness | **blocked** — all 8 checks verified; sign-off refused pending a fresh weather check |
| operations | Run sheet & logistics | **blocked** — correctly refused to produce a run sheet without safety sign-off |

## Human-in-the-loop decisions

37 approvals were reviewed and granted, 1 rejected:

- **R2 outreach** (send_email, request_quote, request_availability, request_supplier_quote,
  request_medical_quote) — approved after reviewing recipient, template and content.
- **R3 spend** (confirm_booking ₹12,000 venue, place_order ₹18,000 supplier) — approved.
- **R4 human-only verifications** — verify_safety_check ×6, verify_venue_documents,
  verify_medical_credentials ×9 — approved after reviewing the underlying evidence.
- **Rejected**: `verify_safety_check` for `first_aid_coverage` — wrong check name
  (the real check is `first_aid_cover`); the tool would have refused it anyway.

Three questions were answered by the human:

1. **Safety agent** — `check_medical_coverage` showed gaps because bookings used date
   ranges. Answer: record a quote + confirmed booking for *each* match date
   (2027-01-20 → 2027-01-27), attach credentials, then request verification.
2. **Procurement agent (×2)** — simulator replies always say "cricket kit". Answer:
   use Demo Sports Mumbai; the football order was already fulfilled; treat replies as
   generic simulator text and do not re-procure.

One human note was injected into the workforce task: the derived `staffing` safety
check needs an assigned shift on *every* match date, so the agent requested umpire
availability for 2027-01-21 → 2027-01-26 and assigned both umpires across the week.

## Why it stopped (by design, not a bug)

`request_safety_signoff` enforces `_safety_ready`: every mandatory check verified,
no unresolved critical incidents, and a weather forecast retrieved **within 14 days
of the event**. The tournament starts 2027-01-20 and today is 2026-12-21 — the check
is 30 days out, so the engine reports:

```
Safety sign-off blocked: weather check is 30 days before the event; recheck within 14 days
```

To finish: on/after ~2027-01-06 re-run the safety task (fresh `record_weather_check` →
human verify → sign-off), then resume — `operations` will then produce the run sheet.

## Bugs found and fixed during the run

1. **`TypeError` in `request_safety_signoff`** — the tier-4 `check=_safety_ready` is
   invoked with all tool args including `event_date`, crashing the agent turn.
   Fixed: `_safety_ready(tournament, **_)` in `sportlaunch/tools/domain.py`.
2. **Test gap** — `test_every_tool_on_every_agent` failed because `find_contact_email`
   was wired into `OUTREACH` but never exercised. Fixed by adding the call to the
   `outreach()` helper in `tests/test_all_tools.py`.

`pytest`: **15 passed**.
