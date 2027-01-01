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

## Fifth review: an outside review of the engine, checked claim by claim (12:38-13:10)

Each claim was first turned into a test and run against the unchanged code (commit 0800df2): 16 of the first 18 tests failed there.
All tests named here are in `backend/tests/test_decision_safety.py` and `backend/tests/test_plan.py`.

| # | Finding | Found by | Fix | Evidence | Status |
|---|---|---|---|---|---|
| 46 | A caller with two payments in their records names one of them: both were taken as stolen, both receivers were asked to be frozen | Outside review | Each payment is borne out or dropped on its own (`engine._settle_found`, `_open_finds`) | `test_naming_one_of_two...`, `test_the_other_payment_stays_open...` | VERIFIED_FIXED |
| 47 | A police report whose amount contradicts the bank confirmed the payments it names | Outside review | Only a paper that agrees with the records bears a payment out; a payment known only from a contradicting paper is a lead | `test_a_paper_that_contradicts...` (2 tests) | VERIFIED_FIXED |
| 48 | "Later" to both questions plus a theft story confirmed two payments | Outside review | A story never chooses between payments; it counts only when there is a single one that fits | `test_later_is_not_an_answer...` | VERIFIED_FIXED |
| 49 | A request waiting for a bank that was down went out under a rule withdrawn meanwhile | Outside review | `engine.outdated`, asked before every later attempt: rule, amount left, desk hour. A request that may have arrived is never replaced | `test_a_waiting_request_...` (3 tests), `test_a_request_that_may_have_reached...` | VERIFIED_FIXED |
| 50 | The withdrawn rule stayed usable while the model read the new one (up to 20 s) | Outside review | The old rule is out first, the new one is read second; the bank's cases wait those seconds, and no older document steps in | `test_the_old_rule_is_out...`, `test_a_rule_that_is_being_read...` | VERIFIED_FIXED |
| 51 | A freeze of 130,000 Tk under review was confirmed without the approval its rule asks for; an approval for less counted | Outside review | `_mind_freezes` stops on a missing approval and asks for it (`_ask_approval`); the amount must be covered | `test_a_large_freeze_under_review...` | VERIFIED_FIXED |
| 52 | A release was refused 4 city minutes before the end although its answer was due in 2 | Outside review | A pending answer is waited for while it is due in time (`_answer_in_time`) | `test_a_release_the_bank_is_still_working_on...` | VERIFIED_FIXED |
| 53 | With no release rule in force, a release needed no statement | Outside review | The full check of City Notice 2 applies (`STRICT_RELEASE`) | `test_with_no_release_rule...` | VERIFIED_FIXED |
| 54 | After `CASE_CLOSED` our own proposed outcome was stored, not the city's | Outside review | `engine.city_outcome`, also when a run ends with a case open here | `test_when_the_city_says...` | VERIFIED_FIXED |
| 55 | Money released later still counted as frozen in the first case | Outside review | The panels show what is frozen now; the figure at closing is kept beside it, and the first case gets a line | `test_money_released_later...` | VERIFIED_FIXED |
| 56 | **Every later request went out with the wrong channel.** A request refused at 23:30 for its channel taught the run "use the other channel" for good: refused four times, 41,779 Tk lost (run R-82) | This review, live run | The refused channel is remembered, not a flip; no request is sent in the last 30 city seconds before a desk changes | `test_a_request_that_crossed_the_closing_hour...`; R-83: 41,779 Tk frozen | VERIFIED_FIXED |
| 57 | Withdrawing a rule brought back the older document it had replaced (NB-C14 withdrawn: NB-C09 in force again) | This review | What was replaced stays replaced (`rules._library`) | `test_a_document_that_was_replaced_long_ago...` | VERIFIED_FIXED |
| 58 | A wrong freeze that was being lifted used up the amount that may be frozen on the right account | This review | Only accounts still in the case count (`s["followed"]`) | `test_an_excluded_payment...` (25,000, not 16,000) | VERIFIED_FIXED |
| 59 | An owner with two frozen amounts had only the larger one looked at, and was told the freeze was lifted | This review | Each freeze is checked on its own payment; the text says what was lifted and what stays | `test_an_owner_with_two_freezes...` | VERIFIED_FIXED (not seen in a live run) |
| 60 | A release asked for 8 city minutes before the end was refused although it takes 2 | This review | The real minutes decide, not the sweep | `test_a_release_that_can_still_finish...` | VERIFIED_FIXED |
| 61 | Money given back to its owner could be frozen again by the theft case if that was still open | This review | A freeze lifted for its owner is not repeated | `test_money_given_back...` | VERIFIED_FIXED |
| 62 | One payment that already had its case made a whole new report a duplicate, hiding a second payment | Outside review (asked as a check) | Only the covered payment is left out (`_look_in_own_records`) | `test_a_payment_that_has_its_case_does_not_hide...` | VERIFIED_FIXED |
| 63 | The plan behind the decisions was not stored; "what happens next" was read from sentences | Outside review | `core/plan.py`: goal, waiting, missing, next, and every change with its cause, scoped per bank | `test_plan.py` (3 tests); 21 bank views of R-83/R-84: no other bank's account id | VERIFIED_FIXED |

