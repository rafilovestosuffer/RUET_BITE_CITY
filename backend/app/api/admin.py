"""Admin panel API, for the company that runs the service."""
import asyncio
import os
import statistics
import time
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth import admin_only, check_password, current_user, hash_password, make_token, officer_only
from ..city.client import CityError, city, city_is_local, city_settings, city_tag, drills_allowed, start_drill
from ..config import BANKS
from ..core.engine import minutes_left
from ..core.records import city_now, failure
from ..llm import gateway
from ..store import db
from .views import case_detail, case_rows, message_rows

router = APIRouter(prefix="/api")


class Login(BaseModel):
    email: str
    password: str


class Signup(BaseModel):
    email: str
    name: str
    password: str
    bank_id: str


class CitySettings(BaseModel):
    url: str
    key: str = ""


@router.post("/auth/login")
def login(body: Login) -> dict:
    user = db.row("SELECT * FROM users WHERE email=?", (body.email.strip().lower(),))
    if not user or not check_password(body.password, user["pw"]):
        raise HTTPException(401, "Wrong email or password.")
    return {"token": make_token(user), "user": {k: user[k] for k in ("id", "email", "name", "role", "bank_id", "status")}}


@router.post("/auth/signup")
def signup(body: Signup) -> dict:
    if body.bank_id not in BANKS:
        raise HTTPException(400, "Choose one of the five banks.")
    if len(body.password) < 8:
        raise HTTPException(400, "Use a password of at least 8 characters.")
    email = body.email.strip().lower()
    if db.row("SELECT id FROM users WHERE email=?", (email,)):
        raise HTTPException(409, "This email is already registered.")
    db.run("INSERT INTO users (email, name, pw, role, bank_id, status, created) VALUES (?,?,?,?,?,?,?)",
           (email, body.name.strip()[:80], hash_password(body.password), "officer", body.bank_id, "PENDING", time.time()))
    return {"ok": True, "status": "PENDING"}


@router.get("/me")
def me(user: dict = Depends(current_user)) -> dict:
    bank = db.row("SELECT name, status FROM banks WHERE bank_id=?", (user["bank_id"],)) if user["bank_id"] else None
    return {"user": user, "bank": bank}


@router.get("/runs")
def runs(user: dict = Depends(current_user)) -> list[dict]:
    if user["role"] != "admin":
        officer_only(user)      # a pending or suspended officer, or one of a suspended bank, learns nothing about runs
    found = db.rows("SELECT run_key, city, run_id, status, starts_at, ends_at, spm, last_n, first_seen FROM runs ORDER BY first_seen DESC LIMIT 30")
    # the panels open on one run, so each run says how many cases the viewer may see in it and whether it came
    # through the city connection that is set now (run ids such as R-1 repeat on another server)
    bank, tag = user.get("bank_id") if user["role"] != "admin" else None, city_tag()
    counts = {c["run_key"]: c["c"] for c in db.rows(
        "SELECT run_key, COUNT(*) AS c FROM cases" + (" WHERE banks LIKE ?" if bank else "") + " GROUP BY run_key", (f'%"{bank}"%',) if bank else ())}
    for r in found:
        r["cases"], r["current"] = counts.get(r["run_key"], 0), r.pop("city") == tag
        if r["status"] == "RUNNING":
            r["city_now"], r["minutes_left"] = city_now(r["run_key"]), round(minutes_left(r["run_key"]), 1)
    return found


