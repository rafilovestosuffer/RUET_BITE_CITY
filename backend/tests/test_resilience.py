"""Tests of what happens when things go wrong: a bank that is down, a lost result, a failed event, two callers at once,
a model that does not answer.

Run from the backend folder: ..\\.venv\\Scripts\\python.exe -m pytest -q
They use a throw-away SQLite file and a fake city, so no server, no city and no model are needed.
"""
import asyncio
import os
import tempfile

os.environ["DATABASE_URL"] = ""
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="goldenhour-test-"))

from app.city.client import CityError  # noqa: E402
from app.core import engine, outbox, pipeline  # noqa: E402
from app.core.records import new_case  # noqa: E402
from app.llm import gateway  # noqa: E402
from app.store import db  # noqa: E402

START = "2027-01-01T23:00:00+06:00"


def _run(run_key: str) -> None:
    """A running problem whose clock stands at its start, an hour before its end."""
    db.run("INSERT INTO runs (run_key, city, run_id, gen, status, starts_at, ends_at, spm, first_seen) VALUES (?,?,?,?,?,?,?,?,?)"
           " ON CONFLICT DO NOTHING", (run_key, "t", run_key.split(":")[1], 1, "RUNNING", START, "2027-01-02T00:00:00+06:00", 9, 0))


class Bank:
    """A city whose bank fails `down` times before it takes a request."""

    def __init__(self, down: int, status: int = 503, code: str = "BANK_UNAVAILABLE"):
        self.down, self.status, self.code, self.calls = down, status, code, []

    async def account(self, run_id, account_id):
        return None

    async def start_action(self, run_id, case_id, body, idem):
        self.calls.append((idem, db.dumps(body)))
        if len(self.calls) <= self.down:
            raise CityError(self.status, self.code, "down")
        return {"action_id": "A-7", "ready_at": "2027-01-01T23:06:00+06:00"}


def test_a_down_bank_gets_the_stored_request_again_until_it_answers_and_only_once():
    """The path the engine alone never takes: the freeze request that failed is sent again by the outbox."""
    run_key = "t:R-50:1"
    _run(run_key)
    case = new_case(run_key, "K-1", "THEFT", "OHB", "C-1", {}, "")
    bank = Bank(down=3)
    body = {"account_id": "OH-1", "amount": 5000, "basis": "OH-M05", "evidence": ["TX-1", "OH-1"]}

    async def play():
        assert await engine.issue(case, "REQUEST_FREEZE", body, "freeze:OH-1:0", "test", ["OHB"]) is False
        db.run("UPDATE actions SET created=created-10 WHERE run_key=?", (run_key,))     # older than the 2 s guard
        first = await outbox.deliver(run_key)           # still down: kept, with a pause before the next attempt
        paused = await outbox.deliver(run_key)          # inside the pause: the bank is not asked again
        calls_while_paused = len(bank.calls)
        outbox._not_before.clear()
        second = await outbox.deliver(run_key)          # still down
        outbox._not_before.clear()
        third = await outbox.deliver(run_key)           # the bank is back
        again = await outbox.deliver(run_key)           # nothing left to send
        return first, paused, calls_while_paused, second, third, again

    real_engine, real_outbox = engine.city, outbox.city
    engine.city = outbox.city = bank
    try:
        first, paused, calls_while_paused, second, third, again = asyncio.run(play())
    finally:
        engine.city, outbox.city = real_engine, real_outbox
    assert (first, paused, second, third, again) == ([], [], [], ["K-1"], [])
    assert calls_while_paused == 2 and len(bank.calls) == 4
    assert len({idem for idem, _ in bank.calls}) == 1           # one key for every attempt
    assert len({sent for _, sent in bank.calls}) == 1           # and the same request body (no KEY_REUSED)
    row = db.row("SELECT status, action_id, tries FROM actions WHERE run_key=?", (run_key,))
    assert (row["status"], row["action_id"], row["tries"]) == ("SENT", "A-7", 3)
    note = db.row("SELECT handled FROM failures WHERE run_key=? AND what='bank did not answer'", (run_key,))
    assert note and "delivered on attempt 4" in note["handled"]


def test_a_request_the_city_refuses_for_good_is_not_sent_again():
    run_key = "t:R-51:1"
    _run(run_key)
    new_case(run_key, "K-1", "THEFT", "OHB", "C-1", {}, "")
    db.run("INSERT INTO actions (idem, run_key, case_id, type, body, purpose, status, created) VALUES (?,?,?,?,?,?,?,?)",
           ("key-51", run_key, "K-1", "REQUEST_FREEZE", db.dumps({"type": "REQUEST_FREEZE", "account_id": "OH-1", "amount": 1, "_key": "k"}), "test", "RETRY", 0))
    bank = Bank(down=9, status=409, code="KEY_REUSED")
    real, outbox.city = outbox.city, bank
    try:
        asyncio.run(outbox.deliver(run_key))
        asyncio.run(outbox.deliver(run_key))
    finally:
        outbox.city = real
    assert len(bank.calls) == 1
    assert db.row("SELECT status FROM actions WHERE idem='key-51'")["status"] == "FAILED"
    assert outbox.transient(CityError(502, "HTTP_ERROR")) and outbox.transient(CityError(0, "NETWORK")) and not outbox.transient(CityError(409, "KEY_REUSED"))


