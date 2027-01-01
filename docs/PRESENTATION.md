# Presentation sheet (4 minutes + 4 minutes of questions)

From the deployed links, no slides. One member drives, one speaks. Diagrams: [architecture.md](architecture.md).
The sheet follows the five marking lines of the presentation: **engineering decisions 30, the live system 25,
fault tolerance 20, answers 15, clear story and value 10** (ties are broken by engineering decisions).

## Before our turn (an organiser starts a problem about 5 minutes earlier)

- Window 1: admin panel on the deployed URL, **Overview**. After sign-in the panels open on the live run by themselves; if an
  older run is shown, a green line under the top bar says "R-x has started": press **Show R-x** (or pick the run in the run picker of the top bar).
- Window 2: bank portal (BCB login), **Overview**, then **Cases**. Tab 3: admin **City connection** (outage drill, restart).
- Tab 4: `docs/architecture.md` on GitHub. Phone timer at 4:00. The owner column of the answers table is filled in.

## The 4 minutes

| Time | Line it serves | Say | Show |
|---|---|---|---|
| 0:00-0:25 | Story | "That night each of the five banks told the city what went wrong. Golden Hour is one service they all subscribe to, and it answers those five sentences. A customer writes to their own bank; we follow the stolen money across banks and get the right bank to hold only that money. Nobody clicks anything." | Portal worklist of the run that is live now (city time and minutes left in the header) |
| 0:25-1:30 | Live system | "The model only reads. Code decides." Open one live theft case and walk down: message read into claims, transfer looked up, money traced, each account judged with **how sure**, the bank's own document chosen, the freeze with its evidence ids, and what we were **unsure about**. | Case page, top to bottom: the outcome sentence, **Decisions, account by account** (decision, how sure, why, rule, evidence), the money map; **See the step** on one row jumps into the timeline; steps that arrive while we talk are marked green; **Next case** |
| 1:30-2:20 | Fault tolerance | "Now we break it." City connection: **Start a 30 second outage** for a bank with an open case (or **Restart backend**). "The request is written before it is sent, with a key. A bank that is down gets the same request again under the same key until it answers, so it can never exist twice." Then: "And when we are wrong: here the service lifted a freeze that the records did not support." | Activity and failures, tab Failures: each row with **What the service did**; Overview panel "When things went wrong"; one RELEASED case |
| 2:20-3:35 | Engineering decisions | The three decisions below, each with what we rejected, then our limits and what we would improve first. | `docs/DECISIONS.md`, `docs/LIMITS.md` |
| 3:35-4:00 | Value | "A bank gets one subscription, keeps its own rules, and can review, dispute and correct every decision. From message to first freeze request: under two city minutes at the median. About a fifth of a cent per case." | Overview (the median), LLM cost page |

## Clear story and value (10): five complaints, five answers

The complaints are quoted from the first page of the problem statement.

| Bank | What it said | Our answer | Where to see it |
|---|---|---|---|
| Byte City Bank | "By the time our customer wrote to us, the money had already moved to another bank." | Look-ups cost no city time: the stolen amount is traced across all five banks in the same minute, and each bank where money rests is asked. | Money map of a cross-bank case |
| Doel Wallet | "It looked like any other transfer, and it was cashed out before anyone told us." | The trace reaches the wallet with the report; what rests is frozen under Doel's own circular, and a Watch reports every later movement. | Timeline: "Traced the money", "Watched account ... moved money" |
| Neon Bank | "A caller asked us to. The caller was lying. We had locked an innocent person's money." | Claim first, ledger second: a transfer alone is not a theft; honest-receiver signs stop a freeze; a later account needs two warning signs; we hold an amount, never an account. | A REJECTED case; "not frozen: honest receiver" in the accounts table |
| Old Harbour Bank | "The request didn't have the proof our rules need. While we waited for it, the money left." | Each bank's documents are read once into rule cards; a pre-check makes the first request carry the right document, evidence and channel. | Freeze step: rule chip, evidence chips; Failures tab (few rejections, each corrected) |
| Skyline Bank | "Messages come all night, in Bangla, Banglish and English. More than any team can read." | The model reads (three languages, scans); code checks and acts, around the clock, for about 0.002 USD a case. | Messages and replies in the caller's language; cost page |

