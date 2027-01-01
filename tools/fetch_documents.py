"""Download the whole bank document library (text and PDFs) into data/documents.

Usage: python tools/fetch_documents.py
The library is the same on the Test Runner and the Evaluator, so this is done once.
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.city.client import city  # noqa: E402
from app.config import DATA_DIR  # noqa: E402


async def main() -> None:
    out = DATA_DIR / "documents"
    out.mkdir(parents=True, exist_ok=True)
    docs = await city.documents()
    (out / "_index.json").write_text(json.dumps(docs, ensure_ascii=False, indent=1), encoding="utf-8")
    pdfs = 0
    for doc in docs:
        if doc.get("attachment"):
            target = out / f"{doc['id']}.pdf"
            if not target.exists():
                target.write_bytes(await city.document_file(doc["id"]))
            pdfs += 1
    issuers: dict[str, int] = {}
    for doc in docs:
        issuers[doc["issuer"]] = issuers.get(doc["issuer"], 0) + 1
    print(f"{len(docs)} documents, {pdfs} PDFs, by issuer: {issuers}")


if __name__ == "__main__":
    asyncio.run(main())
