"""Tests of decisions that touch somebody's money: which payment is taken as stolen, which rule and approval stand behind
a request at the moment it is sent, when a release may be given up, and whose word counts when a case is closed.

Run from the backend folder: ..\\.venv\\Scripts\\python.exe -m pytest -q
They use a throw-away SQLite file and a fake city, so no server, no city and no model are needed.
"""
import asyncio
import os
import tempfile

os.environ["DATABASE_URL"] = ""
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="goldenhour-test-"))

import pytest  # noqa: E402

from app.city.client import CityError  # noqa: E402
from app.core import engine, explain, outbox, pipeline, rules  # noqa: E402
from app.core.records import load_case, new_case, save_case  # noqa: E402
from app.store import db  # noqa: E402

rules.load_prepared_cards()
SECOND = ("TX-1002", "2027-01-01T23:04:00+06:00", 9000, "DW-6")       # a second payment of the caller, three minutes after TX-1001
THEFT_TOLD = {"id": "S-1", "info": "HOW_IT_HAPPENED", "read": {"story": "UNAUTHORISED"}}


def _at(minute: int, hour: int = 23) -> str:
    return f"2027-01-01T{hour:02d}:{minute:02d}:00+06:00"


class City:
    """BC-1 paid DW-5 25,000 Tk (TX-1001) and the people in `also`; nobody has a warning sign unless `young` names the account."""

    def __init__(self, *also: tuple, young: tuple = ()):
        self.sent, self.closed, self.down, self.outcome, self.asked_run = [], [], False, None, 0
        pay = [("TX-1001", _at(1), 25000, "DW-5"), *also]
        self.all = {ref: {"ref": ref, "at": at, "amount": amount, "from_account": "BC-1", "from_bank": "BCB", "to_account": to, "to_bank": "DOEL"}
                    for ref, at, amount, to in pay}
        self.accounts, self.transfers = {}, {"BC-1": []}
        for ref, at, amount, to in pay:
            self.transfers["BC-1"].insert(0, {"ref": ref, "at": at, "dir": "OUT", "amount": amount, "other_bank": "DOEL", "other": to})
            self.transfers.setdefault(to, []).insert(0, {"ref": ref, "at": at, "dir": "IN", "amount": amount, "other_bank": "BCB", "other": "BC-1"})
            held = sum(t["amount"] for t in self.transfers[to])
            self.accounts[to] = {"account_id": to, "bank": "DOEL", "view": "FULL", "type": "PERSONAL", "freezes": [], "sim_changed": None,
                                 "opened": "2026-12-20" if to in young else "2024-01-05", "balance": held,
                                 "monthly": [{"month": "2026-12", "in": 1000, "out": 900, "count": 2}, {"month": "2027-01", "in": held, "out": 0, "count": 1}] if to in young else []}

    async def account(self, run_id, account_id):
        return self.accounts.get(account_id)

    async def account_transfers(self, run_id, account_id, since=None):
        return self.transfers.get(account_id, [])

    async def transfer(self, run_id, ref):
        return self.all.get(ref)

    async def start_action(self, run_id, case_id, body, idem):
        if self.down:
            raise CityError(503, "BANK_UNAVAILABLE", "The bank is down. The request did not happen.")
        self.sent.append(body)
        return {"action_id": f"A-{len(self.sent)}", "ready_at": _at(14)}

    async def close_case(self, run_id, case_id, outcome, *rest):
        if self.outcome:
            raise CityError(409, "CASE_CLOSED", "This case is closed.")
        self.closed.append((case_id, outcome))

    async def run(self, run_id):
        self.asked_run += 1
        return {"cases": [{"case_id": "K-1", "outcome": self.outcome, "closed_at": _at(20), "action_ids": []}]}

    def of(self, kind, account=None):
        return [b for b in self.sent if b["type"] == kind and (account is None or b.get("account_id") == account)]


def _run(run_key: str, ends: str = "2027-01-02T00:20:00+06:00") -> None:
    db.run("INSERT INTO runs (run_key, city, run_id, gen, status, starts_at, ends_at, spm, first_seen) VALUES (?,?,?,?,?,?,?,?,?)"
           " ON CONFLICT DO NOTHING", (run_key, "t", run_key.split(":")[1], 1, "RUNNING", _at(0), ends, 9, 0))


def _report(run_key: str, **state) -> None:
    _run(run_key)
    new_case(run_key, "K-1", "THEFT", "BCB", "C-1", {
        "language": "en", "story": "UNAUTHORISED", "stories": ["UNAUTHORISED"], "claimed_refs": [], "claimed_amount": 0, "claimed_count": 0,
        "caller_accounts": ["BC-1"], "messages": ["MSG-1"], "stolen": 0, "leads": [], **state}, "")


@pytest.fixture
def play(monkeypatch):
    """Advance case K-1 once, then once more after each change of its state (an answer of the caller)."""
    def go(city, run_key, *answers, now=_at(8), **how):
        for module in (engine, outbox, pipeline):
            monkeypatch.setattr(module, "city", city)
            monkeypatch.setattr(module, "city_now", lambda key: now, raising=False)

        async def no_model(*a, **k):
            return None
        monkeypatch.setattr(explain, "ask_json", no_model)

        async def steps():
            await engine.advance(run_key, "K-1", **how)
            for answer in answers:
                case = load_case(run_key, "K-1")
                case["state"].setdefault("asked", {}).update(answer.get("asked", {}))
                case["state"].update({k: v for k, v in answer.items() if k != "asked"})
                save_case(case)
                await engine.advance(run_key, "K-1", **how)
        asyncio.run(steps())
        return load_case(run_key, "K-1")
    return go


# ---- which payment is the stolen one ------------------------------------------------------------

def test_naming_one_of_two_found_payments_confirms_only_that_one(play):
    city, run_key = City(SECOND), "t:S-1:1"
    _report(run_key)
    assert set(play(city, run_key)["state"]["transfers"]) == {"TX-1001", "TX-1002"} and not city.of("REQUEST_FREEZE")
    assert {"TRANSACTION_ID", "AMOUNT_AND_TIME"} <= {b["info"] for b in city.of("ASK_CALLER")}       # asked together: a second round would cost 5 city minutes
    case = play(city, run_key, {"claimed_refs": ["TX-1001"], "claimed_amount": 25000, "claimed_count": 1, "asked": {"TRANSACTION_ID": "AVAILABLE"}})
    assert [(b["account_id"], b["amount"]) for b in city.of("REQUEST_FREEZE")] == [("DW-5", 25000)]
    assert case["stolen"] == 25000 and list(case["state"]["transfers"]) == ["TX-1001"]


