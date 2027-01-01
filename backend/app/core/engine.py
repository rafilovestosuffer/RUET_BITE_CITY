"""The case engine: plain code that decides and acts.

Every event ends in `advance(case)`, which looks at the case's stored state and the bank records
as they are now and starts whatever is still missing. Because each action has its own key, calling
`advance` twice, or again after a restart, never sends anything twice.
"""
import asyncio
import hashlib
import logging
import re
from datetime import datetime, timedelta

from ..city.client import NOT_ARRIVED, CityError, city
from ..config import bank_of_account
from ..privacy.redact import hide_codes, scrub
from ..store import db
from . import explain, plan as plans
from .plan import open_finds as _open_finds
from .records import _spm as _speed
from .records import city_now, failure, load_case, save_case, step
from .rules import ACCOUNT_CHECK, APPROVAL, POLICE_REPORT, STATEMENT, TRACE, channel_at, plan_freeze, policy_for, seconds_to_desk_change, usual_activity
from .trace import LIVE, SIMILAR_ENOUGH, Holding, alike, assess, sign_codes, trace
from .understand import read_file, read_statement, transfer_ids

log = logging.getLogger("engine")
_locks: dict[str, asyncio.Lock] = {}
OPEN_ACTION = ("PLANNED", "SENT", "RETRY")
NOT_THEFT = ("GOODS_DISPUTE", "SENT_BY_MISTAKE")
THEFT_STORY = ("UNAUTHORISED", "TRICKED")
RULE_BEING_READ = "the bank's new rule is still being read"


def lock_for(run_key: str, case_id: str) -> asyncio.Lock:
    return _locks.setdefault(f"{run_key}:{case_id}", asyncio.Lock())


def _run_id(run_key: str) -> str:
    return db.row("SELECT run_id FROM runs WHERE run_key=?", (run_key,))["run_id"]


def minutes_left(run_key: str) -> float:
    run = db.row("SELECT ends_at FROM runs WHERE run_key=?", (run_key,))
    if not run or not run["ends_at"]:
        return 999.0
    return (datetime.fromisoformat(run["ends_at"]) - datetime.fromisoformat(city_now(run_key))).total_seconds() / 60


# ---- actions ----------------------------------------------------------------------------------

def kept_error(row: dict | None, exc: CityError) -> str:
    """The error to keep with a request that is tried again. Once an attempt may have reached the bank, that stays on record: a later
    "the bank is down" says nothing about the earlier one, and only a request that certainly never arrived may be taken back."""
    if row and row["status"] == "PLANNED":
        return "STOPPED_WHILE_SENDING"          # found after a restart: it may have gone out before the process ended
    if row and row["error"] and row["error"] not in NOT_ARRIVED:
        return row["error"]
    return exc.code


async def issue(case: dict, kind: str, body: dict, key: str, purpose: str, banks: list | None = None) -> bool:
    """Start one action exactly once. Returns True if it is (now or already) on its way."""
    run_key, case_id = case["run_key"], case["case_id"]
    idem = hashlib.sha1(f"{run_key}:{case_id}:{key}".encode()).hexdigest()
    row = db.row("SELECT * FROM actions WHERE idem=?", (idem,))
    if row and row["status"] in ("SENT", "DONE"):
        return True
    if row and row["status"] == "FAILED":
        return False
    full = {"type": kind, **body}
    if row:     # the key is tied to the body first stored: send that one again, never a new body under an old key
        full = {k: v for k, v in db.loads(row["body"], {}).items() if k != "_key"}
    if not row:
        db.run("INSERT INTO actions (idem, run_key, case_id, type, body, purpose, created) VALUES (?,?,?,?,?,?,?)",
               (idem, run_key, case_id, kind, db.dumps({**full, "_key": key}), purpose, db.now()))
    try:
        started = await city.start_action(_run_id(run_key), case_id, full, idem)
    except CityError as exc:
        # No answer, a busy signal or any failure on the server's side (a gateway's 502 included) is worth another attempt;
        # only an answer that says the request itself is wrong is final.
        final = not (exc.status in (0, 429) or exc.status >= 500)
        first = not row or not row["tries"]
        db.run("UPDATE actions SET status=?, tries=tries+1, error=? WHERE idem=?", ("FAILED" if final else "RETRY", exc.code if final else kept_error(row, exc), idem))
        if first or final:      # one step and one failure row per action, not one per attempt
            failure(run_key, case_id, (banks or [None])[0], f"{kind} not started", f"{exc.code}: {exc.message}")
            step(run_key, case_id, f"{kind} could not be started", exc.code,
                 reasons=[exc.message or exc.code, "The request is kept and sent again with the same key, so the bank never gets it twice."
                          if not final else "This error is final; the action is not retried."], banks=banks, detail={"body": full})
        return False
    db.run("UPDATE actions SET status='SENT', action_id=?, ready_at=?, error=NULL WHERE idem=?",
           (started["action_id"], started.get("ready_at"), idem))
    return True


def _answer_in_time(case: dict, *kinds: str) -> bool:
    """In the last two minutes of a run: is a bank's answer due while there is still time to close the case with it?"""
    margin = max(1.0, 6 / _speed(case["run_key"]))       # at least 6 real seconds to close
    if minutes_left(case["run_key"]) <= margin:
        return False
    end = db.row("SELECT ends_at FROM runs WHERE run_key=?", (case["run_key"],))["ends_at"] or city_now(case["run_key"])
    due = [a["ready_at"] for a in open_actions(case) if a["type"] in kinds and a["status"] == "SENT" and a["ready_at"]]
    return any((datetime.fromisoformat(end) - datetime.fromisoformat(at)).total_seconds() / 60 > margin for at in due)


def open_actions(case: dict, kind: str | None = None) -> list[dict]:
    found = db.rows("SELECT * FROM actions WHERE run_key=? AND case_id=? AND status IN ('PLANNED','SENT','RETRY')",
                    (case["run_key"], case["case_id"]))
    return [a for a in found if kind is None or a["type"] == kind]


def _under_review(case: dict) -> bool:
    """A freeze of this case waits to be confirmed under a changed rule: until then a closed case accepts actions again (API.md section 5)."""
    return bool(db.row("SELECT 1 AS x FROM freezes WHERE run_key=? AND case_id=? AND status='UNDER_REVIEW'", (case["run_key"], case["case_id"])))


async def outdated(run_key: str, case_id: str, body: dict) -> str:
    """Why a request that is still waiting to be sent must not go out as it was written, or "" if it still holds.

    Checked again right before every later attempt (core/outbox.py): a bank can be down for minutes, and in that time its rule
    can be withdrawn, the money can move on or the freeze can end. The engine then decides again on the facts of that minute.
    """
    kind = body.get("type")
    if kind not in ("REQUEST_FREEZE", "CONFIRM_FREEZE"):
        return ""
    held = db.row("SELECT bank, status FROM freezes WHERE run_key=? AND freeze_id=?", (run_key, body.get("freeze_id"))) or {}
    bank = held.get("bank") or bank_of_account(body.get("account_id") or "") or ""
    policy = policy_for(bank, city_now(run_key)[:10], run_key)
    if policy.reading:
        return RULE_BEING_READ
    in_use = {o["basis"] for o in (policy.permanent, policy.temporary, policy.confirm) if o}
    if body.get("basis") not in in_use:
        return f"{body.get('basis')} is no longer the rule in force at {bank}"
    if kind == "CONFIRM_FREEZE":
        return f"freeze {body['freeze_id']} has ended" if held.get("status") in ("LAPSED", "RELEASED") else ""
    lessons = ((load_case(run_key, case_id) or {}).get("state") or {}).get("accounts", {}).get(body["account_id"], {}).get("lessons", [])
    if body.get("channel") != channel_at(policy, city_now(run_key)[11:16]) and not any(x.startswith("WRONG_CHANNEL") for x in lessons):
        return f"{bank}'s desk has changed since it was written, so it needs another channel"
    if db.row("SELECT 1 AS x FROM freezes WHERE run_key=? AND case_id=? AND account_id=? AND kind='TEMPORARY' AND status IN ('STARTING','ACTIVE')",
              (run_key, case_id, body["account_id"])):
        return ""           # a renewal: the money it asks for is held by the very freeze it renews
    try:
        info = await city.account(_run_id(run_key), body["account_id"]) or {}
    except CityError:
        return ""           # nothing new is known: the bank itself will say if the amount is too high
    if info.get("balance") is not None:
        free = info["balance"] - sum(f["amount"] for f in info.get("freezes", []) if f.get("status") in LIVE)
        if free < body["amount"]:
            return f"only {max(free, 0):,} Tk is left unfrozen on {body['account_id']}"
    return ""


def _withdraw_unsent(case: dict, why: str, keep: set[str] | None = None) -> None:
    """Take back freeze requests that certainly never reached a bank (it said it was down), except those on the accounts in `keep`.

    A request whose answer was lost, or that was being sent when the service stopped, may have arrived: it is not taken back
    but delivered under its key, and what the bank then answers is acted on.
    """
    for a in open_actions(case, "REQUEST_FREEZE"):
        body = db.loads(a["body"], {})
        if a["status"] != "RETRY" or a["error"] not in NOT_ARRIVED or body.get("account_id") in (keep or set()):
            continue
        db.run("UPDATE actions SET status='FAILED', error='WITHDRAWN' WHERE idem=? AND status='RETRY'", (a["idem"],))
        step(case["run_key"], case["case_id"], "Withdrew a freeze request that had not reached the bank",
             f"{body.get('amount', 0):,} Tk on {body.get('account_id')}", reasons=[why], banks=case["banks"])


def _asked(case: dict, info: str) -> bool:
    return info in case["state"].setdefault("asked", {})


async def ask(case: dict, info: str, why: str, message_id: str | None = None) -> None:
    if _asked(case, info) or (case["status"] != "OPEN" and not _under_review(case)):
        return
    body = {"info": info}
    if message_id:
        body["message_id"] = message_id
    if await issue(case, "ASK_CALLER", body, f"ask:{info}", why, case["banks"]):
        case["state"]["asked"][info] = "PENDING"
        step(case["run_key"], case["case_id"], f"Asked the caller for {info}", "waiting (5 city minutes)", reasons=[why], banks=case["banks"])


# ---- evidence ---------------------------------------------------------------------------------

def _statements(case: dict) -> list[str]:
    return [s["id"] for s in case["state"].get("statements", []) if s.get("id")]


def _police_report(case: dict, account: str | None = None) -> str | None:
    """A verified police report. For an account: one that covers a reported transfer whose money reached that account."""
    need = None
    if account:
        node = next((n for n in case["state"].get("map", {}).get("nodes", []) if n["account"] == account), None)
        need = set((node or {}).get("roots", [])) | set((node or {}).get("via", []))
    for f in case["state"].get("files", []):
        if f.get("kind") == "POLICE_REPORT" and f.get("matches") and (not need or set(f.get("covers", [])) & need):
            return f["id"]
    return None


def _all_evidence(case: dict) -> list[str]:
    s = case["state"]
    found = list(s.get("transfers", {}))
    for acct in s.get("map", {}).get("nodes", []):
        found += acct.get("via", []) + [acct["account"]]
    found += _statements(case) + [f["id"] for f in s.get("files", []) if f.get("matches")]
    found += [a["id"] for a in s.get("approvals", {}).values()]
    found += s.get("release_evidence", [])
    return list(dict.fromkeys(found))


async def take_in_answer(case: dict, info: str, answer: dict) -> None:
    """Store a caller's answer (from ASK_CALLER or CALLER_UPDATE) as claims, and read any file it carries."""
    s, ctx = case["state"], {"run_key": case["run_key"], "case_id": case["case_id"]}
    status = answer.get("status", "AVAILABLE")
    s.setdefault("asked", {})[info] = status
    if status != "AVAILABLE":
        step(case["run_key"], case["case_id"], f"Caller's answer for {info}", status,
             reasons=["The caller may send it later." if status == "LATER" else "The caller does not have it."], banks=case["banks"])
        return
    if answer.get("evidence_id") and any(x.get("id") == answer["evidence_id"] for x in s.get("statements", [])):
        return      # this answer is already on record (a replayed event)
    if info == "ONE_TIME_CODE":     # compared as a one-way token; the text never goes to a model
        token = re.search(r"otp:[0-9a-f]{20}", answer.get("text", ""))
        s["code_given"] = token.group(0) if token else ""
        s.setdefault("statements", []).append({"id": answer.get("evidence_id"), "info": info, "read": {"summary": "The caller gave a code." if token else "The caller gave no code."}})
        step(case["run_key"], case["case_id"], "Caller's answer for ONE_TIME_CODE", "a code was given" if token else "no code in the answer",
             evidence=[answer.get("evidence_id")], reasons=["Only a one-way token of the code is kept; it is compared with the token of the code that was sent."], banks=case["banks"])
        return
    read = await read_statement(info, answer.get("text", ""), ctx)
    read["transfer_refs"] = [r for r in read.get("transfer_refs", []) if r in transfer_ids(answer.get("text", ""))]     # never an id the model produced
    s.setdefault("statements", []).append({"id": answer.get("evidence_id"), "info": info, "read": read})
    if read.get("story") and read["story"] != "NOT_STATED":
        s.setdefault("stories", []).append(read["story"])
        if s.get("story", "NOT_STATED") == "NOT_STATED" or read["story"] in THEFT_STORY:
            s["story"] = read["story"]   # a later answer can add a theft story, but one vague answer does not erase it
    if read.get("source_of_money") and read["source_of_money"] != "NOT_STATED":
        s["source"] = {"kind": read["source_of_money"], "payer": read.get("payer_described", "")}
    for ref in read["transfer_refs"]:
        if info == "TRANSACTION_ID" and ref not in s.setdefault("claimed_refs", []):
            s["claimed_refs"].append(ref)
        elif info != "TRANSACTION_ID":
            _add_lead(s, ref, f"the caller's answer for {info}")
    if read.get("amount") and (not s.get("claimed_amount") or info == "AMOUNT_AND_TIME"):
        s["claimed_amount"] = read["amount"]
    if info == "RECENT_ACTIVITY":
        s["activity_told"] = {"amounts": list(read.get("amounts", [])) + ([read["amount"]] if read.get("amount") else []),
                              "refs": read.get("transfer_refs", [])}
    step(case["run_key"], case["case_id"], f"Caller's answer for {info}", read.get("summary", ""),
         evidence=[answer.get("evidence_id")], reasons=["A statement is a claim; it is checked against the bank records."],
         banks=case["banks"], detail={"read": read})
    for att in answer.get("attachments", []):
        await take_in_file(case, att)


async def take_in_file(case: dict, att: dict) -> None:
    s = case["state"]
    if any(f["id"] == att["id"] for f in s.setdefault("files", [])):
        return
    try:
        pdf = await city.file(_run_id(case["run_key"]), att["id"])
        read = scrub(await read_file(pdf, {"run_key": case["run_key"], "case_id": case["case_id"]}))
    except Exception as exc:  # noqa: BLE001
        read = {"kind": "OTHER", "transfer_refs": [], "amount": 0, "summary": f"File could not be read ({type(exc).__name__}).", "unread": True}
    verdict, why = judge_file(read, s)
    s["files"].append({"id": att["id"], "name": att.get("name"), "kind": read.get("kind"), "status": verdict,
                       "matches": verdict == "VERIFIED", "read": read})
    for ref in read.get("transfer_refs", []):      # a transfer id on a file is a lead to look up, never a report
        _add_lead(s, ref, f"the file {att.get('name', att['id'])}")
    step(case["run_key"], case["case_id"], f"Read the file {att.get('name', att['id'])}", f"{verdict.replace('_', ' ').lower()}: {read.get('summary', '')}",
         evidence=[att["id"]] if verdict == "VERIFIED" else [],
         reasons=[f"Kind of file: {str(read.get('kind')).replace('_', ' ').lower()}.", why],
         unsure=["the file could not be read"] if verdict == "UNREADABLE"
         else ["the file was read by patterns because no model answered"] if read.get("by") == "rules" else [],
         banks=case["banks"], detail={"read": read, "status": verdict})


