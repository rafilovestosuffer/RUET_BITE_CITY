# How this service is tested

Four layers, from fast to real. None of the first three needs a server, the city, a model or an internet connection.

| Layer | What it is | Run it |
|---|---|---|
| 1. Rules and decisions | Small tests of one rule each: which document applies, what a freeze needs, which payment is the stolen one, what a bank may see | `cd backend; ..\.venv\Scripts\python.exe -m pytest -q` |
| 2. Reading | 117 messages and answers in Bangla, Banglish and English, with what a person would understand (`tests/reading_corpus.py`) | part of layer 1 (without a model) |
| 3. Simulated nights | A small Byte City behind the real HTTP client. Whole nights, thieves who keep moving money, banks that follow their documents, and faults | `tests/test_nights.py`; many more with `python tools/stress_nights.py --count 300 --faults` |
| 4. The city itself | The Test Runner: D1-D12, test-1 to test-8, at judging speed, with outage and restart drills | `tools/run_problem.py`, `tools/drill.py`, records in [VERIFICATION.md](VERIFICATION.md) |

## Why a simulated city

The Test Runner plays a fixed set of stories, so after a few rounds the service is tested on what it already passed. The simulated city plays a new
night for every number it is given. It knows who is a thief and who is not, the service does not, and after each night it asks the questions
a careful officer would ask (`Night.problems`):

- Is anyone innocent still frozen?
- Is more frozen than the stolen money that reached an account?
- Did stolen money rest in an account long enough, and we did not hold it?
- Is a case open, or closed with an outcome that the freezes do not support?
- Do our records say the same as the city's, freeze by freeze?
- Was a message left without a case and without an answer?
- Is a phone number or a one-time code stored anywhere?

The clock is virtual: the program jumps to the next timer instead of waiting, so 75 city minutes at 9 seconds each take about a second. Everything else is
the code that runs in production: event storage, engine, retries, closing sweep, city client.

## What a night can contain

| People | Thieves | Faults |
|---|---|---|
| victims who give an id, an amount, or only "there is some unwanted transaction"; a relative beside the victim; liars about a shop; quarrels over goods; owners whose salary is frozen; thieves who ask for "their" money; questions and thanks | one to three payments, at all five banks; money resting, passed on, cashed out, in a circle, mixed with an innocent person's salary; accounts with many signs and with none | events twice, late or lost; a bank down for minutes or all night; an answer lost after the request did or did not happen; a changed rule at any moment; restarts that wipe everything held in memory |

The same number always gives the same night: `python tools/stress_nights.py --show 136` prints one in full, with every step, request and answer.

Result on 2027-01-01, 14:30: the same 240 random nights (numbers 3000-3119, and 4000-4119 with faults) went wrong in 15 cases with the code of 12:46 (commit 0800df2) and in
none with the code after that review. 300 nights in all without a problem.

## Edge cases written by hand (`tests/test_nights.py`)

- Amounts exactly at a bank's limit and one Taka above it: 100,000 and 100,001 at Byte City Bank, 50,000 and 50,001 at Doel Wallet, 25,000 and 25,001 at Neon Bank.
- A request in every second around 23:30, when Old Harbour Bank changes desks.
- A rule change before the request, while the bank has it, just after it was accepted, and after the case was closed.
- The service stopped in the second a message arrives, a request leaves, or an answer comes back.
- A report 40, 20, 10, 5 and 1 minute before the end of the run.
- A chain of four accounts in ten minutes; money sent round in a circle; a salary that arrives in the thief's account afterwards.
- Mother and son writing about one theft in the same second; the same report five times.
- A lost answer, then a changed rule, then a bank that is down, in one case.

## The event API, as someone meets it with a tool like Postman (`tests/test_event_api.py`)

- A wrong key, no key, an empty key and a key with a strange letter get 401; "Bearer" may be written in any case.
- A body that is not JSON, not an object, or an event without a run id or a whole number gets 400 and nothing is stored. Before 15:00 on 2027-01-01 an
  event with only a `kind` got a server error, and one whose run id was a list opened a run with that name: found by sending these requests by hand.
- The same event twice is stored once and answered 200 both times.
- Money that leaves an account with a freeze on it: the record line says how much stays frozen, because a freeze holds an amount and not the account.

## What it does not prove

The simulated banks follow our reading of the documents. Where that reading mattered we asked the Test Runner itself (a second request at Byte City Bank after a
refusal, and after a release). Warning signs are drawn by us, so the nights say nothing about how well our thresholds fit the judges' accounts.
The nights use the keyword reader; the model is measured on the texts of layer 2 and on the Test Runner.