def test_a_result_that_never_arrived_is_read_from_the_city_and_applied():
    run_key = "t:R-52:1"
    _run(run_key)
    new_case(run_key, "K-1", "THEFT", "NEON", "C-1", {}, "")
    body = {"type": "REQUEST_FREEZE", "account_id": "NB-9", "amount": 7000, "basis": "NB-M03", "evidence": ["TX-9", "NB-9"], "_key": "freeze:NB-9:0"}
    db.run("INSERT INTO actions (idem, run_key, case_id, type, body, purpose, status, action_id, ready_at, created) VALUES (?,?,?,?,?,?,?,?,?,?)",
           ("key-52", run_key, "K-1", "REQUEST_FREEZE", db.dumps(body), "test", "SENT", "A-52", "2027-01-01T22:55:00+06:00", 0))   # due 5 city minutes ago

    class City:
        asked = 0

        async def action(self, run_id, action_id):
            City.asked += 1
            return {"action_id": action_id, "type": "REQUEST_FREEZE", "result": {"status": "ACCEPTED", "freeze_id": "FZ-52", "kind": "PERMANENT"}}

    real, outbox.city = outbox.city, City()
    try:
        cases = asyncio.run(outbox.reconcile(run_key))
        asyncio.run(outbox.reconcile(run_key))          # done: the city is not asked again
    finally:
        outbox.city = real
    assert cases == ["K-1"] and City.asked == 1
    assert db.row("SELECT status FROM actions WHERE idem='key-52'")["status"] == "DONE"
    freeze = db.row("SELECT account_id, amount, kind, status FROM freezes WHERE run_key=? AND freeze_id='FZ-52'", (run_key,))
    assert (freeze["account_id"], freeze["amount"], freeze["kind"], freeze["status"]) == ("NB-9", 7000, "PERMANENT", "ACTIVE")


def test_a_failed_event_of_any_kind_is_tried_again_a_few_times_then_left_for_the_operator():
    run_key = "t:R-53:1"
    _run(run_key)
    db.run("INSERT INTO events (run_key, n, kind, at, payload, digest, status, received) VALUES (?,?,?,?,?,?,?,?)",
           (run_key, 4, "MESSAGE", START, "{}", "d", "error", 0))
    handled: list[int] = []

    async def failing_handle(key, n):
        handled.append(n)
        db.run("UPDATE events SET status='error' WHERE run_key=? AND n=?", (key, n))

    async def play():
        for _ in range(8):
            pipeline._retry_failed_events(run_key)
            await asyncio.sleep(0.01)

    real_handle, real_pauses = pipeline.handle, pipeline.RETRY_AFTER
    pipeline.handle, pipeline.RETRY_AFTER = failing_handle, (0, 0, 0)
    try:
        asyncio.run(play())
    finally:
        pipeline.handle, pipeline.RETRY_AFTER = real_handle, real_pauses
    assert handled == [4, 4, 4]                                  # a customer's message is retried, and not for ever
    assert db.row("SELECT status FROM events WHERE run_key=? AND n=4", (run_key,))["status"] == "error"


def test_two_people_writing_about_the_same_theft_at_the_same_moment_make_one_case():
    run_key = "t:R-54:1"
    _run(run_key)

    class City:
        opened, added = 0, 0

        async def open_case(self, run_id, message_ids):
            City.opened += 1
            await asyncio.sleep(0.05)       # the other message is read meanwhile
            return f"K-{City.opened}"

        async def add_message(self, run_id, case_id, message_id):
            City.added += 1
            return {}

    async def no_advance(*args, **kwargs):
        return None

    def message(message_id: str, customer: str) -> dict:
        return {"run_id": "R-54", "id": message_id, "bank": "BCB", "text": "amar taka chole gese", "transfer_ref": "TX-5400001",
                "attachments": [], "at": START, "customer": {"id": customer, "name": customer, "accounts": ["BC-1"] if customer == "C-1" else []}}

    read = {"language": "banglish", "story": "UNAUTHORISED", "amount": 85000, "summary": "theft"}

    async def play():
        return await asyncio.gather(pipeline.theft_intake(run_key, message("MSG-1", "C-1"), read, ["TX-5400001"]),
                                    pipeline.theft_intake(run_key, message("MSG-2", "C-2"), read, ["TX-5400001"]))

    real_city, real_advance = pipeline.city, pipeline.advance
    pipeline.city, pipeline.advance = City(), no_advance
    try:
        results = asyncio.run(play())
    finally:
        pipeline.city, pipeline.advance = real_city, real_advance
    assert results == ["case", "added"]
    assert (City.opened, City.added) == (1, 1)
    assert db.row("SELECT COUNT(*) AS c FROM cases WHERE run_key=?", (run_key,))["c"] == 1