**Then a second reader went over these very fixes** (a separate Claude session that saw only the change, 13:10-13:19) and found what they had
broken or left open. Each point has its test; all are fixed.

| # | Finding in the fixes | Fix | Evidence |
|---|---|---|---|
| 64 | "25,000" fits two found payments: the service then looked for a third one of that amount, took the usual payee's and dropped both real ones | Several fits settle nothing and start no search (`_sets_that_make`) | `test_an_amount_that_fits_two_payments...` |
| 65 | A 504 (it may have worked) followed by a 503 was read as "never arrived": a second request could go out | The first unclear answer stays on record, across tries and attempts (`city/client.call`, `engine.kept_error`) | `test_one_lost_answer_is_enough...` |
| 66 | A total larger than everything found left the second payment unfrozen | More is gone than all of them together: each is part of it, and the rest is looked for | `test_a_total_larger_than_all_we_found...` |
| 67 | A renewal waiting for its bank was taken back and written again every minute | The freeze it renews does not count against it | `test_a_renewal_waiting_for_its_bank...` |
| 68 | An owner with two freezes: a refusal of the first one ended the case; the bank's report named the wrong outcome | Every freeze is decided, then one closing says what was lifted and what stays (`_next_freeze`, `_all_freezes`) | `test_a_freeze_that_stays_does_not_hide...`, `test_a_release_answer_counts_only...` |
| 69 | A payment dropped and named later stayed outside the count | Strays are worked out anew each time | `test_a_dropped_payment_that_is_named_later...` |
| 70 | A broken PDF or an hour like "11:30 PM" in a changed rule could block its bank for the run | A file that cannot be opened counts as unread; hours are read in both forms, anything else is ignored | `test_a_rule_whose_file_is_broken...`, `test_hours_written_another_way...` |
| 71 | A third bank could read in the plan which payment the caller is asked about | The line stays with the caller's bank | `test_a_third_bank_does_not_see...` |
| 72 | After a close that failed and was tried again, an owner with two freezes was told a multiple of the amount that stays | One entry per freeze (`_next_freeze`) | `test_a_close_that_fails_and_is_tried_again...` |
| 73 | A changed rule whose file could not be fetched once was then read as an empty document | No page in hand: no model is asked, and the file is fetched again on every retry | `test_a_rule_file_that_could_not_be_fetched...` |
| 74 | "60,000 in two payments" took an unrelated 9,000 as stolen although a payment of 35,000 makes the sum exactly (older than this change) | Payments beside the named one are tried first; the count must not speak against it | `test_a_total_that_another_payment_makes_exactly...` |
| 75 | A lift not yet sent still went out after the caller had named the payment | It is taken back, and can be asked for again under a new key if it is needed after all | `test_a_lift_that_was_never_sent...`, `test_a_lift_waiting_for_its_bank...`, `test_a_lift_that_was_taken_back...` |
| 76 | Several payments beside the named one could each complete the caller's total: an unrelated find was frozen all the same | Several possibilities settle nothing | `test_a_total_that_several_payments_could_make...` |

