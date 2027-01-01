"""Which bank document applies, decided by code (no LLM at run time).

Follows City Notice 1: only the five banks and the City Banking Office issue rules; a bank's
rules cover only its own accounts; a document has no force before its effective date; within
one bank a circular wins over a manual and the later effective date wins; a replaced or
withdrawn document is out. A rule change during a run is kept for that run only.
"""
import json
from dataclasses import dataclass, field

from ..config import BANKS, PREPARED_DIR
from ..store import db

VALID_ISSUERS = set(BANKS) | {"CITY"}
TRACE, ACCOUNT_CHECK, STATEMENT, POLICE_REPORT, APPROVAL = "TRACE", "ACCOUNT_CHECK", "STATEMENT", "POLICE_REPORT", "APPROVAL"


def load_prepared_cards() -> int:
    """Copy the prepared rule cards into the database (idempotent). Returns how many are stored."""
    path = PREPARED_DIR / "rule_cards.json"
    if path.exists():
        for doc_id, item in json.loads(path.read_text(encoding="utf-8")).items():
            meta = item["meta"]
            db.run("INSERT INTO documents (doc_id, issuer, title, issued, effective, replaces, format, text, digest)"
                   " VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(doc_id) DO UPDATE SET text=excluded.text, digest=excluded.digest",
                   (doc_id, meta["issuer"], meta["title"], meta["issued"], meta["effective"], meta.get("replaces"), "",
                    item.get("text", ""), item["digest"]))
            db.run("INSERT INTO rule_cards (doc_id, digest, card) VALUES (?,?,?)"
                   " ON CONFLICT(doc_id) DO UPDATE SET digest=excluded.digest, card=excluded.card",
                   (doc_id, item["digest"], db.dumps(item["card"])))
    return db.row("SELECT COUNT(*) AS c FROM rule_cards")["c"]


def unread_card(doc_id: str) -> dict:
    """The card of a document we could not read: it gives no permission of any kind. A withdrawn rule is never copied forward."""
    off = {"applies": False}
    return {"doc_type": "OTHER", "unread": True, "topics": [],
            "summary": f"{doc_id} replaced an earlier document during this run and could not be read yet; until it is, it allows nothing.",
            "freeze": {**off, "temporary": False, "needs_trace": True, "needs_account_check": False, "needs_statement": False,
                       "police_report_above": -1, "approval_above": -1, "max_per_request": -1, "several_requests_allowed": False,
                       "one_request_per_account_per_case": False, "temporary_minutes": -1, "renewable": False, "basis_to_cite": ""},
            "confirm": {**off, "police_report_above": -1, "basis_to_cite": ""},
            "release": {**off, "needs_account_check": False, "needs_trace_of_frozen_payment": False, "needs_statement_of_source": False, "conditions": ""},
            "channel": {**off, "value": "", "from_time": "", "to_time": ""}, "activity": []}


def _library(run_key: str | None) -> list[dict]:
    """Every document with its card as it stands in this run."""
    docs = {r["doc_id"]: {**r, "card": db.loads(r["card"], {})} for r in db.rows(
        "SELECT d.doc_id, d.issuer, d.title, d.effective, d.replaces, c.card FROM documents d JOIN rule_cards c USING (doc_id)")}
    if run_key:
        for o in db.rows("SELECT * FROM rule_overrides WHERE run_key=? ORDER BY at", (run_key,)):
            docs.pop(o["withdrawn"], None)
            doc = db.loads(o["document"], {})
            docs[o["doc_id"]] = {"doc_id": o["doc_id"], "issuer": doc.get("issuer", o["issuer"]), "title": doc.get("title", ""),
                                 "effective": doc.get("effective", ""), "replaces": doc.get("replaces") or o["withdrawn"],
                                 "card": db.loads(o["card"], {}), "text": doc.get("text", ""), "changed_in_run": True}
    return list(docs.values())


def in_force(bank: str, city_date: str, run_key: str | None = None) -> list[dict]:
    """The bank's own documents in force on a date, weakest first (so the last one wins)."""
    mine = [d for d in _library(run_key) if d["issuer"] == bank and d["issuer"] in VALID_ISSUERS and d["effective"] <= city_date]
    replaced = {d["replaces"] for d in mine if d.get("replaces")}
    live = [d for d in mine if d["doc_id"] not in replaced]
    return sorted(live, key=lambda d: (d["card"].get("doc_type") == "CIRCULAR", d["effective"]))


def for_questions(bank: str, city_date: str, run_key: str | None = None) -> list[dict]:
    """Documents for answering questions: those in force, plus announced ones not yet in force (a branch move, new hours).

    Announced documents can inform a customer; they can never allow a freeze (only `in_force` feeds the freeze rules).
    """
    upcoming = [{**d, "upcoming": True} for d in _library(run_key) if d["issuer"] == bank and d["effective"] > city_date]
    return in_force(bank, city_date, run_key) + upcoming


@dataclass
class Policy:
    bank: str
    permanent: dict | None = None   # freeze option: card["freeze"] + doc_id
    temporary: dict | None = None
    confirm: dict | None = None
    release: dict | None = None
    channel: dict | None = None
    activity: list = field(default_factory=list)
    activity_doc: str = ""


