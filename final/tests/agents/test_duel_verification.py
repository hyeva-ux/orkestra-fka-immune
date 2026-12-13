"""Verify the final decision with scripted seats and no graph, desk or provider."""
from types import SimpleNamespace

import pytest

from orkestra import orchestra
from orkestra.backtest import BacktestResult
from orkestra.discover import Condition
from orkestra.model import ScriptedModel


@pytest.mark.parametrize("scenario,clean", [
    ("complete", True),
    ("unknown expectation", True),
    ("no cases", False),
    ("missing seat", False),
    ("partial judgment", False),
    ("unsupported", False),
    ("unresolved", False),
    ("false hold", False),
    ("empty retest", False),
    ("different retest", False),
    ("verified repair", True),
    ("two repairs missing first case", False),
    ("two repairs verified", True),
])
def test_clean_requires_a_verified_final_rule(monkeypatch, scenario, clean):
    class Model(ScriptedModel):
        fixes = 0

        def ask(self, role, instructions, payload):
            if role == "attacker":
                if scenario == "no cases" or (scenario == "empty retest" and payload["round"] == 2):
                    return {"cases": []}
                if scenario == "missing seat" and payload["seat"] == 2:
                    raise TimeoutError
                if scenario == "different retest" and payload["round"] == 2 and payload["seat"] == 2:
                    payload = dict(payload, seat=1)
                if scenario == "two repairs missing first case" and payload["round"] == 3 and payload["seat"] == 2:
                    payload = dict(payload, seat=1)
                if scenario == "false hold" and payload["seat"] == 0:
                    # The displayed failure is the second case. Two failures still count as one seat.
                    scripted = super().ask
                    return {"cases": [scripted(role, instructions, dict(payload, seat=i))["cases"][0] for i in (0, 1, 3)]}
            if role == "fixer" and scenario in {"unresolved", "false hold"}:
                return {"repairs": []}
            if role == "fixer" and scenario.startswith("two repairs"):
                self.fixes += 1
                return {"repairs": ["blank_end_is_open" if self.fixes == 1 else "compare_by_day"]}
            return super().ask(role, instructions, payload)

    def judge(graph, rule, condition, record, date, cases, tag):
        needs_repair = scenario in {"unresolved", "empty retest", "different retest", "verified repair"}
        for case in cases:
            should_hold = orchestra.attack.auditor(case)
            missed = needs_repair and tag == "1" and case["linked"][0]["ended_blank"]
            if scenario.startswith("two repairs"):
                missed = (tag == "1" and case["linked"][0]["ended_blank"]) or (tag == "2" and case is cases[0])
            false_hold = scenario == "false hold" and not should_hold
            case.update(won=missed or false_hold, should_hold=should_hold, held=false_hold or (should_hold and not missed))
        if scenario == "unknown expectation":
            cases[0].pop("should_hold")
        return cases[:1] if scenario == "partial judgment" else cases

    posted = []
    monkeypatch.setattr(orchestra, "_post", lambda base, path, body: posted.append(body))
    monkeypatch.setattr(orchestra, "Graph", lambda *_: object())
    rep = SimpleNamespace(records={"record": ["payment"]}, amount=1, control="sample")
    monkeypatch.setattr(orchestra, "reproduce", lambda *_: rep)
    monkeypatch.setattr(orchestra, "count_records", lambda *_: 20)
    for name in ("neighbours", "contrasts", "detail_fields", "date_fields"):
        monkeypatch.setattr(orchestra, name, lambda *_: {})
    condition = Condition(("Claim", "SIUInvestigation"), "open", "opened_date", "closed_date", stopped=1)
    if scenario == "unsupported":
        condition = Condition(("Claim",), "exists", stopped=1)
    monkeypatch.setattr(orchestra, "score_guess", lambda *_: condition)
    monkeypatch.setattr(orchestra.attack, "duel_round", judge)
    monkeypatch.setattr(orchestra, "backtest", lambda *_: BacktestResult("sample", 20, 1, 1, 0, 0, 1, 0, None))

    result = orchestra.run({"company": "sample", "record": "Payment", "date": "date",
                            "steps": [], "job": "Pay a claim"}, "sample", Model(), desk="mock")
    assert result["status"] == ("ready to ask" if clean else "ask, with the trade-off")
    assert posted[0]["clean"] is clean
    assert result["question"]
    assert result["board"][-1]["text"].startswith("Waiting for the expert" if clean else "No clean answer")
    question = result["board"][-2]
    assert question["kind"] == "question" and question["duel_verified"] is clean
    assert question["attacker_wins"] == result["duel"]["attacker_wins"]
    attacks = [e for e in result["board"] if e["kind"] == "attack"]
    if scenario == "complete":
        assert [e["should_hold"] for e in attacks] == [True, False, True, False, True]
    if scenario == "unknown expectation":
        assert "should_hold" not in attacks[0]
    if scenario == "false hold":
        assert attacks[0]["cases"] == 3 and "closed" in attacks[0]["story"]
        assert [e["should_hold"] for e in attacks if e["won"]] == [False, False, False]
        assert question["attacker_wins"] == 3
    if scenario in {"unsupported", "no cases", "missing seat", "partial judgment"}:
        assert question["attacker_wins"] == 0
    if scenario in {"unresolved", "empty retest", "different retest"}:
        assert [e["should_hold"] for e in attacks if e["won"]] == [True]
        assert result["duel"]["attacker_wins"] == 1
    if scenario == "verified repair":
        assert result["duel"] == {"rounds": 2, "attacks": 10, "attacker_wins": 0, "repairs": 1}
    if scenario.startswith("two repairs"):
        assert result["duel"]["repairs"] == 2
        assert question["attacker_wins"] == (0 if clean else 1)
