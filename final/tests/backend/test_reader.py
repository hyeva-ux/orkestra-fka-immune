"""Offline policy evidence checks through the Reader's public result."""
from types import SimpleNamespace

import pytest

from backend.docs import BOOK, handbook
from orkestra import reader


def read_with(reply, url="https://sample.invalid/handbook"):
    return reader.read(url, "Hold payments during an open investigation.",
                       SimpleNamespace(ask=lambda *_: reply))


def test_private_handbook_requires_the_exception_and_supplies_its_own_heading(monkeypatch):
    monkeypatch.setenv("ORKESTRA_PRIVATE", "1")
    monkeypatch.setenv("DESK_URL", "https://team--harbourline-payments.modal.run")
    monkeypatch.setattr(reader, "secret", lambda *_: pytest.fail("unexpected provider lookup"))
    policy = next(row for row in BOOK["requirements"] if row["name"] == "No payment on an open SIU referral")
    sentence = policy["text"]
    prefix, exception = sentence.split(" unless ")
    result = read_with({
        "same": [{"quote": prefix}, {"quote": sentence, "heading": "Invented clause 999"}],
        "limits": [{"quote": prefix + "."}, {"quote": exception}],
    }, "https://team--harbourline-docs.modal.run/d/claims-and-payments-handbook")
    assert result["via"] == "the bundled private handbook"
    assert result["same"] == [{"quote": sentence, "heading": policy["source"], "why": ""}]
    assert result["limits"] == [] and result["dropped"] == 3


def test_all_bundled_requirements_and_steps_keep_their_text_and_section():
    passages = reader._passages(reader._plain_text(handbook().body.decode()))
    for row in BOOK["requirements"]:
        assert passages[row["text"].casefold()] == (row["text"], row["source"])
    for procedure in BOOK["procedures"]:
        for step in procedure["steps"]:
            assert passages[step.casefold()] == (step, procedure["name"])


def test_wrapped_markdown_keeps_the_correct_section_and_rejects_a_partial_line(monkeypatch):
    text = ("## Payments\n- **Timing.** Release the payment within ten days\n"
            "unless an investigation is open.\n\n## Appeals\nStaff may appeal a decision.")
    monkeypatch.setattr(reader, "fetch", lambda _: (text, "Firecrawl"))
    result = read_with({"limits": [
        {"quote": "Release the payment within ten days"},
        {"quote": "Release the payment within ten days unless an investigation is open.",
         "heading": "Appeals", "why": "The deadline has an exception."},
    ]})
    assert result["dropped"] == 1
    assert result["limits"] == [{"quote": "Release the payment within ten days unless an investigation is open.",
                                 "heading": "Payments", "why": "The deadline has an exception."}]


def test_long_direct_read_keeps_the_whole_sentence_without_inventing_a_heading(monkeypatch):
    sentence = "Do not pay " + "the claimant or " * 17 + "the supplier unless the SIU lead approves."
    text = reader._plain_text(f"<p>{sentence}</p>")
    monkeypatch.setattr(reader, "fetch", lambda _: (text, "a direct read"))
    result = read_with({"same": [{"quote": sentence, "heading": "Invented"}]})
    assert result["same"] == [{"quote": sentence, "heading": "", "why": ""}]


def test_repeated_sentence_cannot_prove_a_section(monkeypatch):
    sentence = "Check for an open investigation."
    text = f"# Payments\n{sentence}\n# Reviews\n{sentence}"
    monkeypatch.setattr(reader, "fetch", lambda _: (text, "Firecrawl"))
    result = read_with({"same": [{"quote": sentence, "heading": "Payments"}]})
    assert result["same"] == [{"quote": sentence, "heading": "", "why": ""}]