def test_the_other_payment_stays_open_until_the_caller_says_how_much(play):
    """Only the id is given: the named payment is acted on, the other is watched, and the amount settles it either way."""
    for run_key, amount, frozen in (("t:S-2:1", 34000, {"DW-5", "DW-6"}), ("t:S-3:1", 25000, {"DW-5"})):
        city = City(SECOND)
        _report(run_key)
        case = play(city, run_key, {"claimed_refs": ["TX-1001"], "asked": {"TRANSACTION_ID": "AVAILABLE"}})
        assert {b["account_id"] for b in city.of("REQUEST_FREEZE")} == {"DW-5"} and city.of("WATCH_ACCOUNT", "DW-6")
        assert case["stolen"] == 25000 and "AMOUNT_AND_TIME" in [b["info"] for b in city.of("ASK_CALLER")]
        case = play(city, run_key, {"claimed_amount": amount, "asked": {"AMOUNT_AND_TIME": "AVAILABLE"}})
        assert {b["account_id"] for b in city.of("REQUEST_FREEZE")} == frozen and case["stolen"] == amount


def test_a_found_payment_to_an_account_with_two_signs_is_followed_although_the_caller_named_another(play):
    city, run_key = City(SECOND, young=("DW-6",)), "t:S-4:1"
    city.accounts["DW-6"]["monthly"][-1]["in"] = 40000
    _report(run_key)
    case = play(city, run_key, {"claimed_refs": ["TX-1001"], "asked": {"TRANSACTION_ID": "AVAILABLE"}})
    assert {b["account_id"] for b in city.of("REQUEST_FREEZE")} == {"DW-5", "DW-6"} and case["stolen"] == 34000


def test_a_paper_that_contradicts_the_records_confirms_nothing(play):
    city, run_key = City(SECOND), "t:S-5:1"
    _report(run_key)
    wrong = {"id": "F-1", "kind": "POLICE_REPORT", "status": "CONTRADICTORY", "matches": False,
             "read": {"kind": "POLICE_REPORT", "transfer_refs": ["TX-1001"], "amount": 99000}}
    play(city, run_key, {"files": [wrong]})
    assert not city.of("REQUEST_FREEZE") and city.of("WATCH_ACCOUNT", "DW-5")
    right = {**wrong, "id": "F-2", "read": {**wrong["read"], "amount": 25000}}
    play(city, run_key, {"files": [wrong, right]})
    assert {b["account_id"] for b in city.of("REQUEST_FREEZE")} == {"DW-5"}         # the paper that fits confirms its own payment only


def test_a_paper_that_contradicts_the_records_is_a_lead_and_not_a_report(play):
    """The paper came with the first message, before any search: its payment is looked at, but not taken as confirmed."""
    city, run_key = City(), "t:S-6:1"
    _report(run_key, leads=[{"ref": "TX-1001", "source": "the file report.pdf", "status": "NEW"}],
            files=[{"id": "F-1", "kind": "POLICE_REPORT", "status": "PENDING_LEDGER_MATCH", "matches": False,
                    "read": {"kind": "POLICE_REPORT", "transfer_refs": ["TX-1001"], "amount": 99000}}])
    case = play(city, run_key)
    assert list(case["state"]["transfers"]) == ["TX-1001"] and not city.of("REQUEST_FREEZE") and city.of("WATCH_ACCOUNT", "DW-5")


def test_later_is_not_an_answer_and_a_story_does_not_choose_between_two_payments(play):
    city, run_key = City(SECOND), "t:S-7:1"
    _report(run_key)
    for answer in ("LATER", "NONE"):
        play(city, run_key, {"asked": {"TRANSACTION_ID": answer, "AMOUNT_AND_TIME": answer}, "statements": [THEFT_TOLD]})
        assert not city.of("REQUEST_FREEZE") and city.of("WATCH_ACCOUNT", "DW-5") and city.of("WATCH_ACCOUNT", "DW-6")


def test_a_find_nobody_confirmed_is_named_apart_when_the_case_closes(play):
    city, run_key = City(SECOND), "t:S-9:1"
    _report(run_key)
    nothing = {"claimed_refs": ["TX-1001"], "asked": {"TRANSACTION_ID": "AVAILABLE", "AMOUNT_AND_TIME": "NONE", "HOW_IT_HAPPENED": "NONE"}}
    play(city, run_key, nothing)
    db.run("UPDATE actions SET status='DONE' WHERE run_key=?", (run_key,))
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence) VALUES (?,?,?,?,?,?,?,?,?)",
           (run_key, "FZ-1", "K-1", "DW-5", "DOEL", 25000, "PERMANENT", "ACTIVE", db.dumps(["TX-1001"])))
    case = play(city, run_key)
    assert (case["status"], case["outcome"], case["stolen"]) == ("CLOSED", "RECOVERED", 25000)
    reasons = db.row("SELECT reasons FROM case_steps WHERE run_key=? AND step LIKE 'Closed the case%'", (run_key,))["reasons"]
    assert "Reported: 25,000 Tk" in reasons and "Not counted: TX-1002 (9,000 Tk)" in reasons
    assert explain.money_breakdown(case)["watched"] == 0


def test_a_payment_that_has_its_case_does_not_hide_another_one(play):
    """The customer writes again after the first case: TX-1001 is covered there, TX-1002 is new and is looked into here."""
    city, run_key = City(SECOND), "t:S-18:1"
    _report(run_key)
    new_case(run_key, "K-0", "THEFT", "BCB", "C-1", {"transfers": {"TX-1001": city.all["TX-1001"]}}, "")
    case = play(city, run_key)
    assert list(case["state"]["transfers"]) == ["TX-1002"] and case["status"] == "OPEN" and "covered_by" not in case["state"]


def test_an_excluded_payment_has_its_freeze_lifted_and_the_other_one_kept(play):
    city, run_key = City(SECOND, young=("DW-6",)), "t:S-8:1"
    city.accounts["DW-6"]["monthly"][-1]["in"] = 40000
    _report(run_key)
    play(city, run_key)
    assert {b["account_id"] for b in city.of("REQUEST_FREEZE")} == {"DW-6"}          # two signs: frozen before the caller answered
    db.run("UPDATE actions SET status='DONE' WHERE run_key=?", (run_key,))
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence) VALUES (?,?,?,?,?,?,?,?,?)",
           (run_key, "FZ-1", "K-1", "DW-6", "DOEL", 9000, "PERMANENT", "ACTIVE", db.dumps(["TX-1002"])))
    case = play(city, run_key, {"claimed_refs": ["TX-1001"], "claimed_amount": 25000, "asked": {"TRANSACTION_ID": "AVAILABLE", "AMOUNT_AND_TIME": "AVAILABLE"}})
    assert [b["freeze_id"] for b in city.of("RELEASE_FREEZE")] == ["FZ-1"]
    assert [b["amount"] for b in city.of("REQUEST_FREEZE", "DW-5")] == [25000] and case["stolen"] == 25000       # the wrong freeze does not use up the amount


