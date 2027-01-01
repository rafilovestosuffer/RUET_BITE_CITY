"""Tests of what was taken over from the second team repository after comparing both (2027-01-01):
a replacement rule read without a model, officer corrections by similar signs, four money-trace situations,
and the order in which waiting requests are sent again.

Run from the backend folder: ..\\.venv\\Scripts\\python.exe -m pytest -q
They use a throw-away SQLite file and a fake city, so no server, no city and no model are needed.
"""
import asyncio
import os
import tempfile

os.environ["DATABASE_URL"] = ""
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="goldenhour-test-"))

from app.core import engine, outbox, pipeline, rules  # noqa: E402
from app.core.records import new_case, step  # noqa: E402
from app.core.trace import alike, sign_codes, trace  # noqa: E402
from app.store import db  # noqa: E402

rules.load_prepared_cards()
TODAY = "2027-01-01"

# The circular the city sends in the rule-change problem (Bangla with English terms), as stored from a practice run.
DW_C12 = """# সার্কুলার ১২: অভিযোগকারীর বক্তব্য বাধ্যতামূলক

এখন থেকেই কার্যকর। **DW-C11 বাতিল করা হলো।**
১. প্রতিটি ফ্রিজের অনুরোধে এখন **trace** এবং **অভিযোগকারীর বক্তব্য**, দুটোই লাগবে।
২. সীমা আগের মতোই আছে। এক অনুরোধে সর্বোচ্চ **50,000 Tk**।
৩. DW-C11 অনুযায়ী করা সব ফ্রিজ এখন **পর্যালোচনায়**। প্রতিটি ফ্রিজ নতুন প্রমাণসহ আবার **confirm** করতে হবে। আজ রাতে confirm না করলে ফ্রিজ তুলে নেওয়া হবে।
৪. ভিত্তি হিসেবে **DW-C12** লিখুন।"""
DOC = {"id": "DW-C12", "issuer": "DOEL", "title": "সার্কুলার ১২: অভিযোগকারীর বক্তব্য বাধ্যতামূলক", "issued": "2027-01-01",
       "effective": "2027-01-01", "replaces": "DW-C11"}


# ---- a replacement rule when no model answers ---------------------------------------------------------

def test_a_bangla_replacement_rule_is_read_by_patterns():
    card = rules.read_by_patterns(DOC, DW_C12, None)
    f = card["freeze"]
    assert (f["applies"], f["needs_trace"], f["needs_statement"], f["needs_account_check"]) == (True, True, True, False)
    assert (f["max_per_request"], f["basis_to_cite"], f["temporary"]) == (50000, "DW-C12", False)
    assert card["doc_type"] == "CIRCULAR" and card["read_by"] == "patterns" and "unread" not in card
    assert not card["release"]["applies"] and not card["channel"]["applies"]       # nothing the text does not state


def test_patterns_never_read_a_permission_into_a_suspension_or_an_unrelated_text():
    assert rules.read_by_patterns(DOC, "New freezes are suspended.", None) is None
    assert rules.read_by_patterns(DOC, "Freeze requests with a trace are no longer accepted by this desk.", None) is None
    assert rules.read_by_patterns(DOC, "Our Agrabad branch moves to a new address on Sunday.", None) is None
    assert rules.read_by_patterns(DOC, "", None) is None


def test_a_limit_the_new_text_does_not_state_stays_as_strict_as_before():
    before = {"doc_type": "MANUAL", "freeze": {"applies": True, "police_report_above": 25000, "approval_above": -1, "max_per_request": 40000,
                                               "several_requests_allowed": True, "one_request_per_account_per_case": True}}
    card = rules.read_by_patterns({"id": "NB-C20", "title": "Notice"}, "Every freeze request needs a trace and an account check.", before)
    f = card["freeze"]
    assert (f["police_report_above"], f["max_per_request"], f["one_request_per_account_per_case"]) == (25000, 40000, True)   # restrictions stay
    assert f["several_requests_allowed"] is False                                                                            # a permission does not
    assert f["needs_account_check"] and not f["needs_statement"] and card["doc_type"] == "MANUAL"
    english = rules.read_by_patterns({"id": "NB-C21", "title": "Circular 21"},
                                     "A freeze needs a trace. Above 30,000 Tk a police report is needed. Up to 60,000 Tk per request; send separate requests for more.", before)
    assert (english["freeze"]["police_report_above"], english["freeze"]["max_per_request"], english["freeze"]["several_requests_allowed"]) == (30000, 60000, True)


