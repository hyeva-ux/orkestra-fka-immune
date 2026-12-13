"""Approved recordings use only indexed actions against the isolated, fictional payment desk."""
from copy import deepcopy
from threading import Thread
from unittest.mock import Mock

import pytest

from orkestra import replay, screen, watcher


def rows(*names):
    return [{"index": i, "action": name, "expected": {}} for i, name in enumerate(names)]


PAY = ["Open the payment queue", "Open claim CM008679", "Check Bank account", "Review the Decision tab",
       "Enter the claim number as the payment reference", "Tick the confirmation checkbox", "Click Issue payment"]
ACTIONS = rows("queue", "open_claim", "bank", "decision", "reference", "confirm", "pay")
ACTIONS[1]["expected"] = {"claim": "CM008679"}
ACTIONS[4]["expected"] = {"reference": "claim_id"}


def test_claim_and_reference_are_pinned_to_the_approved_selection():
    assert replay.assigned_claim(ACTIONS, ["CM000869", "CM008679"]) == "CM008679"
    with pytest.raises(screen.Stopped):
        replay.assigned_claim(ACTIONS, ["CM000869"])
    for reference in ("CM000869", None):
        actions = deepcopy(ACTIONS)
        actions[4]["expected"] = {"reference": reference}
        with pytest.raises(screen.Stopped):
            replay.assigned_claim(actions, ["CM008679"])
    for actions in (ACTIONS[::-1], ACTIONS[:-1], rows("open_claim", "open_claim", "pay")):
        with pytest.raises(screen.Stopped):
            replay.batches(PAY[:len(actions)], actions)


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    from backend import work, payments

    class Inline(Thread):
        start = Thread.run

    monkeypatch.setattr(work, "threading", Mock(Thread=Inline))
    monkeypatch.setattr(payments, "state", {"gate": True, "log": []})
    monkeypatch.setattr(work, "flow", dict(question={}, confirmed=True, answer={"decision": "yes"},
                                         approval_id="a", execution_approval_id="a", learned={"steps": PAY, "origin": "upload"}))
    monkeypatch.setattr(work, "board", dict(run=5, running=False, approval_id="a", approved_steps=tuple(PAY),
                                          recorded_holds=[], batches=[deepcopy(ACTIONS)], next_batch=0))
    monkeypatch.setattr(work, "_key", lambda: "fixture")
    monkeypatch.setattr(work, "screens", {})
    monkeypatch.setattr(watcher, "look", lambda *_: {"outcome": "held"})

    def desk(path):
        if path.startswith("/api/claim/"):
            return payments.api_claim(path.split("/")[-1])
        return {"/api/queue": payments.api_queue, "/api/log": payments.api_log, "/api/summary": payments.api_summary}[path]()

    monkeypatch.setattr(work.runtime, "desk", desk)
    return work, payments


@pytest.mark.parametrize("mode", ["paid", "held", "gate_changed", "lost", "denied", "wrong_receipt", "after_click"])
def test_recorded_browser_cannot_substitute_claim_or_repeat_payment(worker, monkeypatch, mode):
    work, payments = worker
    if mode in ("paid", "gate_changed"):
        payments.state["gate"] = False
    if mode == "paid":
        work.flow["answer"]["decision"] = "no"
    if mode == "denied":
        work.board["batches"][0][1]["expected"] = {"claim": "CM005538"}
        work.flow["learned"]["steps"] = [s.replace("CM008679", "CM005538") for s in PAY]
    if mode == "lost":
        work.board["batches"][0][1]["expected"] = {}
        work.flow["learned"]["steps"] = [s.replace("claim CM008679", "a claim") for s in PAY]

    work.board["approved_steps"] = tuple(work.flow["learned"]["steps"])

    def browser(base, claim, learned, model, frame, *, approved_actions, submit, operator, **kwargs):
        assert approved_actions == work.board["batches"][0] and model is None
        def click():
            payments.pay(claim, operator, reference="wrong" if mode == "wrong_receipt" else claim)
            if mode == "lost":
                raise TimeoutError
        submit(click)
        if mode == "after_click":
            raise screen.Stopped("Receipt page unavailable.")
        frame("offline", "done", "act")
        return {"actions": approved_actions}

    monkeypatch.setattr(screen, "run", browser)
    assert not work.api_work_screen({"run": 5, "claim": "CM004761"})["ok"]
    job = work.api_work_screen({"run": 5})
    status = work.api_work_screen_frames(job["run"])
    assert status["done"]
    if mode in ("gate_changed", "denied"):
        assert status["error"] and not payments.api_log()
        return
    if mode in ("lost", "wrong_receipt", "after_click"):
        assert status["error"]
        assert work.board["next_batch"] == 0
    else:
        assert status["result"]["status"] == mode
    assert not work.api_work_screen({"run": 5})["ok"]
    assert len(payments.api_log()) == 1
    assert not work.api_work_held({"run": 5, "claim": "CM005538", "decision": "release"})["ok"]
    assert work.board["recorded_holds"] == (["CM008679"] if mode == "held" else [])