YESTERDAY = "2026-12-31T20:00:00+06:00"


def test_an_amount_that_fits_two_payments_settles_neither_and_starts_no_search(play):
    """Two finds of 25,000, one frozen for its two signs; the usual payee also got 25,000 yesterday. "25,000" must not turn to the payee."""
    city, run_key = City(("TX-1002", _at(4), 25000, "DW-6"), ("TX-700", YESTERDAY, 25000, "DW-7"), ("TX-600", "2026-11-30T20:00:00+06:00", 500, "DW-7"),
                         young=("DW-6",)), "t:S-40:1"
    _report(run_key)
    play(city, run_key)
    assert {b["account_id"] for b in city.of("REQUEST_FREEZE")} == {"DW-6"}
    case = play(city, run_key, {"claimed_amount": 25000, "asked": {"AMOUNT_AND_TIME": "AVAILABLE"}})
    assert set(case["state"]["transfers"]) == {"TX-1001", "TX-1002"} and case["status"] == "OPEN" and not city.of("RELEASE_FREEZE")


def test_a_total_larger_than_all_we_found_keeps_every_find_and_looks_for_more(play):
    """The caller names one payment and says 60,000 in all: the 9,000 beside it is part of it, and the third payment is added to make the sum."""
    city, run_key = City(SECOND, ("TX-1003", _at(6), 26000, "DW-8")), "t:S-41:1"
    city.accounts["DW-8"].update(type="BUSINESS", opened="2018-01-05")       # an established shop: never a find of ours
    _report(run_key)
    play(city, run_key)
    case = play(city, run_key, {"claimed_refs": ["TX-1001"], "claimed_amount": 60000, "claimed_count": 3, "asked": {"TRANSACTION_ID": "AVAILABLE"}})
    assert {b["account_id"] for b in city.of("REQUEST_FREEZE")} == {"DW-5", "DW-6"}
    assert case["stolen"] == 60000 and case["state"]["accounts"]["DW-8"]["decision"] == "NO_FREEZE"


def test_a_dropped_payment_that_is_named_later_is_part_of_the_theft_again(play):
    city, run_key = City(SECOND), "t:S-42:1"
    _report(run_key)
    play(city, run_key)
    play(city, run_key, {"claimed_amount": 25000, "asked": {"AMOUNT_AND_TIME": "AVAILABLE"}})
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence) VALUES (?,?,?,?,?,?,?,?,?)",
           (run_key, "FZ-1", "K-1", "DW-6", "DOEL", 9000, "PERMANENT", "ACTIVE", db.dumps(["TX-1002"])))
    case = load_case(run_key, "K-1")
    case["state"].update(undo={"FZ-1": {"status": "REFUSED", "tries": 2, "sent": []}}, strays=["FZ-1"])      # the bank would not lift it
    save_case(case)
    case = play(city, run_key, {"claimed_refs": ["TX-1001", "TX-1002"], "claimed_amount": 34000})
    assert set(case["state"]["transfers"]) == {"TX-1001", "TX-1002"} and case["stolen"] == 34000
    assert case["state"]["strays"] == [] and engine._totals(case)[0] == 9000            # held money of a reported payment counts again


def test_a_lift_that_was_never_sent_is_taken_back_when_the_caller_names_the_payment_after_all(play):
    city, run_key = City(SECOND), "t:S-52:1"
    _report(run_key)
    play(city, run_key)
    db.run("UPDATE actions SET status='DONE' WHERE run_key=?", (run_key,))
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence) VALUES (?,?,?,?,?,?,?,?,?)",
           (run_key, "FZ-1", "K-1", "DW-6", "DOEL", 9000, "PERMANENT", "ACTIVE", db.dumps(["TX-1002"])))
    city.down = True
    play(city, run_key, {"claimed_amount": 25000, "asked": {"AMOUNT_AND_TIME": "AVAILABLE"}})
    assert db.row("SELECT status FROM actions WHERE run_key=? AND type='RELEASE_FREEZE'", (run_key,))["status"] == "RETRY"
    play(city, run_key, {"claimed_refs": ["TX-1001", "TX-1002"], "claimed_amount": 34000})
    city.down = False
    _deliver(run_key)
    assert not city.of("RELEASE_FREEZE") and engine._totals(load_case(run_key, "K-1"))[0] == 9000


def test_a_lift_waiting_for_its_bank_is_kept_while_the_freeze_is_one_too_many(play):
    """Two payments to one account, frozen apart; one is dropped while the bank is down. Its lift waits and goes out when the bank is back."""
    city, run_key = City(("TX-1002", _at(4), 9000, "DW-5")), "t:S-55:1"
    _report(run_key)
    play(city, run_key)
    db.run("UPDATE actions SET status='DONE' WHERE run_key=? AND type<>'ASK_CALLER'", (run_key,))
    for freeze_id, amount, ref in (("FZ-1", 25000, "TX-1001"), ("FZ-2", 9000, "TX-1002")):
        db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence) VALUES (?,?,?,?,?,?,?,?,?)",
               (run_key, freeze_id, "K-1", "DW-5", "DOEL", amount, "PERMANENT", "ACTIVE", db.dumps([ref])))
    city.down = True
    play(city, run_key, {"claimed_refs": ["TX-1001"], "claimed_amount": 25000, "asked": {"AMOUNT_AND_TIME": "AVAILABLE"}})
    play(city, run_key)
    city.down = False
    _deliver(run_key)
    assert [b["freeze_id"] for b in city.of("RELEASE_FREEZE")] == ["FZ-2"]