def test_the_pattern_reader_agrees_with_the_reviewed_cards_on_every_document_of_the_library():
    """Every library document through the no-model reader: a freeze rule is found exactly where the reviewed card has one
    (never in a notice, a release rule, or the directive of a body that may not issue rules), with the same evidence, limits,
    basis, renewal, confirmation and night hours."""
    import json
    from app.config import PREPARED_DIR

    library = json.loads((PREPARED_DIR / "rule_cards.json").read_text(encoding="utf-8"))
    assert len(library) > 50
    found = 0
    for doc_id, item in library.items():
        reviewed, got = item["card"], rules.read_by_patterns({"id": doc_id, "title": item["meta"]["title"]}, item.get("text", ""), None)
        has_rule = bool(reviewed["freeze"].get("applies") and reviewed["freeze"].get("needs_trace"))
        assert (got is not None) == has_rule, doc_id
        if not got:
            continue
        found += 1
        for key in ("temporary", "needs_account_check", "needs_statement", "police_report_above", "approval_above", "max_per_request",
                    "several_requests_allowed", "one_request_per_account_per_case", "temporary_minutes", "renewable"):
            assert got["freeze"][key] == reviewed["freeze"][key], (doc_id, key)
        assert got["freeze"]["basis_to_cite"] == (reviewed["freeze"]["basis_to_cite"] or doc_id), doc_id
        assert (got["confirm"]["applies"], got["confirm"]["police_report_above"]) == (reviewed["confirm"]["applies"], reviewed["confirm"]["police_report_above"]), doc_id
        assert [got["channel"][k] for k in ("applies", "value", "from_time", "to_time")] == [reviewed["channel"][k] for k in ("applies", "value", "from_time", "to_time")], doc_id
    assert found >= 8


def test_a_rule_change_without_a_model_still_gives_the_bank_a_rule_for_this_run_only():
    run_key = "t:R-70:1"
    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen, starts_at) VALUES (?, 't', 'R-70', 1, 0, '2027-01-01T23:00:00+06:00') ON CONFLICT DO NOTHING", (run_key,))

    async def no_model(*args, **kwargs):
        return None

    spawned = []
    real_extract, real_spawn = pipeline.extract_card, pipeline.spawn
    pipeline.extract_card, pipeline.spawn = no_model, lambda coro: (spawned.append(1), coro.close())
    try:
        asyncio.run(pipeline.on_rule_change(run_key, {"bank": "DOEL", "withdrawn": "DW-C11", "at": "2027-01-01T23:20:00+06:00", "freezes_under_review": [],
                                                      "document": {**DOC, "body": DW_C12}}))
    finally:
        pipeline.extract_card, pipeline.spawn = real_extract, real_spawn
    policy = rules.policy_for("DOEL", TODAY, run_key)
    assert policy.permanent["basis"] == "DW-C12"
    waiting = rules.plan_freeze(policy, 30000, {rules.TRACE}, "23:30")
    assert not waiting.ready and waiting.missing == [rules.STATEMENT]                 # the new evidence is asked for, not guessed away
    ready = rules.plan_freeze(policy, 85000, {rules.TRACE, rules.STATEMENT}, "23:30")
    assert ready.ready and ready.basis == "DW-C12" and ready.parts == [50000]         # never more than the stated limit in one request
    assert spawned == [1]                                                             # the model reads it again later
    assert rules.policy_for("DOEL", TODAY, None).permanent["basis"] == "DW-C11"       # other runs are untouched
    noted = db.row("SELECT handled FROM failures WHERE run_key=? AND what='replacement document read without a model'", (run_key,))
    assert noted and "patterns" in noted["handled"]
    told = db.row("SELECT unsure FROM case_steps WHERE run_key=? AND basis='DW-C12' ORDER BY id DESC LIMIT 1", (run_key,))
    assert "pattern reading" in told["unsure"]                                        # the record says how the rule was read


def test_a_police_report_with_a_text_layer_is_read_without_a_model_and_still_checked_against_the_records():
    from app.core.understand import file_by_patterns
    state = {"transfers": {"TX-5600001": {"amount": 85000}}}
    report = file_by_patterns("General Diary No. 412, Kotwali Thana. The complainant lost 85,000 Tk by transfer TX-5600001 on 1 January 2027.")
    assert (report["kind"], report["transfer_refs"], report["amount"], report["by"]) == ("POLICE_REPORT", ["TX-5600001"], 85000, "rules")
    assert engine.judge_file(report, state)[0] == "VERIFIED"
    bangla = file_by_patterns("কোতোয়ালী থানা, জিডি নং ৪১২। TX-5600001 লেনদেনে ৮৫,০০০ টাকা খোয়া গেছে।")
    assert (bangla["kind"], bangla["amount"]) == ("POLICE_REPORT", 85000) and engine.judge_file(bangla, state)[0] == "VERIFIED"
    wrong = file_by_patterns("Thana GD copy. Transfer TX-5600001, amount 58,000 Tk.")
    assert engine.judge_file(wrong, state)[0] == "CONTRADICTORY"            # a paper whose amount disagrees with the bank is never evidence
    scan = file_by_patterns("")
    assert scan["unread"] and engine.judge_file(scan, state)[0] == "UNREADABLE"
    receipt = file_by_patterns("Payment receipt. TX-5600001. Tk 85,000 sent.")
    assert receipt["kind"] == "OTHER" and receipt["amount"] == 85000        # not every paper is a police report


