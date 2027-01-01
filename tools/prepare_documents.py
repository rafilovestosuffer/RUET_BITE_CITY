"""Turn the bank document library into rule cards, once, before any run.

Usage: python tools/prepare_documents.py [DOC_ID ...]
Reads data/documents (see fetch_documents.py), writes backend/prepared/rule_cards.json.
The same extractor runs inside the backend when a bank changes a rule during a run.
"""
import asyncio
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import DATA_DIR, PREPARED_DIR  # noqa: E402
from app.core.rulecards import extract_card  # noqa: E402
from app.core.files import pdf_to_text_or_images  # noqa: E402


async def main(only: list[str]) -> None:
    src = DATA_DIR / "documents"
    docs = json.loads((src / "_index.json").read_text(encoding="utf-8"))
    PREPARED_DIR.mkdir(parents=True, exist_ok=True)
    out_path = PREPARED_DIR / "rule_cards.json"
    cards = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    sem = asyncio.Semaphore(6)

    async def one(doc: dict) -> None:
        text, images = doc.get("body") or "", []
        if doc.get("attachment"):
            text, images = pdf_to_text_or_images((src / f"{doc['id']}.pdf").read_bytes())
        digest = hashlib.sha256((text or doc["id"]).encode()).hexdigest()[:16]
        if doc["id"] in cards and cards[doc["id"]].get("digest") == digest and not only:
            return
        async with sem:
            card = await extract_card(doc, text, images)
        if card is None:
            print("FAILED", doc["id"])
            return
        cards[doc["id"]] = {"digest": digest, "meta": {k: doc[k] for k in ("id", "issuer", "title", "issued", "effective", "replaces")},
                            "text": text[:6000], "card": card}
        print("ok", doc["id"], card.get("doc_type"), "freeze" if card["freeze"]["applies"] else "", "release" if card["release"]["applies"] else "")

    await asyncio.gather(*(one(d) for d in docs if not only or d["id"] in only))
    out_path.write_text(json.dumps(cards, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(cards), "cards written to", out_path)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
