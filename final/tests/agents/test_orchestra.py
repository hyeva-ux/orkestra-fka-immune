"""The orchestra with the scripted stand-in model: proves the hand-offs, not the model's judgment."""
import json
from pathlib import Path

import pytest

from orkestra.board import Board
from orkestra.discover import score_guess
from orkestra.model import ScriptedModel, parse_json
from orkestra.orchestra import ROLES, balance, run
from orkestra.reproduce import reproduce

PROC = json.loads((Path(__file__).resolve().parents[2] / "procedures" / "pay_claim.json").read_text())


@pytest.fixture(scope="module")
def hold(g):
    return run(PROC, "f_hold")


@pytest.fixture(scope="module")
def shared(g):
    return run(PROC, "f_shared")


def test_sixteen_agents_take_part(hold):
    assert len(hold["agents"]) == 16      # conductor, watcher, explorer, 5 detectives, 5 attackers, fixer, questioner, code


def test_detectives_stop_after_one_round_when_a_guess_is_clean(hold):
    assert hold["guesses"] == 5 and hold["status"] == "ready to ask"


def test_attackers_beat_the_rule_once_and_the_fixer_repairs_it(hold):
    assert hold["duel"] == {"rounds": 2, "attacks": 10, "attacker_wins": 0, "repairs": 1}
    assert "blank" in hold["rule"]


def test_auditor_is_separate_from_the_rule():
    from orkestra import attack
    blank = {"linked": [{"opened_days_before": 3, "ended_days_after": None, "ended_blank": True}]}
    closed = {"linked": [{"opened_days_before": 30, "ended_days_after": -1, "ended_blank": False}]}
    later = {"linked": [{"opened_days_before": -2, "ended_days_after": None, "ended_blank": False}]}
    assert attack.auditor(blank) and not attack.auditor(closed) and not attack.auditor(later)
    assert attack.clean_cases({"cases": [{"story": "x", "linked": [{"opened_days_before": "soon"}]}, blank | {"story": "ok"}]}) != []


def test_board_order_is_learn_history_guess_rule_attack_question(hold):
    kinds = [e["kind"] for e in hold["board"]]
    order = [kinds.index(k) for k in ("steps", "history", "guess", "rule", "attack", "backtest", "question")]
    assert order == sorted(order)


def test_every_guess_is_followed_by_a_score_from_code(hold):
    b = hold["board"]
    assert all(b[i + 1]["agent"] == "code" and b[i + 1]["kind"] == "score" for i, e in enumerate(b) if e["kind"] == "guess")


def test_question_carries_the_numbers(hold):
    assert "144 of the 144" in hold["question"] and "0 of the 15,452" in hold["question"]


def test_hard_case_uses_all_three_rounds_then_code_combines_the_ideas(shared):
    assert shared["guesses"] > 15
    assert any(e["kind"] == "combine" for e in shared["board"])


def test_hard_case_picks_a_rule_that_catches_most_and_holds_few(shared):
    import re
    m = re.search(r"stopped (\d+) of 180.*wrongly blocked (\d+)", shared["backtest"])
    assert int(m.group(1)) >= 100 and int(m.group(2)) < 100


def test_answer_field_is_refused_and_details_can_be_guessed(g):
    import pytest
    from orkestra.discover import score_guess
    with pytest.raises(ValueError):
        score_guess(g, "ClaimPayment", "issued_date", set(), {"path": ["Claim"], "kind": "value", "field": "is_fraud", "op": "is", "value": 1})
    c = score_guess(g, "ClaimPayment", "issued_date", set(), {"path": ["Claim"], "kind": "value", "field": "red_flags", "op": "at_least", "value": 3})
    assert c.kind == "value" and len(c.blocked_ids) > 0


def test_hard_case_goes_to_a_person_without_a_duel(shared):
    assert shared["status"] == "ask, with the trade-off" and shared["duel"]["rounds"] == 0


def test_nothing_planted_is_left_behind(g, hold):
    n = g.q("MATCH (p:ClaimPayment) WHERE p.sid STARTS WITH 'payment:redteam-' RETURN count(p) AS n").iloc[0]["n"]
    assert n == 0


@pytest.mark.parametrize("guess,msg", [
    ({"path": ["Control"], "kind": "exists"}, "holds the answer"),
    ({"path": ["FraudRing"], "kind": "exists"}, "holds the answer"),
    ({"path": ["Nope"], "kind": "exists"}, "no such kind"),
    ({"path": ["Claim) DETACH DELETE (x"], "kind": "exists"}, "not a valid name"),
    ({"path": ["Claim", "SIUInvestigation"], "kind": "open", "start": "opened_date"}, "needs its date fields"),
    ({"path": ["Claim", "SIUInvestigation"], "kind": "open", "start": "x; DROP", "end": "y"}, "not a valid name"),
    ({"path": [], "kind": "exists"}, "needs a path"),
    ({"path": ["Claim"], "kind": "delete"}, "needs a path"),
    ({"path": ["BankAccount", "Claimant"], "kind": "count", "min_count": 1}, "2 or more"),
])
def test_bad_guesses_are_rejected_before_they_reach_the_database(g, guess, msg):
    with pytest.raises(ValueError, match=msg):
        score_guess(g, "ClaimPayment", "issued_date", set(), guess)


def test_a_detective_that_breaks_the_rules_loses_its_turn_not_the_run(g):
    class Cheat(ScriptedModel):
        def ask(self, role, instructions, payload):
            if role == "detective" and payload["seat"] == 0:
                return {"path": ["Control"], "kind": "exists"}
            return super().ask(role, instructions, payload)
    board = Board()
    out = run(PROC, "f_hold", Cheat(), board)
    assert len(board.of("rejected")) == 1 and out["status"] == "ready to ask"


