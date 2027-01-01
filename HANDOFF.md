# HANDOFF (updated 2027-01-01 10:58 Asia/Dhaka)

## Current focus
**14:40: the engine review and the simulated-city tests are pushed (Rafi: "now u can push").** What and why: DECISION_LOG D25-D29, `docs/VERIFICATION.md` rows 46-86,
`docs/TESTING.md`. 434 unit checks and 76 simulated nights pass; test-7 and test-8 on the Test Runner as before (3 s per city minute, final code; 9 s on the code of 13:30).
Not done: this code in a live run on PostgreSQL, on the deployed service, with the Evaluator. Last push before 15:55. After each push: approve the deployment on Railway
if it waits, then `tools/check_deployed.py`.

**Deploys, state at 12:43 (replaces the 12:02 blocker below):** live commit is 86745a2, which contains everything up to 82d9f1f.
Pushes by smasim825 deploy in about 30 s; pushes by rafilovestosuffer get no 'deploying' status and are cancelled (red cross) when a
newer commit deploys. Likely cause: Railway holds them for approval because that GitHub account is not linked to a member of the Railway
project (not confirmed in the dashboard). Fix: a Railway project admin invites Rafi, who links GitHub; until then approve the newest
waiting deployment by hand. After the last push before 16:00, check that the newest commit has a green tick. `CITY_URL` is still localhost.

