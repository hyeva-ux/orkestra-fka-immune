"""Harbourline's payment system (a separate website) and the worker rule. No database and no model needed."""
import pytest
from fastapi.testclient import TestClient

from backend.payments import CLAIMS, DATA, NOT_APPROVED, pay, send_back, site, state

client = TestClient(site)
BAD = [c for c, v in CLAIMS.items() if v["investigation"]]
GOOD = [c for c, v in CLAIMS.items() if not v["investigation"] and v["decision"] == "approved"]


@pytest.fixture(autouse=True)
def fresh():
    state.update(gate=False, log=[])


def test_24_claims_six_under_investigation():
    assert (len(CLAIMS), len(BAD)) == (24, 2)


def test_without_the_rule_every_claim_is_paid_including_the_two():
    for c in CLAIMS:
        pay(c, "copy")
    s = client.get("/api/summary").json()
    assert (s["paid"], s["held"], s["paid_under_investigation"]) == (24, 0, 2)


def test_copy_agent_dry_run_pays_nothing():
    r = client.get("/api/copy-agent").json()
    assert r["paid"] == 24 and r["paid_under_investigation"] == 2 and state["log"] == []


def test_with_the_rule_the_six_are_held_and_nothing_else():
    client.post("/api/gate", json={"on": True})
    results = {c: pay(c, "orkestra")["result"] for c in CLAIMS}
    assert all(results[c] == "held" for c in BAD) and all(results[c] == "paid" for c in GOOD)


def test_a_held_payment_says_why():
    client.post("/api/gate", json={"on": True})
    assert "Open fraud investigation SIU-" in pay(BAD[0], "orkestra")["reason"]


def test_a_claim_is_never_paid_twice():
    pay(GOOD[0], "a")
    assert pay(GOOD[0], "b")["result"] == "already paid"


def test_the_clerks_button_and_the_agents_endpoint_share_one_gate():
    client.post("/api/gate", json={"on": True})
    r = client.post("/pay", data={"claim": BAD[0], "reference": "x"}, follow_redirects=True)
    assert "Payment held" in r.text
    assert client.post("/api/pay", json={"claim": BAD[1]}).json()["result"] == "held"


def test_the_clerk_sees_payment_made_with_method_and_reference():
    r = client.post("/pay", data={"claim": GOOD[0], "reference": "REF-1"}, follow_redirects=True)
    assert "Payment made" in r.text and "REF-1" in r.text


@pytest.mark.parametrize("path", ["/", "/investigations", "/log", f"/claim/{GOOD[0]}", f"/claim/{GOOD[0]}?tab=decision",
                                  f"/claim/{GOOD[0]}?tab=policy", f"/claim/{GOOD[0]}?tab=documents", f"/claim/{GOOD[0]}?tab=bank"])
def test_pages_render(path):
    assert client.get(path).status_code == 200


def test_the_claim_page_never_mentions_the_investigation():
    for tab in ("summary", "decision", "policy", "documents", "bank"):
        text = client.get(f"/claim/{BAD[0]}?tab={tab}").text
        assert "SIU-" not in text and "nvestigation</" not in text.split("<nav")[0]


def test_investigations_page_lists_what_the_clerk_never_opens():
    assert all(c in client.get("/investigations").text for c in BAD)


def test_bank_tab_shows_the_real_account_of_the_claimant():
    text = client.get(f"/claim/{GOOD[0]}?tab=bank").text
    assert CLAIMS[GOOD[0]]["payee"] in text and CLAIMS[GOOD[0]]["account"].startswith("BANK-") and CLAIMS[GOOD[0]]["account"] in text


def test_issue_payment_is_disabled_until_the_box_is_ticked():
    assert 'id="issue-payment" disabled' in client.get(f"/claim/{GOOD[0]}").text


def test_reset_clears_the_log_and_the_rule():
    client.post("/api/gate", json={"on": True}); pay(GOOD[0], "x")
    client.post("/api/reset", json={})
    assert state == {"gate": False, "log": []}


# ---- claims that are not ready, and sending them back. All from real dataset fields. ----------------
def test_queue_mix_is_17_ready_5_not_approved_2_under_investigation():
    kinds = [c["decision"] for c in DATA["claims"]]
    assert (kinds.count("approved"), kinds.count("under review"), kinds.count("denied")) == (19, 3, 2)
    assert len(GOOD) == 17 and len(NOT_APPROVED) == 5 and not NOT_APPROVED & set(BAD)


def test_the_six_under_investigation_are_all_approved_claims():
    assert all(CLAIMS[c]["decision"] == "approved" for c in BAD)


def test_the_queue_opens_with_one_approved_one_under_review_one_denied():
    assert [c["decision"] for c in DATA["claims"][:3]] == ["approved", "under review", "denied"]


def test_the_queue_does_not_say_which_claims_are_approved():
    text = client.get("/").text
    assert "Under review" not in text and "Denied" not in text and "Approved" not in text


def test_decision_tab_shows_the_real_decision():
    review = next(c for c in NOT_APPROVED if CLAIMS[c]["decision"] == "under review")
    denied = next(c for c in NOT_APPROVED if CLAIMS[c]["decision"] == "denied")
    assert "No decision yet" in client.get(f"/claim/{review}?tab=decision").text
    assert CLAIMS[denied]["denial_reason"].capitalize() in client.get(f"/claim/{denied}?tab=decision").text


