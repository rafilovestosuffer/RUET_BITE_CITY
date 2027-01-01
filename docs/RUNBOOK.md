# Runbook

## Stop and restart the backend

| Way | How | What happens |
|---|---|---|
| From the admin panel | Sign in as admin -> **City connection** -> **Restart backend** | The process exits with code 1; the host starts it again within seconds |
| From the host (Railway) | Service -> **Deployments** -> the active deployment -> **Restart** (or `railway restart`) | Same image, new process |
| Stop only | Railway: **Remove** the deployment; start again with **Redeploy** | Nothing is lost while it is down: see below |

On every start the backend (`core/pipeline.recover`):
1. opens PostgreSQL, where every event, case, step, action and freeze is stored;
2. puts events that were still being worked on back in line;
3. asks the city for every event it missed (`GET /v1/runs/{run}/inbox?after=n`) and handles them through the same path;
4. re-evaluates every open case. Each action has a stored key that is sent as `Idempotency-Key`, so nothing is sent twice.

Check it: `GET /health` shows how many runs are active and how many events are waiting. In the admin panel, **Activity and
failures** shows the steps continuing, and its tab **Failures** has one row "backend restarted in the middle of a run" per
active run, with how many events were resumed and fetched and how long it took.

## Drills: break it on purpose and watch

| Drill | How | What you should see |
|---|---|---|
| A bank is down | Admin -> **City connection** -> **Start a 30 second outage** for a bank with an open case | Case timeline: "... could not be started", then "... delivered on attempt N"; Failures: "bank did not answer" with "sent again under the same key; delivered ... exactly once" |
| Restart in the middle of a run | Admin -> **City connection** -> **Restart backend** | Failures: "backend restarted in the middle of a run"; re-sent events appear as "same event arrived twice ... ignored" |
| The same event twice | Send any stored event again to `/events` with the city key | Answer `200 {"ok": true, "new": false}`; Failures: "same event arrived twice" |
| All three in one run | `python tools/drill.py test-8 --spm 3 --restart-cmd "bash tools/restart_backend.sh"` (local) or without `--restart-cmd` (deployed: the host restarts it) | The script prints every case's outcome and every failure with what the service did |
| No model | Start the backend without `OPENROUTER_API_KEY` and play `D1` | The message is read by keyword rules, the step says so under "unsure about", the case still closes |

Unit tests of the same paths: `backend/tests/test_resilience.py`.

## Switch between the Test Runner and the Evaluator (no deployment)

Admin panel -> **City connection**: set `CITY_URL` and `CITY_KEY`, press **Save**, then **Check connection**. It must say
"connected: 97 bank documents readable". Events from the city are accepted only with the key saved here.

## Deploy (Railway)

1. New project -> **Deploy from GitHub repo** -> this repository (it builds the `Dockerfile`).
2. Add **PostgreSQL** to the project; in the service's variables set `DATABASE_URL=${{Postgres.DATABASE_URL}}`.
3. Set the variables from `.env.example`: `CITY_URL`, `CITY_KEY`, `OPENROUTER_API_KEY`, `SESSION_SECRET`, `ADMIN_EMAIL`,
   `ADMIN_PASSWORD`, `OFFICER_BCB_EMAIL`, `OFFICER_BCB_PASSWORD`, `OFFICER_NEON_EMAIL`, `OFFICER_NEON_PASSWORD`.
4. Settings -> Networking -> **Generate domain**. The event API URL is `https://<domain>/events`; the front end is `https://<domain>/`.
5. Serverless / app sleeping must be **off** (the city needs an answer within 5 seconds).

## Run locally

```
docker run -d --name gh-pg -e POSTGRES_PASSWORD=devpass -e POSTGRES_DB=goldenhour -p 127.0.0.1:5433:5432 postgres:16-alpine
copy .env.example .env   (fill in CITY_KEY and OPENROUTER_API_KEY)
cd backend
..\.venv\Scripts\python.exe -X utf8 -m uvicorn app.main:app --host 0.0.0.0 --port 9000
```

Test Runner team URL: `http://host.docker.internal:9000/events`. Play one problem and print the record:
`.venv\Scripts\python.exe -X utf8 tools\run_problem.py D6 --spm 2`.

## Rebuild the rule cards (only if the document library changes)

`python tools/fetch_documents.py` then `python tools/prepare_documents.py`; commit `backend/prepared/rule_cards.json`.
