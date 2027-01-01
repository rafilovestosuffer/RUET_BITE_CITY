# HANDOFF (updated 2027-01-01 10:58 Asia/Dhaka)

## Current focus
Deploy (needs Rafi's Railway project), run test-3..test-8 clean at 9 s per city minute, polish both panels, final docs.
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
- 6 unit tests pass (`backend/tests/test_core.py`). Both panels work on Postgres; officer scoping checked in the browser.

## Not yet done / unverified
- Deployment on Railway (Dockerfile, railway.json, docs/RUNBOOK.md are ready). Evaluator URL/key arrive by email.
- test-3..test-8 on the latest code; a full run at 9 s per city minute; the identity-check path (written 10:02, untested).
- Officer corrections end to end in the UI; notices used in answers (no question case seen yet in D1-D12).
- Ordinary-question and spam paths have not been exercised by any D-case.

## In flight
- Local backend on port 9000 (`tools/restart_backend.sh`), local Postgres container `gh-pg` on 127.0.0.1:5433.
- Batch `data/batch.sh` playing test-3..test-6, D11, D3; records land in `data/runs/*.txt`.

## Needs Rafi
- Railway: project from the GitHub repo + PostgreSQL + variables (see docs/RUNBOOK.md); send the domain.
- OpenRouter key had about 3.3 USD left at 09:18: top up before the evaluation.
- Logins for the submission form are in `data/logins.txt` (not committed); set the same values as Railway variables.

## Log
- 09:36 skeleton + engine, D1 passes. 09:45 Postgres, panels API. 09:50 front end. 09:57 review fixes, sibling transfers.
- 10:03 identity check; test-1 and test-2 pass.
- 10:58 independent review handled: see docs/VERIFICATION.md (22 findings, status each). 14 unit tests pass. test-7/test-8 re-run
  clean after the fixes (R-35, R-34). Teammate smasim825's front end merged (commit d50cd19) and is now the only front end.
  Still open: deployment (teammate), Evaluator, per-run rate limiter, identity-check path unseen in a live run.
