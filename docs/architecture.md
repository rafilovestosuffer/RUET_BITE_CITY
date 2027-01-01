# Architecture

## The whole picture

```mermaid
flowchart LR
  subgraph City["Byte City (Test Runner / Evaluator)"]
    EV["events: messages, results, rule changes"]
    API["API: look up, ask, watch, freeze, close"]
  end
  subgraph Service["Golden Hour (one process)"]
    IN["POST /events<br/>check key, remove phone numbers,<br/>store (run, n), answer 200"]
    DB[("PostgreSQL<br/>events, cases, steps, actions,<br/>freezes, rule cards, llm calls")]
    W["worker: one handler per event kind"]
    ENG["case engine (plain code)<br/>trace, judge, pick rule, act, close"]
    LLM["LLM gateway<br/>read message / file / document<br/>no tools, typed output, metered"]
    UI["admin panel + bank portal<br/>(bank scope enforced on the server)"]
  end
  EV --> IN --> DB --> W --> ENG
  ENG -- "claims only" --> LLM
  ENG -- "actions with Idempotency-Key" --> API
  ENG --> DB --> UI
```

## One theft, step by step

```mermaid
sequenceDiagram
  participant C as City
  participant S as Service
  participant L as LLM
  participant B as Bank (via City API)
  C->>S: MESSAGE (n=6)
  S-->>C: 200 (event stored)
  S->>L: read message -> intent, story, ids (claims)
  S->>C: look up transfer, accounts, transfers (instant)
  Note over S: trace stolen amount, judge each account, pick rule card
  S->>C: open case
  par at the same moment
    S->>B: REQUEST_FREEZE (amount, basis, evidence)
    S->>B: ASK_CALLER HOW_IT_HAPPENED
    S->>B: WATCH_ACCOUNT
  end
  C->>S: TRANSFER_SEEN -> trace extended
  C->>S: ACTION_RESULT (ACCEPTED, TEMPORARY)
  S->>B: CONFIRM_FREEZE when the proof is complete
  C->>S: ACTION_RESULT (PERMANENT)
  S->>C: close case (outcome, message to caller, report to bank, evidence)
```

## How a message is routed

```mermaid
flowchart TD
  M["POST /events (MESSAGE)<br/>phone numbers removed, stored, 200 answered"] --> R["The message text is read into claims<br/>(model, or keyword rules when no model answers)"]
  R --> I{"Intent"}
  I -- "SPAM or OTHER" --> S["Short reply, no case<br/>(with a transfer id in the bank's form it is handled as a theft report)"]
  I -- "QUESTION" --> Q["Answered from the bank's notices first,<br/>then its documents in force"]
  I -- "RELEASE_REQUEST" --> L["A freeze the caller may ask about: release case,<br/>identity and records checked (City Notice 2)<br/>None: a reply, no case"]
  L --> L1["RELEASED"]
  L --> L2["RELEASE_REFUSED"]
  I -- "THEFT_REPORT" --> D{"Same theft as an earlier case?"}
  D -- "yes, still open" --> J["Message joins that case"]
  D -- "yes, already closed" --> U["DUPLICATE"]
  D -- "no" --> T["Theft case opened, attached files read,<br/>transfer looked up, money traced"]
  T -- "quarrel over goods, sent by mistake,<br/>or an honest receiver" --> X["REJECTED"]
  T -- "stolen money rests in an account" --> P{"Rule card: what is missing?"}
  P -- "a proof" --> A["Ask the caller for the statement<br/>or the police report"]
  P -- "an approval" --> E["ESCALATE: ask the bank first,<br/>above its limit"]
  A --> P
  E --> P
  P -- "nothing" --> F["Freeze request for the stolen amount"]
  F -- "temporary" --> C["Confirmed when the proof is complete"]
  F -- "permanent" --> O["RECOVERED, PARTIAL or LOST"]
  C --> O
```

## What happens when things go wrong

