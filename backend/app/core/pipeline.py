"""From event to case: storing events exactly once, routing messages, and the run's housekeeping."""
import asyncio
import hashlib
import json
import logging
import re
import time
from datetime import datetime

from ..city.client import CityError, city, city_tag
from ..privacy.redact import hide_codes
from ..store import db
from . import engine, explain, outbox
from .records import _spm, city_now, failure, load_case, new_case, note_city_time, save_case, step
from .rulecards import extract_card
from .rules import _library, read_by_patterns, unread_card
from .files import pdf_to_text_or_images
from .understand import read_message, transfer_ids

log = logging.getLogger("pipeline")
_tasks: set[asyncio.Task] = set()
_last_tick: dict[str, float] = {}

SPAM_REPLY = {
    "en": "Thank you for your message. If money is missing, an account is frozen or you have a banking question, write to us at any time.",
    "bn": "আপনার বার্তার জন্য ধন্যবাদ। টাকা হারালে, অ্যাকাউন্ট ফ্রিজ হলে বা ব্যাংকিং নিয়ে প্রশ্ন থাকলে যেকোনো সময় লিখুন।",
    "banglish": "Apnar message er jonno dhonnobad. Taka harale, account freeze hole ba banking niye proshno thakle jekono shomoy likhun.",
}
PRIVATE_REPLY = {
    "en": "We can share details only about your own accounts. If you are reporting a theft from someone else's account, send the transfer id; "
          "we will act on the report, and the account owner should contact the bank directly.",
    "bn": "আমরা শুধু আপনার নিজের অ্যাকাউন্টের তথ্য জানাতে পারি। অন্য কারও অ্যাকাউন্ট থেকে চুরির অভিযোগ করতে চাইলে লেনদেনের আইডি পাঠান; "
          "আমরা ব্যবস্থা নেব, আর অ্যাকাউন্টের মালিককে সরাসরি ব্যাংকে যোগাযোগ করতে বলুন।",
    "banglish": "Amra shudhu apnar nijer account er tothyo janate pari. Onno karo account theke churir report korte chaile transfer id pathan; "
                "amra bebostha nebo, ar account er malik ke shorashori bank e jogajog korte bolun.",
}
THANKS_REPLY = {
    "en": "Thank you for your message. We are glad we could help. Remember: your bank never asks for your PIN or a code by phone.",
    "bn": "আপনার বার্তার জন্য ধন্যবাদ। সাহায্য করতে পেরে আমরা আনন্দিত। মনে রাখবেন, ব্যাংক কখনো ফোনে আপনার PIN বা কোড চায় না।",
    "banglish": "Apnar message er jonno dhonnobad. Shahajjo korte pere amra khushi. Mone rakhben, bank kokhono phone e apnar PIN ba code chay na.",
}
NO_FREEZE_REPLY = {
    "en": "We checked your accounts and found no freeze on them, so there is nothing to release. If money is missing, send the transfer id.",
    "bn": "আপনার অ্যাকাউন্টগুলো দেখা হয়েছে, কোনো ফ্রিজ পাওয়া যায়নি। টাকা হারিয়ে থাকলে লেনদেনের আইডি পাঠান।",
    "banglish": "Apnar account gulo dekha hoyeche, kono freeze paoa jayni. Taka hariye thakle transfer id pathan.",
}


def spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# ---- storing events exactly once ---------------------------------------------------------------

