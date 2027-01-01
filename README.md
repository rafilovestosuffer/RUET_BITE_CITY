# Golden Hour

**One service every bank in Byte City subscribes to. When stolen money moves between banks, it moves faster than the crew.**

Built by team CUET_AL_Masaar at the Byte City AI Hackathon (RUET CSE Fest 2K27, Mission 02), on 1 January 2027.

A customer writes to their bank in Bangla, Banglish or English. The bank passes the message to this service. From there,
with nobody helping, it understands the message, follows the money across the five banks, finds each bank's own rule,
asks the right bank to freeze only the stolen amount, releases money frozen by mistake, refuses people who lie, and
records every step with its reason, its evidence and the document behind it.

## The idea in one line

**The LLM reads, code decides.** A cheap model turns messages and scanned files into typed claims. Plain, repeatable code
checks every claim against the bank records, traces the money, picks the rule and acts. Text in a message, a file or a
payment note can never become an instruction.

## What is in this repository

| Folder | What |
|---|---|
| `backend/` | The server (FastAPI, PostgreSQL): event API, case engine, admin and portal API |
| `frontend/` | Admin panel and bank portal (plain ES modules, served by the backend) |
| `docs/` | [Decisions and rejected options](docs/DECISIONS.md), [limits](docs/LIMITS.md), [architecture diagrams](docs/architecture.md), [code tour](docs/CODE_TOUR.md), [runbook](docs/RUNBOOK.md) |
| `tools/` | Document download, rule-card builder, test harness |
| `backend/prepared/rule_cards.json` | The bank documents turned into rule cards (built once, before any run) |

## How a case runs

1. `POST /events` checks the key, removes phone numbers, stores the event under (run, number) and answers 200.
2. The message is read into claims: intent, story, transfer ids, amounts.
3. The engine looks up the transfer and follows the stolen amount hop by hop (lowest-intermediate-balance rule).
4. Each account the money reached is judged on named signals; the bank's own document in force is selected by code.
5. Freeze requests, questions to the caller and watches start at the same moment. Results arrive later as events.
6. Temporary freezes are confirmed when their proof is complete; before the run ends every case is closed with an honest
   outcome, a message to the caller in their language and a report to the bank.

## The optional tasks and how to check each

| Task | Where to look |
|---|---|
| Linked cases | Two reports whose money reached the same account show "Linked cases" on the case page and a "linked" chip in the case list (`core/engine._snapshot`) |
| Money map | Case page -> "Money map": one lane per bank, frozen / requested or starting / not frozen yet / taken as cash / honest receiver, with amounts |
| Officer corrections | Case page (as an officer) -> "Mark this decision wrong" on a decision step. A later case at that bank with the same pattern and at least 60% of the same signs shows "Officer correction #n applied" in its timeline (`core/engine._decide_and_freeze`) |
| Private logs | Phone numbers are dropped or masked before anything is stored, logged or sent to a model as text (`privacy/redact.py`); a scanned page goes to the vision model as an image and cannot be masked, its reading is masked before it is stored. Search the database and the logs for any phone number: none |

## When things go wrong

A repeated event, a missed event, a bank that is down, a result that never arrives, a failed handler, a slow model and a
restart in the middle of a run are all absorbed, and each one is recorded together with what the service did about it
(admin panel: Overview, "When things went wrong"; Activity and failures, tab Failures). Try it: admin panel ->
City connection -> **Start a 30 second outage** or **Restart backend**. The table of failures and the code behind each
row is in [docs/PRESENTATION.md](docs/PRESENTATION.md); the drills are in [docs/RUNBOOK.md](docs/RUNBOOK.md).

## Run, restart, deploy

See [docs/RUNBOOK.md](docs/RUNBOOK.md). Settings are listed in `.env.example`.