def test_a_lift_that_was_taken_back_can_be_asked_for_again(play):
    city, run_key = City(SECOND), "t:S-56:1"
    _report(run_key)
    play(city, run_key)
    db.run("UPDATE actions SET status='DONE' WHERE run_key=?", (run_key,))
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence) VALUES (?,?,?,?,?,?,?,?,?)",
           (run_key, "FZ-1", "K-1", "DW-6", "DOEL", 9000, "PERMANENT", "ACTIVE", db.dumps(["TX-1002"])))
    city.down = True
    play(city, run_key, {"claimed_amount": 25000, "asked": {"AMOUNT_AND_TIME": "AVAILABLE"}})
    play(city, run_key, {"claimed_refs": ["TX-1001", "TX-1002"], "claimed_amount": 34000})          # named after all: the waiting lift is taken back
    city.down = False
    play(city, run_key, {"stories": ["GOODS_DISPUTE", "GOODS_DISPUTE"], "story": "GOODS_DISPUTE"})       # and then it is no theft at all
    assert [b["freeze_id"] for b in city.of("RELEASE_FREEZE")] == ["FZ-1"]


def test_a_total_that_several_payments_could_make_freezes_nobody_on_a_guess(play):
    city, run_key = City(SECOND, ("TX-1003", _at(6), 35000, "DW-8"), ("TX-1004", _at(7), 35000, "DW-9")), "t:S-57:1"
    for shop in ("DW-8", "DW-9"):
        city.accounts[shop].update(type="BUSINESS", opened="2018-01-05")
    _report(run_key)
    play(city, run_key)
    play(city, run_key, {"claimed_refs": ["TX-1001"], "claimed_amount": 60000, "asked": {"TRANSACTION_ID": "AVAILABLE"}})
    assert {b["account_id"] for b in city.of("REQUEST_FREEZE")} == {"DW-5"}


def test_a_total_that_another_payment_makes_exactly_leaves_the_unrelated_one_out(play):
    """Named 25,000, "60,000 in two payments": that is the 35,000 to a shop. The 9,000 beside it is not part of it."""
    city, run_key = City(SECOND, ("TX-1003", _at(6), 35000, "DW-8")), "t:S-53:1"
    city.accounts["DW-8"].update(type="BUSINESS", opened="2018-01-05")
    _report(run_key)
    play(city, run_key)
    case = play(city, run_key, {"claimed_refs": ["TX-1001"], "claimed_amount": 60000, "claimed_count": 2, "asked": {"TRANSACTION_ID": "AVAILABLE"}})
    assert set(case["state"]["transfers"]) == {"TX-1001", "TX-1003"} and not city.of("REQUEST_FREEZE", "DW-6") and case["stolen"] == 60000


def test_a_contradicting_paper_about_a_dropped_payment_opens_it_and_reports_nothing(play):
    city, run_key = City(SECOND), "t:S-54:1"
    _report(run_key)
    play(city, run_key)
    play(city, run_key, {"claimed_amount": 25000, "asked": {"AMOUNT_AND_TIME": "AVAILABLE"}})
    wrong = {"id": "F-1", "kind": "POLICE_REPORT", "status": "NEW", "matches": False, "read": {"kind": "POLICE_REPORT", "transfer_refs": ["TX-1002"], "amount": 77000}}
    case = play(city, run_key, {"files": [wrong], "leads": [{"ref": "TX-1002", "source": "the file x.pdf", "status": "NEW"}], "claimed_amount": 0})
    assert "TX-1002" in engine._open_finds(case["state"]) and not city.of("REQUEST_FREEZE", "DW-6")


def test_a_record_of_the_version_before_keeps_its_confirmed_payment(play):
    city, run_key = City(SECOND), "t:S-43:1"
    _report(run_key, transfers={"TX-1001": city.all["TX-1001"]}, found_refs=["TX-1001"], found_confirmed="The caller named the same payment.",
            leads=[{"ref": "TX-1002", "source": "the file x.pdf", "status": "NEW"}],
            files=[{"id": "F-1", "kind": "POLICE_REPORT", "status": "NEW", "matches": False, "read": {"kind": "POLICE_REPORT", "transfer_refs": ["TX-1002"], "amount": 77000}}])
    case = play(city, run_key)
    assert engine._open_finds(case["state"]) == {"TX-1002"} and {b["account_id"] for b in city.of("REQUEST_FREEZE")} == {"DW-5"}


# ---- the rule and the approval at the moment of sending -------------------------------------------

def _change_rule(run_key: str, withdrawn: str, new: str, issuer: str, card: dict) -> None:
    db.run("INSERT INTO rule_overrides (run_key, doc_id, withdrawn, issuer, card, document, at) VALUES (?,?,?,?,?,?,?)",
           (run_key, new, withdrawn, issuer, db.dumps(card), db.dumps({"id": new, "issuer": issuer, "title": new, "effective": "2027-01-01", "replaces": withdrawn}), _at(9)))


def _card(doc_id: str, **freeze) -> dict:
    card = rules.unread_card(doc_id)
    card.pop("unread")
    card["doc_type"] = "CIRCULAR"
    card["freeze"].update(applies=True, needs_trace=True, basis_to_cite=doc_id, **freeze)
    return card


def _deliver(run_key: str) -> list[str]:
    db.run("UPDATE actions SET created=created-10 WHERE run_key=?", (run_key,))
    outbox._not_before.clear()
    return asyncio.run(outbox.deliver(run_key))


def test_a_waiting_request_is_not_sent_under_a_rule_that_was_withdrawn_meanwhile(play):
    city, run_key = City(), "t:S-10:1"
    _report(run_key, claimed_refs=["TX-1001"])
    city.down = True
    play(city, run_key)
    assert db.row("SELECT status FROM actions WHERE run_key=? AND type='REQUEST_FREEZE'", (run_key,))["status"] == "RETRY"
    _change_rule(run_key, "DW-C11", "DW-C12", "DOEL", _card("DW-C12", needs_account_check=True))
    city.down = False
    assert _deliver(run_key) == ["K-1"]                 # withdrawn, and the case is told to decide again
    assert not city.of("REQUEST_FREEZE")
    play(city, run_key)
    assert [b["basis"] for b in city.of("REQUEST_FREEZE")] == ["DW-C12"]


def test_a_waiting_request_for_more_than_is_left_is_decided_again(play):
    city, run_key = City(), "t:S-11:1"
    _report(run_key, claimed_refs=["TX-1001"])
    city.down = True
    play(city, run_key)
    city.accounts["DW-5"]["balance"] = 21000            # 4,000 Tk went out as cash while the bank did not answer
    city.transfers["DW-5"].insert(0, {"ref": "TX-3", "at": _at(6), "dir": "OUT", "amount": 4000, "other_bank": "CASH", "other": "CASH"})
    city.down = False
    _deliver(run_key)
    play(city, run_key)
    assert [b["amount"] for b in city.of("REQUEST_FREEZE")] == [21000]