@router.get("/admin/overview")
def overview(run: str | None = None, _: dict = Depends(admin_only)) -> dict:
    where, args = ("WHERE run_key=?", (run,)) if run else ("", ())
    banks = []
    for b in db.rows("SELECT * FROM banks ORDER BY bank_id"):
        officers = db.rows("SELECT status, COUNT(*) AS c FROM users WHERE bank_id=? GROUP BY status", (b["bank_id"],))
        cases = db.row(f"SELECT COUNT(*) AS c, SUM(CASE WHEN status='OPEN' THEN 1 ELSE 0 END) AS open FROM cases {where}{' AND' if where else ' WHERE'} banks LIKE ?",
                       (*args, f'%"{b["bank_id"]}"%'))
        failed = db.row(f"SELECT COUNT(*) AS c FROM failures {where}{' AND' if where else ' WHERE'} bank=?", (*args, b["bank_id"]))["c"]
        banks.append({**b, "officers": {o["status"]: o["c"] for o in officers}, "cases": cases["c"], "open": cases["open"] or 0, "failures": failed})
    totals = db.row(f"SELECT COUNT(*) AS cases, SUM(CASE WHEN status='OPEN' THEN 1 ELSE 0 END) AS open, COALESCE(SUM(stolen),0) AS stolen, COALESCE(SUM(frozen),0) AS frozen,"
                    f" COALESCE(SUM(escaped),0) AS escaped FROM cases {where}", args)
    # what is frozen now: a closed case's own figure is history, a freeze of it can have been released since (views.frozen_now)
    of_run = "AND c.run_key=?" if where else ""
    held = db.row("SELECT COALESCE(SUM(f.amount),0) AS now FROM freezes f JOIN cases c ON c.run_key=f.run_key AND c.case_id=f.case_id"
                  f" WHERE c.status='CLOSED' AND c.frozen>0 AND f.kind='PERMANENT' AND f.status IN ('ACTIVE','UNDER_REVIEW') {of_run}", args)["now"]
    still_open = db.row(f"SELECT COALESCE(SUM(c.frozen),0) AS now FROM cases c WHERE c.status='OPEN' {of_run}", args)["now"]
    totals["frozen"] = held + still_open
    cost = db.row(f"SELECT COALESCE(SUM(cost),0) AS c, COUNT(*) AS n FROM llm_calls {where}", args)
    events = db.row(f"SELECT COUNT(*) AS c, SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) AS errors, SUM(CASE WHEN status IN ('new','working') THEN 1 ELSE 0 END) AS waiting FROM events {where}", args)
    url, key = city_settings()
    return {"banks": banks, "totals": totals, "llm": {"cost": round(cost["c"], 5), "calls": cost["n"]}, "events": events,
            "city": {"url": url, "key_set": bool(key)}, "resilience": resilience(where, args)}


# What went wrong, grouped the way an operator asks about it: (label, how it shows, the `what` texts that count).
INCIDENTS = [
    ("Duplicate events ignored", "good", ("same event arrived twice",)),
    ("Missed events fetched from the city", "good", ("events were missed",)),
    ("Restarts in the middle of a run", "good", ("backend restarted",)),
    ("Requests delivered on a later attempt", "good", ("bank did not answer", "request was not sent before a stop")),
    ("Results read from the city", "good", ("result event was not applied",)),
    ("Bank rejections corrected", "warn", ("freeze rejected", "confirm rejected")),
    ("Events tried again", "warn", ("event ",)),
    ("Model outages bridged", "warn", ("no model answered", "rule change read without a model")),
    ("Temporary freezes that ended", "bad", ("temporary freeze lapsed",)),
    ("Requests never delivered", "bad", ("request never delivered",)),
    ("Outage drills run from this panel", "", ("outage drill started", "model outage drill started")),
]
# What the service does about a failure that was recorded without its own `handled` text.
HANDLED = [
    ("freeze rejected", "the bank's reason is kept as a lesson for this run and the next request is corrected for it"),
    ("confirm rejected", "the reason is recorded; the freeze is confirmed again with what the bank asks for, or the record says it stays temporary"),
    ("temporary freeze lapsed", "the case is looked at again at once; money still in the account is requested again"),
    ("event ", "kept and tried again with a growing pause"),
    ("case not closed", "closed at the next pass, or recorded as unfinished if the run had ended"),
    ("step failed", "the case is looked at again at the next pass; every action keeps its key"),
    ("rule change read without a model", "the old rule card is kept under the new document id; the bank's answer corrects it"),
    (" not started", "kept and sent again under the same key until the bank answers"),
]


def handled_text(row: dict) -> str:
    if row.get("handled"):
        return row["handled"]
    what = row.get("what") or ""
    return next((text for mark, text in HANDLED if what.startswith(mark) or what.endswith(mark)), "recorded for the operator")


def resilience(where: str, args: tuple) -> dict:
    """What failed and was absorbed, the last start, and how fast a theft report becomes a freeze request."""
    counts = {r["what"]: r["c"] for r in db.rows(f"SELECT what, COUNT(*) AS c FROM failures {where} GROUP BY what", args)}
    groups = [{"label": label, "tone": tone, "count": sum(c for what, c in counts.items() if what.startswith(marks))}
              for label, tone, marks in INCIDENTS]
    asked = {(r["run_key"], r["case_id"]): r["at"] for r in db.rows(
        f"SELECT run_key, case_id, MIN(at_city) AS at FROM case_steps {where}{' AND' if where else ' WHERE'} step LIKE 'Asked % to freeze %' GROUP BY run_key, case_id", args)}
    told = {(r["run_key"], r["case_id"]): r["at"] for r in db.rows(
        f"SELECT run_key, case_id, MIN(at) AS at FROM messages {where}{' AND' if where else ' WHERE'} case_id IS NOT NULL GROUP BY run_key, case_id", args)}
    waits = sorted((datetime.fromisoformat(asked[k]) - datetime.fromisoformat(told[k])).total_seconds() / 60 for k in asked if told.get(k))
    return {"groups": groups, "total": sum(counts.values()), "starts": int(db.get_setting("boots", "0") or 0),
            "started_at": float(db.get_setting("started_at", "0") or 0),
            "freeze_wait": {"cases": len(waits), "median_minutes": round(statistics.median(waits), 1) if waits else None}}