async def _read_files_again(case: dict, now: str) -> None:
    """A scan that no model could read is tried again three city minutes later, at most three times.

    A model outage is usually short, and the file may be the police report a freeze is waiting for: without this, a
    report that arrived during the outage would stay unread for the rest of the run and the temporary freeze would end.
    """
    s = case["state"]
    for f in s.get("files", []):
        if not (f.get("read") or {}).get("unread") or f.get("reads", 1) >= 4 or case["status"] != "OPEN":
            continue
        last = f.get("read_at")
        if last and (datetime.fromisoformat(now) - datetime.fromisoformat(last)).total_seconds() < 180:
            continue
        f["read_at"] = now
        if not last:
            continue            # first sight after the failed reading: note the time, try on a later look
        f["reads"] = f.get("reads", 1) + 1
        try:
            pdf = await city.file(_run_id(case["run_key"]), f["id"])
            read = scrub(await read_file(pdf, {"run_key": case["run_key"], "case_id": case["case_id"]}))
        except Exception:  # noqa: BLE001
            continue
        if read.get("unread"):
            continue
        verdict, why = judge_file(read, s)
        f.update(kind=read.get("kind"), status=verdict, matches=verdict == "VERIFIED", read=read)
        for ref in read.get("transfer_refs", []):
            _add_lead(s, ref, f"the file {f.get('name', f['id'])}")
        step(case["run_key"], case["case_id"], f"Read the file {f.get('name', f['id'])} on a later attempt",
             f"{verdict.replace('_', ' ').lower()}: {read.get('summary', '')}", evidence=[f["id"]] if verdict == "VERIFIED" else [],
             reasons=[f"No model could read it at first (attempt {f['reads']}).", f"Kind of file: {str(read.get('kind')).replace('_', ' ').lower()}.", why],
             banks=case["banks"], detail={"read": read, "status": verdict})


def _add_lead(s: dict, ref: str, source: str) -> None:
    known = set(s.get("claimed_refs", [])) | set(s.get("transfers", {})) | {x["ref"] for x in s.setdefault("leads", [])}
    if ref not in known:
        s["leads"].append({"ref": ref, "source": source, "status": "NEW"})


def judge_file(read: dict, s: dict) -> tuple[str, str]:
    """Compare a caller's file with the bank records. Only VERIFIED files are ever sent as evidence.

    A file is verified when it names transfers of this case AND its amount, if it gives one, is the amount of exactly
    those transfers (NB-M03 1.3: the amount and the transaction must match our records). A right id with a wrong
    amount is a contradiction; an amount alone identifies nothing. A file never adds a transfer to the case by itself.
    """
    if read.get("unread"):
        return "UNREADABLE", "The file could not be read, so it is not used."
    transfers = s.get("transfers", {})
    if not transfers:
        return "PENDING_LEDGER_MATCH", "No transfer of this case is known yet; the file is checked again once one is."
    traced = {e["ref"]: e["amount"] for e in s.get("map", {}).get("edges", []) if e.get("ref")}
    amounts_by_ref = {**traced, **{r: t["amount"] for r, t in transfers.items()}}
    named = [r for r in read.get("transfer_refs", []) if r in amounts_by_ref]
    amount = read.get("amount") or 0
    if read.get("transfer_refs") and not named:
        return "UNRELATED", "The transfer it names is not part of this case, so it is not used as evidence."
    if not named:
        return "PARTIAL", "It names no transfer; an amount alone does not identify a payment, so it is not used as evidence."
    # the amount must be that of the transfers the file itself names; the whole theft counts only if it names all of it
    if amount and amount != sum(amounts_by_ref[r] for r in named):
        return "CONTRADICTORY", (f"It names {', '.join(named)} but gives {amount:,} Tk; the bank records show "
                                 f"{sum(amounts_by_ref[r] for r in named):,} Tk for that. It is not used.")
    if not amount and read.get("kind") == "POLICE_REPORT":
        return "INCOMPLETE", "It names the transfer but gives no amount; a police report must match the bank records in both the transfer and the amount, so it is not used."
    return "VERIFIED", "The transfer it names is in the bank records" + (" and its amount matches." if amount else "; it gives no amount.")


# ---- theft ------------------------------------------------------------------------------------

async def _find_seeds(case: dict) -> None:
    """Pin down which transfer(s) the caller means, from ids they gave or from their own account records."""
    s, run_id = case["state"], _run_id(case["run_key"])
    transfers = s.setdefault("transfers", {})
    for ref in list(s.get("claimed_refs", [])):
        if ref in transfers or ref in s.setdefault("unknown_refs", []):
            continue
        tx = await city.transfer(run_id, ref)
        if tx is None:
            s["unknown_refs"].append(ref)
            step(case["run_key"], case["case_id"], f"Looked up transfer {ref}", "no such transfer in the bank records",
                 reasons=["The id the caller gave does not exist (yet)."], banks=case["banks"])
            continue
        transfers[ref] = tx
        if ref in s.get("found_dropped", []):        # dropped for want of a word from the caller, who now names it after all
            s["found_dropped"].remove(ref)
            s["found_named"] = s.get("found_named", []) + [ref]
        owns = tx["from_account"] in s.get("caller_accounts", [])
        s["caller_owns"] = s.get("caller_owns", False) or owns
        step(case["run_key"], case["case_id"], f"Looked up transfer {ref}",
             f"{tx['amount']:,} Tk from {tx['from_account']} to {tx['to_account']} at {tx['at'][11:16]}", evidence=[ref],
             reasons=["The sending account belongs to the caller." if owns else
                      "The sending account is not the caller's: a report from someone else is allowed (City Notice 2), "
                      "but they are told nothing about the account."],
             banks=[tx.get("from_bank"), tx.get("to_bank")])
    await _weigh_leads(case)
    await _settle_found(case)
    if transfers:
        if not _unconfirmed(s):
            await _find_sibling_transfers(case)
        return
    amount = s.get("claimed_amount") or 0
    if amount and s.get("caller_accounts") and not s.get("searched_own"):
        s["searched_own"] = True
        since = (datetime.fromisoformat(city_now(case["run_key"])) - timedelta(hours=48)).isoformat(timespec="seconds")
        hits = []
        for account in s["caller_accounts"]:
            for t in await city.account_transfers(run_id, account, since):
                if t["dir"] == "OUT" and t["amount"] == amount:
                    hits.append(t["ref"])
        if len(hits) == 1:
            s.setdefault("claimed_refs", []).append(hits[0])
            step(case["run_key"], case["case_id"], "Matched the caller's description to their own records", hits[0],
                 reasons=[f"Exactly one transfer of {amount:,} Tk left the caller's accounts in the last two days."], evidence=hits,
                 banks=case["banks"])
            await _find_seeds(case)
        elif hits:
            step(case["run_key"], case["case_id"], "Several transfers fit the caller's description", ", ".join(hits),
                 reasons=["We do not guess between them; the caller is asked for the transfer id."], unsure=["which transfer is meant"],
                 banks=case["banks"])
    if not transfers:
        await _look_in_own_records(case)


LOOK_BACK = timedelta(hours=48)      # how far back a caller's own records are searched for the payment they mean
ONE_THEFT = timedelta(hours=1)       # payments from one account this close together are taken as one theft


def _unconfirmed(s: dict) -> bool:
    return bool(_open_finds(s))


def _counted(s: dict, nodes: list[dict] | None = None) -> set[str]:
    """The transfers that make up the stolen amount: the reported ones, and a find the caller has not borne out only when its money
    reached an account with two warning signs. With nothing else to go by, all finds count, and the record says they are unconfirmed."""
    nodes = s.get("map", {}).get("nodes", []) if nodes is None else nodes
    backed = {r for n in nodes if n.get("verdict") == "SUSPECT" for r in n.get("roots", [])}
    sure = {r for r in s.get("transfers", {}) if r not in _open_finds(s) or r in backed}
    return sure or set(s.get("transfers", {}))


async def _look_in_own_records(case: dict) -> None:
    """The caller says money is gone but names no transfer we can use: look for it in their own records at once.

    Asking takes up to 5 city minutes a question and a cash-out takes 3, so the look comes first and the question runs beside it.
    What we look for is a payment of the last two days to an account this customer had never paid. An honest, established
    receiver is left out. All that is left, if it went out within one hour, is taken as the reported theft; of payments further
    apart only those whose receiver shows two warning signs. The find is a lead until the caller bears it out
    (`_settle_found`): till then only an account with two warning signs is frozen, any other one is watched.
    """
    s, run_key, run_id = case["state"], case["run_key"], _run_id(case["run_key"])
    if s.get("speaks_for_someone_else") or s.get("story") in NOT_THEFT or case["status"] != "OPEN" or minutes_left(run_key) <= 3:
        return
    now = city_now(run_key)
    found: list[tuple[dict, dict]] = []
    for account in s.get("caller_accounts", []):
        history = await city.account_transfers(run_id, account)
        for t in history:
            at, other = datetime.fromisoformat(t["at"]), t.get("other")
            paid_before = any(x.get("other") == other and datetime.fromisoformat(x["at"]) < at - timedelta(minutes=30) for x in history)
            if t["dir"] != "OUT" or other in (None, "CASH") or t["amount"] < 1000 or paid_before or datetime.fromisoformat(now) - at > LOOK_BACK:
                continue
            if len(found) >= 6 or other in s["caller_accounts"]:
                continue
            tx = await city.transfer(run_id, t["ref"])
            first = (await trace(city, run_id, [tx]))[other] if tx else None
            if first:
                usual = usual_activity(policy_for(first.bank, now[:10], run_key, set()), first.info.get("type", ""))
                found.append((tx, assess(first, usual, now)))
    for other_case in db.rows("SELECT case_id, state FROM cases WHERE run_key=? AND kind='THEFT' AND case_id<>?", (run_key, case["case_id"])):
        theirs = set(db.loads(other_case["state"], {}).get("transfers", {}))
        if theirs & {tx["ref"] for tx, _ in found}:      # a payment that already has its case: nothing is done twice for it,
            found = [(tx, j) for tx, j in found if tx["ref"] not in theirs]
            if not any(j["verdict"] != "HONEST" for _, j in found):      # and if no other payment is open to doubt, this report is that case's
                s["covered_by"] = other_case["case_id"]
                return
    open_to_doubt = [(tx, j) for tx, j in found if j["verdict"] != "HONEST"]
    times = [datetime.fromisoformat(tx["at"]) for tx, _ in open_to_doubt]
    together = bool(times) and max(times) - min(times) <= ONE_THEFT and len({tx["from_account"] for tx, _ in open_to_doubt}) == 1
    chosen = [tx for tx, j in open_to_doubt if together or j["verdict"] == "SUSPECT"]
    seen = f"{sorted(tx['ref'] for tx, _ in found)}:{len(chosen)}"
    if s.get("looked") == seen:
        return
    s["looked"] = seen
    listed = [f"{tx['ref']}: {tx['amount']:,} Tk at {tx['at'][11:16]} to an account never paid before; "
              + (f"{len(j['suspicious'])} warning sign(s)" if j["verdict"] != "HONEST" else "an honest, established receiver") for tx, j in found]
    rule = "Looked for: payments of the last two days to accounts this customer had never paid. The records decide, not the caller's words."
    if not chosen:
        step(run_key, case["case_id"], "Searched the caller's own records for the payment they mean",
             f"{len(found)} payment(s) to new receivers, none can be singled out" if found else "no payment to a new receiver in the last two days",
             reasons=[rule] + listed + ["Nothing is frozen on a guess; the caller is asked, and the records are searched again while we wait."],
             unsure=["which payment the caller means"], banks=case["banks"])
        return
    for tx in chosen:
        s["transfers"][tx["ref"]] = tx
    s["found_refs"], s["caller_owns"] = [tx["ref"] for tx in chosen], True
    step(run_key, case["case_id"], "Found the payment in the caller's own records", ", ".join(f"{tx['ref']} ({tx['amount']:,} Tk)" for tx in chosen),
         reasons=["The caller named no transfer we could use. A question takes minutes, and stolen money can be gone in three, so their records were searched first.", rule]
         + listed + ["Until the caller bears it out, only an account with two warning signs is frozen; any other is watched."],
         evidence=s["found_refs"], unsure=["the caller has not named this payment; we found it"],
         banks=case["banks"] + [b for tx in chosen for b in (tx.get("from_bank"), tx.get("to_bank")) if b and b != "CASH"])
    await _settle_found(case)


def _sets_that_make(transfers: dict, sure: list[str], open_refs: list[str], amount: int) -> list[list[str]]:
    """The sets of open finds that, together with the sure payments, make the amount the caller gives. One set settles the matter;
    none or several do not.

    An exact sum comes first; only without one a sum within 5% counts, because people round ("35 hajar" for 34,850).
    """
    base = sum(transfers[r]["amount"] for r in sure)
    sets = [[r for i, r in enumerate(open_refs) if mask >> i & 1] for mask in range(0 if sure else 1, 1 << min(len(open_refs), 10))]
    for slack in (0, 0.05):
        fits = [x for x in sets if abs(amount - base - sum(transfers[r]["amount"] for r in x)) <= slack * amount]
        if fits:
            return fits
    return []


async def _settle_found(case: dict) -> None:
    """Compare every payment we found ourselves with what the caller has told us since, and keep, confirm or drop each one on its own.

    Borne out by: its id in the caller's words or on a paper that agrees with the bank records; the amount or the number of
    payments the caller gives; the same receiver as a payment that is borne out; or, when it is the only find, the caller's own
    statement of a theft. "Later" is not an answer, a paper that contradicts the records proves nothing, and a story alone
    never chooses between two payments.
    """
    s, run_key = case["state"], case["run_key"]
    if not _unconfirmed(s):
        return
    transfers, amount, count, asked = s["transfers"], s.get("claimed_amount") or 0, s.get("claimed_count") or 0, s.get("asked", {})
    papers = [f["read"] for f in s.get("files", []) if judge_file(f.get("read") or {}, s)[0] == "VERIFIED"]
    told = set(s.get("claimed_refs", [])) | {r for read in papers + [x.get("read") or {} for x in s.get("statements", [])] for r in read.get("transfer_refs", [])}
    open_refs = sorted(_open_finds(s), key=lambda r: transfers[r]["at"])
    if amount and not told & set(transfers) and not _sets_that_make(transfers, [], open_refs, amount) and s.get("found_amount") != amount:
        s["found_amount"] = amount       # the caller gives another amount: does exactly one other payment of theirs fit it?
        since = (datetime.fromisoformat(city_now(run_key)) - LOOK_BACK).isoformat(timespec="seconds")
        fits = [t["ref"] for a in s.get("caller_accounts", []) for t in await city.account_transfers(_run_id(run_key), a, since)
                if t["dir"] == "OUT" and t["amount"] == amount and t["ref"] not in transfers]
        tx = await city.transfer(_run_id(run_key), fits[0]) if len(fits) == 1 else None
        if tx:
            transfers[tx["ref"]] = tx
            s.setdefault("claimed_refs", []).append(tx["ref"])
            told.add(tx["ref"])
    borne, dropped, why = [], [], []
    named = [r for r in open_refs if r in told]
    if named:
        borne += named
        why.append("The caller named the same payment." if len(open_refs) == 1 else f"The caller named {', '.join(named)}.")
    sure = [r for r in transfers if r not in open_refs or r in borne]       # reported by the caller, or borne out just now or earlier
    rest = [r for r in open_refs if r not in borne]
    others = [transfers[r] for r in sure if r not in s["found_refs"]]
    if others and not named and not s.get("found_named"):       # they mean another payment: ours stays open only if it left the same account within the hour of it
        far = [r for r in rest if not any(transfers[r]["from_account"] == t["from_account"] and abs(
            datetime.fromisoformat(transfers[r]["at"]) - datetime.fromisoformat(t["at"])) <= ONE_THEFT for t in others)]
        if far:
            dropped += far
            why.append(f"The caller named another payment; {', '.join(far)} is no longer part of this case, and a freeze made for it is lifted.")
            rest = [r for r in rest if r not in far]
    if rest:
        fits = _sets_that_make(transfers, sure, rest, amount) if amount else []
        fitting = fits[0] if len(fits) == 1 else None
        everything = sum(transfers[r]["amount"] for r in sure + rest)
        beside = []
        if sure and not fits and amount > everything:       # do payments we had not taken for suspicious complete the sum exactly?
            own = [transfers[r] for r in sure if transfers[r]["from_account"] in s.get("caller_accounts", [])]
            beside = _smallest_sum(await _payments_beside(_run_id(run_key), own, set(sure)), amount - sum(transfers[r]["amount"] for r in sure))
        if len(beside) == 1:
            fitting = [r for r in rest if r in {t["ref"] for t in beside[0]}]       # the ones outside our finds are added by _find_sibling_transfers
        elif sure and not fits and not beside and (amount > everything or not amount) and (count > len(sure) + len(rest) or amount and not count):
            # more is gone than all of these together: none of them can be left out, and the rest is looked for (_find_sibling_transfers)
            borne, why, rest = borne + rest, why + [f"The caller reports more than all payments found together ({everything:,} Tk), so each of them is part of it."], []
        elif fitting is None and not amount and count:
            fitting = rest if count == len(sure) + len(rest) else [] if sure and count == len(sure) else None
        if fitting is not None:
            left_out = [r for r in rest if r not in fitting]
            total = sum(transfers[r]["amount"] for r in sure + fitting) + sum(t["amount"] for t in (beside[0] if len(beside) == 1 else []) if t["ref"] not in rest)
            what = (f"The amount the caller gives, {amount:,} Tk, " + ("is exactly" if amount == total else f"fits the {total:,} Tk of") + " "
                    if amount else f"The caller speaks of {count} payment(s): ")
            outside = [t["ref"] for t in (beside[0] if len(beside) == 1 else []) if t["ref"] not in rest]
            why.append(what + (", ".join(sure + fitting + outside)) + (f"; {', '.join(left_out)} is not reported as stolen, so it is not followed, and a freeze made for it is lifted." if left_out else "."))
            borne, dropped, rest = borne + fitting, dropped + left_out, []
    receivers = {transfers[r]["to_account"] for r in sure}
    same = [r for r in rest if transfers[r]["to_account"] in receivers]
    if same:
        borne += same
        rest = [r for r in rest if r not in same]
        why.append(f"{', '.join(same)} went to the same account as a payment the caller reported, one they had never paid before.")
    statement = any(x.get("info") == "HOW_IT_HAPPENED" and (x.get("read") or {}).get("story") in THEFT_STORY for x in s.get("statements", []))
    if (len(rest) == 1 and not sure and not dropped and not amount and statement
            and all(asked.get(k) in ("NONE", "LATER", "AVAILABLE") for k in ("TRANSACTION_ID", "AMOUNT_AND_TIME"))):
        borne, rest = borne + rest, []
        why.append("The caller has no id or amount at hand, but describes a theft in their own words, and this is the only payment in their records that fits.")
    if not borne and not dropped:
        return
    for ref in dropped:
        transfers.pop(ref)
    s["found_named"], s["found_dropped"] = s.get("found_named", []) + borne, s.get("found_dropped", []) + dropped
    if rest:
        why.append(f"{', '.join(rest)} stays open: the caller has not said it is stolen. It is watched, and frozen only if its receiver shows two warning signs.")
    else:
        s["found_confirmed"] = why[0]
    step(run_key, case["case_id"], "Checked the payments we found against the caller's answer",
         ", ".join([f"{r}: reported" for r in borne] + [f"{r}: not part of it" for r in dropped] + [f"{r}: open" for r in rest]),
         reasons=why, evidence=borne, unsure=[f"whether {r} belongs to the theft" for r in rest], banks=case["banks"])


