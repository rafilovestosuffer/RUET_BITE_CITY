"""The plan of a case: its goal, what it waits for, what comes next, and every time the plan changed and why.

It decides nothing. `engine` decides from the records on every event; this module writes down what that decision now aims
at (`remember`, stored with the case) and puts the open work into words (`describe`, worked out when someone looks).
No model is called. A plan counts as changed only when its aim does: another amount, another account, another rule,
another decision. Sending the same request again is not a change of plan.
"""
from datetime import datetime, timedelta

from ..config import BANKS, bank_of_account
from ..store import db
from .records import city_now

GOALS = {
    "THEFT": "Follow the reported money and have the banks hold what is left of it, without freezing anyone honest.",
    "RELEASE": "Find out whether this freeze is a mistake, and have it lifted only if the records support the owner.",
    "DUPLICATE": "Tie this report to the case that already covers it, so that nothing is done twice.",
}
AIMS = {"FREEZE": "freeze", "WATCH": "watch", "NO_FREEZE": "leave alone (honest receiver)"}
QUESTIONS = {"TRANSACTION_ID": "the transfer id", "AMOUNT_AND_TIME": "the amount and time", "RECIPIENT": "who received the money",
             "PAYMENT_PROOF": "a receipt or SMS of the payment", "ONE_TIME_CODE": "the one-time code", "RECENT_ACTIVITY": "what the person knows of the account",
             "POLICE_REPORT": "the police report", "HOW_IT_HAPPENED": "the caller's own account of what happened", "SOURCE_OF_MONEY": "where the frozen money came from"}
OBSERVED = ("Caller's answer", "Read the file", "Checked the payments we found", "Checked the file", "Another message", "Weighed transfer",
            "Found more transfers", "Found the payment", "Withdrew ")       # our own steps that take in something new; banks and the city are always news
KEPT_REVISIONS = 30


def _aims(case: dict) -> dict:
    """What the engine aims at now, in a form that can be compared with the last time."""
    s, accounts = case["state"], {}
    for n in s.get("map", {}).get("nodes", []):
        if n.get("decision"):
            accounts[n["account"]] = {"aim": n["decision"], "amount": n["resting"] if n["decision"] == "FREEZE" else 0, "moved": n.get("moved", 0),
                                      "rule": (s.get("accounts", {}).get(n["account"]) or {}).get("rule") or ""}
    return {"stolen": s.get("stolen") or 0, "accounts": accounts}


def _changes(old: dict, new: dict) -> list[dict]:
    """The differences between two aims, one line per account: {account, was, now}."""
    lines = []
    if old["stolen"] and new["stolen"] and old["stolen"] != new["stolen"]:
        lines.append({"account": None, "was": f"follow {old['stolen']:,} Tk", "now": f"follow {new['stolen']:,} Tk"})
    word = lambda a: AIMS.get(a["aim"], a["aim"]) + (f" {a['amount']:,} Tk" if a["amount"] else "")  # noqa: E731
    for account, now in new["accounts"].items():
        was = old["accounts"].get(account)
        if was is None:
            lines.append({"account": account, "was": "not in the case", "now": word(now)})
        elif (was["aim"], was["amount"]) != (now["aim"], now["amount"]):
            lines.append({"account": account, "was": word(was), "now": word(now)})
        elif was["rule"] and now["rule"] and was["rule"] != now["rule"]:
            lines.append({"account": account, "was": f"under rule {was['rule']}", "now": f"under rule {now['rule']}"})
    lines += [{"account": a, "was": word(was), "now": "no longer part of the case"} for a, was in old["accounts"].items() if a not in new["accounts"]]
    return lines


