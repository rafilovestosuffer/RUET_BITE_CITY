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
    cleaned = scrub({"phone": "01XXX-220871", "owner": "Sumon", "code": "569847"})
    assert cleaned["phone"] == MASK and cleaned["owner"] == "Sumon"
    assert cleaned["code"].startswith("otp:") and "569847" not in cleaned["code"]        # a one-time code is stored only as a one-way token
    for number in ("+880 1712-345678", "+88 017 1234 5678", "017-1234-5678", "8801712345678", "০১৭১২৩৪৫৬৭৮", "+880 (17) 1234 5678"):
        assert MASK in mask_text(f"call me on {number} please"), number
    for safe in ("TX-7043816", "BC-1029", "85000 Tk", "1,30,000", "2027-01-01T23:10:00+06:00", "FZ-7434"):
        assert mask_text(safe) == safe, safe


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
    assert db.row("SELECT COUNT(*) AS c FROM failures WHERE run_key='t:R-2:1'")["c"] == 1   # one failure row per action, not one per attempt


# ---- regressions for the independent review of 10:40 -------------------------------------------------

def test_a_police_report_must_match_both_the_transfer_and_its_amount():
    from app.core.engine import judge_file
    state = {"transfers": {"TX-1": {"amount": 5000}, "TX-2": {"amount": 3000}}}
    assert judge_file({"transfer_refs": ["TX-1"], "amount": 5000}, state)[0] == "VERIFIED"
    assert judge_file({"transfer_refs": ["TX-1", "TX-2"], "amount": 8000}, state)[0] == "VERIFIED"  # both named, and their total
    assert judge_file({"transfer_refs": ["TX-1"], "amount": 8000}, state)[0] == "CONTRADICTORY"      # one named, but the total of two
    assert judge_file({"transfer_refs": ["TX-1"], "amount": 99999}, state)[0] == "CONTRADICTORY"  # right id, wrong amount
    assert judge_file({"transfer_refs": ["TX-9"], "amount": 5000}, state)[0] == "UNRELATED"       # right amount, unrelated id
    assert judge_file({"transfer_refs": [], "amount": 5000}, state)[0] == "PARTIAL"               # an amount alone identifies nothing
    assert judge_file({"transfer_refs": ["TX-1"], "unread": True}, state)[0] == "UNREADABLE"
    assert judge_file({"transfer_refs": ["TX-1"], "amount": 5000}, {})[0] == "PENDING_LEDGER_MATCH"


def test_a_result_applied_twice_changes_nothing_the_second_time():
    """A crash between storing a result and finishing it replays the event: the effects must not double."""
    from app.core import engine
    from app.core.records import load_case, new_case
    from app.store import db

    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen) VALUES ('t:R-4:1', 't', 'R-4', 1, 0) ON CONFLICT DO NOTHING")
    new_case("t:R-4:1", "K-1", "THEFT", "NEON", "C-1", {"accounts": {"NB-1": {"bank": "NEON", "lessons": [], "barred": [], "said": ""}}}, "")
    body = {"type": "REQUEST_FREEZE", "account_id": "NB-1", "amount": 7000, "basis": "NB-M03", "evidence": ["TX-1"]}
    db.run("INSERT INTO actions (idem, run_key, case_id, type, body, status, action_id, created) VALUES ('i1','t:R-4:1','K-1','REQUEST_FREEZE',?, 'SENT','A-1',0)", (db.dumps(body),))
    result = {"status": "ACCEPTED", "freeze_id": "FZ-1", "kind": "PERMANENT"}
    asyncio.run(engine.apply_result("t:R-4:1", "A-1", result))
    db.run("UPDATE actions SET status='SENT' WHERE idem='i1'")          # as if the process died before the last line
    asyncio.run(engine.apply_result("t:R-4:1", "A-1", result))
    assert db.row("SELECT COUNT(*) AS c, SUM(amount) AS total FROM freezes WHERE run_key='t:R-4:1'") == {"c": 1, "total": 7000}
    assert db.row("SELECT status FROM actions WHERE idem='i1'")["status"] == "DONE"
    assert load_case("t:R-4:1", "K-1")["status"] == "OPEN"


