"""Bank portal API, for each bank's fraud officers. The bank always comes from the signed-in user."""
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth import officer_only
from ..core.rules import in_force
from ..store import db
from .views import case_detail, case_rows

router = APIRouter(prefix="/api/portal")
REASON_CODES = ["HONEST_RECEIVER", "SHOULD_HAVE_FROZEN", "WRONG_AMOUNT", "WRONG_RULE", "NOT_A_THEFT", "OTHER"]


class Notice(BaseModel):
    title: str
    body: str


class Correction(BaseModel):
    run_key: str
    case_id: str
    step_id: int
    reason_code: str
    note: str


@router.get("/cases")
def cases(run: str | None = None, user: dict = Depends(officer_only)) -> list[dict]:
    return case_rows(run, bank=user["bank_id"])


@router.get("/cases/{run_key}/{case_id}")
def case(run_key: str, case_id: str, user: dict = Depends(officer_only)) -> dict:
    found = case_detail(run_key, case_id, bank=user["bank_id"])
    if not found:
        raise HTTPException(403, "This case does not involve your bank.")
    return found


@router.get("/freezes")
def freezes(run: str | None = None, user: dict = Depends(officer_only)) -> list[dict]:
    sql, args = "SELECT * FROM freezes WHERE bank=?", [user["bank_id"]]
    if run:
        sql, args = sql + " AND run_key=?", args + [run]
    return db.rows(sql + " ORDER BY updated DESC LIMIT 200", args)


@router.get("/notices")
def notices(user: dict = Depends(officer_only)) -> list[dict]:
    return db.rows("SELECT * FROM notices WHERE bank=? ORDER BY updated DESC", (user["bank_id"],))


@router.post("/notices")
def add_notice(body: Notice, user: dict = Depends(officer_only)) -> dict:
    new_id = db.insert("INSERT INTO notices (bank, title, body, updated, created_by) VALUES (?,?,?,?,?)",
                       (user["bank_id"], body.title.strip()[:120], body.body.strip()[:1500], time.time(), user["email"]))
    return {"id": new_id}


@router.put("/notices/{notice_id}")
def replace_notice(notice_id: int, body: Notice, user: dict = Depends(officer_only)) -> dict:
    changed = db.run("UPDATE notices SET title=?, body=?, updated=? WHERE id=? AND bank=?",
                     (body.title.strip()[:120], body.body.strip()[:1500], time.time(), notice_id, user["bank_id"]))
    if not changed:
        raise HTTPException(404, "No such notice at your bank.")
    return {"ok": True}


@router.delete("/notices/{notice_id}")
def remove_notice(notice_id: int, user: dict = Depends(officer_only)) -> dict:
    if not db.run("DELETE FROM notices WHERE id=? AND bank=?", (notice_id, user["bank_id"])):
        raise HTTPException(404, "No such notice at your bank.")
    return {"ok": True}


@router.get("/documents")
def documents(user: dict = Depends(officer_only)) -> list[dict]:
    """The bank's own documents in force today. Read only: documents are changed by the bank through the city, not here."""
    today = time.strftime("%Y-%m-%d")
    live = {d["doc_id"] for d in in_force(user["bank_id"], today) + in_force("CITY", today)}
    rows = db.rows("SELECT d.doc_id, d.issuer, d.title, d.effective, d.replaces, d.text, c.card FROM documents d JOIN rule_cards c USING (doc_id)"
                   " WHERE d.issuer IN (?, 'CITY') ORDER BY d.issuer, d.effective DESC", (user["bank_id"],))
    out = []
    for r in rows:
        card = db.loads(r["card"], {})
        used_for = [k for k in ("freeze", "confirm", "release", "channel") if (card.get(k) or {}).get("applies")] if r["issuer"] != "CITY" else []
        out.append({"doc_id": r["doc_id"], "issuer": r["issuer"], "title": r["title"], "effective": r["effective"], "replaces": r["replaces"],
                    "in_force": r["doc_id"] in live, "summary": card.get("summary", ""), "doc_type": card.get("doc_type"),
                    "used_for": used_for or ["answering questions only"], "text": r["text"] or "(scanned document: see the summary)"})
    return out


@router.get("/corrections")
def corrections(user: dict = Depends(officer_only)) -> dict:
    return {"reason_codes": REASON_CODES, "items": db.rows("SELECT * FROM corrections WHERE bank=? ORDER BY id DESC LIMIT 100", (user["bank_id"],))}


@router.post("/corrections")
def add_correction(body: Correction, user: dict = Depends(officer_only)) -> dict:
    """An officer marks a decision as wrong and says why. The next similar case at this bank uses it."""
    if body.reason_code not in REASON_CODES or len(body.note.strip()) < 5:
        raise HTTPException(400, "Pick a reason code and write a short note.")
    s = db.row("SELECT * FROM case_steps WHERE id=? AND run_key=? AND case_id=?", (body.step_id, body.run_key, body.case_id))
    if not s or user["bank_id"] not in db.loads(s["banks"], []):
        raise HTTPException(403, "You can only correct steps that concern your bank.")
    pattern = db.loads(s["detail"], {}).get("pattern")
    if not pattern:
        raise HTTPException(400, "Only a decision about an account can be corrected.")
    new_id = db.insert("INSERT INTO corrections (bank, run_key, case_id, step_id, decision, pattern, reason_code, note, officer, at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (user["bank_id"], body.run_key, body.case_id, body.step_id, pattern.split("|")[0], pattern, body.reason_code,
                        body.note.strip()[:500], user["email"], time.time()))
    return {"id": new_id, "pattern": pattern}
