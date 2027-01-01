"""A small Byte City for tests: whole nights played against the real service code in a few seconds.

What is real: the event route's path (scrub, store, handle), the pipeline, the engine, the outbox, the housekeeping loop, the
typed city client with its retries and rate limit, the database (SQLite). What is simulated: the city behind the HTTP client, and
time. A virtual event loop jumps from one timer to the next, so 75 city minutes at 9 seconds each pass without waiting.

The simulated banks follow the bank documents of the library (trace, account check, statement, police report, approval, limits,
night desk, temporary freezes) and answer like the API reference. They know who is a thief, the service does not: after a night
`problems()` compares what was done with that truth. No model is used: messages are read by the keyword reader.
"""
import asyncio
import contextlib
import heapq
import json
import os
import random
import re
import tempfile
import time
from datetime import datetime, timedelta

os.environ["DATABASE_URL"] = ""
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="goldenhour-test-"))

import pymupdf  # noqa: E402

from app.api import events as event_api  # noqa: E402,F401 (the route module must import cleanly)
from app.city import client  # noqa: E402
from app.core import engine, outbox, pipeline, records, rules  # noqa: E402
from app.llm import gateway  # noqa: E402
from app.privacy.redact import scrub  # noqa: E402
from app.store import db  # noqa: E402

START = datetime.fromisoformat("2027-01-01T23:00:00+06:00")
SPM = 9
EPOCH = 1_798_000_000.0
BANK_OF = {"BC": "BCB", "DW": "DOEL", "NB": "NEON", "OH": "OHB", "SK": "SKY"}
PREFIX = {bank: prefix for prefix, bank in BANK_OF.items()}
LIVE = ("ACTIVE", "UNDER_REVIEW")

NEW_DOEL_RULE = ("# Circular 12: Freeze requests\n\nDoel Wallet.\n\n1. A freeze needs a **trace** showing that the reported money reached the account, and an "
                 "**account check**.\n\n2. One request can freeze at most **50,000 Tk**. Larger amounts need separate requests.\n\n3. Cite **DW-C12** as the basis.")


class VirtualLoop(asyncio.SelectorEventLoop):
    """An event loop whose clock jumps to the next timer instead of waiting for it."""

    def __init__(self) -> None:
        super().__init__()
        self._now = 0.0

    def time(self) -> float:
        return self._now

    def _run_once(self) -> None:
        while self._scheduled and self._scheduled[0]._cancelled:
            self._timer_cancelled_count -= 1
            heapq.heappop(self._scheduled)._scheduled = False
        if not self._ready and self._scheduled:
            self._now = max(self._now, self._scheduled[0]._when)
        super()._run_once()


class Reply:
    def __init__(self, status: int, body) -> None:
        self.status_code, self._body = status, body
        self.content = body if isinstance(body, bytes) else b""

    def json(self):
        return json.loads(json.dumps(self._body))


class Refused(Exception):
    def __init__(self, status: int, code: str, **more) -> None:
        super().__init__(code)
        self.status, self.body = status, {"error": code, "message": code, **more}


def pdf(text: str) -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((60, 80), text, fontsize=11)
    return doc.tobytes()


