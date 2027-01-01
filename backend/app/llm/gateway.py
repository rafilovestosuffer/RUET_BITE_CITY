"""The only module that talks to an LLM.

It routes to a cheap primary model with a fallback on another provider, asks for strict JSON,
meters every call against a case, and returns None on any failure so callers can fall back to
rules. The LLM gets no tools: it only turns text and page images into typed data.
"""
import base64
import hashlib
import json
import logging
import time
from typing import Any

import httpx

from ..config import LLM_FALLBACK, LLM_PRIMARY, OPENROUTER_API_KEY
from ..store import db

log = logging.getLogger("llm")
URL = "https://openrouter.ai/api/v1/chat/completions"
_http = httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=5.0))   # 15 s is more than a city minute; a slower answer is not worth waiting for
_cache: dict[str, Any] = {}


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
                   model: str | None = None, max_tokens: int = 700) -> dict | None:
    """One structured call. Returns the parsed object, or None when every model failed."""
    ctx = ctx or {}
    if not OPENROUTER_API_KEY:
        return None
    key = hashlib.sha256(json.dumps([purpose, system, user, model], sort_keys=True, default=str).encode()).hexdigest()
    if key in _cache:
        return _cache[key]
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
            r = await _http.post(URL, json=body, headers={"Authorization": f"Bearer {OPENROUTER_API_KEY}"})
            data = r.json()
            if r.status_code != 200 or "choices" not in data:
                raise ValueError(str(data.get("error", data))[:300])
            text = data["choices"][0]["message"]["content"] or ""
            parsed = json.loads(text[text.find("{"): text.rfind("}") + 1])
            _record(purpose, data.get("model", "?"), data.get("usage", {}), int((time.time() - started) * 1000), True, ctx)
            _cache[key] = parsed
            return parsed
        except Exception as exc:  # noqa: BLE001 - any failure means: use the no-LLM path
            log.warning("llm %s attempt %d failed: %s", purpose, attempt + 1, str(exc)[:200])
            if attempt == 0:
                body["models"] = [LLM_FALLBACK]
    _record(purpose, "none", {}, int((time.time() - started) * 1000), False, ctx)
    return None


def case_cost(run_key: str, case_id: str) -> float:
    found = db.row("SELECT COALESCE(SUM(cost),0) AS c FROM llm_calls WHERE run_key=? AND case_id=?", (run_key, case_id))
    return round(found["c"], 6) if found else 0.0
