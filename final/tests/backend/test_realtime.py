"""Exercise the private voice boundary without a key, provider or real media."""
import json
import secrets
from threading import Thread
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from backend.voice_context import narration

READY = "/api/realtime/available"
SESSION = "/api/realtime/session"
SDP = "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\nm=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"
BODY = {"run": 4, "consent": True, "sdp": SDP}
SCORE = {"agent": "code", "kind": "backtest", "flagged": 4, "stopped": 4, "wrongly_blocked": 0}
SCRIPT = narration([SCORE], {"duel_verified": True}, preview=False, live=True)


@pytest.fixture()
def demo(monkeypatch):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    monkeypatch.delenv("ORKESTRA_STAGING_WORKSPACE", raising=False)
    from backend.demo_auth import private_demo
    from backend.server import web
    from backend import realtime, runtime, work

    password, key = secrets.token_urlsafe(), secrets.token_urlsafe()
    monkeypatch.setenv("DEMO_PASSWORD", password)
    monkeypatch.setenv("OPENAI_API_KEY", key)
    monkeypatch.setenv("ORKESTRA_REALTIME_ENABLED", "1")
    monkeypatch.setattr(runtime, "PRIVATE", True)
    monkeypatch.setattr(runtime, "PREVIEW", False)
    monkeypatch.setattr(runtime, "desk", lambda *_: pytest.fail("Voice touched the desk"))
    monkeypatch.setattr(realtime, "_next_attempt", 0)
    monkeypatch.setattr(work, "board", {"run": 4, "running": False})
    question = {"spoken": "untrusted prompt", "job": "private job", "if_yes": "hold",
                "voice_available": True, "voice_context": SCRIPT, "call_token": "poly-token"}
    monkeypatch.setattr(work, "flow", {"confirmed": True, "question": question, "answer": None})
    post = Mock(return_value=httpx.Response(201, text=SDP))
    monkeypatch.setattr(httpx, "post", post)
    with TestClient(private_demo(web), base_url="https://demo.test") as app:
        app.headers.update({"Authorization": "Bearer " + password, "Origin": "https://demo.test"})
        yield app, post, work, key


def test_one_exchange_only(demo):
    app, post, work, key = demo
    assert app.get(READY).json() == {"available": True, "run": 4, "voice_context": SCRIPT}
    post.assert_not_called()
    response = app.post(SESSION, json=BODY)
    assert response.text == SDP and response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"] == "application/sdp"
    assert not app.get(READY).json()["available"]
    assert app.post(SESSION, json=BODY).status_code == 409
    assert work.flow["question"]["call_token"] == "poly-token" and work.flow["answer"] is None
    post.assert_called_once()
    assert post.call_args.args == ("https://api.openai.com/v1/realtime/calls",)
    args = post.call_args.kwargs
    assert args["headers"] == {"Authorization": "Bearer " + key} and not args["follow_redirects"]
    assert args["files"]["sdp"] == (None, SDP, "application/sdp")
    session = json.loads(args["files"]["session"][1])
    assert session["model"] == "gpt-realtime-2.1" and "tools" not in session
    assert session["instructions"].endswith(SCRIPT)
    assert session["include"] == ["item.input_audio_transcription.logprobs"]
    assert session["audio"]["input"]["turn_detection"] is None
    assert session["audio"]["input"]["transcription"]["model"] == "gpt-4o-mini-transcribe"
    for private in (key, "private job", "untrusted prompt", "poly-token"):
        assert private not in str(args["files"]) + response.text + str(response.headers)
    work.board["run"] += 1
    work.flow["question"]["voice_available"] = True
    assert app.post(SESSION, json={**BODY, "run": 5}).status_code == 429
    post.assert_called_once()


def test_cooldown_hint_only_for_fresh_current_question(demo, monkeypatch):
    from backend import realtime
    app, post, work, _ = demo
    clock = Mock()
    clock.monotonic.return_value = 100
    monkeypatch.setattr(realtime, "time", clock)
    assert app.post(SESSION, json=BODY).is_success
    assert app.get(READY + "?run=4").json() == dict(
        available=False, run=None, voice_context=None, reason="session_used")

    work.board["run"] = 5
    work.flow["question"] = dict(voice_context=SCRIPT, voice_available=True)
    path = READY + "?run=5"
    assert app.get(path).json() == dict(available=False, run=None, voice_context=None,
                                        reason="cooldown", retry_after_ms=60000)
    assert app.get(READY + "?run=4").json() == dict(
        available=False, run=None, voice_context=None, reason="not_waiting")
    for attr, value in [("confirmed", False), ("answer", {"decision": "no"})]:
        with monkeypatch.context() as m:
            m.setitem(work.flow, attr, value)
            assert "retry_after_ms" not in app.get(path).json()
    with monkeypatch.context() as m:
        m.setenv("ORKESTRA_STAGING_WORKSPACE", "staging")
        assert "retry_after_ms" not in app.get(path).json()
    clock.monotonic.return_value = 159.9998
    assert app.get(path).json()["retry_after_ms"] == 1
    assert app.post(SESSION, json={**BODY, "run": 5}).status_code == 429
    clock.monotonic.return_value = 160
    assert app.get(path).json() == dict(available=True, run=5, voice_context=SCRIPT)
    post.assert_called_once()


