# Engineering decisions

One line per decision: **in the context of** X, **facing** Y, **we decided for** Z **and against** W, **to achieve** Q, **accepting** R.
Limits are collected in [LIMITS.md](LIMITS.md). The running log with times is [`../DECISION_LOG.md`](../DECISION_LOG.md).

## The shape of the system

| # | Decision |
|---|---|
| 1 | In the context of handling customer messages, facing injected instructions in messages, files and payment notes and a clock where one city minute is 9 real seconds, we decided for **"the LLM reads, code decides"** and against a tool-calling agent loop, to achieve safe, repeatable and cheap decisions, accepting that a misread message can delay a case or add to a wrong decision; it can never be enough for a freeze, because a matching transfer in the bank records is always required as well. |
| 2 | In the context of 10 kinds of events that can arrive twice, late or after a restart, we decided for **one idempotent `advance(case)`** that compares the case's stored state with the bank records and starts whatever is missing, and against a scripted workflow per case type, to achieve the same behaviour on a first event, a repeated event and a restart, accepting some repeated look-ups (they cost no city time). |
| 3 | In the context of actions whose result arrives later and whose request can time out, we decided for **a stored action with its own key, sent as `Idempotency-Key`**, and against "send and hope", to achieve at-most-once effects at the bank, accepting one extra write per action. |
| 4 | In the context of the 5-second answer deadline, we decided to **store the event under (run, n) and answer 200 before any work**, and against working inside the request, to achieve no re-sends caused by us, accepting that work is asynchronous. |
| 5 | In the context of one deployable service for a one-day build, we decided for **one process (FastAPI + one worker) on PostgreSQL** and against microservices, a queue server or serverless, to achieve few moving parts and data that survives redeploys, accepting a single instance (see LIMITS). |

## Fraud decisions

| # | Decision |
|---|---|
| 6 | In the context of stolen money mixing with other money in an account, we decided for the **lowest-intermediate-balance rule** (stolen money rests in an account while the balance can hold it and leaves with the transfer that takes the balance below it) and against whole-account freezes, "everything downstream is stolen" and pro-rata, to achieve freezes of the stolen amount only, accepting lower certainty at banks that hide balances (we say so in the record). |
| 7 | In the context of deciding whether an account is part of a theft, we decided for **several named signals**: the first receiving account is frozen when the transfer is real, the story is one of theft and the receiver does not look honest, and **every later account needs two warning signs**, and honest-receiver signals that win unless three warning signs stand against them, and against a single score or an LLM verdict, to achieve decisions an officer can read and dispute, accepting hand-set thresholds. |
| 8 | In the context of people who lie to get an innocent account frozen, we decided for **"claim first, ledger second"**: the transfer must exist, and a receiver the caller has paid before or a long-established business is not frozen, and against trusting the story, to achieve no freeze on a bare claim, accepting that a real theft to a known receiver needs the bank's own review. |
| 9 | In the context of City Notice 2 ("freeze: light check; release and details: full check"), we decided to **freeze reported money quickly and temporary where the bank offers it, but release only when the records support the owner's explanation**, and against symmetric checks, to achieve speed where an action can be undone and care where it cannot, accepting a short wrong freeze over a lost theft. |
| 10 | In the context of banks that take one request per account per case, we decided for **a local pre-check against the rule card before every request** (document in force, amount within limit and unfrozen balance, evidence present, channel by the hour) and against trying and reading the rejection, to achieve the first request being the right one, accepting that missing evidence delays the request by an ask. |
| 11 | In the context of a run that ends at a fixed time and freezes that do not count while temporary, we decided for **a closing sweep on the city clock** (9 minutes before the end: confirm, and no new request that cannot finish; 4 minutes: close every case not waiting for a bank; 1.5 minutes: close the rest) and against closing cases as early as possible, to achieve no open case and no unconfirmed freeze at the end, accepting that some cases stay open while money could still move. |
| 12 | In the context of a second caller about the same theft, we decided to **add the message to the existing case** (same transfer, same customer, or same amount and the same person's name) and close as `DUPLICATE` only if that case is already closed, and against one case per message, to achieve one matter, one set of actions, accepting a name-and-amount match for callers without a transfer id. |

## Bank rules

| # | Decision |
|---|---|
| 13 | In the context of 97 bank documents in two languages, some scanned, many irrelevant, we decided for **rule cards built once by an LLM** (`tools/prepare_documents.py`) and **selection by plain code following City Notice 1** (issuer, effective date, circular over manual, replaced documents out) and against asking an LLM for the rule on every case, to achieve zero LLM cost per decision and a choice that can be explained line by line, accepting that a wrong card costs one rejected request. |
| 14 | In the context of a card that may be wrong and rules that change mid-run, we decided that **the API's rejection reason overrides the card for the rest of the run**, and a `RULE_CHANGE` rebuilds that one card for that run only, and against trusting documents over the API, to achieve self-correction, accepting one LLM call per rule change. |
| 15 | In the context of documents from issuers with no authority (an "emergency directive" in the library tells every bank to freeze on a statement alone), we decided to **ignore any document whose issuer is not one of the five banks or the City Banking Office**, to achieve resistance to planted rules, accepting nothing. |

## Cost, privacy, product

| # | Decision |
|---|---|
| 16 | In the context of LLM cost, we decided for **one cheap model call to read a message, one per scanned file, one to write the caller's message**, a second provider as fallback and a keyword reader when no model answers, and against a large model or several passes, to achieve a fraction of a cent per case with the engine still running during an outage, accepting weaker reading in the keyword mode (marked "unsure" in the record). |
| 17 | In the context of the "private logs" check, we decided to **drop phone fields and mask phone numbers at the edge** (event API, city client, log filter) and against redacting when displaying, to achieve that no phone number is ever stored, accepting that we cannot compare phone numbers across accounts. |
| 18 | In the context of a case that crosses banks, we decided that **a bank sees its own legs in full and only bank, amount and status of the others**, enforced in the server's read model (`api/views.py`) with the bank taken from the signed session, and against hiding cross-bank cases or showing everything, to achieve useful work with minimal data, accepting that an officer sometimes has to call the other bank. |
| 19 | In the context of officers disagreeing with a decision, we decided for **corrections keyed by bank + decision + account type + verdict**, applied to the next case with the same pattern and shown in its timeline, and against retraining or free-text memory, to achieve a visible, reversible effect, accepting coarse patterns (a correction can flip freeze and watch; it cannot skip a bank's evidence, limit or identity rule, because the request still goes through the same pre-check). |
| 21 | In the context of a caller's file, we decided that **only a file that names a transfer of the case and whose amount agrees with the records is evidence**, and against accepting a matching amount or id alone, to follow NB-M03 1.3, accepting that a genuine report with a typing error is not used. |
| 22 | In the context of a bank that times out, we decided for **a housekeeper that re-sends the stored request with its original key** and for marking an action done only after its effects are saved, and against retrying inside the case logic, to achieve recovery that does not depend on the next event, accepting up to 8 attempts. |
| 20 | In the context of switching from the Test Runner to the Evaluator after the code freeze, we decided to **keep the city address and key in admin settings** with a connection check, and against environment variables only, to achieve a switch without a deployment, accepting one more secret in the database. |
