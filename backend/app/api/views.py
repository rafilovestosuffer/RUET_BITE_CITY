"""Read models shared by both panels. `bank=None` is the admin's view; a bank id scopes everything to that bank.

Scoping rule for a case that crosses banks: a bank sees its own legs in full. Of another bank's legs it
sees only the bank, the amount and the status, because that is all it needs to do its own work.
"""
import re

from ..core import plan as plans
from ..core.explain import money_breakdown
from ..llm.gateway import case_cost
from ..store import db

_ACCOUNT = re.compile(r"\b(BC|DW|NB|OH|SK)-\d{3,}\b")
PREFIX_BANK = {"BC": "BCB", "DW": "DOEL", "NB": "NEON", "OH": "OHB", "SK": "SKY"}
WHY_REDUCED = "This step belongs to another bank. You see its bank, amount and status only (data minimisation)."


def _mask_foreign(text: str | None, bank: str | None) -> str | None:
    """Hide account ids of other banks in free text shown to a bank officer."""
    if not text or bank is None:
        return text
    return _ACCOUNT.sub(lambda m: m.group(0) if PREFIX_BANK[m.group(1)] == bank else f"{m.group(1)}-····", text)


def _status_word(step: str | None, result: str | None) -> str:
    """A controlled status for a step that belongs to another bank: never a piece of its raw text."""
    text = f"{step or ''} {result or ''}".lower()
    for word, status in (("rejected", "rejected"), ("accepted", "accepted"), ("permanent", "confirmed"), ("lifted", "released"),
                         ("request sent", "requested"), ("waiting", "waiting"), ("not frozen", "not frozen"), ("watched", "watched")):
        if word in text:
            return status
    return "recorded"


def _visible_links(run_key: str, linked: list[str], bank: str | None) -> list[str]:
    """Linked cases a bank may see: only those that involve the bank itself."""
    if bank is None:
        return linked
    return [cid for cid in linked if bank in db.loads((db.row("SELECT banks FROM cases WHERE run_key=? AND case_id=?", (run_key, cid)) or {}).get("banks"), [])]


def frozen_now(c: dict, state: dict) -> int:
    """What the banks hold for a case at this moment. While a case is open that is its own running figure; a closed case's figure is
    history (`frozen_at_close`), because a freeze can be released, lapse or go under review afterwards."""
    if c["status"] != "CLOSED" or not c["frozen"]:
        return c["frozen"]
    rows = db.rows("SELECT freeze_id, amount FROM freezes WHERE run_key=? AND case_id=? AND kind='PERMANENT' AND status IN ('ACTIVE','UNDER_REVIEW')",
                   (c["run_key"], c["case_id"]))
    return sum(f["amount"] for f in rows if f["freeze_id"] not in state.get("strays", []))


def case_rows(run: str | None, bank: str | None) -> list[dict]:
    sql, args = "SELECT * FROM cases WHERE 1=1", []
    if run:
        sql, args = sql + " AND run_key=?", args + [run]
    if bank:
        sql, args = sql + " AND banks LIKE ?", args + [f'%"{bank}"%']
    out = []
    for c in db.rows(sql + " ORDER BY urgent DESC, unsure DESC, opened_at DESC LIMIT 300", args):
        state = db.loads(c["state"], {})
        last = db.row("SELECT step, result, reasons, banks FROM case_steps WHERE run_key=? AND case_id=? ORDER BY id DESC LIMIT 1", (c["run_key"], c["case_id"])) or {}
        step_banks = db.loads(last.get("banks"), [])
        if bank and step_banks and bank not in step_banks:   # the latest step belongs to another bank: reduced form
            last = {"step": f"A step at {', '.join(step_banks)}", "reasons": db.dumps([WHY_REDUCED])}
        temp = db.row("SELECT MIN(updated) AS since, SUM(amount) AS amount FROM freezes WHERE run_key=? AND case_id=? AND kind='TEMPORARY' AND status IN ('STARTING','ACTIVE')",
                      (c["run_key"], c["case_id"]))
        nodes = state.get("map", {}).get("nodes", [])
        at_risk = sum(max(n["resting"] - n["frozen"], 0) for n in nodes if n.get("decision") in ("FREEZE", "WATCH") and (bank is None or n["bank"] == bank))
        out.append({"run_key": c["run_key"], "case_id": c["case_id"], "kind": c["kind"], "status": c["status"], "outcome": c["outcome"],
                    "bank": c["bank"], "banks": db.loads(c["banks"], []), "stolen": c["stolen"], "frozen": frozen_now(c, state), "escaped": c["escaped"],
                    "frozen_at_close": c["frozen"] if c["status"] == "CLOSED" else None, "urgent": bool(c["urgent"]), "unsure": bool(c["unsure"]),
                    "headline": c["headline"] if bank is None or c["bank"] == bank else "A case opened through another bank.", "opened_at": c["opened_at"],
                    "closed_at": c["closed_at"], "at_risk": at_risk, "temporary": temp["amount"] or 0, "temporary_since": temp["since"],
                    "last_step": _mask_foreign(last.get("step"), bank), "top_reason": _mask_foreign((db.loads(last.get("reasons"), []) or [""])[0], bank),
                    "linked": _visible_links(c["run_key"], db.loads(c["linked"], []), bank), "cost": case_cost(c["run_key"], c["case_id"])})
    return out