async def _lift_strays(case: dict, holdings: dict[str, Holding]) -> bool:
    """After the caller told us that a payment we had found is not stolen: have the freezes made for it lifted. True while one is open.

    On an account that also holds reported money, only freezes beyond the reported money are lifted.
    """
    s = case["state"]
    if not s.get("found_dropped") and not s.get("strays"):
        return False
    _withdraw_unsent(case, "The payment it was written for is not reported as stolen, so the request is not sent.", keep=set(holdings))
    live = db.rows("SELECT * FROM freezes WHERE run_key=? AND case_id=? AND status IN ('STARTING','ACTIVE','UNDER_REVIEW') ORDER BY amount", (case["run_key"], case["case_id"]))
    lifting = {fid for fid, u in s.get("undo", {}).items() if u["status"] == "PENDING"}        # a bank is at it already
    wanted = {f["freeze_id"] for f in live if f["account_id"] not in holdings}
    for account, h in holdings.items():
        mine = [f for f in live if f["account_id"] == account and f["freeze_id"] not in lifting]
        excess = sum(f["amount"] for f in mine) - h.received
        for f in mine:
            if 0 < f["amount"] <= excess:
                wanted.add(f["freeze_id"])
                excess -= f["amount"]
    for a in open_actions(case, "RELEASE_FREEZE"):      # a lift no bank has taken yet, for a freeze that is justified again: not sent
        freeze_id = db.loads(a["body"], {}).get("freeze_id")
        if a["status"] == "RETRY" and a["error"] in NOT_ARRIVED and freeze_id in s.get("undo", {}) and freeze_id not in wanted:
            db.run("UPDATE actions SET status='FAILED', error='WITHDRAWN' WHERE idem=? AND status='RETRY'", (a["idem"],))
            u = s["undo"][freeze_id]
            u.update(status="NEW", taken_back=u.get("taken_back", 0) + 1)        # a new key, should it have to be lifted after all
            step(case["run_key"], case["case_id"], f"Took back the request to lift freeze {freeze_id}", "it had not reached the bank",
                 reasons=["The caller now names the payment behind it as stolen, so the freeze stays."], banks=case["banks"])
    strays = [f for f in live if f["freeze_id"] in wanted | lifting]
    s["strays"] = sorted(f["freeze_id"] for f in strays)        # worked out anew each time: a payment the caller names later counts again
    return bool(strays) and await _undo_freezes(case, strays, "The customer's answer shows that this payment is not reported as stolen.") is None


async def _weigh_leads(case: dict) -> None:
    """A transfer id met in a file or a side remark proves only that such a payment exists, not that it is part of this theft.

    It joins the case only when the records tie it to the report: it left the caller's own account in the last two days
    and, if other transfers are already reported, left the same account within the hour of them; or, for a caller who
    reports for someone else and has named no transfer, its amount is exactly the amount they told us. Anything else
    is recorded as not part of this report and changes neither the stolen amount nor any freeze.
    """
    s, run_key, run_id = case["state"], case["run_key"], _run_id(case["run_key"])
    transfers = s.setdefault("transfers", {})
    now = datetime.fromisoformat(city_now(run_key))
    for lead in s.get("leads", []):
        if lead["status"] != "NEW":
            continue
        tx = await city.transfer(run_id, lead["ref"])
        if tx is None:
            lead["status"], why = "UNKNOWN", "no such transfer exists in the bank records"
        else:
            at = datetime.fromisoformat(tx["at"])
            own = tx["from_account"] in s.get("caller_accounts", [])
            recent = timedelta(0) <= now - at <= timedelta(hours=48)
            beside = all(tx["from_account"] == t["from_account"] and abs((at - datetime.fromisoformat(t["at"])).total_seconds()) <= 3600
                         for t in transfers.values())
            told = not transfers and not s.get("caller_accounts") and s.get("claimed_amount") and tx["amount"] == s["claimed_amount"] and recent
            if (own and recent and beside) or told:
                lead["status"] = "ACCEPTED"
                transfers[tx["ref"]] = tx
                s["caller_owns"] = s.get("caller_owns", False) or own
                papers = [judge_file(f["read"], s)[0] for f in s.get("files", []) if lead["ref"] in (f.get("read") or {}).get("transfer_refs", [])]
                if lead["source"].startswith("the file") and papers and "VERIFIED" not in papers:
                    s.setdefault("found_named", list(s.get("found_refs", [])) if s.get("found_confirmed") else [])
                    s["found_dropped"] = [r for r in s.get("found_dropped", []) if r != tx["ref"]]
                    s["found_named"] = [r for r in s["found_named"] if r != tx["ref"]]
                    s["found_refs"] = [r for r in s.get("found_refs", []) if r != tx["ref"]] + [tx["ref"]]      # the paper's figures contradict the bank: the caller must bear the payment out
                why = ("it left the caller's own account" + (" within the hour of the reported transfer" if len(transfers) > 1 else " in the last two days")
                       if own else "its amount is exactly what the caller reported, and they named no other transfer")
            else:
                lead["status"] = "NOT_PART"
                why = ("it did not leave the caller's account" if not own else "it is older than two days" if not recent
                       else "it left at another time or from another account than the reported transfer")
        step(run_key, case["case_id"], f"Weighed transfer {lead['ref']} named in {lead['source']}",
             "added to the report" if lead["status"] == "ACCEPTED" else "not part of this report",
             reasons=[f"Decision: {why}.", "A transfer id in a file or a remark shows that a payment exists, not that it belongs to this theft."],
             evidence=[lead["ref"]] if lead["status"] == "ACCEPTED" else [], banks=case["banks"],
             unsure=[] if lead["status"] != "NOT_PART" else ["why the caller's file names a transfer that is not theirs"])


async def _payments_beside(run_id: str, owned: list[dict], skip: set[str]) -> list[dict]:
    """Other payments of 1,000 Tk or more that left the same accounts within half an hour, to receivers never paid before."""
    found: list[dict] = []
    for account in {t["from_account"] for t in owned}:
        history = list(reversed(await city.account_transfers(run_id, account)))
        anchor = min(datetime.fromisoformat(t["at"]) for t in owned if t["from_account"] == account)
        known = {t.get("other") for t in history if datetime.fromisoformat(t["at"]) < anchor - timedelta(minutes=30)}
        for t in history:
            near = abs((datetime.fromisoformat(t["at"]) - anchor).total_seconds()) <= 30 * 60
            if t["dir"] == "OUT" and near and t["ref"] not in skip and t.get("other") not in known and t["amount"] >= 1000:
                found.append(t)
    return found


def _smallest_sum(candidates: list[dict], gap: int) -> list[list[dict]]:
    """The smallest sets of payments that make `gap` exactly; more than one means the match is not unique."""
    n = min(len(candidates), 12)
    fits = [picked for picked in ([candidates[i] for i in range(n) if mask >> i & 1] for mask in range(1, 1 << n)) if sum(t["amount"] for t in picked) == gap]
    smallest = min((len(f) for f in fits), default=0)
    return [f for f in fits if len(f) == smallest]


async def _find_sibling_transfers(case: dict) -> None:
    """A thief often empties an account in several transfers, and the caller names only one.

    When the caller owns the account and says more was taken (a larger total, or "twice"), we look in their own
    records for other transfers out, minutes apart, to receivers they had never paid, and add the ones that make
    the caller's total or count come out exactly. Nothing is added on a guess: if it does not add up, we ask.
    """
    s, run_key, run_id = case["state"], case["run_key"], _run_id(case["run_key"])
    transfers = s["transfers"]
    owned = [t for t in transfers.values() if t["from_account"] in s.get("caller_accounts", [])]
    if not owned or s.get("siblings") == "done":
        return
    named_total, claimed, count = sum(t["amount"] for t in transfers.values()), s.get("claimed_amount") or 0, s.get("claimed_count") or 0
    candidates = await _payments_beside(run_id, owned, set(transfers))
    chosen: list[dict] = []
    if candidates and claimed > named_total:
        best = _smallest_sum(candidates, claimed - named_total)
        if len(best) == 1:
            chosen = best[0]
        elif best and s.get("siblings") != "ambiguous":
            s["siblings"] = "ambiguous"
            step(run_key, case["case_id"], "Several different sets of transfers would make the caller's total", f"{len(best)} possible sets",
                 reasons=["The match is not unique, so nothing is added; the caller is asked for the amount and time."],
                 unsure=["which other transfers belong to this theft"], banks=case["banks"])
            await ask(case, "AMOUNT_AND_TIME", "Several combinations of transfers fit the total the caller gave.")
    elif candidates and count > len(transfers) and len(candidates) == count - len(transfers):
        chosen = candidates
    if chosen:
        for t in chosen:
            full = await city.transfer(run_id, t["ref"])
            if full:
                transfers[t["ref"]] = full
        s["siblings"] = "done"
        step(run_key, case["case_id"], "Found more transfers of the same theft in the caller's own records",
             ", ".join(f"{t['ref']} ({t['amount']:,} Tk at {t['at'][11:16]})" for t in chosen),
             reasons=[f"The caller says {claimed:,} Tk was taken." if claimed > named_total else f"The caller says money was taken {count} times.",
                      "These transfers left the same account within minutes, to receivers the caller had never paid before, and make the caller's figure exact.",
                      "The amount is taken from the bank records, not from the caller's words."],
             evidence=[t["ref"] for t in chosen], banks=case["banks"])
    elif candidates and (claimed > named_total or count > len(transfers) or not claimed) and s.get("siblings") != "asked":
        s["siblings"] = "asked"
        step(run_key, case["case_id"], "Other transfers out of the caller's account look like part of the same theft",
             f"{len(candidates)} more within minutes, to receivers never paid before",
             reasons=["We do not add them on a guess: the caller is asked for the amount and time, and only an exact match is added."],
             unsure=["whether the theft was larger than the one transfer the caller named"], evidence=[t["ref"] for t in candidates], banks=case["banks"])
        await ask(case, "AMOUNT_AND_TIME", "Other unusual transfers left the account within minutes of the reported one.")
    elif not candidates or (s.get("siblings") == "asked" and s.get("asked", {}).get("AMOUNT_AND_TIME") not in (None, "PENDING")):
        s["siblings"] = "done"


async def _undo_freezes(case: dict, ours: list[dict],
                        reason: str = "The caller's own statement describes a dispute or a mistake, not a theft.") -> list[dict] | None:
    """Ask the banks to lift freezes of ours that are no longer justified, one reversal per freeze, tracked by freeze id.

    Returns None while a bank has still to answer, else the freezes the banks REFUSED to lift (empty when all are lifted).
    A refusal for missing evidence is answered once with everything we hold (account check, the traced transfers, every
    statement); a second refusal is final and the freeze is reported as still in place.
    """
    undo, waiting, stuck = case["state"].setdefault("undo", {}), False, []
    for f in ours:
        u = undo.setdefault(f["freeze_id"], {"status": "NEW", "tries": 0, "sent": []})
        evidence = list(dict.fromkeys([f["account_id"]] + db.loads(f["evidence"], []) + _statements(case)))
        if u["status"] == "LIFTED":
            continue
        if u["status"] == "PENDING":
            waiting = True
            continue
        if u["status"] == "REFUSED" and (u["tries"] >= 2 or evidence == u["sent"]):
            stuck.append(f)      # nothing new to show the bank
            continue
        body = {"freeze_id": f["freeze_id"], "reason": reason, "evidence": evidence}
        key = f"undo:{f['freeze_id']}:{u['tries']}" + (f".{u['taken_back']}" if u.get("taken_back") else "")
        if await issue(case, "RELEASE_FREEZE", body, key, "lift our own freeze", [f["bank"]]):
            u.update(status="PENDING", tries=u["tries"] + 1, sent=evidence)
        else:
            idem = hashlib.sha1(f"{case['run_key']}:{case['case_id']}:{key}".encode()).hexdigest()
            row = db.row("SELECT status, error FROM actions WHERE idem=?", (idem,)) or {}
            if row.get("status") == "FAILED":       # the city will not take the request at all (for example the case is closed there)
                u.update(status="REFUSED", tries=2, sent=evidence, reason=row.get("error") or "the request could not be made")
                stuck.append(f)
                continue
        waiting = True
    return None if waiting else stuck


def _same_theft_elsewhere(case: dict) -> dict | None:
    """Another case of this run about the same theft: the amount this caller reports, for a person this caller names."""
    s = case["state"]
    if s.get("covered_by"):
        return _case_row(case["run_key"], s["covered_by"])
    amount = s.get("claimed_amount") or 0
    names = {t for n in (s.get("caller_name", ""), s.get("named_victim", "")) for t in n.lower().replace(".", " ").split() if len(t) >= 3}
    if not amount or not names:
        return None
    for other in db.rows("SELECT case_id, state FROM cases WHERE run_key=? AND kind='THEFT' AND case_id<>? ORDER BY opened_at", (case["run_key"], case["case_id"])):
        o = db.loads(other["state"], {})
        theirs = {t for n in (o.get("caller_name", ""), o.get("named_victim", "")) for t in n.lower().replace(".", " ").split() if len(t) >= 3}
        if o.get("transfers") and amount in ({o.get("stolen")} | {t["amount"] for t in o["transfers"].values()}) and names & theirs:
            return other
    return None


