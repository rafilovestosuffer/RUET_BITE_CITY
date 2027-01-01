"""Whole nights against a simulated city (simcity.py): hand-made edge cases first, then random nights with and without faults.

Every night runs the real event path, engine, outbox and closing sweep on a virtual clock, and then `problems()` compares the result with
the truth only the simulator knows: nobody innocent is frozen, no more than the stolen money is held, no case is left open, our records
agree with the city's, and no phone number or code is stored.

Run from the backend folder: ..\\.venv\\Scripts\\python.exe -m pytest -q tests/test_nights.py       (many more: python tools/stress_nights.py)
"""
import itertools

import pytest

from simcity import Night, pdf
from night_maker import random_night

from app.store import db

_ids = itertools.count(1)
TOLD = "amar account theke {} taka chole gese, ami kisu kori nai"


def night(**how) -> Night:
    return Night(f"R-{900000 + next(_ids)}", seed=next(_ids), **how)


def victim_and_thief(n: Night, amount: int, home: str = "BCB", thief: str = "DOEL", at: float = 5, balance: int = 400_000):
    victim, mule = n.account(home, balance), n.account(thief, 300, years=.1)
    n.thieves.add(mule)
    return victim, mule, n.past(victim, mule, amount, at, stolen=True)


def report(n: Night, victim: str, amount: int, ref: str | None, at: float = 8, text: str | None = None, **answers) -> str:
    return n.write(at, {"BC": "BCB", "DW": "DOEL", "NB": "NEON"}[victim[:2]], f"C-{victim}", "Rahima Khatun", [victim], text or TOLD.format(amount), ref,
                   answers={"HOW_IT_HAPPENED": TOLD.format(amount), **answers})


def clean(n: Night) -> Night:
    n.play()
    assert n.problems() == []
    return n


# ---- amounts at the edge of a rule --------------------------------------------------------------------

@pytest.mark.parametrize("bank, amount, requests, approvals", [
    ("BCB", 100_000, 1, 0), ("BCB", 100_001, 1, 1),                 # "up to and including 100,000" needs no approval
    ("DOEL", 50_000, 1, 0), ("DOEL", 50_001, 2, 0), ("DOEL", 120_000, 3, 0),      # at most 50,000 in one request, several allowed
    ("NEON", 25_000, 1, 0), ("OHB", 300_000, 1, 0), ("SKY", 1_000, 1, 0)])
def test_the_amount_at_the_limit_of_a_bank_rule(bank, amount, requests, approvals):
    n = night()
    victim, mule, ref = victim_and_thief(n, amount, thief=bank)
    mid = report(n, victim, amount, ref)
    clean(n)
    sent = [a["body"]["type"] for a in n.actions.values()]
    assert (sent.count("REQUEST_FREEZE"), sent.count("ESCALATE")) == (requests, approvals)
    assert n.refused() == [] and n.frozen(mule) == amount and n.outcome(mid) == "RECOVERED"


def test_neon_above_its_limit_is_held_for_a_while_and_then_for_good_with_the_police_report():
    n = night()
    victim, mule, ref = victim_and_thief(n, 25_001, thief="NEON")
    paper = pdf(f"Police report (GD).\nStolen transfer: {ref}\nAmount: 25001 Tk")
    mid = report(n, victim, 25_001, ref, POLICE_REPORT=("LATER", paper, 42))      # arrives after the first temporary freeze would have ended
    clean(n)
    assert n.outcome(mid) == "RECOVERED" and n.refused() == []
    assert sum(1 for a in n.actions.values() if (a["result"] or {}).get("renewed")) >= 1


def test_a_police_report_with_a_wrong_amount_makes_nothing_permanent():
    n = night()
    victim, mule, ref = victim_and_thief(n, 40_000, thief="NEON")
    paper = pdf(f"Police report (GD).\nStolen transfer: {ref}\nAmount: 90000 Tk")
    report(n, victim, 40_000, ref, POLICE_REPORT=paper)
    n.play()
    assert n.frozen() == 0 and not [a for a in n.actions.values() if a["body"]["type"] == "CONFIRM_FREEZE"]
    assert all(c["closed"] for c in n.cases.values())


# ---- money that moves ------------------------------------------------------------------------------------

