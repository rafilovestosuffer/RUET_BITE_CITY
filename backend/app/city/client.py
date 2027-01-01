"""Typed client for the Byte City API.

One place knows the city's paths, its rate limit (10 requests a second per run) and its failure
codes. Reads are retried freely. Actions carry an Idempotency-Key, so a retry after a timeout
returns the first action instead of making a second one.
"""
import asyncio
import hashlib
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from ..config import bank_of_account, env_city
from ..privacy.redact import scrub
from ..store import db

MAX_PER_SECOND = 8  # the city allows 10; we stay below it

# Outage drill (admin panel): for a short while, action requests to one bank fail here, before they leave, with the
# same error a bank that is down gives. It lets anyone watch what the service does about it. It ends by itself and
# is forgotten on a restart.
DRILL_MAX_SECONDS = 90
_drill = {"bank": "", "until": 0.0}


def start_drill(bank: str, seconds: float) -> float:
    seconds = min(max(float(seconds), 5.0), DRILL_MAX_SECONDS)
    _drill.update(bank=bank, until=time.time() + seconds)
    return seconds


def drill_bank() -> str:
    return _drill["bank"] if time.time() < _drill["until"] else ""


def city_is_local() -> bool:
    """True when the city is a Test Runner on this machine. Drills are for those; on any other city (the Evaluator)
    they are refused unless the admin has switched them on for that connection."""
    host = (urlparse(city_settings()[0]).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1", "host.docker.internal") or host.endswith(".localhost")


def drills_allowed() -> bool:
    return city_is_local() or db.get_setting("drills_on_this_city") == city_tag()


NOT_ARRIVED = ("BANK_UNAVAILABLE", "SLOW_DOWN")     # answers that say the request did not happen (API.md section 8); any other failure leaves it open


class CityError(Exception):
    def __init__(self, status: int, code: str, message: str = "", body: dict | None = None):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message, self.body = status, code, message, body or {}


def city_settings() -> tuple[str, str]:
    """City address and key: the admin panel's values win over the environment."""
    env_url, env_key = env_city()
    url = db.get_setting("city_url") or env_url
    key = db.get_setting("city_key") or env_key
    return url.rstrip("/"), key


def city_tag() -> str:
    """One city server with one key. Run ids such as R-1 repeat across servers, so every run is stored under this tag."""
    url, key = city_settings()
    return hashlib.sha1(f"{url}|{key}".encode()).hexdigest()[:8]


class City:
    def __init__(self) -> None:
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=5.0))
        self._next_slot: dict[str, float] = {}      # per run: the city's limit is per run, so two runs never slow each other
        self._cache: dict[str, Any] = {}

    async def _wait_turn(self, path: str = "") -> None:
        """Keep to MAX_PER_SECOND requests for each run (the part of the path after /runs/); everything else shares one lane."""
        parts = path.split("?")[0].split("/")
        lane = parts[2] if len(parts) > 2 and parts[1] == "runs" else ""
        now = time.monotonic()
        slot = max(now, self._next_slot.get(lane, 0.0))
        self._next_slot[lane] = slot + 1.0 / MAX_PER_SECOND
        if slot > now:
            await asyncio.sleep(slot - now)

    async def call(self, method: str, path: str, *, json: dict | None = None, idem: str | None = None,
                   tries: int = 4, raw: bool = False) -> Any:
        url, key = city_settings()
        headers = {"Authorization": f"Bearer {key}"}
        if idem:
            headers["Idempotency-Key"] = idem
        last: Exception | None = None
        unclear = ""        # the first try that may have reached the other side: a later "the bank is down" does not undo it
        for attempt in range(tries):
            await self._wait_turn(path)
            try:
                r = await self._http.request(method, f"{url}/v1{path}", json=json, headers=headers)
            except httpx.HTTPError as exc:  # network trouble: outcome unknown, safe to retry with the same key
                last = CityError(0, "NETWORK", str(exc))
                unclear = unclear or "NETWORK"
                await asyncio.sleep(0.4 * (attempt + 1))
                continue
            if r.status_code < 300:
                return r.content if raw else scrub(r.json())
            try:
                body = r.json()
            except ValueError:
                body = {}
            err = CityError(r.status_code, body.get("error", "HTTP_ERROR"), body.get("message", ""), body)
            # a busy signal or any failure on the server's side (a gateway's 502 too) is worth another try
            retryable = (r.status_code == 429 or r.status_code >= 500) and (method == "GET" or idem is not None)
            if not retryable:
                raise err
            last = err
            if err.code not in NOT_ARRIVED:
                unclear = unclear or err.code
            await asyncio.sleep(0.25 if r.status_code == 429 else 0.5 * (attempt + 1))
        last = last or CityError(0, "UNKNOWN")
        if unclear and last.code in NOT_ARRIVED:
            last = CityError(last.status, unclear, last.message, last.body)
        raise last

    # ---- documents -------------------------------------------------------------------------
    async def documents(self, run_id: str | None = None) -> list[dict]:
        path = f"/runs/{run_id}/documents" if run_id else "/documents"
        found, offset = [], 0
        while True:
            page = await self.call("GET", f"{path}?limit=50&offset={offset}")
            found.extend(page["documents"])
            if not page.get("next"):
                return found
            offset += page["limit"]

    async def document_file(self, doc_id: str) -> bytes:
        return await self.call("GET", f"/documents/{doc_id}/file", raw=True)

    # ---- run -------------------------------------------------------------------------------
    async def start_run(self, problem: str, team_url: str, seconds_per_minute: int = 9) -> str:
        body = {"problem": problem, "team_url": team_url, "seconds_per_minute": seconds_per_minute}
        return (await self.call("POST", "/runs", json=body, tries=1))["run_id"]

    async def connect(self, run_id: str, bank: str, token: str) -> dict:
        return await self.call("POST", f"/runs/{run_id}/banks/{bank}/connect", json={"token": token}, idem=f"connect-{token}")

    async def run(self, run_id: str) -> dict:
        return await self.call("GET", f"/runs/{run_id}")

    async def inbox(self, run_id: str, after: int) -> list[dict]:
        return (await self.call("GET", f"/runs/{run_id}/inbox?after={after}"))["events"]

    async def file(self, run_id: str, file_id: str) -> bytes:
        return await self.call("GET", f"/runs/{run_id}/files/{file_id}", raw=True)

    # ---- look-ups (instant, no city time) ----------------------------------------------------
    async def transfer(self, run_id: str, ref: str) -> dict | None:
        key = f"{city_tag()}:{run_id}:tx:{ref}"
        if key in self._cache:
            return self._cache[key]
        try:
            found = await self.call("GET", f"/runs/{run_id}/transfers/{ref}")
        except CityError as exc:
            if exc.code == "TRANSFER_NOT_FOUND":
                return None
            raise
        self._cache[key] = found  # a transfer never changes
        return found

    async def account(self, run_id: str, account_id: str) -> dict | None:
        try:
            return await self.call("GET", f"/runs/{run_id}/accounts/{account_id}")
        except CityError as exc:
            if exc.code == "ACCOUNT_NOT_FOUND":
                return None
            raise

    async def account_transfers(self, run_id: str, account_id: str, since: str | None = None) -> list[dict]:
        query = f"?from={since.replace('+', '%2B')}" if since else ""
        try:
            return (await self.call("GET", f"/runs/{run_id}/accounts/{account_id}/transfers{query}"))["transfers"]
        except CityError as exc:
            if exc.code == "ACCOUNT_NOT_FOUND":
                return []
            raise

    async def freeze(self, run_id: str, freeze_id: str) -> dict | None:
        try:
            return await self.call("GET", f"/runs/{run_id}/freezes/{freeze_id}")
        except CityError as exc:
            if exc.code == "FREEZE_NOT_FOUND":
                return None
            raise

    async def action(self, run_id: str, action_id: str) -> dict:
        return await self.call("GET", f"/runs/{run_id}/actions/{action_id}")

    # ---- cases -----------------------------------------------------------------------------
    async def reply(self, run_id: str, message_id: str, text: str) -> dict:
        try:
            return await self.call("POST", f"/runs/{run_id}/messages/{message_id}/reply", json={"message": text},
                                   idem=f"reply-{run_id}-{message_id}")
        except CityError as exc:
            if exc.code == "KEY_REUSED":        # answered before a stop, in other words: the first answer stands
                return {}
            raise

    async def open_case(self, run_id: str, message_ids: list[str]) -> str:
        found = await self.call("POST", f"/runs/{run_id}/cases", json={"message_ids": message_ids},
                                idem=f"open-{run_id}-{message_ids[0]}")
        return found["case_id"]

    async def add_message(self, run_id: str, case_id: str, message_id: str) -> dict:
        return await self.call("POST", f"/runs/{run_id}/cases/{case_id}/messages", json={"message_id": message_id},
                               idem=f"add-{run_id}-{message_id}")

    async def start_action(self, run_id: str, case_id: str, body: dict, idem: str) -> dict:
        off = drill_bank()
        if off:
            held = db.row("SELECT bank FROM freezes WHERE freeze_id=? AND run_key LIKE ? ORDER BY updated DESC LIMIT 1",
                          (body["freeze_id"], f"{city_tag()}:{run_id}:%")) if body.get("freeze_id") else None   # freeze ids repeat across runs
            if off in (bank_of_account(body.get("account_id") or ""), (held or {}).get("bank")):
                raise CityError(503, "BANK_UNAVAILABLE", "outage drill: this bank is switched off for a moment from the admin panel")
        # two quick tries only: the caller holds the case meanwhile, and core/outbox.py keeps sending it until the bank answers
        return await self.call("POST", f"/runs/{run_id}/cases/{case_id}/actions", json=body, idem=idem, tries=2)

    async def close_case(self, run_id: str, case_id: str, outcome: str, message_to_caller: str,
                         report_to_bank: str, evidence: list[str]) -> dict:
        body = {"outcome": outcome, "message_to_caller": message_to_caller, "report_to_bank": report_to_bank,
                "evidence": evidence}
        return await self.call("POST", f"/runs/{run_id}/cases/{case_id}/close", json=body,
                               idem=f"close-{run_id}-{case_id}-{hashlib.sha1(repr(sorted(body.items())).encode()).hexdigest()[:10]}")


city = City()