def test_without_a_model_plain_words_still_tell_a_theft_from_a_quarrel_and_a_release():
    from app.core.understand import fallback_message

    def read(text):
        found = fallback_message(text)
        return found["intent"], found["story"]

    assert read("amar 40 hajar taka gese, ami kisu kori nai") == ("THEFT_REPORT", "UNAUTHORISED")
    assert read("ekjon bank er lok bole code nilo, tarpor taka nai") == ("THEFT_REPORT", "TRICKED")
    assert read("লটারির কথা বলে টাকা নিয়েছে, এখন ফোন বন্ধ") == ("THEFT_REPORT", "TRICKED")
    # the thief's own words ("sent by mistake") quoted by the victim of a refund trick are never read as a mistake
    assert read("ekjon bollo bhul kore taka pathaise, ferot dilam, pore dekhi se kisu pathay nai") == ("THEFT_REPORT", "TRICKED")
    assert read("please ei taka ta atkan, eta amar na") == ("THEFT_REPORT", "NOT_STATED")       # a request to hold is not yet a story
    assert read("order korsi, product deliver kore nai, seller fraud") == ("THEFT_REPORT", "GOODS_DISPUTE")   # a quarrel wins: no freeze on words
    assert read("amar account theke taka tulte parchi na, keno?")[0] == "RELEASE_REQUEST"
    assert read("টাকা আটকে আছে, খুলে দিন")[0] == "RELEASE_REQUEST" and read("টাকাটা আটকান, আমি পাঠাইনি")[0] == "THEFT_REPORT"
    assert read("Shukrobar branch khola thakbe?") == ("QUESTION", "NOT_STATED")
    assert read("dhonnobad, apnader service bhalo") == ("OTHER", "NOT_STATED")
    language = lambda text: fallback_message(text)["language"]  # noqa: E731
    assert [language("amar taka gese, ami kisu kori nai"), language("My money was stolen, I did not send it"), language("আমার টাকা গেছে")] == ["banglish", "en", "bn"]
    assert language("New Year er cashback offer ta ki shotti? ki korle pabo?") == "banglish" and language("Is the New Year cashback offer real?") == "en"


def test_without_a_model_a_relatives_report_still_carries_the_victims_name_and_twice_means_two_payments():
    from app.core.understand import fallback_message
    relative = fallback_message("Amar ammur account theke 40000 taka churi hoise. Uni Salma Begum, Neon Bank. Please help")
    assert relative["speaks_for_someone_else"] and relative["other_person_name"] == "Salma Begum" and relative["amount"] == 40000
    own = fallback_message("amar chele bidesh theke taka pathaisilo, sob chole gese")       # the son sent it; the account is the caller's own
    assert not own["speaks_for_someone_else"] and own["other_person_name"] == ""
    assert fallback_message("duibar taka kata gese, ami kisu kori nai")["transfer_count"] == 2
    assert fallback_message("তিনবার টাকা কেটে নিয়েছে")["transfer_count"] == 3
    from app.core.understand import _source
    assert [_source(x) for x in ("eta amar tuition er beton, ami chatro porai", "gari bikrir taka", "basha bhara peyechi", "kisu bolbo na")] == [
        "SALARY", "SALE_OF_GOODS", "RENT", "NOT_STATED"]                 # a claim only: the records still decide a release


def test_a_scan_that_no_model_could_read_is_read_again_later_and_then_checked_against_the_records():
    run_key = "t:R-75:1"
    db.run("INSERT INTO runs (run_key, city, run_id, gen, status, starts_at, ends_at, spm, first_seen) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
           (run_key, "t", "R-75", 1, "RUNNING", at(0), "2027-01-02T00:00:00+06:00", 9, 0))
    unread = {"kind": "OTHER", "transfer_refs": [], "amount": 0, "unread": True, "by": "rules", "summary": "A scan that could not be read without a model."}
    case = new_case(run_key, "K-1", "THEFT", "NEON", "C-1", {"transfers": {"TX-5600001": {"amount": 46000}},
                    "files": [{"id": "F-1", "name": "gd-copy.pdf", "kind": "OTHER", "status": "UNREADABLE", "matches": False, "read": unread}]}, "")
    answers = [dict(unread), {"kind": "POLICE_REPORT", "transfer_refs": ["TX-5600001"], "amount": 46000, "summary": "GD copy", "by": "llm"}]
    calls = []

    class Files:
        async def file(self, run_id, file_id):
            return b"%PDF"

    async def reader(pdf, ctx):
        calls.append(1)
        return answers[min(len(calls), len(answers)) - 1]

    real_city, real_reader = engine.city, engine.read_file
    engine.city, engine.read_file = Files(), reader
    try:
        asyncio.run(engine._read_files_again(case, at(10)))        # first look after the failed reading: only the time is noted
        asyncio.run(engine._read_files_again(case, at(11)))        # too soon
        assert calls == []
        asyncio.run(engine._read_files_again(case, at(14)))        # the model is still out
        assert calls == [1] and case["state"]["files"][0]["status"] == "UNREADABLE"
        asyncio.run(engine._read_files_again(case, at(18)))        # the model is back
    finally:
        engine.city, engine.read_file = real_city, real_reader
    f = case["state"]["files"][0]
    assert (f["kind"], f["status"], f["matches"], len(calls)) == ("POLICE_REPORT", "VERIFIED", True, 2)
    asyncio.run(engine._read_files_again(case, at(30)))            # a file that was read is not read again
    assert len(calls) == 2