def test_a_caller_who_failed_the_identity_check_is_told_nothing():
    from app.core import explain
    from app.core.records import new_case
    from app.store import db

    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen) VALUES ('t:R-5:1', 't', 'R-5', 1, 0) ON CONFLICT DO NOTHING")
    case = new_case("t:R-5:1", "K-1", "RELEASE", "BCB", "C-9", {"language": "en", "caller_owns": False,
                    "freeze": {"freeze_id": "FZ-7", "account_id": "BC-5555", "amount": 42000, "bank": "BCB"}}, "")
    to_caller, _ = asyncio.run(explain.closing_texts(case, "RELEASE_REFUSED", ["this sender never paid the account before"], [], use_model=False))
    for secret in ("BC-5555", "42000", "42,000", "FZ-7", "never paid", "freeze stays"):
        assert secret not in to_caller, secret
    assert to_caller == explain.NOT_OWNER["en"]


def test_a_bank_sees_other_banks_accounts_only_masked_and_as_separate_nodes():
    from app.api.views import case_detail
    from app.core.records import new_case, save_case, step
    from app.store import db

    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen) VALUES ('t:R-6:1', 't', 'R-6', 1, 0) ON CONFLICT DO NOTHING")
    seed = {"ref": "TX-1", "at": "2027-01-01T23:00:00+06:00", "amount": 9000, "from_account": "BC-1000", "from_bank": "BCB", "to_account": "NB-2000", "to_bank": "NEON"}
    graph = {"nodes": [{"account": "NB-2000", "bank": "NEON", "hop": 1, "received": 9000, "resting": 0, "moved": 9000, "frozen": 0, "via": ["TX-1"]},
                       {"account": "DW-3001", "bank": "DOEL", "hop": 2, "received": 4000, "resting": 4000, "moved": 0, "frozen": 4000, "via": ["TX-2"]},
                       {"account": "DW-3002", "bank": "DOEL", "hop": 2, "received": 5000, "resting": 5000, "moved": 0, "frozen": 0, "via": ["TX-3"]}],
             "edges": [{"ref": "TX-1", "from": "BC-1000", "from_bank": "BCB", "to": "NB-2000", "to_bank": "NEON", "amount": 9000, "at": ""},
                       {"ref": "TX-2", "from": "NB-2000", "from_bank": "NEON", "to": "DW-3001", "to_bank": "DOEL", "amount": 4000, "at": ""},
                       {"ref": "TX-3", "from": "NB-2000", "from_bank": "NEON", "to": "DW-3002", "to_bank": "DOEL", "amount": 5000, "at": ""}]}
    case = new_case("t:R-6:1", "K-1", "THEFT", "BCB", "C-1", {"transfers": {"TX-1": seed}, "map": graph}, "theft from BC-1000")
    case["banks"] = ["BCB", "DOEL", "NEON"]
    save_case(case)
    step("t:R-6:1", "K-1", "Asked DOEL to freeze 4,000 Tk on DW-3001", "request sent under DW-C11", evidence=["TX-2", "DW-3001"], banks=["DOEL"])
    step("t:R-6:1", "K-1", "Traced the money", "NB-2000 (NEON) got 9,000; DW-3001 (DOEL) got 4,000", evidence=["TX-1", "NB-2000", "DW-3001"], banks=["BCB", "DOEL", "NEON"])

    seen = db.dumps(case_detail("t:R-6:1", "K-1", bank="NEON"))
    for foreign in ("DW-3001", "DW-3002", "BC-1000", "request sent under"):
        assert foreign not in seen, foreign
    assert "NB-2000" in seen
    nodes = case_detail("t:R-6:1", "K-1", bank="NEON")["map"]["nodes"]
    assert len({n["id"] for n in nodes}) == 3 and len({n["account"] for n in nodes}) == 2     # two masked accounts, still two nodes
    assert case_detail("t:R-6:1", "K-1", bank="OHB") is None                                  # a bank that is not in the case gets nothing


