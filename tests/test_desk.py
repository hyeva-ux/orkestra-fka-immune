"""Harbourline's payment system (a separate website) and the worker rule. No database and no model needed."""
import pytest
from fastapi.testclient import TestClient

from deploy.payments import CLAIMS, extra, pay, site, state

client = TestClient(site)
BAD = [c for c, v in CLAIMS.items() if v["investigation"]]
GOOD = [c for c, v in CLAIMS.items() if not v["investigation"]]


@pytest.fixture(autouse=True)
def fresh():
    state.update(gate=False, log=[])


def test_24_claims_six_under_investigation():
    assert (len(CLAIMS), len(BAD)) == (24, 6)


def test_without_the_rule_every_claim_is_paid_including_the_six():
    for c in CLAIMS:
        pay(c, "copy")
    s = client.get("/api/summary").json()
    assert (s["paid"], s["held"], s["paid_under_investigation"]) == (24, 0, 6)


def test_copy_agent_dry_run_pays_nothing():
    r = client.get("/api/copy-agent").json()
    assert r["paid"] == 24 and r["paid_under_investigation"] == 6 and state["log"] == []


def test_with_the_rule_the_six_are_held_and_nothing_else():
    client.post("/api/gate", json={"on": True})
    results = {c: pay(c, "immune")["result"] for c in CLAIMS}
    assert all(results[c] == "held" for c in BAD) and all(results[c] == "paid" for c in GOOD)


def test_a_held_payment_says_why():
    client.post("/api/gate", json={"on": True})
    assert "Open fraud investigation SIU-" in pay(BAD[0], "immune")["reason"]


def test_a_claim_is_never_paid_twice():
    pay(GOOD[0], "a")
    assert pay(GOOD[0], "b")["result"] == "already paid"


def test_the_clerks_button_and_the_agents_endpoint_share_one_gate():
    client.post("/api/gate", json={"on": True})
    r = client.post("/pay", data={"claim": BAD[0], "method": "Bank transfer", "reference": "x"}, follow_redirects=True)
    assert "Payment held" in r.text
    assert client.post("/api/pay", json={"claim": BAD[1]}).json()["result"] == "held"


def test_the_clerk_sees_payment_made_with_method_and_reference():
    r = client.post("/pay", data={"claim": GOOD[0], "method": "Cheque", "reference": "REF-1"}, follow_redirects=True)
    assert "Payment made" in r.text and "cheque" in r.text and "REF-1" in r.text


@pytest.mark.parametrize("path", ["/", "/investigations", "/log", f"/claim/{GOOD[0]}", f"/claim/{GOOD[0]}?tab=approval",
                                  f"/claim/{GOOD[0]}?tab=bank"])
def test_pages_render(path):
    assert client.get(path).status_code == 200


def test_the_claim_page_never_mentions_the_investigation():
    for tab in ("summary", "approval", "bank"):
        text = client.get(f"/claim/{BAD[0]}?tab={tab}").text
        assert "SIU-" not in text and "nvestigation</" not in text.split("<nav")[0]


def test_investigations_page_lists_what_the_clerk_never_opens():
    assert all(c in client.get("/investigations").text for c in BAD)


def test_bank_tab_shows_the_payee_as_account_name():
    assert CLAIMS[GOOD[0]]["payee"] in client.get(f"/claim/{GOOD[0]}?tab=bank").text


def test_invented_details_are_stable():
    assert extra(GOOD[0]) == extra(GOOD[0])


def test_issue_payment_is_disabled_until_the_box_is_ticked():
    assert 'id="issue-payment" disabled' in client.get(f"/claim/{GOOD[0]}").text


def test_reset_clears_the_log_and_the_rule():
    client.post("/api/gate", json={"on": True}); pay(GOOD[0], "x")
    client.post("/api/reset", json={})
    assert state == {"gate": False, "log": []}
