# Golden Hour (Byte City AI Hackathon, RUET CSE Fest 2K27, Mission 02)

Team CUET_AL_Masaar. Onsite build 2027-01-01, 08:30-13:00 and 14:30-16:00 (Asia/Dhaka). After 16:00 the deployed
version may be restarted but not changed. Repo: https://github.com/rafilovestosuffer/RUET_BITE_CITY (push after every step).

## HARD RULE: no commit and no push from 13:00 to 14:30 (Asia/Dhaka) on 2027-01-01
The break between the two build sessions. In that window no `git commit`, no `git push`, no merge, no amend, no tag
push, from any session, agent or teammate, for any reason. Every push redeploys the service on Railway. Keep the
changes in the working tree and commit at 14:30 or later. The hooks `.git/hooks/pre-commit`, `pre-merge-commit` and
`pre-push` refuse in that window; never pass `--no-verify`, and never edit, remove or bypass these hooks.
Source: `tools/git-hooks/no-break-commits.sh` (install on another clone with `sh tools/git-hooks/install.sh`).

## What it is
A SaaS middleware between customers and five banks (BCB, DOEL, NEON, OHB, SKY). Byte City (Test Runner on
`localhost:12027`, later the online Evaluator) sends events to `POST /events`; the backend calls the city API to
look up, ask, watch, freeze, escalate and close cases. No human clicks. Judges mark the decisions and their
recorded reasons, both panels, reliability, cost, and a live presentation.

## Core design (do not change without logging it)
- **The LLM reads, code decides.** `llm/gateway.py` is the only LLM caller; it returns typed claims. `core/engine.py`
  verifies them against bank records and acts. The LLM has no tools.
- Every event ends in `engine.advance(case)`, an idempotent re-evaluation. Each action has its own key
  (`engine.issue`), sent as `Idempotency-Key`, so retries and restarts never send anything twice.
- Events are stored under unique (run_key, n) before the 200 (`core/pipeline.ingest`); restart catch-up uses
  `GET /runs/{run}/inbox`.
- Tracing rule: lowest intermediate balance (`core/trace.py`). Freeze an amount, never an account.
- Bank rules: LLM-built rule cards (`backend/prepared/rule_cards.json`, built by `tools/prepare_documents.py`),
  chosen at run time by code following City Notice 1 (`core/rules.py`). The API's rejection reason beats the card.
- Closing sweep on the city clock: 9 min left confirm, 4 min close settled cases, 2 min close the rest, waiting only for a bank answer
  that is due in time (`pipeline.housekeeping`, `engine._answer_in_time`).
- A payment WE found (vague report) is confirmed or dropped on its own, never with its group (`engine._settle_found`).
- A waiting request is checked again before every later attempt (`engine.outdated`); one that may have arrived is never replaced.
- `core/plan.py` describes what the decisions aim at and why that changed; it decides nothing.
- Phone numbers are removed at the edge (`privacy/redact.py`): event API, city client, log filter.

## Run and test
- Backend: `cd backend; ..\.venv\Scripts\python.exe -X utf8 -m uvicorn app.main:app --host 0.0.0.0 --port 9000`
- Test Runner team URL: `http://host.docker.internal:9000/events`. Key in `.env` (`CITY_URL`, `CITY_KEY`), never committed.
- One problem: `.venv\Scripts\python.exe -X utf8 tools\run_problem.py D1 --spm 2` (D1-D12, test-1..test-8).
- Data: PostgreSQL via `DATABASE_URL` (local container `gh-pg`, port 5433); SQLite only when no URL is set (unit tests). Documents in `data/documents` (not committed).

## Rules of the event that bind the code
Runner only through its API and dashboard (never open the image). Nothing tied to one problem, person or account.
No real people's data. Every member must be able to explain the code.

See HANDOFF.md for the current state and DECISION_LOG.md for decisions.
