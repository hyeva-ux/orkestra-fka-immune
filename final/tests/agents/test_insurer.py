"""Known-answer tests against the insurer's records (TuringDB insurance_claims dataset)."""
import pytest

from orkestra import redteam
from orkestra.company import control_context, exceptions_by_control, findings
from orkestra.loop import run
from orkestra.backtest import backtest, count_records
from orkestra.reproduce import REAL, reproduce
from orkestra.rules import SIU_HOLD, check_one, shared_account


# ---- reading the company ------------------------------------------------------------------------
def test_company_has_eight_findings(g):
    assert len(findings(g)) == 8


def test_hold_finding_points_at_hold_check(g):
    f = findings(g).set_index("finding")
    assert f.loc["f_hold", "control"] == "siu_hold"
    assert f.loc["f_hold", "fix_status"] == "in_progress"


def test_hold_check_has_a_requirement_behind_it(g):
    ctx = control_context(g, "siu_hold")
    assert "SIU" in ctx.iloc[0]["requirement"]


def test_exceptions_by_control_lists_four_checks(g):
    assert set(exceptions_by_control(g)["control"]) == {"siu_hold", "shared_account", "override_review",
                                                        "ofac_disposition"}


# ---- reproducing ---------------------------------------------------------------------------------
@pytest.mark.parametrize("finding,control,count", [("f_hold", "siu_hold", 144), ("f_shared", "shared_account", 180),
                                                    ("f_override", "override_review", 31),
                                                    ("f_ofac", "ofac_disposition", 1)])
def test_reproduce_known_counts(g, finding, control, count):
    rep = reproduce(g, finding)
    assert (rep.control, rep.verdict, rep.count) == (control, REAL, count)


def test_hold_failure_is_worth_about_220k(g):
    assert round(reproduce(g, "f_hold").amount) == 219982


def test_audit_cited_25_claims_for_the_hold(g):
    assert len(reproduce(g, "f_hold").cited) == 25


@pytest.mark.parametrize("finding", ["f_drift", "f_doi_resp", "f_clock", "f_access"])
def test_findings_without_record_exceptions_are_not_called_failures(g, finding):
    assert reproduce(g, finding).verdict != REAL


def test_unknown_finding_raises(g):
    with pytest.raises(KeyError):
        reproduce(g, "f_does_not_exist")


# ---- backtesting the fix--------------------------------------------------------------------------
def test_hold_rule_stops_every_bad_payment_and_no_normal_one(g):
    rep = reproduce(g, "f_hold")
    res = backtest(g, SIU_HOLD, rep.records, count_records(g, "ClaimPayment"))
    assert (res.stopped, res.missed, res.wrongly_blocked) == (144, 0, 0)
    assert res.universe == 15596 and res.passes


def test_hold_rule_timeline_adds_up(g):
    rep = reproduce(g, "f_hold")
    res = backtest(g, SIU_HOLD, rep.records, 15596)
    assert int(res.by_month["stopped"].sum()) == 144


def test_companys_own_threshold_of_25_never_fires(g):
    rep = reproduce(g, "f_shared")
    assert backtest(g, shared_account(25), rep.records, 15596).stopped == 0


@pytest.mark.parametrize("threshold", [2, 3, 5])
def test_lower_thresholds_catch_all_but_block_normal_payments(g, threshold):
    rep = reproduce(g, "f_shared")
    res = backtest(g, shared_account(threshold), rep.records, 15596)
    assert res.missed == 0 and res.wrongly_blocked > 0 and not res.passes


def test_wrong_blocks_fall_as_threshold_rises(g):
    rep = reproduce(g, "f_shared")
    wrong = [backtest(g, shared_account(n), rep.records, 15596).wrongly_blocked for n in (2, 3, 5, 10)]
    assert wrong == sorted(wrong, reverse=True)


# ---- red team ------------------------------------------------------------------------------------
@pytest.mark.parametrize("seed", range(8))
def test_red_team_catches_planted_and_ignores_clean(g, seed):
    rt = redteam.run(g, SIU_HOLD, n_bad=15, n_clean=30, seed=seed)
    assert rt.planted_bad == 15 and rt.caught == 15 and rt.false_alarms == 0


def test_red_team_plants_three_kinds_of_clean_case(g):
    rt = redteam.run(g, SIU_HOLD, seed=3)
    assert set(rt.cases[~rt.cases["bad"]]["kind"]) == {"investigation closed", "paid before investigation",
                                                        "never investigated"}


def test_red_team_leaves_nothing_in_the_real_records(g):
    redteam.run(g, SIU_HOLD, seed=5)
    n = g.q("MATCH (p:ClaimPayment) WHERE p.sid STARTS WITH 'payment:redteam-' RETURN count(p) AS n").iloc[0]["n"]
    assert n == 0 and count_records(g, "ClaimPayment") == 15596


def test_a_rule_that_blocks_everything_fails_the_red_team(g):
    from dataclasses import replace
    greedy = replace(SIU_HOLD, code="block_all", when="date == date",
                     candidates="MATCH (p:ClaimPayment)-[:FOR_CLAIM]->(c:Claim) RETURN p.sid AS record, "
                                "p.amount AS amount, p.issued_date AS date, c.claim_id AS claim, "
                                "'x' AS investigation, '0000' AS opened, '9999' AS closed")
    rt = redteam.run(g, greedy, seed=2)
    assert rt.false_alarms == rt.planted_clean and not rt.passes


# ---- live gate -----------------------------------------------------------------------------------
def test_gate_blocks_new_payment_on_a_claim_under_investigation(g):
    claim = g.q("MATCH (s:SIUInvestigation {status: 'open'})-[:INVESTIGATES]->(c:Claim) "
                "RETURN c.claim_id AS claim LIMIT 1").iloc[0]["claim"]
    res = check_one(g, SIU_HOLD, claim, "2026-01-20")
    assert res["blocked"] and res["evidence"]


def test_gate_allows_payment_on_a_claim_never_investigated(g):
    claim = g.q("MATCH (c:Claim) WHERE NOT EXISTS { MATCH (:SIUInvestigation)-[:INVESTIGATES]->(c) } "
                "RETURN c.claim_id AS claim LIMIT 1").iloc[0]["claim"]
    assert not check_one(g, SIU_HOLD, claim, "2026-01-20")["blocked"]


# ---- whole loop ----------------------------------------------------------------------------------
def test_loop_proves_the_hold_fix(g):
    out = run("insurance_claims", "f_hold")
    assert out["status"] == "fix proven" and out["fix"]["rule"] == "siu_hold_open_case"
    assert out["red_team"]["missed"] == 0 and out["red_team"]["false_alarms"] == 0


def test_loop_refuses_to_auto_fix_when_no_version_is_clean(g):
    assert run("insurance_claims", "f_shared")["status"] == "fix needs a person"


def test_loop_reports_a_failure_it_cannot_fix_yet(g):
    assert run("insurance_claims", "f_override")["status"] == "reproduced, no fix written yet"


def test_loop_closes_a_finding_with_no_failing_records(g):
    assert run("insurance_claims", "f_clock")["status"] == "closed"