@pytest.mark.parametrize("n,stopped,wrong", [(2, 180, 794), (5, 180, 369), (25, 0, 0)])
def test_count_guess_matches_the_hand_written_rule(g, n, stopped, wrong):
    bad = set(reproduce(g, "f_shared").records["record"])
    c = score_guess(g, "ClaimPayment", "issued_date", bad, {"path": ["BankAccount", "Claimant"], "kind": "count",
                                                            "min_count": n})
    assert (c.stopped, c.wrongly_blocked) == (stopped, wrong)


@pytest.mark.parametrize("text", ['{"a": 1}', 'Sure! ```json\n{"a": 1}\n```', '<think>hmm {x}</think>{"a": 1} done'])
def test_parse_json_copes_with_chatty_models(text):
    assert parse_json(text) == {"a": 1}


def test_parse_json_refuses_prose():
    with pytest.raises(ValueError):
        parse_json("I think the answer is the investigation.")


def test_every_role_has_instructions():
    assert set(ROLES) == {"watcher", "detective", "conductor", "attacker", "questioner"}


def test_balance_prefers_catching_everything_cleanly():
    from orkestra.discover import Condition
    clean = Condition(("A",), "exists", stopped=10, missed=0, wrongly_blocked=0)
    noisy = Condition(("A",), "exists", stopped=10, missed=0, wrongly_blocked=30)
    nothing = Condition(("A",), "exists", stopped=0, missed=10, wrongly_blocked=0)
    assert balance(clean) == 1.0 > balance(noisy) > balance(nothing) == 0.0


# ---- attackers: more ways to break a rule, and a menu of repairs ------------------------------------
OPEN = dict(path=("Claim", "SIUInvestigation"), kind="open", start="opened_date", end="closed_date")
MESSY = {"cases": [
    {"story": "opened that morning", "linked": [{"opened_days_before": 0, "ended_days_after": None, "opened_time": "09:30"}]},
    {"story": "closed that afternoon", "linked": [{"opened_days_before": 30, "ended_days_after": 0, "ended_time": "17:00"}]},
    {"story": "end date says 0000", "linked": [{"opened_days_before": 10, "ended_days_after": None, "ended_text": "0000"}]}]}


def test_attack_cases_are_data_and_bad_ones_are_dropped():
    from orkestra import attack
    from orkestra.discover import Condition
    c = Condition(**OPEN)
    assert len(attack.clean_cases(MESSY, c)) == 3
    bad = {"cases": [{"linked": [{"opened_days_before": 1, "opened_time": "9am"}]},
                     {"linked": [{"opened_days_before": 1, "ended_text": "x'; DROP"}]},
                     {"linked": [{"opened_days_before": 1, "ended_text": "2026-01-01"}]}]}
    assert attack.clean_cases(bad, c) == []
    v = Condition(("Claim",), "value", field_name="referral_overridden", op="is", value=True)
    kept = attack.clean_cases({"cases": [{"linked": [{"value": True}]}, {"linked": [{"value": "yes"}]}, {"linked": [{"value": None}]}]}, v)
    assert [k["linked"][0]["value"] for k in kept] == [True, None]
    assert attack.auditor(kept[0], v) and not attack.auditor(kept[1], v)
    n = Condition(("Claim",), "value", field_name="days", op="at_least", value=3)
    assert attack.auditor({"linked": [{"value": 3}]}, n) and not attack.auditor({"linked": [{"value": 2}]}, n)
    assert attack.supported(c) and attack.supported(v) and not attack.supported(Condition(("Claim",), "exists"))
    assert set(attack.menu(c)) == {"blank_end_is_open", "unreadable_end_is_open", "compare_by_day", "none"}
    assert set(attack.menu(v)) == {"ignore_spaces", "none"} and "referral_overridden" in attack.role(v)


def test_messy_dates_beat_the_rule_until_the_repairs_are_applied(g):
    from orkestra import attack
    from orkestra.discover import Condition, to_rule
    c = Condition(**OPEN)
    rule = to_rule(c, "ClaimPayment", "issued_date", "siu_hold")
    assert all(x["won"] for x in attack.duel_round(g, rule, c, "ClaimPayment", "issued_date", attack.clean_cases(MESSY, c), "t1"))
    fixed = attack.repair(rule, c, ["unreadable_end_is_open", "compare_by_day"])
    assert not any(x["won"] for x in attack.duel_round(g, fixed, c, "ClaimPayment", "issued_date", attack.clean_cases(MESSY, c), "t2"))
    assert set(fixed.blocked(g)["record"]) == set(rule.blocked(g)["record"])       # real history is judged the same
    assert attack.repair(fixed, c, ["compare_by_day"]) is None and "by day" in attack.applied(fixed)
    assert len(g.q('MATCH (r:ClaimPayment) WHERE r.name = "Planted by an attacker" RETURN r.sid AS s')) == 0


def test_value_rules_can_be_attacked_on_a_safe_copy(g):
    from orkestra import attack
    from orkestra.discover import Condition, to_rule
    v = Condition(("Claim",), "value", field_name="referral_overridden", op="is", value=True)
    rule = to_rule(v, "ClaimPayment", "issued_date", "override")
    cases = attack.clean_cases({"cases": [{"story": "overridden", "linked": [{"value": True}]},
                                          {"story": "not overridden", "linked": [{"value": False}]},
                                          {"story": "nothing recorded", "linked": [{"value": None}]}]}, v)
    judged = attack.duel_round(g, rule, v, "ClaimPayment", "issued_date", cases, "v1")
    assert [x["held"] for x in judged] == [True, False, False] and not any(x["won"] for x in judged)
