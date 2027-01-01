"""Search everything the service stores, and its log file, for phone numbers. Prints what it finds; exits 1 if any.

Usage: python tools/check_private_logs.py [path-to-log ...]
This is the check behind the "private logs" task: it reads every text column of every table.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.store import db  # noqa: E402

PHONE = re.compile(r"(?<![\w-])(?:\+?88)?0?1[3-9X][\dX]{2}[\s-]?[\dX]{3}[\s-]?[\dX]{3}(?!\d)")
SKIP = {"digest", "idem", "pw"}             # hashes and keys, not customer text
HEX = re.compile(r"\b[0-9a-f]{20,64}\b")     # a digest or token inside text is not a phone number
TABLES = ["events", "messages", "cases", "case_steps", "actions", "freezes", "failures", "llm_calls", "notices", "corrections", "run_lessons"]


def main() -> int:
    hits, cells = 0, 0
    for table in TABLES:
        for row in db.rows(f"SELECT * FROM {table}"):
            for column, value in row.items():
                if isinstance(value, str) and column not in SKIP:
                    cells += 1
                    for found in PHONE.findall(HEX.sub(" ", value)):
                        hits += 1
                        print(f"PHONE in {table}.{column} (value not shown)")
    for path in sys.argv[1:]:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        cells += 1
        for found in PHONE.findall(HEX.sub(" ", text)):
            hits += 1
            print(f"PHONE in {path} (value not shown)")
    print(f"searched {cells} text values in {len(TABLES)} tables and {len(sys.argv) - 1} log file(s): {hits} phone numbers found")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