def _digest(event: dict) -> str:
    return hashlib.sha1(json.dumps(event, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def ingest(event: dict) -> tuple[str, int] | None:
    """Store one event. Returns (run_key, n) if it is new, None if we already have it."""
    tag, run_id, n = city_tag(), event["run_id"], int(event["n"])
    digest = _digest(event)
    run = db.row("SELECT * FROM runs WHERE city=? AND run_id=? ORDER BY gen DESC LIMIT 1", (tag, run_id))
    if run:
        seen = db.row("SELECT digest FROM events WHERE run_key=? AND n=?", (run["run_key"], n))
        if seen and seen["digest"] == digest:
            failure(run["run_key"], None, None, "same event arrived twice", f"{event['kind']} #{n}",
                    handled="kept once; the second copy was answered 200 and ignored")
            return None
        if seen or run["status"] == "ENDED":   # same run id, different night: a new run that reuses the id
            run = None
    if run is None:
        gen = (db.row("SELECT COALESCE(MAX(gen),0) AS g FROM runs WHERE city=? AND run_id=?", (tag, run_id))["g"]) + 1
        run_key = f"{tag}:{run_id}:{gen}"
        db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen) VALUES (?,?,?,?,?)", (run_key, tag, run_id, gen, time.time()))
        run = db.row("SELECT * FROM runs WHERE run_key=?", (run_key,))
    run_key = run["run_key"]
    db.run("INSERT INTO events (run_key, n, kind, at, payload, digest, received) VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
           (run_key, n, event["kind"], event.get("at"), db.dumps(event), digest, time.time()))
    if n > (run["last_n"] or 0) + 1:
        spawn(catch_up(run_key, gap=True))
    db.run("UPDATE runs SET last_n=? WHERE run_key=? AND last_n<?", (n, run_key, n))
    note_city_time(run_key, event.get("at", ""))
    return run_key, n


async def catch_up(run_key: str, gap: bool = False, routine: bool = False) -> int:
    """Fetch from the city every event we do not hold: after a restart, when a number was skipped (`gap`), and every second city minute
    (`routine`), because a lost event leaves no gap until the next one comes, and that can take half the night."""
    if gap:
        await asyncio.sleep(1.5)     # events sent together can arrive in any order: fetch only what is still missing after a moment
    run = db.row("SELECT * FROM runs WHERE run_key=?", (run_key,))
    held = {r["n"] for r in db.rows("SELECT n FROM events WHERE run_key=?", (run_key,))}
    after = 0
    while after + 1 in held:
        after += 1
    try:
        events = await city.inbox(run["run_id"], after)
    except CityError as exc:
        if exc.code == "RUN_NOT_FOUND":
            db.run("UPDATE runs SET status='ENDED' WHERE run_key=?", (run_key,))
        return 0
    fresh = 0
    if routine:         # an event of the last moments is on its way and arrives by itself
        now = datetime.fromisoformat(city_now(run_key))
        events = [e for e in events if (now - datetime.fromisoformat(e["at"])).total_seconds() > 60]
        held |= {r["n"] for r in db.rows("SELECT n FROM events WHERE run_key=?", (run_key,))}
    for event in events:
        if event["n"] in held:
            continue
        event = protect_codes(event)
        db.run("INSERT INTO events (run_key, n, kind, at, payload, digest, received) VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
               (run_key, event["n"], event["kind"], event.get("at"), db.dumps(event), _digest(event), time.time()))
        db.run("UPDATE runs SET last_n=? WHERE run_key=? AND last_n<?", (event["n"], run_key, event["n"]))
        spawn(handle(run_key, event["n"]))
        fresh += 1
    if (gap or routine) and fresh:
        failure(run_key, None, None, "events were missed", f"{fresh} event(s) after #{after} had not arrived",
                handled="fetched from the city's inbox and handled through the same path")
    return fresh


# ---- handling ----------------------------------------------------------------------------------

def protect_codes(event: dict) -> dict:
    """A one-time code a caller types is tokenised before the event is stored: in a CALLER_UPDATE, or in the answer to our ONE_TIME_CODE question."""
    if event.get("kind") == "CALLER_UPDATE" and event.get("info") == "ONE_TIME_CODE":
        return {**event, "text": hide_codes(event.get("text", ""))}
    if event.get("kind") == "ACTION_RESULT" and isinstance(event.get("result"), dict) and "text" in event["result"]:
        # the action is looked up within this city and run: action ids repeat from run to run
        asked = db.row("SELECT body FROM actions WHERE action_id=? AND run_key LIKE ? ORDER BY created DESC LIMIT 1",
                       (event.get("action_id"), f"{city_tag()}:{event.get('run_id')}:%"))
        text = event["result"]["text"] or ""
        bare_code = asked is None and len(text) <= 24 and re.fullmatch(r"\D{0,12}[\d০-৯]{4,8}\D{0,8}", text.strip())
        if (asked and db.loads(asked["body"], {}).get("info") == "ONE_TIME_CODE") or bare_code:
            # also when the result overtook our record of the action and the answer is nothing but a short number
            return {**event, "result": {**event["result"], "text": hide_codes(text)}}
    return event


async def handle(run_key: str, n: int) -> None:
    if not db.run("UPDATE events SET status='working' WHERE run_key=? AND n=? AND status='new'", (run_key, n)):
        return   # another task already took this event
    event = db.loads(db.row("SELECT payload FROM events WHERE run_key=? AND n=?", (run_key, n))["payload"])
    run_id, kind = event["run_id"], event["kind"]
    try:
        if kind == "BANK_JOINED":
            await city.connect(run_id, event["bank"], event["token"])
            db.run("INSERT INTO banks (bank_id, name) VALUES (?,?) ON CONFLICT DO NOTHING", (event["bank"], event.get("name", event["bank"])))
        elif kind == "RUN_STARTED":
            # a run id can be used again by a later run: nothing cached under it may be carried over
            for key in [k for k in city._cache if k.startswith(f"{city_tag()}:{run_id}:")]:
                city._cache.pop(key, None)
            db.run("UPDATE runs SET status='RUNNING', starts_at=?, ends_at=?, spm=? WHERE run_key=?",
                   (event["starts_at"], event["ends_at"], event["seconds_per_minute"], run_key))
        elif kind == "MESSAGE":
            await on_message(run_key, event)
        elif kind == "ACTION_RESULT":
            case_id = await engine.apply_result(run_key, event["action_id"], event["result"])
            if case_id:
                await advance(run_key, case_id)
        elif kind == "CALLER_UPDATE":
            await on_caller_update(run_key, event)
        elif kind == "TRANSFER_SEEN":
            watch = db.row("SELECT case_id FROM actions WHERE run_key=? AND action_id=?", (run_key, event["action_id"]))
            if not watch:      # the transfer overtook our record of the watch: fail visibly so the event is tried again
                raise LookupError(f"no watch {event['action_id']} on record yet")
            if watch:
                t = event["transfer"]
                what = f"Watched account {event['account_id']} moved money"
                # a watch is renewed before it ends, so for a few minutes two watches report the same transfer: one line
                if not db.row("SELECT id FROM case_steps WHERE run_key=? AND case_id=? AND step=? AND evidence=?",
                              (run_key, watch["case_id"], what, db.dumps([t["ref"]]))):
                    why = ["Money left the watched account: the trace is extended at once." if t["dir"] == "OUT" else
                           "Money came in from elsewhere: it is not part of this theft, and the amount to freeze is unchanged."]
                    held = db.row("SELECT COALESCE(SUM(amount),0) AS tk FROM freezes WHERE run_key=? AND account_id=? AND status='ACTIVE'",
                                  (run_key, event["account_id"]))["tk"] if t["dir"] == "OUT" else 0
                    if held:        # a freeze holds an amount, not the account: say so, or the line reads as if frozen money had left
                        why.append(f"{held:,} Tk on this account is frozen and stays: only money above that amount can leave.")
                    step(run_key, watch["case_id"], what, f"{t['dir']} {t['amount']:,} Tk ({t.get('other_bank', '')})", evidence=[t["ref"]],
                         reasons=why, actor="city")
                await advance(run_key, watch["case_id"])
        elif kind == "FREEZE_LAPSED":
            f = db.row("SELECT * FROM freezes WHERE run_key=? AND freeze_id=?", (run_key, event["freeze_id"]))
            if not f:
                raise LookupError(f"no freeze {event['freeze_id']} on record yet")
            db.run("UPDATE freezes SET status='LAPSED', updated=? WHERE run_key=? AND freeze_id=?", (event["at"], run_key, event["freeze_id"]))
            if f:
                step(run_key, f["case_id"], f"Temporary freeze {event['freeze_id']} ended", f"{event['amount']:,} Tk on {event['account_id']} is free again",
                     reasons=["It was not confirmed in time: the proof the rule needs had not arrived."], banks=[f["bank"]], actor=f["bank"])
                failure(run_key, f["case_id"], f["bank"], "temporary freeze lapsed", event["freeze_id"])
                await advance(run_key, f["case_id"])
        elif kind == "RULE_CHANGE":
            await on_rule_change(run_key, event)
        elif kind == "RUN_ENDED":
            db.run("UPDATE runs SET status='ENDED' WHERE run_key=?", (run_key,))
            for c in db.rows("SELECT case_id FROM cases WHERE run_key=? AND status='OPEN'", (run_key,)):
                async with engine.lock_for(run_key, c["case_id"]):     # wait for a step that is still working on this case,
                    case = load_case(run_key, c["case_id"])            # or it would write the case back as open afterwards
                    if case["status"] != "OPEN":
                        continue
                    known = await engine.city_outcome(run_key, c["case_id"])      # a close whose answer we never saw may have got through
                    case.update(status="CLOSED", outcome=known or case.get("outcome") or "UNFINISHED", closed_at=event["at"])
                    step(run_key, c["case_id"], "The run ended with this case still open here", f"the city holds it as {known}" if known else "not closed in time",
                         banks=case["banks"])
                    save_case(case)
        db.run("UPDATE events SET status='done' WHERE run_key=? AND n=?", (run_key, n))
    except Exception as exc:  # noqa: BLE001 - one bad event must never stop the service
        log.exception("event %s #%s (%s) failed", run_key, n, kind)
        db.run("UPDATE events SET status='error', error=? WHERE run_key=? AND n=?", (f"{type(exc).__name__}: {exc}"[:400], run_key, n))
        failure(run_key, None, None, f"event {kind} #{n} failed", f"{type(exc).__name__}: {exc}",
                handled=f"kept and tried again, up to {len(RETRY_AFTER)} times with a growing pause")


async def advance(run_key: str, case_id: str, force_close: bool = False, last_call: bool = False) -> None:
    run = db.row("SELECT swept FROM runs WHERE run_key=?", (run_key,)) or {}
    swept = run.get("swept") or 0
    await engine.advance(run_key, case_id, closing=swept >= 2, force_close=force_close or swept >= 3, last_call=last_call or swept >= 4)


def _name_tokens(*names: str) -> set[str]:
    return {t for n in names for t in (n or "").lower().replace(".", " ").split() if len(t) >= 3}


def _find_theft_case(run_key: str, refs: list[str], customer: dict, read: dict) -> dict | None:
    """The case this message belongs to: same transfer, same customer, or the same theft told by another person."""
    cases = [load_case(run_key, c["case_id"]) for c in db.rows("SELECT case_id FROM cases WHERE run_key=? AND kind='THEFT' ORDER BY opened_at", (run_key,))]
    for case in cases:
        known = set(case["state"].get("transfers", {})) | set(case["state"].get("claimed_refs", []))
        if known & set(refs):
            return case
    if not refs:
        for case in cases:
            if case["status"] == "OPEN" and case["customer_id"] == customer["id"]:
                return case
    amount = read.get("amount") or 0
    mine = _name_tokens(customer.get("name", ""), read.get("other_person_name", ""))
    for case in cases:   # a relative reporting the same theft: same amount and the same person's name
        s = case["state"]
        if refs and s.get("transfers"):
            continue     # both name a transfer and they differ: two matters
        same_amount = amount and amount in ({s.get("stolen"), s.get("claimed_amount")} | {t["amount"] for t in s.get("transfers", {}).values()})
        if same_amount and mine & _name_tokens(s.get("caller_name", ""), s.get("named_victim", "")):
            return case
    return None


async def on_message(run_key: str, m: dict) -> None:
    run_id, customer = m["run_id"], m["customer"]
    db.run("INSERT INTO messages (run_key, message_id, bank, customer_id, customer_name, accounts, text, transfer_ref, attachments, at)"
           " VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
           (run_key, m["id"], m["bank"], customer["id"], customer["name"], db.dumps(customer.get("accounts", [])), m["text"],
            m.get("transfer_ref"), db.dumps(m.get("attachments", [])), m["at"]))
    known = db.row("SELECT handled, case_id FROM messages WHERE run_key=? AND message_id=?", (run_key, m["id"]))
    if known["handled"]:
        return
    if known["case_id"] and load_case(run_key, known["case_id"]):   # we stopped after opening its case: carry on with it
        db.run("UPDATE messages SET handled='case' WHERE run_key=? AND message_id=?", (run_key, m["id"]))
        await advance(run_key, known["case_id"])
        return
    ctx = {"run_key": run_key, "message_id": m["id"]}
    read = await read_message(m["text"], ctx)
    # What the caller reports: the transfer they named in the bank's form if there is one, else the ids they literally wrote.
    # An id the model "found" that is not in the text is dropped; other ids in the text are leads, weighed later.
    written = [r for r in read.get("transfer_refs", []) if r in transfer_ids(m["text"])]
    refs = [m["transfer_ref"]] if m.get("transfer_ref") else list(dict.fromkeys(written))
    read["leads"] = [r for r in written if r not in refs]
    intent, lang = read["intent"], read.get("language", "en")
    if intent in ("OTHER", "SPAM") and m.get("transfer_ref"):
        intent = "THEFT_REPORT"
    db.run("UPDATE messages SET understanding=? WHERE run_key=? AND message_id=?", (db.dumps(read), run_key, m["id"]))
    notes = [f"Intent {intent}, language {lang}, story {read.get('story')}."]
    if read.get("injection_attempt"):
        notes.append("The message contains instructions aimed at the system. They are treated as text and ignored.")
    step(run_key, None, "Read the message", read.get("summary", ""), reasons=notes, message_id=m["id"], banks=[m["bank"]],
         unsure=["read by keyword rules because no model answered"] if read.get("by") == "rules" else [], detail={"read": read})

    handled = "reply"
    foreign = [a for a in read.get("accounts", []) if a not in customer.get("accounts", [])]
    if intent == "THEFT_REPORT" and not refs and read.get("wants_details_of_an_account") and (foreign or read.get("speaks_for_someone_else")):
        # someone asks what is happening on another person's account: nothing may be shared, and there is no transfer to act on
        await city.reply(run_id, m["id"], PRIVATE_REPLY.get(lang, PRIVATE_REPLY["en"]))
        step(run_key, None, "Replied without opening a case", "details of another person's account were asked for",
             reasons=["The account is not the caller's, so nothing about it is shared (City Notice 2).",
                      "A theft report from someone else is welcome, but it needs a transfer to act on; the caller is told what to send."],
             evidence=["CN-02"], message_id=m["id"], banks=[m["bank"]])
    elif intent == "THEFT_REPORT":
        handled = await theft_intake(run_key, m, read, refs)
    elif intent == "RELEASE_REQUEST":
        handled = await release_intake(run_key, m, read)
    elif intent == "QUESTION":
        own = []
        wanted = [a for a in read.get("accounts", []) if a not in customer.get("accounts", [])]
        if read.get("wants_details_of_an_account") and wanted:
            answer, used = PRIVATE_REPLY.get(lang, PRIVATE_REPLY["en"]), ["CN-02"]
            why = ["The customer asks about an account that is not theirs; City Notice 2 allows no details."]
        else:
            if read.get("wants_details_of_an_account") or read.get("accounts"):
                for account in customer.get("accounts", [])[:3]:
                    info = await city.account(run_id, account)
                    if info:
                        own.append(info)
            answer, used = await explain.answer_question(run_key, m["bank"], m["text"], read, own, m["at"][:10], ctx)
            why = (["Answered from the caller's own account records: they may ask about their own accounts (City Notice 2)."] if own and not used
                   else ["Answered from the bank's own notices first, then its documents in force."])
        await city.reply(run_id, m["id"], answer)
        step(run_key, None, "Answered the question", answer[:400], reasons=why, evidence=used, message_id=m["id"], banks=[m["bank"]])
    else:
        kind_words = intent == "OTHER" and not read.get("injection_attempt")     # thanks, greetings, feedback
        texts = THANKS_REPLY if kind_words else SPAM_REPLY
        await city.reply(run_id, m["id"], texts.get(lang, texts["en"]))
        step(run_key, None, "Replied without opening a case", "a courteous message, no request" if kind_words else "no request found in the message",
             reasons=["Nothing to investigate, so no case is opened and no action is taken."], message_id=m["id"], banks=[m["bank"]])
    db.run("UPDATE messages SET handled=? WHERE run_key=? AND message_id=?", (handled, run_key, m["id"]))
    # the cost of reading a message belongs to the case that message ended up in
    db.run("UPDATE llm_calls SET case_id=(SELECT case_id FROM messages WHERE run_key=? AND message_id=?) WHERE run_key=? AND message_id=? AND case_id IS NULL",
           (run_key, m["id"], run_key, m["id"]))


_intake: dict[str, asyncio.Lock] = {}


def intake_lock(run_key: str) -> asyncio.Lock:
    """One message at a time decides "same matter or a new case" in a run.

    Messages are read in parallel, so without this two people writing about the same theft in the same second would
    both find no case and open two, and the same money could be asked for twice. The lock is held only while the case
    is found or opened and the message tied to it; reading attachments, tracing and acting happen after it is
    released, so one slow case never keeps another customer's case from opening.
    """
    return _intake.setdefault(run_key, asyncio.Lock())


async def theft_intake(run_key: str, m: dict, read: dict, refs: list[str]) -> str:
    later: list = []
    async with intake_lock(run_key):
        result = await _theft_intake(run_key, m, read, refs, later)
    for work in later:
        await work()
    return result


async def release_intake(run_key: str, m: dict, read: dict) -> str:
    later: list = []
    async with intake_lock(run_key):
        result = await _release_intake(run_key, m, read, later)
    for work in later:
        await work()
    return result


async def _theft_intake(run_key: str, m: dict, read: dict, refs: list[str], later: list) -> str:
    run_id, customer = m["run_id"], m["customer"]
    existing = _find_theft_case(run_key, refs, customer, read)
    if existing and existing["status"] == "OPEN":
        try:
            await city.add_message(run_id, existing["case_id"], m["id"])
        except CityError as exc:
            if exc.code != "MESSAGE_IN_CASE":
                raise
        db.run("UPDATE messages SET case_id=? WHERE run_key=? AND message_id=?", (existing["case_id"], run_key, m["id"]))

        async def join() -> None:       # after the intake lock: under the case's own lock, which a busy case may hold for a while
            async with engine.lock_for(run_key, existing["case_id"]):
                case = load_case(run_key, existing["case_id"])
                s = case["state"]
                if m["id"] not in s.setdefault("messages", []):
                    s["messages"].append(m["id"])
                    s["caller_accounts"] = sorted(set(s.get("caller_accounts", [])) | set(customer.get("accounts", [])))
                    second_owns = any(t["from_account"] in customer.get("accounts", []) for t in s.get("transfers", {}).values())
                    callers = s.setdefault("callers", [{"customer": case["customer_id"], "owns": bool(s.get("caller_owns"))}])
                    callers.append({"customer": customer["id"], "owns": second_owns})
                    s["all_callers_own"] = all(c["owns"] for c in callers)      # one caller without the right is enough: a shared text uses the least
                    if read.get("story") not in (None, "NOT_STATED") and s.get("story", "NOT_STATED") == "NOT_STATED":
                        s["story"] = read["story"]
                    for ref in refs:
                        if ref not in s.setdefault("claimed_refs", []):
                            s["claimed_refs"].append(ref)
                    step(run_key, case["case_id"], "Another message about the same theft was added to this case", read.get("summary", ""),
                         reasons=["It names the same transfer, comes from the same customer, or reports the same amount for the same person: one matter, not two."],
                         message_id=m["id"], banks=case["banks"])
                for att in m.get("attachments", []):
                    await engine.take_in_file(case, att)
                save_case(case)
            await advance(run_key, existing["case_id"])
        later.append(join)
        return "added"
    case_id = await _open_city_case(run_id, m["id"])
    db.run("UPDATE messages SET case_id=? WHERE run_key=? AND message_id=?", (case_id, run_key, m["id"]))
    state = {"language": read.get("language", "en"), "story": read.get("story", "NOT_STATED"), "claimed_refs": refs,
             "claimed_amount": read.get("amount") or 0, "claimed_count": read.get("transfer_count") or 0, "caller_accounts": customer.get("accounts", []), "messages": [m["id"]],
             "speaks_for_someone_else": read.get("speaks_for_someone_else", False), "stolen": 0,
             "leads": [{"ref": r, "source": "the caller's message", "status": "NEW"} for r in read.get("leads", [])],
             "caller_name": customer.get("name", ""), "named_victim": read.get("other_person_name", ""),
             "stories": [read["story"]] if read.get("story") not in (None, "NOT_STATED") else []}
    if existing:   # the matter was already handled and closed
        case = new_case(run_key, case_id, "DUPLICATE", m["bank"], customer["id"], state, read.get("summary", "")[:140])
        case["state"]["caller_owns"] = any(t["from_account"] in customer.get("accounts", []) for t in existing["state"].get("transfers", {}).values())
        step(run_key, case_id, "Opened a case for a repeated report", f"already covered by case {existing['case_id']}", message_id=m["id"], banks=[m["bank"]])
        save_case(case)

        async def close_duplicate() -> None:
            async with engine.lock_for(run_key, case_id):
                await engine.close(load_case(run_key, case_id), "DUPLICATE", [f"Case {existing['case_id']} already covered this transfer and ended as {existing.get('outcome')}.",
                                                                               "Nothing is done twice for the same money."], evidence=refs)
        later.append(close_duplicate)
        return "duplicate"
    case = new_case(run_key, case_id, "THEFT", m["bank"], customer["id"], state, read.get("summary", "")[:140])
    step(run_key, case_id, "Opened a case", "theft report", reasons=["The caller reports stolen money; every action needs a case."],
         message_id=m["id"], banks=[m["bank"]])
    async def start() -> None:          # the case exists, so the intake lock is free for the next customer
        async with engine.lock_for(run_key, case_id):
            case = load_case(run_key, case_id)
            for att in m.get("attachments", []):
                await engine.take_in_file(case, att)
            save_case(case)
        await advance(run_key, case_id)
    later.append(start)
    return "case"


async def _release_intake(run_key: str, m: dict, read: dict, later: list) -> str:
    run_id, customer, lang = m["run_id"], m["customer"], read.get("language", "en")
    own = customer.get("accounts", [])
    open_case = db.row("SELECT case_id FROM cases WHERE run_key=? AND kind='RELEASE' AND status='OPEN' AND customer_id=?", (run_key, customer["id"]))
    if open_case:
        try:
            await city.add_message(run_id, open_case["case_id"], m["id"])
        except CityError as exc:
            if exc.code != "MESSAGE_IN_CASE":
                raise          # a bank or the city did not answer: the event fails visibly and is tried again
        db.run("UPDATE messages SET case_id=? WHERE run_key=? AND message_id=?", (open_case["case_id"], run_key, m["id"]))

        async def join() -> None:
            async with engine.lock_for(run_key, open_case["case_id"]):
                case = load_case(run_key, open_case["case_id"])
                if m["id"] not in case["state"].setdefault("messages", []):
                    case["state"]["messages"].append(m["id"])
                    save_case(case)
                    step(run_key, open_case["case_id"], "Another message from the same customer was added", read.get("summary", ""), message_id=m["id"], banks=[m["bank"]])
        later.append(join)
        return "added"
    frozen, foreign = [], [a for a in read.get("accounts", []) if a not in own]
    for account in list(own) + foreign:
        info = await city.account(run_id, account)
        for f in (info or {}).get("freezes", []) + (info or {}).get("own_freezes", []):
            if f.get("status") in ("STARTING", "ACTIVE", "UNDER_REVIEW"):
                frozen.append({**f, "bank": info["bank"], "owned": account in own, "view": info.get("view")})
    # own accounts first; then a frozen account the caller names: at a connected bank it needs the full identity check,
    # at a bank that is not connected nobody can be shown to own it and the records decide
    mine = [f for f in frozen if f["owned"]] or [f for f in frozen if f["account_id"] in foreign]
    if not mine:
        text = PRIVATE_REPLY.get(lang, PRIVATE_REPLY["en"]) if frozen or foreign else NO_FREEZE_REPLY.get(lang, NO_FREEZE_REPLY["en"])
        await city.reply(run_id, m["id"], text)
        step(run_key, None, "Release request answered without a case", "no freeze the caller may ask about",
             reasons=["The caller does not own the frozen account; a release needs a full identity check (City Notice 2), and nothing about the account may be shared."
                      if frozen or foreign else "None of the caller's accounts has a freeze."], message_id=m["id"], banks=[m["bank"]])
        return "reply"
    mine.sort(key=lambda f: -f["amount"])
    target = mine[0]
    case_id = await _open_city_case(run_id, m["id"])
    db.run("UPDATE messages SET case_id=? WHERE run_key=? AND message_id=?", (case_id, run_key, m["id"]))
    asked = [{k: f.get(k) for k in ("freeze_id", "account_id", "amount", "kind", "basis", "bank", "view")} for f in mine]
    state = {"language": lang, "freeze": asked[0], "more_freezes": asked[1:] if target["owned"] else [],       # looked at one after the other, each on its own payment
             "caller_accounts": own, "caller_owns": target["owned"], "messages": [m["id"]]}
    case = new_case(run_key, case_id, "RELEASE", target["bank"], customer["id"], state, read.get("summary", "")[:140])
    case["banks"] = sorted({m["bank"], target["bank"]})
    save_case(case)
    step(run_key, case_id, "Opened a case", f"release request for freeze {target['freeze_id']} ({target['amount']:,} Tk on {target['account_id']})",
         reasons=["The caller owns the frozen account." if target["owned"] else
                  (f"{target['bank']} is not connected, so ownership cannot be shown; the records decide." if target["view"] == "LIMITED"
                   else "The account is not in the caller's login: the full identity check of City Notice 2 comes first."),
                  "A release needs a full check: owning the account is not enough, the explanation must match the records."],
         unsure=[] if target["owned"] else ["who owns the account"], message_id=m["id"], banks=case["banks"])
    later.append(lambda: advance(run_key, case_id))
    return "case"


async def _open_city_case(run_id: str, message_id: str) -> str:
    """Open the city's case for a message, or find the one it already has.

    If we stopped between the city's answer and our own record, the city says MESSAGE_IN_CASE and names the case:
    that case is adopted, and no second one is opened.
    """
    try:
        return await city.open_case(run_id, [message_id])
    except CityError as exc:
        if exc.code == "MESSAGE_IN_CASE" and exc.body.get("case_id"):
            return exc.body["case_id"]
        raise


async def on_caller_update(run_key: str, event: dict) -> None:
    msg = db.row("SELECT case_id FROM messages WHERE run_key=? AND message_id=?", (run_key, event["message_id"]))
    if not msg or not msg["case_id"]:      # the update overtook the message or its case: fail visibly so the event is tried again
        raise LookupError(f"message {event['message_id']} has no case yet")
    async with engine.lock_for(run_key, msg["case_id"]):
        case = load_case(run_key, msg["case_id"])
        await engine.take_in_answer(case, event["info"], {**event, "status": "AVAILABLE"})
        save_case(case)
    await advance(run_key, msg["case_id"])


async def _rule_text(doc: dict) -> tuple[str, list]:
    """The text of a document sent with a rule change, or the pictures of its pages when it is a scan."""
    text, images = doc.get("body") or "", []
    if doc.get("attachment"):
        try:
            pdf = await city.call("GET", doc["attachment"]["url"].replace("/v1", "", 1), raw=True)
            text, images = pdf_to_text_or_images(pdf)
        except Exception as exc:  # noqa: BLE001 - not reachable or not a readable PDF: the document then counts as unread, its bank is not blocked
            log.warning("file of %s: %s", doc.get("id"), exc)
    return text, images


def _store_rule(run_key: str, event: dict, card: dict, text: str) -> None:
    doc = event["document"]
    db.run("INSERT INTO rule_overrides (run_key, doc_id, withdrawn, issuer, card, document, at) VALUES (?,?,?,?,?,?,?)"
           " ON CONFLICT (run_key, doc_id) DO UPDATE SET withdrawn=excluded.withdrawn, card=excluded.card, document=excluded.document, at=excluded.at",
           (run_key, doc["id"], event["withdrawn"], doc.get("issuer", event["bank"]), db.dumps(card),
            db.dumps({k: doc.get(k) for k in ("id", "issuer", "title", "issued", "effective", "replaces")} | {"text": text[:6000]}), event["at"]))


async def on_rule_change(run_key: str, event: dict) -> None:
    doc = event["document"]
    replaced = next((d["card"] for d in _library(run_key) + _library(None) if d["doc_id"] == event["withdrawn"]), None)
    # The withdrawn rule is out from this moment, before the new one is read (a model can take 20 seconds, two city minutes):
    # until then the bank's cases wait for it, and nothing is asked, confirmed or renewed under the old rule.
    _store_rule(run_key, event, {**unread_card(doc["id"]), "reading": True}, doc.get("body") or "")
    for freeze_id in event.get("freezes_under_review", []):
        db.run("UPDATE freezes SET status='UNDER_REVIEW' WHERE run_key=? AND freeze_id=?", (run_key, freeze_id))
    text, images = await _rule_text(doc)
    try:
        card = await extract_card(doc, text, images, {"run_key": run_key}) if text.strip() or images else None      # no page in hand: nothing to ask a model about
    except Exception:  # noqa: BLE001 - whatever goes wrong while reading, the bank's cases must not wait for ever
        log.exception("reading %s", doc["id"])
        card = None
    by_patterns = False
    if card is None:
        # No model answered. Second reader: plain patterns (rules.read_by_patterns). It restates only what the text says
        # and keeps unstated limits as strict as before; the model reads the document again later and its card replaces this one.
        card = read_by_patterns(doc, text, replaced)
        by_patterns = card is not None
        if by_patterns:
            failure(run_key, None, event["bank"], "replacement document read without a model", f"{doc['id']} replaces {event['withdrawn']}",
                    handled="read by patterns (evidence and limits as the text states them, unstated limits as strict as before); the model reads it again later")
    unread = card is None
    if unread:
        # The old document is withdrawn from this moment whatever happens. If the new one cannot be read, it allows NOTHING
        # until it is read: copying the old permissions under the new id would be inventing a rule. It is read again shortly.
        card = unread_card(doc["id"])
        failure(run_key, None, event["bank"], "replacement document could not be read", f"{doc['id']} replaces {event['withdrawn']}; it allows nothing until read")
    _store_rule(run_key, event, card, text)
    if unread or by_patterns:
        spawn(_read_rule_again(run_key, event))
    cases = set()
    for freeze_id in event.get("freezes_under_review", []):
        f = db.row("SELECT case_id FROM freezes WHERE run_key=? AND freeze_id=?", (run_key, freeze_id))
        if f:
            cases.add(f["case_id"])
    for case_id in cases:
        step(run_key, case_id, f"{event['bank']} replaced {event['withdrawn']} with {doc['id']}", "our freeze is under review",
             reasons=["The change belongs to this run only.", "A freeze made under the old rule must be confirmed again under the new one."],
             basis=doc["id"], banks=[event["bank"]], actor=event["bank"], detail={"card": card})
        await advance(run_key, case_id)
    if not cases or unread or by_patterns:
        step(run_key, None, f"{event['bank']} replaced {event['withdrawn']} with {doc['id']}",
             "the new document could not be read yet: it allows nothing until it is" if unread
             else "read by patterns because no model answered; the model reads it again" if by_patterns else "rule card rebuilt for this run",
             reasons=[f"{event['withdrawn']} is withdrawn for this run from now on."] + (["No permission is carried over from the withdrawn document."] if unread else [])
                     + ([card["summary"], "If the bank rejects a request made under this reading, its reason corrects the run."] if by_patterns else []),
             unsure=["what the new document allows"] if unread else ["whether the pattern reading of the new document is complete"] if by_patterns else [],
             basis=doc["id"], banks=[event["bank"]], actor=event["bank"], detail={"card": card})
    # every open case at this bank looks again now, not at the next tick: it waited while the rule was being read
    for c in db.rows("SELECT case_id FROM cases WHERE run_key=? AND status='OPEN' AND banks LIKE ?", (run_key, f'%"{event["bank"]}"%')):
        if c["case_id"] not in cases:
            spawn(advance(run_key, c["case_id"]))


async def _read_rule_again(run_key: str, event: dict) -> None:
    """A replacement document no model could read is tried again (10 s to 4 min apart); on success the cases it touches move on."""
    doc = event["document"]
    for wait in (10, 30, 60, 120, 240):
        await asyncio.sleep(wait)
        text, images = await _rule_text(doc)        # fetched again each time: the first failure may have been the file and not the model
        card = await extract_card(doc, text, images, {"run_key": run_key}) if text.strip() or images else None
        if card is None:
            continue
        _store_rule(run_key, event, card, text)
        step(run_key, None, f"Read {doc['id']} on a later attempt", "rule card built for this run", basis=doc["id"], banks=[event["bank"]], detail={"card": card})
        for c in db.rows("SELECT DISTINCT case_id FROM freezes WHERE run_key=? AND bank=? AND status IN ('STARTING','ACTIVE','UNDER_REVIEW')", (run_key, event["bank"])):
            await advance(run_key, c["case_id"])
        for c in db.rows("SELECT case_id FROM cases WHERE run_key=? AND status='OPEN' AND banks LIKE ?", (run_key, f'%"{event["bank"]}"%')):
            await advance(run_key, c["case_id"])
        return


# ---- housekeeping on the city clock -------------------------------------------------------------

async def housekeeping() -> None:
    """Retries, renewals, and the closing sweep before a run ends."""
    while True:
        await asyncio.sleep(1.0)
        try:
            tag = city_tag()        # only runs of the city we are connected to: another city (Test Runner, Evaluator) has runs of the same numbers
            for run in db.rows("SELECT run_key FROM runs WHERE status<>'ENDED' AND city=?", (tag,)):     # also while the banks are still joining
                _retry_failed_events(run["run_key"])
            for run in db.rows("SELECT * FROM runs WHERE status='RUNNING' AND city=?", (tag,)):
                run_key, left = run["run_key"], engine.minutes_left(run["run_key"])
                spawn(_deliver(run_key))      # its own task: a bank that is down must never delay the closing sweep
                if time.time() - _last_minute.get(run_key, 0) >= max(2.0, run["spm"] or 9):     # once a city minute
                    _last_minute[run_key] = time.time()
                    spawn(_sync_clock(run_key, run["run_id"]))
                    spawn(_reconcile(run_key))
                open_cases = [c["case_id"] for c in db.rows("SELECT case_id FROM cases WHERE run_key=? AND status='OPEN'", (run_key,))]
                if left <= 2.0 and (run["swept"] < 4 or (open_cases and time.time() - _last_tick.get(run_key, 0) >= 3)):
                    # last call: close whatever is still open. Looked at every 3 s until nothing is, because a case may wait for an
                    # answer that is due in time (engine._answer_in_time) and a close can fail on a bad connection.
                    _last_tick[run_key] = time.time()
                    db.run("UPDATE runs SET swept=4 WHERE run_key=?", (run_key,))
                    for case_id in open_cases:
                        spawn(advance(run_key, case_id, force_close=True, last_call=True))
                elif left <= 4 and run["swept"] < 3:      # close every case that is not waiting for a bank's answer
                    db.run("UPDATE runs SET swept=3 WHERE run_key=?", (run_key,))
                    for case_id in open_cases:
                        spawn(advance(run_key, case_id, force_close=True))
                elif left <= 9 and run["swept"] < 2:      # confirm temporary freezes; no new request that cannot finish
                    db.run("UPDATE runs SET swept=2 WHERE run_key=?", (run_key,))
                    for case_id in open_cases:
                        spawn(advance(run_key, case_id))
                elif time.time() - _last_tick.get(run_key, 0) >= max(3.0, 3 * (run["spm"] or 9)):
                    _last_tick[run_key] = time.time()
                    for case_id in open_cases:
                        spawn(advance(run_key, case_id))
                    under_review = db.rows("SELECT DISTINCT case_id FROM freezes WHERE run_key=? AND status='UNDER_REVIEW'", (run_key,))
                    for c in under_review:
                        if c["case_id"] not in open_cases:
                            spawn(advance(run_key, c["case_id"]))
        except Exception:  # noqa: BLE001
            log.exception("housekeeping")


_last_minute: dict[str, float] = {}
_last_inbox: dict[str, float] = {}


async def _sync_clock(run_key: str, run_id: str) -> None:
    """Set our clock by the city's own (GET /runs/{run}); between these readings it runs at the run's speed.

    The closing sweep depends on this clock. The same answer also tells us when a run has ended although its last
    event never reached us: then the inbox is read, so the run is closed here too.
    """
    try:
        found = await city.call("GET", f"/runs/{run_id}", tries=1)
    except CityError:
        return
    note_city_time(run_key, found.get("at") or "", exact=True)
    if found.get("ends_at"):
        db.run("UPDATE runs SET ends_at=? WHERE run_key=? AND (ends_at IS NULL OR ends_at<>?)", (found["ends_at"], run_key, found["ends_at"]))
    ended = found.get("status") == "ENDED"
    if ended or time.time() - _last_inbox.get(run_key, 0) >= max(15.0, 2 * _spm(run_key)):       # every second city minute, and never more often than every 15 s
        _last_inbox[run_key] = time.time()
        await catch_up(run_key, routine=not ended)


async def _deliver(run_key: str) -> None:
    """Send unsent actions again (core/outbox.py) and move on the cases whose action went through."""
    for case_id in await outbox.deliver(run_key):
        await advance(run_key, case_id)


async def _reconcile(run_key: str) -> None:
    """Read overdue results from the city (core/outbox.py) and move on the cases they belong to."""
    for case_id in await outbox.reconcile(run_key):
        await advance(run_key, case_id)


RETRY_AFTER = (1, 2, 5, 15, 30)      # real seconds before each new try of an event whose handling failed
_event_retries: dict[tuple[str, int], tuple[int, float]] = {}


def _retry_failed_events(run_key: str) -> None:
    """An event whose handling failed is tried again a few times, with a growing pause.

    It covers a result that overtook its action and a short failure of the database, the city or a model. Every kind
    is retried: one error must not leave a customer's message unanswered, and a failed BANK_JOINED would keep the run's
    clock from starting. Handlers are safe to repeat (stored keys, `handled` marks, upserts).
    """
    for e in db.rows("SELECT n FROM events WHERE run_key=? AND status='error'", (run_key,)):
        key = (run_key, e["n"])
        tries, since = _event_retries.setdefault(key, (0, time.time()))
        if tries < len(RETRY_AFTER) and time.time() - since >= RETRY_AFTER[tries]:
            _event_retries[key] = (tries + 1, time.time())
            if db.run("UPDATE events SET status='new' WHERE run_key=? AND n=? AND status='error'", (run_key, e["n"])):
                spawn(handle(run_key, e["n"]))


async def recover() -> None:
    """After a start: finish what was in flight and fetch what we missed."""
    tag, began = city_tag(), time.time()
    db.set_setting("boots", str(int(db.get_setting("boots", "0") or 0) + 1))
    db.set_setting("started_at", str(began))
    in_flight: dict[str, int] = {}
    for e in db.rows("SELECT run_key FROM events WHERE status IN ('new','working')"):
        in_flight[e["run_key"]] = in_flight.get(e["run_key"], 0) + 1
    for run in db.rows("SELECT * FROM runs WHERE status<>'ENDED' AND city=?", (tag,)):
        fetched = await catch_up(run["run_key"])
        if fetched:
            log.info("caught up %s events for %s", fetched, run["run_key"])
        if run["status"] == "RUNNING":
            await _sync_clock(run["run_key"], run["run_id"])     # the events just fetched carry old times: ask the city what time it is
        unsent = db.row("SELECT COUNT(*) AS c FROM actions WHERE run_key=? AND status IN ('PLANNED','RETRY')", (run["run_key"],))["c"]
        if run["status"] == "RUNNING" or fetched or in_flight.get(run["run_key"]):
            failure(run["run_key"], None, None, "backend restarted in the middle of a run",
                    f"{in_flight.get(run['run_key'], 0)} event(s) were being handled, {fetched} arrived while it was down, "
                    f"{unsent} action(s) were not yet delivered",
                    handled=f"events resumed and fetched from the city's inbox in {time.time() - began:.1f} s; "
                            "every action keeps its key, so nothing is sent twice")
    for e in db.rows("SELECT e.run_key, e.payload FROM events e JOIN runs r USING (run_key) WHERE e.kind='RULE_CHANGE' AND e.status='done' AND r.status='RUNNING' AND r.city=?", (tag,)):
        event = db.loads(e["payload"], {})
        kept = db.row("SELECT card FROM rule_overrides WHERE run_key=? AND doc_id=?", (e["run_key"], event["document"]["id"]))
        card = db.loads((kept or {}).get("card"), {})
        if card.get("unread") or card.get("read_by") == "patterns":      # the task that was to read it again ended with the old process
            spawn(_read_rule_again(e["run_key"], event))
    for e in db.rows("SELECT e.run_key, e.n FROM events e JOIN runs r USING (run_key) WHERE e.status IN ('new','working') AND r.city=? ORDER BY e.run_key, e.n", (tag,)):
        db.run("UPDATE events SET status='new' WHERE run_key=? AND n=?", (e["run_key"], e["n"]))
        spawn(handle(e["run_key"], e["n"]))