def policy_for(bank: str, city_date: str, run_key: str | None = None, barred: set[str] | None = None) -> Policy:
    p = Policy(bank=bank)
    for d in in_force(bank, city_date, run_key):
        card = d["card"]
        f = card.get("freeze") or {}
        basis = f.get("basis_to_cite") or d["doc_id"]
        if f.get("applies") and f.get("needs_trace") and basis not in (barred or set()):   # a fraud freeze always rests on a trace
            option = {**f, "doc_id": d["doc_id"], "basis": basis}
            if f.get("temporary"):
                p.temporary = option
            else:
                p.permanent = option
        if (card.get("confirm") or {}).get("applies"):
            p.confirm = {**card["confirm"], "doc_id": d["doc_id"], "basis": card["confirm"].get("basis_to_cite") or d["doc_id"]}
        if (card.get("release") or {}).get("applies"):
            p.release = {**card["release"], "doc_id": d["doc_id"]}
        if (card.get("channel") or {}).get("applies"):
            p.channel = {**card["channel"], "doc_id": d["doc_id"]}
        for row in card.get("activity") or []:   # a later document changes single rows, not the whole table
            kind = _kind(row.get("account_type", ""))
            merged = {**next((r for r in p.activity if _kind(r["account_type"]) == kind), {}),
                      **{k: v for k, v in row.items() if v not in (-1, None)}, "account_type": kind, "doc_id": d["doc_id"]}
            p.activity = [r for r in p.activity if _kind(r["account_type"]) != kind] + [merged]
            p.activity_doc = d["doc_id"]
    return p


def _kind(account_type: str) -> str:
    return (account_type or "").strip().lower().split(" ")[0]


def _needs(option: dict, amount: int) -> list[str]:
    needs = [TRACE]
    if option.get("needs_account_check"):
        needs.append(ACCOUNT_CHECK)
    if option.get("needs_statement"):
        needs.append(STATEMENT)
    if option.get("police_report_above", -1) >= 0 and amount > option["police_report_above"]:
        needs.append(POLICE_REPORT)
    if option.get("approval_above", -1) >= 0 and amount > option["approval_above"]:
        needs.append(APPROVAL)
    return needs


def _in_hours(clock: str, start: str, end: str) -> bool:
    if not start or not end:
        return False
    return (start <= clock < end) if start < end else (clock >= start or clock < end)


@dataclass
class FreezePlan:
    ready: bool
    basis: str = ""
    doc_id: str = ""
    kind: str = ""                      # PERMANENT or TEMPORARY, as the document describes it
    needs: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    parts: list = field(default_factory=list)   # the amounts to request
    channel: str | None = None
    single_request: bool = False
    why: str = ""


def plan_freeze(policy: Policy, amount: int, have: set[str], clock: str, lessons: set[str] | None = None) -> FreezePlan:
    """Choose the document and the evidence for a freeze of `amount`, or say what is missing."""
    lessons = lessons or set()
    options = [o for o in (policy.permanent, policy.temporary) if o]
    if not options:
        return FreezePlan(ready=False, why=f"No document in force at {policy.bank} allows a freeze.")
    best: FreezePlan | None = None
    for option in options:
        needs = _needs(option, amount)
        if "EVIDENCE_MISSING" in lessons:
            needs = list(dict.fromkeys(needs + [ACCOUNT_CHECK, STATEMENT]))
        if "POLICE_REPORT_REQUIRED" in lessons and not option.get("temporary"):
            needs = list(dict.fromkeys(needs + [POLICE_REPORT]))
        if "OVER_LIMIT" in lessons and option.get("approval_above", -1) >= 0:
            needs = list(dict.fromkeys(needs + [APPROVAL]))
        missing = [n for n in needs if n not in have]
        limit = option.get("max_per_request", -1)
        parts = [amount]
        if limit and limit > 0 and amount > limit:
            if option.get("several_requests_allowed"):
                parts = [limit] * (amount // limit) + ([amount % limit] if amount % limit else [])
            else:
                parts = [limit]
        channel = None
        ch = policy.channel
        if ch and _in_hours(clock, ch.get("from_time", ""), ch.get("to_time", "")):
            channel = ch.get("value") or None
        if "WRONG_CHANNEL" in lessons:  # the bank told us our channel choice was wrong: flip it
            channel = None if channel else ((ch or {}).get("value") or "NIGHT")
        plan = FreezePlan(ready=not missing, basis=option["basis"], doc_id=option["doc_id"],
                          kind="TEMPORARY" if option.get("temporary") else "PERMANENT", needs=needs, missing=missing,
                          parts=parts, channel=channel, single_request=bool(option.get("one_request_per_account_per_case")),
                          why=f"{option['doc_id']} applies to {policy.bank} accounts")
        if plan.ready:
            return plan
        if best is None or len(missing) < len(best.missing):
            best = plan
    return best  # not ready: the caller fetches what is missing


def usual_activity(policy: Policy, account_type: str) -> dict | None:
    for row in policy.activity:
        if _kind(row.get("account_type", "")) == _kind(account_type):
            return row
    return None
