"""Delivery of actions: every request reaches its bank exactly once, whatever the bank or our own process does.

`engine.issue` writes an action to the `actions` table before it sends it, under a key that is also its
Idempotency-Key. This module finishes what that first attempt could not:

- `deliver`: an action the bank did not take (503, 504, network trouble), or that we never got to send (the process
  stopped between the write and the request), is sent again with its stored body under its stored key. The bank
  either starts it now or returns the action it already started, so it can never exist twice. One quick attempt per
  pass, a growing pause between passes, and no giving up while the run can still use the answer.
  Before each later attempt the request is checked against the facts of that minute (`engine.outdated`): if the bank certainly
  never took it and its rule was withdrawn or the money has moved on, it is taken back and the case decides again. A request
  that may have arrived is never replaced: only the same request under the same key is safe then.
- `reconcile`: an action that was started but whose result never reached its case (a lost or failed result event)
  is read from the city and applied.

Both are started by the housekeeper as their own tasks, so a bank that is down never delays the closing sweep.
"""
import logging
import time
from datetime import datetime

from ..city.client import NOT_ARRIVED, CityError, city
from ..config import bank_of_account
from ..store import db
from . import engine
from .records import city_now, failure, step

log = logging.getLogger("outbox")
OVER = ("CASE_CLOSED", "RUN_FINISHED", "RUN_NOT_FOUND")   # nothing can be delivered after these
GRACE_MINUTES = 2          # how long a result may be late (city minutes) before we go and read it,
GRACE_SECONDS = 20         # and never sooner than this in real time: on a fast test clock its event is still on its way
CLOSING_MINUTES = 9        # inside the closing sweep a late result is read after 1 city minute (10 s): there is no time to wait
KEPT_AFTER_CLOSE = ("undo:", "confirm:")   # keys of actions a closed case still needs: lifting its own freeze, confirming one under review
FIRST = {"REQUEST_FREEZE": 0, "CONFIRM_FREEZE": 0, "RELEASE_FREEZE": 1, "ESCALATE": 1, "WATCH_ACCOUNT": 3}
_running: set[str] = set()
_not_before: dict[str, float] = {}   # action key -> real time of its next attempt


def transient(exc: CityError) -> bool:
    """Worth another attempt: no answer at all, a busy signal, or any failure on the server's side."""
    return exc.status in (0, 429) or exc.status >= 500


def _spm(run_key: str) -> float:
    return (db.row("SELECT spm FROM runs WHERE run_key=?", (run_key,)) or {}).get("spm") or 9


def _bank(body: dict) -> str | None:
    return bank_of_account(body.get("account_id") or "")


def _what(row: dict, body: dict) -> str:
    amount = f"{body['amount']:,} Tk " if isinstance(body.get("amount"), int) else ""
    target = body.get("account_id") or body.get("freeze_id") or body.get("info") or ""
    return f"{row['type']} {amount}{('on ' if body.get('account_id') else '') + target}".strip()


async def deliver(run_key: str) -> list[str]:
    """Send every unsent action of a run again. Returns the cases whose action went through (to be advanced)."""
    if run_key in _running:
        return []
    _running.add(run_key)
    delivered: list[str] = []
    try:
        last_call = engine.minutes_left(run_key) <= 2.0
        rows = db.rows("SELECT idem, case_id, type, body FROM actions WHERE run_key=? AND status IN ('RETRY','PLANNED') AND created < ?",
                       (run_key, db.now() - 2))
        rows.sort(key=lambda r: FIRST.get(r["type"], 2))     # when several wait for a bank: what holds money first, watching last
        for row in rows:
            if time.time() < _not_before.get(row["idem"], 0) and not last_call:
                continue
            if await _attempt(run_key, row["case_id"], row["idem"], last_call):
                delivered.append(row["case_id"])
                bank = _bank(db.loads(row["body"], {}))
                for other in rows:          # the bank is back: whatever else waits for it goes out on the next pass, a freeze first
                    if bank and _bank(db.loads(other["body"], {})) == bank:
                        _not_before.pop(other["idem"], None)
    except Exception:  # noqa: BLE001 - delivery must never stop the housekeeper
        log.exception("deliver %s", run_key)
    finally:
        _running.discard(run_key)
    return list(dict.fromkeys(delivered))


