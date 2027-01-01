"""Play many random nights against the real service code and report every night something went wrong in.

Usage: python tools/stress_nights.py [--first 0] [--count 200] [--faults] [--workers 4] [--show SEED]
No city, no model, no server: backend/tests/simcity.py stands in for all three. --show prints the whole record of one night.
"""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend" / "tests")]


def play(seeds: range, faults: bool) -> None:
    os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="goldenhour-stress-")
    import logging
    from collections import Counter

    from night_maker import random_night
    logging.disable(logging.CRITICAL)
    refused, outcomes, held, lost = Counter(), Counter(), 0, 0
    for seed in seeds:
        night = random_night(seed, faults)
        try:
            found = night.play().problems()
        except Exception as exc:  # noqa: BLE001
            found = [f"the night itself failed: {type(exc).__name__}: {exc}"]
        refused.update(f"{kind} {why}" for kind, why in night.refused())
        outcomes.update(str(c["outcome"]) for c in night.cases.values())
        held, lost = held + night.frozen(), lost + sum(night.stolen.values())
        for line in found:
            print(f"PROBLEM seed {seed}: {line}", flush=True)
    print(f"DONE {len(seeds)} {dict(refused)} {dict(outcomes)} {held}", flush=True)


def show(seed: int, faults: bool) -> None:
    from night_maker import random_night

    from app.store import db
    night = random_night(seed, faults).play()
    for s in db.rows("SELECT * FROM case_steps WHERE run_key=? ORDER BY id", (night.run_key,)):
        print(f"[{s['at_city'][11:19]}] {s['case_id'] or s['message_id']}: {s['step'][:110]} => {(s['result'] or '')[:150]}")
    for f in db.rows("SELECT * FROM failures WHERE run_key=?", (night.run_key,)):
        print("FAIL", f["case_id"], f["what"], "|", f["detail"][:140], "|", f["handled"])
    for a in night.actions.values():
        print(f"{a['sent']:5.1f} {a['case']} {a['body']} -> {a['result']}")
    for t in night.transfers:
        if t["minute"] > -500:
            print(f"{t['minute']:6.1f} {t['ref']} {t['from']} -> {t['to']} {t['amount']:,}")
    for m in db.rows("SELECT message_id, at, text, transfer_ref, case_id FROM messages WHERE run_key=?", (night.run_key,)):
        print(m)
    print("down", night.down, "lost", night.lost_answers, "restarts", night.restarts, "connected", night.connected)
    print("\n".join(night.problems()) or "no problem found")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--first", type=int, default=0)
    p.add_argument("--count", type=int, default=200)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--faults", action="store_true")
    p.add_argument("--show", type=int)
    p.add_argument("--part", action="store_true", help="(used by the tool itself)")
    a = p.parse_args()
    if a.show is not None:
        show(a.show, a.faults)
    elif a.part:
        play(range(a.first, a.first + a.count), a.faults)
    else:
        share = -(-a.count // a.workers)
        jobs = [subprocess.Popen([sys.executable, "-X", "utf8", __file__, "--part", "--first", str(a.first + i * share), "--count", str(min(share, a.count - i * share))]
                                 + (["--faults"] if a.faults else []), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8") for i in range(a.workers) if i * share < a.count]
        for job in jobs:
            print(job.communicate()[0], end="")
