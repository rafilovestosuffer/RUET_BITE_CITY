"""Tests of a theft report that names no transfer and no amount ("there is some unwanted transaction from my account"):
the caller's own records are searched at once, and what is found is confirmed, corrected or dropped by their answer.

Run from the backend folder: ..\\.venv\\Scripts\\python.exe -m pytest -q
They use a throw-away SQLite file and a fake city, so no server, no city and no model are needed.
"""
import asyncio
import os
import tempfile

os.environ["DATABASE_URL"] = ""
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="goldenhour-test-"))

import pytest  # noqa: E402

from app.core import engine, rules  # noqa: E402
from app.core.records import load_case, new_case, save_case  # noqa: E402
from app.core.understand import fallback_message  # noqa: E402
from app.store import db  # noqa: E402

rules.load_prepared_cards()


def _at(minute: int, hour: int = 23) -> str:
    return f"2027-01-01T{hour:02d}:{minute:02d}:00+06:00"


class City:
    """The caller BC-1 paid DW-5 25,000 Tk at 23:01 and, earlier, the people in `also`. DW-5 is a new account when `mule`."""

    def __init__(self, mule: bool, also: tuple = (), shop: bool = False):
        self.sent, self.closed = [], []
        person = {"bank": "DOEL", "view": "FULL", "type": "PERSONAL", "freezes": [], "sim_changed": None, "monthly": []}
        self.accounts = {"DW-5": {**person, "account_id": "DW-5", "opened": "2026-12-20" if mule else "2024-01-05", "balance": 4777 if mule else 25000},
                         "DW-6": {**person, "account_id": "DW-6", "opened": "2024-03-05", "balance": 9000},
                         "NB-9": {**person, "account_id": "NB-9", "bank": "NEON", "opened": "2026-12-22", "balance": 20223}}
        if shop:
            self.accounts["DW-5"].update(type="BUSINESS", opened="2018-01-05")
        pay = [("TX-1001", _at(1), 25000, "DW-5"), *also]
        self.all = {ref: {"ref": ref, "at": at, "amount": amount, "from_account": "BC-1", "from_bank": "BCB", "to_account": to, "to_bank": "DOEL"}
                    for ref, at, amount, to in pay}
        self.transfers = {"BC-1": sorted(({"ref": r, "at": at, "dir": "OUT", "amount": a, "other_bank": "DOEL", "other": to} for r, at, a, to in pay),
                                         key=lambda t: t["at"], reverse=True)}
        for ref, at, amount, to in pay:
            self.transfers.setdefault(to, []).append({"ref": ref, "at": at, "dir": "IN", "amount": amount, "other_bank": "BCB", "other": "BC-1"})
        if mule:
            onward = {"ref": "TX-2002", "at": _at(3), "amount": 20223}
            self.transfers["DW-5"].insert(0, {**onward, "dir": "OUT", "other_bank": "NEON", "other": "NB-9"})
            self.transfers["NB-9"] = [{**onward, "dir": "IN", "other_bank": "DOEL", "other": "DW-5"}]

    async def account(self, run_id, account_id):
        return self.accounts.get(account_id)

    async def account_transfers(self, run_id, account_id, since=None):
        return self.transfers.get(account_id, [])

    async def transfer(self, run_id, ref):
        return self.all.get(ref)

    async def start_action(self, run_id, case_id, body, idem):
        self.sent.append(body)
        return {"action_id": f"A-{len(self.sent)}", "ready_at": _at(12)}

    async def close_case(self, run_id, case_id, outcome, *rest):
        self.closed.append((case_id, outcome))

    def of(self, kind, account=None):
        return [b for b in self.sent if b["type"] == kind and (account is None or b.get("account_id") == account)]


def _report(run_key: str, case_id: str = "K-1", **state) -> None:
    db.run("INSERT INTO runs (run_key, city, run_id, gen, status, starts_at, ends_at, spm, first_seen) VALUES (?,?,?,?,?,?,?,?,?)"
           " ON CONFLICT DO NOTHING", (run_key, "t", run_key.split(":")[1], 1, "RUNNING", _at(0), "2027-01-02T00:20:00+06:00", 9, 0))
    new_case(run_key, case_id, "THEFT", "BCB", "C-1", {
        "language": "en", "story": "UNAUTHORISED", "stories": ["UNAUTHORISED"], "claimed_refs": [], "claimed_amount": 0, "claimed_count": 0,
        "caller_accounts": ["BC-1"], "messages": ["MSG-1"], "stolen": 0, "leads": [], **state}, "")


def _play(city: City, run_key: str, *answers: dict, case_id: str = "K-1") -> dict:
    """Advance the case once, then once more after each change of its state (an answer of the caller)."""
    real, real_now = engine.city, engine.city_now

    async def steps():
        await engine.advance(run_key, case_id)
        for answer in answers:
            case = load_case(run_key, case_id)
            case["state"].setdefault("asked", {}).update(answer.pop("asked", {}))
            case["state"].update(answer)
            save_case(case)
            await engine.advance(run_key, case_id)

    engine.city, engine.city_now = city, lambda run_key: _at(8)
    try:
        asyncio.run(steps())
    finally:
        engine.city, engine.city_now = real, real_now
    return load_case(run_key, case_id)


