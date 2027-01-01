"""Which bank document applies, decided by code (no LLM at run time).

Follows City Notice 1: only the five banks and the City Banking Office issue rules; a bank's
rules cover only its own accounts; a document has no force before its effective date; within
one bank a circular wins over a manual and the later effective date wins; a replaced or
withdrawn document is out. A rule change during a run is kept for that run only.
"""
import json
import re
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


_BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
_AMOUNT = r"(\d[\d,]{2,})\s*(?:tk|taka|bdt|টাকা)"
_FREEZE_WORD = r"freez|ফ্রিজ"
_TRACE_WORD = r"\btrace\b|ট্রেস"
_NO_TRACE = r"no trace|without (?:a |any )?trace|trace (?:is )?not (?:needed|required)|trace ছাড়া|trace লাগবে না"
_STOP_WORD = (r"suspend|no longer|discontinu|not (?:be )?(?:accepted|allowed|permitted|available)|স্থগিত|বন্ধ করা হ|গ্রহণ করা হবে না"
              r"|(?<!বেশি )ফ্রিজ করা যাবে না")
_RELEASE_WORD = r"releas|unfreez|তুলে নেওয়া|তুলবেন|ফ্রিজ তোলা"
_CONFIRM_WORD = r"confirm|make it permanent|স্থায়ী করতে"
_POLICE_WORD = r"police report|gd copy|gd কপি|জিডি|পুলিশ"
_NOT_NEEDED = r"without|ছাড়া|before the police report|don't have|do not have|থাকে না"
_DOC_ID = r"\b([a-z]{2}-[a-z]\d{2})\b"


def _number(match: re.Match) -> int:
    return int(match.group(1).replace(",", ""))


