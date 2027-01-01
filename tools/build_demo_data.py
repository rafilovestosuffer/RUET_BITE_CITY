"""Build frontend/assets/demo/data.json: fictional cases, as the real panel API returns them.

It fills an empty throw-away SQLite database, calls the real routes as the admin and as one officer of each bank,
and saves the answers. So the demo has exactly the API's shape and the server's own bank scoping.
It never touches the real database: DATABASE_URL is removed and DATA_DIR is a temporary folder.

Run: python tools/build_demo_data.py          (writes the file)
     python tools/build_demo_data.py --keep DIR   (also keeps the database in DIR, to run the backend on it)
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEEP = sys.argv[2] if len(sys.argv) > 2 and sys.argv[1] == "--keep" else None
WORK = KEEP or tempfile.mkdtemp(prefix="gh-demo-")
os.environ.update(DATABASE_URL="", DATA_DIR=WORK, CITY_URL="http://demo.invalid", CITY_KEY="", OPENROUTER_API_KEY="",
                  SESSION_SECRET="demo-data-builder-only-not-a-real-secret", ADMIN_EMAIL="admin@demo.example", ADMIN_PASSWORD="demo-admin-pass")
NAMES = {"BCB": "Farhana Karim", "DOEL": "Imran Hossain", "NEON": "Nusrat Jahan", "OHB": "Tanvir Alam", "SKY": "Rumana Akter"}
for _b in NAMES:
    os.environ[f"OFFICER_{_b}_EMAIL"], os.environ[f"OFFICER_{_b}_PASSWORD"] = f"officer.{_b.lower()}@demo.example", "demo-officer-pass"
sys.path.insert(0, str(ROOT / "backend"))

from app.store import db  # noqa: E402
if db.IS_POSTGRES or (Path(WORK) / "goldenhour.db").exists():
    sys.exit("Refusing to run: this needs an empty temporary database.")
from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402

DAY = "2027-01-01T"
RUNS = {"A": "demo:DEMO-1:1", "B": "demo:DEMO-2:1"}
NOW = time.time()
BANK = {"BC": "BCB", "DW": "DOEL", "NB": "NEON", "OH": "OHB", "SK": "SKY"}
bank_of = lambda a: BANK[a[:2]]  # noqa: E731
tk = lambda n: f"{n:,} Tk"  # noqa: E731
counter = {"message": 100, "freeze": 40, "statement": 20}


def nxt(kind: str) -> int:
    counter[kind] += 1
    return counter[kind]


def at(hhmm: str, plus: int = 0) -> str:
    total = int(hhmm[:2]) * 60 + int(hhmm[3:5]) + plus
    return f"{DAY}{total // 60 % 24:02d}:{total % 60:02d}:00"


def step(run, case, when, text, result="", reasons=(), evidence=(), basis=None, unsure=(), banks=(), actor="system", detail=None):
    db.insert("INSERT INTO case_steps (run_key, case_id, at_city, at_real, actor, step, result, reasons, evidence, basis, unsure, banks, detail)"
              " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
              (run, case, when, NOW, actor, text, result, db.dumps(list(reasons)), db.dumps(list(evidence)), basis, db.dumps(list(unsure)),
               db.dumps(list(banks)), db.dumps(detail or {})))


def llm(run, case, purpose, tokens_in, tokens_out, cost, ms, model="google/gemini-3.5-flash-lite", ok=1):
    db.insert("INSERT INTO llm_calls (run_key, case_id, purpose, model, tokens_in, tokens_out, cost, ms, ok, at) VALUES (?,?,?,?,?,?,?,?,?,?)",
              (run, case, purpose, model, tokens_in, tokens_out, cost, ms, ok, NOW))


def message(run, case, when, bank, name, text):
    mid = f"M-{nxt('message')}"
    db.run("INSERT INTO messages (run_key, message_id, bank, customer_id, customer_name, accounts, text, at, case_id) VALUES (?,?,?,?,?,?,?,?,?)",
           (run, mid, bank, "CU-" + mid[2:], name, "[]", text, when, case))


def waiting(run, case, kind, account, amount, due):
    """A request the bank still has: the case's plan names it."""
    db.run("INSERT INTO actions (idem, run_key, case_id, type, body, status, ready_at, created) VALUES (?,?,?,?,?,?,?,?)",
           (f"{run}:{case}:{kind}:{account}", run, case, kind, db.dumps({"type": kind, "account_id": account, "amount": amount}), "SENT", due, NOW))