def test_a_suspect_receiver_is_frozen_at_once_although_the_caller_named_nothing():
    city = City(mule=True)
    _report("t:R-80:1")
    case = _play(city, "t:R-80:1")
    assert list(case["state"]["transfers"]) == ["TX-1001"] and case["state"]["found_refs"] == ["TX-1001"]
    assert city.of("REQUEST_FREEZE", "DW-5")[0]["amount"] == 4777       # the stolen money still there, nothing more
    assert [b["info"] for b in city.of("ASK_CALLER")][0] == "TRANSACTION_ID"      # asked beside the work, not before it


def test_a_receiver_without_two_signs_is_watched_first_and_frozen_when_the_caller_confirms():
    city = City(mule=False)
    _report("t:R-81:1")
    _play(city, "t:R-81:1")
    assert city.of("WATCH_ACCOUNT", "DW-5") and not city.of("REQUEST_FREEZE")
    case = _play(city, "t:R-81:1", {"claimed_refs": ["TX-1001"], "asked": {"TRANSACTION_ID": "AVAILABLE"}})
    assert case["state"]["found_confirmed"] == "The caller named the same payment."
    assert city.of("REQUEST_FREEZE", "DW-5")[0]["amount"] == 25000


def test_a_rounded_amount_confirms_and_a_caller_with_no_details_is_believed_only_with_a_statement():
    city = City(mule=False)
    _report("t:R-82:1")
    assert _play(city, "t:R-82:1", {"claimed_amount": 24500})["state"]["found_confirmed"] and city.of("REQUEST_FREEZE")
    city = City(mule=False)
    _report("t:R-83:1")
    nothing = {"asked": {"TRANSACTION_ID": "NONE", "AMOUNT_AND_TIME": "NONE"}}
    assert "found_confirmed" not in _play(city, "t:R-83:1", nothing)["state"] and not city.of("REQUEST_FREEZE")
    told = {"statements": [{"id": "S-1", "info": "HOW_IT_HAPPENED", "read": {"story": "UNAUTHORISED"}}]}
    assert _play(city, "t:R-83:1", told)["state"]["found_confirmed"] and city.of("REQUEST_FREEZE")


def test_a_freeze_for_the_wrong_payment_is_lifted_when_the_caller_names_another_one():
    run_key, city = "t:R-84:1", City(mule=True, also=(("TX-900", _at(0, 15), 9000, "DW-6"),))
    _report(run_key)
    _play(city, run_key)
    assert city.of("REQUEST_FREEZE", "DW-5") and not city.of("REQUEST_FREEZE", "DW-6")      # eight hours apart: only the suspect one
    db.run("UPDATE actions SET status='DONE' WHERE run_key=?", (run_key,))
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence) VALUES (?,?,?,?,?,?,?,?,?)",
           (run_key, "FZ-1", "K-1", "DW-5", "DOEL", 4777, "PERMANENT", "ACTIVE", db.dumps(["TX-1001"])))
    case = _play(city, run_key, {"claimed_refs": ["TX-900"], "asked": {"TRANSACTION_ID": "AVAILABLE"}})
    assert list(case["state"]["transfers"]) == ["TX-900"] and case["status"] == "OPEN"
    assert [b["freeze_id"] for b in city.of("RELEASE_FREEZE")] == ["FZ-1"]
    assert engine._totals(case)[0] == 0                          # the wrong freeze is never counted as saved money


def test_an_honest_shop_and_a_known_receiver_are_never_taken_for_the_theft():
    city = City(mule=False, shop=True)
    _report("t:R-85:1")
    assert not _play(city, "t:R-85:1")["state"]["transfers"]
    known = City(mule=True, also=(("TX-800", _at(0, 9), 500, "DW-5"),))      # the caller has paid this account before
    _report("t:R-86:1")
    assert not _play(known, "t:R-86:1")["state"]["transfers"]
    assert not [b for c in (city, known) for b in c.sent if b["type"] in ("REQUEST_FREEZE", "WATCH_ACCOUNT")]


def test_someone_elses_report_and_a_payment_that_has_its_case_start_nothing_new():
    city = City(mule=True)
    _report("t:R-87:1", speaks_for_someone_else=True)
    assert not _play(city, "t:R-87:1")["state"]["transfers"]
    city = City(mule=True)
    _report("t:R-88:1", transfers={"TX-1001": city.all["TX-1001"]})
    _report("t:R-88:1", case_id="K-2")
    assert _play(city, "t:R-88:1", case_id="K-2")["outcome"] == "DUPLICATE" and not city.sent


@pytest.mark.parametrize("text", [
    "There is some unwanted transaction from my account", "আমার account থেকে কিছু জিনিস চুরি হয়েছে", "আমার অ্যাকাউন্টে একটা অচেনা লেনদেন দেখছি",
    "there is a transaction in my account I don't recognise, please check", "amar account e ekta ochena transaction dekhtesi, ami eta kori nai",
    "Someone used my account. Please help fast!", "suspicious activity on my wallet", "My money is missing", "amar account theke taka kome gese"])
def test_a_theft_told_in_plain_words_is_understood_without_a_model(text):
    read = fallback_message(text)
    assert (read["intent"], read["story"]) == ("THEFT_REPORT", "UNAUTHORISED")


@pytest.mark.parametrize("text", ["how do I report an unwanted transaction?", "What is the transaction limit?", "Robibar bank khola thakbe? koyta theke?",
                                  "amar wallet e koto taka ache ektu bolben?"])
def test_a_question_stays_a_question_without_a_model(text):
    assert fallback_message(text)["intent"] == "QUESTION"