def _points(text: str) -> list[tuple[str, str]]:
    """Cut a bank document into its numbered points, each with the part it stands in: FREEZE, RELEASE, CONFIRM or OTHER.

    The part comes from the section heading above a point (a circular without sections is about freezing throughout) and
    from the point's own words: a point about releasing or confirming never sets what a freeze request needs.
    """
    section, points, current = "FREEZE", [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("|"):                     # tables of usual activity are not rules
            continue
        heading = line.startswith("##") or bool(re.fullmatch(r"\d+\.\s+[^.।]{3,60}", line))
        if line.startswith("#") and not heading:                 # the document's title
            continue
        if heading:
            section = ("RELEASE" if re.search(_RELEASE_WORD, line) else "FREEZE" if re.search(_FREEZE_WORD, line) else "OTHER")
            current = None
            continue
        if current is None or re.match(r"\d+(?:\.\d+)*[.)]?(?:\s|$)", line):
            current = [section, line]
            points.append(current)
        else:
            current[1] += " " + line
    return [(("RELEASE" if re.search(_RELEASE_WORD, body) and not re.search(_CONFIRM_WORD, body) and part == "FREEZE"
              else "CONFIRM" if re.search(_CONFIRM_WORD, body) and part == "FREEZE" else part), body) for part, body in points]


def read_by_patterns(doc: dict, text: str, previous: dict | None) -> dict | None:
    """Second reader of a replacement rule, used only when no model answers: plain patterns, English and Bangla.

    It grants a freeze only where the part about freezing names the trace, and never where that part speaks of a
    suspension or of freezing without a trace. Evidence and limits are the ones that part states. A limit the text does
    not state is kept as strict as in the document it replaces (`previous`, that document's card): a permission is never
    carried over, a restriction is. Returns None when the text does not plainly state a freeze rule; the document then
    allows nothing. Checked against all library documents in `tests/test_ported.py`.
    """
    t = (text or "").translate(_BN_DIGITS).replace("*", "").lower()
    points = _points(t)
    freeze = " ".join(body for part, body in points if part == "FREEZE")
    if not re.search(_FREEZE_WORD, t) or not re.search(_TRACE_WORD, freeze) or re.search(_NO_TRACE, freeze) or re.search(_STOP_WORD, freeze):
        return None
    old = (previous or {}).get("freeze") or {}
    card = unread_card(doc["id"])
    f = card["freeze"]
    cited = re.search(r"(?:cite|basis|ভিত্তি)[^.।]{0,60}?" + _DOC_ID, t) or re.search(_DOC_ID + r"[^.।]{0,40}(?:as the basis|উল্লেখ)", t)
    basis = cited.group(1).upper() if cited else doc["id"]
    f.update(applies=True, needs_trace=True, basis_to_cite=basis,
             needs_account_check=bool(re.search(r"account check|অ্যাকাউন্ট চেক|একাউন্ট চেক", freeze)),
             needs_statement=bool(re.search(r"statement|বক্তব্য|বিবৃতি", freeze)))
    above = r"(?:above|over|more than|exceed\w*)\s+" + _AMOUNT, _AMOUNT + r"\s*(?:-?র|এর)?\s*(?:বেশি|অধিক)"
    for part, body in points:
        if part not in ("FREEZE", "CONFIRM") or not re.search(_POLICE_WORD, body) or re.search(_NOT_NEEDED, body):
            continue
        limit = re.search(above[0], body) or re.search(above[1], body)
        target = f if part == "FREEZE" else card["confirm"]
        target["police_report_above"] = _number(limit) if limit else 0
    for part, body in points:
        limit = re.search(r"(?:up to(?: and including)?|at most|maximum(?: of)?|no more than|সর্বোচ্চ)\s+" + _AMOUNT, body)
        if part != "FREEZE" or not limit or re.search(r"enough|যথেষ্ট", body):
            continue
        if re.search(r"approval|অনুমোদন", body):
            f["approval_above"] = _number(limit)
        else:
            f["max_per_request"] = _number(limit)
    f["several_requests_allowed"] = bool(re.search(r"separate requests?|several requests?|আলাদা(?: আলাদা)? অনুরোধ|একাধিক অনুরোধ", freeze))
    minutes = re.search(r"(\d{1,3})\s*(?:minutes|মিনিট)", freeze)
    if minutes and re.search(r"temporar|অস্থায়ী|সাময়িক", freeze):
        renew = re.search(r"renew|মেয়াদ বাড়|নবায়ন", freeze) and not re.search(r"cannot be renewed|not be renewed|নবায়ন করা যাবে না", freeze)
        f.update(temporary=True, temporary_minutes=int(minutes.group(1)), renewable=bool(renew))
    kept = []
    for key in ("police_report_above", "approval_above", "max_per_request"):   # not stated here: stay as strict as before
        if f[key] < 0 and old.get(key, -1) >= 0 and not (key == "max_per_request" and old[key] == 0):
            f[key] = old[key]
            kept.append(key.replace("_", " "))
    f["one_request_per_account_per_case"] = (bool(old.get("one_request_per_account_per_case"))
                                             or bool(re.search(r"one (?:freeze )?request per account|do not split|একটি অনুরোধ", freeze)))
    if old.get("temporary") and not f["temporary"]:
        f.update(temporary=True, temporary_minutes=old.get("temporary_minutes", -1))
        kept.append("temporary")
    if f["temporary"] and any(part == "CONFIRM" for part, _ in points):
        card["confirm"].update(applies=True, basis_to_cite=basis)
    else:
        card["confirm"]["police_report_above"] = -1
    hours = re.findall(r"\b(\d{1,2}:\d{2})\b", t)
    if re.search(r"night|রাতের ডেস্ক|নাইট", t) and len(hours) >= 2:
        start_hour, start_minute = hours[0].split(":")
        if 6 <= int(start_hour) < 12:       # "11:30 at night" on a 12-hour clock: a night desk never opens in the morning
            start_hour = str(int(start_hour) + 12)
        card["channel"] = {"applies": True, "value": "NIGHT", "from_time": f"{start_hour}:{start_minute}".zfill(5), "to_time": hours[1].zfill(5)}
    title = f"{doc.get('title', '')} {t[:200]}".lower()
    card["doc_type"] = ("CIRCULAR" if re.search(r"circular|সার্কুলার", title) else "MANUAL" if re.search(r"manual|ম্যানুয়াল|handbook|হ্যান্ডবুক|guide", title)
                        else (previous or {}).get("doc_type") or "CIRCULAR")
    needs = ["trace"] + ["account check"] * f["needs_account_check"] + ["caller's statement"] * f["needs_statement"]
    card.pop("unread")
    card["read_by"] = "patterns"
    card["summary"] = (f"{doc['id']} was read by patterns because no model answered: a freeze needs {', '.join(needs)}"
                       + (f", at most {f['max_per_request']:,} Tk per request" if f["max_per_request"] > 0 else "")
                       + (f"; kept as strict as the replaced document: {', '.join(kept)}" if kept else "") + ". The model reads it again later.")
    return card


def _library(run_key: str | None) -> list[dict]:
    """Every document with its card as it stands in this run."""
    docs = {r["doc_id"]: {**r, "card": db.loads(r["card"], {})} for r in db.rows(
        "SELECT d.doc_id, d.issuer, d.title, d.effective, d.replaces, c.card FROM documents d JOIN rule_cards c USING (doc_id)")}
    if run_key:
        for o in db.rows("SELECT * FROM rule_overrides WHERE run_key=? ORDER BY at", (run_key,)):
            gone = docs.pop(o["withdrawn"], None)
            while gone and gone.get("replaces"):      # what the withdrawn document had replaced stays replaced: it does not come back into force
                gone = docs.pop(gone["replaces"], None)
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
    reading: str = ""               # a document that replaced one of the bank's rules in this run and is being read right now


def policy_for(bank: str, city_date: str, run_key: str | None = None, barred: set[str] | None = None) -> Policy:
    p = Policy(bank=bank)
    for d in in_force(bank, city_date, run_key):
        card = d["card"]
        if card.get("reading"):
            p.reading = d["doc_id"]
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


def seconds_to_desk_change(policy: Policy, clock: str) -> float | None:
    """City seconds until the bank's desk opens or closes (None when it has no such hour). `clock` is HH:MM:SS."""
    hours = [_hour(policy.channel.get(k)) for k in ("from_time", "to_time")] if policy.channel else []
    at = lambda text: sum(int(x) * unit for x, unit in zip(text.split(":"), (3600, 60, 1)))  # noqa: E731
    return min(((at(hour) - at(clock)) % 86400 for hour in hours if hour), default=None)


def _hour(text: str | None) -> str:
    """An hour of a rule card as HH:MM: "23:30", "6:00", "11:30 PM", "11 pm", "24:00". Anything else is no hour at all ("")."""
    m = re.fullmatch(r"\s*(\d{1,2})(?:[:.](\d{2}))?(?::\d{2})?\s*([ap])?\.?\s*(?:m\.?)?\s*", (text or "").lower())
    if not m or int(m.group(1)) > 24 or int(m.group(2) or 0) > 59:
        return ""
    hour = int(m.group(1)) % 24
    if m.group(3):
        hour = hour % 12 + (12 if m.group(3) == "p" else 0)
    return f"{hour:02d}:{m.group(2) or '00'}"


def channel_at(policy: Policy, clock: str) -> str | None:
    """The channel a bank wants at this hour (HH:MM), by its own document."""
    ch = policy.channel
    return (ch.get("value") or None) if ch and _in_hours(clock, _hour(ch.get("from_time")), _hour(ch.get("to_time"))) else None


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
        channel, ch = channel_at(policy, clock), policy.channel
        # The bank refused a request for its channel: use the other one, but only while the hour still asks for the one it refused.
        # A request that crossed the desk's closing hour on its way is refused too, and after the hour the clock's choice is right.
        refused = {x.split(":", 1)[1] for x in lessons if x.startswith("WRONG_CHANNEL:")}
        other = None if channel else ((ch or {}).get("value") or "NIGHT")
        if (channel or "NONE") in refused and (other or "NONE") not in refused:
            channel = other
        plan = FreezePlan(ready=not missing, basis=option["basis"], doc_id=option["doc_id"],
                          kind="TEMPORARY" if option.get("temporary") else "PERMANENT", needs=needs, missing=missing,
                          parts=parts, channel=channel, single_request=bool(option.get("one_request_per_account_per_case")),
                          why=f"{option['basis']} applies to {policy.bank} accounts"
                              + (f" (read together with {option['doc_id']})" if option["doc_id"] != option["basis"] else ""))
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
