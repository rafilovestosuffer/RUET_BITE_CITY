"""The audit trail and shared case storage. Every step is written when it happens, never rebuilt later."""
import time
from datetime import datetime, timedelta

from ..store import db

_clock: dict[str, tuple[datetime, float]] = {}


def note_city_time(run_key: str, at: str) -> None:
    try:
        _clock[run_key] = (datetime.fromisoformat(at), time.time())
    except ValueError:
        pass


def city_now(run_key: str) -> str:
    """Our best estimate of the city clock: the last event's time plus real time since, at the run's speed."""
    run = db.row("SELECT spm, starts_at FROM runs WHERE run_key=?", (run_key,)) or {}
    seen = _clock.get(run_key)
    if not seen:
        last = db.row("SELECT at, received FROM events WHERE run_key=? ORDER BY n DESC LIMIT 1", (run_key,))
        if not last:
            return run.get("starts_at") or datetime.now().astimezone().isoformat(timespec="seconds")
        seen = (datetime.fromisoformat(last["at"]), last["received"])
    spm = run.get("spm") or 9
    return (seen[0] + timedelta(seconds=(time.time() - seen[1]) * 60 / spm)).isoformat(timespec="seconds")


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