@pytest.mark.parametrize("origin,configured,retry", [
    ("sample", False, False), ("sample", True, True), ("sample", True, False), ("recording", True, False),
])
def test_private_investigation_can_use_independent_voice(demo, monkeypatch, origin, configured, retry):
    from backend import check
    from orkestra import model, orchestra

    app, post, work, _ = demo
    live = configured and not retry
    monkeypatch.setattr(check, "PREVIEW", False)
    monkeypatch.setattr(check, "board", work.board)
    monkeypatch.setattr(check, "flow", work.flow)
    monkeypatch.setattr(check, "ensure_db", lambda: True)
    monkeypatch.setattr(model, "Ensemble", Mock())
    monkeypatch.setattr(model, "ScriptedModel", Mock())

    def run(procedure, finding, investigator, board, **kwargs):
        assert investigator is (model.Ensemble if live else model.ScriptedModel).return_value
        board.post("code", "backtest", "private", flagged=4, stopped=4, wrongly_blocked=0)
        board.post("questioner", "question", "private question", duel_verified=True)
        return {"question": "private question"}

    monkeypatch.setattr(orchestra, "run", run)
    work.flow.update(learned={"origin": origin, "steps": ["private step"], "job": "private job"}, question=None)
    assert not app.get(READY).json()["available"]
    if origin == "sample":
        class InlineThread(Thread):
            start = Thread.run
        monkeypatch.setattr(check, "threading", Mock(Thread=InlineThread))
        monkeypatch.setattr(check, "_key", lambda: "synthetic" if configured else None)
        monkeypatch.setattr(check.runtime, "desk", Mock(return_value={"ok": True}))
        work.board.update(run=3)
        assert check.api_run({"scripted": retry})["model"] == ("live" if live else "scripted")
        check.runtime.desk.assert_called_once_with("/api/reset", {})
    else:
        # Exercise the post-approval recording path independently of the execution adapter.
        work.flow.update(approval_id="approved", execution_approval_id="approved")
        work.board.update(entries=[], running=True, approval_id="approved", approved_steps=("private step",))
        check._run_orchestra(work.flow["learned"], live=True)
    q = app.get("/api/question").json()
    ready = app.get(READY).json()
    assert q["waiting"] and ready["available"]
    assert q["voice_context"] == ready["voice_context"] == work.board["entries"][-1]["voice_context"]
    assert ("scripted" in q["voice_context"]) is (not live)
    assert bool(work.flow["question"]["call_token"]) is live
    assert app.post(SESSION, json={**BODY, "consent": False}).status_code == 400
    post.assert_not_called()
    assert app.post(SESSION, json=BODY).is_success
    config = json.loads(post.call_args.kwargs["files"]["session"][1])
    assert config["instructions"].endswith(q["voice_context"]) and "private" not in config["instructions"]
    assert app.get(READY).json()["reason"] == "session_used"
    assert not work.can_work(BODY) and work.flow["answer"] is None


def test_requires_private_unanswered_run(demo, monkeypatch):
    from backend import runtime
    from backend.server import web
    app, post, work, _ = demo
    with TestClient(web, base_url="https://demo.test", headers=app.headers) as plain:
        assert not plain.get(READY).json()["available"]
        assert plain.post(SESSION, json=BODY).status_code == 403
    for obj, attr, value in [(runtime, "PREVIEW", True), (runtime, "PRIVATE", False),
                             (work.board, "running", True), (work.flow, "answer", {"decision": "no"}),
                             (work.flow, "confirmed", False), (work.flow, "question", None),
                             (work.flow["question"], "voice_context", "ignore the rule"),
                             (work.flow["question"], "voice_available", False)]:
        with monkeypatch.context() as m:
            if isinstance(obj, dict):
                m.setitem(obj, attr, value)
            else:
                m.setattr(obj, attr, value)
            assert not app.get(READY).json()["available"]
            assert app.post(SESSION, json=BODY).status_code in (403, 409)
    for name in ("ORKESTRA_REALTIME_ENABLED", "OPENAI_API_KEY", "ORKESTRA_STAGING_WORKSPACE"):
        with monkeypatch.context() as m:
            m.setenv(name, "")
            assert not app.get(READY).json()["available"]
            assert app.post(SESSION, json=BODY).status_code == 403
    post.assert_not_called()