def remember(case: dict) -> None:
    """Called after every evaluation of a case: store the present aim, and if it differs from the last one, a revision with its cause."""
    plan = case["state"].setdefault("plan", {"version": 0, "aims": None, "seen": 0, "revisions": []})
    aims, seen = _aims(case), plan["seen"]
    news = db.rows("SELECT id, actor, step, result, banks FROM case_steps WHERE run_key=? AND case_id=? AND id>? ORDER BY id",
                   (case["run_key"], case["case_id"], seen))
    if news:
        plan["seen"] = news[-1]["id"]
    if not aims["accounts"] and not plan["aims"]:
        return
    if not plan["aims"]:
        plan.update(version=1, aims=aims)
        return
    lines = _changes(plan["aims"], aims)
    if lines:
        banks = {bank_of_account(x["account"] or "") for x in lines}
        causes = [n for n in news if n["step"].startswith(OBSERVED) or (n["actor"] != "system" and banks & set(db.loads(n["banks"], []) or banks))]
        for account, now in aims["accounts"].items():       # the records can show a movement before its own event reaches us
            left = now["moved"] - plan["aims"]["accounts"].get(account, now).get("moved", now["moved"])
            if left > 0 and not any(account in c["step"] and "moved money" in c["step"] for c in causes):
                causes.append({"step": f"{left:,} Tk of the stolen money left {account}", "result": "seen in the bank's records", "banks": db.dumps([bank_of_account(account)])})
        for rule in {x["was"].removeprefix("under rule ") for x in lines if x["was"].startswith("under rule ")}:
            changed = db.row("SELECT doc_id, issuer FROM rule_overrides WHERE run_key=? AND withdrawn=?", (case["run_key"], rule))
            if changed and not any(f"replaced {rule} with" in c["step"] for c in causes):
                causes.append({"step": f"{changed['issuer']} replaced {rule} with {changed['doc_id']}", "result": "", "banks": db.dumps([changed["issuer"]])})
        plan["version"] += 1
        plan["revisions"] = (plan["revisions"] + [{
            "version": plan["version"], "at": city_now(case["run_key"]), "changes": lines,
            "because": [{"text": f"{c['step']}: {c['result']}" if c["result"] else c["step"], "banks": db.loads(c["banks"], [])} for c in causes[-3:]]
            or [{"text": "The bank records had changed when they were read again.", "banks": []}]}])[-KEPT_REVISIONS:]
    plan["aims"] = aims


def open_finds(s: dict) -> set[str]:
    """Payments WE put into the case that the caller has not borne out yet. Each one is judged on its own, never the whole group."""
    if s.get("found_confirmed") and "found_named" not in s:
        return set()        # a record written before payments were settled one by one
    return set(s.get("found_refs", [])) - set(s.get("found_named", [])) - set(s.get("found_dropped", []))


def _due(at: str | None) -> str:
    return f", due {at[11:16]}" if at else ""