@router.get("/admin/users")
def users(_: dict = Depends(admin_only)) -> list[dict]:
    return db.rows("SELECT id, email, name, role, bank_id, status, created FROM users ORDER BY status='PENDING' DESC, created DESC")


@router.post("/admin/users/{user_id}/{action}")
def set_user(user_id: int, action: str, _: dict = Depends(admin_only)) -> dict:
    status = {"approve": "APPROVED", "suspend": "SUSPENDED"}.get(action)
    if not status:
        raise HTTPException(400, "Unknown action.")
    db.run("UPDATE users SET status=? WHERE id=? AND role='officer'", (status, user_id))
    return {"ok": True}


@router.post("/admin/banks/{bank_id}/{action}")
def set_bank(bank_id: str, action: str, _: dict = Depends(admin_only)) -> dict:
    status = {"activate": "ACTIVE", "suspend": "SUSPENDED"}.get(action)
    if not status or bank_id not in BANKS:
        raise HTTPException(400, "Unknown bank or action.")
    db.run("UPDATE banks SET status=? WHERE bank_id=?", (status, bank_id))
    return {"ok": True, "note": "Suspending a bank only closes its portal. The service keeps handling its cases."}


@router.get("/admin/activity")
def activity(run: str | None = None, _: dict = Depends(admin_only)) -> dict:
    where, args = ("WHERE run_key=?", (run,)) if run else ("", ())
    steps = db.rows(f"SELECT id, run_key, case_id, message_id, at_city, actor, step, result, banks FROM case_steps {where} ORDER BY id DESC LIMIT 150", args)
    for s in steps:
        s["banks"] = db.loads(s["banks"], [])
    failures = db.rows(f"SELECT * FROM failures {where} ORDER BY id DESC LIMIT 60", args)
    for f in failures:
        f["handled"] = handled_text(f)      # every failure is shown with what the service did about it
    return {"steps": steps, "failures": failures}


@router.get("/admin/cases")
def admin_cases(run: str | None = None, _: dict = Depends(admin_only)) -> list[dict]:
    return case_rows(run, bank=None)


@router.get("/admin/cases/{run_key}/{case_id}")
def admin_case(run_key: str, case_id: str, _: dict = Depends(admin_only)) -> dict:
    found = case_detail(run_key, case_id, bank=None)
    if not found:
        raise HTTPException(404, "No such case.")
    return found


@router.get("/admin/messages")
def all_messages(run: str | None = None, _: dict = Depends(admin_only)) -> list[dict]:
    """Every message at every bank and what became of it: a case, an answer, or a reply without a case."""
    return message_rows(run, None)


@router.get("/admin/costs")
def costs(run: str | None = None, _: dict = Depends(admin_only)) -> dict:
    where, args = ("WHERE run_key=?", (run,)) if run else ("", ())
    by_case = db.rows(f"SELECT run_key, COALESCE(case_id, message_id, 'library') AS what, COUNT(*) AS calls, SUM(tokens_in) AS tokens_in,"
                      f" SUM(tokens_out) AS tokens_out, SUM(cost) AS cost FROM llm_calls {where} GROUP BY run_key, COALESCE(case_id, message_id, 'library') ORDER BY cost DESC LIMIT 200", args)
    by_purpose = db.rows(f"SELECT purpose, model, COUNT(*) AS calls, SUM(cost) AS cost, AVG(ms) AS avg_ms, SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS failed"
                         f" FROM llm_calls {where} GROUP BY purpose, model ORDER BY cost DESC", args)
    total = db.row(f"SELECT COALESCE(SUM(cost),0) AS cost, COUNT(*) AS calls FROM llm_calls {where}", args)
    cases = db.row(f"SELECT COUNT(*) AS c FROM cases {where}", args)["c"]
    for r in by_case + by_purpose + [total]:
        r["cost"] = round(float(r["cost"] or 0), 6)
    for r in by_purpose:
        r["avg_ms"] = int(r["avg_ms"] or 0)
    return {"total": total, "per_case_average": round(total["cost"] / cases, 6) if cases else 0, "by_case": by_case, "by_purpose": by_purpose}


@router.get("/admin/city")
def get_city(_: dict = Depends(admin_only)) -> dict:
    url, key = city_settings()
    return {"url": url, "key_set": bool(key), "key_hint": "", "local": city_is_local(), "drills_allowed": drills_allowed()}


@router.post("/admin/city")
def set_city(body: CitySettings, _: dict = Depends(admin_only)) -> dict:
    db.set_setting("city_url", body.url.strip().rstrip("/"))
    if body.key.strip():
        db.set_setting("city_key", body.key.strip())
    return {"ok": True}


