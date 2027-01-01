"""Admin panel API, for the company that runs the service."""
import asyncio
import os
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth import admin_only, check_password, current_user, hash_password, make_token, officer_only
from ..city.client import CityError, city, city_settings
from ..config import BANKS
from ..core.engine import minutes_left
from ..core.records import city_now
from ..store import db
from .views import case_detail, case_rows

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
    found = db.rows("SELECT run_key, run_id, status, starts_at, ends_at, spm, last_n, first_seen FROM runs ORDER BY first_seen DESC LIMIT 30")
    for r in found:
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
    cost = db.row(f"SELECT COALESCE(SUM(cost),0) AS c, COUNT(*) AS n FROM llm_calls {where}", args)
    events = db.row(f"SELECT COUNT(*) AS c, SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) AS errors, SUM(CASE WHEN status IN ('new','working') THEN 1 ELSE 0 END) AS waiting FROM events {where}", args)
    url, key = city_settings()
    return {"banks": banks, "totals": totals, "llm": {"cost": round(cost["c"], 5), "calls": cost["n"]}, "events": events,
            "city": {"url": url, "key_set": bool(key)}}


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
    return {"url": url, "key_set": bool(key), "key_hint": ""}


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


@router.post("/admin/restart")
async def restart(_: dict = Depends(admin_only)) -> dict:
    """Stop the process with a non-zero code; the host starts it again. Nothing is lost: see core/pipeline.recover."""
    asyncio.get_running_loop().call_later(0.5, os._exit, 1)
    return {"ok": True, "note": "Restarting. Events sent meanwhile are fetched from the city's inbox on start."}