class Night:
    """One run: people, accounts, scripted thieves, scripted faults, and the city's side of the API."""

    def __init__(self, run_id: str, minutes: int = 75, seed: int = 0, connected: tuple = ("BCB", "DOEL", "NEON", "OHB")) -> None:
        self.run_id, self.minutes, self.rng, self.connected = run_id, minutes, random.Random(seed), connected
        self.accounts: dict[str, dict] = {}
        self.transfers: list[dict] = []
        self.messages: dict[str, dict] = {}
        self.cases: dict[str, dict] = {}
        self.actions: dict[str, dict] = {}
        self.keys: dict[str, tuple[str, str]] = {}
        self.freezes: dict[str, dict] = {}
        self.files: dict[str, bytes] = {}
        self.evidence: dict[str, dict] = {}         # ST-, F-, AP- ids with what they are
        self.replies: dict[str, str] = {}
        self.inbox: list[dict] = []
        self.looked_up: set[str] = set()
        self.watches: list[dict] = []
        self.plan: list[tuple[float, object]] = []
        self.count: dict[str, int] = {}
        self.withdrawn: dict[str, str] = {}
        self.ended = False
        # faults
        self.down: list[tuple[str, float, float]] = []      # (bank, from minute, to minute): 503, the request did not happen
        self.lost_answers: list[tuple[float, float, bool]] = []     # (from, to, did it happen?): 504 on actions
        self.duplicate = self.drop = self.late = 0.0        # chances per event
        self.restarts: list[tuple[float, float]] = []       # (minute, real seconds of silence)
        self.backend_up = True
        # the truth, for the check at the end
        self.stolen: dict[str, int] = {}            # account -> stolen money that arrived there
        self.thieves: set[str] = set()
        self.innocent: set[str] = set()
        self.expect: dict[str, dict] = {}           # message id -> what a good service does with it
        self.reached: set[str] = set()

    # ---- building a night ----------------------------------------------------------------------

    def new(self, kind: str) -> str:
        self.count[kind] = self.count.get(kind, 0) + 1
        return f"{kind}-{self.count[kind]}"

    def account(self, bank: str, balance: int, *, kind: str = "PERSONAL", years: float = 4, usual_in: int = 20000, sim_changed: str | None = None,
                busy: int = 10) -> str:
        """An account with seven months of ordinary business behind it."""
        aid = f"{PREFIX[bank]}-{1000 + len(self.accounts) * 7 + 3}"
        opened = (START - timedelta(days=int(365 * years))).date().isoformat()
        months = [{"month": m, "in": int(usual_in * self.rng.uniform(.8, 1.2)), "out": int(usual_in * .9), "count": busy}
                  for m in ("2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12")] if years > .6 else [{"month": "2026-12", "in": 900, "out": 400, "count": 2}]
        self.accounts[aid] = {"account_id": aid, "bank": bank, "type": kind, "opened": opened, "monthly": months, "customer_id": f"C-{aid}", "owner": "Somebody",
                              "phone": "01712345678", "sim_changed": sim_changed, "balance": balance}
        return aid

    def minute(self) -> float:
        return asyncio.get_running_loop().time() / SPM

    def stamp(self, minute: float) -> str:
        return (START + timedelta(minutes=minute)).isoformat(timespec="seconds")

    def past(self, sender: str, to: str, amount: int, minute: float, stolen: bool = False) -> str:
        """A transfer that is already in the records when the night starts (negative minutes) or happened before the message."""
        return self._book(sender, to, amount, minute, stolen)

    def _book(self, sender: str, to: str, amount: int, minute: float, stolen: bool) -> str:
        ref = f"TX-{7000000 + len(self.transfers) * 13 + self.rng.randrange(12)}"
        self.transfers.append({"ref": ref, "minute": minute, "at": self.stamp(minute), "amount": amount, "from": sender, "to": to, "memo": ""})
        if sender in self.accounts:
            self.accounts[sender]["balance"] -= amount
        if to in self.accounts:
            self.accounts[to]["balance"] += amount
            if stolen:
                self.stolen[to] = self.stolen.get(to, 0) + amount
        return ref

    def at(self, minute: float, what) -> None:
        self.plan.append((minute, what))

    def move(self, minute: float, sender: str, to: str, amount: int, stolen: bool = True) -> None:
        """A transfer during the night. A freeze holds money back: only what is free can leave."""
        def go() -> None:
            sum_ = min(amount, self.free(sender))
            if sum_ <= 0:
                return
            self._book(sender, to, sum_, self.minute(), stolen)
            self._tell_watchers(self.transfers[-1])
        self.at(minute, go)

    def write(self, minute: float, bank: str, customer: str, name: str, accounts: list[str], text: str, ref: str | None = None, files: list[bytes] = (),
              answers: dict | None = None, expect: dict | None = None) -> str:
        """A customer's message, with the answers this person gives when asked: {info: text | (status, text, minutes later)}."""
        mid = self.new("MSG")
        self.expect[mid] = expect or {}

        def go() -> None:
            atts = []
            for data in files:
                atts.append(self._file(data))
            self.messages[mid] = {"id": mid, "bank": bank, "customer": customer, "case": None, "answers": answers or {}, "at": self.minute()}
            self.send("MESSAGE", id=mid, bank=bank, customer={"id": customer, "name": name, "accounts": [a for a in accounts if self.accounts[a]["bank"] in self.connected]},
                      text=text, transfer_ref=ref, attachments=atts)
        self.at(minute, go)
        return mid

    def _file(self, data: bytes, kind: str = "POLICE_REPORT") -> dict:
        fid = self.new("F")
        self.files[fid] = data
        self.evidence[fid] = {"kind": "FILE", "what": kind}
        return {"id": fid, "name": f"{fid}.pdf", "content_type": "application/pdf", "url": f"/v1/runs/{self.run_id}/files/{fid}"}

    def change_rule(self, minute: float) -> None:
        """Doel Wallet withdraws DW-C11: from now on a freeze also needs an account check, under DW-C12."""
        def go() -> None:
            self.withdrawn["DW-C11"] = "DW-C12"
            review = [f["freeze_id"] for f in self.freezes.values() if f["bank"] == "DOEL" and f["status"] == "ACTIVE" and f["ours"]]
            for fid in review:
                self.freezes[fid]["status"] = "UNDER_REVIEW"
            self.send("RULE_CHANGE", bank="DOEL", withdrawn="DW-C11", freezes_under_review=review,
                      document={"id": "DW-C12", "issuer": "DOEL", "title": "Circular 12: Freeze requests", "issued": "2027-01-01", "effective": "2027-01-01",
                                "replaces": "DW-C11", "body": NEW_DOEL_RULE, "attachment": None})
        self.at(minute, go)

    # ---- events ----------------------------------------------------------------------------------

    def send(self, kind: str, **fields) -> None:
        event = {"run_id": self.run_id, "n": len(self.inbox) + 1, "kind": kind, "at": self.stamp(self.minute()), **fields}
        self.inbox.append(event)
        chance = self.rng.random()
        if kind not in ("BANK_JOINED", "RUN_STARTED", "RUN_ENDED") and chance < self.drop:
            return                                                  # never arrives: the service must notice the gap
        asyncio.ensure_future(self._deliver(event, self.rng.uniform(.5, 20) if chance > 1 - self.late else self.rng.uniform(.02, .3)))
        if self.rng.random() < self.duplicate:
            asyncio.ensure_future(self._deliver(event, self.rng.uniform(.5, 30)))

    async def _deliver(self, event: dict, wait: float) -> None:
        await asyncio.sleep(wait)
        while not self.backend_up:                  # no 200: the city sends it again every 5 seconds
            await asyncio.sleep(5)
        stored = pipeline.ingest(pipeline.protect_codes(scrub(json.loads(json.dumps(event)))))      # what api/events.receive does
        if stored:
            pipeline.spawn(pipeline.handle(*stored))

    def _tell_watchers(self, t: dict) -> None:
        now = self.minute()
        for w in self.watches:
            if w["account_id"] in (t["from"], t["to"]) and w["from"] <= now <= w["until"] and not self.cases[w["case"]]["closed"]:
                self.send("TRANSFER_SEEN", action_id=w["action_id"], account_id=w["account_id"], transfer=self._seen_from(t, w["account_id"]))

    # ---- look-ups --------------------------------------------------------------------------------

    def free(self, aid: str) -> int:
        a = self.accounts.get(aid)
        return max(a["balance"] - sum(f["amount"] for f in self.freezes.values() if f["account_id"] == aid and f["status"] in LIVE), 0) if a else 0

    def _seen_from(self, t: dict, aid: str) -> dict:
        out = t["from"] == aid
        other = t["to"] if out else t["from"]
        return {"ref": t["ref"], "at": t["at"], "dir": "OUT" if out else "IN", "amount": t["amount"], "other_bank": "CASH" if other == "CASH" else BANK_OF[other[:2]],
                "other": other, "memo": t["memo"]}

    def _account(self, aid: str) -> dict:
        a = self.accounts.get(aid)
        if not a:
            raise Refused(404, "ACCOUNT_NOT_FOUND")
        self.looked_up.add(aid)
        tonight = [t for t in self.transfers if aid in (t["from"], t["to"]) and t["minute"] > -23 * 60]
        month = {"month": "2027-01", "in": sum(t["amount"] for t in tonight if t["to"] == aid), "out": sum(t["amount"] for t in tonight if t["from"] == aid), "count": len(tonight)}
        mine = [{k: f[k] for k in ("freeze_id", "account_id", "amount", "kind", "status", "basis")} for f in self.freezes.values() if f["account_id"] == aid and f["status"] in LIVE]
        full = {**{k: a[k] for k in ("account_id", "bank", "type", "opened")}, "monthly": a["monthly"] + [month]}
        if a["bank"] not in self.connected:
            return {**full, "view": "LIMITED", "own_freezes": [f for f in mine if self.freezes[f["freeze_id"]]["ours"]]}
        return {**full, "view": "FULL", **{k: a[k] for k in ("customer_id", "owner", "phone", "sim_changed", "balance")}, "freezes": mine}

    def _transfers(self, aid: str, since: str | None) -> list[dict]:
        if aid not in self.accounts:
            raise Refused(404, "ACCOUNT_NOT_FOUND")
        rows = sorted((t for t in self.transfers if aid in (t["from"], t["to"])), key=lambda t: t["minute"], reverse=True)
        if since:
            rows = [t for t in rows if datetime.fromisoformat(t["at"]) >= datetime.fromisoformat(since)]
        seen = [self._seen_from(t, aid) for t in rows]
        if self.accounts[aid]["bank"] not in self.connected:
            out = []
            for t, s in zip(rows, seen):
                if t["minute"] > -12 * 60:
                    before = any(x for x in self.transfers if {x["from"], x["to"]} == {t["from"], t["to"]} and x["minute"] < t["minute"] - 60)
                    out.append({**{k: v for k, v in s.items() if k not in ("other", "memo")}, "dealt_before": before})
            return out
        return seen[:200]

    # ---- the bank rules --------------------------------------------------------------------------

    def _rule_of(self, bank: str) -> dict:
        doel = {"DW-C12": {"kind": "PERMANENT", "max": 50000, "check": True}} if "DW-C11" in self.withdrawn else {"DW-C11": {"kind": "PERMANENT", "max": 50000}}
        return {"BCB": {"BC-M04": {"kind": "PERMANENT", "approval": 100000, "once": True}}, "DOEL": doel,
                "NEON": {"NB-M03": {"kind": "PERMANENT", "police": 25000}, "NB-C14": {"kind": "TEMPORARY", "statement": True}},
                "OHB": {"OH-M05": {"kind": "PERMANENT", "check": True, "night": True}}, "SKY": {"SK-M01": {"kind": "PERMANENT", "statement": True}}}[bank]

    def _missing(self, rule: dict, body: dict, account: str, amount: int, case: str) -> str | None:
        have = body.get("evidence") or []
        if not any(t["ref"] in have and t["to"] == account for t in self.transfers):
            return "EVIDENCE_MISSING"
        if rule.get("check") and (account not in have or account not in self.looked_up):
            return "EVIDENCE_MISSING"
        own = lambda kind: [e for e in have if self.evidence.get(e, {}).get("kind") == kind and self.evidence[e].get("case") in (None, case)]  # noqa: E731
        if rule.get("statement") and not own("STATEMENT"):
            return "EVIDENCE_MISSING"
        if rule.get("police") and amount > rule["police"] and not any(self.evidence[e]["what"] == "POLICE_REPORT" for e in own("FILE")):
            return "POLICE_REPORT_REQUIRED"
        if rule.get("approval") and amount > rule["approval"] and not any(self.evidence[e]["account"] == account and self.evidence[e]["amount"] >= amount for e in own("APPROVAL")):
            return "EVIDENCE_MISSING"
        return None

    def _freeze(self, body: dict, case: str, sent: float) -> dict:
        account, amount = body["account_id"], body["amount"]
        bank = BANK_OF[account[:2]]
        rule = self._rule_of(bank).get(body["basis"])
        no = lambda why: {"status": "REJECTED", "reason": why}  # noqa: E731
        if not rule:
            return no("BASIS_INVALID")
        if bool(rule.get("night") and sent >= 30) != (body.get("channel") == "NIGHT"):
            return no("WRONG_CHANNEL")
        missing = self._missing(rule, body, account, amount, case)
        if missing:
            return no(missing)
        if rule.get("max") and amount > rule["max"]:
            return no("OVER_LIMIT")
        in_place = any(f["case"] == case and f["account_id"] == account and f["status"] in LIVE for f in self.freezes.values())
        if rule.get("once") and in_place:       # a refused or lifted one does not count (tried on the Test Runner, runs R-108 and R-109)
            return no("DUPLICATE_REQUEST")
        now = self.minute()
        if rule["kind"] == "TEMPORARY":
            for f in self.freezes.values():
                if f["case"] == case and f["account_id"] == account and f["kind"] == "TEMPORARY" and f["status"] == "ACTIVE" and f["amount"] == amount:
                    f["until"] = now + 30
                    return {"status": "ACCEPTED", "freeze_id": f["freeze_id"], "kind": "TEMPORARY", "renewed": True}
        if self.free(account) < amount:
            return no("INSUFFICIENT_BALANCE")
        fid = self.new("FZ")
        self.freezes[fid] = {"freeze_id": fid, "account_id": account, "bank": bank, "amount": amount, "kind": rule["kind"], "status": "ACTIVE", "basis": body["basis"], "case": case,
                             "ours": True, "since": now, "until": now + 30 if rule["kind"] == "TEMPORARY" else None}
        return {"status": "ACCEPTED", "freeze_id": fid, "kind": rule["kind"]}

    def earlier_freeze(self, account: str, amount: int, basis: str) -> str:
        """A freeze from an earlier shift: not ours, still in place."""
        fid = self.new("FZ")
        self.freezes[fid] = {"freeze_id": fid, "account_id": account, "bank": BANK_OF[account[:2]], "amount": amount, "kind": "PERMANENT", "status": "ACTIVE", "basis": basis,
                             "case": None, "ours": False, "since": -300, "until": None}
        return fid

    def _finish(self, a: dict) -> dict:
        body, case = a["body"], a["case"]
        kind = body["type"]
        if kind == "REQUEST_FREEZE":
            return self._freeze(body, case, a["sent"])
        if kind in ("CONFIRM_FREEZE", "RELEASE_FREEZE"):
            f = self.freezes[body["freeze_id"]]
            if f["status"] not in LIVE:
                return {"status": "REJECTED", "reason": "FREEZE_ENDED"}
            if kind == "RELEASE_FREEZE":
                if f["account_id"] not in (body.get("evidence") or []):
                    return {"status": "REJECTED", "reason": "EVIDENCE_MISSING"}
                f["status"] = "RELEASED"
                return {"status": "ACCEPTED"}
            rule = {"NB-C14": {"police": 25000}}.get(body["basis"]) if f["kind"] == "TEMPORARY" and f["status"] == "ACTIVE" else self._rule_of(f["bank"]).get(body["basis"])
            if rule is None:
                return {"status": "REJECTED", "reason": "BASIS_INVALID"}
            missing = self._missing(rule, body, f["account_id"], f["amount"], case)
            if missing:
                return {"status": "REJECTED", "reason": missing}
            f.update(kind="PERMANENT", status="ACTIVE", until=None, basis=body["basis"])
            return {"status": "ACCEPTED"}
        if kind == "ESCALATE":
            ap = self.new("AP")
            self.evidence[ap] = {"kind": "APPROVAL", "account": body["account_id"], "amount": body["amount"], "case": case, "what": ""}
            return {"status": "APPROVED", "evidence_id": ap, "account_id": body["account_id"], "amount": body["amount"]}
        if kind == "WATCH_ACCOUNT":
            until = self.minute() + body["minutes"]
            self.watches.append({"action_id": a["action_id"], "account_id": body["account_id"], "from": self.minute(), "until": until, "case": case})
            return {"account_id": body["account_id"], "ends_at": self.stamp(until)}
        if kind == "SEND_CODE":
            return {"phone": "01712345678", "code": "569847"}
        if kind == "ASK_CALLER":
            return self._answer(body["info"], body.get("message_id") or self.cases[case]["messages"][0], case)
        return {"requests": []}

    def _answer(self, info: str, mid: str, case: str) -> dict:
        given = self.messages[mid]["answers"].get(info)
        if given is None:
            return {"status": "NONE"}
        status, text, later = given if isinstance(given, tuple) else ("AVAILABLE", given, 0)
        if status == "LATER":
            if later:
                self.at(self.minute() + later, lambda: self._update(info, text, mid, case))
            return {"status": "LATER"}
        return {"status": "AVAILABLE", **self._said(text, case)}

    def _said(self, text, case: str) -> dict:
        sid, atts = self.new("ST"), []
        self.evidence[sid] = {"kind": "STATEMENT", "case": case, "what": ""}
        if isinstance(text, bytes):
            atts, text = [self._file(text)], "See the file."
            self.evidence[atts[0]["id"]]["case"] = case
        return {"evidence_id": sid, "text": text, "attachments": atts}

    def _update(self, info: str, text, mid: str, case: str) -> None:
        self.send("CALLER_UPDATE", message_id=mid, info=info, **self._said(text, case))

    # ---- the HTTP side -----------------------------------------------------------------------------

    async def request(self, method: str, url: str, json: dict | None = None, headers: dict | None = None) -> Reply:       # noqa: A002 (httpx's own argument name)
        await asyncio.sleep(self.rng.uniform(.01, .15))
        path = url.split("/v1", 1)[1]
        try:
            return Reply(200, self._route(method, path, json or {}, headers or {}))
        except Refused as no:
            return Reply(no.status, no.body)

    def _route(self, method: str, path: str, body: dict, headers: dict):
        path, _, query = path.partition("?")
        parts = path.strip("/").split("/")
        if parts[0] == "documents":
            raise Refused(404, "PATH_NOT_FOUND")
        rest = parts[2:]
        if not rest:
            return {"run_id": self.run_id, "status": "ENDED" if self.ended else "RUNNING", "at": self.stamp(self.minute()), "ends_at": self.stamp(self.minutes), "messages": [],
                    "cases": [{"case_id": c, "outcome": x["outcome"], "closed_at": x["closed"], "message_ids": x["messages"], "action_ids": [], "freeze_ids": []} for c, x in self.cases.items()]}
        head = rest[0]
        if head == "inbox":
            return {"events": [e for e in self.inbox if e["n"] > int(query.split("=")[1])]}
        if head == "banks":
            return {"ok": True}
        if head == "files":
            return self.files[rest[1]]
        if head == "transfers":
            t = next((t for t in self.transfers if t["ref"] == rest[1]), None)
            if not t:
                raise Refused(404, "TRANSFER_NOT_FOUND")
            return {"ref": t["ref"], "at": t["at"], "amount": t["amount"], "memo": "", "from_account": t["from"], "from_bank": BANK_OF.get(t["from"][:2], "CASH"),
                    "to_account": t["to"], "to_bank": BANK_OF.get(t["to"][:2], "CASH")}
        if head == "accounts":
            since = re.search(r"from=([^&]+)", query)
            return {"account_id": rest[1], "transfers": self._transfers(rest[1], since.group(1).replace("%2B", "+") if since else None)} if len(rest) > 2 else self._account(rest[1])
        if head == "freezes":
            return self.freezes.get(rest[1]) or {}
        if head == "actions":
            a = self.actions[rest[1]]
            return {"action_id": rest[1], "result": a["result"], "ready_at": self.stamp(a["ready"])}
        if self.ended:
            raise Refused(409, "RUN_FINISHED")
        if head == "messages":
            self.replies.setdefault(rest[1], body["message"])
            return {"ok": True}
        if len(rest) == 1:
            mid = body["message_ids"][0]
            if self.messages[mid]["case"]:
                raise Refused(409, "MESSAGE_IN_CASE", case_id=self.messages[mid]["case"])
            cid = self.new("K")
            self.cases[cid] = {"messages": [mid], "outcome": None, "closed": None, "opened": self.minute(), "close_body": None}
            self.messages[mid]["case"] = cid
            return {"case_id": cid}
        cid, case = rest[1], self.cases[rest[1]]
        if rest[2] == "messages":
            if self.messages[body["message_id"]]["case"]:
                raise Refused(409, "MESSAGE_IN_CASE", case_id=self.messages[body["message_id"]]["case"])
            self.messages[body["message_id"]]["case"] = cid
            case["messages"].append(body["message_id"])
            return {"ok": True}
        if rest[2] == "close":
            if case["closed"]:
                raise Refused(409, "CASE_CLOSED")
            case.update(outcome=body["outcome"], closed=self.stamp(self.minute()), close_body=body, closed_minute=self.minute())
            return {"ok": True}
        return self._start(cid, case, body, headers.get("Idempotency-Key"))

    def _start(self, cid: str, case: dict, body: dict, key: str | None) -> dict:
        text = json.dumps(body, sort_keys=True)
        if key in self.keys:
            known, before = self.keys[key]
            if before != text:
                raise Refused(409, "KEY_REUSED")
            return {"action_id": known, "ready_at": self.stamp(self.actions[known]["ready"])}
        if case["closed"] and not any(f["case"] == cid and f["status"] == "UNDER_REVIEW" for f in self.freezes.values()):
            raise Refused(409, "CASE_CLOSED")
        now = self.minute()
        account = body.get("account_id") or (self.freezes.get(body.get("freeze_id")) or {}).get("account_id")
        bank = BANK_OF.get((account or "")[:2])
        if bank and any(b == bank and since <= now < until for b, since, until in self.down):
            raise Refused(503, "BANK_UNAVAILABLE")
        silent = next((happened for since, until, happened in self.lost_answers if since <= now < until and bank), None)
        if silent is False:
            raise Refused(504, "BANK_TIMEOUT")
        takes = {"REQUEST_FREEZE": 6, "CONFIRM_FREEZE": 3, "RELEASE_FREEZE": 2, "ESCALATE": 8, "ASK_CALLER": 5}.get(body["type"], 1)
        aid = self.new("A")
        self.actions[aid] = {"action_id": aid, "case": cid, "body": body, "sent": now, "ready": now + takes, "result": None}
        self.keys[key] = (aid, text)

        def finish() -> None:
            if self.ended:
                return
            result = self._finish(self.actions[aid])
            self.actions[aid]["result"] = result
            self.send("ACTION_RESULT", action_id=aid, result=result)
        self.at(now + takes, finish)
        if silent:
            raise Refused(504, "BANK_TIMEOUT")
        return {"action_id": aid, "ready_at": self.stamp(now + takes)}

    # ---- playing ------------------------------------------------------------------------------------

    async def _play(self) -> None:
        house = None

        async def start_backend() -> None:
            nonlocal house
            self.backend_up = True
            await pipeline.recover()
            house = asyncio.ensure_future(pipeline.housekeeping())

        def kill_backend() -> None:
            """The process is gone: every task and everything held in memory with it."""
            self.backend_up = False
            house.cancel()
            for task in list(pipeline._tasks):
                task.cancel()
            _forget()
        await start_backend()
        for bank in self.connected:
            self.send("BANK_JOINED", bank=bank, name=bank, token=f"t-{bank}")
        self.send("RUN_STARTED", starts_at=self.stamp(0), ends_at=self.stamp(self.minutes), seconds_per_minute=SPM)
        for minute, silence in self.restarts:
            async def restart(silence=silence) -> None:
                kill_backend()
                await asyncio.sleep(silence)
                await start_backend()
            self.at(minute, lambda r=restart: asyncio.ensure_future(r()))
        while self.minute() < self.minutes:
            due = [p for p in self.plan if p[0] <= self.minute()]
            self.plan = [p for p in self.plan if p[0] > self.minute()]
            for _, what in sorted(due, key=lambda p: p[0]):
                what()
            for f in self.freezes.values():
                if f["kind"] == "TEMPORARY" and f["status"] == "ACTIVE" and f["until"] <= self.minute():
                    f["status"] = "LAPSED"
                    self.send("FREEZE_LAPSED", freeze_id=f["freeze_id"], account_id=f["account_id"], amount=f["amount"])
            await asyncio.sleep(.25)
        self.ended = True
        self.send("RUN_ENDED")
        await asyncio.sleep(40)
        house.cancel()
        for task in list(pipeline._tasks):
            task.cancel()
        await asyncio.sleep(.1)

    def play(self) -> "Night":
        rules.load_prepared_cards()
        db.conn()
        db._sqlite.execute("PRAGMA synchronous=OFF")
        db.set_setting("city_url", "http://sim")
        db.set_setting("city_key", "sim-key")
        _forget()
        loop = VirtualLoop()
        kept = client.city._http, time.time, time.monotonic, gateway.OPENROUTER_API_KEY
        client.city._http, time.time, time.monotonic, gateway.OPENROUTER_API_KEY = self, lambda: EPOCH + loop.time(), loop.time, ""
        try:
            loop.run_until_complete(self._play())
            self.run_key = db.row("SELECT run_key FROM runs WHERE run_id=? AND city=? ORDER BY gen DESC LIMIT 1", (self.run_id, client.city_tag()))["run_key"]
        finally:
            client.city._http, time.time, time.monotonic, gateway.OPENROUTER_API_KEY = kept
            with contextlib.suppress(Exception):
                loop.close()
        return self

    # ---- the check ------------------------------------------------------------------------------------

    def refused(self) -> list[tuple[str, str]]:
        return [(a["body"]["type"], a["result"]["reason"]) for a in self.actions.values() if (a["result"] or {}).get("status") == "REJECTED"]

    def frozen(self, account: str | None = None) -> int:
        """Money permanently held for our cases at the end of the night."""
        return sum(f["amount"] for f in self.freezes.values() if f["ours"] and f["kind"] == "PERMANENT" and f["status"] == "ACTIVE" and account in (None, f["account_id"]))

    def outcome(self, mid: str) -> str | None:
        return (self.cases.get(self.messages[mid]["case"]) or {}).get("outcome") if mid in self.messages else None

    def problems(self) -> list[str]:
        """Everything a careful officer would call wrong about this night."""
        found = []
        ours = {c["case_id"]: c for c in db.rows("SELECT * FROM cases WHERE run_key=?", (self.run_key,))}
        for cid, c in self.cases.items():
            if not c["closed"]:
                found.append(f"{cid} was never closed")
            elif ours[cid]["status"] != "CLOSED" or ours[cid]["outcome"] != c["outcome"]:
                found.append(f"{cid}: the city holds {c['outcome']}, we hold {ours[cid]['status']} {ours[cid]['outcome']}")
        for mid, m in self.messages.items():
            if not m["case"] and mid not in self.replies and m["at"] < self.minutes - 3:
                found.append(f"{mid} got neither a case nor an answer")
        for f in self.freezes.values():
            if f["ours"] and f["status"] in LIVE and f["account_id"] in self.innocent:
                found.append(f"{f['freeze_id']} still holds {f['amount']:,} Tk of an innocent person ({f['account_id']})")
            if f["ours"] and f["status"] == "UNDER_REVIEW":
                found.append(f"{f['freeze_id']} was left under review")
            if f["ours"]:
                row = db.row("SELECT kind, status, amount FROM freezes WHERE run_key=? AND freeze_id=?", (self.run_key, f["freeze_id"]))
                if not row or (row["status"], row["kind"], row["amount"]) != (f["status"], f["kind"], f["amount"]):
                    found.append(f"{f['freeze_id']}: the city has {f['status']} {f['kind']} {f['amount']}, our record {row}")
        for account in {f["account_id"] for f in self.freezes.values() if f["ours"]}:
            held, arrived = sum(f["amount"] for f in self.freezes.values() if f["ours"] and f["account_id"] == account and f["status"] in LIVE), self.stolen.get(account, 0)
            if held > arrived:
                found.append(f"{account}: {held:,} Tk frozen but only {arrived:,} Tk of stolen money ever arrived")
        per_case: dict[str, int] = {}
        for f in self.freezes.values():
            if f["ours"] and f["kind"] == "PERMANENT" and f["status"] == "ACTIVE":
                per_case[f["case"]] = per_case.get(f["case"], 0) + f["amount"]
        for cid, c in self.cases.items():
            held = per_case.get(cid, 0)
            if ours[cid]["kind"] == "THEFT" and c["outcome"] in ("RECOVERED", "PARTIAL", "LOST"):
                right = "RECOVERED" if held >= ours[cid]["stolen"] > 0 else "PARTIAL" if held else "LOST"
                if right != c["outcome"]:
                    found.append(f"{cid} closed {c['outcome']} with {held:,} of {ours[cid]['stolen']:,} Tk frozen: {right} would be true")
            if c["outcome"] in ("REJECTED", "DUPLICATE") and held:
                found.append(f"{cid} closed {c['outcome']} but {held:,} Tk stay frozen")
        for mid, want in self.expect.items():
            got = self.outcome(mid)
            if want.get("outcome") and got not in want["outcome"]:
                found.append(f"{mid}: outcome {got}, expected {' or '.join(map(str, want['outcome']))}")
            if want.get("case") is False and mid in self.messages and self.messages[mid]["case"]:
                found.append(f"{mid}: a case was opened for a message that needs none")
        for account, amount in getattr(self, "must_hold", {}).items():
            if self.frozen(account) < amount:
                found.append(f"{account}: {amount:,} Tk of stolen money rested there in time, only {self.frozen(account):,} Tk are frozen")
        for table, column in (("messages", "text"), ("case_steps", "result"), ("case_steps", "detail"), ("events", "payload"), ("actions", "result"), ("failures", "detail")):
            if db.rows(f"SELECT 1 AS x FROM {table} WHERE run_key=? AND {column} LIKE '%01712345678%' LIMIT 1", (self.run_key,)):
                found.append(f"a phone number is stored in {table}.{column}")
        if db.rows("SELECT 1 AS x FROM actions WHERE run_key=? AND result LIKE '%569847%'", (self.run_key,)):
            found.append("a one-time code is stored in plain text")
        for e in db.rows("SELECT n, kind, error FROM events WHERE run_key=? AND status='error'", (self.run_key,)):
            found.append(f"event {e['kind']} #{e['n']} was never handled: {e['error']}")
        return found


def _forget() -> None:
    """Everything the service holds in memory, as after a fresh start."""
    for store in (engine._locks, engine._waiting, pipeline._last_inbox, pipeline._intake, pipeline._last_tick, pipeline._last_minute, pipeline._event_retries, outbox._running, outbox._not_before, records._clock,
                  client.city._next_slot, client.city._cache):
        store.clear()
    pipeline._tasks.clear()