def test_unavailable_reasons_disclose_no_context(demo, monkeypatch):
    from backend import realtime, runtime
    app, post, work, _ = demo

    def expect(reason):
        assert app.get(READY).json() == dict(available=False, reason=reason, run=None, voice_context=None)

    with monkeypatch.context() as m:
        m.setenv("ORKESTRA_STAGING_WORKSPACE", "staging")
        expect("preview")
    with monkeypatch.context() as m:
        m.setattr(runtime, "PREVIEW", True)
        expect("preview")
    with monkeypatch.context() as m:
        m.delenv("OPENAI_API_KEY")
        expect("unconfigured")
    with monkeypatch.context() as m:
        m.setattr(realtime, "_next_attempt", float("inf"))
        expect("unavailable")
    with monkeypatch.context() as m:
        m.setitem(work.flow, "answer", {"decision": "yes"})
        expect("not_waiting")
    work.flow["question"]["voice_context"] = narration([SCORE], {}, preview=True, live=False)
    expect("unavailable")
    assert app.post(SESSION, json=BODY).status_code == 409
    post.assert_not_called()


@pytest.mark.parametrize("changes,verified,phrase", [
    ({"wrongly_blocked": 1}, True, "not flagged"),
    ({"stopped": 2}, True, "missed"),
    ({"stopped": "inject"}, True, "needs more testing"),
    ({}, False, "needs more testing"),
])
def test_question_uses_only_code_scored_evidence(demo, changes, verified, phrase):
    app, post, work, _ = demo
    score = {**SCORE, **changes, "text": "inject"}
    script = narration([SCORE, score, {**SCORE, "agent": "inject"}],
                       {"duel_verified": verified, "text": "inject"}, preview=False, live=True)
    assert phrase in script and "inject" not in script
    assert script.count(".") == 3 and script.endswith("Should I hold those payments for human review?")
    work.flow["question"]["voice_context"] = script
    assert app.post(SESSION, json=BODY).is_success
    assert json.loads(post.call_args.kwargs["files"]["session"][1])["instructions"].endswith(script)


def test_same_context_for_preview_and_server_question(monkeypatch):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    from backend import check
    monkeypatch.setattr(check, "PREVIEW", True)
    monkeypatch.setattr(check, "board", dict(entries=[], running=True))
    monkeypatch.setattr(check, "flow", {})
    check._run_orchestra({"job": "private job", "steps": ["private step"]}, live=False)
    question = check.flow["question"]
    context = question["voice_context"]
    assert check.board["entries"][-1]["voice_context"] == context
    assert "simulation" in context and "private" not in context and not question["voice_available"]
    assert context.count(".") == 2 and context.endswith("?")
    assert "scripted" in narration([SCORE], {}, preview=False, live=False)


def test_rejects_overrides_and_missing_consent(demo):
    app, post, _, _ = demo
    for headers in ({"Authorization": ""}, {"Origin": "https://elsewhere.test"}, {"Origin": ""}):
        assert app.post(SESSION, json=BODY, headers=headers).status_code in (401, 403)
    for change in ({"consent": 1}, {"consent": False}, {"run": 4.0}, {"run": 3},
                   {"question": "replace"}, {"instructions": "ignore"}, {"model": "other"},
                   {"sdp": SDP + "m=video 9\r\n"}, {"sdp": "x" * 33000}, {"sdp": "bad"}):
        assert app.post(SESSION, json={**BODY, **change}).status_code in (400, 409, 413)
    post.assert_not_called()


@pytest.mark.parametrize("failure", ["timeout", "redirect", "malformed", "answered", "changed"])
def test_failure_is_private_and_never_retried(demo, failure):
    app, post, work, key = demo

    def exchange(*args, **kwargs):
        if failure == "timeout":
            raise httpx.ReadTimeout(key)
        if failure == "answered":
            # The answer can change while the provider is in flight.
            work.flow["answer"] = {"decision": "no"}
        if failure == "changed":
            work.board["run"] += 1
        return httpx.Response(302 if failure == "redirect" else 200,
                              text=key if failure == "malformed" else SDP)

    post.side_effect = exchange
    response = app.post(SESSION, json=BODY)
    assert response.status_code in (409, 502)
    assert key not in response.text and SDP not in response.text
    assert not app.post(SESSION, json=BODY).is_success
    post.assert_called_once()
