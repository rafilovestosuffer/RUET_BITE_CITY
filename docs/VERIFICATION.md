# Verification record

Findings of the independent review of 2027-01-01 10:40, each checked against the code as it then was.
Status words: VERIFIED_FIXED (reproduced, fixed, test or run evidence), PARTIAL, UNVERIFIED, NOT_DONE.
Tests are in `backend/tests/test_core.py` (14 pass). Runs are on the local Test Runner.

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
| 13 | Timed-out request stayed in RETRY | Backend | Yes | `engine.retry_unsent` re-sends the stored body with the original key from the housekeeper | `test_a_timed_out_request_is_really_sent_again...` | VERIFIED_FIXED |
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

Not verified anywhere yet: the deployed service, the Evaluator, a restart on the real host, the identity-check path in a live run.