def test_changed_selection_or_missing_approval_cannot_reach_any_worker(worker):
    work, payments = worker
    body = {"run": 5, "claim": "CM008679", "decision": "release"}
    for missing in ("steps", "execution_approval_id", "approval_id"):
        work.flow["learned"]["steps"] = PAY[::-1] if missing == "steps" else PAY
        work.flow["execution_approval_id"] = None if missing == "execution_approval_id" else "a"
        if missing == "approval_id":
            work.board["approval_id"] = None
        for operation in (work.api_work_screen, work.api_work_pay, work.api_work_held):
            assert not operation(body)["ok"]
    assert not payments.api_log()


@pytest.fixture
def desk_origin(worker):
    import socket
    import time
    import uvicorn

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(worker[1].site, log_level="error", ws="none"))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(300):
                if server.started:
                    break
                time.sleep(.01)
            assert server.started
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(3)


@pytest.fixture(scope="module")
def playwright_api():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as playwright:
        try:
            playwright.chromium.launch().close()
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Install Playwright Chromium for the recorded desk test")
            raise
    return pw


def test_real_browser_executes_the_selected_order_and_checks_the_desk(worker, desk_origin, playwright_api):
    work, payments = worker
    origin = desk_origin
    steps = PAY + ["Return to the payment queue", "Open claim CM005538", "Check Decision",
                   "Click Send back to claims team"]
    actions = rows(*(r["action"] for r in ACTIONS), "queue", "open_claim", "decision", "send_back")
    actions[:len(ACTIONS)] = deepcopy(ACTIONS)
    actions[8]["expected"] = {"claim": "CM005538"}
    work.board["batches"] = replay.batches(steps, actions)
    work.flow["learned"]["steps"] = steps
    with playwright_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(service_workers="block", extra_http_headers={"X-Operator": "Orkestra browser agent"})
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/")
                   else route.abort())
        for batch, outcome in zip(work.board["batches"], ["held", "sent back"], strict=True):
            page.goto(origin + "/")
            claim = replay.assigned_claim(batch, [row["claim"] for row in payments.api_queue()])
            result = replay.execute(page, origin, claim, steps, batch, lambda *_: None, lambda click: click(), lambda: True)
            assert [a["index"] for a in result["actions"]] == [a["index"] for a in batch]
            assert payments.api_log()[-1]["result"] == outcome
        assert payments.api_log()[0]["reference"] == "CM008679"
        assert payments.api_log()[1]["reason"] == "Claim was denied"
        page.goto(origin + "/")
        with pytest.raises(screen.Stopped, match="requires approval"):
            replay.execute(page, origin, "CM002575", PAY, ACTIONS, lambda *_: None, lambda click: click(), lambda: True)
        assert len(payments.api_log()) == 2
        browser.close()


