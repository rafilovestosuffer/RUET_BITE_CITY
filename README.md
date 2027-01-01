<div align="center">

<img src="frontend/assets/icon.svg" alt="Golden Hour logo" width="72">

# Golden Hour

**Autonomous cross-bank fraud response for Byte City.**<br>
When stolen money moves between banks, this service moves faster than the crew.

![Python 3.12](https://img.shields.io/badge/Python-3.12-233722)
![FastAPI](https://img.shields.io/badge/FastAPI-backend-00904D)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-storage-233722)
![Front end](https://img.shields.io/badge/Front_end-ES_modules,_no_build-D5B96B)
![Deploy](https://img.shields.io/badge/Deploy-Docker_on_Railway-00904D)

[Live service](https://golden-hour-production-7913f8fe.up.railway.app) ·
[Screenshots](#screenshots) ·
[Architecture](docs/architecture.md) ·
[Engineering decisions](docs/DECISIONS.md) ·
[Runbook](docs/RUNBOOK.md)

</div>

![Admin overview: money reported stolen, frozen, still at risk and taken as cash](docs/images/admin-overview.png)

## Contents

- [Overview](#overview)
- [Features](#features)
- [Logins for judges](#logins-for-judges)
- [Screenshots](#screenshots)
- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Testing](#testing)
- [When things go wrong](#when-things-go-wrong)
- [Deployment](#deployment)
- [Project structure](#project-structure)
- [Documentation](#documentation)
- [Team](#team)

## Overview

Golden Hour is one service that all five banks of Byte City subscribe to. A customer writes to their bank in Bangla,
Banglish or English, and the bank passes the message on. From there, with nobody clicking anything, the service:

1. understands the message,
2. follows the stolen money across the banks,
3. finds the rule each bank has in force,
4. asks the right bank to freeze only the stolen amount,
5. releases money that was frozen by mistake and refuses claims the records do not support,
6. records every step with its reason, its evidence and the document behind it.

> **The LLM reads, code decides.** A low-cost model turns messages and scanned files into typed claims. Plain, repeatable
> code checks each claim against the bank records, traces the money, picks the rule and acts. The model has no tools, so
> text in a message, a file or a payment note cannot become an instruction.

## Features

| Feature | What it does | Where to look |
|---|---|---|
| Money tracing | Follows the stolen amount hop by hop with the lowest-intermediate-balance rule. Freezes an amount, never a whole account | `core/trace.py` |
| Bank rules as data | 97 bank documents turned into rule cards before any run; code selects the one in force, also when a rule changes mid-run | `core/rules.py`, `backend/prepared/rule_cards.json` |
| Money map | One lane per bank: frozen, requested, not frozen yet, taken as cash, honest receiver | Case page, "Money map" |
| Linked cases | Reports whose money reached the same account are tied together | Case page, "Linked cases" |
| Officer corrections | An officer marks a decision wrong; the next similar case at that bank takes it into account and says so | Case page, "Mark this decision wrong" |
| Privacy | Phone numbers are removed before text is stored, logged or sent to a model; each officer sees only the cases of their own bank | `privacy/redact.py`, `auth.py` |
| Exactly-once actions | Each action has its own stored key, so retries and restarts never send it twice | `core/outbox.py` |
| Cost control | The cost of every model call is stored against its case | Admin panel, "LLM cost" |

One exception to the privacy row: a scanned page goes to the vision model as an image and cannot be masked first. What the
model reads from it is masked before it is stored.

## Logins for judges

| Role | Sign in at | Email | Password |
|---|---|---|---|
| Service admin | [Admin panel](https://golden-hour-production-7913f8fe.up.railway.app/#/login/admin) | `admin@goldenhour.app` | `Adm-rqKv2ZpcQujV` |
| Byte City Bank officer | [Bank portal](https://golden-hour-production-7913f8fe.up.railway.app/#/login) | `officer.bcb@goldenhour.app` | `Bcb-ltldqFlSfvt-` |
| Neon Bank officer | [Bank portal](https://golden-hour-production-7913f8fe.up.railway.app/#/login) | `officer.neon@goldenhour.app` | `Neo-0xZpBVpLzDql` |

The admin sees every bank. Each officer sees only the cases that involve their own bank. These accounts exist only for judging
this event. Please do not change the city connection or restart the backend while a run is being played.

## Screenshots

All screenshots use the built-in demo data. Every person, account and amount in them is fictional.

### One case, understood in under a minute

What was stolen, where it is now, what happens next, and why each account was judged the way it was.

![Case page with the plan, the decision for each account and the money map](docs/images/case-page.png)

### Every step with its reason, rule and evidence

Each step shows where it comes from: a bank record, a bank answer, a reading by AI, or a decision by rule.

![Case timeline with reasons, rules and evidence, beside the freezes and open doubts](docs/images/case-timeline.png)

<details>
<summary><b>More screens:</b> bank portal, case list, failures, LLM cost, sign-in</summary>

<br>

**Bank portal.** An officer sees only the cases that involve their own bank.

![Bank officer portal overview](docs/images/portal-overview.png)

**All cases**

![Case list with filters](docs/images/admin-cases.png)

**Failures.** What failed, and whether the service handled it.

![Failures tab in the admin panel](docs/images/failures.png)

**LLM cost**, by purpose, model, run and case

![LLM cost page](docs/images/cost.png)

**Sign-in**

![Sign-in page](docs/images/sign-in.png)

</details>

## How it works

```mermaid
flowchart LR
  City["Byte City<br/>messages, bank answers,<br/>rule changes"] -->|"POST /events"| In["Event API<br/>check key, remove phone<br/>numbers, store, answer 200"]
  In --> DB[("PostgreSQL")]
  DB --> Engine["Case engine<br/>plain code: trace, judge,<br/>pick rule, act, close"]
  Engine <-->|"text in, typed claims out"| LLM["LLM gateway<br/>no tools"]
  Engine -->|"look up, ask, watch,<br/>freeze, close"| API["City API"]
  Engine --> DB
  DB --> UI["Admin panel<br/>and bank portal"]
```

1. **Receive.** `POST /events` checks the key, removes phone numbers, stores the event under (run, number) and answers 200.
2. **Read.** The message becomes claims: intent, story, transfer ids, amounts.
3. **Trace.** The engine looks up the transfer and follows the stolen amount from account to account.
4. **Judge.** Each account the money reached is judged on named signals, and code selects the bank document in force.
5. **Act.** Freeze requests, questions to the caller and watches start together. Results arrive later as events.
6. **Close.** Temporary freezes are confirmed once their proof is complete. Before the run ends, cases are closed with an
   honest outcome, a message to the caller in their language and a report to the bank.

### Message triage at a glance

![Message triage: from the incoming event, through the intent, to the outcome of the case](docs/images/message-triage.png)

This picture is simplified. In the code, attached files are read after the case is opened, a quarrel over goods is rejected
inside an opened case, and an escalation is the bank approval asked for before a large freeze. The exact routing is in
[docs/architecture.md](docs/architecture.md#how-a-message-is-routed).

How each kind of message is routed, a theft step by step, and the job of each module are in
[docs/architecture.md](docs/architecture.md).

## Quick start

**You need** Python 3.12, Docker (for PostgreSQL), a Byte City address and key, and an OpenRouter key. Without a model key the
service still runs and reads messages with keyword rules. The commands are for Windows PowerShell.

```powershell
# 1. Get the code and install the packages
git clone https://github.com/rafilovestosuffer/RUET_BITE_CITY.git
cd RUET_BITE_CITY
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt

# 2. Start the database
docker run -d --name gh-pg -e POSTGRES_PASSWORD=devpass -e POSTGRES_DB=goldenhour -p 127.0.0.1:5433:5432 postgres:16-alpine

# 3. Create the settings file, then fill in the empty values
copy .env.example .env

# 4. Start the service
cd backend
..\.venv\Scripts\python.exe -X utf8 -m uvicorn app.main:app --host 0.0.0.0 --port 9000
```

| Address | What |
|---|---|
| `http://localhost:9000/` | Admin panel and bank portal |
| `http://localhost:9000/health` | Health check |
| `http://host.docker.internal:9000/events` | Team URL to enter in the Test Runner |

To play one problem and print its record, run this from the repository root:

```powershell
.venv\Scripts\python.exe -X utf8 tools\run_problem.py D6 --spm 2
```

## Configuration

Settings are environment variables, read from `.env` on a local machine. Never commit `.env`.

| Variable | Purpose |
|---|---|
| `CITY_URL`, `CITY_KEY` | Byte City API. Can also be changed in the admin panel without a new deployment |
| `DATABASE_URL` | PostgreSQL connection. Without it the service uses SQLite, meant for tests only |
| `OPENROUTER_API_KEY` | Access to the models |
| `LLM_PRIMARY`, `LLM_FALLBACK`, `LLM_STRONG` | Optional: replace the default models |
| `SESSION_SECRET` | Signs the sessions of both panels |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | Admin sign-in |
| `OFFICER_<BANK>_EMAIL`, `OFFICER_<BANK>_PASSWORD` | Optional officer sign-in for a bank: `BCB`, `DOEL`, `NEON`, `OHB` or `SKY` |
| `PORT` | Port of the service, 9000 by default |

## Testing

```powershell
.venv\Scripts\python.exe -m pip install pytest
cd backend
..\.venv\Scripts\python.exe -X utf8 -m pytest -q
```

Last full run, 1 January 2027: **518 passed, 53 skipped**. These tests need no server, city, model or internet connection.

| Layer | What is checked |
|---|---|
| Rules and decisions | One rule at a time: which document applies, what a freeze needs, what a bank may see |
| Reading | 117 messages in Bangla, Banglish and English, with what a person would understand |
| Simulated nights | Whole nights against a simulated city, with moving thieves, bank outages, lost events and restarts |
| The real Test Runner | Practice and test problems, locally and against the deployed service |

Details are in [docs/TESTING.md](docs/TESTING.md), and the record of what was run and found is in
[docs/VERIFICATION.md](docs/VERIFICATION.md).

## When things go wrong

Each failure is recorded together with what the service did about it.

| Failure | Response |
|---|---|
| The same event arrives twice | Stored once, answered 200 both times |
| An event is missed | Read from the city's inbox |
| A bank is down | The stored request is sent again under the same key |
| A result never arrives | The action is read from the city and its result applied |
| The model is slow or down | A second provider, then keyword rules and fixed texts |
| The backend restarts mid-run | Open cases continue from PostgreSQL; no action is sent twice |

To try it, open the admin panel, go to **City connection** and press **Start a 30 second outage** or **Restart backend**. The
drills are in the [runbook](docs/RUNBOOK.md#drills-break-it-on-purpose-and-watch). What this design cannot do is written down in
[docs/LIMITS.md](docs/LIMITS.md).

## Deployment

One Docker image serves the API and both panels. On Railway, `railway.json` sets the build, the health check and the restart
policy. Every push to `main` starts a new deployment. The steps are in the [runbook](docs/RUNBOOK.md#deploy-railway).

To check a deployment from outside:

```powershell
.venv\Scripts\python.exe tools\check_deployed.py https://golden-hour-production-7913f8fe.up.railway.app
```

## Project structure

```text
.
├── backend/
│   ├── app/
│   │   ├── api/          event API, admin API, portal API
│   │   ├── city/         Byte City client
│   │   ├── core/         case engine, tracing, rules, plan, delivery
│   │   ├── llm/          the only place a model is called
│   │   ├── privacy/      phone number removal
│   │   └── store/        database
│   ├── prepared/         rule cards built from the bank documents
│   └── tests/            unit tests and the simulated city
├── frontend/             admin panel and bank portal
├── docs/                 documentation and screenshots
├── tools/                document download, rule cards, drills, checks
├── DECISION_LOG.md       decisions in the order they were made
├── Dockerfile
└── railway.json
```

## Documentation

| Document | Read it for |
|---|---|
| [Architecture](docs/architecture.md) | Diagrams, and the job of each module |
| [Code tour](docs/CODE_TOUR.md) | One theft through the code, in the order it runs |
| [Engineering decisions](docs/DECISIONS.md) | What was chosen, what was rejected, and why |
| [Decision log](DECISION_LOG.md) | The running record of those decisions |
| [Limits](docs/LIMITS.md) | What breaks first, and the fix |
| [Runbook](docs/RUNBOOK.md) | Run, restart, deploy and drill |
| [Testing](docs/TESTING.md) | How the service is tested |
| [Verification](docs/VERIFICATION.md) | What was run, what was found, what was fixed |
| [Front end design](docs/DESIGN.md) | Layout, colours and components of both panels |
| [Presentation sheet](docs/PRESENTATION.md) | The live demo, step by step |

## Team

Built by **CUET_AL_Masaar** at the Byte City AI Hackathon, RUET CSE Fest 2K27 (Mission 02), on 1 January 2027.