def test_signs_that_are_the_same_event_or_normal_for_an_agent_do_not_count_twice():
    from app.core.trace import Holding
    now = "2027-01-01T23:30:00+06:00"
    passing = Holding(account_id="X", bank="BCB", hop=1, info={"type": "PERSONAL", "opened": "2020-01-01", "monthly": []},
                      inflows={"TX-1": 10000}, received=10000, moved=9400, resting=600, first_out_minutes=3, arrival="2027-01-01T23:00:00+06:00")
    judged = assess(passing, None, now)
    assert len(judged["suspicious"]) == 1 and judged["verdict"] == "UNCLEAR"      # fast pass-through and its small remainder are one sign
    sim_only = Holding(account_id="Y", bank="BCB", hop=1, info={"type": "PERSONAL", "opened": "2020-01-01", "monthly": [], "sim_changed": "2026-12-30"},
                       inflows={"TX-1": 10000}, received=10000, resting=10000, arrival="2027-01-01T23:25:00+06:00")
    assert assess(sim_only, None, now)["suspicious"] == []                         # a recent SIM change alone is not a sign (City Notice 2)


# ---- regressions for the second independent review (11:04) ------------------------------------------

def test_a_police_report_without_an_amount_is_incomplete():
    from app.core.engine import judge_file
    state = {"transfers": {"TX-1": {"amount": 5000}}}
    assert judge_file({"kind": "POLICE_REPORT", "transfer_refs": ["TX-1"], "amount": 0}, state)[0] == "INCOMPLETE"
    assert judge_file({"kind": "SMS", "transfer_refs": ["TX-1"], "amount": 0}, state)[0] == "VERIFIED"


def test_a_one_time_code_in_the_callers_text_is_tokenised_before_it_is_stored():
    from app.core.pipeline import protect_codes
    from app.privacy.redact import code_token, hide_codes
    event = protect_codes({"kind": "CALLER_UPDATE", "info": "ONE_TIME_CODE", "text": "amar code 569847", "message_id": "M-1"})
    assert "569847" not in event["text"] and code_token("569847") in event["text"]
    assert code_token("৫৬৯৮৪৭") == code_token("569847") and "569847" not in hide_codes("code ৫৬৯৮৪৭")
    other = {"kind": "CALLER_UPDATE", "info": "AMOUNT_AND_TIME", "text": "85000 taka, 11:10"}
    assert protect_codes(other) == other                       # amounts in other answers are left alone


def test_only_an_active_permanent_freeze_counts_as_saved():
    from app.core import engine
    from app.core.records import new_case
    from app.store import db
    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen) VALUES ('t:R-7:1', 't', 'R-7', 1, 0) ON CONFLICT DO NOTHING")
    case = new_case("t:R-7:1", "K-1", "THEFT", "BCB", "C-1", {}, "")
    for fid, kind, status, amount in (("F1", "PERMANENT", "STARTING", 5000), ("F2", "PERMANENT", "ACTIVE", 3000), ("F3", "TEMPORARY", "ACTIVE", 2000),
                                      ("F4", "PERMANENT", "RELEASED", 900), ("F5", "TEMPORARY", "LAPSED", 800)):
        db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status) VALUES ('t:R-7:1',?,?,?,?,?,?,?)",
               (fid, "K-1", "BC-1", "BCB", amount, kind, status))
    permanent, held, _ = engine._totals(case)
    assert (permanent, held) == (3000, 7000)                   # starting and temporary money is held, not saved; released and lapsed is neither


