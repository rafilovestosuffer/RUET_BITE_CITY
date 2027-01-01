# HANDOFF (updated 2027-01-01 09:36 Asia/Dhaka)

## Current focus
Get every single case D1-D12 and test-1..test-8 handled correctly, then both panels, then deploy.
Plan: `C:\Users\Rafi\.claude\plans\c-users-rafi-downloads-byte-city-golden-transient-marshmallow.md`.

## Verified
- D1 (theft, NEON, 20,000 Tk, Banglish) ran end to end at 2 s per city minute: case opened, traced, frozen
  PERMANENT under NB-M03, closed RECOVERED; 3 LLM calls, 0.0015 USD. Evidence: run R-1 in `data/goldenhour.db`.
- 97 rule cards built (`backend/prepared/rule_cards.json`); the fraud-relevant ones were checked by hand against
  the documents (BC-M04, DW-C11, DW-M02, NB-M03, NB-C14, OH-M05, OH-C07, SK-M01; FC-02 has no force).

## Not yet done / unverified
- D2-D12, test-1..test-8. Release flow, rule change, approval, bank-down paths are written but untested.
- Admin panel and bank portal (API + React): not started.
- Deployment (Railway + volume), Evaluator switch in admin settings: not started.
- docs: DECISIONS.md, LIMITS.md, architecture.md, RUNBOOK.md: not started.

## In flight
- Backend runs locally on port 9000 (uvicorn, background task of the Claude session).

## Needs Rafi
- OpenRouter key has about 3.3 USD left of 5: top up before the evaluation run.
- Railway account and project (or say which host to use).

## Log
- 2027-01-01 09:36: plan approved; API and documents read; skeleton + engine written; D1 passes.