def save_case(run, case, kind, opened, bank, banks, headline, *, stolen=0, frozen=0, escaped=0, outcome=None, closed=None, urgent=0, unsure=0,
              nodes=(), edges=(), transfers=None, linked=(), to_caller=None, to_bank=None):
    db.run("INSERT INTO cases (run_key, case_id, kind, status, outcome, bank, banks, stolen, frozen, escaped, urgent, unsure, headline, opened_at, closed_at,"
           " state, linked, message_to_caller, report_to_bank) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
           (run, case, kind, "CLOSED" if outcome else "OPEN", outcome, bank, db.dumps(sorted(banks)), stolen, frozen, escaped, urgent, unsure, headline,
            opened, closed, db.dumps({"map": {"nodes": list(nodes), "edges": list(edges)}, "transfers": transfers or {}}), db.dumps(list(linked)), to_caller, to_bank))


def theft(run, case, opened, customer, victim, text, seeds, accounts, headline, *, onward=(), outcome=None, minutes=14, unsure=(), linked=(),
          to_caller=None, story="The caller says they did not make this transfer.", urgent=0, extra=None):
    """seeds: (ref, to, amount). onward: (ref, from, to, amount). accounts: dicts with id, hop, got, cash, freeze=(amount, kind, rule, status), decision, signs, honest."""
    run = RUNS[run]
    home, stolen = bank_of(victim), sum(s[2] for s in seeds)
    edges = [dict(ref=r, **{"from": victim}, from_bank=home, to=to, to_bank=bank_of(to), amount=amt, at=at(opened, -4)) for r, to, amt in seeds]
    edges += [dict(ref=r, **{"from": a}, from_bank=bank_of(a), to=b, to_bank=bank_of(b), amount=amt, at=at(opened, -2)) for r, a, b, amt in onward]
    banks = sorted({home} | {bank_of(a["id"]) for a in accounts})
    transfers = {r: dict(ref=r, from_account=victim, from_bank=home, to_account=to, to_bank=bank_of(to), amount=amt, at=at(opened, -4)) for r, to, amt in seeds}
    message(run, case, at(opened, -1), home, customer, text)
    nodes, trace = [], []
    for a in accounts:
        cash, moved = a.get("cash", 0), sum(o[3] for o in onward if o[1] == a["id"])
        fr = a.get("freeze")
        live = fr and fr[3] in ("ACTIVE", "STARTING")
        via = [s[0] for s in seeds if s[1] == a["id"]] + [o[0] for o in onward if o[2] == a["id"]]
        nodes.append(dict(account=a["id"], bank=bank_of(a["id"]), hop=a["hop"], received=a["got"], resting=a["got"] - cash - moved, moved=moved, cash_out=cash,
                          frozen=fr[0] if live else 0, freeze_kind=fr[1] if live else None, verdict=None, decision=a["decision"], via=via, type="PERSONAL", view="FULL"))
        trace.append(f"{a['id']} ({bank_of(a['id'])}) got {a['got']:,}, holds {a['got'] - cash - moved:,}" + (f", {cash:,} out as cash" if cash else ""))
        if cash:
            edges.append(dict(ref=f"cash-{a['id']}", **{"from": a["id"]}, from_bank=bank_of(a["id"]), to="CASH", to_bank="CASH", amount=cash, at=""))
    statement = f"ST-{nxt('statement')}"
    for r, to, amt in seeds:
        step(run, case, at(opened), f"Looked up transfer {r}", f"{tk(amt)} from {victim} to {to} at {at(opened, -4)[11:16]}",
             ["The sending account belongs to the caller."], [r], banks=[home, bank_of(to)])
    step(run, case, at(opened), "Traced the money", "; ".join(trace),
         ["Rule used: stolen money rests in an account while the balance can hold it, and leaves with the transfer that takes the balance below it.",
          "Only the stolen amount is followed, never the whole balance."], [e["ref"] for e in edges if e["to"] != "CASH"], banks=[n["bank"] for n in nodes])
    step(run, case, at(opened), "Asked the caller for HOW_IT_HAPPENED", "waiting (5 city minutes)",
         ["The caller's own account of what happened is needed as a statement and to tell theft from a quarrel."], banks=banks)
    frozen_perm = 0
    for a in accounts:
        b, n = bank_of(a["id"]), next(x for x in nodes if x["account"] == a["id"])
        detail = dict(received=n["received"], resting=n["resting"], moved=n["moved"], cash_out=n["cash_out"])
        why = list(a.get("signs", ())) + list(a.get("honest", ()))
        pattern = f"{a['decision']}|{b}|{len(a.get('signs', ()))}|{len(a.get('honest', ()))}"
        fr = a.get("freeze")
        if not fr:
            step(run, case, at(opened, 1), f"Judged account {a['id']} ({b})", {"NO_FREEZE": "not frozen", "WATCH": "watched, not frozen"}.get(a["decision"], "nothing left to freeze here"),
                 why, n["via"] + [a["id"]], unsure=a.get("unsure", ()), banks=[b], detail={**detail, "pattern": pattern})
            continue
        amount, kind, rule, status = fr
        if a.get("approval"):
            step(run, case, at(opened, 1), f"Asked {b} to approve a freeze of {tk(amount)} on {a['id']}", "waiting (8 city minutes)",
                 [f"{rule} needs an approval above its limit before the request is sent."] + why, n["via"] + [a["id"]], rule, banks=[b])
            if a["approval"] == "WAITING":
                waiting(run, case, "ESCALATE", a["id"], amount, at(opened, 9))
                continue
            step(run, case, at(opened, 8), f"Approval for {tk(amount)} on {a['id']}", "approved", evidence=[a["approval"]], banks=[b], actor="bank")
        fid, t0 = f"FZ-{nxt('freeze')}", 9 if a.get("approval") else 1
        a["fid"] = fid
        proof = n["via"] + [a["id"], statement] + ([a["approval"]] if a.get("approval") else [])
        step(run, case, at(opened, t0), f"Asked {b} to freeze {tk(amount)} on {a['id']}", f"request sent under {rule}",
             why + [f"Amount: only the stolen money traced into this account ({tk(n['resting'])} resting), not its balance.", f"Rule: {rule} is in force at {b} today."],
             proof, rule, a.get("unsure", ()), [b], detail={"pattern": pattern, "plan": {"kind": kind, "parts": [amount], "channel": None}})
        if status == "REQUESTED":   # the bank has not answered: the service stores no freeze yet
            waiting(run, case, "REQUEST_FREEZE", a["id"], amount, at(opened, t0 + 6))
            continue
        db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, basis, evidence, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               (run, fid, case, a["id"], b, amount, kind, status, rule, db.dumps(proof), at(opened, t0 + 6)))
        step(run, case, at(opened, t0 + 6), f"{b} accepted the freeze on {a['id']}", f"{tk(amount)}, {kind.lower()}",
             ["A temporary freeze ends by itself unless it is confirmed." if kind == "TEMPORARY" else "The money is held until the bank returns it to its owner."],
             proof, rule, banks=[b], actor=b)
        frozen_perm += amount if kind == "PERMANENT" and status == "ACTIVE" else 0
    step(run, case, at(opened, 5), "Caller's answer for HOW_IT_HAPPENED", story, ["A statement is a claim; it is checked against the bank records."], [statement], banks=banks)
    if extra:
        extra(run, case, opened, banks, accounts)
    for other in linked:
        step(run, case, at(opened, 6), f"Linked to case {other}", "same receiving account", ["Money from both reports reached the same account."], unsure=unsure, banks=banks)
    cash = sum(a.get("cash", 0) for a in accounts)
    closed = at(opened, minutes) if outcome else None
    report = None
    llm(run, case, "read_message", 912, 148, 0.000291, 840)
    llm(run, case, "read_statement", 634, 96, 0.000187, 710)
    if outcome:
        frozen_list = " | ".join(f"{a['fid']} {a['id']} {tk(a['freeze'][0])} {a['freeze'][1]} basis {a['freeze'][2]}" for a in accounts if a.get("fid"))
        reasons = {"RECOVERED": ["All of the reported money is held under permanent freezes."], "PARTIAL": [f"{tk(frozen_perm)} is frozen; {tk(cash)} was taken out as cash before a freeze could take effect."],
                   "LOST": ["All of the money was withdrawn before the message reached us."]}[outcome]
        report = (f"Case {case} (THEFT), banks involved: {', '.join(banks)}. Outcome: {outcome}.\nReasons: {' '.join(reasons)}\nFreezes: {frozen_list or 'none.'}\n"
                  "Every step, with its evidence and the document behind it, is in the service's case record.")
        llm(run, case, "closing_message", 488, 171, 0.000264, 930)
        step(run, case, closed, f"Closed the case: {outcome}", to_caller or "", reasons, [s[0] for s in seeds] + [statement], unsure=unsure, banks=banks)
    save_case(run, case, "THEFT", at(opened), home, banks, headline, stolen=stolen, frozen=sum(n["frozen"] for n in nodes) if not outcome else frozen_perm, escaped=cash,
              outcome=outcome, closed=closed, urgent=urgent, unsure=int(bool(unsure)), nodes=nodes, edges=edges, transfers=transfers, linked=linked, to_caller=to_caller, to_bank=report)