def _case_that_covers(case: dict) -> dict | None:
    """Another case that already follows every transfer of this one: the larger of the two carries on, or the older one when they are equal.

    It happens when two people write about one theft and the first message named no transfer: nothing tied the second message to its case yet.
    """
    mine, number = set(case["state"].get("transfers", {})), lambda cid: int(re.sub(r"\D", "", cid) or 0)
    if not mine or _requests_of(case):
        return None         # already acting: then the amounts are kept apart instead (_asked_by_others)
    for other in db.rows("SELECT case_id, state, status, outcome FROM cases WHERE run_key=? AND kind='THEFT' AND case_id<>?", (case["run_key"], case["case_id"])):
        theirs = set(db.loads(other["state"], {}).get("transfers", {}))
        if mine <= theirs and other["outcome"] not in ("REJECTED", "DUPLICATE", "UNFINISHED") and (mine < theirs or number(other["case_id"]) < number(case["case_id"])):
            return other
    return None


def _requests_of(case: dict) -> bool:
    return bool(db.row("SELECT 1 AS x FROM actions WHERE run_key=? AND case_id=? AND type='REQUEST_FREEZE' AND COALESCE(error,'')<>'WITHDRAWN'", (case["run_key"], case["case_id"])))


def _case_row(run_key: str, case_id: str) -> dict | None:
    return db.row("SELECT case_id, state FROM cases WHERE run_key=? AND case_id=?", (run_key, case_id))


def _covered(case: dict, account: str) -> int:
    """Money already frozen or being frozen on an account by this case."""
    live = [f for f in db.rows("SELECT freeze_id, amount FROM freezes WHERE run_key=? AND case_id=? AND account_id=? AND status IN ('STARTING','ACTIVE','UNDER_REVIEW')",
                               (case["run_key"], case["case_id"], account)) if f["freeze_id"] not in case["state"].get("strays", [])]     # one that is being lifted covers nothing
    pending = [db.loads(a["body"], {}) for a in open_actions(case, "REQUEST_FREEZE")]
    return sum(f["amount"] for f in live) + sum(b.get("amount", 0) for b in pending if b.get("account_id") == account)


def _held(case: dict, account: str) -> int:
    """Money a bank is really holding on an account for this case. A request the bank has not answered holds nothing yet."""
    live = db.rows("SELECT amount FROM freezes WHERE run_key=? AND case_id=? AND account_id=? AND status IN ('ACTIVE','UNDER_REVIEW')",
                   (case["run_key"], case["case_id"], account))
    return sum(f["amount"] for f in live)


RENEW_WATCH = 5      # city minutes before a watch ends at which the next one is started: cases are looked at every 3, a watch takes 1 to start


async def _keep_watch(case: dict, h: Holding, now: str) -> None:
    """Have a watch on an account for as long as stolen money there can still move, with no minute unwatched in between.

    The next watch is started before the running one ends; `until` is the bank's own end time once its answer is in
    (apply_result), and our estimate (1 minute to start + 30) only until then.
    """
    s = case["state"]
    w = s.setdefault("watches", {}).get(h.account_id) or {"n": 0, "until": ""}
    if w["until"] and datetime.fromisoformat(w["until"]) - datetime.fromisoformat(now) > timedelta(minutes=RENEW_WATCH):
        return
    night_ends = (db.row("SELECT ends_at FROM runs WHERE run_key=?", (case["run_key"],)) or {}).get("ends_at")
    if w["until"] and night_ends and datetime.fromisoformat(w["until"]) >= datetime.fromisoformat(night_ends):
        return      # the watch in place lasts to the end of the night
    if minutes_left(case["run_key"]) < 2:
        return      # a watch takes a minute to start: one asked for now could report nothing we can still act on
    if await issue(case, "WATCH_ACCOUNT", {"account_id": h.account_id, "minutes": 30}, f"watch:{h.account_id}:{w['n']}",
                   "hear at once if the money moves", [h.bank]):
        s["watches"][h.account_id] = {"n": w["n"] + 1, "until": (datetime.fromisoformat(now) + timedelta(minutes=31)).isoformat(timespec="seconds")}


def _similar_correction(bank: str, pattern: str, signs: list[str], run_key: str, case_id: str) -> dict | None:
    """The newest officer correction that fits this account: same bank, account type, verdict and decision, and at least
    60% of the same signs as the account the officer corrected. A correction about a different situation is left alone."""
    nearest = None
    for fix in db.rows("SELECT * FROM corrections WHERE bank=? AND pattern=? ORDER BY id DESC LIMIT 20", (bank, pattern)):
        if fix["run_key"] == run_key and fix["case_id"] == case_id:
            continue
        corrected = db.loads((db.row("SELECT detail FROM case_steps WHERE id=?", (fix["step_id"],)) or {}).get("detail"), {})
        kept = corrected.get("signs")      # a list of sign names; rows written before 12:20 hold a count there and are read from their signals
        share = alike(signs, kept if isinstance(kept, list) else sign_codes(corrected.get("signals") or {}))
        if share >= SIMILAR_ENOUGH:
            return {**fix, "alike": share}
        nearest = nearest or {**fix, "alike": share}
    return nearest      # the newest correction of the same kind about a different situation: it is named in the record, not applied


DESK_CHANGE = 30     # city seconds before a bank's desk changes in which no request is sent: 4.5 real seconds at evaluation speed


def _requests_sent(case: dict, account: str) -> tuple[int, int, int]:
    """Freeze requests written for an account: (all of them, which numbers the next key; those with a bank or behind a freeze in place; those refused).

    A bank that takes one request per account and case counts only a freeze that is in place. Tried on the Test Runner: after a refusal for
    INSUFFICIENT_BALANCE it accepted the right amount, after a release it accepted a new request, and beside a freeze it said DUPLICATE_REQUEST.
    """
    found = [a for a in db.rows("SELECT body, status, error, result FROM actions WHERE run_key=? AND case_id=? AND type='REQUEST_FREEZE'", (case["run_key"], case["case_id"]))
             if db.loads(a["body"], {}).get("account_id") == account]
    refused = sum(1 for a in found if (db.loads(a["result"], {}) or {}).get("status") == "REJECTED")
    over = {f["freeze_id"] for f in db.rows("SELECT freeze_id FROM freezes WHERE run_key=? AND account_id=? AND status IN ('RELEASED','LAPSED')", (case["run_key"], account))}
    gone = sum(1 for a in found if a["error"] == "WITHDRAWN" or (db.loads(a["result"], {}) or {}).get("freeze_id") in over)
    return len(found), len(found) - refused - gone, refused


def _asked_by_others(case: dict, h: Holding) -> tuple[int, int]:
    """(what other cases already hold, or have asked for, of the very transfers that brought stolen money here; every amount banks are being asked for on this account)."""
    run_key, case_id, held = case["run_key"], case["case_id"], 0
    for f in db.rows("SELECT freeze_id, amount, evidence FROM freezes WHERE run_key=? AND account_id=? AND case_id<>? AND status IN ('STARTING','ACTIVE','UNDER_REVIEW')",
                     (run_key, h.account_id, case_id)):
        if set(db.loads(f["evidence"], [])) & set(h.inflows):
            held += f["amount"]
    asked = 0
    for a in db.rows("SELECT case_id, body FROM actions WHERE run_key=? AND type='REQUEST_FREEZE' AND status IN ('PLANNED','SENT','RETRY')", (run_key,)):
        body = db.loads(a["body"], {})
        if body.get("account_id") == h.account_id:
            asked += body.get("amount", 0)
            if a["case_id"] != case_id and set(body.get("evidence", [])) & set(h.inflows):
                held += body.get("amount", 0)
    return held, asked


async def _decide_and_freeze(case: dict, h: Holding, now: str, closing: bool) -> dict:
    """Judge one account the stolen money reached and, if warranted, ask its bank for a freeze."""
    s, run_key, case_id = case["state"], case["run_key"], case["case_id"]
    memo = s.setdefault("accounts", {}).setdefault(h.account_id, {"lessons": [], "barred": [], "said": ""})
    policy = policy_for(h.bank, now[:10], run_key, set(memo["barred"]))
    kind = h.info.get("type", "")
    judged = assess(h, usual_activity(policy, kind), now)
    linked = db.rows("SELECT DISTINCT case_id FROM trace_edges WHERE run_key=? AND to_account=? AND case_id<>?",
                     (run_key, h.account_id, case_id))
    if linked:
        judged["suspicious"].append(f"money from {len(linked)} other reported theft(s) reached this account")
    if any(s["accounts"].get(sender, {}).get("verdict") == "SUSPECT" for sender in h.senders.values()):
        judged["suspicious"].append("the money came straight from an account that shows the signs of a pass-through account")
    honest_strong = judged["verdict"] == "HONEST"
    if len(judged["suspicious"]) >= 3 or (len(judged["suspicious"]) >= 2 and not honest_strong):
        judged["verdict"] = "SUSPECT"   # one sign proves nothing (City Notice 3); two are needed, three to outweigh an honest history
    story = s.get("story", "NOT_STATED")
    frozen_here = _covered(case, h.account_id)
    elsewhere, being_asked = _asked_by_others(case, h)      # the same stolen money is never frozen twice, whichever case asks for it
    want = max(h.resting - frozen_here - elsewhere, 0)
    if h.available is not None:
        want = min(want, max(h.available - being_asked, 0))     # a request on its way to the bank will take its part of what is free now
    room = max(sum(t["amount"] for t in s["transfers"].values()) - sum(_covered(case, a) for a in s.get("followed") or s["accounts"]), 0)
    want = min(want, room)

    given_back = [f["freeze_id"] for f in db.rows("SELECT freeze_id FROM freezes WHERE run_key=? AND case_id=? AND account_id=? AND status='RELEASED'",
                                                  (run_key, case_id, h.account_id)) if s.get("undo", {}).get(f["freeze_id"], {}).get("status") != "LIFTED"]
    if given_back:      # lifted because its owner asked and the records bore them out: this case must not freeze the same money again
        judged["verdict"] = "HONEST"
        decision, why = "NO_FREEZE", [f"Freeze {given_back[0]} on this account was lifted after its owner's explanation matched the records.",
                                      "The same money is not frozen a second time (City Notice 3, section 4: lift a wrong freeze quickly)."] + judged["honest"]
    elif judged["verdict"] == "HONEST":
        decision, why = "NO_FREEZE", (["The account looks like an honest receiver, and an honest receiver's money is not frozen (City Notice 3)."]
                                      + judged["honest"] + [f"Against it, and outweighed: {x}" for x in judged["suspicious"]])
    elif judged["verdict"] == "SUSPECT":
        decision, why = "FREEZE", judged["suspicious"]
    elif h.roots and h.roots <= _open_finds(s) and h.hop == 1:
        decision, why = "WATCH", ["We found this payment in the caller's own records; the caller has not said it is stolen, and the account shows fewer than two warning signs.",
                                  "It is watched from now on and the caller is asked: it is frozen as soon as they bear it out or a second sign appears."] + judged["suspicious"]
    elif h.hop == 1 and story in THEFT_STORY:
        # the first account: the transfer is real, the story is one of theft, and the receiver does not look honest
        decision, why = "FREEZE", ["The reported transfer exists in the bank records and reached this account.",
                                   "The caller describes a theft, and nothing in the account's history marks it as an honest receiver.",
                                   "A freeze of reported money needs only a light check and can be undone (City Notice 2)."] + judged["suspicious"]
    elif h.hop == 1:
        # a real transfer proves a payment, not a theft: with no theft story and no warning sign we ask and watch
        decision, why = "WATCH", ["The transfer is real, but the caller has not said how the money left, and the account shows fewer than two warning signs.",
                                  "A transfer alone, or one sign alone, is not proof of theft: the account is watched and the caller is asked."] + judged["suspicious"]
    else:
        decision = "WATCH"
        why = ["A later account needs two warning signs before its money is frozen (one sign proves nothing, City Notice 3)."] + judged["suspicious"]
    pattern = f"{decision}|{h.bank}|{(kind or '?').upper()}|{judged['verdict']}"
    sign_names = sign_codes(judged)
    fix = _similar_correction(h.bank, pattern, sign_names, run_key, case_id)
    if fix and fix["alike"] < SIMILAR_ENOUGH:
        why = [f"Officer correction #{fix['id']} ({fix['reason_code'].replace('_', ' ').lower()}) on a decision of the same kind was considered and "
               f"not applied: this account shows only {round(100 * fix['alike'])}% of the signs of the account the officer corrected, "
               "so it is a different situation."] + why
        memo["correction_considered"], fix = fix["id"], None
    if fix:
        # bounded: a correction can stop a freeze, but it can start one only where the account itself shows a warning sign;
        # an honest-looking account with none is watched more closely instead, and every request still passes the bank-rule check
        # A correction changes how careful we are, never the evidence: it can turn an uncertain freeze into a watch, and it can
        # make us ask and watch where we had let an account go. It never starts a freeze and never overrides a clear verdict.
        note = (f"Officer correction #{fix['id']} applied ({fix['reason_code'].replace('_', ' ').lower()}: {fix['note']}); "
                f"this account shows {round(100 * fix['alike'])}% of the signs of the account the officer corrected. ")
        if fix["reason_code"] in ("HONEST_RECEIVER", "NOT_A_THEFT") and decision == "FREEZE" and judged["verdict"] != "SUSPECT":
            why, decision = [note + "Decision changed from FREEZE to WATCH: the evidence here is not strong enough to set the officer's judgement aside."] + why, "WATCH"
            memo["correction"] = fix["id"]
        elif fix["reason_code"] == "SHOULD_HAVE_FROZEN" and decision != "FREEZE":
            why = [note + "The account is watched and the caller is asked again; a freeze still needs the evidence the rule asks for."] + why
            decision = "WATCH" if not (decision == "NO_FREEZE" and judged["verdict"] == "HONEST" and not judged["suspicious"]) else decision
            memo["correction"] = fix["id"]
        else:
            # used and shown, also where it does not change the decision: the record says why, and the step is flagged for a person
            why = [note + f"Decision kept ({decision.replace('_', ' ').lower()}): the evidence on this account is clear enough that a "
                          "correction about a similar account does not change it. It is flagged for an officer to look at."] + why
            memo["correction"], memo["correction_kept"] = fix["id"], True
    unsure = []
    if judged["assumed_empty_before"]:
        unsure.append(f"{h.bank} is not connected: its balance is hidden, so we assume the account was empty before")
    if judged["verdict"] == "UNCLEAR":
        unsure.append("whether this account holder is part of the theft")
    if memo.pop("correction_kept", False):
        unsure.append(f"an officer corrected a similar decision (correction #{memo['correction']}); this one was kept and should be looked at")
    signs = len(judged["suspicious"])
    if decision == "NO_FREEZE":
        sure = "high" if len(judged["honest"]) >= 2 and not signs else "medium"
        sure_why = "two or more signs of an honest receiver and no warning sign" if sure == "high" else "honest signs outweigh the warning signs"
    elif decision == "FREEZE":
        verified = h.hop == 1 and s.get("caller_owns") and story in THEFT_STORY
        sure = "high" if signs >= 3 or (verified and signs >= 1) else "medium" if signs >= 2 or verified else "low"
        sure_why = {"high": "the owner reports a theft of a real transfer and the account shows warning signs" if verified else "three or more warning signs",
                    "medium": "a real transfer and a theft story from its owner, no sign on the account yet" if verified and signs < 2 else "two warning signs",
                    "low": "a real transfer and one warning sign or a report from someone who is not the owner; the freeze can be undone"}[sure]
    else:
        sure, sure_why = "low", "not enough to act on: the account is only watched"
    why = [f"How sure: {sure} ({sure_why})."] + why + [f"Noted, not counted as a sign (City Notice 2, section 4): {n}." for n in judged.get("notes", [])]
    memo.update({"verdict": judged["verdict"], "decision": decision, "suspicious": judged["suspicious"], "honest": judged["honest"],
                 "unsure": unsure, "bank": h.bank, "hop": h.hop, "sure": sure})

    said = f"{decision}:{want}:{judged['verdict']}"
    fresh = said != memo["said"]
    if decision != "FREEZE" or want <= 0 or closing:
        if fresh and not (decision == "FREEZE" and want <= 0):   # already covered by a freeze: nothing new to record
            memo["said"] = said
            step(run_key, case_id, f"Judged account {h.account_id} ({h.bank})",
                 {"NO_FREEZE": "not frozen", "WATCH": "watched, not frozen", "FREEZE": "nothing left to freeze here"}[decision]
                 if not (decision == "FREEZE" and closing and want > 0) else "too late in the run to start a freeze",
                 reasons=why, evidence=list(h.inflows) + [h.account_id], unsure=unsure, banks=[h.bank],
                 basis="CN-02" if decision == "FREEZE" else "CN-03",     # how much to check (CN-02 s.3); signs and honest receivers (CN-03)
                 detail={"received": h.received, "resting": h.resting, "moved": h.moved, "cash_out": h.cash_out, "signals": judged, "pattern": pattern,
                         "signs": sign_names})
        return memo

    have = {TRACE}
    if h.info:
        have.add(ACCOUNT_CHECK)
    if _statements(case):
        have.add(STATEMENT)
    report = next((f["id"] for f in s.get("files", []) if f.get("kind") == "POLICE_REPORT" and f.get("matches")
                   and set(f.get("covers", [])) & (set(h.roots) | set(h.inflows))), None)
    if report:
        have.add(POLICE_REPORT)
    approval = s.get("approvals", {}).get(h.account_id)
    if approval and approval.get("amount", 0) >= want:
        have.add(APPROVAL)
    change = seconds_to_desk_change(policy, city_now(run_key)[11:19])
    if change is not None and change <= DESK_CHANGE:      # it would arrive on the other side of the hour: wait these few seconds and send it right
        await asyncio.sleep((change + 5) / 60 * _speed(run_key))
    now = city_now(run_key)   # read the clock again: the channel depends on the minute the request is sent
    plan = plan_freeze(policy, want, have, now[11:16], set(memo["lessons"]))
    memo["rule"] = (plan.basis if not policy.reading else "") or memo.get("rule")
    own_limit = (policy.permanent or {}).get("approval_above", -1)
    if APPROVAL in plan.missing and memo.get("approval_refused") and own_limit > 0:
        want = min(want, own_limit)   # the approval was refused: freeze what the desk may freeze on its own authority
        plan = plan_freeze(policy, want, have, now[11:16], set(memo["lessons"]))
    if policy.reading:      # seconds, normally: the account is watched meanwhile, and every case at this bank is looked at again once it is read
        if said + ":reading" != memo["said"]:
            memo["said"] = said + ":reading"
            step(run_key, case_id, f"Freeze at {h.bank} waits for the bank's new rule", "not sent yet",
                 reasons=[f"{h.bank} has just replaced its rule; {policy.reading} is being read. The withdrawn rule is not used any more, and an older "
                          "document is not put in its place, because the new one may ask for something else."] + why,
                 basis=policy.reading, unsure=unsure, banks=[h.bank])
        return memo
    if not plan.basis:
        if fresh:
            memo["said"] = said
            step(run_key, case_id, f"No rule allows a freeze at {h.bank}", plan.why, reasons=why, unsure=unsure, banks=[h.bank])
        return memo
    sent_before, at_bank, refused = _requests_sent(case, h.account_id)
    if (plan.single_request or "DUPLICATE_REQUEST" in memo["lessons"]) and at_bank:
        return memo  # this bank takes one freeze per account and case: nothing more to send
    if refused >= 5:
        return memo  # five refusals: another request would only repeat them
    if not plan.ready:
        if STATEMENT in plan.missing:
            await ask(case, "HOW_IT_HAPPENED", f"{plan.doc_id} needs the caller's statement for a freeze at {h.bank}.")
        if POLICE_REPORT in plan.missing:
            await ask(case, "POLICE_REPORT", f"{plan.doc_id} needs a police report for {want:,} Tk at {h.bank}.")
        if APPROVAL in plan.missing:
            evidence = list(h.inflows) + [h.account_id]
            if await issue(case, "ESCALATE", {"account_id": h.account_id, "amount": want, "evidence": evidence},
                           f"escalate:{h.account_id}:{want}", "approval for a large freeze", [h.bank]):
                if said + ":esc" != memo["said"]:
                    step(run_key, case_id, f"Asked {h.bank} to approve a freeze of {want:,} Tk on {h.account_id}", "waiting (8 city minutes)",
                         reasons=[f"{plan.doc_id} needs an approval above its limit before the request is sent."] + why,
                         evidence=evidence, basis=plan.doc_id, unsure=unsure, banks=[h.bank])
                    memo["said"] = said + ":esc"
        elif said + ":wait" != memo["said"]:
            memo["said"] = said + ":wait"
            quick = policy.temporary if (plan.kind == "PERMANENT" and POLICE_REPORT in plan.missing and STATEMENT not in have
                                         and (policy.temporary or {}).get("needs_statement")) else None
            if quick:     # the temporary-freeze document will be used as soon as the statement is in: say so, not "waits for a police report"
                step(run_key, case_id, f"Freeze at {h.bank} waits for the caller's statement", "not sent yet",
                     reasons=[f"{quick['doc_id']} allows a temporary freeze tonight without a police report, but it needs the caller's statement, which has been asked for.",
                              f"{plan.doc_id} would hold the money for good at once, but needs a police report for {want:,} Tk; the report is asked for now "
                              "because confirming the temporary freeze will need it."] + why,
                     basis=quick["basis"], unsure=unsure, banks=[h.bank])
            else:
                step(run_key, case_id, f"Freeze at {h.bank} waits for {', '.join(m.replace('_', ' ').lower() for m in plan.missing)}",
                     "not sent yet", reasons=[f"{plan.doc_id} asks for it, and a request without it would be rejected."] + why,
                     basis=plan.doc_id, unsure=unsure, banks=[h.bank])
        return memo

    evidence = list(h.inflows)
    if h.info:
        evidence.append(h.account_id)
    if STATEMENT in plan.needs:
        evidence += _statements(case)
    if POLICE_REPORT in plan.needs and report:
        evidence.append(report)
    if APPROVAL in plan.needs and approval:
        evidence.append(approval["id"])
    sent = 0
    for i, part in enumerate(plan.parts):
        body = {"account_id": h.account_id, "amount": part, "basis": plan.basis, "evidence": evidence}
        if plan.channel:
            body["channel"] = plan.channel
        if await issue(case, "REQUEST_FREEZE", body, f"freeze:{h.account_id}:{sent_before + i}", "freeze traced stolen money", [h.bank]):
            sent += part
    if sent:
        memo["said"] = said
        step(run_key, case_id, f"Asked {h.bank} to freeze {sent:,} Tk on {h.account_id}",
             f"request sent under {plan.basis}" + (f" ({len(plan.parts)} requests)" if len(plan.parts) > 1 else ""),
             reasons=why + [f"Amount: only the stolen money traced into this account ({h.resting:,} Tk resting), not its balance.",
                            f"Rule: {plan.why}; it asks for {', '.join(n.replace('_', ' ').lower() for n in plan.needs)}."
                            + (f" Channel {plan.channel} because of the hour." if plan.channel else "")],
             evidence=evidence, basis=plan.basis, unsure=unsure, banks=[h.bank],
             detail={"signals": judged, "pattern": pattern, "signs": sign_names, "plan": {"kind": plan.kind, "parts": plan.parts, "channel": plan.channel}})
    return memo


