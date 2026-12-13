"""Exercise the real proposal selection and desk hand-off on a tiny in-memory history."""
from types import SimpleNamespace

import pandas as pd
import pytest

from orkestra import discover, orchestra
from orkestra.backtest import BacktestResult
from orkestra.model import ScriptedModel


@pytest.fixture
def app_desk(monkeypatch):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    from backend import check, work
    monkeypatch.setattr(check, "PREVIEW", False)
    monkeypatch.setattr(check, "ensure_db", lambda: True)
    board = dict(run=1, entries=[], running=True)
    flow = dict(confirmed=True, question=None, answer=None)
    for module in (check, work):
        monkeypatch.setattr(module, "board", board)
        monkeypatch.setattr(module, "flow", flow)
    monkeypatch.setattr(work.runtime, "desk", lambda *_: pytest.fail("unexpected gate write"))
    procedure = dict(company="insurance_claims", record="ClaimPayment", date="issued_date", steps=[], job="Pay a claim")
    return check, work, procedure


@pytest.fixture
def desk(app_desk, monkeypatch):

    class Graph:
        def q(self, query):
            if query == "CALL db.labels()":
                return {"label": ["Claim", "SIUInvestigation", "BankAccount", "Claimant"]}
            if "AS things" in query:
                return pd.DataFrame({"record": ["flagged", "normal"], "things": [2, 1]})
            return pd.DataFrame({"record": ["flagged", "normal"], "date": ["2026-01-15"] * 2,
                                 "opened_date": ["2026-01-01"] * 2, "closed_date": [None, "2026-01-10"]})

    monkeypatch.setattr(orchestra, "Graph", lambda _: Graph())
    monkeypatch.setattr(discover, "_date_props", lambda _: {"opened_date", "closed_date"})
    for name in ("neighbours", "contrasts", "detail_fields", "date_fields"):
        monkeypatch.setattr(orchestra, name, lambda *_: {})
    monkeypatch.setattr(orchestra, "MAX_ROUNDS", 1)
    monkeypatch.setattr(orchestra, "count_records", lambda *_: 2)
    rep = SimpleNamespace(records={"record": ["flagged"]}, amount=100, control="siu_hold")
    monkeypatch.setattr(orchestra, "reproduce", lambda *_: rep)
    monkeypatch.setattr(orchestra, "backtest", lambda _, rule, *_args:
                        BacktestResult(rule.code, 2, 1, 1, 0, int(rule.code.endswith("exists")), 100, 0, None))
    return app_desk


@pytest.mark.parametrize("guess,word", [
    ({"path": ["Claim", "SIUInvestigation"], "kind": "exists"}, "exists"),
    ({"path": ["BankAccount", "Claimant"], "kind": "count", "min_count": 2}, "BankAccount"),
])
def test_unsupported_winner_cannot_be_approved_on_the_desk(desk, monkeypatch, guess, word):
    check, work, procedure = desk
    monkeypatch.setattr(ScriptedModel, "DETECTIVES", [[dict(guess, why="open investigation")] * 5])
    # Unrestricted analyses can still ask about this broader condition.
    generic = orchestra.run(procedure, "f_hold")
    assert generic["question"] and word in generic["rule"]
    check._run_orchestra(procedure, False)
    entries = check.board["entries"]
    assert not any(e["kind"] == "question" for e in entries)
    assert entries[-1]["kind"] == "error" and "desk" in entries[-1]["text"]
    assert check.flow["question"] is None and not check.board["running"]
    assert not work.api_answer({"run": 1, "decision": "yes"})["ok"]


@pytest.mark.parametrize("change", [
    {"kind": "started"}, {"kind": "all_of"}, {"path": ("Claim", "Complaint")},
    {"start": "issued_date"}, {"end": "opened_date"},
])
def test_desk_requires_exact_condition(desk, change):
    check, _, _ = desk
    fields = dict(path=("Claim", "SIUInvestigation"), kind="open", start="opened_date", end="closed_date")
    with pytest.raises(ValueError, match="payment desk"):
        check._require_desk_rule(discover.Condition(**(fields | change)))


@pytest.mark.parametrize("repair", [None, "blank_end_is_open", "compare_by_day", "unreadable_end_is_open"])
def test_open_investigation_still_reaches_approval(desk, monkeypatch, repair):
    check, work, procedure = desk
    original = ScriptedModel.ask

    def ask(self, role, instructions, payload):
        if role == "fixer":
            return {"repairs": [repair]}
        return original(self, role, instructions, payload)

    def judge(graph, rule, condition, record, date, cases, tag):
        for case in cases:
            hold = orchestra.attack.auditor(case)
            missed = repair is not None and tag == "1" and case["linked"][0]["ended_blank"]
            case.update(won=missed, should_hold=hold, held=hold and not missed)
        return cases

    monkeypatch.setattr(ScriptedModel, "ask", ask)
    monkeypatch.setattr(orchestra.attack, "duel_round", judge)
    check._run_orchestra(procedure, False)
    assert work.current_run({"run": 1})
    if repair:
        assert any(e.get("repaired") and orchestra.attack.REPAIRS[repair] in e["text"] for e in check.board["entries"])
    assert any(e["kind"] == "question" and e["duel_verified"] for e in check.board["entries"])
    reject_at_desk(work, monkeypatch)


def reject_at_desk(work, monkeypatch):
    calls = []
    monkeypatch.setattr(work.runtime, "desk", lambda path, body: calls.append((path, body)) or {"gate": False})
    assert work.api_answer({"run": 1, "decision": "no"})["rule_on"] is False
    assert calls == [("/api/gate", {"on": False})]


def test_graph_scripted_f_hold_can_still_be_rejected(g, app_desk, monkeypatch):
    check, work, procedure = app_desk
    monkeypatch.setattr(orchestra, "Graph", lambda _: g)
    check._run_orchestra(procedure, False)
    assert work.current_run({"run": 1})
    assert any(e.get("repaired") for e in check.board["entries"])
    reject_at_desk(work, monkeypatch)