def plan_view(c: dict, state: dict, bank: str | None) -> dict:
    """The case's plan for a viewer. A bank reads the lines that concern itself or no bank in particular; lines about another bank keep
    only that bank's name, and what the caller is asked stays with the bank the caller wrote to (the same rules as for the steps)."""
    plan = plans.describe(c["run_key"], c["case_id"], c["kind"], c["status"], state)
    if bank is None:
        return plan
    own_caller = c["bank"] == bank

    def line(x: dict) -> dict:
        if x.get("banks") and bank not in x["banks"]:
            return {"text": f"An answer or a step at {', '.join(x['banks'])}.", "banks": x["banks"], "reduced": True}
        return {**{k: v for k, v in x.items() if k != "account"}, "text": _mask_foreign(x["text"], bank)}

    def cause(x: dict) -> dict:
        return line(x) if own_caller or not x["text"].startswith(CALLER_WORDS) else {"text": CALLER_WORDS_NOTE, "banks": x["banks"], "reduced": True}
    plan["waiting"], plan["next"] = [line(x) for x in plan["waiting"]], [line(x) for x in plan["next"] if own_caller or not x.get("caller")]
    plan["missing"] = [line(x) for x in plan["missing"]] if own_caller else []
    plan["revisions"] = [{**r, "because": [cause(x) for x in r["because"]], "changes": [
        {**x, "account": _mask_foreign(x["account"], bank), **({} if not x["account"] or PREFIX_BANK.get(x["account"][:2]) == bank else {"was": "", "now": "changed at another bank"})}
        for x in r["changes"]]} for r in plan["revisions"]]
    return plan


CALLER_WORDS = ("Caller's answer", "Read the file", "Read the message", "Another message", "Checked the file", "Matched the caller")
CALLER_WORDS_NOTE = "The caller's own words and files are shown only to the bank the caller wrote to."


