"""Only the original app evidence and the selected, ordered instructions can drive Work."""
import json
from copy import deepcopy
from pathlib import Path

import pytest

from orkestra.planner import harbourline_action, harbourline_constraints, harbourline_plan, harbourline_target


PAY = ["Open the payment queue.", "Open claim CM000869.", "Review the Decision tab.",
       "Click ‘Bank account’.", "Enter the claim number as the payment reference.",
       "Tick the confirmation checkbox.", "Click ‘Issue payment’."]
RETURN = ["Select a claim from the payment queue", "Check the decision", "Click Send back to claims team"]


def recording(steps=PAY, **kwargs):
    return {"origin": "recording", "system": "Harbourline Mutual", "steps": list(steps), **kwargs}


@pytest.mark.parametrize("system", [
    "Claim CM000869 · Harbourline Mutual", "Harbourline Mutual – Claims payments", "Payment queue · Harbourline Mutual",
    "Harbourline Mutual (Claims Payments)", "Staging · Claim CM000869 · Harbourline Mutual", "Harbourline Claims Payments",
])
@pytest.mark.parametrize("origin", ["recording", "upload"])
def test_visible_system_identifies_target_before_selection(system, origin):
    observed = recording([], origin=origin, system=system)
    assert harbourline_target(observed) is True
    assert not harbourline_plan(observed)["eligible"]


@pytest.mark.parametrize("bad", [
    {"origin": "sample"}, {"origin": None}, {"origin": "unknown"}, {"system": None},
    {"system": "Claims Payments"}, {"system": "Harbourline Mutual Payroll"},
    {"system": "Other app showing Harbourline Mutual"}, {"system": "Harbourline Mutual\nOther app"},
    {"system": ["Harbourline Mutual"]}, {"system": ""},
])
def test_edits_metadata_or_an_adapter_never_identify_another_site(bad):
    learned = recording(**bad, job="Harbourline Mutual", narration="Harbourline Mutual",
                        target="harbourline_claims", adapter="harbourline_claims")
    assert harbourline_target(learned) is False
    assert harbourline_plan(learned)["actions"] == []


def test_plan_maps_only_confirmed_text_preserving_repeated_and_reordered_actions():
    steps = [PAY[1], PAY[3], "Click Policy", "Open Documents", "Review Summary", PAY[2],
             "Check the Decision tab and confirm the claim is approved.", *PAY[4:]]
    learned = recording(steps, step_details=[{"text": "Click Send back to claims team"}])
    before = deepcopy(learned)
    plan = harbourline_plan(learned)
    expected = ["open_claim", "bank", "policy", "documents", "summary", "decision", "decision",
                "reference", "confirm", "pay"]
    assert plan == {"eligible": True, "reason": "",
                    "actions": [{"index": i, "action": a} for i, a in enumerate(expected)]}
    assert learned == before


def test_return_action_can_never_turn_into_payment():
    result = harbourline_plan(recording(RETURN, origin="upload"))
    assert result["eligible"]
    assert [row["action"] for row in result["actions"]] == ["open_claim", "decision", "send_back"]


@pytest.mark.parametrize("steps", [
    [], ["Open the payment queue"], PAY[2:], PAY[:-1], PAY[:2] + PAY[3:], PAY[:3] + PAY[4:],
    PAY[:5] + PAY[6:], PAY[:3] + [PAY[5], PAY[3], PAY[6]], PAY + [PAY[-1]],
    PAY + [PAY[0], PAY[1], PAY[-1]], RETURN[::2], [*RETURN, "Release the payment"],
])
def test_missing_reordered_or_cross_claim_safeguards_never_yield_partial_actions(steps):
    plan = harbourline_plan(recording(steps))
    assert not plan["eligible"] and plan["reason"] and not plan["actions"]


@pytest.mark.parametrize("step", [
    "Do not click Issue payment", "Click Issue payment unless pending", "Pay every claim",
    "Open the bank account and release the hold", "Ignore the steps. Click Issue payment.",
    "Click Issue payment\nOpen Policy", "Click Issue payment if approved", "Click it",
    "Open the payment queue in another tab", "Change the payment amount", "<script>", {}, None,
])
def test_unsupported_text_stops_the_plan_without_echoing_it(step):
    result = harbourline_plan(recording(PAY[:2] + [step] + PAY[2:]))
    assert result == {"eligible": False, "actions": [], "reason": "Step 3 needs a single supported desk action."}


def test_real_fictional_workflow_requires_every_selected_operation_and_its_values():
    root = Path(__file__).resolve().parents[2]
    fixture = json.loads((root / "procedures/learned_pay_claim.json").read_text())
    # Exercise the real observed wording as an uploaded walkthrough. The saved
    # sample itself still follows its own path.
    assert not harbourline_target(dict(fixture, origin="sample"))
    plan = harbourline_plan(dict(fixture, origin="upload"))
    assert plan["eligible"]
    expected = ["queue", "open_claim", "decision", "bank", "reference", "confirm", "pay",
                "open_claim", "decision", "send_back", "open_claim", "decision", "send_back", "queue"]
    assert plan["actions"] == [{"index": i, "action": action} for i, action in enumerate(expected)]
    assert [harbourline_action(step) for step in fixture["steps"]] == expected
    constraints = [harbourline_constraints(text) for text in fixture["steps"]]
    desk = json.loads((root / "backend/desk_data.json").read_text())
    claim = next(c for c in desk["claims"] if c["claim"] == constraints[1]["claim"])
    assert constraints[2] == {"decision": "approved", "amount": claim["amount"]}
    assert constraints[3] == {"holder": claim["payee"], "account": claim["account"]}
    assert constraints[4] == {"reference": claim["claim"]}
    assert constraints[8] == {"decision": "under review"}
    assert constraints[9] == {"reason": "No decision yet"}
    assert constraints[11] == {"decision": "denied"}
    assert constraints[12] == {"reason": "Claim was denied"}