def test_a_waiting_request_that_crossed_the_closing_hour_is_written_again_for_the_night_desk(monkeypatch):
    run_key, clock = "t:S-17:1", {"now": _at(28)}
    _run(run_key)
    monkeypatch.setattr(engine, "city", City())
    monkeypatch.setattr(engine, "city_now", lambda key: clock["now"])
    new_case(run_key, "K-1", "THEFT", "OHB", "C-1", {}, "")
    body = {"type": "REQUEST_FREEZE", "account_id": "OH-1", "amount": 5000, "basis": "OH-M05", "evidence": ["TX-1", "OH-1"]}
    assert asyncio.run(engine.outdated(run_key, "K-1", body)) == ""
    clock["now"] = _at(33)
    assert "channel" in asyncio.run(engine.outdated(run_key, "K-1", body))
    assert asyncio.run(engine.outdated(run_key, "K-1", {**body, "channel": "NIGHT"})) == ""


def test_a_request_that_may_have_reached_the_bank_is_never_replaced_blindly(play):
    """BANK_TIMEOUT: the city's own list says whether it exists. It does here, so it is adopted and no second one is sent."""
    city, run_key = City(), "t:S-12:1"
    _report(run_key, claimed_refs=["TX-1001"])
    city.down = True
    play(city, run_key)
    db.run("UPDATE actions SET error='BANK_TIMEOUT' WHERE run_key=? AND type='REQUEST_FREEZE'", (run_key,))
    stored = db.loads(db.row("SELECT body FROM actions WHERE run_key=? AND type='REQUEST_FREEZE'", (run_key,))["body"], {})
    _change_rule(run_key, "DW-C11", "DW-C12", "DOEL", _card("DW-C12"))

    async def start_action(run_id, case_id, body, idem):        # the bank knows the key: it returns the action it already started
        city.sent.append(body)
        return {"action_id": "A-77", "ready_at": _at(14)}
    city.start_action, city.down = start_action, False
    _deliver(run_key)
    row = db.row("SELECT * FROM actions WHERE run_key=? AND type='REQUEST_FREEZE'", (run_key,))
    assert (row["status"], row["action_id"]) == ("SENT", "A-77")
    assert [b["basis"] for b in city.of("REQUEST_FREEZE")] == [stored["basis"]]      # the same intent under the same key


def test_one_lost_answer_is_enough_to_never_replace_a_request(monkeypatch):
    """504 (it may have worked), then 503: the last error alone would say "never arrived". Both tries happen inside one call of the client."""
    from app.city import client
    run_key, answers = "t:S-44:1", [(504, "BANK_TIMEOUT"), (503, "BANK_UNAVAILABLE")]
    _run(run_key)
    case = new_case(run_key, "K-1", "THEFT", "DOEL", "C-1", {}, "")

    class Http:
        async def request(self, *a, **k):
            status, code = answers.pop(0) if answers else (503, "BANK_UNAVAILABLE")
            return type("R", (), {"status_code": status, "json": lambda self: {"error": code, "message": ""}})()

    async def at_once(*a, **k):
        return None
    real = client.City()
    real._http = Http()
    monkeypatch.setattr(engine, "city", real)
    monkeypatch.setattr(outbox, "city", real)
    monkeypatch.setattr(client.asyncio, "sleep", at_once)
    body = {"account_id": "DW-5", "amount": 25000, "basis": "DW-C11", "evidence": ["TX-1001"]}
    assert asyncio.run(engine.issue(case, "REQUEST_FREEZE", body, "freeze:DW-5:0", "x", ["DOEL"])) is False
    _change_rule(run_key, "DW-C11", "DW-C12", "DOEL", _card("DW-C12"))
    for _ in range(2):          # only 503 from now on
        _deliver(run_key)
    row = db.row("SELECT status, error FROM actions WHERE run_key=?", (run_key,))
    assert row["status"] == "RETRY" and row["error"] == "BANK_TIMEOUT"          # still the same request, never withdrawn
    engine._withdraw_unsent(case, "x")
    assert db.row("SELECT status FROM actions WHERE run_key=?", (run_key,))["status"] == "RETRY"


def test_a_renewal_waiting_for_its_bank_is_not_taken_back_because_of_the_freeze_it_renews(play):
    city, run_key = City(), "t:S-45:1"
    _report(run_key, statements=[THEFT_TOLD])
    city.accounts["NB-1"] = {**city.accounts["DW-5"], "account_id": "NB-1", "bank": "NEON", "balance": 30000, "freezes": [{"amount": 30000, "status": "ACTIVE"}]}
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence, updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
           (run_key, "FZ-1", "K-1", "NB-1", "NEON", 30000, "TEMPORARY", "ACTIVE", "[]", _at(7)))
    play(city, run_key)
    body = {"type": "REQUEST_FREEZE", "account_id": "NB-1", "amount": 30000, "basis": "NB-C14", "evidence": ["TX-1"]}
    assert asyncio.run(engine.outdated(run_key, "K-1", body)) == ""


def _big_freeze(run_key: str, **state) -> City:
    city = City()
    tx = {**city.all["TX-1001"], "amount": 130000, "to_account": "BC-7", "to_bank": "BCB"}
    _report(run_key, transfers={"TX-1001": tx}, statements=[THEFT_TOLD], **state)
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence, basis) VALUES (?,?,?,?,?,?,?,?,?,?)",
           (run_key, "FZ-9", "K-1", "BC-7", "BCB", 130000, "PERMANENT", "UNDER_REVIEW", db.dumps(["TX-1001", "BC-7"]), "BC-M03"))
    db.run("UPDATE cases SET status='CLOSED', outcome='RECOVERED' WHERE run_key=?", (run_key,))
    return city


def test_a_large_freeze_under_review_is_not_confirmed_without_its_approval(play):
    run_key = "t:S-13:1"
    city = _big_freeze(run_key)
    play(city, run_key)
    assert not city.of("CONFIRM_FREEZE") and [b["amount"] for b in city.of("ESCALATE", "BC-7")] == [130000]
    play(city, run_key, {"approvals": {"BC-7": {"id": "AP-1", "amount": 90000}}})
    assert not city.of("CONFIRM_FREEZE")                     # an approval for less does not cover it
    play(city, run_key, {"approvals": {"BC-7": {"id": "AP-2", "amount": 130000}}})
    assert [("AP-2" in b["evidence"], b["basis"]) for b in city.of("CONFIRM_FREEZE")] == [(True, "BC-M04")]