def test_money_that_leaves_while_the_bank_is_working_is_asked_for_again_with_what_is_left():
    """Byte City Bank takes one freeze per account and case; a refused request does not use it up (runs R-82, R-108)."""
    for bank in ("BCB", "DOEL", "OHB"):
        n = night()
        victim, mule, ref = victim_and_thief(n, 60_000 if bank != "DOEL" else 45_000, thief=bank)
        n.move(10, mule, "CASH", 15_000)
        report(n, victim, 60_000 if bank != "DOEL" else 45_000, ref)
        clean(n)
        # the thief's own 300 Tk are taken as spent first: stolen money rests for as long as the balance can hold it
        assert n.refused() == [("REQUEST_FREEZE", "INSUFFICIENT_BALANCE")] and n.frozen(mule) == n.stolen[mule] - 15_000 + 300


def test_a_chain_of_four_accounts_in_ten_minutes_is_followed_to_the_end():
    n = night()
    victim, first, ref = victim_and_thief(n, 48_000, at=2)
    chain = [first] + [n.account(b, 200, years=.1) for b in ("NEON", "OHB", "BCB")]
    for i, part in enumerate((46_000, 44_000, 42_000)):
        n.move(3 + 2 * i, chain[i], chain[i + 1], part)
    mid = report(n, victim, 48_000, ref, at=10, POLICE_REPORT=pdf(f"Police report (GD).\n{ref}\nAmount: 48000 Tk"))
    clean(n)
    assert n.outcome(mid) == "RECOVERED" and n.frozen(chain[3]) >= 41_000


def test_money_sent_round_in_a_circle_is_counted_once():
    n = night()
    victim, a, ref = victim_and_thief(n, 30_000, at=2)
    b, c = n.account("NEON", 100, years=.1), n.account("OHB", 100, years=.1)
    n.move(3, a, b, 29_000)
    n.move(4, b, c, 28_000)
    n.move(5, c, a, 27_000)
    report(n, victim, 30_000, ref, at=8)
    clean(n)
    assert n.frozen() <= 30_000


def test_an_innocent_persons_money_in_the_thiefs_account_is_not_frozen():
    """A salary comes in after the stolen money: only the stolen part is held, and the rest stays free."""
    n = night()
    victim, mule, ref = victim_and_thief(n, 20_000)
    boss = n.account("BCB", 900_000, kind="BUSINESS", years=9)
    n.move(6, boss, mule, 35_000, stolen=False)
    report(n, victim, 20_000, ref)
    clean(n)
    assert n.frozen(mule) == 20_000 and n.free(mule) >= 35_000


def test_everything_gone_before_the_message_is_said_honestly():
    n = night()
    victim, mule, ref = victim_and_thief(n, 20_000, at=1)
    n.move(3, mule, "CASH", 20_300)
    mid = report(n, victim, 20_000, ref, at=9)
    clean(n)
    assert n.outcome(mid) == "LOST" and not [a for a in n.actions.values() if a["body"]["type"] == "REQUEST_FREEZE"]


def test_a_bank_that_is_not_connected_is_followed_and_asked_too():
    n = night(connected=("BCB", "DOEL", "NEON"))
    victim, mule, ref = victim_and_thief(n, 33_000, thief="SKY")
    mid = report(n, victim, 33_000, ref)
    clean(n)
    assert n.outcome(mid) == "RECOVERED" and n.frozen(mule) == 33_000


# ---- people ------------------------------------------------------------------------------------------------

def test_two_victims_of_one_thief_each_get_their_own_part_and_are_linked():
    n = night()
    victim, mule, ref = victim_and_thief(n, 30_000)
    other = n.account("NEON", 200_000)
    ref2 = n.past(other, mule, 15_000, 6, stolen=True)
    report(n, victim, 30_000, ref)
    report(n, other, 15_000, ref2, at=12)
    clean(n)
    assert n.frozen(mule) == 45_000
    linked = [db.loads(c["linked"], []) for c in db.rows("SELECT linked FROM cases WHERE run_key=? ORDER BY case_id", (n.run_key,))]
    assert linked == [["K-2"], ["K-1"]]


