"""Settings. Environment first; the city connection can be overridden from the admin panel."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.getenv("DATA_DIR", str(ROOT / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "goldenhour.db"
PREPARED_DIR = ROOT / "backend" / "prepared"  # rule cards built once from the bank documents

PORT = int(os.getenv("PORT", "9000"))
SESSION_SECRET = os.getenv("SESSION_SECRET", "dev-secret-change-me")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@goldenhour.local")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "change-me")

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
LLM_PRIMARY = os.getenv("LLM_PRIMARY", "google/gemini-3.5-flash-lite")
LLM_FALLBACK = os.getenv("LLM_FALLBACK", "anthropic/claude-haiku-5.5")
LLM_STRONG = os.getenv("LLM_STRONG", "google/gemini-3.8-flash")

BANKS = {
    "BCB": "Byte City Bank",
    "DOEL": "Doel Wallet",
    "NEON": "Neon Bank",
    "OHB": "Old Harbour Bank",
    "SKY": "Skyline Bank",
}
ACCOUNT_PREFIX = {"BC-": "BCB", "DW-": "DOEL", "NB-": "NEON", "OH-": "OHB", "SK-": "SKY"}


def bank_of_account(account_id: str) -> str | None:
    """The bank an account id belongs to, from its prefix."""
    for prefix, bank in ACCOUNT_PREFIX.items():
        if account_id.startswith(prefix):
            return bank
    return None


def env_city() -> tuple[str, str]:
    return os.getenv("CITY_URL", "http://localhost:12027").rstrip("/"), os.getenv("CITY_KEY", "")