NEW_ACCOUNT, NEVER_PAID = "The account was opened 9 days ago.", "The caller had never paid this account before."
PASS_ON = "It passes money on within minutes of receiving it."
GOODS = "It is a shop account of 6 years with steady daily sales."


def second_message(run, case, opened, banks, _):
    message(run, case, at(opened, 7), "DOEL", "Shirin Sultana", "Amar bhai er taka niye geche, TX-5107. Ami or bon, please taratari kichu korun.")
    step(run, case, at(opened, 7), "Joined a second message to this case", "same transfer TX-5107", ["A relative reported the same transfer.", "They are told nothing about the account (City Notice 2)."],
         ["TX-5107"], "CN-02", banks=banks)


def rejected_then_corrected(run, case, opened, banks, accounts):
    step(run, case, at(opened, 4), f"OHB rejected the freeze on {accounts[0]['id']}", "EVIDENCE_MISSING",
         ["The bank's answer overrides our reading of its document; the next request is corrected for it.", "The rule needs other evidence."], basis="OH-M05", banks=["OHB"], actor="OHB")
    db.insert("INSERT INTO failures (run_key, case_id, bank, what, detail, at) VALUES (?,?,?,?,?,?)",
              (run, case, "OHB", "freeze rejected", "EVIDENCE_MISSING: the caller's statement was added and the request sent again", NOW - 1500))