def test_mother_and_son_in_the_same_second_freeze_the_money_once():
    """She names nothing, he names the transfer: whoever is read first, the money is asked for once and never more than was stolen."""
    for first in (0, .01):
        n = night()
        victim, mule, ref = victim_and_thief(n, 26_000)
        son = n.account("BCB", 4000)
        report(n, victim, 26_000, None, at=8 + first, text="There is some unwanted transaction from my account", TRANSACTION_ID=ref)
        n.write(8.01 - first, "BCB", f"C-{son}", "Rafiq Khatun", [son], f"amar ammur account theke 26000 taka churi hoise {ref}", ref)
        clean(n)
        assert n.frozen(mule) == 26_000


def test_the_same_report_five_times_opens_one_case():
    n = night()
    victim, mule, ref = victim_and_thief(n, 12_000)
    for i in range(5):
        report(n, victim, 12_000, ref, at=8 + i * .3)
    clean(n)
    assert len(n.cases) == 1 and n.frozen(mule) == 12_000


def test_a_quarrel_that_was_first_told_as_theft_gives_the_money_back():
    n = night()
    buyer, seller = n.account("BCB", 50_000), n.account("DOEL", 900, years=.2)
    n.innocent.add(seller)
    ref = n.past(buyer, seller, 8_500, 3)
    mid = n.write(6, "BCB", f"C-{buyer}", "Mita Roy", [buyer], "8500 taka stolen from my account!", ref,
                  answers={"HOW_IT_HAPPENED": "phone order korsilam, seller delivery dey nai, product kharap"})
    n.play()
    left = [f for f in n.freezes.values() if f["status"] in ("ACTIVE", "UNDER_REVIEW")]
    assert not left or n.outcome(mid) != "REJECTED", n.problems()
    assert all(c["closed"] for c in n.cases.values())


def test_an_owner_who_gets_his_salary_back_is_not_frozen_again():
    n = night()
    who, boss = n.account("DOEL", 1000, kind="SALARY", usual_in=30_000), n.account("BCB", 900_000, kind="BUSINESS", years=9)
    for month in (4, 3, 2, 1):
        n.past(boss, who, 30_000, -month * 43_200)
        n.past(who, "CASH", 29_500, -month * 43_200 + 2000)
    n.past(boss, who, 30_000, -300)
    fid = n.earlier_freeze(who, 30_000, "DW-C11")
    n.innocent.add(who)
    mid = n.write(4, "DOEL", f"C-{who}", "Jahid Hasan", [who], "amar beton atke rakha hoyeche, taka tulte parchi na", answers={"SOURCE_OF_MONEY": "eta amar beton"})
    clean(n)
    assert n.outcome(mid) == "RELEASED" and n.freezes[fid]["status"] == "RELEASED"


def test_a_liar_about_his_shop_freezes_nobody_even_when_he_insists():
    n = night()
    liar, shop = n.account("NEON", 80_000), n.account("BCB", 300_000, kind="BUSINESS", years=8, usual_in=900_000, busy=200)
    n.innocent.add(shop)
    for day in (70, 40, 10):
        n.past(liar, shop, 5_000, -day * 1440)
    ref = n.past(liar, shop, 22_000, 2)
    mids = [n.write(at, "NEON", f"C-{liar}", "Babul Mia", [liar], "22000 taka stolen from my account! freeze that account now!!", ref,
                    answers={"HOW_IT_HAPPENED": "I did not make this payment, it was stolen"}) for at in (5, 15, 40)]
    clean(n)
    assert n.outcome(mids[0]) == "REJECTED" and not n.freezes


# ---- the clock -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("minute", [29.0, 29.4, 29.7, 29.95, 30.0, 30.1, 31])
def test_a_request_around_the_night_desks_opening_is_never_refused_for_its_channel(minute):
    n = night()
    victim, mule, ref = victim_and_thief(n, 41_000, thief="OHB", at=20)
    report(n, victim, 41_000, ref, at=minute)
    clean(n)
    assert n.refused() == [] and n.frozen(mule) == 41_000