def test_a_replayed_result_leaves_one_timeline_entry():
    from app.core import engine
    from app.core.records import new_case
    from app.store import db
    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen) VALUES ('t:R-8:1', 't', 'R-8', 1, 0) ON CONFLICT DO NOTHING")
    new_case("t:R-8:1", "K-1", "THEFT", "NEON", "C-1", {"accounts": {"NB-1": {"bank": "NEON", "lessons": [], "barred": [], "said": ""}}}, "")
    body = {"type": "REQUEST_FREEZE", "account_id": "NB-1", "amount": 7000, "basis": "NB-M03", "evidence": ["TX-1"]}
    db.run("INSERT INTO actions (idem, run_key, case_id, type, body, status, action_id, created) VALUES ('i8','t:R-8:1','K-1','REQUEST_FREEZE',?, 'SENT','A-8',0)", (db.dumps(body),))
    result = {"status": "ACCEPTED", "freeze_id": "FZ-8", "kind": "PERMANENT"}
    asyncio.run(engine.apply_result("t:R-8:1", "A-8", result))
    db.run("UPDATE actions SET status='SENT' WHERE idem='i8'")
    asyncio.run(engine.apply_result("t:R-8:1", "A-8", result))
    assert db.row("SELECT COUNT(*) AS c FROM case_steps WHERE run_key='t:R-8:1' AND step LIKE '%accepted the freeze%'")["c"] == 1
    assert db.row("SELECT COUNT(*) AS c FROM freezes WHERE run_key='t:R-8:1'")["c"] == 1


# ---- regressions for the third independent review (11:24) -------------------------------------------

def test_a_transfer_named_only_in_an_attachment_does_not_enlarge_the_theft():
    """TX-1 (5,000, the caller's) is reported; a file also names TX-2 (8,000, someone else's). The theft stays 5,000."""
    from app.core import engine
    from app.core.records import new_case
    from app.store import db

    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen, starts_at) VALUES ('t:R-9:1', 't', 'R-9', 1, 0, '2027-01-01T23:00:00+06:00') ON CONFLICT DO NOTHING")
    ledger = {"TX-1": {"ref": "TX-1", "at": "2027-01-01T22:50:00+06:00", "amount": 5000, "from_account": "BC-1", "from_bank": "BCB", "to_account": "NB-9", "to_bank": "NEON"},
              "TX-2": {"ref": "TX-2", "at": "2027-01-01T22:52:00+06:00", "amount": 8000, "from_account": "OH-7", "from_bank": "OHB", "to_account": "DW-3", "to_bank": "DOEL"},
              "TX-3": {"ref": "TX-3", "at": "2027-01-01T22:51:00+06:00", "amount": 2000, "from_account": "BC-1", "from_bank": "BCB", "to_account": "NB-9", "to_bank": "NEON"}}

    class Ledger:
        async def transfer(self, run_id, ref):
            return ledger.get(ref)

        async def account_transfers(self, run_id, account, since=None):
            return []

    state = {"claimed_refs": ["TX-1"], "caller_accounts": ["BC-1"], "leads": [{"ref": "TX-2", "source": "the file gd.pdf", "status": "NEW"},
                                                                               {"ref": "TX-3", "source": "the file gd.pdf", "status": "NEW"}]}
    case = new_case("t:R-9:1", "K-1", "THEFT", "BCB", "C-1", state, "")
    real, engine.city = engine.city, Ledger()
    try:
        asyncio.run(engine._find_seeds(case))
    finally:
        engine.city = real
    s = case["state"]
    assert set(s["transfers"]) == {"TX-1", "TX-3"}                          # the caller's own transfer a minute later joins; the stranger's does not
    assert {x["ref"]: x["status"] for x in s["leads"]} == {"TX-2": "NOT_PART", "TX-3": "ACCEPTED"}
    # and the file cannot verify itself through a transfer it brought in: TX-2 is not part of the case
    assert engine.judge_file({"kind": "POLICE_REPORT", "transfer_refs": ["TX-2"], "amount": 8000}, s)[0] == "UNRELATED"
    assert engine.judge_file({"kind": "POLICE_REPORT", "transfer_refs": ["TX-1"], "amount": 13000}, s)[0] == "CONTRADICTORY"