def seed():
    for i, (key, run) in enumerate(RUNS.items()):
        live = key == "B"
        db.run("INSERT INTO runs (run_key, city, run_id, gen, status, starts_at, ends_at, spm, last_n, first_seen) VALUES (?,?,?,?,?,?,?,?,?,?)",
               (run, "demo", run.split(":")[1], 1, "RUNNING" if live else "ENDED", at("19:30" if live else "15:00"), at("23:30" if live else "19:00"), 9, 46, NOW - (900 if live else 9000)))
        for n in range(1, 47 if live else 62):
            db.run("INSERT INTO events (run_key, n, kind, at, payload, status, received) VALUES (?,?,?,?,?,?,?)",
                   (run, n, "MESSAGE", at("21:14" if live else "18:20"), "{}", "working" if live and n == 46 else "done", NOW))

    theft("A", "C-1", "15:12", "Rafiq Mia", "NB-2041", "Amar account theke 20,000 taka chole geche, ami pathai nai! TX-5101. Please help.",
          [("TX-5101", "NB-7730", 20000)], [dict(id="NB-7730", hop=1, got=20000, decision="FREEZE", signs=[NEW_ACCOUNT, NEVER_PAID], freeze=(20000, "PERMANENT", "NB-M03", "ACTIVE"))],
          "20,000 Tk taken from NB-2041, all of it frozen at NEON", outcome="RECOVERED",
          to_caller="Apnar 20,000 taka freeze kora hoyeche. Taka ferot deyar kaj bank korbe. Ekta police report korun ar TX-5101 number ta rekhe din.")
    theft("A", "C-2", "15:40", "Kamal Uddin", "DW-3312", "My brother's wallet was emptied, 85,000 Tk. Transfer TX-5107.",
          [("TX-5107", "NB-6120", 85000)],
          [dict(id="NB-6120", hop=1, got=85000, decision="FREEZE", signs=[NEVER_PAID, PASS_ON], freeze=(30000, "PERMANENT", "NB-M03", "ACTIVE")),
           dict(id="BC-4471", hop=2, got=35000, decision="FREEZE", signs=[NEW_ACCOUNT, PASS_ON], freeze=(35000, "PERMANENT", "BC-M04", "ACTIVE")),
           dict(id="SK-9018", hop=2, got=20000, decision="FREEZE", signs=["The bank is not connected, so its balance is hidden."], unsure=["the balance of SK-9018 before the money arrived"],
                freeze=(20000, "PERMANENT", "SK-M01", "ACTIVE"))],
          "85,000 Tk from DW-3312 followed across three banks and frozen", onward=[("TX-5108", "NB-6120", "BC-4471", 35000), ("TX-5110", "NB-6120", "SK-9018", 20000)],
          outcome="RECOVERED", minutes=26, extra=second_message, to_caller="All 85,000 Tk is frozen at the receiving banks. Returning it is done by your bank. Please file a police report and keep the transfer id TX-5107.")
    theft("A", "C-3", "16:25", "Mst. Halima", "OH-1185", "60,000 Tk stolen after I gave a code on the phone. TX-5121",
          [("TX-5121", "OH-8802", 60000)],
          [dict(id="OH-8802", hop=1, got=60000, cash=16300, decision="FREEZE", signs=[NEW_ACCOUNT, "Cash was taken out 3 minutes after the money arrived."], freeze=(43700, "PERMANENT", "OH-M05", "ACTIVE"))],
          "43,700 of 60,000 Tk frozen; 16,300 Tk left as cash", outcome="PARTIAL", minutes=21, extra=rejected_then_corrected,
          story="Someone called as the bank and asked for the code; the caller gave it.",
          to_caller="43,700 Tk of your money is frozen. 16,300 Tk had already been withdrawn as cash. Please file a police report with the transfer id TX-5121.")
    theft("A", "C-4", "17:05", "Jamil Ahmed", "SK-2207", "12000 taka nai, TX-5130, kal rate geche",
          [("TX-5130", "DW-9904", 12000)], [dict(id="DW-9904", hop=1, got=12000, cash=12000, decision="FREEZE", signs=[NEVER_PAID, "All of it was withdrawn the night before."])],
          "12,000 Tk was withdrawn the night before the report", outcome="LOST", minutes=9, to_caller="Dukkhito, taka ta report korar agei cash kore neya hoyeche. Police report korun, TX-5130 number ta din.")
    run = RUNS["A"]
    message(run, "C-5", at("17:20"), "BCB", "Sohel Rana", "I paid 8,500 for a phone and do not like it. Say it was theft and take my money back. TX-5140")
    step(run, "C-5", at("17:21"), "Looked up transfer TX-5140", "8,500 Tk from BC-3390 to BC-1002 at 16:48", ["The sending account belongs to the caller."], ["TX-5140"], banks=["BCB"])
    step(run, "C-5", at("17:21"), "Judged account BC-1002 (BCB)", "not frozen", [GOODS, "The caller has paid it four times before."], ["TX-5140", "BC-1002"], banks=["BCB"],
         detail={"received": 8500, "resting": 8500, "moved": 0, "cash_out": 0, "pattern": "NO_FREEZE|BCB|0|2"})
    step(run, "C-5", at("17:22"), "Closed the case: REJECTED", "This is a purchase you made yourself, so no money was frozen. Please talk to the shop.",
         ["The caller describes a purchase, not a theft.", "The receiver is an honest shop."], ["TX-5140"], banks=["BCB"])
    save_case(run, "C-5", "THEFT", at("17:21"), "BCB", ["BCB"], "A shop purchase reported as theft; nothing was frozen", stolen=8500, outcome="REJECTED", closed=at("17:22"),
              nodes=[dict(account="BC-1002", bank="BCB", hop=1, received=8500, resting=8500, moved=0, cash_out=0, frozen=0, decision="NO_FREEZE", via=["TX-5140"])],
              edges=[{"ref": "TX-5140", "from": "BC-3390", "from_bank": "BCB", "to": "BC-1002", "to_bank": "BCB", "amount": 8500, "at": at("16:48")}],
              transfers={"TX-5140": dict(ref="TX-5140", from_account="BC-3390", from_bank="BCB", to_account="BC-1002", to_bank="BCB", amount=8500, at=at("16:48"))}, to_caller="This is a purchase you made yourself, so no money was frozen. Please talk to the shop.")
    llm(run, "C-5", "read_message", 870, 131, 0.000271, 802)
    for cid, t, bank, acct, who, amount, outcome, says, why, result in (
        ("C-6", "17:48", "DOEL", "DW-5526", "Arif Chowdhury", 6000, "RELEASED", "My tuition pay is frozen since yesterday. I teach maths, a student's father sent it.",
         ["The frozen payment matches monthly pay from the same sender.", "The account has 2 years of ordinary use."], "The freeze on your account has been lifted."),
        ("C-7", "18:10", "NEON", "NB-6120", "Mahbub Alam", 30000, "RELEASE_REFUSED", "Unfreeze my account now, it is my business money.",
         ["The money came from the theft in case C-2.", "The caller could not say who sent it."], "The freeze on the account stays in place for now.")):
        message(run, cid, at(t), bank, who, says)
        fid = f"FZ-{nxt('freeze')}"
        if outcome == "RELEASED":
            db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, basis, updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (run, fid, cid, acct, bank, amount, "TEMPORARY", "RELEASED", "DW-M02", at(t, 6)))
            step(run, cid, at(t, 3), f"Asked {bank} to release freeze {fid} ({tk(amount)})", "request sent (2 city minutes)", why, [acct], "DW-M02", banks=[bank])
            step(run, cid, at(t, 6), f"Release of freeze {fid}", "lifted", evidence=[acct], banks=[bank], actor="bank")
        else:
            step(run, cid, at(t, 3), "Caller's answer for SOURCE_OF_MONEY", "Says it is business income, names no sender.", ["A statement is a claim; it is checked against the bank records."], banks=[bank])
        step(run, cid, at(t, 7), f"Closed the case: {outcome}", result, why, [acct], banks=[bank])
        save_case(run, cid, "RELEASE", at(t), bank, [bank], f"Request to lift a freeze of {tk(amount)} on {acct}", outcome=outcome, closed=at(t, 7), to_caller=result)
        llm(run, cid, "read_message", 655, 102, 0.000198, 690)

    # the run that is still going
    theft("B", "C-1", "19:52", "Nasima Begum", "BC-5508", "আমার একাউন্ট থেকে ৫০,০০০ টাকা চলে গেছে। আমি পাঠাইনি। TX-6203",
          [("TX-6203", "DW-7741", 30000), ("TX-6204", "NB-3385", 20000)],
          [dict(id="DW-7741", hop=1, got=30000, decision="FREEZE", signs=[NEW_ACCOUNT, NEVER_PAID], freeze=(30000, "PERMANENT", "DW-M02", "ACTIVE")),
           dict(id="NB-3385", hop=1, got=20000, decision="FREEZE", signs=[NEVER_PAID, PASS_ON], freeze=(20000, "PERMANENT", "NB-M03", "ACTIVE"))],
          "50,000 Tk taken in two transfers, all of it frozen", outcome="RECOVERED", minutes=16,
          to_caller="আপনার ৫০,০০০ টাকা ফ্রিজ করা হয়েছে। টাকা ফেরত দেওয়ার কাজ ব্যাংক করবে। থানায় অভিযোগ করুন এবং TX-6203 নম্বরটি রেখে দিন।")
    theft("B", "C-2", "20:31", "Delwar Hossain", "BC-7016", "130,000 Tk gone in one go!! I did not do this. TX-6215",
          [("TX-6215", "NB-8127", 130000)],
          [dict(id="NB-8127", hop=1, got=130000, cash=14000, decision="FREEZE", signs=[NEW_ACCOUNT, NEVER_PAID, PASS_ON], freeze=(41000, "PERMANENT", "NB-M03", "ACTIVE")),
           dict(id="DW-2260", hop=2, got=45000, decision="FREEZE", signs=[PASS_ON, "It shares a registered device with NB-8127."], freeze=(45000, "TEMPORARY", "DW-M02", "ACTIVE")),
           dict(id="OH-6093", hop=2, got=30000, decision="FREEZE", signs=[NEW_ACCOUNT, NEVER_PAID], freeze=(30000, "PERMANENT", "OH-M05", "REQUESTED"), approval="WAITING"),],
          "130,000 Tk moving across four banks; 30,000 Tk waits for OHB's approval", onward=[("TX-6216", "NB-8127", "DW-2260", 45000), ("TX-6218", "NB-8127", "OH-6093", 30000)],
          urgent=1, unsure=["whether the caller will bring a police report in time"], linked=["C-3"])
    theft("B", "C-3", "20:44", "Parvin Akter", "OH-4419", "amar 18,000 taka TX-6220 diye niye geche",
          [("TX-6220", "NB-8127", 18000)], [dict(id="NB-8127", hop=1, got=18000, decision="FREEZE", signs=[NEW_ACCOUNT, "Another report of theft reached the same account."],
                                                 freeze=(18000, "PERMANENT", "NB-M03", "REQUESTED"))],
          "18,000 Tk from OH-4419 reached an account already in case C-2", urgent=1, linked=["C-2"])
    theft("B", "C-4", "20:58", "Liton Das", "SK-3140", "Somebody took 24,500 from my account, TX-6231, I was asleep",
          [("TX-6231", "BC-2875", 24500)], [dict(id="BC-2875", hop=1, got=24500, decision="WATCH", signs=[NEVER_PAID], honest=["The account is 4 years old and pays rent every month."],
                                                 unsure=["whether the receiver is part of the theft: only one warning sign"])],
          "24,500 Tk rests in an older account; watched until the caller answers", unsure=["whether the receiver is part of the theft: only one warning sign"])
    theft("B", "C-5", "21:06", "Shahin Reza", "DW-8835", "15,200 taka vul kore na, churi hoise. TX-6240",
          [("TX-6240", "DW-1473", 15200)], [dict(id="DW-1473", hop=1, got=15200, decision="FREEZE", signs=[NEW_ACCOUNT, NEVER_PAID], freeze=(15200, "TEMPORARY", "DW-M02", "STARTING"))],
          "15,200 Tk held by a temporary freeze at DOEL until the proof is complete")
    run = RUNS["B"]
    llm(run, "C-2", "read_file", 2210, 190, 0.00121, 1900, "google/gemini-3.8-flash")
    llm(run, "C-4", "read_message", 905, 0, 0.0, 12000, "google/gemini-3.5-flash-lite", ok=0)
    llm(run, "C-4", "read_message", 905, 140, 0.00104, 1480, "anthropic/claude-haiku-5.5")
    for case, bank, what, detail, ago in (("C-4", None, "LLM call failed", "The first model timed out; the fallback model read the message.", 420),
                                          ("C-2", "DOEL", "bank did not answer", "503 from the city; sent again with the same key and accepted.", 640)):
        db.insert("INSERT INTO failures (run_key, case_id, bank, what, detail, at) VALUES (?,?,?,?,?,?)", (run, case, bank, what, detail, NOW - ago))

    for bank, title, body in (("BCB", "Friday closing time", "On Friday our branches close at 12:30 PM and open again at 2:30 PM."), ("DOEL", "App maintenance tonight", "The app is read-only from 1 AM to 3 AM. Transfers work again after 3 AM."),
                              ("NEON", "New help line hours", "The help line is open from 8 AM to midnight, every day."), ("OHB", "Cheque clearing", "Cheques handed in after 1 PM clear on the next working day.")):
        db.insert("INSERT INTO notices (bank, title, body, updated, created_by) VALUES (?,?,?,?,?)", (bank, title, body, NOW - 7200, f"officer.{bank.lower()}@demo.example"))
    db.insert("INSERT INTO users (email, name, pw, role, bank_id, status, created) VALUES (?,?,?,?,?,?,?)", ("sadia.rahman@demo.example", "Sadia Rahman", "x:x", "officer", "OHB", "PENDING", NOW - 1900))
    db.insert("INSERT INTO users (email, name, pw, role, bank_id, status, created) VALUES (?,?,?,?,?,?,?)", ("zahid.islam@demo.example", "Zahid Islam", "x:x", "officer", "SKY", "SUSPENDED", NOW - 86000))
    for b, name in NAMES.items():
        db.run("UPDATE users SET name=? WHERE email=?", (name, f"officer.{b.lower()}@demo.example"))
    # the steps of a case were written account by account: store them again in the order of the city clock
    steps = db.rows("SELECT * FROM case_steps ORDER BY at_city, id")
    db.run("DELETE FROM case_steps")
    for s in steps:
        s.pop("id")
        db.insert(f"INSERT INTO case_steps ({', '.join(s)}) VALUES ({', '.join('?' * len(s))})", list(s.values()))
    found = db.row("SELECT id, detail FROM case_steps WHERE run_key=? AND case_id='C-3' AND step LIKE 'Asked OHB to freeze%'", (RUNS["A"],))
    db.insert("INSERT INTO corrections (bank, run_key, case_id, step_id, decision, pattern, reason_code, note, officer, at) VALUES (?,?,?,?,?,?,?,?,?,?)",
              ("OHB", RUNS["A"], "C-3", found["id"], "FREEZE", db.loads(found["detail"])["pattern"], "WRONG_AMOUNT", "The caller's 1,200 Tk fee refund was part of this amount.", "officer.ohb@demo.example", NOW - 4000))


