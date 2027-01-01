"""The event API: the one route Byte City calls.

It checks the key, removes phone numbers, stores the event under its run and number, answers 200,
and only then lets the work start. A repeated event is stored once and still answered with 200.
"""
import hmac

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..city.client import city_settings
from ..core import pipeline
from ..privacy.redact import scrub

router = APIRouter()


@router.post("/events")
async def receive(request: Request) -> JSONResponse:
    _, key = city_settings()
    sent = request.headers.get("authorization", "").strip()
    if sent[:7].lower() == "bearer ":       # the word before the key may be written in any case
        sent = sent[7:].strip()
    if not key or not hmac.compare_digest(sent.encode("utf-8", "replace"), key.encode()):
        return JSONResponse({"error": "WRONG_KEY"}, status_code=401)
    try:
        event = scrub(await request.json())
    except ValueError:
        return JSONResponse({"error": "INVALID_JSON"}, status_code=400)
    if not isinstance(event, dict) or not isinstance(event.get("kind"), str):
        return JSONResponse({"error": "INVALID_BODY"}, status_code=400)
    if event["kind"] == "CONNECTION_CHECK":
        return JSONResponse({"ok": True})
    n = event.get("n")
    if not isinstance(event.get("run_id"), str) or not event["run_id"] or isinstance(n, bool) or not (isinstance(n, int) or (isinstance(n, str) and n.isdigit())):
        return JSONResponse({"error": "INVALID_BODY", "needs": "run_id (text) and n (a whole number)"}, status_code=400)   # nothing we could store
    event = pipeline.protect_codes(event)
    stored = pipeline.ingest(event)
    if stored:
        pipeline.spawn(pipeline.handle(*stored))
    return JSONResponse({"ok": True, "new": bool(stored)})