def case_detail(run_key: str, case_id: str, bank: str | None) -> dict | None:
    c = db.row("SELECT * FROM cases WHERE run_key=? AND case_id=?", (run_key, case_id))
    if not c or (bank and bank not in db.loads(c["banks"], [])):
        return None
    state = db.loads(c["state"], {})
    steps = []
    for s in db.rows("SELECT * FROM case_steps WHERE run_key=? AND (case_id=? OR message_id IN (SELECT message_id FROM messages WHERE run_key=? AND case_id=?)) ORDER BY id",
                     (run_key, case_id, run_key, case_id)):
        banks = db.loads(s["banks"], [])
        mine = bank is None or not banks or bank in banks
        item = {"id": s["id"], "at": s["at_city"], "actor": s["actor"], "banks": banks, "reduced": not mine}
        if mine and bank and (s["step"] or "").startswith("Closed the case") and c["bank"] != bank:
            item.update(step=s["step"], result="The caller was told the outcome through their own bank.", reasons=[_mask_foreign(r, bank) for r in db.loads(s["reasons"], [])],
                        evidence=[], basis=None, unsure=[], detail={})
        elif mine and bank and c["bank"] != bank and (s["step"] or "").startswith(CALLER_WORDS):
            # what the caller wrote, said or sent belongs to the bank they wrote to; another bank in the case sees that it happened
            item.update(step=(s["step"] or "").split(" => ")[0], result=CALLER_WORDS_NOTE, reasons=[], evidence=[], basis=None, unsure=[], detail={},
                        reduced=True)
        elif mine:
            item.update(step=_mask_foreign(s["step"], bank), result=_mask_foreign(s["result"], bank),
                        reasons=[_mask_foreign(r, bank) for r in db.loads(s["reasons"], [])],
                        evidence=[_mask_foreign(e, bank) for e in db.loads(s["evidence"], []) if e],
                        basis=s["basis"], unsure=[_mask_foreign(u, bank) for u in db.loads(s["unsure"], [])], detail=db.loads(s["detail"], {}) if bank is None else
                        {k: v for k, v in db.loads(s["detail"], {}).items() if k in ("received", "resting", "moved", "cash_out", "plan", "pattern")})
        else:
            amount = re.search(r"[\d,]{4,} Tk", s["step"] or "")
            item.update(step=f"A step at {', '.join(banks)}" + (f" ({amount.group(0)})" if amount else ""),
                        result=_status_word(s["step"], s["result"]), reasons=[WHY_REDUCED], evidence=[], basis=None, unsure=[], detail={})
        steps.append(item)
    messages = []
    for m in db.rows("SELECT * FROM messages WHERE run_key=? AND case_id=? ORDER BY at", (run_key, case_id)):
        shown = bank is None or m["bank"] == bank
        messages.append({"message_id": m["message_id"], "bank": m["bank"], "at": m["at"],
                         "customer": m["customer_name"] if shown else "(customer of another bank)",
                         "text": m["text"] if shown else "(written through another bank; not shown here)"})
    freezes = [f for f in db.rows("SELECT freeze_id, account_id, bank, amount, kind, status, basis, updated FROM freezes WHERE run_key=? AND case_id=?", (run_key, case_id))]
    for f in freezes:
        if bank and f["bank"] != bank:
            f["account_id"] = f["account_id"][:3] + "····"
    graph = state.get("map", {"nodes": [], "edges": []})
    # every account gets an opaque id, so two masked accounts of another bank stay two different nodes on the map
    ids = {}
    for account in [tx["from_account"] for tx in state.get("transfers", {}).values()] + [n["account"] for n in graph["nodes"]] + ["CASH"]:
        ids.setdefault(account, f"n{len(ids)}")
    if bank is None:
        graph = {"nodes": [{**n, "id": ids[n["account"]]} for n in graph["nodes"]],
                 "edges": [{**e, "from_id": ids.get(e["from"]), "to_id": ids.get(e["to"])} for e in graph["edges"]]}
    if bank:
        hide = {n["account"]: n["account"][:3] + "····" for n in graph["nodes"] if n["bank"] != bank}
        for tx in state.get("transfers", {}).values():
            if tx["from_bank"] != bank:
                hide[tx["from_account"]] = tx["from_account"][:3] + "····"
        graph = {"nodes": [{**n, "id": ids[n["account"]], "account": hide.get(n["account"], n["account"]), "via": [] if n["bank"] != bank else n.get("via", []),
                            "signs": [] if n["bank"] != bank else n.get("signs", []), "honest": [] if n["bank"] != bank else n.get("honest", []),
                            "unsure": [] if n["bank"] != bank else n.get("unsure", []),
                            "type": n.get("type") if n["bank"] == bank else None, "view": n.get("view") if n["bank"] == bank else None,
                            "verdict": n.get("verdict") if n["bank"] == bank else None, "reduced": n["bank"] != bank} for n in graph["nodes"]],
                 "edges": [{**e, "from_id": ids.get(e["from"]), "to_id": ids.get(e["to"]), "from": hide.get(e["from"], e["from"]), "to": hide.get(e["to"], e["to"]),
                            "ref": e["ref"] if bank in (e["from_bank"], e["to_bank"]) else ""} for e in graph["edges"]]}
    corrections = db.rows("SELECT * FROM corrections WHERE run_key=? AND case_id=?" + (" AND bank=?" if bank else ""),
                          (run_key, case_id, bank) if bank else (run_key, case_id))
    return {"case": {"run_key": run_key, "case_id": case_id, "kind": c["kind"], "status": c["status"], "outcome": c["outcome"], "bank": c["bank"],
                     "banks": db.loads(c["banks"], []), "stolen": c["stolen"], "frozen": frozen_now(c, state), "escaped": c["escaped"],
                     "frozen_at_close": c["frozen"] if c["status"] == "CLOSED" else None,
                     "unconfirmed": bool(state.get("transfers")) and set(state["transfers"]) <= plans.open_finds(state),
                     "headline": _mask_foreign(c["headline"], bank) if bank is None or c["bank"] == bank else "A case opened through another bank.", "opened_at": c["opened_at"], "closed_at": c["closed_at"], "urgent": bool(c["urgent"]),
                     "unsure": bool(c["unsure"]), "linked": _visible_links(run_key, db.loads(c["linked"], []), bank), "cost": case_cost(run_key, case_id),
                     "message_to_caller": c["message_to_caller"] if bank is None or c["bank"] == bank else None,
                     "report_to_bank": _mask_foreign(c["report_to_bank"], bank) if bank is None or c["bank"] == bank else
                     (f"Outcome: {c['outcome']}. The full report went to the bank the customer wrote through; your bank's part is in the steps above." if c["outcome"] else None)},
            "money": money_breakdown({"run_key": run_key, "case_id": case_id, "kind": c["kind"], "state": state}) if bank is None or c["bank"] == bank else None,
            "plan": plan_view(c, state, bank),
            "steps": steps, "messages": messages, "freezes": freezes, "map": graph, "corrections": corrections,
            "scope_note": None if bank is None else
            "You see this case because it involves your bank. Steps, accounts and messages of other banks are shown in reduced form: "
            "bank, amount and status only."}


