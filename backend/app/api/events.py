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
    sent = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not key or not hmac.compare_digest(sent, key):
        return JSONResponse({"error": "WRONG_KEY"}, status_code=401)
    try:
        event = scrub(await request.json())
    except ValueError:
        return JSONResponse({"error": "INVALID_JSON"}, status_code=400)
    if not isinstance(event, dict) or "kind" not in event:
        return JSONResponse({"error": "INVALID_BODY"}, status_code=400)
    if event["kind"] == "CONNECTION_CHECK":
        return JSONResponse({"ok": True})
    event = pipeline.protect_codes(event)
    stored = pipeline.ingest(event)
    if stored:
        pipeline.spawn(pipeline.handle(*stored))
    return JSONResponse({"ok": True, "new": bool(stored)})
