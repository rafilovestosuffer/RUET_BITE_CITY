# Decision log (append-only; times Asia/Dhaka, 2027-01-01)

Form: in the context of X, facing Y, we decided for Z and against W, to achieve Q, accepting R.

- D01 09:10 (locked) In the context of handling customer messages, facing injected instructions and a clock where one
  city minute is 9 seconds, we decided for "the LLM reads, code decides" and against a tool-calling agent loop, to get
  safe, repeatable, cheap decisions, accepting that a misread message can delay a case (we ask again).
- D02 09:10 (locked) In the context of stolen money mixing with other money, we decided for the lowest-intermediate-
  balance rule (freeze an amount, never an account) and against whole-account freezes, pro-rata and "everything
  downstream is stolen", to keep innocent money free, accepting lower certainty at banks that hide balances.
- D03 09:20 (locked) In the context of 97 bank documents, facing rule changes during a run, we decided for LLM-built
  rule cards chosen by code under City Notice 1 and against asking an LLM for the rule on every case, to pay for
  reading once and make the choice explainable, accepting that a wrong card costs one rejected request (the API's
  reason then corrects it for the run).
- D04 09:20 (locked) In the context of storage for a one-day build, we decided for SQLite (WAL, synchronous FULL) in
  one process and against Postgres and a queue server, to remove network dependencies, accepting a single instance.
- D05 09:25 (locked) In the context of retries and restarts, we decided for one idempotent `advance(case)` with a
  key per action and against step-by-step workflow scripts, to make every event and every restart safe to repeat,
  accepting some repeated look-ups.
- D06 09:25 (locked) In the context of "private logs", we decided to drop phone fields and mask phone numbers at the
  edge (event API, city client, log filter) and against redacting at display time, to make leaks structurally
  impossible, accepting that we cannot compare phone numbers across accounts.
- D07 09:30 (provisional) Raw sqlite3 with a thin `store/db.py` instead of SQLAlchemy (plan said SQLAlchemy): less
  code to explain in 6 hours; Postgres move would need a port of that one module.