def message_rows(run: str | None, bank: str | None) -> list[dict]:
    """Every customer message with what became of it: a case, an answer, or a reply without a case.

    A bank sees only the messages written through itself, the same rule as for the messages inside a case.
    """
    sql, args = "SELECT * FROM messages WHERE 1=1", []
    step_sql, step_args = "SELECT run_key, message_id, step, result, reasons, evidence FROM case_steps WHERE message_id IS NOT NULL", []
    if run:
        sql, args = sql + " AND run_key=?", args + [run]
        step_sql, step_args = step_sql + " AND run_key=?", [run]
    if bank:
        sql, args = sql + " AND bank=?", args + [bank]
    steps: dict[tuple, list[dict]] = {}
    for s in db.rows(step_sql + " ORDER BY id", step_args):
        steps.setdefault((s["run_key"], s["message_id"]), []).append(s)
    out = []
    for m in db.rows(sql + " ORDER BY at DESC LIMIT 300", args):
        mine = steps.get((m["run_key"], m["message_id"]), [])
        read = next((s for s in mine if s["step"] == "Read the message"), None)
        end = next((s for s in reversed(mine) if s["step"] in ("Answered the question", "Replied without opening a case")), None)
        understood = db.loads(m["understanding"], {})
        outcome = "CASE" if m["case_id"] else "ANSWERED" if end and end["step"].startswith("Answered") else "NO_CASE" if end else "WAITING"
        out.append({"run_key": m["run_key"], "message_id": m["message_id"], "bank": m["bank"], "at": m["at"], "customer": m["customer_name"],
                    "text": m["text"], "understood": (read or {}).get("result") or "", "intent": understood.get("intent"),
                    "language": understood.get("language"), "read_by_rules": understood.get("by") == "rules",
                    "outcome": outcome, "case_id": m["case_id"], "reply": _mask_foreign(end["result"], bank) if end else None,
                    "why": [_mask_foreign(r, bank) for r in db.loads(end["reasons"], [])] if end else [],
                    "sources": [e for e in db.loads(end["evidence"], []) if e] if end else []})
    return out