def test_a_rule_that_is_being_read_allows_nothing_yet_and_older_papers_do_not_step_in(play):
    city, run_key = City(), "t:S-14:1"
    _report(run_key, claimed_refs=["TX-1001"])
    _change_rule(run_key, "DW-C11", "DW-C12", "DOEL", {**rules.unread_card("DW-C12"), "reading": True})
    play(city, run_key)
    assert not city.of("REQUEST_FREEZE") and city.of("WATCH_ACCOUNT", "DW-5")       # not under the older manual DW-M02 either
    db.run("UPDATE rule_overrides SET card=? WHERE run_key=?", (db.dumps(_card("DW-C12")), run_key))
    play(city, run_key)
    assert [b["basis"] for b in city.of("REQUEST_FREEZE")] == ["DW-C12"]


def test_a_request_that_crossed_the_closing_hour_does_not_turn_every_later_one_wrong():
    """Seen in run R-82: refused for its channel at 23:30, then sent with the wrong channel four times, until 50,000 Tk left as cash."""
    policy, have = rules.policy_for("OHB", "2027-01-01"), {"TRACE", "ACCOUNT_CHECK"}
    channel = lambda clock, *lessons: rules.plan_freeze(policy, 41779, have, clock, set(lessons)).channel  # noqa: E731
    assert (channel("23:29"), channel("23:31")) == (None, "NIGHT")
    assert channel("23:39", "WRONG_CHANNEL:NONE") == "NIGHT"            # the day request was refused; by now the clock itself says NIGHT
    assert channel("23:20", "WRONG_CHANNEL:NONE") == "NIGHT"            # refused although the clock says day: the bank knows better
    assert channel("23:39", "WRONG_CHANNEL:NIGHT") is None              # and the other way round
    assert channel("23:39", "WRONG_CHANNEL:NIGHT", "WRONG_CHANNEL:NONE") == "NIGHT"     # both refused once: back to the document
    assert rules.seconds_to_desk_change(policy, "23:29:45") == 15 and rules.seconds_to_desk_change(policy, "23:30:10") > 20000
    assert rules.seconds_to_desk_change(rules.policy_for("DOEL", "2027-01-01"), "23:29:45") is None


def test_hours_written_another_way_are_understood_and_nonsense_is_ignored():
    policy = rules.Policy(bank="OHB", channel={"value": "NIGHT", "from_time": "11:30 PM", "to_time": "6:00"})
    assert (rules.channel_at(policy, "23:31"), rules.channel_at(policy, "23:29"), rules.channel_at(policy, "05:00")) == ("NIGHT", None, "NIGHT")
    assert rules.seconds_to_desk_change(policy, "23:29:45") == 15
    odd = rules.Policy(bank="OHB", channel={"value": "NIGHT", "from_time": "late", "to_time": ""})
    assert rules.channel_at(odd, "23:31") is None and rules.seconds_to_desk_change(odd, "23:31:00") is None
    midnight = rules.Policy(bank="OHB", channel={"value": "NIGHT", "from_time": "10 PM", "to_time": "24:00"})
    assert (rules.channel_at(midnight, "23:10"), rules.channel_at(midnight, "00:10"), rules.channel_at(midnight, "21:59")) == ("NIGHT", None, None)


def test_a_rule_file_that_could_not_be_fetched_is_fetched_again_and_never_read_as_empty(monkeypatch):
    run_key, asked, later = "t:S-51:1", [], []
    _run(run_key)
    pages = [CityError(503, "CITY_ERROR", ""), b"pdf"]

    class Files:
        async def call(self, *a, **k):
            page = pages.pop(0)
            if isinstance(page, Exception):
                raise page
            return page

    async def reads(doc, text, images, ctx):
        asked.append(text)
        return _card("DW-C12")

    async def at_once(*a):
        return None
    monkeypatch.setattr(pipeline, "city", Files())
    monkeypatch.setattr(pipeline, "extract_card", reads)
    monkeypatch.setattr(pipeline, "pdf_to_text_or_images", lambda pdf: ("1. A freeze needs a trace.", []))
    monkeypatch.setattr(pipeline, "spawn", later.append)
    monkeypatch.setattr(pipeline.asyncio, "sleep", at_once)
    event = {"bank": "DOEL", "withdrawn": "DW-C11", "at": _at(9), "document": {"id": "DW-C12", "issuer": "DOEL", "title": "New", "effective": "2027-01-01", "body": None,
                                                                              "attachment": {"url": "/v1/documents/DW-C12/file"}}}

    async def steps():
        await pipeline.on_rule_change(run_key, event)
        first = list(asked)
        for work in later:
            await work
        return first
    assert asyncio.run(steps()) == [] and asked == ["1. A freeze needs a trace."]
    assert rules.policy_for("DOEL", "2027-01-01", run_key).permanent["basis"] == "DW-C12"


def test_a_rule_whose_file_is_broken_does_not_block_its_bank(monkeypatch):
    run_key = "t:S-46:1"
    _run(run_key)

    class Broken:
        async def call(self, *a, **k):
            return b""
    async def no_model(*a, **k):
        return None
    monkeypatch.setattr(pipeline, "city", Broken())
    monkeypatch.setattr(pipeline, "extract_card", no_model)
    monkeypatch.setattr(pipeline, "spawn", lambda coro: coro.close())
    event = {"bank": "DOEL", "withdrawn": "DW-C11", "at": _at(9), "document": {"id": "DW-C12", "issuer": "DOEL", "title": "New", "effective": "2027-01-01", "body": None,
                                                                              "attachment": {"url": "/v1/documents/DW-C12/file"}}}
    asyncio.run(pipeline.on_rule_change(run_key, event))
    assert rules.policy_for("DOEL", "2027-01-01", run_key).reading == ""


def test_a_document_that_was_replaced_long_ago_does_not_come_back_when_its_successor_is_withdrawn():
    """NB-C14 had replaced NB-C09. Withdrawing NB-C14 in a run must not bring NB-C09 back."""
    run_key = "t:S-16:1"
    _change_rule(run_key, "NB-C14", "NB-C20", "NEON", rules.unread_card("NB-C20"))
    live = [d["doc_id"] for d in rules.in_force("NEON", "2027-01-01", run_key)]
    assert "NB-C20" in live and not {"NB-C14", "NB-C09"} & set(live)
    assert rules.policy_for("NEON", "2027-01-01", run_key).temporary is None
    assert "NB-C14" in [d["doc_id"] for d in rules.in_force("NEON", "2027-01-01")]         # other runs keep it


