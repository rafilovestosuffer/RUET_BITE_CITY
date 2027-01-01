"""Following stolen money, and judging the accounts it reached.

Tracing rule (lowest intermediate balance): stolen money rests in an account for as long as the
balance can hold it; only when the balance dips below the stolen amount has stolen money left,
and it left with the transfer that caused the dip. An account's own earlier money and money an
innocent person pays in later are never counted as stolen. Where a bank shows no balance
(not connected), we assume the account was empty before, and say so.
"""
import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..city.client import City
from ..config import bank_of_account

MAX_ACCOUNTS = 24
LIVE = ("STARTING", "ACTIVE", "UNDER_REVIEW")
# A stable name for each sign, so two accounts can be compared whatever the figures in the sentence are.
SIGN_CODES = (("left within", "MOVED_ON_FAST"), ("this month it received", "UNUSUAL_MONTH"), ("above the usual largest payment", "ABOVE_USUAL_PAYMENT"),
              ("never paid it before", "SEVERAL_STRANGERS"), ("sim on the account", "SIM_CHANGED"), ("days old", "NEW_ACCOUNT"),
              ("other reported theft", "OTHER_VICTIMS"), ("pass-through account", "PAID_BY_SUSPECT"), ("the sender had paid", "KNOWN_SENDER"),
              ("dealt once before", "DEALT_ONCE"), ("matches its earlier months", "USUAL_MONTH"), ("steady history", "ESTABLISHED"),
              ("stayed in the account", "MONEY_STAYED"))
SIMILAR_ENOUGH = 0.6


def sign_codes(judged: dict) -> list[str]:
    """The names of the signs, for and against, that an assessment found."""
    texts = [*judged.get("suspicious", []), *judged.get("honest", [])]
    return sorted({next((code for key, code in SIGN_CODES if key in text.lower()), text[:24]) for text in texts})


def alike(signs_a: list[str], signs_b: list[str]) -> float:
    """Share of signs two accounts have in common (1.0 when neither shows any)."""
    a, b = set(signs_a), set(signs_b)
    return len(a & b) / len(a | b) if a | b else 1.0


@dataclass
class Holding:
    account_id: str
    bank: str
    hop: int
    view: str = "FULL"
    info: dict = field(default_factory=dict)
    history: list = field(default_factory=list)        # the account's transfers, oldest first
    inflows: dict = field(default_factory=dict)        # ref -> stolen amount that arrived with it
    senders: dict = field(default_factory=dict)        # ref -> sending account
    arrival: str = ""
    received: int = 0
    resting: int = 0                                   # stolen money still in the account
    moved: int = 0
    cash_out: int = 0
    out: list = field(default_factory=list)            # [{ref, to, to_bank, amount, at}]
    available: int | None = None                       # unfrozen balance, when the bank shows it
    assumed_empty_before: bool = False
    first_out_minutes: float | None = None
    roots: set = field(default_factory=set)            # the reported transfers whose money reached this account


def _t(value: str) -> datetime:
    return datetime.fromisoformat(value)


async def _load(city: City, run_id: str, h: Holding) -> None:
    info, history = await asyncio.gather(city.account(run_id, h.account_id), city.account_transfers(run_id, h.account_id))
    h.info, h.history = info or {}, list(reversed(history))
    h.view = h.info.get("view", "FULL")


