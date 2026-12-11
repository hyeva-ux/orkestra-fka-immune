"""The payments desk and the worker. No database and no model needed."""
import pytest
from fastapi.testclient import TestClient

from deploy.desk import CLAIMS, pay, state, web

client = TestClient(web)
BAD = [c for c, v in CLAIMS.items() if v["investigation"]]
GOOD = [c for c, v in CLAIMS.items() if not v["investigation"]]


@pytest.fixture(autouse=True)
def fresh():
    state.update(gate=False, log=[], question=None, answer=None)


def test_desk_has_24_claims_six_under_investigation():
    assert (len(CLAIMS), len(BAD)) == (24, 6)


def test_without_the_rule_every_claim_is_paid_including_the_six():
    for c in CLAIMS:
        pay(c, "copy")
    s = client.get("/api/summary").json()
    assert (s["paid"], s["held"], s["paid_under_investigation"]) == (24, 0, 6)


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
    r = client.post("/pay", data={"claim": BAD[0]}, follow_redirects=True)
    assert "Payment held" in r.text
    assert client.post("/api/pay", json={"claim": BAD[1]}).json()["result"] == "held"


@pytest.mark.parametrize("path", ["/", "/investigations", "/log", f"/claim/{GOOD[0]}"])
def test_pages_render(path):
    assert client.get(path).status_code == 200


def test_investigations_page_lists_what_the_clerk_never_opens():
    assert all(c in client.get("/investigations").text for c in BAD)


def test_reset_clears_the_log_and_the_rule():
    client.post("/api/gate", json={"on": True}); pay(GOOD[0], "x")
    client.post("/api/reset", json={})
    assert state == {"gate": False, "log": [], "question": None, "answer": None}


def test_the_question_carries_the_numbers():
    q = client.get("/api/question").json()
    assert q["waiting"] and "144" in q["question"] and "15,452" in q["question"]


@pytest.mark.parametrize("said,on", [("yes", True), ("Yes", True), ("no", False)])
def test_only_a_yes_from_the_expert_switches_the_rule_on(said, on):
    r = client.post("/api/answer", json={"decision": said}).json()
    assert r["ok"] and r["rule_on"] is on and state["gate"] is on
    assert client.get("/api/question").json()["waiting"] is False


@pytest.mark.parametrize("said", ["maybe", "", "do whatever you think"])
def test_an_unclear_answer_changes_nothing(said):
    assert client.post("/api/answer", json={"decision": said}).json()["ok"] is False and state["gate"] is False


def test_after_a_phone_yes_the_next_bad_payment_is_held():
    client.post("/api/answer", json={"decision": "yes"})
    assert pay(BAD[0], "worker")["result"] == "held"