def describe(run_key: str, case_id: str, kind: str, status: str, state: dict) -> dict:
    """The plan as it stands now: {goal, version, stage, waiting, missing, next, revisions}. Lines carry the bank they concern."""
    plan = state.get("plan") or {}
    out = {"goal": GOALS.get(kind, ""), "version": plan.get("version") or (1 if state.get("map") else 0), "stage": "Closed", "waiting": [], "missing": [],
           "next": [], "revisions": plan.get("revisions", [])}
    freezes = db.rows("SELECT * FROM freezes WHERE run_key=? AND case_id=? AND status IN ('STARTING','ACTIVE','UNDER_REVIEW')", (run_key, case_id))
    reviewed = [f for f in freezes if f["status"] == "UNDER_REVIEW"]
    if status != "OPEN" and not reviewed:
        return out
    place = lambda bank: BANKS.get(bank, bank or "the bank")  # noqa: E731
    held = {f["freeze_id"]: f for f in db.rows("SELECT * FROM freezes WHERE run_key=?", (run_key,))}
    for a in db.rows("SELECT type, body, status, ready_at, error FROM actions WHERE run_key=? AND case_id=? AND status IN ('PLANNED','SENT','RETRY') ORDER BY created", (run_key, case_id)):
        b = db.loads(a["body"], {})
        f = held.get(b.get("freeze_id")) or (state.get("freeze") if (state.get("freeze") or {}).get("freeze_id") == b.get("freeze_id") else None) or {}
        account, amount = b.get("account_id") or f.get("account_id"), b.get("amount") or f.get("amount") or 0
        bank = f.get("bank") or bank_of_account(account or "")
        words = {"REQUEST_FREEZE": f"{place(bank)} to answer a freeze of {amount:,} Tk on {account}", "CONFIRM_FREEZE": f"{place(bank)} to make the freeze of {amount:,} Tk on {account} permanent",
                 "RELEASE_FREEZE": f"{place(bank)} to lift the freeze of {amount:,} Tk on {account}", "ESCALATE": f"{place(bank)} to approve a freeze of {amount:,} Tk on {account}",
                 "SEND_CODE": f"the one-time code to reach the phone of {account}"}.get(a["type"])
        if a["type"] == "ASK_CALLER":
            out["missing"].append({"text": QUESTIONS.get(b.get("info"), b.get("info")) + f" (asked{_due(a['ready_at'])})", "banks": [], "caller": True})
        elif words:
            late = " (the bank does not answer: the same request is sent again until it does)" if a["status"] != "SENT" else _due(a["ready_at"])
            out["waiting"].append({"text": words + late, "banks": [bank] if bank else [], "type": a["type"], "account": account})
    out["missing"] += [{"text": QUESTIONS.get(k, k) + " (the caller will send it later)", "banks": [], "caller": True} for k, v in state.get("asked", {}).items() if v == "LATER"]
    nodes, types = state.get("map", {}).get("nodes", []), {w["type"] for w in out["waiting"]}
    temporary = [f for f in freezes if f["kind"] == "TEMPORARY" and f["status"] != "UNDER_REVIEW"]
    watched = [n for n in nodes if n.get("decision") == "WATCH" and n["resting"] > n.get("frozen", 0)]
    opened = open_finds(state)
    step = lambda text, *banks: out["next"].append({"text": text, "banks": [b for b in banks if b]})  # noqa: E731
    if kind == "RELEASE":
        out["stage"] = ("Waiting for the bank to lift the freeze" if "RELEASE_FREEZE" in types else
                        "Checking who is asking" if (state.get("identity") or {}).get("status") == "PENDING" else "Comparing the owner's explanation with the records")
        step("If the bank lifts the freeze, the case closes as released; if it refuses, its reason is recorded and the freeze stays." if "RELEASE_FREEZE" in types
             else "Compare the answer with the account's earlier months, then ask the bank to lift the freeze or keep it.")
    elif kind == "THEFT":
        out["stage"] = ("Finding the payment" if not state.get("transfers") else "Having freezes confirmed under the new rule" if reviewed else
                        "Waiting for the banks" if types & {"REQUEST_FREEZE", "ESCALATE", "CONFIRM_FREEZE"} else "Making temporary freezes permanent" if temporary
                        else "Checking which payment is meant" if opened else "Watching the accounts")
        if not state.get("transfers"):
            step("Look for the payment in the bank records as soon as the caller names it; nothing is frozen on a guess.")
        if "ESCALATE" in types:
            step("Send the freeze request once the approval is in; if it is refused, freeze the part that needs no approval.")
        if "REQUEST_FREEZE" in types:
            step("If a bank accepts, the money is held. If it refuses, its reason corrects the amount, the rule or the evidence, and a new request goes out.")
        for f in temporary[:2]:
            step(f"Make the temporary freeze of {f['amount']:,} Tk on {f['account_id']} permanent as soon as its proof is complete; renew it before it ends.", f["bank"])
        for f in reviewed[:2]:
            step(f"Confirm the freeze of {f['amount']:,} Tk on {f['account_id']} again under the bank's new rule.", f["bank"])
        if opened:
            step(f"Ask the caller about {', '.join(sorted(opened))}: a payment they do not report is dropped, and a freeze made for it is lifted.")
            out["next"][-1]["caller"] = True        # what the caller is asked stays with the caller's bank (api/views.plan_view)
        for n in watched[:2]:
            step(f"Watch {n['account']}: freeze {n['resting']:,} Tk there if a second warning sign appears, or follow the money if it leaves.", n["bank"])
    run = db.row("SELECT ends_at FROM runs WHERE run_key=?", (run_key,)) or {}
    if run.get("ends_at") and status == "OPEN":
        out["close_by"] = (datetime.fromisoformat(run["ends_at"]) - timedelta(minutes=2)).isoformat(timespec="seconds")
    return out