```mermaid
flowchart TD
  A["Same event twice"] --> A1["unique (run, n): second insert is a no-op, still 200"]
  B["Backend restarted mid-run"] --> B1["on start: events left 'new' or 'working' run again,<br/>GET /runs/{run}/inbox fetches what was missed"]
  B1 --> B2["advance(case) is idempotent: every action has its own stored key,<br/>so nothing is sent twice"]
  C["Bank 503 / 504 / no answer"] --> C0["before each later attempt: is its rule still in force, is the money still there, is the desk the same?<br/>If not, and the bank certainly never took it: taken back, decided again"]
  C0 --> C1["the stored request is sent again under its stored key<br/>by its own task: after 1, 2, then every 3 city minutes"]
  C1 --> C2["delivered exactly once;<br/>the closing sweep is never held up by a bank that is down"]
  H["Result never reaches its case"] --> H1["2 city minutes overdue: the action is read from the city<br/>and its result applied"]
  I["Handling an event fails"] --> I1["event kept, tried again 5 times with a growing pause;<br/>the worker never stops"]
  J["Two callers, same theft, same second"] --> J1["one lock per run decides: same matter or a new case"]
  D["Freeze rejected"] --> D1["reason stored as a lesson for the run;<br/>next request is corrected (basis, evidence, channel, amount)"]
  E["Rule changes mid-run"] --> E1["the old rule is out at once, before the new one is read; the bank's cases wait those seconds;<br/>new rule card for this run only, freezes under review are confirmed again with every proof and approval it asks for"]
  F["LLM slow, down or out of credit"] --> F1["12 s, then 8 s on a second provider, then keyword reader and fixed texts;<br/>3 failures in a row: model skipped for 45 s"]
  G["Run about to end"] --> G1["9 city minutes left: confirm temporary freezes; 4: close what is not waiting for a bank;<br/>2: close the rest, except a case whose bank answers in time; the city's outcome wins over ours"]
  K["A decision turns out wrong"] --> K1["the engine lifts its own freeze; an owner's complaint is checked against the records;<br/>an officer's correction is used in the next similar case"]
```

Every one of these is written to the `failures` table with what the service did about it, and shown in the admin panel
(Overview: "When things went wrong"; Activity and failures: tab Failures).

## How a case is planned and planned again

There is no planner model and no script. Every event, every bank answer and every third city minute the same function looks at the
case and the bank records as they are now and works out what is still missing. `core/plan.py` writes down what that decision aims at
and, when the aim changes, what changed it. Officers see it on the case page as "The plan".

```mermaid
flowchart TD
  E["Something happens:<br/>a message, a bank's answer, a transfer seen, a changed rule, the clock"] --> R["Read the bank records again<br/>trace the stolen amount, judge each account"]
  R --> D{"What does each account need?"}
  D -- "honest receiver" --> N["leave it alone, write down why"]
  D -- "fewer than two signs" --> W["watch it and ask the caller"]
  D -- "stolen money rests there" --> V{"Check before sending:<br/>rule in force, evidence, approval,<br/>amount still there, desk hours"}
  V -- "something is missing" --> A["ask the caller or the bank for it<br/>(the city's API, never a person's click)"]
  V -- "complete" --> S["send the request under its own key"]
  N --> P["Compare the aim with the last one:<br/>changed? store was, now and because"]
  W --> P
  A --> P
  S --> P
  P --> Q{"Goal reached, or the run about to end?"}
  Q -- "no" --> E
  Q -- "yes" --> C["Close with what the banks really hold,<br/>and say what stayed unsure"]
```

## Modules (`backend/app`)

| Module | Job |
|---|---|
| `api/events.py` | The event API: key check, phone removal, store, 200 |
| `core/pipeline.py` | Exactly-once event storage, routing of messages, catch-up, housekeeping on the city clock |
| `core/engine.py` | The case engine: `advance(case)` for theft and release cases, action keys, applying results, closing |
| `core/plan.py` | The plan of a case in words: goal, what it waits for, what comes next, each change of plan with its cause. Decides nothing |
| `core/outbox.py` | Delivery of actions exactly once: re-sending what a bank did not take, reading results that never arrived |
| `core/trace.py` | Following the stolen amount; signals for and against an account |
| `core/rules.py` | Which document applies (City Notice 1) and what a freeze under it needs |
| `core/rulecards.py` | LLM extraction of a rule card from a document (offline, and on `RULE_CHANGE`) |
| `core/understand.py` | LLM reading of messages, answers and files into typed claims; keyword fallback |
| `core/explain.py` | Caller message, bank report, answers to ordinary questions |
| `core/records.py` | The audit trail (`case_steps`), case storage, the city clock |
| `city/client.py` | Typed Byte City client: rate limit, retries, idempotency keys |
| `llm/gateway.py` | The only LLM caller: fallback, strict JSON, cost metering per case |
| `privacy/redact.py` | Phone numbers never stored, logged or sent to a model |
| `api/admin.py`, `api/portal.py`, `api/views.py`, `auth.py` | Both panels; the bank scope comes from the signed session |
| `store/db.py` | PostgreSQL (SQLite only for local tests) |