def test_a_replacement_rule_that_cannot_be_read_allows_nothing():
    """The withdrawn document's permissions are never copied under the new id."""
    from app.core import pipeline
    from app.store import db

    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen, starts_at) VALUES ('t:R-10:1', 't', 'R-10', 1, 0, '2027-01-01T23:00:00+06:00') ON CONFLICT DO NOTHING")
    assert rules.policy_for("DOEL", TODAY, "t:R-10:1").permanent["basis"] == "DW-C11"

    async def no_model(*args, **kwargs):
        return None

    spawned = []
    real_extract, real_spawn = pipeline.extract_card, pipeline.spawn
    pipeline.extract_card, pipeline.spawn = no_model, lambda coro: (spawned.append(1), coro.close())
    try:
        asyncio.run(pipeline.on_rule_change("t:R-10:1", {"bank": "DOEL", "withdrawn": "DW-C11", "at": "2027-01-01T23:20:00+06:00", "freezes_under_review": [],
                                                          "document": {"id": "DW-C12", "issuer": "DOEL", "title": "Circular 12", "issued": "2027-01-01",
                                                                       "effective": "2027-01-01", "replaces": "DW-C11", "body": "New freezes are suspended."}}))
    finally:
        pipeline.extract_card, pipeline.spawn = real_extract, real_spawn
    policy = rules.policy_for("DOEL", TODAY, "t:R-10:1")
    assert policy.permanent is None or policy.permanent["basis"] not in ("DW-C11", "DW-C12")     # neither the withdrawn rule nor a copy of it
    assert not rules.plan_freeze(policy, 5000, {rules.TRACE}, "23:30").basis in ("DW-C11", "DW-C12")
    assert spawned == [1]                                                                         # it is read again later
    assert rules.policy_for("DOEL", TODAY, None).permanent["basis"] == "DW-C11"                   # other runs are untouched
    assert any(d.get("text") == "New freezes are suspended." for d in rules._library("t:R-10:1") if d["doc_id"] == "DW-C12")


def test_a_reversal_the_bank_refuses_is_reported_as_still_frozen():
    from app.core import engine
    from app.core.records import load_case, new_case
    from app.store import db

    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen, starts_at, ends_at, spm) VALUES ('t:R-11:1', 't', 'R-11', 1, 0, '2027-01-01T23:00:00+06:00', '2027-01-02T00:30:00+06:00', 9) ON CONFLICT DO NOTHING")
    case = new_case("t:R-11:1", "K-1", "THEFT", "BCB", "C-1", {"language": "en", "caller_owns": True, "story": "GOODS_DISPUTE", "stories": ["GOODS_DISPUTE"],
                    "transfers": {"TX-1": {"ref": "TX-1", "amount": 5000, "at": "2027-01-01T23:00:00+06:00", "from_account": "BC-1", "from_bank": "BCB", "to_account": "BC-2", "to_bank": "BCB"}}}, "")
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, evidence) VALUES ('t:R-11:1','FZ-1','K-1','BC-2','BCB',5000,'PERMANENT','ACTIVE',?)", (db.dumps(["TX-1"]),))
    sent, closed = [], []

    class Bank:
        async def transfer(self, run_id, ref):
            return None

        async def account_transfers(self, run_id, account, since=None):
            return []

        async def start_action(self, run_id, case_id, body, idem):
            sent.append(body)
            return {"action_id": f"A-{len(sent)}", "ready_at": "2027-01-01T23:12:00+06:00"}

        async def close_case(self, run_id, case_id, outcome, to_caller, to_bank, evidence):
            closed.append((outcome, to_bank))
            return {}

    async def play():
        await engine.advance("t:R-11:1", "K-1")                                            # asks for the reversal, does not close
        assert [b["type"] for b in sent] == ["RELEASE_FREEZE"] and not closed
        await engine.apply_result("t:R-11:1", "A-1", {"status": "REJECTED", "reason": "EVIDENCE_MISSING"})
        await engine.advance("t:R-11:1", "K-1")                                            # nothing new to show: the refusal is final

    real, real_ask = engine.city, engine.explain.ask_json

    async def no_model(*args, **kwargs):
        return None

    engine.city, engine.explain.ask_json = Bank(), no_model
    try:
        asyncio.run(play())
    finally:
        engine.city, engine.explain.ask_json = real, real_ask
    case = load_case("t:R-11:1", "K-1")
    assert closed and closed[0][0] == "REJECTED" and "STILL IN PLACE" in closed[0][1]      # the bank is told plainly
    assert case["urgent"] == 1 and case["state"]["undo"]["FZ-1"]["status"] == "REFUSED"
    assert db.row("SELECT status FROM freezes WHERE run_key='t:R-11:1'")["status"] == "ACTIVE"   # never shown as lifted
    assert len(sent) == 1                                                                   # not asked twice with the same evidence


