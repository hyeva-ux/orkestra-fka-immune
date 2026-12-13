"""Offline checks at the activity boundary. Never send call contents to the ledger."""
import base64
import io
import json
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from orkestra import activity, claim_worker, model, watcher


@pytest.fixture
def events(monkeypatch):
    scope = activity.Feed()
    monkeypatch.setattr(model, "settings", lambda: {})
    monkeypatch.setattr(model, "connection", lambda *args: (model.GEMINI_URL, "fixture"))
    monkeypatch.setattr(model.time, "sleep", lambda seconds: None)
    with activity.bind(scope):
        yield scope


def rows(scope):
    return [[entry[key] for key in ("agent", "action", "provider", "attempt", "fallback", "status")]
            for entry in scope.rows]


def replies(monkeypatch, *results):
    results = iter(results)

    def complete(self, *args, **kwargs):
        result = next(results)
        if isinstance(result, Exception):
            raise result
        content = result if isinstance(result, str) else json.dumps(result)
        return {"choices": [{"message": {"content": content}}]}

    monkeypatch.setattr(model.LiveModel, "complete", complete)


@pytest.mark.parametrize("role", ["detective", "attacker", "fixer", "conductor", "questioner", "reader", "browser"])
def test_model_tracks_each_attempt_once_even_behind_ensemble(events, monkeypatch, role):
    replies(monkeypatch, "invalid", {"ok": True})
    assert model.Ensemble().ask(role, "private", {"seat": 0}) == {"ok": True}
    role = f"{role} 1" if role in ("detective", "attacker") else role
    assert rows(events) == [[role, "model", "Gemini", 1, False, "failed"],
                            [role, "model", "Gemini", 2, False, "succeeded"]]


def test_script_and_custom_labels_never_echo_inputs(events, monkeypatch):
    replies(monkeypatch, {"ok": True})
    client = model.LiveModel(model="private")
    client.base_url = "private"
    client.ask("private", "private", {})
    model.ScriptedModel().ask("questioner", "", {"draft": "private"})
    assert rows(events) == [["other", "model", "Custom", 1, False, "succeeded"],
                            ["questioner", "model", "Scripted", 1, True, "fallback"]]


def test_worker_failure_and_ambiguous_reply_both_require_review(events, monkeypatch):
    replies(monkeypatch, TimeoutError("private"), ValueError("private"), {}, {"action": "send_back"})
    assert claim_worker.decide({}, {}, None)["action"] == "send_back"
    for _ in range(3):
        result = claim_worker.decide({}, {}, "fixture")
        assert result["action"] == "send_back"
        assert "private" not in result["reason"]
    assert rows(events) == [
        ["worker", "model", "Local", 1, False, "skipped"],
        ["worker", "model", "Gemini", 1, False, "failed"],
        ["worker", "model", "Gemini", 2, False, "failed"],
        ["worker", "review", "Local", 1, True, "fallback"],
        ["worker", "model", "Gemini", 1, False, "succeeded"],
        ["worker", "review", "Local", 1, True, "fallback"],
        ["worker", "model", "Gemini", 1, False, "succeeded"],
    ]


def test_late_thread_and_retry_stay_on_original_run(events, monkeypatch):
    replies(monkeypatch, TimeoutError(), {})
    client = model.Ensemble()
    other = activity.Feed()
    monkeypatch.setattr(activity, "_check", other)
    with ThreadPoolExecutor(1) as pool:
        pool.submit(client.ask, "attacker", "", {"seat": 4}).result()
    assert not other.rows
    assert rows(events) == [["attacker 5", "model", "Gemini", 1, False, "failed"],
                            ["attacker 5", "model", "Gemini", 2, False, "succeeded"]]


def test_late_worker_fallback_stays_with_its_model_request(events, monkeypatch):
    newer = activity.Feed()
    monkeypatch.setattr(activity, "_check", events)

    def delayed(*args, **kwargs):
        monkeypatch.setattr(activity, "_check", newer)
        raise TimeoutError

    monkeypatch.setattr(model.LiveModel, "complete", delayed)
    with activity.bind(None):
        assert claim_worker.decide({}, {}, "fixture")["action"] == "send_back"
    assert not newer.rows
    assert [e["status"] for e in events.rows] == ["failed", "failed", "fallback"]