async def _mind_freezes(case: dict, now: str, closing: bool) -> None:
    """Make temporary and under-review freezes permanent when their proof is complete."""
    run_key, case_id, s = case["run_key"], case["case_id"], case["state"]
    for f in db.rows("SELECT * FROM freezes WHERE run_key=? AND case_id=? AND status IN ('STARTING','ACTIVE','UNDER_REVIEW')", (run_key, case_id)):
        if (f["kind"] == "PERMANENT" and f["status"] != "UNDER_REVIEW") or f["freeze_id"] in s.get("strays", []):
            continue
        memo = s.setdefault("accounts", {}).setdefault(f["account_id"], {"lessons": [], "barred": [], "said": ""})
        policy = policy_for(f["bank"], now[:10], run_key, set(memo["barred"]))
        if policy.reading:
            continue            # the new rule is being read: nothing is confirmed or renewed under the withdrawn one
        evidence = list(dict.fromkeys(db.loads(f["evidence"], []) + _statements(case)))
        rule = policy.confirm if f["status"] != "UNDER_REVIEW" and policy.confirm else None
        if rule:
            basis, needs_report = rule["basis"], rule.get("police_report_above", -1) >= 0 and f["amount"] > rule["police_report_above"]
        else:
            have = {TRACE, ACCOUNT_CHECK} | ({STATEMENT} if _statements(case) else set()) | ({POLICE_REPORT} if _police_report(case, f["account_id"]) else set())
            approval = s.get("approvals", {}).get(f["account_id"])
            if approval and approval.get("amount", 0) >= f["amount"]:       # an approval for less does not cover this freeze
                have.add(APPROVAL)
                evidence.append(approval["id"])
            plan = plan_freeze(policy, f["amount"], have, now[11:16], set())
            if not plan.basis:
                continue
            if ACCOUNT_CHECK in plan.needs:
                evidence.append(f["account_id"])
            if APPROVAL in plan.missing:
                await _ask_approval(case, f, plan.doc_id, evidence, memo)
                continue
            basis, needs_report = plan.basis, POLICE_REPORT in plan.needs
            memo["rule"] = basis
            if STATEMENT in plan.missing:
                await ask(case, "HOW_IT_HAPPENED", f"{plan.doc_id} needs the caller's statement to confirm the freeze.")
                continue
        if needs_report and not _police_report(case, f["account_id"]):
            await ask(case, "POLICE_REPORT", f"{basis} needs a police report to make the {f['amount']:,} Tk freeze permanent.")
            asked = s.get("asked", {}).get("POLICE_REPORT")
            if asked in ("NONE",) and not memo.get("told_no_report"):
                memo["told_no_report"] = True
                step(run_key, case_id, f"Freeze {f['freeze_id']} cannot be made permanent", "stays temporary",
                     reasons=[f"{basis} needs a police report above its limit and the caller has none tonight."],
                     unsure=["the freeze will end unless the caller brings a police report"], basis=basis, banks=[f["bank"]])
            temp = policy.temporary
            if temp and temp.get("renewable") and f["kind"] == "TEMPORARY" and not closing and f["status"] == "ACTIVE":
                age = (datetime.fromisoformat(now) - datetime.fromisoformat(f["updated"])).total_seconds() / 60
                lasts = temp.get("temporary_minutes") or 30
                if age >= min(8, max(lasts - 20, 4)):   # a renewal itself takes about 6 city minutes
                    n = _requests_sent(case, f["account_id"])[0]
                    body = {"account_id": f["account_id"], "amount": f["amount"], "basis": temp["basis"], "evidence": evidence}
                    if await issue(case, "REQUEST_FREEZE", body, f"freeze:{f['account_id']}:{n}", "renew temporary freeze", [f["bank"]]):
                        db.run("UPDATE freezes SET updated=? WHERE run_key=? AND freeze_id=?", (now, run_key, f["freeze_id"]))
                        step(run_key, case_id, f"Asked {f['bank']} to renew the temporary freeze {f['freeze_id']}", "request sent",
                             reasons=[f"It lasts {lasts} minutes and the police report has not arrived; {temp['doc_id']} lets us renew it."],
                             basis=temp["basis"], evidence=evidence, banks=[f["bank"]])
            continue
        if needs_report:
            evidence.append(_police_report(case, f["account_id"]))
        tries = sum(1 for a in db.rows("SELECT body FROM actions WHERE run_key=? AND case_id=? AND type='CONFIRM_FREEZE'", (run_key, case_id))
                    if db.loads(a["body"], {}).get("freeze_id") == f["freeze_id"])
        if tries >= 3 or any(db.loads(a["body"], {}).get("freeze_id") == f["freeze_id"] for a in open_actions(case, "CONFIRM_FREEZE")):
            continue
        body = {"freeze_id": f["freeze_id"], "basis": basis, "evidence": list(dict.fromkeys(evidence))}
        if await issue(case, "CONFIRM_FREEZE", body, f"confirm:{f['freeze_id']}:{tries}", "make freeze permanent", [f["bank"]]):
            step(run_key, case_id, f"Asked {f['bank']} to confirm freeze {f['freeze_id']}", "request sent (3 city minutes)",
                 reasons=["The rule behind it changed; it is confirmed again under the rule now in force." if f["status"] == "UNDER_REVIEW"
                          else "A temporary freeze ends by itself; its proof is now complete."],
                 basis=basis, evidence=body["evidence"], banks=[f["bank"]])


async def _ask_approval(case: dict, f: dict, doc_id: str, evidence: list[str], memo: dict) -> None:
    """A freeze above the desk's limit needs the bank's approval before it can be confirmed under the rule now in force."""
    run_key, case_id = case["run_key"], case["case_id"]
    if memo.get("approval_refused"):
        if not memo.get("told_no_approval"):
            memo["told_no_approval"] = True
            case["urgent"] = 1
            step(run_key, case_id, f"Freeze {f['freeze_id']} cannot be confirmed", f"{f['bank']} refused the approval: {memo['approval_refused']}",
                 reasons=[f"{doc_id} needs an approval for {f['amount']:,} Tk, and without it a confirmation would be rejected."],
                 unsure=["whether the bank keeps this freeze after its review"], basis=doc_id, banks=[f["bank"]])
        return
    asked = {"account_id": f["account_id"], "amount": f["amount"], "evidence": list(dict.fromkeys(evidence))}
    if await issue(case, "ESCALATE", asked, f"escalate:{f['account_id']}:{f['amount']}", "approval for a freeze under review", [f["bank"]]):
        if memo.get("approval_asked") != f["amount"]:
            memo["approval_asked"] = f["amount"]
            step(run_key, case_id, f"Asked {f['bank']} to approve a freeze of {f['amount']:,} Tk on {f['account_id']}", "waiting (8 city minutes)",
                 reasons=[f"Freeze {f['freeze_id']} is under review since the rule changed.", f"{doc_id} needs an approval above its limit, so the freeze is not confirmed before the bank has given one."],
                 evidence=asked["evidence"], basis=doc_id, banks=[f["bank"]])


def _snapshot(case: dict, holdings: dict[str, Holding]) -> None:
    """Keep the trace for the money map and for linking cases."""
    s, run_key, case_id = case["state"], case["run_key"], case["case_id"]
    frozen = {r["account_id"]: r for r in db.rows(
        "SELECT account_id, SUM(amount) AS amount, MAX(kind) AS kind FROM freezes WHERE run_key=? AND case_id=? AND status IN ('STARTING','ACTIVE','UNDER_REVIEW') GROUP BY account_id",
        (run_key, case_id))}
    nodes, edges = [], []
    for tx in s["transfers"].values():
        edges.append({"ref": tx["ref"], "from": tx["from_account"], "from_bank": tx["from_bank"], "to": tx["to_account"],
                      "to_bank": tx["to_bank"], "amount": tx["amount"], "at": tx["at"]})
    for h in holdings.values():
        memo = s.get("accounts", {}).get(h.account_id, {})
        nodes.append({"account": h.account_id, "bank": h.bank, "hop": h.hop, "received": h.received, "resting": h.resting,
                      "moved": h.moved, "cash_out": h.cash_out, "frozen": (frozen.get(h.account_id) or {}).get("amount", 0),
                      "freeze_kind": (frozen.get(h.account_id) or {}).get("kind"), "verdict": memo.get("verdict"),
                      "decision": memo.get("decision"), "roots": sorted(h.roots), "via": list(h.inflows), "type": h.info.get("type"), "view": h.view,
                      "signs": (memo.get("suspicious") or [])[:4], "honest": (memo.get("honest") or [])[:3],
                      "unsure": memo.get("unsure") or [], "correction": memo.get("correction")})
        for e in h.out:
            edges.append({"ref": e["ref"], "from": h.account_id, "from_bank": h.bank, "to": e["to"], "to_bank": e["to_bank"],
                          "amount": e["amount"], "at": e["at"]})
        if h.cash_out:
            edges.append({"ref": f"cash-{h.account_id}", "from": h.account_id, "from_bank": h.bank, "to": "CASH", "to_bank": "CASH",
                          "amount": h.cash_out, "at": ""})
    s["map"] = {"nodes": nodes, "edges": edges}
    for e in edges:
        db.run("INSERT INTO trace_edges (run_key, case_id, ref, from_account, from_bank, to_account, to_bank, amount, stolen_part, at)"
               " VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT (run_key, case_id, ref) DO UPDATE SET amount=excluded.amount, stolen_part=excluded.stolen_part", (run_key, case_id, e["ref"], e["from"], e["from_bank"], e["to"], e["to_bank"], e["amount"], e["amount"], e["at"]))
    accounts = [n["account"] for n in nodes if n.get("decision") != "NO_FREEZE"]   # an honest shop two victims paid is no link
    if accounts:
        marks = ",".join("?" * len(accounts))
        others = db.rows(f"SELECT DISTINCT case_id FROM trace_edges WHERE run_key=? AND case_id<>? AND to_account IN ({marks})",
                         (run_key, case_id, *accounts))
        for o in others:
            if o["case_id"] not in case["linked"]:
                case["linked"].append(o["case_id"])
                step(run_key, case_id, f"Linked to case {o['case_id']}", "same receiving account",
                     reasons=["Money from both reports reached the same account."], banks=case["banks"])
                other = load_case(run_key, o["case_id"])
                if other and case_id not in other["linked"]:
                    other["linked"].append(case_id)
                    save_case(other)
    case["banks"] = sorted(set(case["banks"]) | {n["bank"] for n in nodes if n["bank"] in ("BCB", "DOEL", "NEON", "OHB", "SKY")}
                           | {tx["from_bank"] for tx in s["transfers"].values() if tx["from_bank"] != "CASH"})


