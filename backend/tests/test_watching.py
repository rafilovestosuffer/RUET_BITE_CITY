"""Tests of account watching: a watch while a freeze request is still with the bank, renewal before a watch ends,
and one timeline line when two watches report the same transfer.

Run from the backend folder: ..\\.venv\\Scripts\\python.exe -m pytest -q
They use a throw-away SQLite file and a fake city, so no server, no city and no model are needed.
"""
import asyncio
import hashlib
import os
import tempfile

os.environ["DATABASE_URL"] = ""
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="goldenhour-test-"))

from app.core import engine, pipeline, records, rules  # noqa: E402
from app.core.records import load_case, new_case  # noqa: E402
from app.store import db  # noqa: E402

rules.load_prepared_cards()
START = "2027-01-01T23:00:00+06:00"


def _at(minute: int) -> str:
    return f"2027-01-01T23:{minute:02d}:00+06:00"


def _run(run_key: str) -> None:
    db.run("INSERT INTO runs (run_key, city, run_id, gen, status, starts_at, ends_at, spm, first_seen) VALUES (?,?,?,?,?,?,?,?,?)"
           " ON CONFLICT DO NOTHING", (run_key, "t", run_key.split(":")[1], 1, "RUNNING", START, "2027-01-02T00:20:00+06:00", 9, 0))


class City:
    """25,000 Tk stolen into a personal wallet; 20,223 Tk has already gone on to another bank, 4,777 Tk still rests."""

    def __init__(self):
        self.sent = []
        self.accounts = {
            "DW-5": {"account_id": "DW-5", "bank": "DOEL", "view": "FULL", "type": "PERSONAL", "opened": "2026-12-20", "balance": 4777,
                     "freezes": [], "sim_changed": None, "monthly": []},
            "NB-9": {"account_id": "NB-9", "bank": "NEON", "view": "FULL", "type": "PERSONAL", "opened": "2026-12-22", "balance": 20223,
                     "freezes": [], "sim_changed": None, "monthly": []}}
        self.transfers = {
            "DW-5": [{"ref": "TX-2", "at": _at(3), "dir": "OUT", "amount": 20223, "other_bank": "NEON", "other": "NB-9"},
                     {"ref": "TX-1", "at": _at(1), "dir": "IN", "amount": 25000, "other_bank": "BCB", "other": "BC-1"}],
            "NB-9": [{"ref": "TX-2", "at": _at(3), "dir": "IN", "amount": 20223, "other_bank": "DOEL", "other": "DW-5"}]}

    async def account(self, run_id, account_id):
        return self.accounts[account_id]

    async def account_transfers(self, run_id, account_id, since=None):
        return self.transfers.get(account_id, [])

    async def transfer(self, run_id, ref):
        return None

    async def start_action(self, run_id, case_id, body, idem):
        self.sent.append(body)
        return {"action_id": f"A-{100 + len(self.sent)}", "ready_at": _at(12)}

    def watches(self, account):
        return [b for b in self.sent if b["type"] == "WATCH_ACCOUNT" and b["account_id"] == account]


def _theft(run_key: str) -> None:
    _run(run_key)
    new_case(run_key, "K-1", "THEFT", "BCB", "C-1", {
        "language": "en", "caller_owns": True, "story": "TRICKED", "stories": ["TRICKED"],
        "asked": {"HOW_IT_HAPPENED": "AVAILABLE"},
        "transfers": {"TX-1": {"ref": "TX-1", "amount": 25000, "at": _at(1), "from_account": "BC-1", "from_bank": "BCB",
                               "to_account": "DW-5", "to_bank": "DOEL"}}}, "")


def _pending_freeze(run_key: str, account: str, amount: int) -> None:
    """A freeze request for the whole resting amount that the bank has not answered yet."""
    db.run("INSERT INTO actions (idem, run_key, case_id, type, body, purpose, created, status, action_id) VALUES (?,?,?,?,?,?,?,?,?)",
           (hashlib.sha1(f"{run_key}:K-1:freeze:{account}:0".encode()).hexdigest(), run_key, "K-1", "REQUEST_FREEZE",
            db.dumps({"type": "REQUEST_FREEZE", "account_id": account, "amount": amount, "basis": "DW-M05", "evidence": ["TX-1"],
                      "_key": f"freeze:{account}:0"}), "test", db.now(), "SENT", "A-1"))


