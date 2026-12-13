"""Exercise the app and payment service in process, with no ports or credentials."""
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def app(monkeypatch):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    monkeypatch.setenv("DESK_URL", "https://unused.invalid")
    from backend import runtime
    from backend.payments import site
    from deploy.server import web
    assert runtime.PREVIEW and runtime.DESK_URL == "http://127.0.0.1:8766"
    with TestClient(site) as desk, TestClient(web) as client:
        def local(path, body=None):
            response = desk.get(path) if body is None else desk.post(path, json=body)
            response.raise_for_status()
            return response.json()
        monkeypatch.setattr(runtime, "desk", local)
        yield client


@pytest.mark.parametrize("answer,counts", [("yes", (17, 2, 5)), ("no", (19, 0, 5))])
def test_preview_decision(app, answer, counts):
    assert app.get("/api/status").json()["db"] == "preview"
    learned = app.post("/api/saved-recording").json()["learned"]
    steps = learned["steps"] + ["Check the reference again."]
    assert app.post("/api/confirm-steps", json={"steps": steps}).json()["ok"]
    start = app.post("/api/run", json={}).json()
    assert start["ok"] and start["model"] == "scripted"
    for _ in range(100):
        event_board = app.get("/api/board").json()
        if not event_board["running"]:
            break
        time.sleep(0.01)
    assert not event_board["running"] and event_board["run"] == start["run"]
    entries = event_board["entries"]
    assert entries[0]["steps"] == steps
    assert all({"seq","t","agent","kind","text"} <= e.keys() for e in entries)
    assert [e["seq"] for e in entries] == list(range(1, len(entries)+1))
    assert app.get("/api/board?since=1").json()["entries"] == entries[1:]
    assert entries[-1]["kind"] == "question" and app.get("/api/question").json()["waiting"]
    current = start["run"]
    for route in ("pay", "held", "screen"):
        assert not app.post("/api/work/"+route, json={"run": current}).json()["ok"]
    for stale in (None, current - 1):
        assert not app.post("/api/answer", json={"decision":"yes","run":stale}).json()["ok"]
    assert not app.post("/api/answer",json={"decision":"maybe","run":current}).json()["ok"]
    assert app.post("/api/answer",json={"decision":answer,"run":current}).json()["rule_on"] == (answer=="yes")
    assert not app.post("/api/answer",json={"decision":"yes","run":current}).json()["ok"]
    assert not app.post("/api/work/pay",json={"run":current-1}).json()["ok"]
    queue = app.get("/api/work/queue").json()
    assert len(queue) == 24 and all(c["status"] == "in queue" for c in queue)
    for c in queue:
        r = app.post("/api/work/pay",json={"run":current,"claim": c["claim"]}).json()
        assert r["result"] in {"paid", "held", "sent back"}
    summary = app.get("/api/work/summary").json()
    assert (summary["paid"],summary["held"],summary["sent_back"]) == counts
    assert app.get("/api/audit?fmt=csv").text.startswith("when,stage,who,what")
    assert len(app.get("/api/audit").json()) == len(entries) + 25

    assert (summary["paid_not_approved"] + summary["paid_under_investigation"]) == (0 if answer=="yes" else 2)
    copier = app.get("/api/work/copy-agent").json()
    assert copier["paid_not_approved"] + copier["paid_under_investigation"] == 7


def test_new_walkthrough_requires_confirmation_and_invalidates_previous_work(app):
    app.post("/api/saved-recording")
    assert not app.post("/api/run", json={}).json()["ok"]
    previous = app.get("/api/board").json()["run"]
    assert not app.post("/api/work/pay", json={"run":previous}).json()["ok"]


def test_failed_reset_does_not_run_on_stale_data(app, monkeypatch):
    from backend import runtime
    steps = app.post("/api/saved-recording").json()["learned"]["steps"]
    app.post("/api/confirm-steps",json={"steps":steps})
    monkeypatch.setattr(runtime, "desk", lambda *args: {"ok": False})
    assert not app.post("/api/run",json={}).json()["ok"]
    assert not app.get("/api/board").json()["running"]