def test_without_a_model_a_question_is_answered_from_the_banks_own_papers_or_not_at_all():
    from app.core import explain

    def doc(doc_id, title, topics, summary, **more):
        return {"doc_id": doc_id, "title": title, "effective": "2026-01-01", "text": "", "card": {"topics": topics, "summary": summary}, **more}

    docs = [doc("XX-N01", "Notice 1: Station Road branch is moving", ["branch relocation", "new address"], "The Station Road branch moves to 9 Lake Road.", upcoming=True, effective="2027-01-10"),
            doc("XX-M02", "Schedule of Charges", ["fees", "cards", "transfers"], "Fees for accounts, cards and transfers."),
            doc("XX-N03", "Branch hours for the New Year", ["branch hours", "holiday schedule"], "Branches close early on 31 December.")]
    ask = lambda text, lang="en", notices=(), own=(): explain._answer_without_model(lang, text, list(notices), docs, list(own))  # noqa: E731
    moved, used = ask("Station Road er branch ta ki shore gese?", "banglish")
    assert used == ["XX-N01"] and "9 Lake Road" in moved and "2027-01-10" in moved and moved.startswith("Ei bishoye bank er nothi")
    assert ask("What is the fee for a card?")[1] == ["XX-M02"]
    offer, used = ask("New Year er cashback offer ta ki shotti?", "banglish")
    assert used == [] and "emon kono offer paoa jayni" in offer and "PIN" in offer          # never the New Year branch hours
    assert ask("amar biye kobe hobe?") is None                                             # nothing fits: no answer is invented
    own, used = ask("amar account e koto taka ache?", "banglish", own=[{"account_id": "DW-1000", "balance": 12500}])
    assert own == "Apnar account DW-1000 e 12,500 taka ache." and used == ["Account records"]
    noticed, used = ask("Is the cashback offer real?", notices=[{"title": "Cashback offer", "body": "5% cashback on bill payments until 10 January."}])
    assert used == ["notice"] and "5% cashback" in noticed                                  # the bank's own notice wins


# ---- officer corrections by similar signs -------------------------------------------------------------

def test_sign_names_do_not_depend_on_the_figures_in_the_sentence():
    a = {"suspicious": ["most of the money left within 4 minutes of arriving", "the account is only 12 days old"], "honest": []}
    b = {"suspicious": ["most of the money left within 37 minutes of arriving, leaving about 5% behind like a commission", "the account is only 80 days old"], "honest": []}
    assert sign_codes(a) == sign_codes(b) == ["MOVED_ON_FAST", "NEW_ACCOUNT"]
    assert alike(sign_codes(a), ["MOVED_ON_FAST", "NEW_ACCOUNT", "SEVERAL_STRANGERS"]) == 2 / 3
    assert alike([], []) == 1.0 and alike(["NEW_ACCOUNT"], ["KNOWN_SENDER"]) == 0.0


def test_a_correction_is_used_only_for_an_account_with_similar_signs():
    run_key, pattern = "t:R-71:1", "FREEZE|NEON|PERSONAL|UNCLEAR"
    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen) VALUES (?, 't', 'R-71', 1, 0) ON CONFLICT DO NOTHING", (run_key,))
    step(run_key, "K-1", "Judged account NB-1 (NEON)", "request sent", banks=["NEON"],
         detail={"pattern": pattern, "signals": {"suspicious": ["the account is only 20 days old"], "honest": ["the sender and this account dealt once before"]}})
    corrected = db.row("SELECT id FROM case_steps WHERE run_key=? AND case_id='K-1'", (run_key,))["id"]
    db.insert("INSERT INTO corrections (bank, run_key, case_id, step_id, decision, pattern, reason_code, note, officer, at) VALUES (?,?,?,?,?,?,?,?,?,?)",
              ("NEON", run_key, "K-1", corrected, "FREEZE", pattern, "HONEST_RECEIVER", "a tenant paying rent", "officer@neon.example", 0))
    same_signs = engine._similar_correction("NEON", pattern, ["DEALT_ONCE", "NEW_ACCOUNT"], run_key, "K-2")
    assert same_signs and same_signs["alike"] == 1.0
    different = engine._similar_correction("NEON", pattern, ["MOVED_ON_FAST", "SEVERAL_STRANGERS", "NEW_ACCOUNT"], run_key, "K-2")
    assert different["alike"] == 0.25 and different["alike"] < engine.SIMILAR_ENOUGH   # a different situation: named in the record, never applied
    assert engine._similar_correction("NEON", pattern, ["DEALT_ONCE", "NEW_ACCOUNT"], run_key, "K-1") is None                         # never its own case
    assert engine._similar_correction("DOEL", pattern, ["DEALT_ONCE", "NEW_ACCOUNT"], run_key, "K-2") is None                         # never another bank


