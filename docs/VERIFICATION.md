# Verification record

Findings of the independent review of 2027-01-01 10:40, each checked against the code as it then was.
Status words: VERIFIED_FIXED (reproduced, fixed, test or run evidence), PARTIAL, UNVERIFIED, NOT_DONE.
Tests are in `backend/tests/` (46 pass at 11:43: `test_core.py`, `test_ported.py`, `test_resilience.py`). Runs are on the local Test Runner.

| # | Finding | Rubric | Confirmed? | Fix | Evidence | Status |
|---|---|---|---|---|---|---|
| 1 | First account frozen with no theft story, no sign, caller answered NONE | Fraud | Yes | A transfer alone is not proof: such an account is watched and the caller asked (`engine._decide_and_freeze`) | code path removed; test-7/8 re-run unchanged outcomes | VERIFIED_FIXED (no dedicated test) |
| 2 | Agent-normal behaviour and correlated signs counted as separate proofs; SIM change counted | Fraud | Yes | Pass-through and its small remainder are one sign; strangers and commission are not signs for an agent; SIM change is a note unless two real signs exist (`trace.assess`) | `test_signs_that_are_the_same_event...` | VERIFIED_FIXED |
| 3 | Police report with right transfer id and wrong amount accepted | Fraud | Yes | `engine.judge_file`: VERIFIED only when the transfer is named and the amount is that transfer's or the whole theft's; else CONTRADICTORY / UNRELATED / PARTIAL / UNREADABLE / PENDING | `test_a_police_report_must_match...`; R-34 K-2 "verified" | VERIFIED_FIXED |
| 4 | Release sent without the mandatory source statement (`or True`) | Fraud | Yes | Statement required when the bank's card says so; LATER waits; none given means no release | code; D5/D10-type cases re-run correct | VERIFIED_FIXED (no dedicated test) |
| 5 | Accepted release reported as RELEASE_REFUSED in the closing sweep | Fraud | Yes | A bank's answer to a sent release is applied first, whatever the hour; "no time to send" is said as such | code | VERIFIED_FIXED (no dedicated test) |
| 6 | LATER treated like NONE, case rejected early | Fraud | Yes | LATER keeps the case waiting until the closing sweep | code | VERIFIED_FIXED (no dedicated test) |
| 7 | Weak name-and-amount joins of callers | Fraud | Partly | Joins need the same amount and a shared name; a message naming a different transfer is never joined | D6 still joins the son's message | PARTIAL: common names with equal amounts can still join |
| 8 | Sibling-transfer match not unique | Fraud | Yes | Several equally small sets: nothing is added, the caller is asked | code; D8, D9 still exact | VERIFIED_FIXED (no dedicated test) |
| 9 | Non-owner told the decision after a failed identity check | Privacy | Yes | Ownership comes only from the login or a passed check; several callers get the least privileged text | `test_a_caller_who_failed_the_identity_check...` | VERIFIED_FIXED |
| 10 | Identity check too weak (one matching amount) | Privacy | Yes | Two different recent amounts or a transfer id are needed | code | VERIFIED_FIXED (no dedicated test; path never seen in a live run) |
| 11 | Foreign account ids in portal JSON (evidence, results, headline) | Privacy | Yes | Every step field masked; other banks' steps get a fixed status word; closing text hidden from other banks; links only to the bank's own cases | `test_a_bank_sees_other_banks_accounts_only_masked...` | VERIFIED_FIXED |
| 12 | Phone formats that slipped through; raw one-time codes stored | Privacy | Yes | Wider pattern (country code, brackets, mixed separators, Bangla digits); a code is stored only as a one-way token and compared as such | `test_phone_numbers_are_removed...`; `tools/check_private_logs.py`: 0 hits | VERIFIED_FIXED |
| 13 | Timed-out request stayed in RETRY | Backend | Yes | `core/outbox.deliver` re-sends the stored body under the original key from its own task (the first fix, `engine.retry_unsent`, was replaced and deleted: see row 23) | `test_a_down_bank_gets_the_stored_request_again...` in `tests/test_resilience.py` | VERIFIED_FIXED |
| 14 | Action marked DONE before its effects were saved | Backend | Yes | Result stored first, effects applied, DONE last; effects are idempotent on replay | `test_a_result_applied_twice...` | VERIFIED_FIXED |
| 15 | Result for an unknown action marked done | Backend | Yes | The event fails visibly and is retried up to 5 times by the housekeeper | code | VERIFIED_FIXED (no dedicated test) |
| 16 | Run identity across cities and restarts | Backend | Already mostly correct | Tag = city address + key; generation per reused run id | earlier runs R-1 reused across tags | PARTIAL: switching city mid-run is not guarded |
| 17 | Closing could hang on a slow model call | Backend | Yes | Under 3 city minutes left the closing text is a fixed template in the caller's language; model timeout 15 s; a close refused with RUN_FINISHED is recorded as UNFINISHED | code | VERIFIED_FIXED (no dedicated test) |
| 18 | One global rate limiter for two runs | Backend | Yes | One lane per run in `city/client._wait_turn` (8 requests a second for each run; the city allows 10 per run) | `test_two_runs_at_once_each_get_their_own_request_rate` | VERIFIED_FIXED (11:38; not yet seen with two live runs) |
| 19 | Money map merged two masked accounts into one box | Product | Yes | The server gives every account an opaque id; the map is keyed by it | same test as 11 (3 ids, 2 labels) | VERIFIED_FIXED |
| 20 | NaN in the live clock; page overflow | Product | Yes | Replaced by the teammate's new front end; missing values guarded | browser check at 1440 px, no console errors | PARTIAL: other widths not checked |
| 21 | Officer corrections flip a decision outright | Fraud | Yes | A correction can stop a freeze; it can start one only where the account shows a warning sign, otherwise the account is watched | code; earlier D3 replay showed a correction applied | PARTIAL: pattern is still coarse |
| 22 | Cost: case cost excludes non-case messages | Cost | Yes | Message reading is attributed to the case it opened; questions stay separate | admin cost page | PARTIAL |

