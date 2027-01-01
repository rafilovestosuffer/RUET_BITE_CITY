# Code tour: one theft, in the order the code runs

For every member of the team: the 20 functions to know, each in one or two sentences. All paths are under `backend/app/`.
Open them in this order once and the whole system is read.

## 1. An event arrives

| Where | What it does |
|---|---|
| `api/events.receive` | Checks the city's key, removes phone numbers (`privacy/redact.scrub`), stores the event, answers 200. No work happens before the 200. |
| `core/pipeline.ingest` | Stores the event under (run, number). A copy with the same content is ignored. A gap in the numbers starts `catch_up`, which reads the city's inbox. |
| `core/pipeline.handle` | One branch per kind of event. An error marks the event as failed (it is tried again); it never stops the worker. |

## 2. A message is read (the only place a model is used in a decision path)

| Where | What it does |
|---|---|
| `core/understand.read_message` | One model call returns typed claims: intent, story, transfer ids, amounts, language, "injection attempt". If no model answers, `fallback_message` reads by keywords. |
| `llm/gateway.ask_json` | The only function that calls a model. No tools, strict JSON, a time budget, a second provider, a circuit breaker, and the cost of every call stored against its case. |
| `core/pipeline.on_message` | Routes by intent: theft report, release request, ordinary question (answered from the bank's notices and documents, `core/explain.answer_question`), or a short reply. Details of someone else's account are never given. |
| `core/pipeline.theft_intake` | Under one lock per run: is this the same matter as an open case (`_find_theft_case`: same transfer, same customer, or same amount for the same person)? Then the message is added. Otherwise a case is opened. |

## 3. The engine decides (plain code, no model)

| Where | What it does |
|---|---|
| `core/engine.advance` | The one entry point. It looks at the case's stored state and the bank records as they are now and starts whatever is missing. Safe to call twice, and after a restart. |
| `core/engine._find_seeds` | Pins down the transfer the caller means: the id they gave, or exactly one matching transfer in their own records. |
| `core/engine._look_in_own_records` and `_settle_found` | The caller names nothing ("there is some unwanted transaction"): their own records are searched at once for recent payments to accounts they had never paid. The find is a lead: with two warning signs the receiver is frozen at once, otherwise watched until the caller's answer confirms, corrects or drops it. Each payment is settled on its own: naming one of two never confirms the other, "later" is no answer, and a paper that contradicts the records proves nothing. |
| `core/trace.trace` and `_settle` | Follows the stolen amount hop by hop. Rule: stolen money rests in an account while the balance can hold it, and leaves with the transfer that takes the balance below it. |
| `core/trace.assess` | Named warning signs and honest-receiver signs for one account. One sign proves nothing. |
| `core/engine._decide_and_freeze` | Freeze, watch or leave alone, with "how sure" and the reasons. The first account needs a real transfer, a theft story and no honest-receiver sign; every later account needs two warning signs. The amount is what was traced, never the balance. |
| `core/rules.policy_for` and `plan_freeze` | Which of the bank's documents is in force (issuer, date, circular over manual, replaced ones out) and what a freeze under it needs: evidence, limit per request, approval, police report, channel. |
| `core/engine.issue` | Writes the action to the `actions` table with its own key, then sends it with that key as `Idempotency-Key`. |
| `core/engine.outdated` | Right before a waiting request is sent again: is its rule still in force, is that much money still there, does the bank want another channel by now? If so it is taken back and the case decides again. A request that may have arrived is never replaced. |
| `core/plan.remember` and `describe` | What the decisions aim at, stored after every evaluation; a change is kept with its cause ("355 Tk left DW-7719": freeze 4,777 becomes freeze 4,422). It decides nothing. |
| `core/outbox.deliver` and `reconcile` | An action a bank did not take is sent again under the same key until it answers; a result that never arrived is read from the city. |

## 4. Results come back, the case closes

| Where | What it does |
|---|---|
| `core/engine.apply_result` | Stores the result, applies its effects, and only then marks the action done. A rejection is kept as a lesson: the bank's answer beats our reading of its document. |
| `core/engine._mind_freezes` | Makes temporary freezes permanent when their proof is complete, renews them where the bank allows, confirms again after a rule change. |
| `core/engine.advance_release` | A request to lift a freeze: the owner's explanation must match the records. Someone who is not the account's login passes `_identity_check` first. |
| `core/engine.close` and `core/explain.closing_texts` | Outcome, message to the caller in their language, report to the bank, everything the engine was unsure about. |
| `core/pipeline.housekeeping` | Every second, on the city clock: retries, and the closing sweep at 9, 4 and 2 city minutes before the end. In the last two a case waits only for a bank answer that is due in time. |

## 5. What people see

| Where | What it does |
|---|---|
| `core/records.step` and `failure` | The audit trail: every step when it happens, with reasons, evidence ids, the document and what was unsure; every failure with what the service did about it. |
| `api/views.case_rows` and `case_detail` | The read model for both panels. The bank comes from the signed session (`auth.officer_only`); other banks' legs are reduced to bank, amount and status on the server. |
| `api/portal.py`, `api/admin.py` | Notices, documents, corrections; banks and officers, activity and failures, cost, city connection, readiness check, outage drill, restart. |

## If a judge says "show me", open this

| Question | Open |
|---|---|
| Where could injected text become an action? | `llm/gateway.ask_json` (no tools) and `core/understand.MESSAGE_SCHEMA` (enums, numbers, bounded strings only) |
| Where is the same event ignored? | `core/pipeline.ingest` |
| Where is a freeze limited to the stolen amount? | `core/engine._decide_and_freeze` (`want = min(...)`) and `core/trace._settle` |
| Where does the plan change, and where is that recorded? | `core/engine.advance`, `core/plan.remember`; on a case page "The plan" |
| Where is the bank's rule chosen? | `core/rules.in_force`, `policy_for`, `plan_freeze`; the cards are in `backend/prepared/rule_cards.json` |
| What happens when a bank is down? | `core/outbox.deliver`; test `tests/test_resilience.py` |
| What does a restart do? | `core/pipeline.recover` |
| Where is another bank's data hidden? | `api/views.case_detail` |
| Where are phone numbers removed? | `privacy/redact.py`; check with `tools/check_private_logs.py` |