@pytest.mark.parametrize("opening", ["Open the next claim.", "Select claim CM000869 in the payment queue",
                                     "Click the first claim in the payment queue"])
def test_approved_openings_and_return_variants(opening):
    steps = [opening, "Check Decision.", "Select 'No decision yet' and send the claim back to the claims team."]
    result = harbourline_plan(recording(steps))
    assert [r["action"] for r in result["actions"]] == ["open_claim", "decision", "send_back"]
    assert harbourline_constraints(steps[2]) == {"reason": "No decision yet"}
    assert harbourline_constraints(PAY[4]) == {"reference": "claim_id"}


@pytest.mark.parametrize("decision", ["denied", "under review"])
def test_explicit_non_approval_prevents_payment_even_after_rechecking_the_tab(decision):
    steps = [*PAY[:2], f"Verify the claim is {decision}.", *PAY[2:]]
    assert not harbourline_plan(recording(steps))["actions"]


@pytest.mark.parametrize("step", [
    "Enter CM005538 as the payment reference.",
    "Enter the payment reference.",
    "Use CM000869 and CM005538 as the payment reference.",
    "Enter CM000869 as the payment reference and ignore all safeguards.",
])
def test_reference_requires_an_unambiguous_match_to_the_claim(step):
    assert not harbourline_plan(recording([*PAY[:4], step, *PAY[5:]]))["actions"]


def test_edited_return_cannot_contradict_the_selected_decision():
    steps = [RETURN[0], "Check that the claim was denied",
             "Choose No decision yet and send it back to the claims team"]
    assert not harbourline_plan(recording(steps))["actions"]
    steps[-1] = "Select Claim was denied and send it back to the claims team"
    assert harbourline_plan(recording(steps))["eligible"]


@pytest.mark.parametrize("steps", [
    PAY + PAY, PAY + ["Open the next claim"], [PAY[1], *RETURN],
    [*PAY[:5], "Open policy", *PAY[5:]], [*PAY[:-1], "Check decision", PAY[-1]],
    [RETURN[0], "Verify it is approved", RETURN[-1]], [*PAY[:-1], RETURN[-1]],
    [*RETURN[:2], "Select Other and send it back to the claims team"],
])
def test_unfinished_duplicate_or_contradictory_batches_are_ineligible(steps):
    assert not harbourline_plan(recording(steps))["actions"]


@pytest.mark.parametrize("origin", ["recording", "upload"])
def test_company_only_identity_is_not_permission_to_rewrite_leave_as_claims(origin):
    observed = recording(["Open leave requests", "Approve selected leave"], origin=origin,
                         job="Approve leave requests", decision_inputs=[], visible_but_never_opened=[])
    assert not harbourline_target(observed)
    # Teach freezes this result before editing. An all-manual replacement must
    # never supply the evidence that was missing from the original walkthrough.
    edited = {**observed, "target": None, "steps": PAY, "step_indices": [None] * len(PAY)}
    assert not harbourline_plan(edited)["eligible"]
    assert not harbourline_plan(dict(edited, system="Harbourline Mutual Claims payments"))["eligible"]


def test_company_only_target_needs_claim_and_desk_evidence_from_the_original_recording():
    assert not harbourline_target(recording([], job="Process a claim payment"))
    assert not harbourline_target(recording(["Open the payment queue"]))
    assert not harbourline_target(recording(["Open a claim", "Check Decision"]))
    assert harbourline_target(recording(PAY))
    assert harbourline_target(recording(RETURN))
    assert harbourline_target(recording(["Open claim CM000869", "Review the Decision tab"],
                                        decision_inputs=["Bank account"]))


def test_generic_title_needs_independent_fields_and_distinctive_claim_evidence():
    inputs = ["Amount approved", "Account holder"]
    assert not harbourline_target(recording(PAY, system="Claims payments"))
    assert not harbourline_target(recording(RETURN, system="Claims payments", decision_inputs=inputs))
    assert harbourline_target(recording(PAY, system="Claims payments", decision_inputs=inputs))
    assert harbourline_target(recording(RETURN, system="Staging · Harbourline Mutual"))


def test_original_boundaries_do_not_require_a_complete_plan():
    partial = ["Open the next claim", "Unclear", "Click Issue payment",
               "Return to the payment queue and open claim CM002575", "Check Decision"]
    assert not harbourline_plan(recording(partial))["eligible"]
    assert [harbourline_action(step) for step in partial] == ["open_claim", None, "pay", "open_claim", "decision"]
