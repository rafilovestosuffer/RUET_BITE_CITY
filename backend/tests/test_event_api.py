"""Tests of the event API as someone meets it with a tool like Postman: the key, a broken body, an event we cannot store, the same event twice.

Run from the backend folder: ..\\.venv\\Scripts\\python.exe -m pytest -q
They use a throw-away SQLite file; no city and no model are needed.
"""
import asyncio
import json
import os
import tempfile

os.environ["DATABASE_URL"] = ""
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="goldenhour-test-"))

from app.api import events  # noqa: E402
from app.store import db  # noqa: E402

KEY = "key-of-this-test"


class _Request:
    def __init__(self, body: bytes, authorization: str | None):
        self._body, self.headers = body, ({"authorization": authorization} if authorization is not None else {})

    async def json(self):
        return json.loads(self._body)


def _send(monkeypatch, body, authorization: str | None = f"Bearer {KEY}"):
    """Status code and answer of POST /events; the work an accepted event would start is collected, not run."""
    started = []
    monkeypatch.setattr(events, "city_settings", lambda: ("http://city.test", KEY))
    monkeypatch.setattr(events.pipeline, "spawn", lambda job: (started.append(job), job.close()))
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    answer = asyncio.run(events.receive(_Request(raw, authorization)))
    return answer.status_code, json.loads(answer.body), len(started)


def test_a_wrong_or_missing_key_is_refused_and_the_word_bearer_may_be_in_any_case(monkeypatch):
    check = {"kind": "CONNECTION_CHECK"}
    assert _send(monkeypatch, check, "Bearer someone-else")[0] == 401
    assert _send(monkeypatch, check, None)[0] == 401
    assert _send(monkeypatch, check, "Bearer ")[0] == 401
    assert _send(monkeypatch, check, "Bearer k\u00e9y")[0] == 401          # a key with a letter outside ASCII is wrong, not a crash
    assert _send(monkeypatch, check)[:2] == (200, {"ok": True})
    assert _send(monkeypatch, check, f"bearer {KEY}")[0] == 200
    assert _send(monkeypatch, check, f"BEARER  {KEY} ")[0] == 200


def test_a_body_we_cannot_read_or_store_gets_400_and_starts_nothing(monkeypatch):
    before = db.row("SELECT COUNT(*) AS n FROM runs")["n"], db.row("SELECT COUNT(*) AS n FROM events")["n"]
    for body in (b'{"kind":', b"", b"hello", [1, 2], "text", {"run_id": "R-1", "n": 1}, {"kind": 7, "run_id": "R-1", "n": 1},
                 {"kind": "MESSAGE"}, {"kind": "MESSAGE", "run_id": "R-1"}, {"kind": "MESSAGE", "n": 1},
                 {"kind": "MESSAGE", "run_id": "R-1", "n": "abc"}, {"kind": "MESSAGE", "run_id": "R-1", "n": 1.5},
                 {"kind": "MESSAGE", "run_id": "R-1", "n": True}, {"kind": "MESSAGE", "run_id": ["x"], "n": 1},
                 {"kind": "MESSAGE", "run_id": "", "n": 1}, {"kind": "MESSAGE", "run_id": None, "n": None}):
        status, answer, started = _send(monkeypatch, body)
        assert status == 400 and answer["error"] in ("INVALID_JSON", "INVALID_BODY") and started == 0, body
    assert (db.row("SELECT COUNT(*) AS n FROM runs")["n"], db.row("SELECT COUNT(*) AS n FROM events")["n"]) == before    # and nothing was stored for any of them


def test_an_event_is_stored_once_and_answered_200_both_times(monkeypatch):
    event = {"kind": "RUN_STARTING", "run_id": "R-9001", "n": 1, "at": "2027-01-01T23:00:00+06:00"}
    assert _send(monkeypatch, event) == (200, {"ok": True, "new": True}, 1)
    assert _send(monkeypatch, event) == (200, {"ok": True, "new": False}, 0)
    assert _send(monkeypatch, {**event, "n": "2"})[0] == 200                  # a number sent as text is still a number
    run = db.row("SELECT run_key FROM runs WHERE run_id='R-9001'")
    assert db.row("SELECT COUNT(*) AS n FROM events WHERE run_key=?", (run["run_key"],))["n"] == 2


def test_money_leaving_an_account_with_a_freeze_says_that_the_frozen_amount_stays(monkeypatch):
    """Seen in the record of a full problem: 'OUT 33,242 Tk (CASH)' on an account with 41,779 Tk frozen read as if the frozen money had left."""
    from app.core import pipeline
    run_key = "t:R-9002:1"
    db.run("INSERT INTO runs (run_key, city, run_id, gen, status, starts_at, ends_at, spm, first_seen) VALUES (?,?,?,?,?,?,?,?,?)",
           (run_key, "t", "R-9002", 1, "RUNNING", "2027-01-01T23:00:00+06:00", "2027-01-02T00:15:00+06:00", 9, 0))
    for account, action in (("OH-1", "A-1"), ("OH-2", "A-2")):
        db.run("INSERT INTO actions (idem, run_key, case_id, type, body, purpose, created, status, action_id) VALUES (?,?,?,?,?,?,?,?,?)",
               (f"w-{account}", run_key, "K-1", "WATCH_ACCOUNT", db.dumps({"type": "WATCH_ACCOUNT", "account_id": account, "minutes": 30}),
                "test", db.now(), "DONE", action))
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, basis) VALUES (?,?,?,?,?,?,?,?,?)",
           (run_key, "FZ-1", "K-1", "OH-1", "OHB", 41779, "PERMANENT", "ACTIVE", "OH-M05"))

    async def later(run_key, case_id, **kwargs):
        return None

    monkeypatch.setattr(pipeline, "advance", later)
    for n, (account, action, direction) in enumerate((("OH-1", "A-1", "OUT"), ("OH-2", "A-2", "OUT"), ("OH-1", "A-1", "IN")), start=1):
        event = {"run_id": "R-9002", "n": n, "kind": "TRANSFER_SEEN", "at": "2027-01-02T00:02:00+06:00", "action_id": action, "account_id": account,
                 "transfer": {"ref": f"TX-{n}", "at": "2027-01-02T00:02:00+06:00", "dir": direction, "amount": 33242, "other_bank": "CASH", "other": "CASH", "memo": ""}}
        db.run("INSERT INTO events (run_key, n, kind, at, payload, digest, received) VALUES (?,?,?,?,?,?,?)",
               (run_key, n, "TRANSFER_SEEN", event["at"], db.dumps(event), f"d{n}", 0))
        asyncio.run(pipeline.handle(run_key, n))
    lines = {s["step"] + " " + s["result"][:3]: db.loads(s["reasons"], []) for s in db.rows("SELECT * FROM case_steps WHERE run_key=? ORDER BY id", (run_key,))}
    assert lines["Watched account OH-1 moved money OUT"][1] == "41,779 Tk on this account is frozen and stays: only money above that amount can leave."
    assert len(lines["Watched account OH-2 moved money OUT"]) == 1          # nothing is frozen there: the line says only that money left
    assert len(lines["Watched account OH-1 moved money IN "]) == 1
