"""Only a returned and scored live guess can confirm AI use on the board."""
from types import SimpleNamespace

import pytest

from orkestra import orchestra
from orkestra.discover import Condition
from orkestra.model import LiveModel, ScriptedModel


@pytest.mark.parametrize("source", ["live", "scripted", "failed", "rejected"])
def test_live_reply_marker(monkeypatch, source):
    # Keep the real orchestration and board, without graph or provider calls.
    monkeypatch.setattr(orchestra, "SEATS", 1)
    monkeypatch.setattr(orchestra, "MAX_ROUNDS", 1)
    monkeypatch.setattr(orchestra, "Graph", lambda name: object())
    records = {"record": ["claim"]}
    monkeypatch.setattr(orchestra, "reproduce", lambda *args: SimpleNamespace(records=records, amount=1))
    monkeypatch.setattr(orchestra, "count_records", lambda *args: 1)
    for name in ("neighbours", "contrasts", "detail_fields", "date_fields"):
        monkeypatch.setattr(orchestra, name, lambda *args: {})

    def ask(*args):
        if source == "failed":
            raise TimeoutError
        return {"path": ["Claim"], "kind": "exists"}

    def score(*args):
        if source == "rejected":
            raise ValueError
        return Condition(("Claim",), "exists", missed=1)

    monkeypatch.setattr(orchestra, "score_guess", score)
    monkeypatch.setattr(LiveModel, "ask", ask)
    model = ScriptedModel() if source == "scripted" else LiveModel.__new__(LiveModel)
    result = orchestra.run({"company": "sample", "record": "Payment", "date": "date",
                            "steps": [], "job": "test"}, "sample", model)
    markers = [e["live_reply"] for e in result["board"] if e["kind"] == "guess"]
    assert markers == {"live": [True], "scripted": [False], "failed": [], "rejected": []}[source]