## Engineering decisions (30): lead with three, the rest is in DECISIONS.md

| Decision | What we rejected, and why | The limit we accept | What we would improve |
|---|---|---|---|
| **The LLM reads, code decides.** The model returns typed claims only; it has no tools. | A tool-calling agent: text in messages, files and payment notes could steer it; every extra model turn costs city minutes; its decisions cannot be replayed. | A misread message can delay a case or add to a wrong decision. It can never be enough for a freeze: a matching transfer in the bank records is always needed. | A second read when message and ledger disagree. |
| **Freeze an amount, never an account** (lowest intermediate balance). | Whole-account freezes, "everything downstream is stolen", pro rata: they hold innocent money. | Lower certainty at banks that hide balances; we say so under "unsure about". | A balance check action at banks that are not connected. |
| **Every event ends in one idempotent `advance(case)`; every action is written before it is sent, under its own key.** | Scripted workflows per case type; "send and hope". | Some look-ups are repeated (they cost no city time); one instance. | A second instance with a leader lock on the worker. |

Also ready, one sentence each: rule cards chosen by code under City Notice 1 and corrected by the API's rejection; two warning
signs for later accounts; release only when the records support the owner; the closing sweep on the city clock; bank scope
enforced in the server's read model.

## The live system (25)

- If the run is busy: the case list (urgent and unsure first), then the newest open theft case.
- If the run is quiet: the latest closed case of this run, then Overview: cases, money totals, median time to the first freeze request.
- Always say what is live: the header shows the run, the city time and the city minutes left.
- Never open the demo data during the presentation: judges want the records of the live run.

## Fault tolerance (20): what happens, and where to see it

| When this happens | The service does this | See it | Code |
|---|---|---|---|
| The same event arrives twice | Stored once under (run, number); both get 200; the copy is ignored | Failures: "same event arrived twice" | `core/pipeline.ingest` |
| An event is missed | Fetched from the city's inbox, handled through the same path | Failures: "events were missed" | `core/pipeline.catch_up` |
| The backend stops in the middle of a run | On start: unfinished events resume, missed ones are fetched, every case is looked at again; actions keep their keys | Failures: "backend restarted in the middle of a run" with counts and seconds | `core/pipeline.recover` |
| A bank is down or does not answer (the request may or may not have worked) | The stored request is sent again under its stored key by its own task: after 1, 2, then every 3 city minutes, until the closing sweep. The closing sweep is never delayed by it | Failures: "bank did not answer ... delivered on attempt N, exactly once"; the step in the case | `core/outbox.deliver`, `tests/test_resilience.py` |
| A result never reaches its case | Two city minutes after it was due, the action is read from the city and its result applied | Failures: "result event was not applied" | `core/outbox.reconcile` |
| Handling an event fails (database, city or model hiccup) | The event is kept and tried again 5 times with a growing pause; the worker never stops | Failures: "event ... failed" | `core/pipeline.handle`, `_retry_failed_events` |
| Several people write about the same theft | One case: same transfer, same customer, or same amount for the same person; even in the same second | "Another message about the same theft was added" | `core/pipeline._find_theft_case`, `intake_lock` |
| A bank rejects a freeze | Its reason overrides our reading of its document for the rest of the run; the next request is corrected | Failures: "freeze rejected" | `core/engine.apply_result`, `core/rules.plan_freeze` |
| A bank changes a rule during the run | New rule card for this run only; freezes under review are confirmed again | Step "... replaced ... with ..." | `core/pipeline.on_rule_change` |
| The model is slow or down | 12 s, then 8 s on a second provider; then a keyword reader and fixed texts in the caller's language; after 3 failures in a row the model is skipped for 45 s | Failures: "no model answered"; LLM cost page, column Failed | `llm/gateway.py`, `core/understand.fallback_message` |
| A bank changes its rule, or a police report arrives, while the model is down | The new circular is read by patterns in English and Bangla: a freeze only where the text names it with the trace, stated evidence and limits, never a carried-over permission; a text the patterns cannot read allows nothing. A text PDF is read by patterns and still checked against the records; a scan is read again three city minutes later. The model's reading replaces the pattern card when it is back | Timeline: "read by patterns because no model answered"; Failures: "replacement document read without a model" | `core/rules.read_by_patterns` (equal to the reviewed cards on all 97 library documents, `tests/test_ported.py`), `core/understand.file_by_patterns`, `core/engine._read_files_again` |
| A request waits for a bank, and its rule, the money or the desk hour changes meanwhile | Checked again right before every later attempt; if it no longer holds it is taken back and the case decides again. One that may have arrived is never replaced | Failures: "waiting request was out of date"; step "Withdrew ..." | `core/engine.outdated` |
| The run is about to end | 9 city minutes left: confirm; 4: close what is not waiting for a bank; 2: close the rest (waiting only for an answer that is due in time), with fixed closing texts | Every case closed; no temporary freeze left | `core/pipeline.housekeeping` |