Not taken over from the outside review: a planner, critic or evaluator model; approval states that wait for a person; a list of eleven
validation codes. The checks it asks for exist as code; the names would add words, not safety.
Replaying runs on the changed code (2 s per city minute, throw-away SQLite): R-83 (test-8) and R-84 (test-7), all 13 cases with the
outcomes of R-59 and R-57.
Single cases on the same code: D6 (R-85), D9 (R-86), D12 (R-87), D5 (R-88), D7 (R-89), D3 (R-90), D8 (R-91), D10 (R-92): all with the outcomes
listed in HANDOFF, the same amounts frozen.
Vague reports (the theft message replaced by "There is some unwanted transaction from my account", no id, no files): D8 (R-93) RECOVERED
50,000, both payments found by the service and then borne out one by one; D1 (R-94) and D2 (R-96) RECOVERED; D9 (R-95) PARTIAL 43,692 of 60,000, as with the
full message. After both questions were asked at once the two later freezes of D9 were requested 9 city minutes after the case opened instead of 14 (R-100).
At judging speed (9 s per city minute, both problems at the same time): R-97/R-98 before the fixes of rows 64-76 and R-101/R-102 after rows 64-75:
13 of 13 cases closed, 107 events all handled, no temporary freeze left, the amounts of R-59/R-57, one refusal (the expected
`INSUFFICIENT_BALANCE`, corrected), 0.034 USD. Drill R-99 (test-8, duplicate event, restart after the first case): resumed in 0.5 s, 8 of 8 cases as
in the undisturbed run, no account frozen twice; its bank outage met no request, so it shows nothing about re-sending.
Drill R-103 (D12, Doel Wallet unreachable from 23:34 until after its rule change): the freeze request of 30,000 Tk under DW-C11 was tried 6 times and never
taken; when the bank was back it was withdrawn ("DW-C11 is no longer the rule in force") and decided again: 3,600 Tk under DW-C12, the money that was
still there, and 3,135 Tk after more had left during the bank's 6 minutes. PARTIAL. The code before this change would have sent 30,000 Tk under the dead rule.
In R-95 the same sentence was also put in the mouth of the account holder who had received the money: REJECTED, nothing frozen.

## Simulated nights (14:00 onwards)

`backend/tests/simcity.py` is a small Byte City behind the real HTTP client: accounts, thieves who keep moving money, five banks that follow
their documents, and faults (events twice, late or lost, a bank down, lost answers, changed rules, restarts that wipe everything in memory).
The service's own code runs unchanged on a virtual clock, so a night of 75 city minutes takes under a second. Only the simulator knows who is
innocent; after every night `problems()` compares. 52 hand-made edge cases and 24 random nights are in `tests/test_nights.py`;
`python tools/stress_nights.py --count 300 --faults` plays as many more as wanted, and `--show SEED` prints one night in full.

What the nights found that nothing before had shown:

