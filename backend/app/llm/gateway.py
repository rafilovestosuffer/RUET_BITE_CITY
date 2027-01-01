"""The only module that talks to an LLM.

It routes to a cheap primary model with a fallback on another provider, asks for strict JSON,
meters every call against a case, and returns None on any failure so callers can fall back to
rules. The LLM gets no tools: it only turns text and page images into typed data.
"""
import asyncio
import base64
import hashlib
import json
import logging
import time
from datetime import datetime
from typing import Any

import httpx

from ..config import LLM_FALLBACK, LLM_PRIMARY, OPENROUTER_API_KEY
from ..core.records import city_now
from ..store import db

log = logging.getLogger("llm")
URL = "https://openrouter.ai/api/v1/chat/completions"
_http = httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0))   # 15 s is more than a city minute; a slower answer is not worth waiting for
_cache: dict[str, Any] = {}

# Circuit breaker: when the provider is down, every message would otherwise wait out two timeouts before the keyword
# reader takes over. After BREAK_AFTER calls in a row with no answer, the model is skipped for BREAK_FOR seconds.
BREAK_AFTER, BREAK_FOR, BUDGET = 3, 45.0, (12.0, 8.0)     # BUDGET: seconds for the first model, then for the fallback
_failed_in_a_row = 0
_skip_until = 0.0


def breaker_open() -> bool:
    return time.time() < _skip_until


def skip_for(seconds: float) -> float:
    """Model outage drill (admin panel): behave for a short while as if no model answered. Ends by itself."""
    global _skip_until
    seconds = min(max(float(seconds), 5.0), 120.0)
    _skip_until = time.time() + seconds
    return seconds


LAST_CALL_MINUTES = 1.5     # the run's last closing sweep (core/pipeline.housekeeping)


def _room(ctx: dict) -> float | None:
    """Real seconds left before the run's last closing sweep; None outside a running run.

    A call that started in good time must still not run into that sweep, so its budget is cut to the room that is left.
    """
    run = db.row("SELECT ends_at, spm, status FROM runs WHERE run_key=?", (ctx.get("run_key"),)) if ctx.get("run_key") else None
    if not run or run["status"] != "RUNNING" or not run["ends_at"]:
        return None
    try:
        left = (datetime.fromisoformat(run["ends_at"]) - datetime.fromisoformat(city_now(ctx["run_key"]))).total_seconds() / 60
    except ValueError:
        return None
    return (left - LAST_CALL_MINUTES) * (run["spm"] or 9)


def _note(answered: bool, purpose: str, ctx: dict) -> None:
    """Count calls without an answer; open the breaker, and put it on record, when there are too many in a row."""
    global _failed_in_a_row, _skip_until
    if answered:
        _failed_in_a_row = 0
        return
    _failed_in_a_row += 1
    if _failed_in_a_row >= BREAK_AFTER and not breaker_open():
        _skip_until = time.time() + BREAK_FOR
        log.warning("no model answered %d calls in a row: skipping the model for %d s", _failed_in_a_row, BREAK_FOR)
        db.insert("INSERT INTO failures (run_key, case_id, bank, what, detail, handled, at) VALUES (?,?,?,?,?,?,?)",
                  (ctx.get("run_key"), ctx.get("case_id"), None, "no model answered",
                   f"{_failed_in_a_row} calls in a row failed (last: {purpose})",
                   f"keyword reader and fixed texts are used; the model is tried again after {int(BREAK_FOR)} s", db.now()))


def image_part(png: bytes) -> dict:
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}}


def _record(purpose: str, model: str, usage: dict, ms: int, ok: bool, ctx: dict) -> None:
    db.insert(
        "INSERT INTO llm_calls (run_key, case_id, message_id, purpose, model, tokens_in, tokens_out, cost, ms, ok, at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (ctx.get("run_key"), ctx.get("case_id"), ctx.get("message_id"), purpose, model,
         usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0), float(usage.get("cost") or 0.0),
         ms, 1 if ok else 0, db.now()),
    )


async def ask_json(purpose: str, system: str, user: str | list, schema: dict, *, ctx: dict | None = None,
                   model: str | None = None, max_tokens: int = 700, budget: tuple[float, float] = BUDGET) -> dict | None:
    """One structured call. Returns the parsed object, or None when every model failed.

    `budget` is the time in seconds the first model, then the fallback, may take. The default suits a message; reading
    a whole bank document (a rule change) passes a longer one.
    """
    ctx = ctx or {}
    if not OPENROUTER_API_KEY:
        return None
    key = hashlib.sha256(json.dumps([purpose, system, user, model], sort_keys=True, default=str).encode()).hexdigest()
    if key in _cache:
        return _cache[key]
    room = _room(ctx)
    if breaker_open() or (room is not None and room < 2.0):
        # the provider is not answering, or the run's last sweep is seconds away: the caller uses rules and fixed texts
        _record(purpose, "skipped", {}, 0, False, ctx)
        return None
    if room is not None:
        budget = (max(1.0, min(budget[0], room * 0.6)), max(1.0, min(budget[1], room * 0.4)))
    body = {
        "models": [model or LLM_PRIMARY, LLM_FALLBACK] if (model or LLM_PRIMARY) != LLM_FALLBACK else [LLM_FALLBACK],
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_schema", "json_schema": {"name": purpose, "strict": True, "schema": schema}},
        "temperature": 0,
        "max_tokens": max_tokens,
    }
    started = time.time()
    for attempt in range(2):
        try:
            r = await asyncio.wait_for(_http.post(URL, json=body, headers={"Authorization": f"Bearer {OPENROUTER_API_KEY}"},
                                                  timeout=httpx.Timeout(budget[attempt], connect=5.0)), timeout=budget[attempt] + 1)
            data = r.json()
            if r.status_code != 200 or "choices" not in data:
                raise ValueError(str(data.get("error", data))[:300])
            text = data["choices"][0]["message"]["content"] or ""
            parsed = json.loads(text[text.find("{"): text.rfind("}") + 1])
            _record(purpose, data.get("model", "?"), data.get("usage", {}), int((time.time() - started) * 1000), True, ctx)
            _note(True, purpose, ctx)
            _cache[key] = parsed
            return parsed
        except Exception as exc:  # noqa: BLE001 - any failure means: use the no-LLM path
            log.warning("llm %s attempt %d failed: %s", purpose, attempt + 1, str(exc)[:200])
            if attempt == 0:
                body["models"] = [LLM_FALLBACK]
    _record(purpose, "none", {}, int((time.time() - started) * 1000), False, ctx)
    _note(False, purpose, ctx)
    return None


async def credit_left() -> float | None:
    """What is left on the provider key, in USD; None if it cannot be told (no key, no limit set, provider unreachable)."""
    if not OPENROUTER_API_KEY:
        return None
    try:
        r = await _http.get("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {OPENROUTER_API_KEY}"},
                            timeout=httpx.Timeout(8.0, connect=5.0))
        left = (r.json().get("data") or {}).get("limit_remaining")
        return round(float(left), 2) if left is not None else None
    except Exception:  # noqa: BLE001
        return None


def case_cost(run_key: str, case_id: str) -> float:
    found = db.row("SELECT COALESCE(SUM(cost),0) AS c FROM llm_calls WHERE run_key=? AND case_id=?", (run_key, case_id))
    return round(found["c"], 6) if found else 0.0