**The one story to tell (run R-83, case K-5; the same happens in every test-8):** open "The plan" on the case page. We had asked
Doel for 4,777 Tk. While the bank worked on it, 355 Tk left. The plan changed by itself: freeze 4,777 became freeze 4,422, and the
account the 355 Tk went to was watched from that minute. Doel refused the first request (not enough balance) and took the second.
At 00:01 Doel changed its rule; the plan moved from DW-C11 to DW-C12. End: 49,575 of 50,000 Tk frozen, nobody clicked.
Look up the same case in the run that is shown live before telling it; never quote it if that run does not hold it.

**When a decision turns out to be wrong**

| Route | What happens | Where |
|---|---|---|
| The caller's own later statements show no theft | The engine lifts its own freeze and closes the case as rejected; the old and the new reasoning both stay on record | `core/engine.advance_theft` |
| The owner of a frozen account complains | The explanation is checked against the records; a freeze that does not hold is lifted within about 2 city minutes (`RELEASED`), a solid one is kept with the reason | `core/engine.advance_release` |
| An officer disagrees | "Mark this decision wrong" with a reason; the next similar case at that bank shows "Officer correction applied" | Case page, `api/portal.add_correction` |
| Our reading of a bank's rule was wrong | The bank's rejection reason corrects the next request | `run_lessons`, Failures tab |

## Answers (15): one sentence, then show it. Say "not measured" when it is not.