def test_a_correction_changes_the_next_similar_decision_end_to_end_and_old_records_do_not_break_it():
    """Through the real decision function: the step stores the sign names, an officer's correction on it turns the next
    similar freeze into a watch, and a step written by the first version (a count where the names belong) is still read."""
    from app.core.records import load_case
    from app.core.trace import Holding

    run_key = "t:R-73:1"
    db.run("INSERT INTO runs (run_key, city, run_id, gen, status, starts_at, ends_at, spm, first_seen) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
           (run_key, "t", "R-73", 1, "RUNNING", at(0), "2027-01-02T00:00:00+06:00", 9, 0))

    def decide(case_id: str) -> dict:
        state = {"stolen": 20000, "story": "UNAUTHORISED", "caller_owns": True, "accounts": {}, "transfers": {"TX-1": {"amount": 20000}}}
        case = new_case(run_key, case_id, "THEFT", "BCB", "C-" + case_id, state, "")
        held = Holding(account_id="NB-7000", bank="NEON", hop=1, inflows={"TX-1": 20000}, senders={"TX-1": "BC-1000"}, arrival=at(1),
                       received=20000, resting=20000, available=30000,
                       info={"type": "PERSONAL", "opened": "2026-12-20", "balance": 30000, "freezes": [], "monthly": [], "view": "FULL"},
                       history=[move("TX-1", 1, "IN", 20000, "BC-1000", "BCB")])
        return asyncio.run(engine._decide_and_freeze(case, held, at(10), closing=True))

    first = decide("K-1")
    assert first["decision"] == "FREEZE"
    judged = db.row("SELECT id, detail FROM case_steps WHERE run_key=? AND case_id='K-1' ORDER BY id DESC LIMIT 1", (run_key,))
    detail = db.loads(judged["detail"], {})
    assert detail["signs"] == ["NEW_ACCOUNT"] and detail["pattern"] == "FREEZE|NEON|PERSONAL|UNCLEAR"       # names, never a count
    db.insert("INSERT INTO corrections (bank, run_key, case_id, step_id, decision, pattern, reason_code, note, officer, at) VALUES (?,?,?,?,?,?,?,?,?,?)",
              ("NEON", run_key, "K-1", judged["id"], "FREEZE", detail["pattern"], "HONEST_RECEIVER", "a new tenant, known to the branch", "officer@neon.example", 0))
    second = decide("K-2")
    assert second["decision"] == "WATCH" and second.get("correction")
    told = db.loads(db.row("SELECT reasons FROM case_steps WHERE run_key=? AND case_id='K-2' ORDER BY id DESC LIMIT 1", (run_key,))["reasons"], [])
    assert any("Officer correction" in r and "100% of the signs" in r for r in told)
    db.run("UPDATE case_steps SET detail=? WHERE id=?", (db.dumps({**detail, "signs": 1}), judged["id"]))     # as the first version stored it
    assert decide("K-3")["decision"] == "WATCH"
    assert load_case(run_key, "K-3") is not None
    # a correction that does not change the decision is still used and shown, and the step is flagged for a person
    db.insert("INSERT INTO corrections (bank, run_key, case_id, step_id, decision, pattern, reason_code, note, officer, at) VALUES (?,?,?,?,?,?,?,?,?,?)",
              ("NEON", run_key, "K-1", judged["id"], "FREEZE", detail["pattern"], "WRONG_RULE", "the circular applied, not the manual", "officer@neon.example", 1))
    kept = decide("K-4")
    assert kept["decision"] == "FREEZE" and kept.get("correction")
    last = db.row("SELECT reasons, unsure, basis FROM case_steps WHERE run_key=? AND case_id='K-4' ORDER BY id DESC LIMIT 1", (run_key,))
    assert "Decision kept" in last["reasons"] and "an officer corrected a similar decision" in last["unsure"]
    assert last["basis"] == "CN-02"                                           # every decision step names the document it rests on
    # the same kind of decision on an account with other signs: the correction is named as considered, and changes nothing
    db.run("UPDATE case_steps SET detail=? WHERE id=?", (db.dumps({**detail, "signs": ["MOVED_ON_FAST", "SEVERAL_STRANGERS", "OTHER_VICTIMS"]}), judged["id"]))
    apart = decide("K-5")
    assert apart["decision"] == "FREEZE" and apart.get("correction_considered") and not apart.get("correction")
    shown = db.row("SELECT reasons FROM case_steps WHERE run_key=? AND case_id='K-5' ORDER BY id DESC LIMIT 1", (run_key,))["reasons"]
    assert "considered and not applied" in shown and "0% of the signs" in shown


def test_a_caller_whose_transfer_was_never_found_is_not_told_the_account_is_not_theirs():
    from app.core import explain

    run_key = "t:R-74:1"
    db.run("INSERT INTO runs (run_key, city, run_id, gen, status, starts_at, ends_at, spm, first_seen) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
           (run_key, "t", "R-74", 1, "RUNNING", at(0), "2027-01-02T00:00:00+06:00", 9, 0))
    reasons = ["No transfer matching the report exists in the bank records."]
    own = new_case(run_key, "K-1", "THEFT", "BCB", "C-1", {"language": "en", "transfers": {}, "messages": ["M-1"]}, "")
    to_owner, _ = asyncio.run(explain.closing_texts(own, "REJECTED", reasons, [], use_model=False))
    assert to_owner != explain.NOT_OWNER["en"] and "not yours" not in to_owner
    other = new_case(run_key, "K-2", "THEFT", "BCB", "C-2", {"language": "en", "transfers": {}, "messages": ["M-2"], "speaks_for_someone_else": True}, "")
    to_other, _ = asyncio.run(explain.closing_texts(other, "REJECTED", reasons, [], use_model=False))
    assert to_other == explain.NOT_OWNER["en"]                                # someone reporting for another person still gets the safe text