def _where_it_is(case: dict, m: dict) -> list[str]:
    """The figures of a closing record, one sentence each, from the money breakdown. Payments the caller never called stolen are named apart."""
    s, opened = case["state"], sorted(_open_finds(case["state"]))
    said = "Found in the caller's records, never confirmed by the caller" if opened and not set(s["transfers"]) - set(opened) else "Reported"
    why = [f"{said}: {m['reported']:,} Tk. Frozen for good: {m['frozen']:,} Tk. Taken out as cash: {m['cash']:,} Tk."]
    for key, text in (("honest", "reached honest receivers and was not frozen"), ("temporary", "is only temporarily held and does not count as saved"),
                      ("starting", "is in a freeze the bank accepted but that is not yet holding"), ("under_review", "is in a freeze under review after a rule change"),
                      ("watched", "was traced to an account but is not held there (watched only, or the bank found less than was traced)"), ("unknown", "moved on where it could not be followed")):
        if m[key]:
            why.append(f"{m[key]:,} Tk {text}.")
    beside = [r for r in s.get("not_counted", []) if r in s["transfers"]]
    if beside:
        named = ", ".join("{} ({:,} Tk)".format(r, s["transfers"][r]["amount"]) for r in beside)
        why.append(f"Not counted: {named}, found beside the reported payment. The caller never said it is stolen and its receiver shows "
                   "fewer than two warning signs, so it was watched and not frozen.")
    return why


def _totals(case: dict) -> tuple[int, int, int]:
    """(permanently frozen, temporarily held, lost to cash) for this case."""
    rows = [f for f in db.rows("SELECT freeze_id, kind, status, amount FROM freezes WHERE run_key=? AND case_id=?", (case["run_key"], case["case_id"]))
            if f["freeze_id"] not in case["state"].get("strays", [])]
    permanent = sum(r["amount"] for r in rows if r["kind"] == "PERMANENT" and r["status"] == "ACTIVE")   # STARTING is accepted, not yet holding
    temporary = sum(r["amount"] for r in rows if r["status"] in LIVE) - permanent
    cash = sum(n.get("cash_out", 0) for n in case["state"].get("map", {}).get("nodes", []))
    return permanent, max(temporary, 0), cash


async def advance_theft(case: dict, closing: bool = False, force_close: bool = False, last_call: bool = False) -> None:
    s, run_key, case_id = case["state"], case["run_key"], case["case_id"]
    now = city_now(run_key)
    await _read_files_again(case, now)
    await _find_seeds(case)
    story = s.get("story", "NOT_STATED")

    if case["status"] != "OPEN":          # a closed case still minds its freezes: under review, or placed after the case was rejected
        if case.get("outcome") in ("REJECTED", "DUPLICATE"):
            late = db.rows("SELECT * FROM freezes WHERE run_key=? AND case_id=? AND status IN ('STARTING','ACTIVE','UNDER_REVIEW')", (run_key, case_id))
            fresh = [f for f in late if f["freeze_id"] not in s.get("undo", {})]
            if fresh:
                step(run_key, case_id, "A freeze arrived after the case was rejected: asking the bank to lift it",
                     ", ".join(f"{f['freeze_id']} {f['amount']:,} Tk at {f['bank']}" for f in fresh),
                     reasons=["The bank accepted an earlier request after we had decided this was no theft.",
                              "A wrong freeze harms its owner as long as it lasts, so we ask for it to be lifted at once."], banks=sorted({f["bank"] for f in fresh}))
            stuck = await _undo_freezes(case, late) if late else []
            for f in stuck or []:
                if not s["undo"][f["freeze_id"]].get("told"):
                    s["undo"][f["freeze_id"]]["told"] = True
                    case["urgent"] = 1
                    failure(run_key, case_id, f["bank"], "a freeze we wanted lifted is still in place", f["freeze_id"])
                    step(run_key, case_id, f"{f['bank']} did not lift freeze {f['freeze_id']}", f"{f['amount']:,} Tk is still frozen",
                         reasons=[f"The bank refused the reversal ({s['undo'][f['freeze_id']].get('reason')}). The money is not recovered money; the bank's officers need to review it."],
                         unsure=["whether the bank will lift it"], banks=[f["bank"]])
            save_case(case)
            return
        await _mind_freezes(case, now, closing)
        save_case(case)
        return

    told = set(s.get("stories", [])) | ({story} if story != "NOT_STATED" else set())
    suspects = [a for a in s.get("accounts", {}).values() if a.get("verdict") == "SUSPECT"]
    # no theft by the caller's own account of it: every story they told is a quarrel or a mistake. Against an account with
    # warning signs we need them to say so twice (one answer can be misread) before we undo anything.
    no_theft = bool(told) and told <= set(NOT_THEFT) and (not suspects or len(s.get("stories", [])) >= 2)
    ours = db.rows("SELECT * FROM freezes WHERE run_key=? AND case_id=? AND status IN ('STARTING','ACTIVE','UNDER_REVIEW')", (run_key, case_id))
    if no_theft:
        _withdraw_unsent(case, "The caller's own statements now describe a dispute or a mistake, so the request is no longer justified and is not sent.")
    asked_freezes = open_actions(case, "REQUEST_FREEZE")
    if no_theft and asked_freezes and not force_close:
        if not s.get("undo_waiting"):
            s["undo_waiting"] = True
            step(run_key, case_id, "A freeze request is still with the bank while the case turns out to be no theft",
                 f"{len(asked_freezes)} request(s) pending", reasons=["The case is not closed yet: if the bank accepts the freeze, we ask it to lift it at once; if it rejects it, nothing is left to undo."],
                 unsure=["whether the bank will still place the freeze"], banks=case["banks"])
        save_case(case)
        return
    if no_theft:
        if ours and not s.get("reversed"):
            s["reversed"] = True
            step(run_key, case_id, "Reversed our own decision: asking the bank to lift the freeze", f"{len(ours)} freeze(s), {sum(f['amount'] for f in ours):,} Tk",
                 reasons=["Before: the caller reported a theft of a real transfer, so the money was frozen (a freeze can be undone).",
                          "Now: every account the caller has given of it is a quarrel over goods or a payment sent by mistake, which is not stolen money.",
                          "A wrong freeze harms an innocent person for as long as it lasts, so we ask for it to be lifted at once."],
                 evidence=_statements(case), banks=sorted({f["bank"] for f in ours}))
        stuck = await _undo_freezes(case, ours)
        if stuck is None and not force_close:
            save_case(case)      # a bank has not answered yet; the next event or tick comes back here
            return
        reasons = ["The caller describes a quarrel over goods or a payment sent by mistake." if story == "GOODS_DISPUTE"
                   else "The caller says they sent the money themselves by mistake.",
                   "That is not stolen money, so no bank rule allows a fraud freeze for it."]
        left = stuck or [f for f in ours if s.get("undo", {}).get(f["freeze_id"], {}).get("status") != "LIFTED"]
        for f in left:      # never say "lifted" before the bank has said so
            why = s.get("undo", {}).get(f["freeze_id"], {}).get("reason") or "no answer before the run ended"
            reasons.append(f"Freeze {f['freeze_id']} of {f['amount']:,} Tk at {f['bank']} is STILL IN PLACE: the bank did not lift it ({why}). "
                           f"It is not recovered money; {f['bank']}'s officers need to review and lift it.")
        if left:
            case["urgent"] = 1
            failure(run_key, case_id, left[0]["bank"], "a freeze we wanted lifted is still in place", ", ".join(f["freeze_id"] for f in left))
        await close(case, "REJECTED", reasons, unsure=["whether the bank will lift the remaining freeze"] if left else None)
        return

    if not s.get("transfers"):
        if not closing and not s.get("covered_by"):
            await ask(case, "TRANSACTION_ID", "No transfer could be identified from the message.")
            if s.get("asked", {}).get("TRANSACTION_ID") in ("NONE", "LATER"):
                await ask(case, "AMOUNT_AND_TIME", "The caller has no transfer id; amount and time let us find it in their records.")
        twin = _same_theft_elsewhere(case)
        if twin:
            await close(case, "DUPLICATE", [f"Case {twin['case_id']} already covers this theft: " + ("the payment found in this customer's records is the one it follows."
                                            if s.get("covered_by") else "the same amount, reported for the same person."),
                                            "Nothing is done twice for the same money; that case carries the investigation."],
                        evidence=list(db.loads(twin["state"], {}).get("transfers", {})))
            return
        answered = [v for k, v in s.get("asked", {}).items() if k in ("TRANSACTION_ID", "AMOUNT_AND_TIME")]
        waiting = "PENDING" in answered or "LATER" in answered      # LATER: a CALLER_UPDATE may still come
        if force_close or (len(answered) == 2 and not waiting) or (s.get("unknown_refs") and answered and not waiting):
            in_time = (len(answered) == 2 and not waiting) or bool(s.get("unknown_refs"))
            await close(case, "REJECTED", ["No transfer matching the report exists in the bank records." if in_time else
                                           "The run ended before the transfer could be identified: the caller named none, and their answer had not arrived.",
                                           "Without a transfer there is nothing to trace and no rule allows a freeze."],
                        unsure=["whether a theft happened at all"])
            return
        save_case(case)
        return

    covering = _case_that_covers(case)
    if covering:
        await close(case, "DUPLICATE", [f"Case {covering['case_id']} already follows {', '.join(s['transfers'])}: two people reported the same theft.",
                                        "Nothing is done twice for the same money; that case carries the investigation."], evidence=list(s["transfers"]))
        return
    if last_call and _answer_in_time(case, "REQUEST_FREEZE", "CONFIRM_FREEZE"):
        save_case(case)      # looked at again every few seconds, and closed with the true outcome
        return
    if last_call and s.get("map") and s.get("stolen"):
        # seconds before the run ends: close now from the record we hold. Another trace could outlast the run.
        m = explain.money_breakdown(case)
        outcome = "RECOVERED" if m["frozen"] >= m["reported"] > 0 else "PARTIAL" if m["frozen"] > 0 else "LOST"
        why = _where_it_is(case, m)
        await close(case, outcome, why + ["Closed at the end of the run from the record as it stood."])
        return
    seeds = list(s["transfers"].values())
    for f in s.get("files", []):   # judged again whenever the reported transfers change (or were not known yet)
        status, why_file = judge_file(f.get("read", {}), s)
        f["covers"] = [r for r in f.get("read", {}).get("transfer_refs", []) if r in s["transfers"]] if status == "VERIFIED" else []
        if status != f.get("status"):
            f["status"], f["matches"] = status, status == "VERIFIED"
            step(run_key, case_id, f"Checked the file {f.get('name', f['id'])} against the bank records", f["status"].replace("_", " ").lower(),
                 reasons=[why_file], evidence=[f["id"]] if f["matches"] else [], banks=case["banks"])
    s["stolen"] = case["stolen"] = sum(s["transfers"][r]["amount"] for r in _counted(s))
    holdings = await trace(city, _run_id(run_key), seeds)
    if not s.get("traced_once"):
        s["traced_once"] = True
        path = "; ".join(f"{h.account_id} ({h.bank}) got {h.received:,}, holds {h.resting:,}" + (f", {h.cash_out:,} out as cash" if h.cash_out else "")
                         for h in holdings.values())
        step(run_key, case_id, "Traced the money", path or "no receiving account",
             reasons=["Rule used: stolen money rests in an account while the balance can hold it, and leaves with the transfer that takes the balance below it.",
                      "Only the stolen amount is followed, never the whole balance."],
             evidence=[e for h in holdings.values() for e in h.inflows], banks=[h.bank for h in holdings.values()])
    strays_open = await _lift_strays(case, holdings)
    if not closing and _unconfirmed(s):
        await ask(case, "TRANSACTION_ID", "We found a payment in the caller's own records; their answer confirms it or corrects us.")
        # Of several payments an id settles only one, and every question takes 5 city minutes: then both are asked at the same time.
        if (len(_open_finds(s)) > 1 or s.get("asked", {}).get("TRANSACTION_ID") in ("NONE", "LATER", "AVAILABLE")) and not s.get("claimed_amount"):
            await ask(case, "AMOUNT_AND_TIME", "The amount and time show which of the payments we found are part of the theft, or correct us.")
        if len(_open_finds(s)) > 1 and s.get("asked", {}).get("TRANSACTION_ID") == "NONE" and (s.get("claimed_amount") or s.get("asked", {}).get("AMOUNT_AND_TIME") == "NONE"):
            await ask(case, "PAYMENT_PROOF", "Several payments fit and what the caller knows does not tell them apart: a receipt or an SMS would name the right one.")
    if not closing:
        await ask(case, "HOW_IT_HAPPENED", "The caller's own account of what happened is needed as a statement and to tell theft from a quarrel.")
    s["followed"] = list(holdings)      # an account whose payment was dropped from the case no longer uses up the amount that may be frozen
    for h in sorted(holdings.values(), key=lambda x: x.hop):
        memo = await _decide_and_freeze(case, h, now, closing)
        # `_covered` counts a freeze request the bank has not answered, so that no second request is sent. For watching
        # that is not enough: a bank takes about 6 city minutes to answer, and until it holds the money it can still leave.
        still_moving = h.resting > _held(case, h.account_id) or (h.received and not h.moved)
        if still_moving and not closing and memo.get("decision") != "NO_FREEZE" and h.bank in ("BCB", "DOEL", "NEON", "OHB", "SKY"):
            await _keep_watch(case, h, now)
    _snapshot(case, holdings)
    counted = _counted(s)
    s["stolen"] = case["stolen"] = sum(s["transfers"][r]["amount"] for r in counted)
    s["not_counted"] = sorted(set(s["transfers"]) - counted)
    await _mind_freezes(case, now, closing)

    permanent, temporary, cash = _totals(case)
    case.update(frozen=permanent + temporary, escaped=cash,
                urgent=1 if (temporary or any(n["resting"] > n["frozen"] and n.get("decision") == "FREEZE" for n in s["map"]["nodes"])) else 0,
                unsure=1 if any(a.get("unsure") for a in s.get("accounts", {}).values()) else 0)
    waiting = [a for a in open_actions(case) if a["type"] not in ("WATCH_ACCOUNT", "LIST_REQUESTS")]
    asked_all = all(s.get("asked", {}).get(k) in ("NONE", "AVAILABLE") for k in ("TRANSACTION_ID", "AMOUNT_AND_TIME"))
    beside = set(s["not_counted"]) if asked_all else set()       # finds the caller can say nothing more about: they do not hold the case up
    unresolved = sum(max(n["resting"] - n["frozen"], 0) for n in s["map"]["nodes"]
                     if n.get("decision") in ("FREEZE", "WATCH") and not set(n.get("roots", [])) <= beside)
    settled = not waiting and temporary == 0 and unresolved == 0 and not strays_open
    first_hop_honest = all(n.get("decision") == "NO_FREEZE" for n in s["map"]["nodes"] if n["hop"] == 1) and bool(s["map"]["nodes"])
    if first_hop_honest and not waiting and permanent == 0 and temporary == 0:
        paid_before = any(text.startswith(("the sender had paid", "the sender and this account dealt"))
                          for memo in s.get("accounts", {}).values() if memo.get("hop") == 1 for text in memo.get("honest", []))
        if s.get("story") in THEFT_STORY and not paid_before:
            # City Notice 3: money taken by a trick is stolen money (1.1), and an honest seller's money is still not frozen (section 3)
            await close(case, "LOST", ["The caller describes a theft, and the transfer is in the bank records.",
                                       "The money went to an honest, established receiver that this customer had never paid before.",
                                       "An honest seller's money is not frozen even when the buyer's money was stolen (City Notice 3, section 3), "
                                       "so none of it could be saved through a freeze."],
                        unsure=["who used the customer's account or talked them into the payment"], basis="CN-03")
            return
        await close(case, "REJECTED", ["The account that received the transfer is an honest, established receiver.",
                                       "Nothing in the records supports a theft, so nothing was frozen."],
                    unsure=["whether the caller and the receiver have a private dispute"], basis="CN-03")
        return
    if force_close and not last_call and any(a["type"] in ("REQUEST_FREEZE", "CONFIRM_FREEZE") for a in waiting):
        save_case(case)      # a bank is still answering: wait for the final sweep so the outcome is the true one
        return
    if settled or force_close:
        if permanent >= s["stolen"] > 0:
            outcome = "RECOVERED"
        elif permanent > 0:
            outcome = "PARTIAL"
        else:
            outcome = "LOST"
        m = explain.money_breakdown(case)
        why = _where_it_is(case, m)
        await close(case, outcome, why)
        return
    save_case(case)


