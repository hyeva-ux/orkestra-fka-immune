"""Teach lifecycle checks. No providers, graph or payment server."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event

import pytest

# JPEG boundary markers around a stub payload. The Watcher is mocked.
FRAME = "data:image/jpeg;base64,/9hh/9k="
OTHER_FRAME = "data:image/jpeg;base64,/9hi/9k="


@pytest.fixture
def teach_api(monkeypatch, tmp_path):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    from backend import check, teach
    flow = dict(learned=None, confirmed=False, question=None, answer=None)
    board = dict(run=0, running=False, entries=[])
    for module in (teach, check):
        monkeypatch.setattr(module, "flow", flow)
        monkeypatch.setattr(module, "board", board)
    monkeypatch.setattr(teach, "_key", lambda: "test-only")
    monkeypatch.setattr(teach.tempfile, "tempdir", str(tmp_path))
    return teach


def fake_vision(monkeypatch, *replies):
    """Run the real Watcher prompt and JSON parsing without a model connection."""
    from orkestra import watcher
    requests = []
    outputs = iter(replies)

    class Vision:
        name = "offline vision"

        def complete(self, messages, **kwargs):
            requests.append(messages[0]["content"])
            result = next(outputs)
            if isinstance(result, Exception):
                raise result
            return {"choices": [{"message": {"content": json.dumps(result)}}]}

    monkeypatch.setattr(watcher, "LiveModel", lambda **kwargs: Vision())
    return requests


def test_distinct_recordings_keep_their_own_frames_steps_and_speech(teach_api, monkeypatch):
    sample = teach_api.api_saved_recording()["learned"]
    narration = "I open the ledger. I flag duplicate entries unless a supervisor cleared them."
    first = ["Open the ledger.", "Flag the duplicate."]
    second = ["Select the export menu.", "Choose CSV."]
    requests = fake_vision(monkeypatch,
        {"job": "Check a ledger", "steps": first, "rules_said": [
            "I flag duplicate entries", "I flag duplicate entries unless a supervisor cleared them.",
            "Send the claim back."]},
        {"job": "Export a report", "steps": second, "rules_said": ["Never pay a denied claim."],
         "narration": "Invented transcript", "heard": True})
    recording = teach_api.api_recording({"frames": [FRAME, OTHER_FRAME], "narration": narration})["learned"]
    upload = teach_api.api_recording({"frames": [OTHER_FRAME], "origin": "upload"})["learned"]
    assert (sample["origin"], recording["origin"], upload["origin"]) == ("sample", "recording", "upload")
    assert recording["steps"] == first and upload["steps"] == second
    assert recording["rules_said"] == ["I flag duplicate entries unless a supervisor cleared them."]
    assert recording["narration"] == narration and recording["heard"]
    assert upload["rules_said"] == [] and not upload["heard"] and upload["narration"] == ""
    assert upload["transcribed_by"] is None
    assert [part["image_url"]["url"] for part in requests[0][1:]] == [FRAME, OTHER_FRAME]
    assert [part["image_url"]["url"] for part in requests[1][1:]] == [OTHER_FRAME]
    assert narration in requests[0][0]["text"] and narration not in requests[1][0]["text"]
    assert all("claim" not in request[0]["text"].lower() for request in requests)
    assert teach_api.api_saved_recording()["learned"]["steps"] == sample["steps"]


def test_analysis_does_not_publish_placeholders_or_substitute_saved_steps(teach_api, monkeypatch):
    fake_vision(monkeypatch, {"steps": ["..."]}, {"steps": []}, RuntimeError("private details"))
    for _ in range(3):
        result = teach_api.api_recording({"frames": [FRAME]})
        assert not result["ok"] and "learned" not in result and "private details" not in result["error"]
        assert teach_api.flow["learned"] is None


def test_uploaded_audio_uses_only_rules_from_its_own_transcript(teach_api, monkeypatch):
    heard = "Always verify stock before dispatch."
    monkeypatch.setattr(teach_api, "transcribe", lambda _: (heard, "local Whisper"))
    requests = fake_vision(monkeypatch, {"steps": ["Open dispatch."],
                                        "rules_said": ["Always verify stock before dispatch", "Ship immediately."]})
    result = teach_api.api_recording({"frames": [OTHER_FRAME], "audio": "fixture"})["learned"]
    assert result["rules_said"] == [heard] and heard in requests[0][0]["text"]
    assert result["transcribed_by"] == "local Whisper"
    assert result["origin"] == "upload"


def test_only_saved_sample_endpoint_can_publish_sample_origin(teach_api, monkeypatch):
    fake_vision(monkeypatch, {"job": "Onboard a vendor", "steps": ["Verify supplier details."], "origin": "sample"})
    body = {"frames": [FRAME], "origin": "sample"}
    learned = teach_api.api_recording(body)["learned"]
    assert learned["origin"] == "recording"
    corrected = ["Check the registration number.", "Invite the vendor."]
    request = {"steps": corrected, "learned": dict(learned, origin="sample", rules_said=["Invented"])}
    assert teach_api.api_confirm_steps(request)["ok"]
    assert teach_api.flow["learned"]["origin"] == "recording"
    assert teach_api.flow["learned"]["steps"] == corrected
    assert teach_api.flow["learned"]["rules_said"] == []
    teach_api.flow.update(learned=None, confirmed=False)
    assert not teach_api.api_confirm_steps(request)["ok"]


def test_spend_approval_keeps_corrections_and_transcribed_rules_for_the_worker(teach_api, monkeypatch):
    from orkestra import claim_worker, model
    speech = "Escalate expenses over the team limit."
    fake_vision(monkeypatch, {"job": "Approve team spend", "steps": ["Approve the purchase."],
                              "rules_said": [speech], "decision_inputs": ["Budget balance"],
                              "visible_but_never_opened": ["Archived receipts"]})
    monkeypatch.setattr(teach_api, "transcribe", lambda _: (speech, "local Whisper"))
    recorded = teach_api.api_recording({"origin": "recording", "frames": [FRAME], "audio": "fixture"})["learned"]
    assert recorded["origin"] == "recording"
    steps = ["Check the budget balance.", "Ask the manager to approve the purchase."]
    assert teach_api.api_confirm_steps({"learned": recorded, "steps": steps})["steps"] == steps
    approved = teach_api.flow["learned"]
    assert approved["decision_inputs"] == ["Budget balance"]
    assert approved["visible_but_never_opened"] == ["Archived receipts"]
    # Inspect the fixed demo worker's input only. No queue or action is involved.
    sent = []

    class Worker:
        def ask(self, role, instructions, payload):
            sent.append(payload)
            return {}

    monkeypatch.setattr(model, "LiveModel", lambda **kwargs: Worker())
    claim_worker.decide({}, approved, "fixture")
    assert sent == [{"steps_the_expert_took": steps, "rules_the_expert_said": [speech], "this_case": {}}]


def test_audio_without_a_transcript_is_reported_as_screen_only(teach_api, monkeypatch):
    monkeypatch.setattr(teach_api, "transcribe", lambda _: ("", None))
    fake_vision(monkeypatch, {"steps": ["Review stock."], "rules_said": ["Always reorder."]})
    result = teach_api.api_recording({"origin": "upload", "frames": [FRAME], "audio": "fixture"})["learned"]
    assert "no transcript" in result["source"] and not result["rules_said"] and not result["heard"]


def test_long_recording_retains_the_final_frame_and_avoids_a_cut_off_rule(teach_api, monkeypatch):
    partial = "Approve the request"
    speech = "x" * (3000 - len(partial) - 2) + ". " + partial + " unless it exceeds the limit."
    requests = fake_vision(monkeypatch, {"steps": ["Review spend."], "rules_said": [partial]})
    result = teach_api.api_recording({"frames": [FRAME] * 15 + [OTHER_FRAME], "narration": speech})["learned"]
    assert requests[0][-1]["image_url"]["url"] == OTHER_FRAME
    assert result["frames"] == 14 and len(result["narration"]) == 3000
    assert "shortened" in result["source"] and result["rules_said"] == []


def test_upload_transcription_and_existing_narration(teach_api, monkeypatch, tmp_path):
    from orkestra import watcher
    monkeypatch.setattr(teach_api, "_fal", lambda audio: "Demo transcript")
    monkeypatch.setattr(watcher, "watch", lambda *a, **kw: {"steps": ["Open the claim"]})
    body = {"frames": [FRAME], "audio": "stub"}
    result = teach_api.api_recording(body)["learned"]
    assert result["transcribed_by"] == "fal" and result["narration"] == "Demo transcript"
    result = teach_api.api_recording(dict(body, narration="Already provided"))["learned"]
    assert result["transcribed_by"] == "supplied transcript"
    assert "fal" not in result["source"]
    assert not list(tmp_path.iterdir())


def test_unusable_upload_preserves_walkthrough_and_cleans_frames(teach_api, monkeypatch, tmp_path):
    from orkestra import watcher
    original = teach_api.api_saved_recording()["learned"]
    monkeypatch.setattr(watcher, "watch", lambda *a, **kw: pytest.fail("unexpected provider call"))
    for frames in (None, "bad", [FRAME, FRAME[:-2]], [FRAME, "data:image/jpeg;base64,AAAA"]):
        assert not teach_api.api_recording({"frames": frames})["ok"]
    for steps in (None, [" "], [None], "bad"):
        monkeypatch.setattr(watcher, "watch", lambda *a, **kw: {"steps": steps})
        assert not teach_api.api_recording({"frames": [FRAME]})["ok"]
        assert not teach_api.api_confirm_steps({"steps": steps})["ok"]

    def failed_watch(*args, **kwargs):
        raise RuntimeError("provider details")

    monkeypatch.setattr(watcher, "watch", failed_watch)
    response = teach_api.api_recording({"frames": [FRAME]})
    assert not response["ok"] and "provider details" not in response["error"]
    assert not list(tmp_path.iterdir())
    assert teach_api.flow["learned"] == original and not teach_api.flow["confirmed"]


def test_old_upload_and_old_confirmation_cannot_replace_newer_sample(teach_api, monkeypatch):
    from orkestra import watcher
    first = teach_api.api_saved_recording()["learned"]
    entered, release = Event(), Event()

    def watch(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return {"steps": ["Slow result"]}

    monkeypatch.setattr(watcher, "watch", watch)
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(teach_api.api_recording, {"frames": [FRAME]})
        assert entered.wait(3)
        try:
            latest = teach_api.api_saved_recording()["learned"]
        finally:
            release.set()
        assert not pending.result()["ok"]
    assert not teach_api.api_confirm_steps({"learned": first, "steps": ["Stale"]})["ok"]
    assert teach_api.flow["learned"] == latest and not teach_api.flow["confirmed"]


def test_check_freezes_approved_steps_and_reteach_clears_decision(teach_api, monkeypatch):
    from backend import check, preview, runtime
    learned = teach_api.api_saved_recording()["learned"]
    steps = ["Check approval", "Return unapproved claims"]
    assert teach_api.api_confirm_steps({"learned": learned, "steps": steps})["ok"]
    monkeypatch.setattr(runtime, "desk", lambda *a: {"ok": True})
    entered, release = Event(), Event()
    simulate = preview.simulate

    def paused(procedure, board):
        entered.set()
        assert release.wait(3)
        return simulate(procedure, board)

    monkeypatch.setattr(preview, "simulate", paused)
    assert check.api_run()["ok"]
    assert entered.wait(3)
    try:
        assert not teach_api.api_saved_recording()["ok"]
        assert not teach_api.api_recording({"frames": [FRAME]})["ok"]
        assert not teach_api.api_confirm_steps({"steps": ["Changed"]})["ok"]
    finally:
        release.set()
    for _ in range(300):
        if not check.board["running"]:
            break
        Event().wait(0.01)
    assert not check.board["running"]
    assert check.flow["question"]["job"] == learned["job"].capitalize()
    assert check.board["entries"][0]["steps"] == check.flow["learned"]["steps"] == steps
    check.flow["answer"] = {"decision": "yes"}
    assert teach_api.api_saved_recording()["ok"]
    assert check.flow["answer"] is check.flow["question"] is None
    assert not check.api_run()["ok"]


def test_live_recording_sound_goes_to_fal_and_the_browser_text_is_only_the_spare(teach_api, monkeypatch):
    from orkestra import watcher
    monkeypatch.setattr(watcher, "watch", lambda *a, **kw: {"steps": ["Open the claim"]})
    live = {"frames": [FRAME], "narration": "", "audio": "stub", "heard": "what the browser heard"}
    monkeypatch.setattr(teach_api, "_fal", lambda audio: "What fal heard")
    result = teach_api.api_recording(dict(live))["learned"]
    assert result["origin"] == "recording"
    assert result["transcribed_by"] == "fal" and result["narration"] == "What fal heard"
    monkeypatch.setattr(teach_api, "transcribe", lambda audio: ("", None))
    result = teach_api.api_recording(dict(live))["learned"]
    assert result["transcribed_by"] == "the browser" and result["narration"] == "what the browser heard"
    result = teach_api.api_recording({"frames": [FRAME], "audio": "stub"})["learned"]
    assert result["origin"] == "upload"
    assert result["transcribed_by"] is None and result["narration"] == ""


def test_recorded_step_times_use_only_aligned_observed_frames(teach_api, monkeypatch):
    requests = fake_vision(monkeypatch, {
        "steps": ["Open stock", "...", "Scan box", "Finish", "Unknown", "Type", "Close"],
        "step_frame_indices": [0, 1, 7, 13, None, True, 14],
        "step_details": [{"text": "Invented", "timestamp_ms": 99}],
    })
    times = [i * i * 10 for i in range(16)]
    learned = teach_api.api_recording({"frames": [FRAME] * 15 + [OTHER_FRAME],
                                       "frame_timestamps_ms": times})["learned"]
    assert "step_frame_indices" in requests[0][0]["text"]
    assert requests[0][-1]["image_url"]["url"] == OTHER_FRAME
    assert learned["step_details"] == [
        {"text": "Open stock", "timestamp_ms": 0}, {"text": "Scan box", "timestamp_ms": times[8]},
        {"text": "Finish", "timestamp_ms": times[-1]}, {"text": "Unknown"},
        {"text": "Type"}, {"text": "Close"}]
    assert learned["steps"] == [row["text"] for row in learned["step_details"]]


@pytest.mark.parametrize("times,indices", [
    (None, [0]), ([], [0]), ([1, 2], [0]), ([True], [0]), ([-1], [0]), ([float("inf")], [0]),
    (["5"], [0]), ([5], []), ([5], [-1]), ([5], [0.0]), ([5], ["0"]), ([5], None),
])
def test_uncertain_timing_never_invents_a_position(teach_api, monkeypatch, times, indices):
    fake_vision(monkeypatch, {"steps": ["Scan parcel"], "step_frame_indices": indices, "timestamp_ms": 5})
    result = teach_api.api_recording({"frames": [FRAME], "frame_timestamps_ms": times})
    assert result["learned"]["step_details"] == [{"text": "Scan parcel"}]


def test_confirm_only_selected_edits_preserves_source_without_mutation(teach_api, monkeypatch):
    from backend import check
    from copy import deepcopy

    fake_vision(monkeypatch, {"job": "Audit items", "steps": ["Open", "Discard me", "Count"],
                              "step_frame_indices": [0, 1, 2]})
    learned = teach_api.api_recording({"frames": [FRAME, FRAME, OTHER_FRAME], "origin": "upload",
                                       "frame_timestamps_ms": [0, 200.5, 987.5]})["learned"]
    original = deepcopy(learned)
    selected = ["Recount stock", "Add note", "Reopen", "Sign off"]
    request = {"learned": learned, "steps": selected, "step_indices": [2, None, 0, None],
               "step_details": [{"text": "Discard me", "timestamp_ms": 666}]}
    learned["step_details"][0]["timestamp_ms"] = 999
    response = teach_api.api_confirm_steps(request)
    assert response["steps"] == selected
    assert response["step_details"] == [
        {"text": "Recount stock", "timestamp_ms": 987.5}, {"text": "Add note"},
        {"text": "Reopen", "timestamp_ms": 0}, {"text": "Sign off"}]
    assert learned["steps"] == original["steps"]
    assert teach_api.api_confirm_steps(request) == response
    approved = deepcopy(teach_api.flow["learned"])
    assert approved["step_details"] == response["step_details"]
    assert approved["steps"] == selected and "Discard me" not in repr(approved)
    assert approved["origin"] == "upload"
    response["steps"].append("Extra")
    response["step_details"][0]["text"] = "Changed"
    assert teach_api.flow["learned"] == approved
    assert not teach_api.api_confirm_steps({"steps": ["First", "Duplicate"], "step_indices": [0, 0]})["ok"]
    for invalid in ([1], [False], [-1], [8], ["2"], [], [0, 2], None):
        assert not teach_api.api_confirm_steps({"steps": ["Restore"], "step_indices": invalid})["ok"]
        assert teach_api.flow["learned"] == approved
    assert not check.api_run()["ok"]

    assert not response["execution"]["supported"]
    assert check.board["entries"] == []


def test_legacy_confirmation_drops_unmapped_timing_and_sample_has_none(teach_api, monkeypatch):
    fake_vision(monkeypatch, {"steps": ["Unselected", "Pick"], "step_frame_indices": [0, 1]})
    learned = teach_api.api_recording({"frames": [FRAME, OTHER_FRAME], "frame_timestamps_ms": [10, 50]})["learned"]
    assert teach_api.api_confirm_steps({"steps": ["Edited"], "learned": learned})["ok"]
    assert teach_api.flow["learned"]["step_details"] == [{"text": "Edited"}]
    sample = teach_api.api_saved_recording()["learned"]
    assert sample["step_details"] == [{"text": step} for step in sample["steps"]]


@pytest.mark.parametrize("origin", ["recording", "upload"])
def test_desk_approval_tracks_exact_selection_and_retries_without_reset(teach_api, monkeypatch, origin):
    from unittest.mock import Mock
    from backend import runtime

    desk = Mock(side_effect=AssertionError("Teach must never change the payment desk"))
    monkeypatch.setattr(runtime, "desk", desk)
    planner = Mock()
    planner.harbourline_target.return_value = True
    planner.harbourline_action.side_effect = ["open_claim", None, "decision"]
    planner.harbourline_plan.return_value = {"eligible": False, "actions": [], "reason": "First open a claim."}
    monkeypatch.setattr(teach_api, "planner", planner)
    fake_vision(monkeypatch, {"system": "Harbourline Mutual", "decision_inputs": ["Bank account"],
                              "steps": ["Open claim", "Skip me", "Check decision"],
                              "step_frame_indices": [0, 1, 2]})
    published = teach_api.api_recording({"frames": [FRAME] * 3, "origin": origin,
                                         "frame_timestamps_ms": [0, 340, 660]})
    learned = published["learned"]
    assert published["target"] == learned["target"] == "harbourline_claims"
    token = learned["walkthrough_id"]
    payload = {"learned": {"walkthrough_id": token, "system": "Forged"}, "steps": ["Review details"], "step_indices": [2],
               "approval_id": "forged", "execution": {"supported": True}}
    assert not teach_api.api_confirm_steps({"steps": ["Wrong review"]})["ok"]
    mismatch = teach_api.api_confirm_steps(payload)
    assert mismatch["ok"] and mismatch["walkthrough_id"] == token
    assert mismatch["execution"] == {"supported": False, "adapter": None, "reason": "First open a claim."}
    assert mismatch == teach_api.api_confirm_steps(payload)
    assert teach_api.flow["execution_approval_id"] is None
    assert "Skip me" not in repr(teach_api.flow)

    # The editor can re-select an omitted action and keep its original recording time.
    planner.harbourline_plan.return_value = {"eligible": True, "actions": [{"index": 0, "action": "open_claim"},
                                                                         {"index": 1, "action": "review"}],
                                            "reason": ""}
    payload.update(steps=["Open claim", "Review details"], step_indices=[0, 2])
    with ThreadPoolExecutor(max_workers=4) as pool:
        replies = list(pool.map(teach_api.api_confirm_steps, [payload] * 8))
    result = replies[0]
    assert all(reply == result for reply in replies)
    assert result["approval_id"] == teach_api.flow["approval_id"]
    assert result["approval_id"] == teach_api.flow["execution_approval_id"]
    assert result["approval_id"] not in ("forged", mismatch["approval_id"], None)
    assert result["execution"] == {"supported": True, "adapter": "harbourline_claims", "reason": ""}
    assert result["step_details"] == [{"text": "Open claim", "timestamp_ms": 0},
                                      {"text": "Review details", "timestamp_ms": 660}]
    assert planner.harbourline_plan.call_args.args[0] == teach_api.flow["learned"]
    assert teach_api.flow["learned"]["steps"] == payload["steps"]
    assert teach_api.flow["learned"]["system"] == "Harbourline Mutual"
    assert teach_api.flow["learned"]["walkthrough_id"] == result["walkthrough_id"] == token
    assert teach_api.flow["review_frames"] is None
    teach_api.board["running"] = True
    assert teach_api.api_confirm_steps(payload) == result
    teach_api.board["running"] = False
    teach_api.board.update(approval_id=result["approval_id"], reset_error="Reset uncertain")
    assert not teach_api.api_confirm_steps(dict(payload, steps=["Changed", "Review details"]))["ok"]
    assert teach_api.flow["approval_id"] == result["approval_id"]
    teach_api.board.pop("approval_id")
    teach_api.flow.update(question={"spoken": "Hold?"}, answer={"decision": "no"})
    assert teach_api.api_confirm_steps(payload) == result
    assert not teach_api.api_confirm_steps(dict(payload, steps=["Changed", "Review details"]))["ok"]
    assert teach_api.flow["question"] == {"spoken": "Hold?"}
    assert teach_api.flow["answer"] == {"decision": "no"}
    sample = teach_api.api_saved_recording()["learned"]
    assert "target" not in sample and teach_api.flow["approval_id"] is None
    assert teach_api.flow["execution_approval_id"] is None
    assert not teach_api.api_confirm_steps(payload)["ok"]
    assert "execution" not in teach_api.api_confirm_steps({"steps": sample["steps"]})
    planner.harbourline_target.assert_called_once()
    desk.assert_not_called()


def test_editor_cannot_turn_unknown_target_into_a_desk_or_overtake_new_upload(teach_api, monkeypatch):
    from unittest.mock import Mock

    planner = Mock()
    planner.harbourline_target.return_value = False
    monkeypatch.setattr(teach_api, "planner", planner)
    fake_vision(monkeypatch, {"system": "Warehouse", "steps": ["Open stock"], "target": "harbourline_claims"})
    learned = teach_api.api_recording({"frames": [FRAME], "target": "harbourline_claims"})["learned"]
    assert learned["target"] is None
    request = {"learned": dict(learned, system="Harbourline Payments", target="harbourline_claims"),
               "steps": ["Open Harbourline Payments"], "step_indices": [0]}
    pending = teach_api._begin_walkthrough()
    try:
        assert not teach_api.api_confirm_steps(request)["ok"]
        assert teach_api.flow["pending_walkthrough"] == pending.walkthrough_id
    finally:
        teach_api._finish_walkthrough(pending.walkthrough_id)
    result = teach_api.api_confirm_steps(request)
    assert result["ok"] and not result["execution"]["supported"]
    assert result["execution"]["adapter"] is None and result["execution"]["reason"]
    assert teach_api.flow["learned"]["system"] == "Warehouse"
    planner.harbourline_plan.assert_not_called()


def _claim_steps(claim):
    return [f"Open claim {claim}", "Check decision", "Check bank account",
            "Enter the claim number as the payment reference", "Tick the confirmation checkbox", "Issue payment"]


@pytest.mark.parametrize("keep", [0, 6])
def test_confirmation_rejects_spliced_claims_but_allows_whole_claim_deletion(teach_api, monkeypatch, keep):
    pytest.importorskip("orkestra.planner")
    steps = _claim_steps("CM000869") + _claim_steps("CM008679")
    fake_vision(monkeypatch, {"system": "Harbourline Mutual", "steps": steps})
    learned = teach_api.api_recording({"frames": [FRAME], "origin": "upload"})["learned"]
    assert learned["target"] == "harbourline_claims"

    def confirm(indices):
        return teach_api.api_confirm_steps({"learned": {"walkthrough_id": learned["walkthrough_id"]},
                                           "steps": [steps[i] for i in indices], "step_indices": indices})

    # These six actions look identical to a complete claim, except for their original indices.
    mixed = confirm([0, 1, 8, 9, 10, 11])
    assert mixed["ok"] and not mixed["execution"]["supported"]
    assert "Step 3" in mixed["execution"]["reason"]
    assert not teach_api.flow["confirmed"] and teach_api.flow["execution_approval_id"] is None
    whole = confirm(list(range(keep, keep + 6)))
    assert whole["execution"]["supported"] and whole["steps"] == steps[keep:keep + 6]
    assert teach_api.flow["execution_approval_id"] == whole["approval_id"] != mixed["approval_id"]
    invalid = confirm([keep, keep + 1])
    assert not invalid["execution"]["supported"] and teach_api.flow["execution_approval_id"] is None


def test_company_name_and_manual_steps_cannot_authorise_a_leave_recording(teach_api, monkeypatch):
    pytest.importorskip("orkestra.planner")
    fake_vision(monkeypatch, {"system": "Harbourline Mutual", "job": "approve leave requests",
                              "steps": ["Open leave requests", "Approve leave"],
                              "decision_inputs": [], "visible_but_never_opened": []})
    learned = teach_api.api_recording({"frames": [FRAME]})["learned"]
    assert learned["target"] is None
    steps = ["Open the payment queue", *_claim_steps("CM000869")]
    result = teach_api.api_confirm_steps({"learned": dict(learned, target="harbourline_claims"),
                                          "steps": steps, "step_indices": [None] * len(steps)})
    assert not result["execution"]["supported"] and teach_api.flow["execution_approval_id"] is None
    assert teach_api.flow["learned"]["target"] is None


@pytest.mark.parametrize("origin", ["recording", "upload"])
def test_demo_match_is_frozen_from_watcher_and_cannot_approve_replay(teach_api, monkeypatch, origin):
    from unittest.mock import Mock
    from backend import runtime

    desk = Mock(side_effect=AssertionError("Publishing a clip must not touch the desk"))
    monkeypatch.setattr(runtime, "desk", desk)
    pages = ["Payments and returns", "Special investigations"]
    match = Mock(return_value=True)
    monkeypatch.setattr(teach_api.planner, "harbourline_demo_target", match, raising=False)
    fake_vision(monkeypatch, {"system": "Claims payments", "steps": ["Inspect payment for CM000869."],
                              "visible_but_never_opened": pages, "decision_inputs": ["Bank account"]})
    result = teach_api.api_recording({"origin": origin, "frames": [FRAME] * 12})
    learned = result["learned"]
    assert result["ok"] and learned["origin"] == origin and learned["frames"] == 12
    assert learned["demo_target"] == "harbourline_claims" and learned["target"] is result["target"] is None
    assert match.call_args.args[0]["visible_but_never_opened"] == pages
    assert match.call_args.args[0]["decision_inputs"] == ["Bank account"]
    assert not teach_api.flow["confirmed"] and teach_api.flow["approval_id"] is None
    assert not teach_api.flow["claim_groups"]

    learned.update(demo_target=None, target="harbourline_claims", visible_but_never_opened=[])
    request = {"learned": learned, "steps": _claim_steps("CM000869"), "step_indices": [None] * 6}
    approved = teach_api.api_confirm_steps(request)
    assert approved["ok"] and not approved["execution"]["supported"]
    assert teach_api.api_confirm_steps(request) == approved
    assert teach_api.flow["learned"]["demo_target"] == "harbourline_claims"
    assert teach_api.flow["learned"]["target"] is teach_api.flow["execution_approval_id"] is None
    assert "demo_target" not in teach_api.api_saved_recording()["learned"]
    match.assert_called_once()
    desk.assert_not_called()


def test_demo_target_ignores_client_and_model_flags_and_survives_reference_edits(teach_api, monkeypatch):
    forged = {"target": "harbourline_claims", "demo_target": "harbourline_claims"}
    fake_vision(monkeypatch, {"system": "Harbourline Mutual Claims payments", "steps": ["Inspect case"]},
                {"system": "Warehouse", "steps": ["Count stock"], **forged})
    first = teach_api.api_recording({"frames": [FRAME]})["learned"]
    assert first["target"] == first["demo_target"] == "harbourline_claims"
    latest = teach_api.api_recording({"frames": [FRAME], **forged})["learned"]
    assert latest["target"] is latest["demo_target"] is None
    request = {"learned": dict(latest, **forged), "steps": _claim_steps("CM000869"), **forged}
    assert teach_api.api_confirm_steps(request)["ok"]
    assert teach_api.flow["learned"]["demo_target"] is teach_api.flow["execution_approval_id"] is None