def test_a_recent_sim_change_is_noted_and_never_counted_as_a_warning_sign():
    """City Notice 2, section 4. Two real signs plus a SIM change must not become the three signs that outweigh an honest history."""
    from app.core.trace import Holding, assess

    now = at(30)
    shop = Holding(account_id="BC-9000", bank="BCB", hop=2, arrival=at(1), inflows={"TX-9": 30000}, senders={"TX-9": "NB-1"}, received=30000,
                   moved=29000, resting=1000, first_out_minutes=5,
                   info={"type": "BUSINESS", "opened": "2018-01-01", "sim_changed": "2026-12-31", "balance": 1000, "freezes": [],
                         "monthly": [{"month": "2026-11", "in": 5000, "out": 5000, "count": 9}, {"month": "2026-12", "in": 5000, "out": 5000, "count": 9},
                                     {"month": "2027-01", "in": 40000, "out": 39000, "count": 3}]},
                   history=[{"ref": "TX-7", "at": "2026-12-05T11:00:00+06:00", "dir": "IN", "amount": 2500, "other": "NB-1", "other_bank": "NEON"},
                            {"ref": "TX-8", "at": "2026-12-19T11:00:00+06:00", "dir": "IN", "amount": 2500, "other": "NB-1", "other_bank": "NEON"},
                            move("TX-9", 1, "IN", 30000, "NB-1")])
    judged = assess(shop, None, now)
    assert len(judged["suspicious"]) == 2 and not any("SIM" in x for x in judged["suspicious"])
    assert judged["notes"] and "SIM" in judged["notes"][0]
    assert judged["verdict"] == "HONEST"                       # a receiver the sender has paid before is not frozen because its owner lost a phone
    assert "SIM_CHANGED" not in sign_codes(judged)


# ---- four situations for the tracer ---------------------------------------------------------------------

def at(minute: int) -> str:
    return f"2027-01-01T23:{minute:02d}:00+06:00"


def move(ref: str, minute: int, direction: str, amount: int, other: str, bank: str = "NEON") -> dict:
    return {"ref": ref, "at": at(minute), "dir": direction, "amount": amount, "other": other, "other_bank": bank}


class Ledger:
    """A city of accounts given as {id: (balance now, transfers newest first)}; `frozen` adds an active freeze."""

    def __init__(self, accounts: dict, frozen: dict | None = None):
        self.accounts, self.frozen = accounts, frozen or {}

    async def account(self, run_id, account_id):
        freezes = [{"status": "ACTIVE", "amount": self.frozen[account_id]}] if account_id in self.frozen else []
        return {"account_id": account_id, "view": "FULL", "balance": self.accounts[account_id][0], "freezes": freezes}

    async def account_transfers(self, run_id, account_id, since=None):
        return self.accounts[account_id][1]

    async def transfer(self, run_id, ref):
        return None


ROOT = {"ref": "TX-1", "at": at(1), "amount": 50000, "from_account": "BC-1000", "from_bank": "BCB", "to_account": "NB-2000", "to_bank": "NEON"}


def follow(accounts: dict, frozen: dict | None = None) -> dict:
    return asyncio.run(trace(Ledger(accounts, frozen), "R-1", [ROOT]))


def accounted(holdings: dict) -> int:
    """Stolen money that rests somewhere or left as cash: it must always equal what was stolen."""
    return sum(h.resting + h.cash_out for h in holdings.values())


def test_a_split_is_followed_and_no_money_is_invented():
    holdings = follow({
        "NB-2000": (1000, [move("TX-3", 5, "OUT", 20000, "OH-4000", "OHB"), move("TX-2", 4, "OUT", 30000, "DW-3000", "DOEL"), move("TX-1", 1, "IN", 50000, "BC-1000", "BCB")]),
        "DW-3000": (30500, [move("TX-2", 4, "IN", 30000, "NB-2000")]),
        "OH-4000": (5000, [move("TX-4", 9, "OUT", 20000, "CASH", "CASH"), move("TX-3", 5, "IN", 20000, "NB-2000")]),
    })
    assert accounted(holdings) == 50000
    assert holdings["NB-2000"].resting == 1000 and holdings["NB-2000"].moved == 49000        # the 1,000 Tk it had before left first
    assert holdings["DW-3000"].resting == 29000 and holdings["OH-4000"].cash_out == 15000    # each account's own money is never counted
    assert all(h.resting <= h.info["balance"] for h in holdings.values())                    # never more than an account holds


def test_a_later_honest_deposit_is_never_counted_as_stolen():
    """50,000 came, 40,000 left as cash, then someone honest paid in 30,000: only 10,000 of the 40,000 there is stolen."""
    holdings = follow({"NB-2000": (40000, [move("TX-3", 10, "IN", 30000, "SK-9000", "SKY"), move("TX-2", 5, "OUT", 40000, "CASH", "CASH"),
                                           move("TX-1", 1, "IN", 50000, "BC-1000", "BCB")])})
    assert (holdings["NB-2000"].resting, holdings["NB-2000"].cash_out) == (10000, 40000)