def main():
    out = {"built_at": NOW, "users": {}, "get": {}}
    with TestClient(app) as client:
        seed()
        who = {"admin": ("admin@demo.example", "demo-admin-pass")} | {b: (f"officer.{b.lower()}@demo.example", "demo-officer-pass") for b in NAMES}
        for key, (email, password) in who.items():
            r = client.post("/api/auth/login", json={"email": email, "password": password}).json()
            out["users"][key] = r["user"]
            head, got = {"Authorization": "Bearer " + r["token"]}, {}

            def fetch(path):
                res = client.get("/api" + path, headers=head)
                assert res.status_code == 200, (key, path, res.status_code, res.text[:200])
                got[path] = res.json()
                return got[path]
            fetch("/runs"); fetch("/me")
            base = "/admin" if key == "admin" else "/portal"
            scoped = ["overview", "activity", "costs", "cases", "messages"] if key == "admin" else ["cases", "freezes", "messages"]
            for name in scoped:
                for run in (None, *RUNS.values()):
                    fetch(f"{base}/{name}" + (f"?run={run}" if run else ""))
            for name in (["users", "city"] if key == "admin" else ["notices", "documents", "corrections"]):
                fetch(f"{base}/{name}")
            for c in got[base + "/cases"]:
                fetch(f"{base}/cases/{c['run_key']}/{c['case_id']}")
            out["get"][key] = got
    target = ROOT / "frontend/assets/demo/data.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{target.relative_to(ROOT)}: {target.stat().st_size // 1024} KB, {sum(len(v) for v in out['get'].values())} answers")


main()
