"""Browser handoff tests using only the fictional desk and scripted actions."""
from threading import Event
import time

import pytest

from orkestra import model, screen, watcher


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    from backend import work, payments
    monkeypatch.setattr(payments, "state", {"gate": True, "log": []})
    monkeypatch.setattr(work, "flow", {"confirmed": True, "question": {}, "answer": {"decision": "yes"}, "learned": {}})
    monkeypatch.setattr(work, "board", {"run": 1, "running": False})
    monkeypatch.setattr(work, "screens", {})
    monkeypatch.setattr(work, "_key", lambda: "fixture")
    monkeypatch.setattr(model, "LiveModel", lambda **kwargs: object())
    monkeypatch.setattr(watcher, "look", lambda *_: {"outcome": "held"})

    def desk(path):
        if path.startswith("/api/claim/"):
            return payments.api_claim(path.split("/")[-1])
        return {"/api/queue": payments.api_queue, "/api/log": payments.api_log}[path]()

    monkeypatch.setattr(work.runtime, "desk", desk)
    return work, payments


def wait_done(job):
    for _ in range(200):
        if job["done"]:
            return
        time.sleep(.01)
    pytest.fail("browser did not exit")


def test_browser_limits_actions_to_assigned_claim():
    screen.check_target({"kind": "a", "path": "/claim/A"}, "A", "/")
    for action in ("/pay", "/send-back"):
        target = {"kind": "button", "claim": "A", "submit": action}
        screen.check_target(target, "A", "/claim/A?tab=decision")
        with pytest.raises(ValueError):
            screen.check_target(target, "A", "/claim/B")
        with pytest.raises(ValueError):
            screen.check_target(dict(target, claim="B"), "A", "/claim/A")
    with pytest.raises(ValueError):
        screen.check_target({"kind": "a", "path": "/claim/B"}, "A", "/")
    with pytest.raises(ValueError):
        screen.check_target({"kind": "button", "claim": "A", "submit": "/held"}, "A", "/claim/A")


@pytest.mark.parametrize("case", ["reset", "overlap", "lost", "success"])
def test_screen_submission_checks_run_claim_and_receipt(worker, monkeypatch, case):
    work, payments = worker
    ready, resume = Event(), Event()
    claim = "CM008679"
    body = {"run": 1, "claim": claim}
    clicks = []

    def browser(base, assigned, learned, model, frame, *, submit, operator, **kwargs):
        ready.set()
        assert resume.wait(2)

        def click():
            assert work.run_lock.locked()
            clicks.append(assigned)
            payments.pay(assigned, operator)
            if case == "lost":
                raise TimeoutError("private details")

        submit(click)
        frame("fixture", "done", "end")
        return {"actions": [{}]}

    monkeypatch.setattr(screen, "run", browser)
    assert not work.api_work_screen(dict(body, claim="unknown"))["ok"]
    job = work.api_work_screen(body)
    assert ready.wait(2)
    assert not work.api_work_screen(body)["ok"]
    if case == "reset":
        work.board["run"] += 1
        payments.api_reset()
    if case == "overlap":
        payments.pay(claim, "Orkestra worker")
    resume.set()
    state = work.screens[job["run"]]
    wait_done(state)
    if case == "success":
        assert state["result"]["status"] == "held"
        assert state["sight"]["agrees"]
    else:
        assert state["result"] is None and state["error"]
        assert "private details" not in state["error"]
    assert clicks == ([claim] if case in ("success", "lost") else [])
    if case == "reset":
        assert not payments.api_log()
        assert not work.api_work_screen_frames(job["run"])["ok"]
    else:
        assert len(payments.api_log()) == 1
        assert not work.api_work_screen(body)["ok"]