def _play(city: City, steps) -> None:
    real, real_now = engine.city, engine.city_now
    engine.city = city
    try:
        asyncio.run(steps())
    finally:
        engine.city, engine.city_now = real, real_now


def test_an_account_is_watched_while_its_freeze_request_is_still_with_the_bank():
    """Seen in a run at judging speed: the bank took 6 city minutes to answer, 355 Tk left in that time, and nothing told us."""
    run_key, city = "t:R-470:1", City()
    _theft(run_key)
    _pending_freeze(run_key, "DW-5", 4777)

    async def steps():
        engine.city_now = lambda run_key: _at(6)
        await engine.advance(run_key, "K-1")

    _play(city, steps)
    assert len(city.watches("DW-5")) == 1                       # the request covers the money on paper, but the bank holds nothing yet
    assert not [b for b in city.sent if b["type"] == "REQUEST_FREEZE" and b["account_id"] == "DW-5"]     # and no second request
    assert load_case(run_key, "K-1")["state"]["watches"]["DW-5"]["n"] == 1


def test_a_watch_is_renewed_before_it_ends_by_the_banks_own_end_time_and_not_once_the_money_is_held():
    run_key, city = "t:R-471:1", City()
    _theft(run_key)
    _pending_freeze(run_key, "DW-5", 4777)

    async def steps():
        engine.city_now = lambda run_key: _at(6)
        await engine.advance(run_key, "K-1")
        first = db.row("SELECT action_id FROM actions WHERE run_key=? AND type='WATCH_ACCOUNT' AND body LIKE ?", (run_key, '%"DW-5"%'))
        await engine.apply_result(run_key, first["action_id"], {"account_id": "DW-5", "ends_at": _at(37)})
        assert load_case(run_key, "K-1")["state"]["watches"]["DW-5"]["until"] == _at(37)      # the bank's time, not our estimate
        engine.city_now = lambda run_key: _at(20)
        await engine.advance(run_key, "K-1")
        assert len(city.watches("DW-5")) == 1                   # 17 minutes left: nothing to do
        engine.city_now = lambda run_key: _at(33)
        await engine.advance(run_key, "K-1")
        assert len(city.watches("DW-5")) == 2                   # 4 minutes left: the next watch starts while the first still runs
        await engine.advance(run_key, "K-1")
        assert len(city.watches("DW-5")) == 2                   # and is not started twice
        second = db.row("SELECT action_id FROM actions WHERE run_key=? AND body LIKE ?", (run_key, '%watch:DW-5:1%'))
        await engine.apply_result(run_key, second["action_id"], {"account_id": "DW-5", "ends_at": "2027-01-02T00:04:00+06:00"})
        # an answer for the first watch that comes late (read again from the city) must not pull the end time back
        db.run("UPDATE actions SET status='SENT' WHERE run_key=? AND action_id=?", (run_key, first["action_id"]))
        await engine.apply_result(run_key, first["action_id"], {"account_id": "DW-5", "ends_at": _at(37)})
        assert load_case(run_key, "K-1")["state"]["watches"]["DW-5"]["until"] == "2027-01-02T00:04:00+06:00"
        # the bank now holds the money: the account is no longer watched again
        db.run("UPDATE actions SET status='DONE' WHERE run_key=? AND type='REQUEST_FREEZE'", (run_key,))
        db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence) VALUES (?,?,?,?,?,?,?,?,?)",
               (run_key, "FZ-1", "K-1", "DW-5", "DOEL", 4777, "PERMANENT", "ACTIVE", db.dumps(["TX-1"])))
        engine.city_now = lambda run_key: "2027-01-02T00:02:00+06:00"
        await engine.advance(run_key, "K-1")
        assert len(city.watches("DW-5")) == 2

    _play(city, steps)
    lines = [s["step"] for s in db.rows("SELECT step FROM case_steps WHERE run_key=? AND step LIKE 'Watching DW-5%' ORDER BY id", (run_key,))]
    assert lines == ["Watching DW-5", "Watching DW-5 (renewed)"]           # each watch is on the record once


