"""The audit trail and shared case storage. Every step is written when it happens, never rebuilt later."""
import time
from datetime import datetime, timedelta

from ..store import db

_clock: dict[str, tuple[datetime, float]] = {}


def _spm(run_key: str) -> float:
    return (db.row("SELECT spm FROM runs WHERE run_key=?", (run_key,)) or {}).get("spm") or 9


def note_city_time(run_key: str, at: str, exact: bool = False) -> None:
    """Remember a reading of the city clock.

    An event's time can only move our clock forward. An event that is re-sent, or fetched from the inbox after a
    restart, carries the time it happened, which can be minutes old; letting it set the clock would move it back and
    make the closing sweep late. `exact` is for the city's own answer to "what time is it" (GET /runs/{run}).
    """
    try:
        seen = datetime.fromisoformat(at)
    except (TypeError, ValueError):
        return
    now, held = time.time(), _clock.get(run_key)
    if held and not exact and seen <= held[0] + timedelta(seconds=(now - held[1]) * 60 / _spm(run_key)):
        return
    _clock[run_key] = (seen, now)


def city_now(run_key: str) -> str:
    """Our best estimate of the city clock: the latest reading plus real time since, at the run's speed."""
    run = db.row("SELECT spm, starts_at FROM runs WHERE run_key=?", (run_key,)) or {}
    spm, now = run.get("spm") or 9, time.time()
    seen = _clock.get(run_key)
    if not seen:      # after a start: the stored event that puts the clock furthest ahead is the one that arrived on time
        readings = []
        for e in db.rows("SELECT at, received FROM events WHERE run_key=? ORDER BY n DESC LIMIT 40", (run_key,)):
            try:
                if e["at"] and (e["received"] or 0) > 1e9:
                    readings.append(datetime.fromisoformat(e["at"]) + timedelta(seconds=(now - e["received"]) * 60 / spm))
            except ValueError:
                continue
        if not readings:
            return run.get("starts_at") or datetime.now().astimezone().isoformat(timespec="seconds")
        seen = _clock[run_key] = (max(readings), now)
    return (seen[0] + timedelta(seconds=(now - seen[1]) * 60 / spm)).isoformat(timespec="seconds")


def step(run_key: str, case_id: str | None, what: str, result: str = "", *, reasons: list | None = None,
         evidence: list | None = None, basis: str | None = None, unsure: list | None = None, banks: list | None = None,
         actor: str = "system", message_id: str | None = None, detail: dict | None = None) -> int:
    return db.insert(
        "INSERT INTO case_steps (run_key, case_id, message_id, at_city, at_real, actor, step, result, reasons, evidence,"
        " basis, unsure, banks, detail) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_key, case_id, message_id, city_now(run_key), time.time(), actor, what, result, db.dumps(reasons or []),
         db.dumps(evidence or []), basis, db.dumps(unsure or []), db.dumps(sorted(set(banks or []))), db.dumps(detail or {})))


def failure(run_key: str | None, case_id: str | None, bank: str | None, what: str, detail: str, handled: str | None = None) -> None:
    """Record something that went wrong, and (in `handled`) what the service did about it."""
    db.insert("INSERT INTO failures (run_key, case_id, bank, what, detail, handled, at) VALUES (?,?,?,?,?,?,?)",
              (run_key, case_id, bank, what, detail[:500], handled, time.time()))


def load_case(run_key: str, case_id: str) -> dict | None:
    case = db.row("SELECT * FROM cases WHERE run_key=? AND case_id=?", (run_key, case_id))
    if case:
        case["state"] = db.loads(case["state"], {})
        case["banks"] = db.loads(case["banks"], [])
        case["linked"] = db.loads(case["linked"], [])
    return case


def save_case(case: dict) -> None:
    db.run("UPDATE cases SET kind=?, status=?, outcome=?, banks=?, stolen=?, frozen=?, escaped=?, confidence=?, urgent=?,"
           " unsure=?, headline=?, closed_at=?, state=?, linked=?, message_to_caller=?, report_to_bank=?"
           " WHERE run_key=? AND case_id=?",
           (case["kind"], case["status"], case.get("outcome"), db.dumps(sorted(set(case["banks"]))), case.get("stolen", 0),
            case.get("frozen", 0), case.get("escaped", 0), case.get("confidence"), case.get("urgent", 0), case.get("unsure", 0),
            case.get("headline"), case.get("closed_at"), db.dumps(case["state"]), db.dumps(case.get("linked", [])),
            case.get("message_to_caller"), case.get("report_to_bank"), case["run_key"], case["case_id"]))


def new_case(run_key: str, case_id: str, kind: str, bank: str, customer_id: str, state: dict, headline: str) -> dict:
    db.run("INSERT INTO cases (run_key, case_id, kind, bank, banks, customer_id, opened_at, state, headline)"
           " VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
           (run_key, case_id, kind, bank, db.dumps([bank]), customer_id, city_now(run_key), db.dumps(state), headline))
    return load_case(run_key, case_id)
