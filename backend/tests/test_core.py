"""Tests of the pure parts: phone removal, rule selection, freeze planning and money tracing.

Run from the backend folder: ..\\.venv\\Scripts\\python.exe -m pytest -q
They use a throw-away SQLite file, so no server and no city are needed.
"""
import asyncio
import os
import tempfile

os.environ["DATABASE_URL"] = ""
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="goldenhour-test-")

from app.core import rules  # noqa: E402
from app.core.trace import assess, trace  # noqa: E402
from app.privacy.redact import MASK, mask_text, scrub  # noqa: E402

rules.load_prepared_cards()
TODAY = "2027-01-01"
ALL = {rules.TRACE, rules.ACCOUNT_CHECK, rules.STATEMENT}


def test_phone_numbers_are_removed_but_ids_and_amounts_stay():
    text = "call 01712345678 or +8801812-345678, transfer TX-7043816 of 85000 Tk to BC-1029"
    masked = mask_text(text)
    assert "01712345678" not in masked and "345678" not in masked
    assert "TX-7043816" in masked and "85000" in masked and "BC-1029" in masked
    assert scrub({"phone": "01XXX-220871", "owner": "Sumon", "code": "569847"}) == {"phone": MASK, "owner": "Sumon", "code": "569847"}


def test_replaced_and_foreign_documents_have_no_force():
    bcb = [d["doc_id"] for d in rules.in_force("BCB", TODAY)]
    assert "BC-M04" in bcb and "BC-M03" not in bcb            # the 3rd edition was replaced
    for bank in ("BCB", "DOEL", "NEON", "OHB", "SKY"):
        policy = rules.policy_for(bank, TODAY)
        assert policy.permanent and policy.permanent["basis"] != "FC-02"   # the planted "emergency directive" is ignored


def test_each_bank_gets_its_own_rule():
    doel = rules.plan_freeze(rules.policy_for("DOEL", TODAY), 85000, {rules.TRACE}, "23:10")
    assert doel.ready and doel.basis == "DW-C11" and doel.parts == [50000, 35000]      # circular wins over manual; 50,000 per request

    neon_small = rules.plan_freeze(rules.policy_for("NEON", TODAY), 20000, {rules.TRACE}, "23:10")
    assert neon_small.ready and neon_small.basis == "NB-M03" and neon_small.kind == "PERMANENT"
    neon_large = rules.plan_freeze(rules.policy_for("NEON", TODAY), 50000, ALL, "23:10")
    assert neon_large.ready and neon_large.basis == "NB-C14" and neon_large.kind == "TEMPORARY"   # no police report yet
    neon_no_statement = rules.plan_freeze(rules.policy_for("NEON", TODAY), 50000, {rules.TRACE}, "23:10")
    assert not neon_no_statement.ready

    bcb = rules.plan_freeze(rules.policy_for("BCB", TODAY), 130000, ALL, "23:10")
    assert not bcb.ready and bcb.missing == [rules.APPROVAL] and bcb.single_request
    assert rules.plan_freeze(rules.policy_for("BCB", TODAY), 130000, ALL | {rules.APPROVAL}, "23:10").ready

    sky = rules.plan_freeze(rules.policy_for("SKY", TODAY), 35000, {rules.TRACE}, "23:10")
    assert not sky.ready and rules.STATEMENT in sky.missing


def test_night_channel_only_in_night_hours():
    policy = rules.policy_for("OHB", TODAY)
    assert rules.plan_freeze(policy, 20000, ALL, "23:40").channel == "NIGHT"
    assert rules.plan_freeze(policy, 20000, ALL, "02:00").channel == "NIGHT"
    assert rules.plan_freeze(policy, 20000, ALL, "23:10").channel is None
    assert rules.plan_freeze(policy, 20000, ALL, "23:10", {"WRONG_CHANNEL"}).channel == "NIGHT"   # the bank's answer wins


class FakeCity:
    """Rahima's case from the problem statement: 85,000 Tk into a student account, then split to two banks."""

    accounts = {
        "BC-2207": {"account_id": "BC-2207", "bank": "BCB", "view": "FULL", "type": "STUDENT", "opened": "2024-03-11", "balance": 3983,
                    "freezes": [], "sim_changed": None, "monthly": [{"month": "2026-12", "in": 9000, "out": 8800, "count": 7},
                                                                     {"month": "2027-01", "in": 85000, "out": 85000, "count": 3}]},
        "NB-4471": {"account_id": "NB-4471", "bank": "NEON", "view": "FULL", "type": "SALARY", "opened": "2021-01-05", "balance": 60000,
                    "freezes": [], "sim_changed": None, "monthly": []},
        "DW-0090": {"account_id": "DW-0090", "bank": "DOEL", "view": "FULL", "type": "PERSONAL", "opened": "2022-06-01", "balance": 35000,
                    "freezes": [], "sim_changed": None, "monthly": []},
    }
    transfers = {
        "BC-2207": [
            {"ref": "TX-3", "at": "2027-01-01T23:05:00+06:00", "dir": "OUT", "amount": 35000, "other_bank": "DOEL", "other": "DW-0090"},
            {"ref": "TX-2", "at": "2027-01-01T23:04:00+06:00", "dir": "OUT", "amount": 46017, "other_bank": "NEON", "other": "NB-4471"},
            {"ref": "TX-1", "at": "2027-01-01T23:01:00+06:00", "dir": "IN", "amount": 85000, "other_bank": "BCB", "other": "BC-1029"}],
        "NB-4471": [{"ref": "TX-2", "at": "2027-01-01T23:04:00+06:00", "dir": "IN", "amount": 46017, "other_bank": "BCB", "other": "BC-2207"}],
        "DW-0090": [{"ref": "TX-3", "at": "2027-01-01T23:05:00+06:00", "dir": "IN", "amount": 35000, "other_bank": "BCB", "other": "BC-2207"}],
    }

    async def account(self, run_id, account_id):
        return self.accounts[account_id]

    async def account_transfers(self, run_id, account_id, since=None):
        return self.transfers[account_id]

    async def transfer(self, run_id, ref):
        return None