def test_the_old_rule_is_out_before_the_new_one_has_been_read(monkeypatch):
    run_key, seen = "t:S-15:1", []
    _run(run_key)

    async def slow_reading(doc, text, images, ctx):
        seen.append([d["doc_id"] for d in rules.in_force("DOEL", "2027-01-01", run_key)])
        return _card("DW-C12")
    monkeypatch.setattr(pipeline, "extract_card", slow_reading)
    event = {"bank": "DOEL", "withdrawn": "DW-C11", "at": _at(9), "freezes_under_review": [],
             "document": {"id": "DW-C12", "issuer": "DOEL", "title": "New", "effective": "2027-01-01", "body": "..."}}
    asyncio.run(pipeline.on_rule_change(run_key, event))
    assert "DW-C11" not in seen[0]
    assert rules.policy_for("DOEL", "2027-01-01", run_key).permanent["basis"] == "DW-C12"


# ---- releasing ------------------------------------------------------------------------------------

def _release_case(run_key: str, ends: str, **state) -> City:
    """The owner of BC-7 asks for 5,000 Tk back; the payer has paid this account every month."""
    _run(run_key, ends)
    city = City()
    city.accounts["BC-7"] = {"account_id": "BC-7", "bank": "BCB", "view": "FULL", "type": "PERSONAL", "opened": "2020-01-01", "balance": 9000,
                             "freezes": [], "sim_changed": None, "monthly": []}
    city.transfers["BC-7"] = [{"ref": f"TX-5{m}", "at": f"2026-{m:02d}-01T10:00:00+06:00", "dir": "IN", "amount": 5000, "other_bank": "BCB", "other": "BC-8"}
                              for m in (12, 11, 10, 9)]
    new_case(run_key, "K-1", "RELEASE", "BCB", "C-7", {
        "language": "en", "freeze": {"freeze_id": "FZ-3", "account_id": "BC-7", "amount": 5000, "kind": "PERMANENT", "basis": "BC-M04", "bank": "BCB", "view": "FULL"},
        "caller_accounts": ["BC-7"], "caller_owns": True, "messages": ["MSG-1"], "asked": {"SOURCE_OF_MONEY": "AVAILABLE"},
        "source": {"kind": "RENT"}, "statements": [{"id": "S-2", "info": "SOURCE_OF_MONEY", "read": {}}], **state}, "")
    return city


def test_a_release_the_bank_is_still_working_on_is_not_given_up_in_the_closing_sweep(play):
    run_key = "t:S-20:1"
    city = _release_case(run_key, "2027-01-02T00:12:00+06:00")
    play(city, run_key)
    assert city.of("RELEASE_FREEZE")
    case = play(city, run_key, now="2027-01-02T00:08:00+06:00", closing=True, force_close=True)      # 4 minutes left, the answer is due in 2
    assert case["status"] == "OPEN" and not city.closed
    case = play(city, run_key, {"release_result": "ACCEPTED"}, now="2027-01-02T00:10:00+06:00", closing=True, force_close=True)
    assert case["outcome"] == "RELEASED"


def test_the_last_call_waits_for_an_answer_that_is_due_and_closes_the_case_in_any_event(play):
    """Under two minutes left: a case whose bank answers in time is closed with that answer; at one minute it is closed without."""
    last = {"closing": True, "force_close": True, "last_call": True}
    run_key = "t:S-26:1"
    city = _release_case(run_key, "2027-01-02T00:12:00+06:00")
    play(city, run_key)
    assert play(city, run_key, now="2027-01-02T00:10:10+06:00", **last)["status"] == "OPEN"
    assert play(city, run_key, now="2027-01-02T00:11:05+06:00", **last)["outcome"] == "RELEASE_REFUSED"
    run_key, city = "t:S-27:1", City()
    _report(run_key, claimed_refs=["TX-1001"])              # this run ends at 00:20
    play(city, run_key)
    assert play(city, run_key, now="2027-01-02T00:18:10+06:00", **last)["status"] == "OPEN"
    assert play(city, run_key, now="2027-01-02T00:19:05+06:00", **last)["outcome"] == "LOST"


def test_a_release_that_can_still_finish_is_sent_in_the_closing_sweep(play):
    run_key = "t:S-21:1"
    city = _release_case(run_key, "2027-01-02T00:12:00+06:00")
    play(city, run_key, now="2027-01-02T00:04:00+06:00", closing=True)          # 8 minutes left, a release takes 2
    assert city.of("RELEASE_FREEZE") and not city.closed
    run_key = "t:S-22:1"
    city = _release_case(run_key, "2027-01-02T00:12:00+06:00")
    assert play(city, run_key, now="2027-01-02T00:09:00+06:00", closing=True, force_close=True)["outcome"] == "RELEASE_REFUSED"
    assert not city.of("RELEASE_FREEZE")


def test_an_owner_with_two_freezes_has_each_one_checked_on_its_own_payment(play):
    """The regular 5,000 Tk is released; the other 3,000 Tk came from a stranger and stays. The outcome names both."""
    run_key = "t:S-24:1"
    city = _release_case(run_key, "2027-01-02T00:20:00+06:00", more_freezes=[
        {"freeze_id": "FZ-4", "account_id": "BC-7", "amount": 3000, "kind": "PERMANENT", "basis": "BC-M04", "bank": "BCB", "view": "FULL"}])
    city.transfers["BC-7"].insert(0, {"ref": "TX-600", "at": _at(0, 20), "dir": "IN", "amount": 3000, "other_bank": "DOEL", "other": "DW-9"})
    play(city, run_key)
    assert [b["freeze_id"] for b in city.of("RELEASE_FREEZE")] == ["FZ-3"]
    db.run("UPDATE actions SET status='DONE' WHERE run_key=?", (run_key,))
    case = play(city, run_key, {"release_result": "ACCEPTED"})
    assert case["outcome"] == "RELEASED" and [b["freeze_id"] for b in city.of("RELEASE_FREEZE")] == ["FZ-3"]
    assert "3,000 Tk stays in place" in case["message_to_caller"]
    last = db.row("SELECT reasons FROM case_steps WHERE run_key=? AND step LIKE 'Closed the case%'", (run_key,))["reasons"]
    assert "FZ-3 (5,000 Tk)" in last and "FZ-4 (3,000 Tk)" in last