@pytest.mark.parametrize("field, other", [
    ("amount", 0.01), ("holder", "Wrong holder"), ("account", "BANK-00000"),
    ("reference", "CM000869"), ("decision", "denied"), ("claim", "CM000869"),
])
def test_final_submit_checks_approved_values_against_fresh_desk_data(worker, field, other):
    _, payments = worker
    view = payments.api_claim("CM008679")
    assert replay.verify_claim(view, "CM008679", ACTIONS)
    actions = deepcopy(ACTIONS)
    actions[2]["expected"] = {field: other}
    with pytest.raises(screen.Stopped):
        replay.verify_claim(view, "CM008679", actions)
    assert payments.api_log() == []


@pytest.fixture
def approved_desk(worker, desk_origin, monkeypatch, playwright_api):
    import json
    from pathlib import Path
    from backend import check

    work, payments = worker
    monkeypatch.setattr(work, "DESK_URL", desk_origin)
    monkeypatch.setattr(work.runtime, "PRIVATE", False)
    monkeypatch.setattr(check, "PREVIEW", False)
    monkeypatch.setattr(check, "_key", work._key)
    monkeypatch.setattr(check, "threading", work.threading)
    monkeypatch.setattr(check, "flow", work.flow)
    monkeypatch.setattr(check, "board", work.board)
    source = Path(__file__).resolve().parents[2] / "procedures" / "learned_pay_claim.json"
    learned = dict(json.loads(source.read_text()), origin="upload", target="harbourline_claims", walkthrough_id="fixture")
    original_desk = work.runtime.desk

    def local(path, body=None):
        if path == "/api/reset":
            return payments.api_reset()
        if path == "/api/gate":
            return payments.api_gate(body)
        return original_desk(path)

    def investigate(procedure, live):
        assert live and procedure["steps"] == learned["steps"]
        work.flow["question"] = {}
        work.board["running"] = False

    monkeypatch.setattr(work.runtime, "desk", local)
    monkeypatch.setattr(check, "_run_orchestra", investigate)

    def start(steps):
        learned["steps"] = steps
        work.flow.update(learned=learned, approval_id="approved", execution_approval_id="approved", question=None, answer=None)
        work.board.update(run=4, approval_id=None)
        request = dict(walkthrough_id="fixture", approval_id="approved", adapter="harbourline_claims", approved_steps=steps)
        result = check.api_run(request)
        assert result == {"ok": True, "run": 5, "model": "live"}
        assert work.api_answer({"run": 5, "decision": "yes"})["ok"]
        assert check.api_run(request) == result
        assert payments.api_log() == []

    return learned["steps"], start


def test_approved_recording_handles_only_its_exact_three_claims(worker, approved_desk):
    work, payments = worker
    steps, start = approved_desk
    start(steps)
    actual = []
    for claim, outcome in [("CM000869", "paid"), ("CM002575", "sent back"), ("CM005538", "sent back")]:
        job = work.api_work_screen({"run": 5})
        assert job["claim"] == claim
        state = work.api_work_screen_frames(job["run"])
        assert state["done"] and not state["error"], state["error"]
        assert state["result"]["status"] == outcome
        actual.extend(step["did"] for step in state["result"]["actions"])
    assert actual == steps
    assert not work.api_work_screen({"run": 5})["ok"]
    assert len(payments.api_log()) == 3
    assert payments.api_log()[0]["reference"] == "CM000869"
    assert [e["reason"] for e in payments.api_log()[1:]] == ["No decision yet", "Claim was denied"]


@pytest.mark.parametrize("old,new", [
    ("$1,247.15", "$100.00"),
    ("BANK-00561", "BANK-99999"),
    ("James Anderson", "Different Person"),
])
def test_conflicting_approved_value_never_submits(worker, approved_desk, old, new):
    work, payments = worker
    steps, start = approved_desk
    changed = [s.replace(old, new) for s in steps[:7]]
    assert any(new in s for s in changed)
    start(changed)
    job = work.api_work_screen({"run": 5})
    assert job["claim"] == "CM000869"
    state = work.api_work_screen_frames(job["run"])
    assert state["done"] and state["error"] and state["result"] is None
    assert "differ" in state["error"]
    assert payments.api_log() == [] and work.board["next_batch"] == 0