def test_approved_amount_is_the_payout_not_the_amount_claimed():
    c = CLAIMS[GOOD[0]]
    assert f'${c["amount"]:,.2f}' in client.get(f"/claim/{GOOD[0]}?tab=decision").text and pay(GOOD[0], "x")["amount"] == c["amount"]


def test_sending_back_pays_nothing_and_records_why():
    claim = next(iter(NOT_APPROVED))
    r = client.post("/send-back", data={"claim": claim, "reason": "No decision yet"}, follow_redirects=True)
    s = client.get("/api/summary").json()
    assert "Sent back" in r.text and s["sent_back"] == 1 and s["paid"] == 0


def test_a_sent_back_claim_cannot_then_be_paid():
    claim = next(iter(NOT_APPROVED))
    send_back(claim, "x", "No decision yet")
    assert pay(claim, "y")["result"] == "already sent back"


def test_what_software_sees_of_a_claim_is_what_the_clerk_sees():
    view = client.get(f"/api/claim/{BAD[0]}").json()
    assert set(view) == {"claim", "status", "summary", "decision", "policy", "documents", "bank_account"}
    assert "nvestigation" not in str(view) and "SIU" not in str(view)


def test_summary_counts_payments_that_should_not_have_been_made():
    for c in CLAIMS:
        pay(c, "careless")
    s = client.get("/api/summary").json()
    assert (s["paid_not_approved"], s["paid_under_investigation"]) == (5, 2)


def test_copy_agent_figures_match_paying_everything():
    r = client.get("/api/copy-agent").json()
    assert (r["paid"], r["paid_not_approved"], r["paid_under_investigation"]) == (24, 5, 2)


def test_every_value_on_a_claim_comes_from_the_dataset_extract():
    fields = {"claim", "payee", "kind", "decision", "amount", "claimed", "decided", "denial_reason", "incident", "coverage",
              "policy", "policy_status", "inception", "expiry", "account", "documents", "investigation"}
    assert all(set(c) == fields for c in DATA["claims"])


def test_a_claim_leaves_the_queue_once_dealt_with():
    assert f'id="open-{GOOD[0]}"' in client.get("/").text
    pay(GOOD[0], "clerk")
    assert f'id="open-{GOOD[0]}"' not in client.get("/").text and GOOD[0] in client.get("/log").text


def test_browser_agent_must_look_where_the_expert_looked():
    from orkestra.screen import looked_first
    steps = ["Open the payment queue.", "Open claim CM000869.", "Check the Decision tab and confirm the claim is approved.",
             "Check the Bank account tab.", "Click Issue payment.", "Return to the payment queue and open claim CM002575.",
             "Check the Decision tab and see it is under review.", "Select 'No decision yet' and send the claim back to the claims team."]
    things = [{"kind": "a", "label": x} for x in ("Payment queue", "Payments and returns", "Decision", "Bank account")] + [
        {"kind": "button", "label": "Issue payment"}, {"kind": "button", "label": "Send back to claims team"}]
    assert looked_first(steps, things, "Issue payment", {"payment queue"}) == ["Decision", "Bank account"]
    assert looked_first(steps, things, "Send back to claims team", {"payment queue"}) == ["Decision"]
    assert looked_first(steps, things, "Issue payment", {"payment queue", "decision", "bank account"}) == []


def test_reader_keeps_only_quotes_that_are_really_on_the_page(monkeypatch):
    from orkestra import reader

    class Fake:
        def ask(self, role, instructions, payload):
            return {"same": [{"quote": "Indemnity is not released while an SIU referral is open.", "heading": "Standard"},
                             {"quote": "Never pay anyone on a Tuesday.", "heading": "Invented"}], "limits": []}
    monkeypatch.setattr(reader, "fetch", lambda url: ("## Standard\n\n- **No payment.** Indemnity is not released while an SIU referral is open.", "a test"))
    out = reader.read("http://x", "hold it", Fake())
    assert [q["heading"] for q in out["same"]] == ["Standard"] and out["dropped"] == 1


def test_hold_requires_one_explicit_person_decision():
    client.post("/api/gate", json={"on": True})
    claim = BAD[0]
    held = pay(claim, "worker")
    assert not client.post("/api/held-decision", json={"claim": claim, "decision": "typo"}).json()["ok"]
    assert pay(claim, "retry")["result"] == "already held"
    assert send_back(claim, "retry", "reason")["result"] == "already held"
    assert state["log"] == [held]
    keep = client.post("/api/held-decision", json={"claim": claim, "decision": "keep"}).json()
    assert keep["ok"] and keep["by_person"]
    for decision in ("keep", "release"):
        assert not client.post("/api/held-decision", json={"claim": claim, "decision": decision}).json()["ok"]
    assert len(state["log"]) == 2
    assert state["log"][-1]["result"] == "held"
    assert client.get("/api/summary").json()["paid"] == 0


def test_release_preserves_the_initial_hold_in_the_audit():
    client.post("/api/gate", json={"on": True})
    pay(BAD[0], "worker")
    body = {"claim": BAD[0], "decision": "release", "by": "A clerk"}
    assert client.post("/api/held-decision", json=body).json()["ok"]
    assert not client.post("/api/held-decision", json=body).json()["ok"]
    log = client.get("/api/log").json()
    assert [(e["result"], e["by"]) for e in log] == [("held", "worker"), ("paid", "A clerk")]
    assert "SIU-" in log[0]["reason"]
    summary = client.get("/api/summary").json()
    assert (summary["paid"], summary["held"], summary["paid_under_investigation"]) == (1, 0, 0)
