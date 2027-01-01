# Limits of this design, what breaks first, and the fix

| Limit | When it bites | What happens today | The fix |
|---|---|---|---|
| A freeze takes about 6 city minutes, a cash-out can take 3 | Money that is already moving when the customer writes | We freeze what still rests, watch the rest, and close as `PARTIAL` or `LOST` with the cash-out shown | Pre-agreed instant holds with banks; not possible through today's API |
| Banks that are not connected hide balances and owners | Tracing through Skyline accounts | We assume the account was empty before and say so under "unsure about" | Join the shared connection, or ask the bank for a balance check action |
| Hand-set thresholds for warning signs | Unusual but honest accounts (a student paying semester fees, a shop's best day) | Two signs are needed; honest-receiver signs win; officers can correct | Calibrate thresholds on reviewed cases; per-bank activity tables already come from the documents |
| Rule cards are read by an LLM | A document phrased in an unexpected way | Pre-check may pass a wrong request; the bank rejects it; the reason corrects the run | Two-model agreement on fraud-relevant cards; officer review of cards in the portal |
| The message reader can misread | Sarcasm, very broken text, mixed stories | Claims are checked against records; a theft story is never erased by one vague later answer; worst case we ask again | Second read on disagreement between message and ledger |
| One instance | Host failure | Restart resumes from PostgreSQL and the city's inbox; events sent meanwhile are re-sent by the city | Second instance with a leader lock on the worker; the event API is already stateless |
| The city clock is estimated between events | Long silences | Estimate = last event time + real time at the run's speed | Read `GET /runs/{run}` before time-critical steps |
| Name-and-amount match for second callers | Two thefts of the same amount from people with the same name | They would be joined into one case | Ask the second caller for the bank and time before joining |
| Identity is checked only for release requests | A non-owner asks for details of an account | Release requests from a non-owner go through code + recent activity (with the 72-hour SIM rule); requests for details are always refused with a safe text | Run the same full check before sharing details with a proven owner on another login |
| LLM provider outage or empty credit | During a run | Fallback model, then keyword reading and template texts; scans are marked "not read" | A second key on another gateway |
| Officer corrections are coarse | Two different situations share bank + account type + verdict | A correction flips freeze and watch for that pattern; it is shown in the timeline and the request still passes the bank-rule pre-check | Narrower similarity (amount band, signs present) and an expiry or a retire button |
| Identity check accepts one matching amount | A stranger who knows one recent amount and holds the phone | Passes the check | Require two distinctive facts not already said in the conversation |