Also verified today: D1-D12 and test-1..test-8 on the Test Runner; test-7 and test-8 at 9 s per city minute (R-29, R-30) and
again after these fixes at 3 s (R-35, R-34): 21 messages, 13 cases, all closed.
At 9 s per city minute again on commit ed9d95f (R-44 test-7, R-43 test-8, 11:30-11:43): 21 messages, 13 cases, all closed, the
same outcomes as R-29 and R-30, 0 failed model calls. Privacy scan then: 28,290 stored text values and the log, 0 phone numbers.

Not verified anywhere yet: the deployed service, the Evaluator, a restart on the real host, the identity-check path in a live run.

## Second and third reviews (11:00-11:45)

Status words as above. "Reported" means the session that made the fix reported it and the whole test suite passes with it;
it was not reproduced a second time by the session that keeps this record.

| # | Finding | Rubric | Fix | Evidence | Status |
|---|---|---|---|---|---|
| 23 | A freeze or confirm request that failed while a bank was down was never sent again (`_covered` counted it as pending); the first retry code ran inside the housekeeper's loop and gave up after 8 tries | Backend | `core/outbox.deliver`: its own task, the stored body under the stored key, pauses of 1, 2, 3 city minutes, no give-up before the last sweep | `test_a_down_bank_gets_the_stored_request_again...`; drill R-41: REQUEST_FREEZE 35,000 on DW-0090 delivered on attempt 3 | VERIFIED_FIXED |
| 24 | A gateway's 502 was treated as final; a failed attempt wrote a step every time | Backend | `engine.issue` decides by status (0, 429, 5xx are worth another attempt); step and failure row on the first failure only | build session, commits b62dcb1, c91c7a4 | Reported |
| 25 | A result whose event was never applied left the action SENT until the last sweep | Backend | `core/outbox.reconcile` reads the action from the city: 2 city minutes late (1 inside the last 9), once a city minute | `test_a_result_that_never_arrived...`; seen live in R-40 (ASK_CALLER A-4) | VERIFIED_FIXED |
| 26 | Only four kinds of failed events were retried; a failed MESSAGE or BANK_JOINED was dropped | Backend | Every kind, five tries with pauses of 1, 2, 5, 15, 30 s, also while banks are joining | `test_a_failed_event_of_any_kind...` | VERIFIED_FIXED |
| 27 | Two messages about one theft in the same second could open two cases | Backend | One lock per run around "same matter or a new case" | `test_two_people_writing_about_the_same_theft...` | VERIFIED_FIXED (the lock still covers attachment reading and the first step: narrowing it is open, build session) |
| 28 | An older event moved the city clock back (2 minutes left became 31) | Backend | `records.note_city_time` only moves forward; the city's own clock is read once a city minute and after a start (`pipeline._sync_clock`) | `test_an_old_event_never_moves_the_city_clock_back` | VERIFIED_FIXED (the clock read from the city has not been watched in a live run yet) |
| 29 | Outage drill matched a freeze id without its run; drill possible against the Evaluator | Backend | Freeze looked up inside the run; drills refused on any city that is not a local Test Runner unless an admin allows them for that connection | `test_drills_run_on_a_local_test_runner...` | VERIFIED_FIXED (run scoping by code reading only) |
| 30 | A queued freeze request was still delivered after the case was closed or found to be no theft | Fraud | `outbox` withdraws requests of closed cases, except lifting our own freeze and confirming one under review | `test_a_request_of_a_case_that_is_already_closed...` | VERIFIED_FIXED |
| 31 | A model call started in good time could run into the closing sweep | Backend | The call's time budget is cut to the real seconds left before the 1.5-minute mark; under 2 s the model is skipped (`llm/gateway._room`) | code | VERIFIED_FIXED (no dedicated test) |
| 32 | Median time to the first freeze request took the upper middle of an even sample | Product | `statistics.median` | code | VERIFIED_FIXED |
| 33 | A run that ended while a step was still working on a case showed the case as open for ever (R-32 K-5) | Backend | The run-end handler takes the case lock | code | VERIFIED_FIXED (no dedicated test) |
| 34 | The engine never reversed its own freeze | Fraud | `engine.advance_theft` and `_undo_freezes`: when every story the caller told is a goods quarrel or a mistake (twice, if an account is suspect), our freeze is lifted under key `undo:<freeze>`, both reasonings stay on record, the case closes REJECTED; if the bank keeps the freeze the closing text says it is still in place | build session, commits 4e5becf, ed9d95f | Reported |
| 35 | Decisions did not say how sure | Fraud | First reason of every decision step: "How sure: high / medium / low (rule)" | seen in the record of R-38 (D6) | VERIFIED_FIXED |
| 36 | Transfers named only in a file or an answer were treated like reported transfers | Fraud | Reported transfers and leads are separate (`engine._weigh_leads`): a lead joins only if it left the caller's own account within the hour of the reported transfer | build session, commit ceddf05 | Reported |
| 37 | A file's amount was compared loosely | Fraud | `engine.judge_file`: the amount must equal that of exactly the transfers the file names; a report counts for an account only if it covers a transfer whose money reached it | build session | Reported |
| 38 | A changed rule that no model could read kept the old permission | Fraud | `rules.unread_card` allows nothing; the withdrawn document is out at once; the new one is read again at 10, 30 and 60 s | build session, commit ed9d95f | Reported |
| 39 | Overlapping money figures in closing texts and the case page | Product | One non-overlapping breakdown (`explain.money_breakdown`): frozen, temporary, starting, under review, cash, honest, watched, unknown | build session | Reported |
| 40 | Interrupted intake could leave a message without its case | Backend | `pipeline._open_city_case` adopts the case the city names; a failed add in release intake raises, so the event retry takes it | build session | Reported |
| 41 | Portal documents ignored a rule change of the run | Product | `/api/portal/documents?run=` shows documents as they stand in that run | build session | Reported |
| 42 | Phone numbers in a file's text could reach the model; one-time codes | Privacy | Masking before a file's text goes to the model; codes tokenised on every path | build session; `tools/check_private_logs.py`: 0 in 30,771 values at 11:35 | Reported |