def test_vision_counts_only_direct_calls_and_marks_unusable_results(events, monkeypatch, tmp_path):
    replies(monkeypatch, {"steps": ["private"]}, {"steps": ["..."]}, TimeoutError("private"),
            {"outcome": "sent_back"}, {"outcome": "unknown"}, "invalid")
    with pytest.raises(FileNotFoundError):
        watcher.watch(tmp_path)
    (tmp_path / "frame.jpg").write_bytes(b"private")
    watcher.watch(tmp_path, narration="private")
    watcher.watch(tmp_path)
    with pytest.raises(TimeoutError):
        watcher.watch(tmp_path)
    assert watcher.look("private", "private")["outcome"] == "sent back"
    watcher.look("private", "private")
    with pytest.raises(ValueError):
        watcher.look("private", "private")
    assert rows(events) == [[role, "vision", "Gemini", 1, False, status]
                            for role in ("watcher", "reviewer")
                            for status in ("succeeded", "failed", "failed")]
    assert "private" not in str(events.rows)


@pytest.mark.parametrize("fal,local,expected", [
    ("speech", None, [("fal", False, "succeeded")]),
    ("", "speech", [("fal", False, "failed"), ("Whisper", True, "fallback")]),
    (TimeoutError(), "", [("fal", False, "failed"), ("Whisper", True, "failed")]),
    (None, TimeoutError(), [("fal", False, "skipped"), ("Whisper", True, "failed")]),
])
def test_transcription_records_real_fallback_chain(events, monkeypatch, fal, local, expected):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    from backend import teach
    from orkestra import reader

    def offline(*args, **kwargs):
        assert fal is not None
        if isinstance(fal, Exception):
            raise fal
        return io.BytesIO(json.dumps({"text": fal}).encode())

    def local_transcribe(*args, **kwargs):
        if isinstance(local, Exception):
            raise local
        return [SimpleNamespace(text=local)], None

    monkeypatch.setattr(reader, "secret", lambda name: "fixture" if fal is not None else None)
    monkeypatch.setattr(teach.urllib.request, "urlopen", offline)
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=None))
    monkeypatch.setattr(teach, "_ear", SimpleNamespace(transcribe=local_transcribe))
    audio = io.BytesIO()
    with wave.open(audio, "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", ""))
        output.writeframes(bytes(160))
    text, _ = teach.transcribe(base64.b64encode(audio.getvalue()).decode())
    assert bool(text) == (expected[-1][-1] != "failed")
    assert rows(events) == [["transcriber", "transcribe", source, 1, fallback, status]
                            for source, fallback, status in expected]


def test_browser_backup_and_supplied_text_do_not_invent_transcription_calls(events, monkeypatch):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    from backend import teach

    monkeypatch.setattr(teach, "_key", lambda: "fixture")
    monkeypatch.setattr(teach, "flow", {})
    monkeypatch.setattr(teach, "board", {"running": False})
    monkeypatch.setattr(activity, "_teach", activity.Feed())
    monkeypatch.setattr(activity, "_check", activity.Feed())
    monkeypatch.setattr(activity, "_pending", None)
    replies(monkeypatch, {"steps": ["private"]}, {"steps": ["private"]})
    body = {"frames": ["data:image/jpeg;base64,/9j/2Q=="], "heard": "private"}
    assert teach.api_recording(body)["ok"]
    assert rows(activity.walkthrough()) == [
        ["transcriber", "transcribe", "Browser", 1, True, "fallback"],
        ["watcher", "vision", "Gemini", 1, False, "succeeded"],
    ]
    assert teach.api_recording(dict(body, narration="private"))["ok"]
    assert rows(activity.walkthrough()) == [["watcher", "vision", "Gemini", 1, False, "succeeded"]]