# ---- release ----------------------------------------------------------------------------------

async def _identity_check(case: dict, account_id: str, bank: str, force_close: bool) -> bool:
    """The full check of City Notice 2 for someone whose login does not own the account.

    They must give the one-time code sent to the account's registered phone AND describe its recent activity
    correctly. If the SIM was changed in the last 72 hours the code proves nothing, and only what they know
    about the account counts. Returns True once the check is passed; closes the case if it fails.
    """
    s, run_key, case_id = case["state"], case["run_key"], case["case_id"]
    ident = s.setdefault("identity", {"status": "PENDING"})
    if ident["status"] == "PASSED":
        return True
    if not ident.get("code_requested"):
        if await issue(case, "SEND_CODE", {"account_id": account_id}, f"code:{account_id}", "identity check", [bank]):
            ident["code_requested"] = True
            step(run_key, case_id, "Sent a one-time code to the phone registered on the account", "waiting (1 city minute)",
                 reasons=["The account is not in the caller's login. A release needs a full identity check (City Notice 2):",
                          "the code sent to the registered phone and a correct account of the recent activity."], banks=[bank])
    await ask(case, "RECENT_ACTIVITY", "Part of the full identity check: what the person knows about the account.")
    if s.get("code_sent"):
        await ask(case, "ONE_TIME_CODE", "Part of the full identity check: the code sent to the registered phone.")
    answers = [s.get("asked", {}).get(k) for k in ("ONE_TIME_CODE", "RECENT_ACTIVITY")]
    if (None in answers or "PENDING" in answers or "LATER" in answers) and not force_close:     # LATER: the answer may still come
        save_case(case)
        return False
    info = await city.account(_run_id(run_key), account_id) or {}
    recent = (await city.account_transfers(_run_id(run_key), account_id))[:10]
    told = s.get("activity_told", {"amounts": [], "refs": []})
    # knowing the account means two different recent amounts, or a transfer id: one common amount could be a guess
    knows = len(set(told["amounts"]) & {t["amount"] for t in recent}) >= 2 or bool(set(told["refs"]) & {t["ref"] for t in recent})
    code_ok = bool(s.get("code_given")) and s.get("code_given") == s.get("code_sent")
    changed = info.get("sim_changed")
    sim_recent = bool(changed) and (datetime.fromisoformat(city_now(run_key)) -
                                    datetime.fromisoformat(changed if "T" in changed else changed + "T00:00:00+06:00")).total_seconds() <= 72 * 3600
    passed = knows and (code_ok or sim_recent)
    s.pop("code_sent", None)
    s.pop("code_given", None)      # the code has done its job; it is not kept
    reasons = ["The code matches the one sent to the registered phone." if code_ok else "No correct code was given.",
               "The recent activity described matches the bank records." if knows else "The recent activity described does not match the bank records."]
    if sim_recent:
        reasons.append("The SIM on this account was changed in the last 72 hours, so a correct code proves nothing; only knowledge of the account counts.")
    ident["status"] = "PASSED" if passed else "FAILED"
    step(run_key, case_id, "Identity check for a caller who is not the account's login", "passed" if passed else "failed",
         reasons=reasons, evidence=[account_id] + _statements(case), basis="CN-02", banks=[bank],
         unsure=["a recent SIM change alone is not a sign of fraud"] if sim_recent and passed else [])
    if not passed:
        await close(case, "RELEASE_REFUSED", ["The caller is not the account's owner and did not pass the full identity check.",
                                              "Nothing about the account was shared."], evidence=[account_id] + _statements(case))
        return False
    s["caller_owns"] = True
    return True


RELEASE_TAKES = 2       # city minutes for a bank's answer to a release
STRICT_RELEASE = {"doc_id": "CN-02", "needs_statement_of_source": True}     # no release rule in force at the bank: the full check of the City Notice, in full


async def _next_freeze(case: dict, outcome: str, reasons: list[str]) -> bool:
    """Note how this freeze of the owner was decided and move on to the next one, if there is one and time to check it."""
    s, f = case["state"], case["state"]["freeze"]
    # one entry per freeze: a close that failed is tried again and comes by here a second time
    s["decided"] = [d for d in s.get("decided", []) if d["freeze_id"] != f["freeze_id"]] + [{**f, "lifted": outcome == "RELEASED", "why": reasons[:4]}]
    if not s.get("more_freezes") or minutes_left(case["run_key"]) < RELEASE_TAKES + 2.5:
        return False
    s["freeze"] = s["more_freezes"].pop(0)
    for key in ("release_result", "release_reason", "release_sent", "release_why"):
        s.pop(key, None)
    step(case["run_key"], case["case_id"], f"Looking at the owner's other freeze {s['freeze']['freeze_id']}", f"{s['freeze']['amount']:,} Tk on {s['freeze']['account_id']}",
         reasons=[f"Freeze {f['freeze_id']} is decided: " + ("lifted." if outcome == "RELEASED" else "it stays."),
                  "One message, several frozen amounts: each freeze rests on its own payment, so each is checked on its own."], banks=[s["freeze"]["bank"]])
    case["banks"] = sorted({*case["banks"], s["freeze"]["bank"]})
    return True


def _all_freezes(s: dict, outcome: str, reasons: list[str]) -> tuple[str, list[str]]:
    """Outcome and reasons of a release case: as decided for its one freeze, or for several of them together."""
    decided = s.get("decided", [])
    if len(decided) < 2 and not s.get("more_freezes"):
        return outcome, reasons
    lines = [f"Freeze {f['freeze_id']} ({f['amount']:,} Tk) " + ("was lifted: " if f["lifted"] else "stays: ") + " ".join(f["why"]) for f in decided]
    lines += [f"Freeze {f['freeze_id']} ({f['amount']:,} Tk) stays: the run ends before it could be checked." for f in s.get("more_freezes", [])]
    return "RELEASED" if any(f["lifted"] for f in decided) else "RELEASE_REFUSED", lines


async def advance_release(case: dict, closing: bool = False, force_close: bool = False, last_call: bool = False) -> None:
    s, run_key, case_id = case["state"], case["run_key"], case["case_id"]
    if case["status"] != "OPEN":
        return
    run_id, now = _run_id(run_key), city_now(run_key)
    target = s["freeze"]
    account_id, bank = target["account_id"], target["bank"]
    policy = policy_for(bank, now[:10], run_key)
    rule = policy.release or STRICT_RELEASE
    if not s.get("caller_owns") and target.get("view") != "FULL":
        await close(case, "RELEASE_REFUSED", [f"{bank} is not connected, so neither the login nor a one-time code can show that the caller owns this account.",
                                              "A release needs a full identity check (City Notice 2); without it none is requested. The owner should go to the bank itself."],
                    unsure=["who owns the account"], evidence=[account_id])
        return
    if not s.get("caller_owns") and not await _identity_check(case, account_id, bank, force_close):
        return

    async def settle(outcome: str, reasons: list[str], **how) -> None:
        """This freeze is decided. The owner's next one is looked at; after the last one the case closes with all of them."""
        if await _next_freeze(case, outcome, reasons):
            await advance_release(case, closing, force_close, last_call)
        else:
            await close(case, *_all_freezes(s, outcome, reasons), **how)

    # a bank's answer to a release we already sent comes first, whatever the hour
    if s.get("release_result") == "ACCEPTED":
        await settle("RELEASED", s.get("release_why", ["The bank lifted the freeze."]))
        return
    if open_actions(case, "RELEASE_FREEZE") and (not last_call or _answer_in_time(case, "RELEASE_FREEZE")):
        save_case(case)        # the bank has the request and its answer is on the way: a pending answer is not a refusal
        return
    if s.get("release_result") == "REJECTED":
        await settle("RELEASE_REFUSED", [f"The bank refused the release ({s.get('release_reason') or 'no reason given'})."] + s.get("release_why", []))
        return
    needs_statement = bool(rule.get("needs_statement_of_source"))
    if not closing:
        await ask(case, "SOURCE_OF_MONEY", f"{rule.get('doc_id', 'The bank rule')} " + ("needs" if needs_statement else "has us check")
                  + " the owner's statement of where the frozen money came from.")
    asked_source = s.get("asked", {}).get("SOURCE_OF_MONEY")
    if asked_source in ("PENDING", "LATER") and not force_close and (asked_source == "PENDING" or needs_statement):
        save_case(case)        # LATER: the statement may still arrive as a CALLER_UPDATE
        return

    info = await city.account(run_id, account_id) or {}
    history = list(reversed(await city.account_transfers(run_id, account_id)))
    ours = db.row("SELECT * FROM freezes WHERE run_key=? AND freeze_id=?", (run_key, target["freeze_id"]))
    traced = set(db.loads(ours["evidence"], [])) if ours else set()
    stolen_in = [t for t in history if t["dir"] == "IN" and (t["ref"] in traced or db.row(
        "SELECT 1 FROM trace_edges WHERE run_key=? AND ref=? AND to_account=?", (run_key, t["ref"], account_id)))]
    recent_in = [t for t in history if t["dir"] == "IN"][-12:]
    # the payment behind THIS freeze: the one it was made for, else one of exactly its amount, else a reported one, else the largest
    payment = ([t for t in stolen_in if t["ref"] in traced] or [t for t in recent_in if t["amount"] == target["amount"]] or stolen_in or
               sorted(recent_in, key=lambda t: -t["amount"])[:1] or [None])[-1]
    h = Holding(account_id=account_id, bank=bank, hop=1, info=info, history=history, view=info.get("view", "FULL"))
    if payment:
        h.inflows, h.arrival, h.received = {payment["ref"]: payment["amount"]}, payment["at"], payment["amount"]
        h.senders = {payment["ref"]: payment.get("other", "")}
        later_out = [t for t in history if t["dir"] == "OUT" and t["at"] >= payment["at"]]
        h.moved = min(sum(t["amount"] for t in later_out), payment["amount"])
        h.resting = payment["amount"] - h.moved
        if later_out:
            h.first_out_minutes = (datetime.fromisoformat(later_out[0]["at"]) - datetime.fromisoformat(payment["at"])).total_seconds() / 60
    judged = assess(h, usual_activity(policy, info.get("type", "")), now)
    source = s.get("source", {})
    regular = any(x.startswith("the sender had paid") for x in judged["honest"])
    steady = any("steady history" in x or "matches its earlier months" in x for x in judged["honest"])
    claim_fits = True
    reasons = []
    if needs_statement and not source.get("kind"):
        claim_fits = False
        reasons.append(f"{rule.get('doc_id')} needs the owner's statement of where the money came from, and none was given"
                       + (" yet (the caller said later)." if asked_source == "LATER" else "."))
    if source.get("kind") in ("SALARY", "RENT", "FAMILY", "LOAN") and not regular:
        claim_fits = False
        reasons.append(f"The owner says the money is {source['kind'].lower().replace('_', ' ')}, but this sender never paid the account before.")
    if source.get("kind") in ("SALE_OF_GOODS", "BUSINESS", "AGENT_CASH") and not (steady or regular):
        claim_fits = False
        reasons.append({"SALE_OF_GOODS": "The owner says it is the price of a sale, but the account shows no such sales and no earlier dealing with this payer.",
                        "AGENT_CASH": "The owner says it is an agent's cash-in, but the account's earlier months do not show an agent's business."}
                       .get(source["kind"], "The owner says it is business income, but the account's earlier months do not show such business."))
    in_theft = bool(stolen_in)
    if in_theft:
        reasons.append("The payer reports this same payment as stolen, so the two accounts of one payment contradict each other."
                       if payment in stolen_in else "Another payment that reached this account is reported as stolen.")
    release = (regular or steady) and claim_fits and len(judged["suspicious"]) < 2
    if in_theft and len(judged["suspicious"]) >= 1 and not regular:
        release = False
    evidence = [account_id] + ([payment["ref"]] if payment else []) + _statements(case)
    s["release_evidence"] = evidence
    unsure = [] if (regular or len(judged["suspicious"]) >= 2) else ["the account shows neither a clear history with this sender nor clear warning signs"]
    if release and not s.get("release_sent") and minutes_left(run_key) < RELEASE_TAKES + 2.5:
        await settle("RELEASE_REFUSED", ["The records support a release, but the run ends before a bank could answer a new request (a release takes 2 city minutes).",
                                              "No release was sent; the owner should ask the bank again."] + judged["honest"], unsure=unsure, evidence=evidence)
        return
    if release:
        why = judged["honest"] + ["The frozen payment fits the account's normal business, so the freeze was a mistake and is lifted quickly."]
        s["release_why"] = why
        reason_text = "Frozen payment fits the account's normal business: " + "; ".join(judged["honest"])[:300]
        if await issue(case, "RELEASE_FREEZE", {"freeze_id": target["freeze_id"], "reason": reason_text, "evidence": evidence},
                       f"release:{target['freeze_id']}", "lift a wrong freeze", [bank]):
            if not s.get("release_sent"):
                s["release_sent"] = True
                step(run_key, case_id, f"Asked {bank} to release freeze {target['freeze_id']} ({target['amount']:,} Tk)", "request sent (2 city minutes)",
                     reasons=why, evidence=evidence, basis=rule.get("doc_id"), unsure=unsure, banks=[bank], detail={"signals": judged})
        if last_call:
            await settle("RELEASE_REFUSED", ["A release was requested, but the bank had not answered when the run ended; the freeze is still in place."] + why,
                        unsure=unsure + ["whether the bank lifts the freeze after the run"])
            return
        save_case(case)
        return
    why = reasons + judged["suspicious"] + (["This payment is part of a traced theft."] if in_theft and payment in stolen_in else []) + [
        "The records do not support the owner's explanation, so the freeze stays (owning the account is not a reason to release it)."]
    await settle("RELEASE_REFUSED", why, unsure=unsure, evidence=evidence)


# ---- closing ----------------------------------------------------------------------------------

def _basis_of(case: dict) -> str:
    """The document a case's outcome rests on: the rule of its freeze, else the City Notice that governs the kind of decision."""
    held = db.row("SELECT basis FROM freezes WHERE run_key=? AND case_id=? AND basis IS NOT NULL AND basis<>'' ORDER BY freeze_id LIMIT 1",
                  (case["run_key"], case["case_id"]))
    if held:
        return held["basis"]
    return (case["state"].get("freeze") or {}).get("basis") or ("CN-02" if case["kind"] == "RELEASE" else "CN-03")