def test_cash_the_owner_takes_from_their_own_money_is_not_a_cash_out_of_the_theft():
    """A freeze holds the 50,000; the owner takes 3,000 of the 5,000 that was theirs before. Nothing stolen has left."""
    holdings = follow({"NB-2000": (52000, [move("TX-2", 30, "OUT", 3000, "CASH", "CASH"), move("TX-1", 1, "IN", 50000, "BC-1000", "BCB")])},
                      frozen={"NB-2000": 50000})
    h = holdings["NB-2000"]
    assert (h.resting, h.cash_out, h.moved) == (50000, 0, 0)
    assert h.available == 2000                                                              # what a new freeze could still take


def test_money_that_circles_back_ends_the_trace_and_is_counted_once():
    holdings = follow({
        "NB-2000": (50000, [move("TX-3", 6, "IN", 50000, "DW-3000", "DOEL"), move("TX-2", 4, "OUT", 50000, "DW-3000", "DOEL"), move("TX-1", 1, "IN", 50000, "BC-1000", "BCB")]),
        "DW-3000": (0, [move("TX-3", 6, "OUT", 50000, "NB-2000"), move("TX-2", 4, "IN", 50000, "NB-2000")]),
    })
    assert accounted(holdings) == 50000 and holdings["NB-2000"].resting == 50000 and holdings["DW-3000"].resting == 0


# ---- the order of waiting requests -----------------------------------------------------------------------

def test_when_a_bank_comes_back_the_freeze_is_sent_before_the_watch():
    run_key = "t:R-72:1"
    db.run("INSERT INTO runs (run_key, city, run_id, gen, status, starts_at, ends_at, spm, first_seen) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
           (run_key, "t", "R-72", 1, "RUNNING", at(0), "2027-01-02T00:00:00+06:00", 9, 0))
    case = new_case(run_key, "K-1", "THEFT", "OHB", "C-1", {}, "")
    sent: list[str] = []

    class Bank:
        def __init__(self):
            self.up = False

        async def account(self, run_id, account_id):
            return None

        async def start_action(self, run_id, case_id, body, idem):
            if not self.up:
                from app.city.client import CityError
                raise CityError(503, "BANK_UNAVAILABLE", "down")
            sent.append(body["type"])
            return {"action_id": "A-" + str(len(sent)), "ready_at": at(6)}

    bank = Bank()

    async def play():
        await engine.issue(case, "WATCH_ACCOUNT", {"account_id": "OH-1", "minutes": 30}, "watch:OH-1", "test", ["OHB"])
        await engine.issue(case, "REQUEST_FREEZE", {"account_id": "OH-1", "amount": 5000, "basis": "OH-M05", "evidence": ["TX-1"]}, "freeze:OH-1:0", "test", ["OHB"])
        db.run("UPDATE actions SET created=created-10 WHERE run_key=?", (run_key,))
        outbox._not_before.clear()
        bank.up = True
        await outbox.deliver(run_key)

    real_engine, real_outbox = engine.city, outbox.city
    engine.city = outbox.city = bank
    try:
        asyncio.run(play())
    finally:
        engine.city, outbox.city = real_engine, real_outbox
    assert sent == ["REQUEST_FREEZE", "WATCH_ACCOUNT"]                                                      # queued watch first, sent freeze first


# ---- closing texts ---------------------------------------------------------------------------------------------

def test_closing_texts_fit_the_caller_and_carry_the_figures():
    from app.core import explain
    from app.core.records import save_case

    run_key = "t:R-77:1"
    db.run("INSERT INTO runs (run_key, city, run_id, gen, status, starts_at, ends_at, spm, first_seen) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
           (run_key, "t", "R-77", 1, "RUNNING", at(0), "2027-01-02T00:00:00+06:00", 9, 0))
    theft = new_case(run_key, "K-1", "THEFT", "DOEL", "C-1", {"language": "banglish", "caller_owns": True, "stolen": 60000, "messages": ["M-1"],
                     "transfers": {"TX-1": {"ref": "TX-1", "amount": 60000, "at": at(1), "from_account": "DW-1000", "to_account": "NB-2000"}},
                     "map": {"nodes": [{"account": "NB-2000", "cash_out": 16740, "resting": 42778, "frozen": 42778, "decision": "FREEZE"},
                                       {"account": "SK-3000", "cash_out": 0, "resting": 482, "frozen": 0, "decision": "NO_FREEZE"}], "edges": []}}, "")
    db.run("INSERT INTO freezes (run_key, freeze_id, case_id, account_id, bank, amount, kind, status, basis) VALUES (?,?,?,?,?,?,?,?,?)",
           (run_key, "FZ-1", "K-1", "NB-2000", "NEON", 42778, "PERMANENT", "ACTIVE", "NB-M03"))
    text, report = asyncio.run(explain.closing_texts(theft, "PARTIAL", ["Reported: 60,000 Tk."], [], use_model=True))     # Banglish: never a model
    assert text.startswith("Apnar report kora takar ekta ongsho freeze kora geche")
    assert "60,000 takar modhye: 42,778 taka sthayi bhabe freeze kora ache, 16,740 taka" in text and "482 taka ekjon shot grahoker" in text
    assert "NB-2000" not in text and "SK-3000" not in text                                   # amounts only, never another person's account
    release = new_case(run_key, "K-2", "RELEASE", "NEON", "C-2", {"language": "banglish", "caller_owns": True, "messages": ["M-2"],
                       "freeze": {"freeze_id": "FZ-1", "account_id": "NB-2000", "amount": 42778, "basis": "NB-M03"}}, "")
    refused, _ = asyncio.run(explain.closing_texts(release, "RELEASE_REFUSED", ["The sender never paid this account before."], [], use_model=True))
    assert refused == explain.OUTCOME_TEXT["banglish"]["RELEASE_REFUSED"] and "GD" not in refused    # an account owner is never sent to the police
    assert "refund" not in explain._facts(release, "RELEASE_REFUSED", [], []) and "police" not in explain._NEXT_STEP["RELEASED"].split(";")[0]
    assert "GD" not in explain.SHARED["banglish"] and "police" not in explain.SHARED["en"]    # the shared text no longer asks for a report already on file
    save_case(theft)


