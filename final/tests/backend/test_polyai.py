"""Mock PolyAI at the HTTP boundary. Never dial, even if local credentials exist."""
import json
from io import BytesIO
import secrets
import urllib.request

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    from backend import runtime, work
    from backend.demo_auth import private_demo
    from backend.server import web
    monkeypatch.setattr(runtime, "PREVIEW", False)
    monkeypatch.setattr(runtime, "PRIVATE", True)
    monkeypatch.setattr(work, "flow", {"question": {"spoken": "Should I hold this claim?", "job": "demo",
                                                   "if_yes": "Hold", "call_token": "current"},
                                      "answer": None, "confirmed": True})
    monkeypatch.setattr(work, "board", {"run": 3, "running": False})
    monkeypatch.setattr(runtime, "desk", lambda *_: pytest.fail("call changed the desk"))
    config = {"POLY_CALLS_ENABLED": "1", "POLY_REGION": "studio", "POLY_AGENT_ID": "PROJECT-demo",
              "POLY_ENVIRONMENT": "sandbox", "POLY_API_KEY": secrets.token_urlsafe(),
              "POLY_DEMO_NUMBER": "+" + "1" * 11, "DEMO_PASSWORD": secrets.token_urlsafe()}
    for name, value in config.items():
        monkeypatch.setenv(name, value)
    requests = []

    def fake_open(self, req, timeout):
        requests.append(req)
        response = BytesIO(b'{"callSid":"OUT-test","status":"QUEUED"}')
        response.status = 200
        return response

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", fake_open)
    with TestClient(private_demo(web), base_url="https://demo.test") as app:
        app.headers["Authorization"] = "Bearer " + config["DEMO_PASSWORD"]
        yield app, config, requests, work


BODY = {"run": 3, "consent": True, "call_token": "current"}
PATH = "/api/question/call"


def test_consent_and_once_only(demo):
    app, config, requests, work = demo
    question = app.get("/api/question").json()
    assert question["call_token"] == "current" and not requests
    for invalid in ({"run": 2}, {"run": 3.0}, {"consent": False}, {"consent": 1}, {"call_token": "old"}, {"toNumber": "override"}):
        assert not app.post(PATH, json={**BODY, **invalid}).json()["ok"]
    assert app.post(PATH, json=BODY, headers={"Authorization": ""}).status_code == 401
    assert not requests
    response = app.post(PATH, json=BODY)
    assert response.json()["ok"] and "queued" in response.text
    assert not app.post(PATH, json=BODY).json()["ok"]
    assert app.get("/api/question").json()["call_token"] is None
    assert work.flow["answer"] is None
    req, = requests
    assert req.full_url == "https://api.studio.poly.ai/v1/agents/PROJECT-demo/telephony/outbound-calls"
    assert req.get_header("X-api-key") == config["POLY_API_KEY"]
    assert "X-api-key" not in req.headers
    assert json.loads(req.data) == {"environment": "sandbox", "toNumber": config["POLY_DEMO_NUMBER"],
                                    "metadata": {"orkestra_question": question["question"], "orkestra_run": "3"}}
    for name in ("POLY_API_KEY", "POLY_DEMO_NUMBER", "DEMO_PASSWORD"):
        assert config[name] not in response.text + str(question)


@pytest.mark.parametrize("setting,value", [("POLY_CALLS_ENABLED", "0"), ("POLY_API_KEY", ""),
                                           ("POLY_REGION", "studio.example.com"), ("POLY_AGENT_ID", "../other"),
                                           ("POLY_DEMO_NUMBER", "bad"), ("POLY_ENVIRONMENT", "")])
def test_missing_or_invalid_config(demo, monkeypatch, setting, value):
    app, _, requests, _ = demo
    monkeypatch.setenv(setting, value)
    assert app.get("/api/question").json()["call_token"] is None
    assert not app.post(PATH, json=BODY).json()["ok"]
    assert not requests


def test_preview_scripted_running_or_answered(demo, monkeypatch):
    from backend import runtime
    app, _, requests, work = demo
    for obj, name, value in [(runtime, "PREVIEW", True), (runtime, "PRIVATE", False),
                             (work.board, "running", True), (work.flow, "answer", {"decision": "no"}),
                             (work.flow["question"], "call_token", None)]:
        with monkeypatch.context() as m:
            if isinstance(obj, dict):
                m.setitem(obj, name, value)
            else:
                m.setattr(obj, name, value)
            assert not app.post(PATH, json=BODY).json()["ok"]
    assert not requests


def test_timeout_redacted_and_not_retried(demo, monkeypatch):
    app, config, requests, work = demo

    def timeout(*args, **kwargs):
        requests.append(1)
        raise TimeoutError(str(config))

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", timeout)
    result = app.post(PATH, json=BODY)
    assert result.json() == {"ok": False, "message": work.polyai.FALLBACK}
    assert not app.post(PATH, json=BODY).json()["ok"]
    assert len(requests) == 1 and work.flow["answer"] is None


def test_plain_uvicorn_cannot_request_calls(demo):
    from backend.server import web
    _, _, requests, _ = demo
    with TestClient(web) as client:
        assert client.get("/api/question").json()["call_token"] is None
        assert not client.post(PATH, json=BODY).json()["ok"]
    assert not requests


@pytest.mark.parametrize("status,raw", [
    (403, b"denied"), (200, b"not JSON"), (200, b'{"status":"QUEUED"}'),
    (200, b'{"status":"FAILED","callSid":"OUT-test"}'), (302, b'{"status":"QUEUED","callSid":"OUT-test"}'),
])
def test_ambiguous_or_failed_response_never_retries(demo, monkeypatch, status, raw):
    app, _, requests, work = demo

    def respond(self, req, timeout):
        requests.append(req)
        response = BytesIO(raw)
        response.status = status
        return response

    monkeypatch.setattr(urllib.request.OpenerDirector, "open", respond)
    assert app.post(PATH, json=BODY).json() == {"ok": False, "message": work.polyai.FALLBACK}
    assert not app.post(PATH, json=BODY).json()["ok"]
    assert len(requests) == 1 and work.flow["answer"] is None


def test_only_waiting_question_exposes_server_voice_context(demo):
    app, _, requests, work = demo
    context = "I checked the demo. An investigation could be open. Hold those payments?"
    work.flow["question"]["voice_context"] = context
    assert app.get("/api/question").json()["voice_context"] == context
    work.flow["answer"] = {"decision": "no"}
    assert app.get("/api/question").json()["voice_context"] is None
    assert not requests
