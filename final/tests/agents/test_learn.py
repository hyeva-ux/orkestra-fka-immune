"""The learner: finds what flagged records share, from outcomes alone, with no hand-written rule."""
import json
from pathlib import Path

import pytest

from orkestra import redteam
from orkestra.backtest import backtest, count_records
from orkestra.discover import ANSWER_LABELS, Condition, discover, neighbours, to_rule
from orkestra.learn import learn
from orkestra.reproduce import reproduce

PROC = json.loads((Path(__file__).resolve().parents[2] / "procedures" / "pay_claim.json").read_text())


@pytest.fixture(scope="module")
def hold(g):
    rep = reproduce(g, "f_hold")
    return rep, discover(g, "ClaimPayment", "issued_date", set(rep.records["record"]))


def test_learner_finds_the_open_investigation_by_itself(hold):
    top = hold[1][0]
    assert top.path == ("Claim", "SIUInvestigation") and top.kind == "open"
    assert (top.start, top.end) == ("opened_date", "closed_date")


def test_learned_condition_is_clean(hold):
    top = hold[1][0]
    assert (top.stopped, top.missed, top.wrongly_blocked) == (144, 0, 0) and top.clean


def test_runner_up_is_far_worse(hold):
    assert hold[1][1].score() < 0


def test_learner_never_looks_at_answer_labels(g, hold):
    paths = neighbours(g, "ClaimPayment")
    assert not any(set(p) & ANSWER_LABELS for p in paths)
    assert not any(set(c.path) & ANSWER_LABELS for c in hold[1])


def test_learned_rule_passes_the_backtest(g, hold):
    rep, found = hold
    rule = to_rule(found[0], "ClaimPayment", "issued_date", "siu_hold")
    res = backtest(g, rule, rep.records, count_records(g, "ClaimPayment"))
    assert res.passes


@pytest.mark.parametrize("seed", range(5))
def test_learned_rule_survives_the_red_team(g, hold, seed):
    rule = to_rule(hold[1][0], "ClaimPayment", "issued_date", "siu_hold")
    rt = redteam.run(g, rule, n_bad=15, n_clean=30, seed=seed)
    assert rt.caught == 15 and rt.false_alarms == 0


@pytest.mark.parametrize("finding", ["f_shared", "f_override"])
def test_learner_admits_when_it_finds_nothing_clean(g, finding):
    rep = reproduce(g, finding)
    found = discover(g, "ClaimPayment", "issued_date", set(rep.records["record"]), top=3)
    assert not any(c.clean for c in found)


def test_learn_asks_a_question_with_the_numbers_in_it(g):
    out = learn(PROC, "f_hold")
    assert out["status"] == "ready to ask"
    assert "144" in out["question"] and "Should I hold" in out["question"]


def test_learn_shows_the_trade_off_when_there_is_no_clean_answer(g):
    assert learn(PROC, "f_shared")["status"].startswith("no clean answer")


@pytest.mark.parametrize("kind,start,end,phrase", [("exists", None, None, "exists"),
                                                   ("started", "opened_date", None, "on or before"),
                                                   ("open", "opened_date", "closed_date", "was open")])
def test_condition_wording(kind, start, end, phrase):
    assert phrase in Condition(("Claim", "SIUInvestigation"), kind, start, end).words()