async def _settle(city: City, run_id: str, h: Holding) -> None:
    """Replay the account from the first stolen arrival and split stolen money into resting / moved."""
    h.arrival = min((t["at"] for t in h.history if t["ref"] in h.inflows), default=h.arrival)
    since = [t for t in h.history if t["at"] >= h.arrival] if h.arrival else []
    since.sort(key=lambda t: (t["at"], 0 if t["dir"] == "IN" else 1))
    balance_now = h.info.get("balance")
    if balance_now is None:
        before, h.assumed_empty_before = 0, True
    else:
        before = balance_now - sum(t["amount"] for t in since if t["dir"] == "IN") + sum(t["amount"] for t in since if t["dir"] == "OUT")
        before = max(before, 0)
    balance, stolen = before, 0
    h.out, h.moved, h.cash_out, h.first_out_minutes = [], 0, 0, None
    for t in since:
        if t["dir"] == "IN":
            balance += t["amount"]
            stolen += h.inflows.get(t["ref"], 0)
            continue
        balance -= t["amount"]
        if balance < stolen:
            left = min(stolen - max(balance, 0), t["amount"])
            stolen -= left
            if left <= 0:
                continue
            to_account, to_bank = t.get("other"), t.get("other_bank")
            if not to_account:  # a bank that is not connected hides the other side; the transfer record shows it
                full = await city.transfer(run_id, t["ref"]) or {}
                to_account, to_bank = full.get("to_account", "UNKNOWN"), full.get("to_bank", to_bank)
            if h.first_out_minutes is None:
                h.first_out_minutes = (_t(t["at"]) - _t(h.arrival)).total_seconds() / 60
            h.moved += left
            if to_account == "CASH" or to_bank == "CASH":
                h.cash_out += left
            else:
                h.out.append({"ref": t["ref"], "to": to_account, "to_bank": to_bank or bank_of_account(to_account),
                              "amount": left, "at": t["at"]})
    h.received = sum(h.inflows.values())
    h.resting = max(stolen, 0)
    if balance_now is not None:
        frozen = sum(f["amount"] for f in h.info.get("freezes", []) if f.get("status") in LIVE)
        h.available = max(balance_now - frozen, 0)


async def trace(city: City, run_id: str, seeds: list[dict]) -> dict[str, Holding]:
    """Follow the stolen transfers in `seeds` (transfer records) through every account they reached."""
    holdings: dict[str, Holding] = {}
    todo: list[str] = []
    for tx in seeds:
        to = tx["to_account"]
        if to == "CASH":
            continue
        h = holdings.setdefault(to, Holding(account_id=to, bank=tx.get("to_bank") or bank_of_account(to) or "?", hop=1))
        h.inflows[tx["ref"]] = tx["amount"]
        h.roots.add(tx["ref"])
        h.senders[tx["ref"]] = tx["from_account"]
        if to not in todo:
            todo.append(to)
    rounds, loaded = 0, set()
    while todo and rounds < 60:
        rounds += 1
        fresh = [a for a in todo if a not in loaded]
        if fresh:           # every account the money is known to have reached is looked up side by side: a bank far away answers each in turn
            loaded.update(fresh)
            await asyncio.gather(*(_load(city, run_id, holdings[a]) for a in fresh))
        h = holdings[todo.pop(0)]
        await _settle(city, run_id, h)
        for edge in h.out:
            nxt = holdings.get(edge["to"])
            if nxt is None:
                if len(holdings) >= MAX_ACCOUNTS:
                    continue
                nxt = holdings[edge["to"]] = Holding(account_id=edge["to"], bank=edge["to_bank"] or "?", hop=h.hop + 1)
            if nxt.inflows.get(edge["ref"]) != edge["amount"]:
                nxt.inflows[edge["ref"]] = edge["amount"]
                nxt.roots |= h.roots
                nxt.senders[edge["ref"]] = h.account_id
                if nxt.account_id not in todo:
                    todo.append(nxt.account_id)
    return holdings


# ---- judging an account -----------------------------------------------------------------------