@router.post("/admin/city/check")
async def check_city(_: dict = Depends(admin_only)) -> dict:
    try:
        page = await city.call("GET", "/documents?limit=1", tries=2)
        return {"ok": True, "documents": page.get("total")}
    except CityError as exc:
        return {"ok": False, "error": exc.code, "message": exc.message or "The city did not answer."}


@router.get("/admin/ready")
async def ready(_: dict = Depends(admin_only)) -> dict:
    """Everything a run needs, checked in one go before it starts: database, city, rule cards, model, credit."""
    checks: list[dict] = []

    def note(what: str, ok: bool, detail: str) -> None:
        checks.append({"what": what, "ok": ok, "detail": detail})

    note("Database", db.IS_POSTGRES, "PostgreSQL answers" if db.IS_POSTGRES else "SQLite: records would not survive a new deployment")
    try:
        page = await city.call("GET", "/documents?limit=1", tries=2)
        note("City connection", True, f"{page.get('total')} bank documents readable at {city_settings()[0]}")
    except CityError as exc:
        note("City connection", False, f"{exc.code}: {exc.message or 'the city did not answer'}")
    cards = db.row("SELECT COUNT(*) AS c FROM rule_cards")["c"]
    note("Rule cards", cards > 0, f"{cards} bank documents prepared")
    began = time.time()
    answer = None if gateway.breaker_open() else await gateway.ask_json(
        "ready_check", "Return the JSON object asked for.", f"Set ok to true. ({int(began)})",
        {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}, max_tokens=100)
    note("Model", bool(answer), f"answered in {time.time() - began:.1f} s" if answer else
         "no answer: messages would be read by keyword rules and closing texts come from templates")
    left = await gateway.credit_left()
    note("Model credit", left is None or left > 0.5, "the provider reports no limit" if left is None else f"{left:.2f} USD left on the key")
    last = db.row("SELECT MAX(received) AS at FROM events")["at"]
    note("Events", True, f"last event received {int(time.time() - last)} s ago" if last else "no event received yet")
    return {"ok": all(c["ok"] for c in checks), "checks": checks}


class DrillSwitch(BaseModel):
    on: bool


def _drills_only_where_allowed() -> None:
    if not drills_allowed():
        raise HTTPException(409, "Drills are switched off for this city connection. They run freely on a local Test Runner; "
                                 "on any other city (the Evaluator) an admin must switch them on first.")


@router.post("/admin/drill/allow")
def allow_drills(body: DrillSwitch, _: dict = Depends(admin_only)) -> dict:
    """Allow or forbid drills on the city that is connected now. The choice is tied to that connection:
    switching to another city (the Evaluator) forbids them again until they are allowed there on purpose."""
    db.set_setting("drills_on_this_city", city_tag() if body.on else "")
    return {"ok": True, "drills_allowed": drills_allowed()}


class Drill(BaseModel):
    bank: str
    seconds: int = 30


@router.post("/admin/drill/outage")
def outage_drill(body: Drill, _: dict = Depends(admin_only)) -> dict:
    """Make one bank unreachable for a short while, so anyone can watch what the service does about it.

    The requests fail on our side with the error a down bank gives (`city/client.start_action`); nothing is sent to the
    city that would not be sent anyway. The drill ends by itself, and the kept requests are then delivered once.
    """
    if body.bank not in BANKS:
        raise HTTPException(400, "Choose one of the five banks.")
    _drills_only_where_allowed()
    seconds = start_drill(body.bank, body.seconds)
    failure(None, None, body.bank, "outage drill started", f"requests to {BANKS[body.bank]} fail for {int(seconds)} s, switched on from the admin panel",
            handled="each request is kept and sent again under its key; it is delivered once when the drill ends")
    return {"ok": True, "bank": body.bank, "seconds": int(seconds)}


class ModelDrill(BaseModel):
    seconds: int = 60


@router.post("/admin/drill/model")
def model_drill(body: ModelDrill, _: dict = Depends(admin_only)) -> dict:
    """Behave for a short while as if no model answered: messages are read by keyword rules, texts come from templates."""
    _drills_only_where_allowed()
    seconds = gateway.skip_for(body.seconds)
    failure(None, None, None, "model outage drill started", f"no model is called for {int(seconds)} s, switched on from the admin panel",
            handled="messages are read by keyword rules and closing texts come from fixed templates; the steps say so")
    return {"ok": True, "seconds": int(seconds)}


@router.post("/admin/restart")
async def restart(_: dict = Depends(admin_only)) -> dict:
    """Stop the process with a non-zero code; the host starts it again. Nothing is lost: see core/pipeline.recover."""
    asyncio.get_running_loop().call_later(0.5, os._exit, 1)
    return {"ok": True, "note": "Restarting. Events sent meanwhile are fetched from the city's inbox on start."}
