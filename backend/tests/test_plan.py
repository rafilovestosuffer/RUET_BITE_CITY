"""Tests of the plan kept with every case (core/plan.py): it changes only when the aim changes, says why, and shows a bank no more than the steps do.

Run from the backend folder: ..\\.venv\\Scripts\\python.exe -m pytest -q
"""
from test_decision_safety import SECOND, City, _at, _card, _change_rule, _report, play  # noqa: F401 (play is a fixture)

from app.api.views import case_detail
from app.core.records import load_case, step
from app.store import db


def _plan(run_key: str) -> dict:
    return load_case(run_key, "K-1")["state"]["plan"]


def test_money_that_moves_changes_the_plan_once_and_the_record_says_why(play):  # noqa: F811
    city, run_key = City(), "t:P-1:1"
    _report(run_key, claimed_refs=["TX-1001"])
    play(city, run_key)
    first = _plan(run_key)
    assert (first["version"], first["revisions"]) == (1, []) and first["aims"]["accounts"]["DW-5"]["amount"] == 25000
    play(city, run_key)
    assert _plan(run_key)["version"] == 1                      # looked at again, nothing new: the same plan
    city.accounts["DW-5"]["balance"] = 21000                   # 4,000 Tk leave while the bank still has the request
    city.transfers["DW-5"].insert(0, {"ref": "TX-3", "at": _at(6), "dir": "OUT", "amount": 4000, "other_bank": "CASH", "other": "CASH"})
    step(run_key, "K-1", "Watched account DW-5 moved money", "OUT 4,000 Tk (CASH)", banks=["DOEL"], actor="city")
    play(city, run_key)
    plan = _plan(run_key)
    assert plan["version"] == 2 and plan["revisions"][0]["changes"] == [{"account": "DW-5", "was": "freeze 25,000 Tk", "now": "freeze 21,000 Tk"}]
    assert plan["revisions"][0]["because"][0]["text"] == "Watched account DW-5 moved money: OUT 4,000 Tk (CASH)"


def test_a_changed_rule_and_a_dropped_payment_are_changes_of_plan(play):  # noqa: F811
    city, run_key = City(SECOND), "t:P-2:1"
    _report(run_key)
    play(city, run_key)
    play(city, run_key, {"claimed_refs": ["TX-1001"], "claimed_amount": 25000, "asked": {"TRANSACTION_ID": "AVAILABLE"}})
    last = _plan(run_key)["revisions"][-1]
    assert {"account": "DW-6", "was": "watch", "now": "no longer part of the case"} in last["changes"]
    assert {"account": None, "was": "follow 34,000 Tk", "now": "follow 25,000 Tk"} in last["changes"]
    _change_rule(run_key, "DW-C11", "DW-C12", "DOEL", _card("DW-C12"))
    db.run("UPDATE actions SET status='FAILED', error='WITHDRAWN' WHERE run_key=? AND type='REQUEST_FREEZE'", (run_key,))
    play(city, run_key)
    last = _plan(run_key)["revisions"][-1]
    assert last["changes"] == [{"account": "DW-5", "was": "under rule DW-C11", "now": "under rule DW-C12"}]
    assert "DOEL replaced DW-C11 with DW-C12" in last["because"][-1]["text"]


def test_the_plan_says_what_it_waits_for_and_a_bank_sees_only_its_own_part(play):  # noqa: F811
    city, run_key = City(), "t:P-3:1"
    _report(run_key, claimed_refs=["TX-1001"])
    play(city, run_key)
    whole = case_detail(run_key, "K-1", None)["plan"]
    assert whole["goal"] and whole["stage"] == "Waiting for the banks" and whole["close_by"][11:16] == "00:18"
    assert any("freeze of 25,000 Tk on DW-5" in w["text"] and "23:14" in w["text"] for w in whole["waiting"])
    assert any("own account of what happened" in m["text"] for m in whole["missing"])
    db.run("UPDATE cases SET banks='[\"BCB\",\"DOEL\",\"NEON\"]' WHERE run_key=?", (run_key,))
    other = case_detail(run_key, "K-1", "NEON")["plan"]
    text = db.dumps(other)
    assert "DW-5" not in text and "25,000" not in text and not other["missing"]          # NEON learns that something is open at DOEL, no more
    own = case_detail(run_key, "K-1", "DOEL")["plan"]
    assert any("DW-5" in w["text"] for w in own["waiting"]) and not own["missing"]          # what the caller is asked stays with the caller's bank


def test_a_third_bank_does_not_see_which_payment_the_caller_is_asked_about(play):  # noqa: F811
    city, run_key = City(SECOND), "t:P-4:1"
    _report(run_key)
    play(city, run_key)
    db.run("UPDATE cases SET banks='[\"BCB\",\"DOEL\",\"NEON\"]' WHERE run_key=?", (run_key,))
    assert "TX-1002" in db.dumps(case_detail(run_key, "K-1", "BCB")["plan"]["next"])
    assert "TX-1002" not in db.dumps(case_detail(run_key, "K-1", "NEON")["plan"])
