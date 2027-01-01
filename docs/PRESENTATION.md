# Presentation sheet (4 minutes + 4 minutes of questions)

From the deployed links, no slides. One member drives, one speaks. Diagrams: [architecture.md](architecture.md).

## The 4 minutes

| Time | Say | Show |
|---|---|---|
| 0:00-0:20 | "Golden Hour is one service all five banks subscribe to. A customer writes to their own bank; we follow the stolen money across banks and get the right bank to freeze only that money, with nobody clicking anything. At 11:10 PM Rahima lost 85,000 Tk; part went to a wallet, part to another bank." | Bank portal worklist of the run that started 5 minutes ago (live chip with city time) |
| 0:20-1:50 | "The LLM only reads. Code decides." Open one live theft case. Walk down the timeline: message read into claims -> transfer looked up -> money traced -> each account judged on named signs -> the bank's own document chosen -> freeze with evidence ids -> "unsure about". | Case page: timeline, money map (lanes per bank, frozen / in motion / cash), freezes with the rule id, cost of the case |
| 1:50-2:35 | "Now we break it." Admin -> City connection -> **Restart backend**. "Every event is stored before we answer 200. On start we fetch what we missed from the city's inbox, and every action has a stored key, so nothing is sent twice." | Activity page continuing after the restart; same action count; no failure rows |
| 2:35-3:35 | Three decisions and what we rejected: (1) no agent loop: injected text cannot act, each LLM turn costs city minutes; (2) lowest-intermediate-balance tracing: an amount, never an account; (3) rule cards chosen by code under City Notice 1, and the API's rejection corrects us. Our limits: a freeze takes 6 city minutes and a cash-out 3; hidden balances at Skyline; hand-set thresholds. Next: second instance, thresholds calibrated on officer corrections. | `docs/DECISIONS.md`, `docs/LIMITS.md` |
| 3:35-4:00 | "A bank gets one subscription, keeps its own rules, and can review, dispute and correct every decision. Cost: about a fifth of a cent per case." | Admin cost page |

## Numbers we can show (from the local Test Runner, 2027-01-01)

- 12 single cases and 8 problem sets closed with the expected kind of outcome; the two full problems at 9 s per city minute: 21 messages, 13 cases, all closed before the run ended.
- LLM cost 0.001-0.003 USD per case; 3 calls for a simple theft.
- A search of every stored text value and the log for phone numbers: 0 (`tools/check_private_logs.py`).
- Restart in the middle of two live runs: all cases still closed correctly, no duplicate action.

## Questions we expect, and the short honest answer

| Question | Answer (and where to show it) |
|---|---|
| Why not an agent that calls tools? | Messages, files and payment notes are untrusted. Our model has no tools and returns only typed fields; a freeze also needs a matching transfer in the bank records. And one city minute is 9 seconds. (`llm/gateway.py`, `core/engine.py`) |
| What if the LLM misreads a message? | It can delay a case or add to a wrong decision; it cannot be enough for a freeze. A theft story is never erased by one vague later answer. With no model at all, a keyword reader keeps the engine running. (`core/understand.py`) |
| How do you catch a liar? | Claim first, ledger second. A receiver the caller paid before, or a long-established business, is not frozen. A release needs the records to support the owner's story: "salary" needs an employer who paid before. (case D3, D7, D10) |
| Why this tracing rule? | Lowest intermediate balance: stolen money rests while the balance can hold it. Money an innocent person pays in later is never touched. "Everything downstream is stolen" would freeze innocents. (`core/trace.py`, test in `tests/test_core.py`) |
| How do you pick the bank's rule? | Rule cards built once by an LLM; chosen by code: issuer, effective date, circular over manual, replaced documents out. The planted "emergency directive" has no force because its issuer is not a bank. (`core/rules.py`) |
| What if your rule card is wrong? | A pre-check runs before every request; if the bank still rejects, its reason is stored as a lesson for the run and the next request is corrected. (failures tab) |
| A bank is down? | The action is kept and retried with the same idempotency key, so the bank never gets it twice; other banks keep going. |
| What does a restart lose? | In our tests, nothing: events are stored before the 200, missed ones are fetched from the inbox, and each action keeps its key. Not yet measured on the real host. |
| What may a second bank see? | Its own legs in full; of other banks' legs only bank, amount and status. The bank comes from the signed session, not from the request. (`api/views.py`) |
| How do you avoid freezing twice or too much? | Each request has a key; the total frozen for a theft never exceeds the stolen amount; a freeze never exceeds what was traced into that account. |
| When do you NOT act? | Goods quarrels, payments sent by mistake, honest receivers, a later account with fewer than two warning signs, requests about someone else's account. Each with a written reason. |
| What is your weakest point? | Money that is already moving: a freeze takes about 6 city minutes. We say `PARTIAL` or `LOST` with the cash-out shown instead of pretending. |
| What would you improve first? | Thresholds calibrated on officer corrections; a second instance with a leader lock; two-model agreement on fraud rule cards. |
| How much does it cost? | About 0.002 USD per case; rules, tracing and decisions use no LLM. Admin cost page shows it per case. |