| Question | Answer | Show | Owner |
|---|---|---|---|
| Is it an agent? Where is the plan? | It pursues a goal, looks again after every event, checks each action before it is sent and changes its plan when the facts change. The plan is stored with its changes and causes. The decisions are code, not a model, so they can be replayed and explained. | "The plan" on a case page; `core/plan.py`, `core/engine.advance` | |
| What did you get wrong today? | A request refused for its channel at 23:30 taught our code the wrong lesson for the rest of the run, and 41,779 Tk left as cash. We found it in a replay, fixed it, and a test holds it. | `docs/VERIFICATION.md` row 56 | |
| Why not an agent that calls tools? | Messages, files and payment notes are untrusted; our model has no tools and returns typed fields only; a freeze also needs a matching transfer; and one city minute is 9 seconds. | `llm/gateway.py`, `core/understand.py` | |
| What if the LLM misreads a message? | It can delay a case; it cannot be enough for a freeze. A theft story is not erased by one vague later answer. With no model, a keyword reader keeps the engine running. | `core/understand.py` | |
| How do you catch a liar? | Claim first, ledger second: the transfer must exist, and a receiver the caller paid before or a long-established business is not frozen. | A REJECTED case | |
| How sure must you be before you freeze? | The first account: a real transfer, a theft story and no honest-receiver sign. Every later account: two warning signs. Each step says high, medium or low and why. | "How sure" line in a freeze step; `core/trace.assess` | |
| Why this tracing rule? | Stolen money rests while the balance can hold it; money an innocent person pays in later is never touched. | `core/trace.py`, its unit test | |
| How do you pick the bank's rule? | Rule cards built once; chosen by code: issuer, effective date, circular over manual, replaced documents out. A document from a non-bank issuer has no force. | `core/rules.py`, portal page Bank documents | |
| What if your rule card is wrong? | A pre-check runs before every request; if the bank still rejects, its reason corrects the run. | Failures tab | |
| A bank is down? | The table above; start the outage drill. | City connection, Failures | |
| What does a restart lose? | Nothing in our drills: events are stored before the 200, missed ones come from the inbox, actions keep their keys. Measured locally in the middle of two runs (0.4 s and 1.1 s to resume). On the host: the measured figure, or "not measured". | Failures: "backend restarted" | |
| What may a second bank see? | Its own legs in full; of other banks' legs only bank, amount and status. The bank comes from the signed session. | `api/views.py`; sign in as the other bank | |
| How do you avoid freezing twice or too much? | One key per request; the total frozen for a theft never exceeds the stolen amount; a freeze never exceeds what was traced into that account. | `core/engine._decide_and_freeze` | |
| When do you NOT act? | Goods quarrels, payments sent by mistake, honest receivers, a later account with fewer than two signs, requests about someone else's account. Each with a written reason. | REJECTED and reply-only steps | |
| What is your weakest point? | Money that is already moving: a freeze takes about 6 city minutes. We say `PARTIAL` or `LOST` with the cash-out shown. | A PARTIAL case | |
| What would you improve first? | Thresholds calibrated on officer corrections; a second instance; two-model agreement on fraud rule cards; a rate limiter per run. | `docs/LIMITS.md` | |
| How much does it cost? | About 0.002 USD per case; rules, tracing and decisions use no LLM. | LLM cost page | |

## Numbers we can show (local Test Runner, 2027-01-01)

- 12 single cases and 8 problem sets closed with the expected kind of outcome; the two full problems at 9 s per city minute, twice (R-29/R-30 and, after three reviews' fixes, R-44/R-43): 21 messages, 13 cases, all closed before the run ended, same outcomes both times.
- After the last review, on the code we submit: both full problems together at judging speed (R-101, R-102): 13 of 13 cases closed, 107 events handled, one bank
  refusal, corrected by the service itself.
- Median time from a theft message to the first freeze request: 1.7 city minutes over 43 cases (admin Overview; runs at 1 to 9 s per city minute).
- LLM cost 0.001-0.003 USD per case; 3 calls for a simple theft.
- A search of every stored text value and the log for phone numbers: 0 (`tools/check_private_logs.py`).
- A restart in the middle of two live runs (11:07): 4 events fetched from the inbox, 4 re-sent copies ignored, both runs went on.
- Rehearsal at judging speed (R-42, test-7 at 9 s per city minute, `tools/drill.py`): one event sent twice and ignored, a
  restart in the middle (resumed in 0.5 s), all 5 cases closed with the same outcomes as the undisturbed run.
- Bank outage drill (R-41, test-8): Doel Wallet unreachable for 30 s; the freeze of 35,000 Tk was delivered on the third
  attempt under the same key; all 8 cases closed with the same outcomes as the undisturbed run.
- A notice added in the BCB portal ("Sunday 10 AM to 4 PM") was used in the very next answer, in the caller's Banglish (R-42).

## What we say before a judge finds it

Not verified until it is done on the deployed service: the restart on the real host, the Evaluator connection, the identity-check
path in a live run. One instance. Hand-set thresholds. One rate limiter for two runs.
