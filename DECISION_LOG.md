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