Drills run on the local Test Runner: R-41 (test-8 at 3 s: duplicate event, Doel Wallet off for 30 s) and R-42 (test-7 at 9 s:
duplicate event, restart in the middle): same outcomes as the undisturbed runs R-30 and R-29.


## Fourth review: watching (12:00-12:10)

| # | Finding | Rubric | Fix | Evidence | Status |
|---|---|---|---|---|---|
| 43 | No watch on an account while its freeze request was still with the bank (R-43: 355 Tk left unseen for 3 city minutes) | Fraud | `engine._held` counts only what a bank holds; the account is watched until then (`engine._keep_watch`) | `test_an_account_is_watched_while_its_freeze_request_is_still_with_the_bank`; R-54 | VERIFIED_FIXED |
| 44 | Renewed watches started 1.5 to 4 city minutes after the old one ended | Backend | The bank's `ends_at` is stored; the next watch starts 5 city minutes before it | `test_a_watch_is_renewed_before_it_ends...`; R-54: overlap of 2.9 minutes, no gap | VERIFIED_FIXED (R-54 at 3 s; R-59 at 9 s with R-57 beside it: renewal active 2 minutes before the old watch ended) |
| 45 | Two overlapping watches would write the same transfer twice in a case's record | Product | One line per case, account and transfer (`pipeline.handle`) | `test_one_transfer_told_by_two_watches...`; R-54: 18 events, no double line | VERIFIED_FIXED |