def test_after_three_calls_without_an_answer_the_model_is_skipped_for_a_while():
    class Dead:
        posts = 0

        async def post(self, *args, **kwargs):
            Dead.posts += 1
            raise OSError("provider unreachable")

    schema = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
    saved = (gateway._http, gateway.OPENROUTER_API_KEY, gateway._failed_in_a_row, gateway._skip_until)
    gateway._http, gateway.OPENROUTER_API_KEY, gateway._failed_in_a_row, gateway._skip_until = Dead(), "test-key", 0, 0.0

    async def play():
        return [await gateway.ask_json("read_message", "system", f"message {i}", schema, ctx={"run_key": "t:R-55:1"}) for i in range(5)]

    try:
        answers = asyncio.run(play())
        opened = gateway.breaker_open()
    finally:
        gateway._http, gateway.OPENROUTER_API_KEY, gateway._failed_in_a_row, gateway._skip_until = saved
    assert answers == [None] * 5                 # every caller falls back to the keyword reader
    assert Dead.posts == 6 and opened            # three calls tried both models; the next two did not wait at all
    assert db.row("SELECT handled FROM failures WHERE run_key='t:R-55:1' AND what='no model answered'")["handled"].startswith("keyword reader")


def test_with_no_model_a_theft_report_is_still_read_opened_and_its_answer_taken_in():
    """The model outage drill: the keyword reader must give the pipeline everything it needs, and the record says so."""
    run_key = "t:R-56:1"
    _run(run_key)

    class City:
        async def open_case(self, run_id, message_ids):
            return "K-1"

    async def no_advance(*args, **kwargs):
        return None

    message = {"run_id": "R-56", "id": "MSG-56", "bank": "NEON", "text": "amar account theke 20000 taka churi hoise, TX-5600001 dekhen",
               "transfer_ref": None, "attachments": [], "at": START, "customer": {"id": "C-56", "name": "Test Caller", "accounts": ["NB-56"]}}

    async def play():
        await pipeline.on_message(run_key, message)
        case = pipeline.load_case(run_key, "K-1")
        await engine.take_in_answer(case, "HOW_IT_HAPPENED", {"status": "AVAILABLE", "evidence_id": "ST-56", "text": "ami kono taka pathai nai, keu niye gese"})
        return case

    real_city, real_advance = pipeline.city, pipeline.advance
    pipeline.city, pipeline.advance = City(), no_advance
    gateway.skip_for(30)
    try:
        case = asyncio.run(play())
    finally:
        pipeline.city, pipeline.advance, gateway._skip_until = real_city, real_advance, 0.0
    stored = db.row("SELECT handled, case_id, understanding FROM messages WHERE run_key=? AND message_id='MSG-56'", (run_key,))
    assert (stored["handled"], stored["case_id"]) == ("case", "K-1")
    read = db.loads(stored["understanding"], {})
    assert read["intent"] == "THEFT_REPORT" and read["transfer_refs"] == ["TX-5600001"] and read["by"] == "rules"
    step = db.row("SELECT unsure FROM case_steps WHERE run_key=? AND message_id='MSG-56' AND step='Read the message'", (run_key,))
    assert "keyword rules" in step["unsure"]                       # honesty: the record says no model read it
    assert [s["id"] for s in case["state"]["statements"]] == ["ST-56"]


def test_two_runs_at_once_each_get_their_own_request_rate():
    """The city allows 10 requests a second for each run: a busy run must not make the other one wait."""
    import time

    from app.city.client import MAX_PER_SECOND, City

    async def play():
        city = City()
        began = time.monotonic()
        for _ in range(5):
            await city._wait_turn("/runs/R-1/accounts/BC-1")       # a busy run: five requests in a row
        busy = time.monotonic() - began
        began = time.monotonic()
        await city._wait_turn("/runs/R-2/accounts/BC-2?from=x")    # the other run's first request
        return busy, time.monotonic() - began

    busy, other = asyncio.run(play())
    assert busy >= 4 / MAX_PER_SECOND - 0.05      # the busy run is held to its rate
    assert other < 0.05                           # the other run does not wait for it


