"""Start a problem on the Test Runner and print what our service did beside what the city recorded.

Usage: python tools/run_problem.py D1 [--spm 2] [--url http://host.docker.internal:9000/events] [--wait]
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.city.client import city  # noqa: E402
from app.store import db  # noqa: E402


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("problem")
    p.add_argument("--spm", type=int, default=2)
    p.add_argument("--url", default="http://host.docker.internal:9000/events")
    p.add_argument("--nowait", action="store_true")
    p.add_argument("--report", action="store_true", help="only print the record of an existing run id, e.g. R-7")
    args = p.parse_args()
    if args.report:
        report(args.problem, await city.run(args.problem))
        return
    run_id = await city.start_run(args.problem, args.url, args.spm)
    print("started", args.problem, "as", run_id)
    if args.nowait:
        return
    while True:
        await asyncio.sleep(max(2, args.spm * 2))
        run = await city.run(run_id)
        if run["status"] == "ENDED":
            break
    report(run_id, run)


def report(run_id: str, run: dict) -> None:
    ours = db.row("SELECT run_key FROM runs WHERE run_id=? ORDER BY first_seen DESC LIMIT 1", (run_id,))
    run_key = ours["run_key"] if ours else None
    print(f"\n=== {run_id} ended; messages {len(run['messages'])}, cases {len(run['cases'])}")
    for c in run["cases"]:
        print(f"CITY {c['case_id']}: outcome={c['outcome']} closed={bool(c['closed_at'])} msgs={c['message_ids']} freezes={c['freeze_ids']}")
    if not run_key:
        print("our service saw nothing of this run")
        return
    for m in db.rows("SELECT * FROM messages WHERE run_key=? ORDER BY at", (run_key,)):
        read = db.loads(m["understanding"], {})
        print(f"\nMSG {m['message_id']} [{m['bank']}] ref={m['transfer_ref']} -> {m['handled']} case={m['case_id']}\n   text: {m['text'][:230]}\n   read: {read.get('intent')} {read.get('story')} | {read.get('summary')}")
    for s in db.rows("SELECT * FROM case_steps WHERE run_key=? ORDER BY id", (run_key,)):
        print(f"  [{s['at_city'][11:16]}] {s['case_id'] or s['message_id']}: {s['step']} => {(s['result'] or '')[:150]}")
        for r in db.loads(s["reasons"], [])[:6]:
            print(f"        - {r[:170]}")
    for f in db.rows("SELECT * FROM freezes WHERE run_key=?", (run_key,)):
        print(f"FREEZE {f['freeze_id']} {f['account_id']} {f['amount']} {f['kind']} {f['status']} basis={f['basis']}")
    for f in db.rows("SELECT * FROM failures WHERE run_key=?", (run_key,)):
        print(f"FAIL {f['case_id']} {f['what']}: {f['detail'][:200]}")
    cost = db.row("SELECT COALESCE(SUM(cost),0) AS c, COUNT(*) AS n FROM llm_calls WHERE run_key=?", (run_key,))
    print(f"LLM calls {cost['n']}, cost {cost['c']:.5f} USD")


if __name__ == "__main__":
    asyncio.run(main())
