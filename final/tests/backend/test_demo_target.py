"""The saved Harbourline example can be recognised without approving recorded actions."""
from copy import deepcopy

import pytest

from orkestra.planner import harbourline_demo_target, harbourline_plan, harbourline_target


PAGES = ["Payments and returns", "Special investigations"]


def observed(**changes):
    return {"origin": "recording", "system": "Claims payments", "job": "Process a claim payment",
            "steps": ["Review the selected claim and its bank details."], "frames": 12,
            "visible_but_never_opened": PAGES, **changes}


@pytest.mark.parametrize("origin", ["recording", "upload"])
@pytest.mark.parametrize("system", ["Harbourline Mutual", "Claims payments", "Payment queue", "",
                                    "Claims management system", "Harbourline Mutual – Claims payment portal",
                                    "Payments and returns", "Harbourline", "Adjuster's console, work area 4"])
def test_original_nav_pair_recognises_saved_example_only(origin, system):
    learned = observed(origin=origin, system=system)
    before = deepcopy(learned)
    assert not harbourline_target(learned)
    # Teach may already have frozen the strict target as null.
    assert harbourline_demo_target(dict(learned, target=None))
    assert harbourline_demo_target(learned)
    assert not harbourline_plan(learned)["eligible"]
    assert learned == before


def test_original_strict_match_does_not_require_chips():
    learned = observed(system="Payment queue · Harbourline Mutual", visible_but_never_opened=[])
    assert harbourline_target(learned) and harbourline_demo_target(learned)


def test_navigation_order_whitespace_and_capitalisation_are_not_significant():
    assert harbourline_demo_target(observed(visible_but_never_opened=[
        "  SPECIAL   investigations ", "Policy", "Payments & Returns",
    ]))


@pytest.mark.parametrize("changes", [
    {"origin": "sample"}, {"origin": "unknown"}, {"origin": None}, {"demo_target": None},
    {"system": "Other insurer"}, {"system": "Harbourline Mutual Payroll"},
    {"system": "Claims payments", "job": "Approve leave requests"},
    {"system": "Payments and returns", "job": "Process payroll payments"},
    {"system": "Harbourline", "job": "Approve paid leave claims"},
    {"system": "Unspecified portal", "job": "Onboard suppliers"},
    {"visible_but_never_opened": PAGES[:1]}, {"visible_but_never_opened": PAGES[1:]},
    {"visible_but_never_opened": ["Payments and returns", "No special investigations"]},
    {"visible_but_never_opened": "Payments and returns, Special investigations"},
    {"visible_but_never_opened": [], "steps": PAGES, "decision_inputs": PAGES,
     "narration": "Payments and returns. Special investigations.", "rules_said": PAGES},
])
def test_unrelated_or_untrusted_evidence_never_selects_the_saved_example(changes):
    assert not harbourline_demo_target(observed(**changes))