def test_a_freeze_that_stays_does_not_hide_the_one_that_was_a_mistake(play):
    """The larger one came from a stranger and stays; the smaller one is the regular payment and is lifted. Both reports say so."""
    run_key = "t:S-28:1"
    small = {"freeze_id": "FZ-3", "account_id": "BC-7", "amount": 5000, "kind": "PERMANENT", "basis": "BC-M04", "bank": "BCB", "view": "FULL"}
    city = _release_case(run_key, "2027-01-02T00:20:00+06:00", more_freezes=[small])
    case = load_case(run_key, "K-1")
    case["state"]["freeze"] = {**small, "freeze_id": "FZ-4", "amount": 8000}
    save_case(case)
    city.transfers["BC-7"].insert(0, {"ref": "TX-600", "at": _at(0, 20), "dir": "IN", "amount": 8000, "other_bank": "DOEL", "other": "DW-9"})
    case = play(city, run_key)
    assert [b["freeze_id"] for b in city.of("RELEASE_FREEZE")] == ["FZ-3"] and case["status"] == "OPEN"
    db.run("UPDATE actions SET status='DONE' WHERE run_key=?", (run_key,))
    case = play(city, run_key, {"release_result": "ACCEPTED"})
    assert case["outcome"] == "RELEASED" and "8,000 Tk stays in place" in case["message_to_caller"]
    assert "Outcome: RELEASED" in case["report_to_bank"] and "FZ-4" in case["report_to_bank"] and "FZ-3" in case["report_to_bank"]


def test_a_close_that_fails_and_is_tried_again_counts_each_freeze_once(play):
    run_key = "t:S-50:1"
    city = _release_case(run_key, "2027-01-02T00:20:00+06:00", source={"kind": "RENT"}, lifted_before=True, decided=[
        {"freeze_id": "FZ-3", "account_id": "BC-7", "amount": 5000, "lifted": True, "why": ["regular"]}])
    case = load_case(run_key, "K-1")
    case["state"]["freeze"] = {**case["state"]["freeze"], "freeze_id": "FZ-4", "amount": 8000}
    save_case(case)
    city.transfers["BC-7"].insert(0, {"ref": "TX-600", "at": _at(0, 20), "dir": "IN", "amount": 8000, "other_bank": "DOEL", "other": "DW-9"})
    close, tries = city.close_case, []

    async def failing(*a):
        tries.append(1)
        if len(tries) <= 2:
            raise CityError(503, "CITY_ERROR", "")
        return await close(*a)
    city.close_case = failing
    for _ in range(3):
        case = play(city, run_key)
    assert case["outcome"] == "RELEASED" and len(case["state"]["decided"]) == 2
    assert "8,000 Tk stays in place" in case["message_to_caller"] and case["report_to_bank"].count("FZ-4 on") == 1


def test_a_release_answer_counts_only_for_the_freeze_it_is_about():
    run_key = "t:S-29:1"
    _release_case(run_key, "2027-01-02T00:20:00+06:00")
    db.run("INSERT INTO actions (idem, run_key, case_id, type, body, status, action_id, created) VALUES (?,?,?,?,?,?,?,?)",
           ("i-29", run_key, "K-1", "RELEASE_FREEZE", db.dumps({"type": "RELEASE_FREEZE", "freeze_id": "FZ-OTHER", "_key": "release:FZ-OTHER"}), "SENT", "A-29", 0))
    asyncio.run(engine.apply_result(run_key, "A-29", {"status": "ACCEPTED"}))
    assert "release_result" not in load_case(run_key, "K-1")["state"]


def test_money_given_back_to_its_owner_is_not_frozen_again_by_the_open_theft_case(play):
    city, run_key = City(), "t:S-25:1"
    _report(run_key, claimed_refs=["TX-1001"])
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence) VALUES (?,?,?,?,?,?,?,?,?)",
           (run_key, "FZ-5", "K-1", "DW-5", "DOEL", 25000, "PERMANENT", "RELEASED", "[]"))
    case = play(city, run_key)
    assert not city.of("REQUEST_FREEZE") and case["state"]["accounts"]["DW-5"]["decision"] == "NO_FREEZE"


def test_with_no_release_rule_the_owners_statement_is_required(play):
    """The bank's release rule was replaced in this run by a paper that says nothing about releasing: the strict check applies."""
    run_key = "t:S-23:1"
    city = _release_case(run_key, "2027-01-02T00:20:00+06:00", source={}, statements=[], asked={"SOURCE_OF_MONEY": "NONE"})
    _change_rule(run_key, "BC-M04", "BC-C30", "BCB", _card("BC-C30"))
    case = play(city, run_key)
    assert not city.of("RELEASE_FREEZE") and case["outcome"] == "RELEASE_REFUSED"


# ---- whose word counts ----------------------------------------------------------------------------

def test_when_the_city_says_the_case_is_closed_its_outcome_is_recorded_and_not_ours(play):
    run_key = "t:S-30:1"
    city = City()
    city.outcome = "PARTIAL"
    _report(run_key, transfers=city.all)
    case = load_case(run_key, "K-1")
    play(city, run_key)
    asyncio.run(engine.close(load_case(run_key, "K-1"), "LOST", ["ours"]))
    case = load_case(run_key, "K-1")
    assert (case["status"], case["outcome"], city.asked_run) == ("CLOSED", "PARTIAL", 1)


def test_money_released_later_is_no_longer_shown_as_frozen_in_the_first_case():
    from app.api.views import case_detail, case_rows
    run_key = "t:S-31:1"
    _report(run_key, stolen=5000)
    db.run("UPDATE cases SET status='CLOSED', outcome='RECOVERED', stolen=5000, frozen=5000 WHERE run_key=?", (run_key,))
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence) VALUES (?,?,?,?,?,?,?,?,?)",
           (run_key, "FZ-3", "K-1", "BC-7", "BCB", 5000, "PERMANENT", "ACTIVE", "[]"))
    new_case(run_key, "K-2", "RELEASE", "BCB", "C-7", {"freeze": {"freeze_id": "FZ-3", "account_id": "BC-7", "amount": 5000, "bank": "BCB"}}, "")
    db.run("INSERT INTO actions (idem, run_key, case_id, type, body, status, action_id, created) VALUES (?,?,?,?,?,?,?,?)",
           ("i-31", run_key, "K-2", "RELEASE_FREEZE", db.dumps({"type": "RELEASE_FREEZE", "freeze_id": "FZ-3", "_key": "release:FZ-3"}), "SENT", "A-31", 0))
    asyncio.run(engine.apply_result(run_key, "A-31", {"status": "ACCEPTED"}))
    row = next(c for c in case_rows(run_key, None) if c["case_id"] == "K-1")
    assert (row["frozen"], row["frozen_at_close"], row["outcome"]) == (0, 5000, "RECOVERED")        # the outcome of the time stays as it was
    shown = case_detail(run_key, "K-1", None)
    assert shown["case"]["frozen"] == 0 and shown["case"]["frozen_at_close"] == 5000
    assert any("FZ-3" in s["step"] and "K-2" in " ".join(s["reasons"]) for s in shown["steps"])