def test_the_money_breakdown_never_overlaps_and_never_invents_a_cash_out():
    from app.core.explain import money_breakdown
    from app.core.records import new_case
    from app.store import db

    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen) VALUES ('t:R-12:1', 't', 'R-12', 1, 0) ON CONFLICT DO NOTHING")
    nodes = [{"account": "A", "bank": "NEON", "resting": 3374, "frozen": 3374, "decision": "FREEZE", "cash_out": 0},
             {"account": "B", "bank": "OHB", "resting": 46201, "frozen": 46201, "decision": "FREEZE", "cash_out": 0},
             {"account": "C", "bank": "OHB", "resting": 70, "frozen": 0, "decision": "NO_FREEZE", "cash_out": 0},
             {"account": "D", "bank": "NEON", "resting": 355, "frozen": 0, "decision": "WATCH", "cash_out": 0}]
    case = new_case("t:R-12:1", "K-1", "THEFT", "BCB", "C-1", {"stolen": 50000, "map": {"nodes": nodes, "edges": []}}, "")
    for fid, amount in (("F1", 3374), ("F2", 46201)):
        db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status) VALUES ('t:R-12:1',?,?,?,?,?,'PERMANENT','ACTIVE')", (fid, "K-1", "X", "NEON", amount))
    m = money_breakdown(case)
    assert (m["frozen"], m["honest"], m["watched"], m["cash"], m["unknown"]) == (49575, 70, 355, 0, 0)
    assert m["frozen"] + m["honest"] + m["watched"] + m["cash"] + m["unknown"] == m["reported"] == 50000


def test_more_phone_formats_and_a_bare_code_that_overtook_its_action():
    from app.core.pipeline import protect_codes
    for number in ("phone-01712345678", "017/1234/5678", "+880_1712_345678"):
        assert MASK in mask_text(number), number
    event = protect_codes({"kind": "ACTION_RESULT", "run_id": "R-99", "action_id": "A-unknown", "result": {"status": "AVAILABLE", "text": "569847"}})
    assert "569847" not in event["result"]["text"]
    kept = protect_codes({"kind": "ACTION_RESULT", "run_id": "R-99", "action_id": "A-unknown", "result": {"status": "AVAILABLE", "text": "ami 85000 taka pathaisi rat 11tar dike, bujhte parini"}})
    assert "85000" in kept["result"]["text"]                       # an ordinary answer is not mistaken for a code