def assess(h: Holding, usual: dict | None, city_now: str) -> dict:
    """Signals for and against an account being part of the theft. One signal proves nothing (City Notice 3)."""
    info, now = h.info, _t(city_now)
    arrival = _t(h.arrival) if h.arrival else now
    suspicious: list[str] = []
    honest: list[str] = []

    before = [t for t in h.history if t["at"] < h.arrival] if h.arrival else []
    senders = set(h.senders.values())
    prior = sum(1 for t in before if t.get("other") in senders)
    dealt = [t.get("dealt_before") for t in h.history if t["ref"] in h.inflows and "dealt_before" in t]
    if prior >= 2 or (dealt and all(dealt)):
        honest.append("the sender had paid or been paid by this account before "
                      + (f"({prior} earlier transfers)" if prior else "(the bank's record of the transfer says so)"))
    elif prior == 1:
        honest.append("the sender and this account dealt once before")

    if h.received and h.moved >= 0.5 * h.received and h.first_out_minutes is not None and h.first_out_minutes <= 60:
        suspicious.append(f"most of the money left within {int(h.first_out_minutes)} minutes of arriving")
    kind = (info.get("type") or "").upper()
    is_agent = kind == "AGENT"        # a wallet agent takes in strangers' money and keeps a small commission: that is its job (DW-M02 s.3)
    if suspicious and not is_agent and h.moved and 0 < h.resting <= 0.12 * h.received:
        # the same event as the line above, so it is added to it and not counted as a second sign
        suspicious[-1] += f", leaving about {round(100 * h.resting / h.received)}% behind like a commission"

    months = sorted(info.get("monthly", []), key=lambda m: m["month"])
    if months:
        current, past = months[-1], months[:-1]
        past_in = [m["in"] for m in past]
        average = sum(past_in) / len(past_in) if past_in else 0
        if past and current["in"] > 3 * max(average, 1) and current["in"] - average >= 10000:
            suspicious.append(f"this month it received {current['in']:,} Tk against about {int(average):,} Tk in earlier months")
        elif past and average > 0 and current["in"] <= 1.5 * average and sum(m["count"] for m in past) >= 6 * len(past):
            honest.append("this month's activity matches its earlier months")
    if usual and h.received:
        largest = usual.get("largest_payment", -1)
        if largest and largest > 0 and max(h.inflows.values()) > largest:
            suspicious.append(f"the payment is above the usual largest payment for a {info.get('type', '?').lower()} account ({largest:,} Tk)")

    night_start = (arrival - timedelta(hours=12)).isoformat()
    tonight_in = [t for t in h.history if t["dir"] == "IN" and t["at"] >= night_start]
    known_before = {t.get("other") for t in before}
    strangers = {t.get("other") or t["ref"] for t in tonight_in
                 if (t.get("dealt_before") is False) or ("other" in t and t["other"] not in known_before and t["other"] != "CASH")}
    if len(strangers) >= 3 and not is_agent:
        suspicious.append(f"{len(strangers)} senders who had never paid it before sent money tonight")

    changed = info.get("sim_changed")
    notes = []
    if changed and (now - _t(changed if "T" in changed else changed + "T00:00:00+06:00")).days <= 7:
        # City Notice 2: a recent SIM change alone is not a sign of fraud. It is recorded, and counts only beside two real signs.
        notes.append("the SIM on the account was changed in the last week")
    opened = info.get("opened")
    age_days = (now.date() - datetime.fromisoformat(opened).date()).days if opened else None
    if age_days is not None and age_days <= 90:
        suspicious.append(f"the account is only {age_days} days old")

    if kind in ("BUSINESS", "MERCHANT", "SHOP", "AGENT") and age_days and age_days > 365 and not any("this month it received" in s for s in suspicious):
        honest.append(f"a {kind.lower()} account {age_days // 365} years old with a steady history")
    if h.received and h.moved == 0 and (now - arrival).total_seconds() >= 20 * 60:
        honest.append("the money has stayed in the account")

    strong_honest = any(s.startswith(("the sender had paid", "a business", "a merchant", "a shop", "a agent")) for s in honest)
    if strong_honest and len(suspicious) < 3:
        verdict = "HONEST"
    elif len(suspicious) >= 2:
        verdict = "SUSPECT"
    else:
        verdict = "UNCLEAR"
    return {"verdict": verdict, "suspicious": suspicious, "honest": honest, "notes": notes, "age_days": age_days, "type": kind,
            "view": h.view, "assumed_empty_before": h.assumed_empty_before}
