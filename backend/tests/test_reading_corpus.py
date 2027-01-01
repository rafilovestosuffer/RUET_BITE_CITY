"""Tests of the reader that works WITHOUT a model (keywords and patterns) on the corpus in reading_corpus.py: one test per case and field.

A text or a field the keyword reader cannot be expected to get right is marked in the corpus with a reason and is skipped here
with that reason (`pytest -rs` lists them). The real model is held to every case of the corpus; that is measured outside the
unit tests, because it needs a key and costs money.

Run from the backend folder: ..\\.venv\\Scripts\\python.exe -m pytest -q tests/test_reading_corpus.py
They use a throw-away SQLite file, so no server, no city and no model are needed.
"""
import asyncio
import os
import tempfile

os.environ["DATABASE_URL"] = ""
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="goldenhour-test-"))

import pytest  # noqa: E402

from app.core import understand  # noqa: E402
from reading_corpus import CASES  # noqa: E402

LISTS = {"refs": "transfer_refs", "amounts": "amounts"}      # corpus field -> field of the reading; order and repeats do not matter


def fits(field: str, want, read: dict) -> bool:
    """Is this field of a reading one the corpus accepts? A tuple in the corpus lists several fair readings."""
    if field in LISTS:
        return sorted(set(read.get(LISTS[field]) or [])) == sorted(want)
    return read.get(field) in (want if isinstance(want, tuple) else (want,))


def read_without_a_model(case: dict, monkeypatch) -> dict:
    async def no_answer(*args, **kwargs):
        return None

    monkeypatch.setattr(understand, "ask_json", no_answer)
    if case["kind"] == "statement":
        return asyncio.run(understand.read_statement(case["asked"], case["text"], {}))
    return asyncio.run(understand.read_message(case["text"], {}))


def _checks() -> list:
    found = []
    for case in CASES:
        out_of_reach = case.get("no_model", ())
        for field in case["expect"]:
            skipped = out_of_reach is False or field in out_of_reach
            marks = [pytest.mark.skip(reason=f"{case['id']} {field}: {case['no_model_why']}")] if skipped else []
            found.append(pytest.param(case, field, id=f"{case['id']}-{field}", marks=marks))
    return found


@pytest.mark.parametrize("case, field", _checks())
def test_a_text_is_read_without_a_model(case, field, monkeypatch):
    read = read_without_a_model(case, monkeypatch)
    want = case["expect"][field]
    assert fits(field, want, read), f"{field}: wanted {want}, read {read.get(LISTS.get(field, field))}. {case['why']} Text: {case['text'][:200]}"


def test_the_corpus_is_well_formed():
    """Every id once, every field one the reader returns, and a reason wherever something is skipped."""
    assert len({c["id"] for c in CASES}) == len(CASES)
    for case in CASES:
        schema = (understand.MESSAGE_SCHEMA if case["kind"] == "message" else understand.STATEMENT_SCHEMA)["properties"]
        assert case["why"] and case["expect"] and (case["kind"] == "message" or case["asked"]), case["id"]
        assert ("no_model" in case) == bool(case.get("no_model_why")), case["id"]
        assert set(case.get("no_model") or ()) <= set(case["expect"]), case["id"]
        for field, want in case["expect"].items():
            kind = schema[LISTS.get(field, field)]
            for value in (want if isinstance(want, tuple) else (want,)):
                assert "enum" not in kind or value in kind["enum"], (case["id"], field, value)