def test_a_stalled_case_does_not_keep_another_customers_case_from_opening():
    """The intake lock covers only finding and opening the case; the slow work of one case runs outside it."""
    from app.core import pipeline
    from app.store import db

    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen, starts_at) VALUES ('t:R-13:1', 't', 'R-13', 1, 0, '2027-01-01T23:00:00+06:00') ON CONFLICT DO NOTHING")
    opened: list[str] = []

    class City:
        async def open_case(self, run_id, message_ids):
            opened.append(message_ids[0])
            return f"K-{len(opened)}"

    async def play():
        stall, order = asyncio.Event(), []

        async def slow_advance(run_key, case_id, **kwargs):
            if case_id == "K-1":
                await stall.wait()                 # the first case hangs on a slow bank or file
            order.append(case_id)

        def message(mid, customer, account):
            return {"id": mid, "run_id": "R-13", "bank": "BCB", "text": "", "attachments": [], "customer": {"id": customer, "name": customer, "accounts": [account]}}

        real_city, real_advance = pipeline.city, pipeline.advance
        pipeline.city, pipeline.advance = City(), slow_advance
        try:
            first = asyncio.create_task(pipeline.theft_intake("t:R-13:1", message("M-1", "C-1", "BC-1"), {"story": "TRICKED"}, ["TX-100"]))
            await asyncio.sleep(0.05)
            second = await asyncio.wait_for(pipeline.theft_intake("t:R-13:1", message("M-2", "C-2", "BC-2"), {"story": "TRICKED"}, ["TX-200"]), timeout=2)
            assert second == "case" and order == ["K-2"] and not first.done()      # the second case opened and moved while the first hangs
            stall.set()
            assert await first == "case"
        finally:
            pipeline.city, pipeline.advance = real_city, real_advance

    asyncio.run(play())
    assert opened == ["M-1", "M-2"]


def test_amounts_written_with_a_unit_are_read_by_patterns():
    doc = {"id": "DW-C20", "title": "Circular 20"}
    english = rules.read_by_patterns(doc, "Freeze requests need a trace. At most 1.5 lakh taka per request; send separate requests for more.", None)
    assert english["freeze"]["max_per_request"] == 150_000
    bangla = rules.read_by_patterns(doc, "ফ্রিজের অনুরোধে ট্রেস লাগবে। ২৫ হাজার টাকার বেশি হলে জিডি কপি লাগবে।", None)
    assert bangla["freeze"]["police_report_above"] == 25_000
    plain = rules.read_by_patterns(doc, "Freeze requests need a trace. At most 50,000 Tk per request; send separate requests for more.", None)
    assert plain["freeze"]["max_per_request"] == 50_000


def test_many_parts_of_one_large_freeze_do_not_use_up_the_retries():
    from app.core.engine import _requests_refused
    from app.store import db
    case = {"run_key": "t:R-9:1", "case_id": "K-1"}
    for i in range(40):     # 20 lakh split into 40 accepted parts of 50,000
        db.run("INSERT INTO actions (idem, run_key, case_id, type, body, status, result, created) VALUES (?,?,?,?,?,?,?,0)",
               (f"part{i}", "t:R-9:1", "K-1", "REQUEST_FREEZE", db.dumps({"account_id": "DW-1", "amount": 50_000}), "DONE",
                db.dumps({"status": "ACCEPTED"})))
    assert _requests_refused(case, "DW-1") == 0
    db.run("INSERT INTO actions (idem, run_key, case_id, type, body, status, result, created) VALUES (?,?,?,?,?,?,?,0)",
           ("part40", "t:R-9:1", "K-1", "REQUEST_FREEZE", db.dumps({"account_id": "DW-1", "amount": 50_000}), "DONE",
            db.dumps({"status": "REJECTED", "reason": "WRONG_CHANNEL"})))
    db.run("INSERT INTO actions (idem, run_key, case_id, type, body, status, created) VALUES (?,?,?,?,?,?,0)",
           ("part41", "t:R-9:1", "K-1", "REQUEST_FREEZE", db.dumps({"account_id": "DW-1", "amount": 50_000}), "FAILED"))
    assert _requests_refused(case, "DW-1") == 2
    assert _requests_refused(case, "DW-2") == 0