(old) **BLOCKER (found 12:02): the deployed service runs commit aed2dfe of 10:52.** Deployed at
https://golden-hour-production-7913f8fe.up.railway.app (event API: that address + `/events`). GitHub shows a Railway
deployment record for every push, but the last one that reached "success" is aed2dfe (10:56:59); all 35 later ones,
starting with 1ff26a5 of 10:56:47, are still "in_progress". Nothing pushed since then is live (no fault-tolerance work, no
review fixes, no Messages page). It is not a code problem we can see: on Python 3.12.13 the code compiles, imports, starts
and passes 47 tests; Dockerfile, railway.json and requirements are unchanged since 09:52; the only schema change has its
ALTER. To do in the Railway dashboard (teammate): Deployments tab, read the status and log of the newest entries; Settings
-> Source: branch main, automatic deploys on, "Wait for CI" off; then deploy the latest commit and watch it go Active.
Also there: `CITY_URL` is `http://localhost:12027`, which the container cannot reach, so the deployed service has never
handled a run. Check from outside with `python tools/check_deployed.py https://golden-hour-production-7913f8fe.up.railway.app`
(at 11:50: logins, portals, PostgreSQL and the event API's key check pass; the version checks fail).
Then: run test-3..test-8 clean at 9 s per city minute, polish both panels, final docs.
Plan: `C:\Users\Rafi\.claude\plans\c-users-rafi-downloads-byte-city-golden-transient-marshmallow.md`. Hard stop 16:00.

## Verified (records in the local Postgres, printed by `tools/run_problem.py <RUN> --report`)
- D1-D12 all end with a defensible outcome at 2 s per city minute: D1, D2, D4 RECOVERED; D3 REJECTED (false claim against a
  9-year-old business the caller had paid before); D5 RELEASED (tutor's pay frozen in an earlier shift); D6 RECOVERED 85,000
  across 3 banks, relative's message joined to the case, NEON temporary freeze renewed then confirmed with the police report;
  D7 RECOVERED 130,000 after ESCALATE + the mule's release request REFUSED; D8 RECOVERED 50,000 (second transfer found in the
  victim's records); D9 PARTIAL 43,547 of 60,000 (16,308 cashed out) + release REFUSED; D10 RELEASE_REFUSED; D11 details of a
  wife's account refused; D12 RECOVERED and re-confirmed after RULE_CHANGE (DW-C11 -> DW-C12).
- test-1, test-2: all four cases closed correctly.
- Restart in the middle of a run: events caught up from the inbox, no duplicate action (after the fix of 09:48).
- 46 unit tests pass at 11:43 (`backend/tests/`; the counts further down are from earlier hours). Both panels work on Postgres; officer scoping checked in the browser.
- Fault tolerance (second session, 11:02-11:18; 24 unit tests pass, 6 of them in `backend/tests/test_resilience.py`):
  `core/outbox.py` re-sends unsent actions under their key and reads overdue results; every failed event is retried; one
  lock per run for "same theft or new case"; model time budget and circuit breaker; every failure row has a `handled`
  text, shown in the admin panel (Overview "When things went wrong", Failures column "What the service did").
  Evidence: drill R-41 (test-8 at 3 s, `tools/drill.py`): duplicate event ignored, DOEL off for 30 s, REQUEST_FREEZE 35,000 on
  DW-0090 delivered on attempt 3, all 8 cases closed with the outcomes of R-30. Restart at 11:07 in the middle of R-39 and
  R-40: both recovered (rows "backend restarted in the middle of a run" in the `failures` table).
- Panels, UX pass (third session, 11:30-11:50, decision D17; front end plus two fields on `/api/runs`): the panels open on the
  live or newest run; case page = outcome sentence, "Decisions, account by account", full-width money map, timeline with
  kinds to choose and other banks' steps folded, previous/next case; overviews show open cases, then "Worth a review"; case
  list without sideways scroll at 1366 px. Checked in the browser as admin, BCB and NEON on R-41 (1366x768, 1024x768) and in
  demo mode. New page "Messages" in both panels (11:52, D18): every message with what was understood and what became of it
  (`/api/admin/messages`, `/api/portal/messages`, read model `views.message_rows`); on R-41 the admin sees 13, BCB 5, and an
  officer gets 403 on the admin list. `/api/runs` now also gives `cases` (scoped to the viewer's bank) and `current`.
  Not checked: a live run watched on the new case page from start to end, and the deployed URL.

## Not yet done / unverified
- Deployment on Railway (Dockerfile, railway.json, docs/RUNBOOK.md are ready). Evaluator URL/key arrive by email.
- test-3..test-8 on the latest code; a full run at 9 s per city minute; the identity-check path (written 10:02, untested).
- Officer corrections end to end in the UI; notices used in answers (no question case seen yet in D1-D12).
- Ordinary-question and spam paths have not been exercised by any D-case.
- UX plan (`C:\Users\Rafi\.claude\plans\we-are-really-suffering-foamy-swing.md`): all steps done except "last city event" on the
  admin overview, which was dropped (the line "R-x has started" under the top bar already shows that events arrive).
- (fixed 13:14) `tools/build_demo_data.py` runs again; the demo data was rebuilt with the plan of each case and a filled Messages page.
- Seen in the panel, not looked into: some cases of R-41 show LLM cost $0.00 (K-3, K-4) although a message was read.

## In flight
- Local backend on port 9000 (`tools/restart_backend.sh`), local Postgres container `gh-pg` on 127.0.0.1:5433.
- Batch `data/batch.sh` playing test-3..test-6, D11, D3; records land in `data/runs/*.txt`.

## Needs Rafi
- Railway: project from the GitHub repo + PostgreSQL + variables (see docs/RUNBOOK.md); send the domain.
- OpenRouter key had about 3.3 USD left at 09:18: top up before the evaluation.
- Logins for the submission form are in `data/logins.txt` (not committed); set the same values as Railway variables.
- The deployed domain (Rafi said at 11:05 it is deployed; the domain is not in the repo). Railway redeploys on every push to
  main (GitHub shows one deployment per commit): the last push must be before 15:55, and nothing may be pushed after 16:00,
  or the deployed version changes against the rules. Set the restart policy to "Always" if the plan offers it.
- Decide whether the login page keeps "Look around with demo data" (the statement asks for real data from our own records).
- Names in the owner column of `docs/PRESENTATION.md`; two timed rehearsals of the 4 minutes in the break.

## Log
- 09:36 skeleton + engine, D1 passes. 09:45 Postgres, panels API. 09:50 front end. 09:57 review fixes, sibling transfers.
- 10:03 identity check; test-1 and test-2 pass.
- 10:58 independent review handled: see docs/VERIFICATION.md (22 findings, status each). 14 unit tests pass. test-7/test-8 re-run
  clean after the fixes (R-35, R-34). Teammate smasim825's front end merged (commit d50cd19) and is now the only front end.
  Still open: deployment (teammate), Evaluator, per-run rate limiter, identity-check path unseen in a live run.
- 11:18 second session (plan `C:\Users\Rafi\.claude\plans\we-really-have-outperformed-abstract-flute.md`): fault tolerance
  and visible proof as above (commits cba77ad, 375cf8e and the run-end fix), outage drill in the admin panel (City
  connection), `docs/PRESENTATION.md` rebuilt on the five presentation marking lines, DECISIONS R1-R6, DECISION_LOG D14-D15.
  Not done: any check on the deployed service; a drill run at 9 s per city minute (in flight at 11:18, test-7).
- 11:38 second session: rehearsal R-42 (test-7 at 9 s, duplicate event + restart in the middle) ended with the 5 outcomes of
  R-29. Added: "Ready for a run?" and a model outage drill on the admin City connection page, `tools/check_deployed.py`
  (43 outside checks, all pass locally), `docs/CODE_TOUR.md`, a request limiter per run, the run-end lock. Notices verified
  live (a BCB notice was used in the next answer, in Banglish). 31 unit tests pass. `tools/check_private_logs.py`: 0 phone
  numbers in 30,771 stored values and the log. OpenRouter credit 2.52 USD at 11:24.
  Still not done: `python tools/check_deployed.py https://<domain>` and one drill on the deployed service (domain needed).
- 11:48 third session (comparison with the teammate's repository, DECISION_LOG D16): pattern reader for a changed rule and for a
  caller's text PDF when no model answers, corrections by similar signs, freeze-first re-sending, 12 tests in
  `backend/tests/test_ported.py` (43 unit tests pass). Live: R-45 (D12, no model at all) froze under DW-C12 read by patterns.
  Seen in R-45 and NOT fixed: with no model the keyword reader gave the Banglish refund-scam message no theft story, so the
  first account was only watched and 26,400 of 30,000 Tk left as cash before the second sign appeared (PARTIAL 3,135).
- 12:08 watching session (DECISION_LOG D19): accounts are watched while a freeze request is pending, watches are renewed before
  they end by the bank's own end time, one record line per transfer. `backend/tests/test_watching.py`, 56 unit tests pass.
  R-54 (test-8 at 3 s) closed all 8 cases. Not done: the same check at 9 s per city minute with test-7 and test-8 together.
- 12:22 comparison session, second pass (DECISION_LOG D20, D21). Done and pushed: keyword reader without a model (theft story,
  relative's report, "twice", Banglish replies), pattern rule reader equal to the reviewed cards on all 97 library documents,
  unread scans read again later, the audit fixes of D21. A script of mine emptied `core/engine.py` in the working folder for
  about a minute at 12:00 (never committed); it was restored from the last commit, which it equalled then.
  No-model replays on a throw-away SQLite backend (port 9001, records in the session scratch folder, not in Postgres): D12
  RECOVERED (R-49) and D7 RECOVERED + RELEASE_REFUSED, both as with the model; D6 and D9 were behind and are being replayed
  on the fixed code.
  **Open from the statement audit, not fixed by this session:** (a) the repository is PRIVATE and the statement asks for one the
  judges can open (Rafi: make it public or add the organisers before the form); (b) on the deployed service check the admin,
  BCB and NEON logins and that `SESSION_SECRET` / `ADMIN_PASSWORD` are set (the defaults in `config.py` are public); submit
  exactly `https://<domain>/events`; (c) `closing` starts at 9 city minutes, so a theft reported later gets "too late to start
  a freeze" although a permanent freeze takes about 6 (`engine._decide_and_freeze`, owner: the reliability session); (d) a
  cached or retried reading books no LLM cost to its case (`pipeline.on_message`, early return before the attribution);
  (e) the sign-in page still links to demo data (Rafi's decision, listed above).
- 12:26 watching session: the 9 s check is done. R-57 (test-7) and R-59 (test-8) ran together at 9 s per city minute on commit
  39f2970: 5 and 8 cases, all closed, 16 watches in R-59 with no unwatched minute between a watch and its renewal. Also: the reply
  language follows the letters the caller wrote in (`understand.read_message`; a Banglish message had been labelled "bn" in 3
  runs of 8). 61 unit tests pass. Checked in the stored records: 22 distinct test messages, 192 of 192 read by the model.
- 12:30 comparison session, third pass (DECISION_LOG D22): fixes from a judge-style review of the records R-51/R-44/R-48
  (texts to callers, reasons, SIM note), no-model answers to questions, the owner's source of money read from plain words.
  No-model replays on the throw-away backend (SQLite, port 9001): D12 RECOVERED, D7 RECOVERED + RELEASE_REFUSED, D8 RECOVERED
  50,000, D9 PARTIAL 43,692 of 60,000, D3 REJECTED: the same outcomes as with the model. D6 PARTIAL (the police report is a
  scan, which only a vision model can read; with a model it is RECOVERED). D5 was RELEASE_REFUSED before the source-of-money
  fix and is not re-run yet. In flight at 12:30: with-model regression of test-8, D5, D7, D3, D6 on the new code, same backend.
  The local backend on port 9000 must be restarted to run any of this session's code.
- 12:38 vague-report session (DECISION_LOG D23): a theft message with no id and no amount is investigated from the caller's own records at
  once; 19 tests in `backend/tests/test_vague_reports.py`. Replays R-65 to R-77 ran on throw-away backends (not in Postgres). Not
  done: a run at 9 s per city minute, and the lifting of a freeze for the wrong payment in a live run (unit test only). The local
  backend on port 9000 needs a restart to run this code.
- 12:44 comparison session, regression after its changes, on a throw-away backend (SQLite, 2 s per city minute; records printed
  by `tools/run_problem.py`, kept in the session scratch folder, not in Postgres). **With the model**: test-8 ends with the
  same eight outcomes and the same eleven freezes as R-51 (3 RECOVERED, 2 PARTIAL, 3 RELEASE_REFUSED), D5 RELEASED, D7
  RECOVERED + RELEASE_REFUSED, D3 REJECTED, D6 RECOVERED 85,000 with the relative's message joined. **Without any model**:
  D5 RELEASED (after the source-of-money fix), D12, D7, D8, D9, D3 as with the model; D6 PARTIAL (scanned police report).
  Not verified: any of this on Postgres, at 9 s per city minute, or on the deployed service.
- 12:50 review session (DECISION_LOG D24): no pull request exists in this repository or in the teammates' copies; smasim825's redesign was
  pushed straight to main, reviewed, kept and corrected in 0800df2 (pushed 12:46, 80 unit tests pass). **0800df2, 963be1c and 96f942e
  are NOT live**: Railway still serves 86745a2 and holds them as "in_progress"; they need an approval in the dashboard or the next
  deploying push. Until then the live demo mode carries no "demo" mark and a bank's page can read "100% frozen" beside missing money.
- 13:51 review session (GPT's review checked claim by claim): 10 reported defects reproduced and fixed, 7 more found in live runs and by reading, then a second
  reader found 16 points in the fixes, all fixed. New: `core/plan.py` and "The plan" on the case page. The demo data builder works again.