SEED = {"ref": "TX-1", "at": "2027-01-01T23:01:00+06:00", "amount": 85000, "from_account": "BC-1029", "from_bank": "BCB",
        "to_account": "BC-2207", "to_bank": "BCB"}


def test_trace_follows_only_the_stolen_amount():
    holdings = asyncio.run(trace(FakeCity(), "R-1", [SEED]))
    first, neon, doel = holdings["BC-2207"], holdings["NB-4471"], holdings["DW-0090"]
    assert (first.received, first.resting, first.moved) == (85000, 3983, 81017)
    assert (neon.received, neon.resting) == (46017, 46017)       # its own 13,983 Tk is never counted as stolen
    assert (doel.received, doel.resting) == (35000, 35000)
    assert sum(h.resting for h in holdings.values()) == 85000    # nothing is counted twice
    assert neon.hop == 2 and neon.available == 60000


def test_one_warning_sign_proves_nothing():
    holdings = asyncio.run(trace(FakeCity(), "R-1", [SEED]))
    usual = {"account_type": "student", "monthly_in_max": 20000, "largest_payment": 10000}
    first = assess(holdings["BC-2207"], usual, "2027-01-01T23:10:00+06:00")
    assert first["verdict"] == "SUSPECT" and len(first["suspicious"]) >= 2
    quiet = assess(holdings["DW-0090"], None, "2027-01-01T23:10:00+06:00")
    assert quiet["verdict"] == "UNCLEAR"                          # no sign on its own record: watched, not frozen, until a second sign


def test_two_victims_of_the_same_account_are_linked():
    """Optional task "linked cases": records connect victims whose money went to the same criminal account."""
    from app.core import engine
    from app.core.records import load_case, new_case
    from app.core.trace import Holding
    from app.store import db

    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen) VALUES ('t:R-1:1', 't', 'R-1', 1, 0) ON CONFLICT DO NOTHING")
    for case_id, victim, ref in (("K-1", "BC-1", "TX-A"), ("K-2", "NB-2", "TX-B")):
        seed = {"ref": ref, "at": "2027-01-01T23:00:00+06:00", "amount": 10000, "from_account": victim, "from_bank": "BCB",
                "to_account": "DW-9", "to_bank": "DOEL"}
        case = new_case("t:R-1:1", case_id, "THEFT", "BCB", "C-" + case_id, {"transfers": {ref: seed}, "accounts": {"DW-9": {"decision": "FREEZE"}}}, "")
        engine._snapshot(case, {"DW-9": Holding(account_id="DW-9", bank="DOEL", hop=1, inflows={ref: 10000}, received=10000, resting=10000)})
        from app.core.records import save_case
        save_case(case)
    assert load_case("t:R-1:1", "K-1")["linked"] == ["K-2"]
    assert load_case("t:R-1:1", "K-2")["linked"] == ["K-1"]


def test_a_bank_that_is_down_gets_the_same_request_again_never_a_second_one():
    """503 / 504 from a bank: the action is kept, retried with the same key, and sent exactly once in the end."""
    from app.city.client import CityError
    from app.core import engine
    from app.core.records import new_case
    from app.store import db

    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen) VALUES ('t:R-2:1', 't', 'R-2', 1, 0) ON CONFLICT DO NOTHING")
    case = new_case("t:R-2:1", "K-1", "THEFT", "OHB", "C-1", {}, "")
    seen: list[str] = []

    class DownThenUp:
        async def start_action(self, run_id, case_id, body, idem):
            seen.append(idem)
            if len(seen) < 3:
                raise CityError(504 if len(seen) == 1 else 503, "BANK_TIMEOUT" if len(seen) == 1 else "BANK_UNAVAILABLE", "down")
            return {"action_id": "A-1", "ready_at": "2027-01-01T23:20:00+06:00"}

    real, engine.city = engine.city, DownThenUp()
    try:
        body = {"account_id": "OH-1", "amount": 5000, "basis": "OH-M05", "evidence": ["TX-1", "OH-1"]}
        results = [asyncio.run(engine.issue(case, "REQUEST_FREEZE", body, "freeze:OH-1:0", "test", ["OHB"])) for _ in range(4)]
    finally:
        engine.city = real
    assert results == [False, False, True, True]          # two failures, one success, then nothing more is sent
    assert len(seen) == 3 and len(set(seen)) == 1         # the same idempotency key every time
    row = db.row("SELECT status, action_id, tries FROM actions WHERE run_key='t:R-2:1'")
    assert (row["status"], row["action_id"], row["tries"]) == ("SENT", "A-1", 2)
    assert db.row("SELECT COUNT(*) AS c FROM failures WHERE run_key='t:R-2:1'")["c"] == 2   # both failures are on record