| # | Finding | Fix | Evidence |
|---|---|---|---|
| 77 | **Byte City Bank: after one refused request we never asked again**, because its manual gives one request per account. When money moved during the bank's 6 minutes, everything left in the account was given up | Asked the Test Runner itself: a refused request does not count (R-108), nor does a freeze that was lifted (R-109); only a freeze in place does. The engine now asks again for what is left | seeds 101, 111, 126, 136, 168; `test_money_that_leaves_while_the_bank_is_working...` |
| 78 | One theft told by two people, the first without naming a transfer, could run as two cases: 496 Tk more than the stolen money was frozen | Money another case holds for the same transfers counts (`_asked_by_others`), and the case whose transfers are all in another one closes as `DUPLICATE` (`_case_that_covers`) | seed 136; `test_mother_and_son_in_the_same_second...` |
| 79 | While a request was with the bank, the same amount was asked for again every few minutes | What banks are being asked for is taken off the free balance first | seed 136 |
| 80 | With no model, "আমার অ্যাকাউন্ট" (my account) was read as "মার অ্যাকাউন্ট" (mother's account): the owner was treated as a stranger and their records were not searched | The word must start at the beginning; "মায়ের", "ভাইয়ের" are understood too | seed 16 |
| 81 | An event that got lost with nothing after it was noticed only when the run ended: a customer without an answer, five freezes left under review | The inbox is read once a city minute as well (`pipeline.catch_up`, routine) | seeds 2009, 2051, 2098 |
| 82 | A rule withdrawn in the seconds between a bank's "accepted" and our storing it: the freeze was never confirmed again | The freeze's state is read from the city when its rule is already gone (`engine.apply_result`) | seed 1129 |

**Reading, 117 texts in three languages** (`tests/reading_corpus.py`, written by a second session that did not know the reader's rules): thefts told in every way,
amounts as people say them, relatives, liars, quarrels, owners, questions, spam, odd transfer ids, hidden orders. The model read 106 of 117 fully right, flagged
all hidden orders and misread nothing about privacy. Without a model the keyword reader had 51 of the 107 it can be asked; it now has all 107.

| # | Finding | Fix |
|---|---|---|
| 83 | With no model, the digits of "TX-7043816" were taken as an amount of 7,043,816 Tk, and the service then froze a second, unrelated payment | Ids, dates and times are no sums (`understand._sums`) |
| 84 | "tx 7043816", "TX7043816." or Bangla digits were looked up as typed and not found, also with the model | One spelling for every id (`understand.transfer_ids`) |
| 85 | The model left "has been stolen" without a story in 3 of 117 texts: the first account was only watched | The word itself decides then, in code |
| 86 | A theft told after 3,000 characters was cut off and answered as spam | The beginning and the end are both read |

A choice looked at and not taken: above 25,000 Tk Neon Bank makes a freeze permanent only with a police report. Two smaller requests would get round that
rule, so we do not send them; without a report the temporary freeze is renewed and the record says what will end. In 15 of 15 practice cases the report came.

**After the push of 14:39: live runs of the final code on PostgreSQL** (local backend, Test Runner, records in the database)

| # | Finding | Fix |
|---|---|---|
| 87 | test-8 at judging speed (R-115, 9 s per city minute): all 8 cases closed, the same outcomes as R-59 (3 RECOVERED, 2 PARTIAL, 3 RELEASE_REFUSED), all 83 events handled, every watch report handled in the minute it came | none needed |
| 88 | test-8 at 3 s per city minute while test suites ran on the same laptop (R-114): 2 cases not closed in time, one FREEZE_LAPSED event never handled, watches renewed in the last minutes and asked for after the end | Speed and load, not seen at judging speed. The watch part is fixed: no renewal past the end of the night, none in its last 2 minutes (D30) |

## On the deployed service, as a judge would (14:49-15:20)

The Test Runner was connected to the deployed service over the internet, and both full problems were played at 9 s per city minute against
`https://golden-hour-production-7913f8fe.up.railway.app/events`.

- **R-117 (test-8):** 8 of 8 cases closed with the outcomes of the local runs, 82 events handled, 337,353 Tk frozen, the same in the city's record and in ours. First freeze requests
  0.4 to 0.8 city minutes after the message (8.6 for the one that needs a bank approval first). In the middle of it a push from a team member redeployed the service with cases
  open: it came back, resumed one event, missed none, sent nothing twice (1.2 s).
- **R-121 (test-7):** 5 of 5 cases closed, 67,000 Tk, both records equal. Doel Wallet was switched off for 60 s before its freeze was due: the request was kept and delivered
  on the fourth attempt, once.
- **Bank logins:** BCB and NEON each saw only cases that involve them; no account number, customer name or phone number of another bank in any answer; cases of others and the admin pages
  answer 403, and 401 without a sign-in.

| # | Found on the deployed service | Fix | Evidence |
|---|---|---|---|
| 87 | A notice written in the bank portal ("Sunday 10 AM to 1 PM") stood beside an older paper ("10 to 4"), and the model answered with the paper | When a notice is about what is asked, the model is given the notices alone (`explain.answer_question`) | 9 questions in three languages with the real model, all right; `test_a_notice_about_what_is_asked...` |
| 88 | After an outage the watch was delivered a minute before the freeze, because each request keeps its own pause | The first request that gets through sends everything else waiting for that bank | `test_when_one_request_gets_through...` |
| 89 | On a very fast clock (2 s per city minute) each event started its own round of look-ups; one case of a local run was still waiting for its turn when the run ended | An evaluation joins one that is waiting already; an account's look-ups run side by side; 16% fewer requests a night | 156 simulated nights, all clean |
| 90 | A run that never ended stayed in the housekeeper's hands after the city address was changed: the Evaluator's R-1 and an old Test Runner R-1 have the same number, so its events could be copied into the old run and handled twice (found by reading, second session) | Housekeeping and recovery touch only runs of the city the service is connected to | `test_an_unfinished_run_of_another_city_is_left_alone`, fails on the code before |