def test_no_watch_is_renewed_past_the_end_of_the_night_and_none_is_started_in_its_last_minutes():
    run_key, city = "t:R-473:1", City()          # the night ends at 00:20
    _theft(run_key)
    _pending_freeze(run_key, "DW-5", 4777)

    async def steps():
        engine.city_now = lambda run_key: "2027-01-01T23:50:00+06:00"
        await engine.advance(run_key, "K-1")
        first = db.row("SELECT action_id FROM actions WHERE run_key=? AND type='WATCH_ACCOUNT' AND body LIKE ?", (run_key, '%"DW-5"%'))
        await engine.apply_result(run_key, first["action_id"], {"account_id": "DW-5", "ends_at": "2027-01-02T00:21:00+06:00"})
        engine.city_now = lambda run_key: "2027-01-02T00:17:00+06:00"      # 4 minutes before the watch ends, 3 before the night does
        await engine.advance(run_key, "K-1")
        assert len(city.watches("DW-5")) == 1                   # the watch already lasts to the end: no second one
        # a watch that ends before the night does is not replaced in the last two minutes either
        state = load_case(run_key, "K-1")
        state["state"]["watches"]["DW-5"]["until"] = "2027-01-02T00:19:30+06:00"
        records.save_case(state)
        engine.city_now = lambda run_key: "2027-01-02T00:18:30+06:00"
        await engine.advance(run_key, "K-1")
        engine.city_now = lambda run_key: "2027-01-02T00:25:00+06:00"      # and nothing after the night is over
        await engine.advance(run_key, "K-1")
        assert len(city.watches("DW-5")) == 1

    _play(city, steps)


def test_one_transfer_told_by_two_watches_on_the_same_account_is_one_line_in_the_record():
    run_key = "t:R-472:1"
    _theft(run_key)
    for n, action in enumerate(("A-5", "A-9")):      # the first watch and its renewal overlap for a few minutes
        db.run("INSERT INTO actions (idem, run_key, case_id, type, body, purpose, created, status, action_id) VALUES (?,?,?,?,?,?,?,?,?)",
               (f"w{n}-{run_key}", run_key, "K-1", "WATCH_ACCOUNT", db.dumps({"type": "WATCH_ACCOUNT", "account_id": "DW-5", "minutes": 30}),
                "test", db.now(), "DONE", action))
    moved = {"ref": "TX-7", "at": _at(34), "dir": "OUT", "amount": 355, "other_bank": "NEON", "other": "NB-9", "memo": ""}
    advanced = []

    async def steps():
        for n, action in ((1, "A-5"), (2, "A-9")):
            event = {"run_id": "R-472", "n": n, "kind": "TRANSFER_SEEN", "at": _at(34), "action_id": action, "account_id": "DW-5", "transfer": moved}
            db.run("INSERT INTO events (run_key, n, kind, at, payload, digest, received) VALUES (?,?,?,?,?,?,?)",
                   (run_key, n, "TRANSFER_SEEN", event["at"], db.dumps(event), f"d{n}", 0))
            await pipeline.handle(run_key, n)

    async def note(run_key, case_id, **kwargs):
        advanced.append(case_id)

    real = pipeline.advance
    pipeline.advance = note
    try:
        asyncio.run(steps())
    finally:
        pipeline.advance = real
    assert len(db.rows("SELECT id FROM case_steps WHERE run_key=? AND step LIKE 'Watched account DW-5 moved money'", (run_key,))) == 1
    assert advanced == ["K-1", "K-1"]                            # the case is looked at again both times; that changes nothing twice
    assert [e["status"] for e in db.rows("SELECT status FROM events WHERE run_key=? ORDER BY n", (run_key,))] == ["done", "done"]


def test_the_reply_language_follows_the_letters_the_caller_wrote_in():
    """Seen in the records: one Banglish message was labelled "bn" by the model in 3 runs of 8, so the reply changed script."""
    from app.core import understand

    async def says_bn(*args, **kwargs):
        return {"intent": "THEFT_REPORT", "language": "bn", "transfer_refs": []}

    async def says_en(*args, **kwargs):
        return {"intent": "THEFT_REPORT", "language": "en", "transfer_refs": []}

    real = understand.ask_json
    try:
        understand.ask_json = says_bn
        latin = asyncio.run(understand.read_message("sir ami rickshaw chalai. 12 hajar pathaisi, ekhon number bondho", {}))
        understand.ask_json = says_en
        bangla = asyncio.run(understand.read_message("আমার একাউন্ট থেকে ৮৫ হাজার টাকা চলে গেছে TX-1234567", {}))
        english = asyncio.run(understand.read_message("18,500 taka has been stolen from my account", {}))
    finally:
        understand.ask_json = real
    assert latin["language"] == "banglish" and bangla["language"] == "bn" and english["language"] == "en"