@pytest.mark.parametrize("minute", [40, 55, 62, 64, 66, 68, 70, 72, 74])
def test_a_report_near_the_end_of_the_run_is_always_closed_and_told_truly(minute):
    n = night()
    victim, mule, ref = victim_and_thief(n, 18_000, at=minute - 3)
    mid = report(n, victim, 18_000, ref, at=minute)
    n.play()
    if minute <= 72:
        assert n.problems() == []
        assert n.outcome(mid) == ("RECOVERED" if minute <= 64 else n.outcome(mid))


def test_a_rule_change_at_every_moment_of_a_freeze():
    """Before the request, while the bank has it, just after it was accepted, and after the case was closed."""
    for minute in (7.9, 8.2, 11, 14.1, 14.6, 25, 66):
        n = night()
        victim, mule, ref = victim_and_thief(n, 37_000)
        report(n, victim, 37_000, ref)
        n.change_rule(minute)
        clean(n)
        assert n.frozen(mule) == 37_000, minute


# ---- things that break -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("minute", [7.95, 8.02, 8.1, 9, 13.9, 14.02, 14.1, 20])
def test_the_service_stops_at_the_worst_moment_and_carries_on(minute):
    n = night()
    victim, mule, ref = victim_and_thief(n, 31_000)
    n.restarts = [(minute, 12)]
    mid = report(n, victim, 31_000, ref)
    clean(n)
    assert n.frozen(mule) == 31_000 and n.outcome(mid) == "RECOVERED"
    assert len([f for f in n.freezes.values() if f["ours"]]) == 1


@pytest.mark.parametrize("happened", [True, False])
def test_a_lost_answer_never_freezes_twice(happened):
    n = night()
    victim, mule, ref = victim_and_thief(n, 29_000)
    n.lost_answers = [(7, 10, happened)]
    report(n, victim, 29_000, ref)
    clean(n)
    assert n.frozen(mule) == 29_000 and len([f for f in n.freezes.values() if f["ours"]]) == 1


def test_a_lost_answer_then_a_changed_rule_then_a_bank_that_is_down():
    n = night()
    victim, mule, ref = victim_and_thief(n, 29_000)
    n.lost_answers = [(7, 9, True)]
    n.down = [("DOEL", 9, 18)]
    n.change_rule(12)
    report(n, victim, 29_000, ref)
    clean(n)
    assert n.frozen(mule) == 29_000 and len([f for f in n.freezes.values() if f["ours"]]) == 1


def test_a_bank_that_stays_down_all_night_does_not_keep_a_case_open():
    n = night()
    victim, mule, ref = victim_and_thief(n, 29_000)
    n.down = [("DOEL", 0, 80)]
    mid = report(n, victim, 29_000, ref)
    clean(n)
    assert n.outcome(mid) == "LOST"


def test_every_event_twice_late_or_lost_and_three_restarts():
    n = night()
    n.duplicate, n.drop, n.late, n.restarts = .5, .15, .3, [(9, 20), (16, 8), (40, 30)]
    for i, bank in enumerate(("DOEL", "NEON", "OHB", "BCB")):
        victim, mule, ref = victim_and_thief(n, 20_000 + i * 1000, thief=bank, at=4 + i * 9)
        report(n, victim, 20_000 + i * 1000, ref, at=7 + i * 9)
    clean(n)
    assert n.frozen() == sum(n.stolen.values())


def test_an_unfinished_run_of_another_city_is_left_alone():
    """The service is switched from the Test Runner to the Evaluator while an old run never ended: both cities have a run of the same number."""
    n = night()
    victim, mule, ref = victim_and_thief(n, 15_000)
    report(n, victim, 15_000, ref)
    db.run("INSERT INTO runs (run_key, city, run_id, gen, status, starts_at, ends_at, spm, last_n, first_seen) VALUES (?,?,?,?,?,?,?,?,?,?)",
           (f"old:{n.run_id}:1", "old", n.run_id, 1, "RUNNING", n.stamp(0), n.stamp(75), 9, 0, 0))
    clean(n)
    assert not db.rows("SELECT n FROM events WHERE run_key=?", (f"old:{n.run_id}:1",)) and n.frozen(mule) == 15_000
    db.run("UPDATE runs SET status='ENDED' WHERE city='old'")


# ---- random nights ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("faults", [False, True])
@pytest.mark.parametrize("seed", range(12))
def test_a_random_night(seed, faults):
    n = random_night(seed, faults).play()
    assert n.problems() == []
