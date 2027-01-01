"""Check a running deployment from the outside, the way a judge meets it.

Usage: python tools/check_deployed.py https://<domain>            (logins are read from data/logins.txt)

It only reads, except for one sign-in per login. It checks: the site and the health route answer, the event API refuses
a wrong key, the admin and both bank logins work, every page's API answers, a bank cannot open the admin API or another
bank's case, and the admin's readiness check (database, city, rule cards, model, credit).
"""
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
results: list[tuple[bool, str, str]] = []


def note(ok: bool, what: str, detail: str = "") -> None:
    results.append((ok, what, detail))
    print(("  ok   " if ok else "  FAIL ") + what + (f": {detail}" if detail else ""))


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    base = sys.argv[1].rstrip("/")
    creds = dict(line.strip().split("=", 1) for line in (ROOT / "data" / "logins.txt").read_text(encoding="utf-8").splitlines() if "=" in line)
    c = httpx.Client(base_url=base, timeout=30, follow_redirects=False)

    r = c.get("/")
    note(r.status_code == 200 and "Golden Hour" in r.text, "front end is served", f"{r.status_code}")
    r = c.get("/health")
    note(r.status_code == 200 and r.json().get("ok") is True, "health route", str(r.json() if r.status_code == 200 else r.status_code))
    if r.status_code == 200:
        note(r.json().get("database") == "postgresql", "records are kept in PostgreSQL", str(r.json().get("database")))
    r = c.post("/events", json={"kind": "CONNECTION_CHECK"}, headers={"Authorization": "Bearer wrong-key"})
    note(r.status_code == 401, "event API refuses a wrong key", f"{r.status_code}")
    r = c.post("/events", json={"kind": "CONNECTION_CHECK"})
    note(r.status_code == 401, "event API refuses a missing key", f"{r.status_code}")
    note(not (300 <= c.get("/events").status_code < 400), "event API address does not redirect")

    def sign_in(who: str) -> dict | None:
        r = c.post("/api/auth/login", json={"email": creds.get(f"{who}_EMAIL", ""), "password": creds.get(f"{who}_PASSWORD", "")})
        note(r.status_code == 200, f"{who.replace('_', ' ').lower()} can sign in", f"{r.status_code}")
        return {"Authorization": "Bearer " + r.json()["token"]} if r.status_code == 200 else None

    admin = sign_in("ADMIN")
    cases: list[dict] = []
    if admin:
        for path in ("/api/me", "/api/runs", "/api/admin/overview", "/api/admin/users", "/api/admin/activity", "/api/admin/cases", "/api/admin/costs", "/api/admin/city"):
            r = c.get(path, headers=admin)
            note(r.status_code == 200, f"admin {path}", f"{r.status_code}")
            if path == "/api/admin/cases" and r.status_code == 200:
                cases = r.json()
            if path == "/api/admin/overview" and r.status_code == 200:
                o = r.json()
                note("resilience" in o, "overview carries the 'when things went wrong' numbers")
                note(all(b["status"] == "ACTIVE" for b in o["banks"]), "all five bank portals are open", ", ".join(f"{b['bank_id']}={b['status']}" for b in o["banks"]))
            if path == "/api/admin/city" and r.status_code == 200:
                note(r.json().get("key_set") is True, "a city key is set", r.json().get("url", ""))
        r = c.get("/api/admin/ready", headers=admin)
        if r.status_code == 200:
            for check in r.json()["checks"]:
                note(check["ok"], "ready: " + check["what"], check["detail"])
        else:
            note(False, "admin readiness check", f"{r.status_code}")

    for bank in ("BCB", "NEON"):
        officer = sign_in(f"OFFICER_{bank}")
        if not officer:
            continue
        for path in ("/api/portal/cases", "/api/portal/freezes", "/api/portal/notices", "/api/portal/documents", "/api/portal/corrections"):
            r = c.get(path, headers=officer)
            note(r.status_code == 200, f"{bank} officer {path}", f"{r.status_code}")
        r = c.get("/api/admin/overview", headers=officer)
        note(r.status_code == 403, f"{bank} officer cannot open the admin API", f"{r.status_code}")
        foreign = next((x for x in cases if bank not in x["banks"]), None)
        if foreign:
            r = c.get(f"/api/portal/cases/{foreign['run_key']}/{foreign['case_id']}", headers=officer)
            note(r.status_code == 403, f"{bank} officer cannot open a case of other banks ({foreign['case_id']}, {'+'.join(foreign['banks'])})", f"{r.status_code}")
        mine = next((x for x in cases if bank in x["banks"]), None)
        if mine:
            r = c.get(f"/api/portal/cases/{mine['run_key']}/{mine['case_id']}", headers=officer)
            note(r.status_code == 200, f"{bank} officer can open a case of its own ({mine['case_id']})", f"{r.status_code}")

    r = c.get("/api/portal/cases")
    note(r.status_code == 401, "the portal API needs a sign-in", f"{r.status_code}")
    failed = [w for ok, w, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed" + (": FAILED " + "; ".join(failed) if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