- D08 09:40 (locked, Rafi's decision: "we use PostgreSQL") Storage moved to PostgreSQL (psycopg pool) in `store/db.py`; SQLite stays
  only as the no-URL fallback for unit tests. Supersedes D04 and D07. SQL is written in the subset both accept.
- D09 09:50 (locked) After an outside review of the plan: the first receiving account is frozen on a real transfer + a theft story +
  no honest-receiver signs; every later account needs two warning signs ("came straight from a suspect account" counts as one).
  Closing sweep moved to 9 / 4 / 1.5 city minutes before the end. Evidence: D6 (R-13) and D8 (R-19) records.
- D10 09:55 (locked) Sibling transfers: when the owner says more was taken than the named transfer (a larger total, or "twice"),
  other transfers out within 30 minutes to never-paid receivers are added only if they make the caller's total or count exact.
  Evidence: D8 (2 x 25,000) and D9 (20,000 + 22,000 + 18,000 = 60,000) in the Test Runner.
- D11 10:02 (locked) Release requests from a login that does not own the account go through the full check of City Notice 2:
  one-time code + recent activity; a SIM change within 72 hours makes the code worthless.
- D12 10:50 (locked) After the independent review (docs/VERIFICATION.md): caller files are evidence only when transfer id and amount
  agree with the records; a real transfer without a theft story or a warning sign is watched, not frozen; release needs the
  statement the bank's document asks for; non-owners get a fixed safe text; actions are retried by the housekeeper with their
  stored key and marked done only after their effects are saved; near the run's end closing texts come from templates.
- D13 10:52 (locked) The teammate's front end (commit d50cd19) replaces the first one; the server now gives map nodes opaque ids.
- D14 11:02 (locked) Delivery moved out of the housekeeper's loop into `core/outbox.py`: unsent actions are re-sent under their
  stored key by their own task (1, 2, then every 3 city minutes, no give-up before the last sweep), overdue results are read
  from the city, every kind of failed event is retried five times, one lock per run decides "same theft or new case", and the
  model gets a time budget and a circuit breaker. Why: the first retry code ran inside the loop that also runs the closing
  sweep (a down bank could delay closing) and gave up after 8 tries, leaving the freeze unrequested. Evidence:
  `backend/tests/test_resilience.py` (6 tests), restart at 11:07 in the middle of R-39 and R-40 (rows in `failures`).
  Rejected: a fixed number of tries; retrying inside `advance`. See docs/DECISIONS.md R1-R6.
- D15 11:08 (provisional) An outage drill in the admin panel (one bank unreachable for at most 90 s, on our side only) so the
  bank-down path can be run and shown on demand; no local problem had ever produced a 503 or 504.
- D16 11:45 (locked) Compared the second team repository (github.com/Nabil421-t/RUET_BITE_HACKATHON_1) file by file and took five
  things, each rewritten for our code: (1) a replacement rule that no model can read is read by patterns, English and Bangla
  (`rules.read_by_patterns`): a freeze only where the text names freezing and the trace and no suspension, the evidence and
  limits the text states, unstated limits as strict as in the replaced document, never a carried-over permission; a text the
  patterns cannot read still allows nothing, and the model reads it again for up to 8 minutes; (2) a caller's file with a text
  layer is read by patterns when no model answers (`understand.file_by_patterns`) and is still checked against the records;
  (3) an officer correction is used only where the account shows at least 60% of the signs of the corrected one
  (`engine._similar_correction`); (4) their four money-trace situations as tests of our tracer; (5) waiting requests are sent
  again freeze first, watch last. Rejected: an async database driver, one transaction per look and splitting `engine.py`
  (rewrites hours before the freeze; action keys and restart recovery already cover the crash cases, R-39 to R-42); their
  tracing rule "a large transfer takes the stolen money first" (ours stays lowest intermediate balance); carrying every unstated
  value over from a withdrawn rule (that would invent permissions, see the third review). Evidence:
  `backend/tests/test_ported.py` (12 tests), run R-45 (D12 with no model at all: DW-C12 read by patterns at 23:48, DOEL accepted
  the freeze made under it; record printed by `tools/run_problem.py`, kept in a throw-away SQLite file, not in Postgres).
- D17 11:50 (locked) Panels reworked for the reader who comes after the run (a judge with the three logins), flow only, same
  visual design. Measured before: sign-in landed on "All runs" (92 cases of 30 runs mixed, `/api/admin/cases` 1.2 s), a four-bank
  case page was 5,674 px with the per-account reasons spread over 28 steps, the bank portal showed 15 identical "other bank" rows
  and labelled "Read the message" as decided by rule, the case list scrolled sideways at 1366 px, and the live-run chip was hidden
  below 1240 px. Decided: (1) one run at a time: the panels open on the live run, else the newest; runs are named by real start
  time and case count; (2) a case reads at three depths: outcome sentence, one decision row per account (how sure, why, rule,
  evidence, link to its step), then the full timeline, where nothing is removed but other banks' steps fold and kinds can be
  chosen; (3) overviews lead with open cases, then "Worth a review"; (4) every doubt is shown with its account; (5) the demo is a
  small link on the sign-in page. Rejected: auto-switching the view when a new run starts (a reader would lose their place; a
  line with one button instead), hiding non-decision steps by default (the rubric asks for every step), a visual redesign.
  Not done: a "Messages" page for questions answered without a case, and "last city event" on the admin overview (both need
  `api/admin.py`, which another session was editing). Evidence: checked in the browser at 1366x768 and 1024x768 as admin, BCB and
  NEON on run R-41 and in demo mode; commits 7238c34, cc90ded, f8e9d7d, b9c7cd0. Plan:
  `C:\Users\Rafi\.claude\plans\we-are-really-suffering-foamy-swing.md`.
- D18 11:52 (locked) "Messages" page added to both panels; this replaces the "not done" line of D17 for that item. Why: 20 of
  the latest 150 steps belonged to messages that never became a case (questions answered, greetings), visible only in the
  admin Activity table, so an officer who wrote a notice could not see the answer that used it. A bank sees only messages
  written through itself (same rule as inside a case). "Last city event" on the admin overview was dropped: the line
  "R-x has started" already tells the operator that events arrive. Evidence: R-41 in the browser (admin 13 messages, BCB 5),
  403 for an officer on `/api/admin/messages`, 47 unit tests pass, commit 1d2b6a4.
- D19 12:08 (locked) An account is watched for as long as a bank does not yet HOLD the stolen money there, and a watch is
  renewed 5 city minutes before it ends, by the bank's own `ends_at`. Why: in R-43 (9 s per city minute) a freeze request of
  4,777 Tk was with Doel for 6 city minutes, 355 Tk left in that time and no watch was on the account, because a pending
  request counted as cover (`engine._covered`); and renewed watches started 1.5 to 4 minutes after the old one had ended
  (NB-4471: ended 23:41:29, next one active 23:45:34), because the end time was our own estimate and was only checked after
  it had passed. The statement says money keeps moving whatever the backend does and sets no limit on actions, so a watch
  costs nothing. `_covered` still decides whether a second freeze request is sent (it is not). Rejected: an LLM planner with
  a plan-validate-replan loop (every event already ends in `engine.advance`, which re-reads the records and decides again
  in code; a second planner would add cost and a way to be wrong), any approval click (statement section 10 and the FAQ:
  no case waits for a click), a new queue or scheduler. Evidence: `backend/tests/test_watching.py` (3 tests, the first fails
  under the old rule), 56 unit tests pass; R-54 (test-8 at 3 s): 16 watches instead of 12, the four accounts with a pending
  freeze watched, renewals active 2.9 minutes before the old watch ended (NB-4471: 23:39:14 against 23:42:08), the city
  accepts two watches on one account, 18 TRANSFER_SEEN with no double line, all 8 cases closed.
- D20 12:20 (locked) Note to D16: the "second repository" is not another team's. It is the parallel attempt of our own team member
  (GitHub Nabil421-t) at the same mission, written today at the event; the two attempts were compared and ours, this repository,
  is the one we submit. Everything taken from it was rewritten for this code base and is tested in `backend/tests/test_ported.py`.
- D21 12:20 (locked) After an audit of the product against the problem statement (an independent read of all nine pages):
  (1) a reported theft whose money reached an honest, established receiver the caller never paid before closes `LOST` under
  City Notice 3 section 3 (an honest seller is not frozen even when the buyer's money was stolen); `REJECTED` stays for a
  receiver the caller had paid before or a report without a theft story; (2) a caller whose transfer was never found gets a
  text about the report, not "the account is not yours"; (3) a similar officer correction is always shown, and where the
  evidence is too clear for it to change the decision the step is flagged for an officer; (4) every decision and closing step
  names its document (the freeze's rule, else CN-02 or CN-03); (5) the caller's own words and files are shown only to the bank
  the caller wrote to; (6) the front-end file route serves only files inside the front-end folder (an encoded `..` path could
  read any file of the service: found and closed at 12:02, commit 75ec9de). Rejected for now: starting new freezes later than
  9 city minutes before the end (the closing sweep is verified as it is). Evidence: tests in `backend/tests/test_ported.py`.
- D22 12:30 (locked) After a second independent review, this time of the run records as a judge reads them (R-51, R-44, R-48;
  no wrong outcome or freeze decision was found): (1) closing texts in Bangla and Banglish are built by code from fixed
  sentences plus one sentence with the figures of the money breakdown; the model writes only English closings. Why: the
  model's Banglish in the records was garbled ("teler ghotonay", "bhalo bhabe frozen") and invented reasons. Rejected: a
  second model pass to check the text (time and cost, and still not exact). (2) What the caller is told to do next follows
  the kind of case: only a theft report gets "file a police report"; the owner of a frozen account gets what proof would
  change the decision; a release is never called a refund. (3) A recent SIM change is a note in the record and never a
  counted sign (City Notice 2 s.4): before, two signs plus a SIM change could outweigh an honest history. (4) Reasons
  say what decided the step: the document that will really be used while a freeze waits, what spoke against an honest
  receiver, what the owner really said in a refused release, and a renewal the bank refuses because the freeze was
  confirmed first is not recorded as a failure. (5) With no model, a question is answered from the bank's own notice or
  the document about the same subject (its prepared summary), the customer's own balance by code, and never invented.
  Evidence: `backend/tests/test_ported.py` (61 unit tests pass in the repository).
- D23 12:38 (locked, Rafi's request) A report that names no transfer and no usable amount ("There is some unwanted transaction from my
  account", "আমার account থেকে কিছু জিনিস চুরি হয়েছে") now starts the investigation itself: the caller's own records are searched at
  once (`engine._look_in_own_records`) for payments of the last 48 hours to accounts they had never paid, leaving out honest,
  established receivers. The find is a lead: two warning signs on the receiver = freeze at once, fewer = watch; the caller's id,
  amount (within 5%) or own statement confirms it, and a different id drops it and lifts a freeze made for it. Why: before, nothing
  was looked up until the caller answered (5 city minutes a question; a cash-out takes 3). Measured on the 24 distinct practice
  messages: the search finds exactly the stolen transfers for every victim writing about their own account and nothing for anyone
  else; 6 of those 11 payments show fewer than two signs at first, which is why a find alone does not freeze. Also: the keyword
  reader understands such messages with no model (it answered "thank you" before), and the model's instructions count an unknown
  payment or an unexplained drop in balance as a theft report. Rejected: opening cases with no message at all (the city opens a case only for a message, `message_ids` has at
  least one); freezing every find at once. Evidence (2 s per city minute, theft texts replaced by the two sentences, id and files
  removed): first freeze request D1 1 minute after the case opened (6 before), D9 1 and 8 (6 and 14 before), D8 and D2 RECOVERED,
  D1 and D2 in Bangla with no model RECOVERED; unchanged problems D6 RECOVERED, D3 REJECTED. `backend/tests/test_vague_reports.py`.
- D24 12:48 (locked) Review of smasim825's redesign of the panels (353354f, 9db0968, 03cec14, 86745a2, pushed straight to main; there is
  no pull request): kept. It changes only the front end, no API or decision code; all 16 main pages of the admin and BCB panels render on
  the local records with no error, no missing value and no sideways page scroll at 1366 px. Corrected on top of it: (1) the amount slab
  says "Live recovery" only while a case is open (it said so on ended runs); (2) its percentage is rounded down (BCB in R-59 read
  "100% frozen" beside 425 Tk not recovered); (3) the run picker again gives the minutes left of a live run and marks a run of another
  city connection, because run ids repeat on another server; (4) demo mode carries a "Demo data" badge: after 86745a2 nothing on the
  screen said that the people and amounts are fictional; (5) five key figures fit one row at 1366 px; (6) `docs/DESIGN.md` describes the
  new look. Rejected: going back to the old look. Evidence: browser check on R-59 and demo mode, 80 unit tests pass.
- D25 13:05 (locked) After an outside review of the engine (GPT, pasted by Rafi), checked claim by claim with a failing test first; all ten defects it
  reported were real. What was decided: (1) a payment WE found is confirmed or dropped on its own: by its id, a paper that agrees with the
  records, the amount or number the caller gives, or the same receiver; "later" is no answer, a contradicting paper proves nothing, a story
  never chooses between two payments; an unconfirmed one is watched, frozen only with two warning signs, and not counted as stolen;
  (2) a request waiting for a bank is checked again right before every later attempt (rule in force, money left, desk hour) and taken back if it
  no longer holds, but only when the bank certainly never took it: one whose answer was lost goes out again under its key, because a
  replacement could freeze the money twice; (3) a withdrawn rule is out before the new one is read, and no older document steps in during those
  seconds; (4) every missing condition blocks a confirmation, the bank's approval included; (5) a pending release is waited for while its
  answer is due in time; (6) the city's outcome wins over ours; (7) the panels show what is frozen now and keep the closing figure beside it.
  Rejected from the review: a planner / critic / evaluator model (cost, seconds, and decisions that cannot be replayed), eleven validation codes,
  stopping at "LATER" when only one payment fits (the single payment is the evidence, the freeze can be undone). Evidence: `docs/VERIFICATION.md`
  rows 46-63, `backend/tests/test_decision_safety.py`, runs R-83 and R-84 (13 cases, outcomes of R-59 and R-57).
- D26 13:05 (locked) The `WRONG_CHANNEL` lesson keeps the channel that was refused instead of "use the other one". Why: in R-82 a request for 41,779 Tk
  reached Old Harbour Bank seconds after 23:30, was refused for its channel, and the flip then sent every later request with the wrong one; 50,000 Tk
  left as cash. Also: no request is sent in the last 30 city seconds before a bank changes desks. Evidence: R-82 against R-83 (41,779 Tk frozen).
- D27 13:05 (locked) Every case keeps its plan (`core/plan.py`): goal, what it waits for, what is missing, what comes next, and each change with its
  cause, written by code after every evaluation and shown on the case page as "The plan". It describes decisions and makes none. Why: judges and
  officers ask why the service did one thing and then another; until now the page guessed it from sentences. A change counts only when the aim
  changes (amount, account, rule, decision), so re-sending a request is no change of plan. A bank sees only its own lines.
- D28 13:30 (locked) The change of D25-D27 was read by a second Claude session that saw only the diff. It found 4 regressions and 12 smaller points in two passes, all
  reproduced and fixed with tests (`docs/VERIFICATION.md` rows 64-75). Decided with it: (1) an amount that fits several found payments settles nothing and starts no
  search; (2) once any try of a request ended without a clear "it did not happen" (504, network, another 5xx), that stays on record and the request is never
  replaced; (3) when the caller reports more than all payments found together, payments beside the named one that make the sum exactly come first, and only
  without one are all finds taken as part of it; (4) an owner with several freezes gets one closing that says what was lifted and what stays.
- D29 14:30 (locked, Rafi's request "all kind of edge case") The service is tested against a simulated city (`backend/tests/simcity.py`, `night_maker.py`,
  `test_nights.py`, `tools/stress_nights.py`, described in `docs/TESTING.md`): whole nights on a virtual clock with the real code behind the real HTTP client, and a check
  by a simulator that knows who is innocent. Why: the Test Runner repeats the same stories, so it no longer finds anything. It found six defects in 1,000 nights
  that five reviews had not (`docs/VERIFICATION.md` rows 77-82). Decided with it: (1) Byte City Bank's "one request per account and case" means one freeze in place:
  after a refusal or a release we ask again (asked the Test Runner, R-108 and R-109); (2) money another case holds for the same transfers is never frozen again, and a case
  whose transfers are all in another one closes as DUPLICATE; (3) the city's inbox is read once a city minute; (4) above 25,000 Tk at Neon Bank without a police
  report we do not split a request to get round the rule. Reading: 117 texts in three languages (`tests/reading_corpus.py`), rows 83-86.
- D30 15:05 (locked) No watch is started that can report nothing in time: a watch that already lasts to the end of the night is not renewed, and none is
  started with less than 2 city minutes left or after the night (`engine._keep_watch`). Why: the fast run R-114 (3 s per city minute, final code, PostgreSQL) showed
  renewals in the last minutes and "WATCH_ACCOUNT could not be started: RUN_FINISHED" lines after the end. Rejected: stopping all renewals in the last 9 minutes (money
  that moves at 6 minutes left can still be reported and the trace extended). Evidence: `backend/tests/test_watching.py` (fails without the rule); `docs/VERIFICATION.md` rows 87-88.
- D31 15:18 (locked, Rafi's request "try all the test ways, also in Postman") The event API answers 400 to an event it cannot store (no run id, or a number that is not
  whole) and 401 to any wrong key, and never a server error; "Bearer" may be in any case. Why: sent by hand with the right key, `{"kind":"MESSAGE"}` gave a server error
  and a run id that was a list opened a run of that name in the records. Rejected: answering 200 to everything (the city would believe an event was kept). A failing
  database still gives an error, so the city sends the event again. Also: money leaving an account with a freeze on it is recorded with the amount that stays frozen
  (seen in R-115: "OUT 33,242 Tk (CASH)" beside 41,779 Tk frozen read as if frozen money had left; the city's own record showed the freeze in place).
  Evidence: `backend/tests/test_event_api.py` (4 tests); the same requests against a running copy of this code, 15:13.
