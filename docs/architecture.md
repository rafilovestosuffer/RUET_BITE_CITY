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

## What happens when things go wrong

```mermaid
flowchart TD
  A["Same event twice"] --> A1["unique (run, n): second insert is a no-op, still 200"]
  B["Backend restarted mid-run"] --> B1["on start: events left 'new' or 'working' run again,<br/>GET /runs/{run}/inbox fetches what was missed"]
  B1 --> B2["advance(case) is idempotent: every action has its own stored key,<br/>so nothing is sent twice"]
  C["Bank 503 / 504"] --> C1["same Idempotency-Key retried with backoff;<br/>action stays RETRY and the housekeeping tick tries again"]
  D["Freeze rejected"] --> D1["reason stored as a lesson for the run;<br/>next request is corrected (basis, evidence, channel, amount)"]
  E["Rule changes mid-run"] --> E1["new rule card for this run only;<br/>freezes under review are confirmed again"]
  F["LLM down or out of credit"] --> F1["fallback model, then keyword reader and template texts"]
  G["Run about to end"] --> G1["7 city minutes left: confirm temporary freezes;<br/>2.5 left: close every open case with its honest outcome"]
```

## Modules (`backend/app`)

| Module | Job |
|---|---|
| `api/events.py` | The event API: key check, phone removal, store, 200 |
| `core/pipeline.py` | Exactly-once event storage, routing of messages, catch-up, housekeeping on the city clock |
| `core/engine.py` | The case engine: `advance(case)` for theft and release cases, action keys, applying results, closing |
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