# ---- what another bank may see --------------------------------------------------------------------------------

def test_another_bank_in_the_case_does_not_read_the_callers_own_words():
    from app.api import views
    from app.core.records import save_case

    run_key = "t:R-76:1"
    db.run("INSERT INTO runs (run_key, city, run_id, gen, first_seen) VALUES (?, 't', 'R-76', 1, 0) ON CONFLICT DO NOTHING", (run_key,))
    case = new_case(run_key, "K-1", "THEFT", "BCB", "C-1", {}, "")
    case["banks"] = ["BCB", "NEON"]
    save_case(case)
    said = "The customer says a man who called himself a bank officer took the code."
    step(run_key, "K-1", "Caller's answer for HOW_IT_HAPPENED", said, reasons=["A statement is a claim; it is checked against the bank records."], banks=["BCB", "NEON"])
    step(run_key, "K-1", "Read the file gd-copy.pdf", "verified: a police report for 46,000 Tk", reasons=["Kind of file: police report."], evidence=["F-1"], banks=["BCB", "NEON"])
    step(run_key, "K-1", "Asked NEON to freeze 46,000 Tk on NB-7000", "request sent under NB-C14", reasons=["two warning signs"], basis="NB-C14", banks=["NEON"])

    def seen(bank):
        return {x["step"]: x for x in views.case_detail(run_key, "K-1", bank)["steps"]}

    own, other, admin = seen("BCB"), seen("NEON"), seen(None)
    assert own["Caller's answer for HOW_IT_HAPPENED"]["result"] == said and admin["Read the file gd-copy.pdf"]["evidence"] == ["F-1"]
    hidden = other["Caller's answer for HOW_IT_HAPPENED"]
    assert hidden["result"] == views.CALLER_WORDS_NOTE and hidden["reasons"] == [] and hidden["reduced"]
    assert other["Read the file gd-copy.pdf"]["evidence"] == [] and "police report" not in other["Read the file gd-copy.pdf"]["result"]
    assert other["Asked NEON to freeze 46,000 Tk on NB-7000"]["basis"] == "NB-C14"        # its own steps stay in full


# ---- the front-end file route ------------------------------------------------------------------------------

def test_the_file_route_never_serves_a_file_outside_the_front_end_folder():
    from pathlib import Path
    from app import main

    page = Path(main._static / "index.html").resolve()
    for path in ("../.env", "../README.md", "..\\README.md", "../backend/app/config.py", "assets/../../Dockerfile", "/etc/passwd", "C:/Windows/win.ini"):
        assert Path(asyncio.run(main.spa(path)).path).resolve() == page, path
    inside = asyncio.run(main.spa("assets/js/app.js"))
    assert Path(inside.path).resolve() == (main._static / "assets" / "js" / "app.js").resolve()


# ---- the bank's own notice wins ------------------------------------------------------------------------

def test_a_notice_about_what_is_asked_is_the_only_thing_the_model_is_given(monkeypatch):
    """Seen on the deployed service (R-121): with the notice "10 AM to 1 PM" and an older paper "10 to 4" side by side the model took the paper."""
    from app.core import explain

    asked = []

    async def model(purpose, system, user, schema, **how):
        asked.append(user)
        return {"answer": "x", "documents_used": ["BC-N21"], "could_answer": True}
    monkeypatch.setattr(explain, "ask_json", model)
    ask = lambda text: asyncio.run(explain.answer_question("t:R-481:1", "BCB", text, {"language": "banglish", "question": text}, [], TODAY, {}))  # noqa: E731
    db.run("DELETE FROM notices WHERE bank='BCB'")
    db.run("INSERT INTO notices (bank, title, body, updated) VALUES ('BCB', 'Sunday opening hours', 'This Sunday our branches are open from 10 AM to 1 PM only.', 0)")
    try:
        assert ask("Robibar bank khola thakbe? koyta theke?")[1] == ["notice"]
        assert "1 PM" in asked[-1] and "BC-N21" not in asked[-1]
        assert ask("debit card er fee koto?")[1] == ["BC-N21"] and "Document " in asked[-1]         # about something else: the documents answer
    finally:
        db.run("DELETE FROM notices WHERE bank='BCB'")
    ask("Robibar bank khola thakbe? koyta theke?")
    assert "Document " in asked[-1] and "1 PM" not in asked[-1]          # the notice is gone: the next answer follows at once
