"""Model configuration tests with temporary files and no provider traffic."""
from io import BytesIO
import json
import os
import secrets
import urllib.request

import pytest

from orkestra import claim_worker, model, watcher


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith("ORKESTRA_") or name == "GEMINI_API_KEY":
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    # Load the routers in preview before exercising live credential lookup.
    # Otherwise check.py starts graph warm-up and caches live mode for later tests.
    from backend import runtime, server
    assert server.PREVIEW
    monkeypatch.setattr(runtime, "PREVIEW", False)
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_kw: pytest.fail("unexpected network request"))
    return runtime


@pytest.mark.parametrize("url,token", [
    ("", ""), ("", "stub"), ("https://api.invalid/v1", ""), ("https://api.invalid", "missing"),
    ("http://api.invalid", "stub"), ("https://u:p@api.invalid", "stub"), ("https://api.invalid/?x=1", "stub"),
    ("https://api.invalid:bad", "stub"), ("https://[", "stub"),
])
def test_incomplete_configuration_never_contacts_provider(isolated, monkeypatch, url, token):
    monkeypatch.setenv("ORKESTRA_MODEL_URL", url)
    monkeypatch.setenv("ORKESTRA_MODEL_KEY", token)
    assert isolated._key() is None
    with pytest.raises(RuntimeError, match="ORKESTRA_MODEL_URL"):
        model.LiveModel()
    with pytest.raises(RuntimeError, match="ORKESTRA_MODEL_KEY"):
        watcher.look("data:,", "fictional")
    assert claim_worker.decide({}, {}, None)["action"] == "send_back"


def test_unconfigured_app_keeps_queue_untouched(isolated, monkeypatch):
    from backend import server, teach, work
    monkeypatch.setattr(work, "PREVIEW", False)
    monkeypatch.setattr(work, "flow", {"confirmed": True, "answer": {}, "question": {}})
    monkeypatch.setattr(work, "board", {"running": False, "run": 5})
    monkeypatch.setattr(isolated, "desk", lambda *_: pytest.fail("unexpected desk request"))
    assert server.api_status()["model"] == "scripted"
    assert not teach.api_recording({"frames": ["data:image/jpeg;base64,AAAA"]})["ok"]
    assert not work.api_work_screen({"run": 5})["ok"]
    assert not work.api_work_pay({"run": 5, "claim": "sample"})["ok"]


def test_all_roles_share_explicit_connection(isolated, tmp_path, monkeypatch):
    key = secrets.token_urlsafe()
    (tmp_path / "keys.env").write_text(
        'ORKESTRA_MODEL_URL="https://models.invalid/v1/"\nORKESTRA_MODEL_KEY=' + key +
        "\nORKESTRA_MODEL_NAME=general\nORKESTRA_WATCHER_MODEL=vision\nORKESTRA_WORKER_MODEL=worker\n"
        "ORKESTRA_MODELS=first, second\n")
    assert isolated._key() == key
    requests = []

    def receive(req, timeout):
        assert req.full_url == "https://models.invalid/v1/chat/completions"
        assert req.get_header("Authorization") == "Bearer " + key
        assert "Authorization" not in req.headers
        assert key.encode() not in req.data
        requests.append(json.loads(req.data).get("model"))
        content = json.dumps({"steps": [], "action": "send_back", "outcome": "held"})
        return BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", receive)
    (tmp_path / "frame.jpg").write_bytes(b"fake")
    assert watcher.watch(str(tmp_path))["watched_by"] == "vision"
    assert watcher.look("data:,", "sample")["outcome"] == "held"
    claim_worker.decide({}, {}, isolated._key())
    model.Ensemble().ask("tester", "", {"seat": 3})
    model.LiveModel().ask("tester", "", {})
    assert requests == ["vision", "vision", "worker", "second", "general"]
    monkeypatch.setenv("ORKESTRA_MODEL_NAME", "")
    monkeypatch.setenv("ORKESTRA_MODELS", "")
    model.Ensemble().seat(4).ask("tester", "", {})
    assert requests[-1] is None
    monkeypatch.setenv("ORKESTRA_MODEL_URL", "")
    assert isolated._key() is None


def test_preview_ignores_provider_settings(isolated, monkeypatch):
    monkeypatch.setenv("ORKESTRA_MODEL_URL", "https://models.invalid/v1")
    monkeypatch.setenv("ORKESTRA_MODEL_KEY", secrets.token_urlsafe())
    monkeypatch.setattr(isolated, "PREVIEW", True)
    assert isolated._key() is None


def test_gemini_one_secret_for_text_and_vision(isolated, tmp_path, monkeypatch):
    from backend import server
    key = secrets.token_urlsafe()
    (tmp_path / "keys.env").write_text('GEMINI_API_KEY="' + key + '"\nORKESTRA_MODEL_NAME=\n')
    assert isolated._key() == key
    key = secrets.token_urlsafe()
    monkeypatch.setenv("GEMINI_API_KEY", key)
    assert isolated._key() == key
    assert server.api_status()["model"] == "live"
    assert key not in json.dumps(server.api_status())
    requests = []

    def reply(req, timeout):
        assert req.full_url == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
        assert req.get_header("Authorization") == "Bearer " + key
        assert "Authorization" not in req.headers and key.encode() not in req.data
        body = json.loads(req.data)
        assert body["model"] == "gemini-3.1-flash-lite"
        assert body["reasoning_effort"] == "minimal"
        requests.append(body["messages"][-1]["content"])
        content = json.dumps({"steps": ["Review"], "action": "pay", "outcome": "held"})
        return BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", reply)
    for i in range(14):
        (tmp_path / f"{i:02}.jpg").write_bytes(b"sample")
    assert watcher.watch(str(tmp_path), narration="Check approval")["steps"] == ["Review"]
    assert "Check approval" in requests[0][0]["text"]
    assert len(requests[0]) == 15
    assert all(image["image_url"]["url"].startswith("data:image/jpeg;base64,") for image in requests[0][1:])
    assert watcher.look("data:image/jpeg;base64,AAAA", "sample")["outcome"] == "held"
    agents = model.Ensemble()
    for seat in range(5):
        agents.ask("detective", "Check history", {"seat": seat})
    assert claim_worker.decide({}, {}, isolated._key())["action"] == "pay"
    assert len(requests) == 8
    monkeypatch.setattr(isolated, "PREVIEW", True)
    assert isolated._key() is None
    assert server.api_status()["model"] == "scripted"


def test_gemini_never_inherits_a_custom_endpoint(isolated, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", secrets.token_urlsafe())
    with pytest.raises(RuntimeError):
        model.LiveModel(base_url="https://other.invalid")
    monkeypatch.setenv("ORKESTRA_MODEL_URL", "https://other.invalid")
    assert isolated._key() is None
    monkeypatch.setenv("ORKESTRA_MODEL_KEY", secrets.token_urlsafe())
    with pytest.raises(RuntimeError):
        model.LiveModel()
    monkeypatch.delenv("ORKESTRA_MODEL_URL")
    assert isolated._key() is None