def test_an_old_event_never_moves_the_city_clock_back():
    """A re-sent or late-fetched event carries an old time; it must not delay the closing sweep."""
    from datetime import datetime

    from app.core import records

    run_key = "t:R-57:1"
    _run(run_key)
    minutes = lambda: (datetime.fromisoformat(records.city_now(run_key)) - datetime.fromisoformat(START)).total_seconds() / 60  # noqa: E731
    records.note_city_time(run_key, "2027-01-01T23:50:00+06:00")
    assert 49.9 <= minutes() <= 50.5
    records.note_city_time(run_key, "2027-01-01T23:20:00+06:00")          # an event that happened half an hour earlier
    assert 49.9 <= minutes() <= 50.5                                       # the clock stays where it was
    records.note_city_time(run_key, "2027-01-01T23:52:00+06:00")          # a newer one moves it on
    assert 51.9 <= minutes() <= 52.5
    records.note_city_time(run_key, "2027-01-01T23:45:00+06:00", exact=True)   # the city's own answer always counts
    assert 44.9 <= minutes() <= 45.5
    records._clock.pop(run_key, None)


def test_a_request_of_a_case_that_is_already_closed_is_withdrawn_not_sent():
    run_key = "t:R-58:1"
    _run(run_key)
    new_case(run_key, "K-1", "THEFT", "DOEL", "C-1", {}, "")
    db.run("UPDATE cases SET status='CLOSED', outcome='REJECTED' WHERE run_key=? AND case_id='K-1'", (run_key,))
    for idem, kind, key in (("key-58a", "REQUEST_FREEZE", "freeze:DW-1:0"), ("key-58b", "RELEASE_FREEZE", "undo:FZ-9")):
        db.run("INSERT INTO actions (idem, run_key, case_id, type, body, purpose, status, created) VALUES (?,?,?,?,?,?,?,?)",
               (idem, run_key, "K-1", kind, db.dumps({"type": kind, "account_id": "DW-1", "amount": 100, "_key": key}), "test", "RETRY", 0))
    bank = Bank(down=0)
    real, outbox.city = outbox.city, bank
    try:
        delivered = asyncio.run(outbox.deliver(run_key))
    finally:
        outbox.city = real
    assert delivered == ["K-1"] and [idem for idem, _ in bank.calls] == ["key-58b"]     # only the lifting of our own freeze goes out
    row = db.row("SELECT status, error FROM actions WHERE idem='key-58a'")
    assert (row["status"], row["error"]) == ("FAILED", "WITHDRAWN")


def test_drills_run_on_a_local_test_runner_and_need_a_switch_anywhere_else():
    from app.city import client

    real = client.city_settings
    try:
        client.city_settings = lambda: ("http://localhost:12027", "k")
        assert client.city_is_local() and client.drills_allowed()
        client.city_settings = lambda: ("https://evaluator.example.org", "k")
        db.set_setting("drills_on_this_city", "")
        assert not client.city_is_local() and not client.drills_allowed()
        db.set_setting("drills_on_this_city", client.city_tag())           # allowed on purpose, for this city only
        assert client.drills_allowed()
        client.city_settings = lambda: ("https://another-city.example.org", "k")
        assert not client.drills_allowed()                                 # a new connection starts forbidden again
    finally:
        client.city_settings = real
        db.set_setting("drills_on_this_city", "")


def test_when_one_request_gets_through_everything_else_waiting_for_that_bank_follows_at_once():
    """Seen on the deployed service (R-121): the watch was delivered, and the freeze waited another minute in its own pause."""
    run_key = "t:R-480:1"
    _run(run_key)
    case = new_case(run_key, "K-1", "THEFT", "DOEL", "C-1", {}, "")
    bank = Bank(down=2)

    async def play():
        await engine.issue(case, "REQUEST_FREEZE", {"account_id": "DW-1", "amount": 5000, "basis": "DW-C11", "evidence": ["TX-1"]}, "freeze:DW-1:0", "x", ["DOEL"])
        await engine.issue(case, "WATCH_ACCOUNT", {"account_id": "DW-1", "minutes": 30}, "watch:DW-1:0", "x", ["DOEL"])
        db.run("UPDATE actions SET created=created-10 WHERE run_key=?", (run_key,))
        freeze = db.row("SELECT idem FROM actions WHERE run_key=? AND type='REQUEST_FREEZE'", (run_key,))["idem"]
        outbox._not_before[freeze] = outbox.time.time() + 60        # it has failed before and would wait a minute more
        await outbox.deliver(run_key)           # the bank is back: the watch goes out
        await outbox.deliver(run_key)           # and the freeze does not wait for the end of its own pause

    real_engine, real_outbox = engine.city, outbox.city
    engine.city = outbox.city = bank
    try:
        asyncio.run(play())
    finally:
        engine.city, outbox.city = real_engine, real_outbox
    assert {r["type"]: r["status"] for r in db.rows("SELECT type, status FROM actions WHERE run_key=?", (run_key,))} == {"REQUEST_FREEZE": "SENT", "WATCH_ACCOUNT": "SENT"}
