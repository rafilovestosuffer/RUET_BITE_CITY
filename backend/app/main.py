"""Golden Hour: one service between customers and the banks of Byte City."""
import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .api import events
from .auth import seed
from .core import pipeline
from .core.rules import load_prepared_cards
from .privacy.redact import mask_text
from .store import db


class _NoPhones(logging.Filter):
    """Last line of defence: no phone number reaches a log line."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask_text(str(record.getMessage()))
        record.args = ()
        return True


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
for handler in logging.getLogger().handlers:
    handler.addFilter(_NoPhones())
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init()
    seed()
    log.info("rule cards loaded: %s", load_prepared_cards())
    keeper = asyncio.create_task(pipeline.housekeeping())
    pipeline.spawn(pipeline.recover())
    yield
    keeper.cancel()


app = FastAPI(title="Golden Hour", lifespan=lifespan)
app.include_router(events.router)

try:  # the panels are added once they exist
    from .api import admin, portal
    app.include_router(admin.router)
    app.include_router(portal.router)
except ImportError:
    pass


@app.get("/health")
async def health() -> dict:
    """Public and minimal: the database answers, and how much work is waiting. No run or case details."""
    waiting = db.row("SELECT COUNT(*) AS c FROM events WHERE status IN ('new','working')")["c"]
    active = db.row("SELECT COUNT(*) AS c FROM runs WHERE status='RUNNING'")["c"]
    return {"ok": True, "database": "postgresql" if db.IS_POSTGRES else "sqlite", "active_runs": active, "events_waiting": waiting}


_static = Path(__file__).resolve().parents[2] / "frontend"
if _static.exists():
    app.mount("/assets", StaticFiles(directory=_static / "assets"), name="assets")

    @app.get("/{path:path}")
    async def spa(path: str):
        """A file of the front end, or the app's page. Never a file outside the front-end folder, whatever the path says
        (`..%2f.env` would otherwise leave it)."""
        target = (_static / path).resolve()
        inside = target.is_relative_to(_static)
        return FileResponse(target if path and inside and target.is_file() else _static / "index.html")