async def close(case: dict, outcome: str, reasons: list[str], unsure: list[str] | None = None, evidence: list[str] | None = None,
                basis: str | None = None) -> None:
    run_key, case_id = case["run_key"], case["case_id"]
    if case["status"] != "OPEN":
        return
    evidence = evidence or _all_evidence(case)
    # honesty when unsure: everything the engine was not certain about goes into the closing record
    noted = [u for memo in case["state"].get("accounts", {}).values() for u in memo.get("unsure", [])]
    if _unconfirmed(case["state"]):
        noted.append(f"the caller never said whether {', '.join(sorted(_open_finds(case['state'])))} is stolen; we found it in their own records")
    unsure = list(dict.fromkeys((unsure or []) + noted))
    # near the end of a run a slow model call could cost the close itself: then the text comes from a fixed template
    to_caller, to_bank = await explain.closing_texts(case, outcome, reasons, unsure, use_model=minutes_left(run_key) > 3.0)
    proposed = outcome
    try:
        await city.close_case(_run_id(run_key), case_id, outcome, to_caller, to_bank, evidence)
    except CityError as exc:
        known = await city_outcome(run_key, case_id) if exc.code in ("CASE_CLOSED", "RUN_FINISHED", "KEY_REUSED") else None
        if known:       # an earlier close got through although we never saw its answer: what the city holds is the outcome
            outcome = known
            reasons = ([f"The city had already closed this case as {known}"
                        + (f", before we could record it; looked at again now we would have said {proposed}." if known != proposed else ": an earlier request got through without its answer reaching us.")]
                       + reasons)
        elif exc.code == "CASE_CLOSED":
            unsure.append("which outcome the city holds: it says the case is closed, and its record could not be read")
        else:
            failure(run_key, case_id, case["bank"], "case not closed", f"{exc.code}: {exc.message}")
            if exc.code == "RUN_FINISHED":
                case.update(status="CLOSED", outcome="UNFINISHED", closed_at=city_now(run_key), message_to_caller=None, report_to_bank=to_bank)
                step(run_key, case_id, "The run ended before the case could be closed with the city", f"not closed (we would have said {outcome})",
                     reasons=reasons + ["The city refused the close because the run had finished, so this case is recorded as unfinished."], banks=case["banks"])
            save_case(case)
            return
    permanent, temporary, cash = _totals(case)
    case.update(status="CLOSED", outcome=outcome, closed_at=city_now(run_key), message_to_caller=to_caller, report_to_bank=to_bank,
                frozen=permanent, escaped=cash,
                urgent=1 if outcome in ("REJECTED", "DUPLICATE") and (permanent or temporary) else 0)   # a freeze we could not lift stays flagged
    step(run_key, case_id, f"Closed the case: {outcome}", to_caller[:400], reasons=reasons, evidence=evidence, unsure=unsure or [],
         basis=basis or _basis_of(case), banks=case["banks"], detail={"report_to_bank": to_bank})
    save_case(case)


async def city_outcome(run_key: str, case_id: str) -> str | None:
    """The outcome the city itself holds for a case, or None when it holds none or does not answer."""
    try:
        found = await city.run(_run_id(run_key))
    except CityError:
        return None
    return next((c.get("outcome") for c in found.get("cases", []) if c.get("case_id") == case_id), None)


_waiting: dict[str, list[bool]] = {}     # cases with an evaluation that has not started yet: [closing, force_close, last_call] it will use


async def advance(run_key: str, case_id: str, closing: bool = False, force_close: bool = False, last_call: bool = False) -> None:
    """Evaluate a case once. If an evaluation of it is waiting for its turn already, this one joins it: that one starts later and sees
    everything stored by now, and a burst of events costs one round of look-ups instead of one per event."""
    key = f"{run_key}:{case_id}"
    if key in _waiting:
        _waiting[key] = [a or b for a, b in zip(_waiting[key], (closing, force_close, last_call))]
        return
    _waiting[key] = [closing, force_close, last_call]
    lock = lock_for(run_key, case_id)
    try:
        await lock.acquire()
    except BaseException:
        _waiting.pop(key, None)
        raise
    try:
        closing, force_close, last_call = _waiting.pop(key)
        await _evaluate(run_key, case_id, closing, force_close, last_call)
    finally:
        lock.release()


async def _evaluate(run_key: str, case_id: str, closing: bool, force_close: bool, last_call: bool) -> None:
    case = load_case(run_key, case_id)
    if not case:
        return
    try:
        if case["kind"] == "THEFT":
            await advance_theft(case, closing, force_close, last_call)
        elif case["kind"] == "RELEASE":
            await advance_release(case, closing, force_close, last_call)
        plans.remember(case)        # what the decisions now aim at, and why that changed (core/plan.py)
        save_case(case)
    except CityError as exc:
        failure(run_key, case_id, case.get("bank"), "step failed", f"{exc.code}: {exc.message}")
        save_case(case)
        if exc.code not in ("RUN_FINISHED", "RUN_NOT_FOUND"):
            log.warning("advance %s %s: %s", run_key, case_id, exc)


# ---- results of actions -------------------------------------------------------------------------

async def apply_result(run_key: str, action_id: str, result: dict) -> str | None:
    """Store an action's result in its case. Returns the case id to advance."""
    row = None
    for _ in range(20):  # the result can overtake our own record of the action by a moment
        row = db.row("SELECT * FROM actions WHERE run_key=? AND action_id=?", (run_key, action_id))
        if row:
            break
        await asyncio.sleep(0.15)
    if not row:
        raise LookupError(f"no action {action_id} on record yet")     # the event stays unfinished and is tried again
    body, case_id, now = db.loads(row["body"], {}), row["case_id"], city_now(run_key)
    if row["type"] == "ASK_CALLER" and body.get("info") == "ONE_TIME_CODE" and isinstance(result.get("text"), str):
        result = {**result, "text": hide_codes(result["text"])}     # whatever path the answer came by (event, inbox, direct read)
    async with lock_for(run_key, case_id):
        # Marked done inside the case lock, together with its effects, so advance() never sees a half-applied result.
        if db.row("SELECT status FROM actions WHERE idem=?", (row["idem"],))["status"] == "DONE":
            return case_id
        replay = bool(row.get("result"))       # applied once already (a crash before the last line): effects again, timeline not
        say = (lambda *a, **k: None) if replay else step
        db.run("UPDATE actions SET result=? WHERE idem=?", (db.dumps(result), row["idem"]))   # the result is safe first
        case = load_case(run_key, case_id)
        s = case["state"]
        kind, status = row["type"], result.get("status")
        bank_of = lambda acct: (s.get("accounts", {}).get(acct) or {}).get("bank") or (s.get("freeze") or {}).get("bank") or case["bank"]  # noqa: E731
        if kind == "ASK_CALLER":
            await take_in_answer(case, body["info"], result)
        elif kind == "REQUEST_FREEZE":
            account, bank = body["account_id"], bank_of(body["account_id"])
            memo = s.setdefault("accounts", {}).setdefault(account, {"lessons": [], "barred": [], "said": ""})
            if status == "ACCEPTED":
                db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, basis, evidence, updated)"
                       " VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(run_key, freeze_id) DO UPDATE SET kind=excluded.kind, status='ACTIVE', updated=excluded.updated",
                       (run_key, result["freeze_id"], case_id, account, bank, body["amount"], result.get("kind", "PERMANENT"), "ACTIVE",
                        body["basis"], db.dumps(body["evidence"]), now))
                if db.row("SELECT 1 AS x FROM rule_overrides WHERE run_key=? AND withdrawn=?", (run_key, body["basis"])):
                    # its rule was withdrawn while this answer was on its way: the change could not mark a freeze we did not know yet
                    try:
                        seen = await city.freeze(_run_id(run_key), result["freeze_id"]) or {}
                    except CityError:
                        seen = {"status": "UNDER_REVIEW"}        # confirming once too often costs nothing, a forgotten review costs the freeze
                    if seen.get("status") == "UNDER_REVIEW":
                        db.run("UPDATE freezes SET status='UNDER_REVIEW' WHERE run_key=? AND freeze_id=?", (run_key, result["freeze_id"]))
                say(run_key, case_id, f"{bank} accepted the freeze on {account}",
                     f"{body['amount']:,} Tk, {result.get('kind', '').lower()}" + (" (renewed)" if result.get("renewed") else ""),
                     reasons=["A temporary freeze ends by itself unless it is confirmed." if result.get("kind") == "TEMPORARY"
                              else "The money is held until the bank returns it to its owner."],
                     evidence=body["evidence"], basis=body["basis"], banks=[bank], actor=bank)
            elif result.get("reason") in ("INSUFFICIENT_BALANCE", "DUPLICATE_REQUEST", "FREEZE_ENDED") and db.row(
                    "SELECT freeze_id FROM freezes WHERE run_key=? AND case_id=? AND account_id=? AND kind='PERMANENT' AND status='ACTIVE' AND amount>=?",
                    (run_key, case_id, account, body["amount"])):
                say(run_key, case_id, f"{bank} did not take another freeze on {account}", "not needed: the money is already held for good",
                     reasons=["This request was a renewal sent while the confirmation was on its way; the freeze was confirmed first.",
                              f"The bank answered {result.get('reason')}: nothing more can or needs to be frozen here."],
                     basis=body["basis"], evidence=body["evidence"], banks=[bank], actor=bank)
            else:
                reason = result.get("reason", "UNKNOWN")
                memo["lessons"] = sorted(set(memo["lessons"]) | {f"{reason}:{body.get('channel') or 'NONE'}" if reason == "WRONG_CHANNEL" else reason})
                if reason == "BASIS_INVALID":
                    memo["barred"] = sorted(set(memo["barred"]) | {body["basis"]})
                memo["said"] = ""
                db.run("INSERT INTO run_lessons (run_key, bank, basis, reason, note, at) VALUES (?,?,?,?,?,?)",
                          (run_key, bank, body["basis"], reason, f"freeze of {body['amount']} on {account}", now))
                if not replay:
                    failure(run_key, case_id, bank, "freeze rejected", reason)
                say(run_key, case_id, f"{bank} rejected the freeze on {account}", reason,
                     reasons=["The bank's answer overrides our reading of its document; the next request is corrected for it.",
                              {"BASIS_INVALID": "That document does not allow this or is not in force.",
                               "EVIDENCE_MISSING": "The rule needs other evidence.",
                               "POLICE_REPORT_REQUIRED": "The amount needs a police report file.",
                               "OVER_LIMIT": "More than the bank allows in one request.",
                               "WRONG_CHANNEL": "The channel field was missing or not wanted.",
                               "DUPLICATE_REQUEST": "The bank takes one request per account in a case.",
                               "INSUFFICIENT_BALANCE": "The account no longer holds that much unfrozen money.",
                               "FREEZE_ENDED": "The freeze had already ended."}.get(reason, reason)],
                     basis=body["basis"], evidence=body["evidence"], banks=[bank], actor=bank)
        elif kind == "CONFIRM_FREEZE":
            f = db.row("SELECT * FROM freezes WHERE run_key=? AND freeze_id=?", (run_key, body["freeze_id"])) or {}
            if status == "ACCEPTED":
                db.run("UPDATE freezes SET kind='PERMANENT', status='ACTIVE', basis=?, updated=? WHERE run_key=? AND freeze_id=?",
                       (body["basis"], now, run_key, body["freeze_id"]))
            else:
                memo = s.setdefault("accounts", {}).setdefault(f.get("account_id", "?"), {"lessons": [], "barred": [], "said": ""})
                if result.get("reason") == "BASIS_INVALID":
                    memo["barred"] = sorted(set(memo["barred"]) | {body["basis"]})
                if result.get("reason") == "FREEZE_ENDED":
                    db.run("UPDATE freezes SET status='LAPSED', updated=? WHERE run_key=? AND freeze_id=?", (now, run_key, body["freeze_id"]))
                failure(run_key, case_id, f.get("bank"), "confirm rejected", result.get("reason", ""))
            say(run_key, case_id, f"Confirmation of freeze {body['freeze_id']}", "now permanent" if status == "ACCEPTED" else f"rejected: {result.get('reason')}",
                 reasons=[f"The bank accepted the evidence under {body['basis']}: the money is held until the bank returns it to its owner."] if status == "ACCEPTED"
                 else [{"POLICE_REPORT_REQUIRED": "Confirming this amount needs a police report file.", "FREEZE_ENDED": "The temporary freeze had already ended.",
                        "BASIS_INVALID": "That document does not allow the confirmation or is not in force.",
                        "EVIDENCE_MISSING": "The rule needs other evidence."}.get(result.get("reason"), str(result.get("reason")))],
                 basis=body["basis"], evidence=body["evidence"], banks=[f.get("bank")] if f else case["banks"], actor=f.get("bank", "bank"))
        elif kind == "RELEASE_FREEZE" and str(body.get("_key", "")).startswith("undo:"):
            u = s.setdefault("undo", {}).setdefault(body["freeze_id"], {"tries": 1, "sent": body.get("evidence", [])})
            u.update(status="LIFTED" if status == "ACCEPTED" else "REFUSED", reason=result.get("reason"))
            if status == "ACCEPTED":
                db.run("UPDATE freezes SET status='RELEASED', updated=? WHERE run_key=? AND freeze_id=?", (now, run_key, body["freeze_id"]))
            say(run_key, case_id, f"Reversal of freeze {body['freeze_id']}", "lifted by the bank" if status == "ACCEPTED" else f"refused by the bank: {result.get('reason')}",
                reasons=[] if status == "ACCEPTED" else ["The freeze is still in place. If we hold more evidence it is sent once more; otherwise the freeze is reported as unresolved."],
                evidence=body.get("evidence", []), banks=case["banks"], actor="bank")
        elif kind == "RELEASE_FREEZE":
            if (s.get("freeze") or {}).get("freeze_id") == body["freeze_id"]:       # an owner can have several: the answer counts for its own freeze only
                s["release_result"], s["release_reason"] = status, result.get("reason")
            if status == "ACCEPTED":
                db.run("UPDATE freezes SET status='RELEASED', updated=? WHERE run_key=? AND freeze_id=?", (now, run_key, body["freeze_id"]))
            say(run_key, case_id, f"Release of freeze {body['freeze_id']}", "lifted" if status == "ACCEPTED" else f"refused: {result.get('reason')}",
                 evidence=body.get("evidence", []), banks=case["banks"], actor="bank")
            first = db.row("SELECT case_id, bank, amount FROM freezes WHERE run_key=? AND freeze_id=?", (run_key, body["freeze_id"]))
            if status == "ACCEPTED" and first and first["case_id"] != case_id:      # the case that had placed it keeps its outcome, and its record says what changed
                say(run_key, first["case_id"], f"Freeze {body['freeze_id']} of this case was lifted later", f"{first['amount']:,} Tk is no longer frozen",
                    reasons=[f"The owner asked for it in case {case_id}, and the bank agreed.", "The outcome of this case stays as it was when it was closed."],
                    evidence=[body["freeze_id"]], banks=[first["bank"]], actor="bank")
        elif kind == "ESCALATE":
            account = body["account_id"]
            if status == "APPROVED":
                s.setdefault("approvals", {})[account] = {"id": result["evidence_id"], "amount": result.get("amount", body["amount"])}
            else:
                s.setdefault("accounts", {}).setdefault(account, {"lessons": [], "barred": [], "said": ""})["approval_refused"] = result.get("reason")
            say(run_key, case_id, f"Approval for {body['amount']:,} Tk on {account}", "approved" if status == "APPROVED" else f"refused: {result.get('reason')}",
                 evidence=[result["evidence_id"]] if result.get("evidence_id") else [], banks=[bank_of(account)], actor="bank")
        elif kind == "SEND_CODE":
            s["code_sent"] = result.get("code", "")      # already a one-way token (privacy/redact.py)
        elif kind == "WATCH_ACCOUNT" and result.get("ends_at"):
            # the bank's own end time replaces our estimate, so the next watch starts before this one really ends
            account = body["account_id"]
            w = s.setdefault("watches", {}).setdefault(account, {"n": 1, "until": ""})
            number = str(body.get("_key", "")).rsplit(":", 1)[-1]
            renewal = number.isdigit() and int(number) > 0
            if not number.isdigit() or int(number) >= w["n"] - 1:      # the newest watch on this account, not a late answer for an older one
                w["until"] = result["ends_at"]
            say(run_key, case_id, f"Watching {account}" + (" (renewed)" if renewal else ""), f"until {result['ends_at'][11:16]}",
                reasons=["Every transfer on this account now comes to us as it happens, and the trace is run again at once."
                         if not renewal else "Stolen money on this account can still move, so the next watch was started before the last one ended."],
                evidence=[account], banks=[bank_of(account)], actor="system")
        save_case(case)
        # Only now is the action done. If the process dies before this line, the event is replayed and the effects above
        # are applied again: freezes are upserts and statements are stored once per evidence id, so a replay changes nothing.
        db.run("UPDATE actions SET status='DONE' WHERE idem=?", (row["idem"],))
    return case_id
