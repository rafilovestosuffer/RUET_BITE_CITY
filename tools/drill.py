"""Play a problem on the Test Runner and break things on purpose while it runs.

Usage: python tools/drill.py test-8 [--spm 3] [--backend http://localhost:9000] [--team-url http://host.docker.internal:9000/events]
                                    [--bank DOEL] [--restart-cmd "bash tools/restart_backend.sh"]

While the run plays it (1) sends one event a second time, (2) makes one bank unreachable for 30 seconds (the admin
panel's outage drill), (3) restarts the backend. Then it prints how every case ended and every failure together with
what the service did about it. It uses only the city API and our own admin API, so it also works on the deployed backend.
"""
import argparse
import asyncio
import subprocess
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import ADMIN_EMAIL, ADMIN_PASSWORD, env_city  # noqa: E402


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("problem")
    p.add_argument("--spm", type=int, default=3)
    p.add_argument("--backend", default="http://localhost:9000")
    p.add_argument("--team-url", default="http://host.docker.internal:9000/events")
    p.add_argument("--bank", default="DOEL")
    p.add_argument("--restart-cmd", default="", help="how to start the backend again; empty = the admin panel's Restart (the host restarts it); 'skip' = no restart")
    args = p.parse_args()
    city_url, city_key = env_city()
    city = httpx.AsyncClient(base_url=city_url + "/v1", headers={"Authorization": f"Bearer {city_key}"}, timeout=15)
    ours = httpx.AsyncClient(base_url=args.backend, timeout=15)

    async def sign_in() -> None:
        r = await ours.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
        ours.headers["Authorization"] = "Bearer " + r.json()["token"]

    async def cases(run_key: str) -> list[dict]:
        r = await ours.get("/api/admin/cases", params={"run": run_key})
        return r.json() if r.status_code == 200 else []

    await sign_in()
    run_id = (await city.post("/runs", json={"problem": args.problem, "team_url": args.team_url, "seconds_per_minute": args.spm})).json()["run_id"]
    print("started", args.problem, "as", run_id)
    run_key = None
    while not run_key:                                   # our own name for this run
        await asyncio.sleep(1)
        run_key = next((r["run_key"] for r in (await ours.get("/api/runs")).json() if r["run_id"] == run_id and r["status"] != "ENDED"), None)
    while not await cases(run_key):                      # wait for the first case
        await asyncio.sleep(1)

    first = (await city.get(f"/runs/{run_id}/inbox", params={"after": 0})).json()["events"][0]
    again = await ours.post("/events", json=first, headers={"Authorization": f"Bearer {city_key}"})
    print(f"1. event #{first['n']} ({first['kind']}) sent a second time -> {again.status_code} {again.json()}")

    drill = await ours.post("/api/admin/drill/outage", json={"bank": args.bank, "seconds": 30})
    print(f"2. outage drill -> {drill.status_code} {drill.json()}")

    await asyncio.sleep(max(12, 6 * args.spm))
    seen = len(await cases(run_key))
    if args.restart_cmd == "skip":
        print("3. restart skipped")
    else:
        if args.restart_cmd:
            subprocess.run(args.restart_cmd, shell=True, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            await ours.post("/api/admin/restart")
        print(f"3. backend restarted with {seen} case(s) on record")
        for _ in range(30):                              # wait until it answers again
            await asyncio.sleep(1)
            try:
                if (await ours.get("/health")).status_code == 200:
                    break
            except httpx.HTTPError:
                continue
        await sign_in()

    while (await city.get(f"/runs/{run_id}")).json()["status"] != "ENDED":
        await asyncio.sleep(max(2, args.spm * 2))
    run = (await city.get(f"/runs/{run_id}")).json()
    print(f"\n=== {run_id} ended; messages {len(run['messages'])}, cases {len(run['cases'])}")
    for c in run["cases"]:
        print(f"CITY {c['case_id']}: outcome={c['outcome']} closed={bool(c['closed_at'])} freezes={c['freeze_ids']}")
    for c in await cases(run_key):
        print(f"OURS {c['case_id']}: {c['status']} {c['outcome']} stolen={c['stolen']} frozen={c['frozen']}")
    failures = (await ours.get("/api/admin/activity", params={"run": run_key})).json()["failures"]
    print(f"\n{len(failures)} failure(s) on record for this run:")
    for f in reversed(failures):
        print(f"  {f['case_id'] or '-':5} {f['bank'] or '-':5} {f['what']}: {f['detail'][:110]}\n        -> {f['handled']}")


if __name__ == "__main__":
    asyncio.run(main())
