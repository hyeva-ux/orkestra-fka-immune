"""Exercise Work races without a network, graph or model."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest


@pytest.fixture
def work(monkeypatch):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    from backend import work
    monkeypatch.setattr(work, "PREVIEW", True)
    monkeypatch.setattr(work, "board", {"run": 1, "running": False, "entries": []})
    monkeypatch.setattr(work, "flow", {"question": {}, "confirmed": True, "answer": None})
    return work


@pytest.mark.parametrize("second", ["yes", "no"])
def test_only_one_answer_can_reach_the_desk(work, monkeypatch, second):
    started, finish = Event(), Event()
    calls = []

    def gate(path, body):
        assert path == "/api/gate"
        calls.append(body["on"])
        started.set()
        assert finish.wait(2)
        return {"gate": body["on"]}

    monkeypatch.setattr(work.runtime, "desk", gate)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(work.api_answer, {"run": 1, "decision": "yes"})
        assert started.wait(2)
        other = pool.submit(work.api_answer, {"run": 1, "decision": second})
        finish.set()
        assert first.result()["ok"]
        assert not other.result()["ok"]
    assert calls == [True]
    assert work.flow["answer"]["decision"] == "yes"


def test_gate_must_confirm_before_work_and_can_be_retried(work, monkeypatch):
    replies = iter([False, True])
    monkeypatch.setattr(work.runtime, "desk", lambda *_: {"gate": next(replies)})
    body = {"run": 1, "decision": "yes"}
    assert not work.api_answer(body)["ok"]
    assert not work.can_work(body)
    assert work.api_answer(body)["ok"]
    assert work.can_work(body)


def test_old_worker_cannot_pay_after_run_reset(work, monkeypatch):
    work.flow["answer"] = {"decision": "yes"}

    def desk(path):
        assert path == "/api/claim/sample"
        work.board["run"] += 1
        return {"claim": "sample", "status": "in queue", "decision": {"decision": "approved"}}

    monkeypatch.setattr(work.runtime, "desk", desk)
    assert not work.api_work_pay({"run": 1, "claim": "sample"})["ok"]


def test_audit_marks_missing_desk_history(work, monkeypatch):
    def unavailable(path):
        raise TimeoutError

    monkeypatch.setattr(work.runtime, "desk", unavailable)
    assert "Incomplete audit" in work.api_audit()[0]["what"]
    assert b"Incomplete audit" in work.api_audit("csv").body