async def _attempt(run_key: str, case_id: str, idem: str, last_call: bool) -> bool:
    async with engine.lock_for(run_key, case_id):      # never beside the engine's own first attempt
        row = db.row("SELECT * FROM actions WHERE idem=?", (idem,))
        if not row or row["status"] not in ("RETRY", "PLANNED"):
            return False
        stored = db.loads(row["body"], {})
        body = {k: v for k, v in stored.items() if k != "_key"}
        bank, what, failed = _bank(body), _what(row, body), row["tries"] or 0
        case = db.row("SELECT status FROM cases WHERE run_key=? AND case_id=?", (run_key, case_id))
        kept = str(stored.get("_key") or "").startswith(KEPT_AFTER_CLOSE) or (
            row["type"] in ("ASK_CALLER", "ESCALATE") and engine._under_review({"run_key": run_key, "case_id": case_id}))
        if case and case["status"] != "OPEN" and not kept:
            # the case was decided without this request (closed, or found to be no theft): it must not go out afterwards
            db.run("UPDATE actions SET status='FAILED', error='WITHDRAWN' WHERE idem=?", (idem,))
            _not_before.pop(idem, None)
            return False
        try:
            stale = await engine.outdated(run_key, case_id, body) if row["status"] == "RETRY" and row["error"] in NOT_ARRIVED else ""
            if stale == engine.RULE_BEING_READ and not last_call:
                _not_before[idem] = time.time() + 2
                return False
            if stale:
                db.run("UPDATE actions SET status='FAILED', error='WITHDRAWN' WHERE idem=?", (idem,))
                _not_before.pop(idem, None)
                failure(run_key, case_id, bank, "waiting request was out of date", f"{what} under {body.get('basis')}: {stale}",
                        handled="not sent; the case decided again on the facts of that minute")
                step(run_key, case_id, f"Withdrew {what} before it was sent again", stale,
                     reasons=[f"The bank was down and never took it ({row['error']}). In the meantime {stale}, so the request as written would be wrong.",
                              "The case is decided again now, with the rule in force and the money that is left."],
                     basis=body.get("basis"), banks=[bank] if bank else None, detail={"body": body})
                return True
            started = await city.start_action(engine._run_id(run_key), case_id, body, idem)
        except CityError as exc:
            if transient(exc) and exc.code not in OVER and not last_call:
                db.run("UPDATE actions SET status='RETRY', tries=tries+1, error=? WHERE idem=?", (engine.kept_error(row, exc), idem))
                _not_before[idem] = time.time() + _spm(run_key) * min(failed + 1, 3)   # 1, 2, then 3 city minutes
                return False
            db.run("UPDATE actions SET status='FAILED', tries=tries+1, error=? WHERE idem=?", (exc.code, idem))
            _not_before.pop(idem, None)
            if exc.code not in OVER:
                failure(run_key, case_id, bank, "request never delivered", f"{what}: {exc.code} after {failed + 1} attempts",
                        handled="given up; the case is closed with what was achieved and says so")
                step(run_key, case_id, f"{what} was never delivered", f"{exc.code} after {failed + 1} attempts",
                     reasons=["The bank did not take the request before the run ended." if transient(exc)
                              else f"The city refused it for good ({exc.message or exc.code}).",
                              "Every attempt used the same key, so no second request can exist."],
                     unsure=["whether the bank would have accepted it"], basis=body.get("basis"), banks=[bank] if bank else None)
            return False
        db.run("UPDATE actions SET status='SENT', action_id=?, ready_at=?, error=NULL WHERE idem=?",
               (started["action_id"], started.get("ready_at"), idem))
        _not_before.pop(idem, None)
        failure(run_key, case_id, bank, "bank did not answer" if failed else "request was not sent before a stop",
                f"{what}: {row['error'] or 'process stopped'}, {failed} failed attempt(s)",
                handled=f"sent again under the same key; delivered on attempt {failed + 1}, exactly once")
        step(run_key, case_id, f"{what} delivered on attempt {failed + 1}", "the bank has it exactly once",
             reasons=[f"Earlier attempts got no answer ({row['error']})." if failed else "The request was written but not sent when the service stopped.",
                      "The same request was sent again under the same key: had an earlier attempt reached the bank, "
                      "the bank would have returned that action instead of starting a second one."],
             evidence=body.get("evidence") or [], basis=body.get("basis"), banks=[bank] if bank else None, detail={"body": body})
        return True


async def reconcile(run_key: str) -> list[str]:
    """Read from the city every started action whose result is overdue, and apply it. Returns the cases to advance."""
    cases: list[str] = []
    try:
        now, run_id, spm = datetime.fromisoformat(city_now(run_key)), engine._run_id(run_key), _spm(run_key)
        closing = engine.minutes_left(run_key) <= CLOSING_MINUTES
        grace, grace_seconds, again = (1, 10, 1) if closing else (GRACE_MINUTES, GRACE_SECONDS, 3)
        for row in db.rows("SELECT * FROM actions WHERE run_key=? AND status='SENT' AND action_id IS NOT NULL AND ready_at IS NOT NULL", (run_key,)):
            try:
                late = (now - datetime.fromisoformat(row["ready_at"])).total_seconds() / 60
            except (TypeError, ValueError):
                continue
            key = "result:" + row["idem"]
            if late < grace or late * spm < grace_seconds or time.time() < _not_before.get(key, 0):
                continue
            _not_before[key] = time.time() + again * spm      # look again at most every 3 city minutes (every minute when closing)
            try:
                found = await city.action(run_id, row["action_id"])
            except CityError:
                continue
            if found.get("result") is None or db.row("SELECT status FROM actions WHERE idem=?", (row["idem"],))["status"] != "SENT":
                continue      # not finished at the bank yet, or its event was applied while we asked
            case_id = await engine.apply_result(run_key, row["action_id"], found["result"])
            failure(run_key, row["case_id"], None, "result event was not applied", f"{row['type']} {row['action_id']}, {late:.0f} city minutes late",
                    handled="result read from the city and applied to the case")
            if case_id:
                cases.append(case_id)
    except Exception:  # noqa: BLE001
        log.exception("reconcile %s", run_key)
    return list(dict.fromkeys(cases))
