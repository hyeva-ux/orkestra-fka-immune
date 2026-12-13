"""Rules are plain code: these tests need no database."""
import pandas as pd
import pytest

from orkestra.db import quote
from orkestra.rules import SIU_HOLD, Rule, shared_account


def frame(rows):
    return pd.DataFrame(rows, columns=["record", "amount", "date", "opened", "closed"])


@pytest.mark.parametrize("date,opened,closed,blocked", [
    ("2025-06-01", "2025-05-01", None, True),            # open investigation
    ("2025-06-01", "2025-05-01", "2025-07-01", True),    # paid before it closed
    ("2025-06-01", "2025-06-01", None, True),            # paid the day it opened
    ("2025-04-30", "2025-05-01", None, False),           # paid before it opened
    ("2025-07-01", "2025-05-01", "2025-07-01", False),   # paid the day it closed
    ("2025-08-01", "2025-05-01", "2025-07-01", False),   # paid after it closed
])
def test_siu_hold_window(date, opened, closed, blocked):
    out = SIU_HOLD.apply(frame([["p1", 100.0, date, opened, closed]]))
    assert (len(out) == 1) is blocked


def test_siu_hold_counts_a_payment_once_even_with_two_investigations():
    out = SIU_HOLD.apply(frame([["p1", 100.0, "2025-06-01", "2025-05-01", None],
                                ["p1", 100.0, "2025-06-01", "2025-05-15", None]]))
    assert list(out["record"]) == ["p1"]


def test_empty_candidates_block_nothing():
    assert SIU_HOLD.apply(frame([])).empty


@pytest.mark.parametrize("threshold,holders,blocked", [(5, 4, False), (5, 5, True), (5, 9, True), (2, 1, False)])
def test_shared_account_threshold(threshold, holders, blocked):
    df = pd.DataFrame([{"record": "p1", "amount": 1.0, "date": "2025-01-01", "account": "B1", "holders": holders}])
    assert (len(shared_account(threshold).apply(df)) == 1) is blocked


def test_rule_is_immutable():
    with pytest.raises(Exception):
        SIU_HOLD.when = "True"


@pytest.mark.parametrize("bad", ['x" OR 1=1', "a}) DETACH DELETE (n", "semi;colon", "back`tick", "new\nline"])
def test_quote_rejects_injection(bad):
    with pytest.raises(ValueError):
        quote(bad)


@pytest.mark.parametrize("ok", ["CM008679", "payment:014849", "siu_hold", "Red team payment:redteam-0-001"])
def test_quote_accepts_ids(ok):
    assert quote(ok) == f'"{ok}"'


def test_rule_without_probe_cannot_gate():
    from orkestra.rules import check_one
    r = Rule("x", "c", "d", "MATCH (n) RETURN n.sid AS record", "True")
    with pytest.raises(ValueError):
        check_one(None, r, "CM1", "2025-01-01")
