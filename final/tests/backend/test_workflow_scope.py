"""Run boundary for confirmed workflows. No graph, providers or payment server."""
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event
from unittest.mock import Mock

import pytest


@pytest.fixture
def review(monkeypatch):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    from backend import check, runtime, teach, work

    learned = {"job": "Count stock", "walkthrough_id": "inventory", "steps": ["Open stock list"]}
    flow = dict(learned=learned, confirmed=False, question=None, answer=None)
    board = dict(run=7, running=False, entries=[{"text": "Previous run"}])
    for module in (check, teach, work):
        monkeypatch.setattr(module, "flow", flow)
        monkeypatch.setattr(module, "board", board)
    monkeypatch.setattr(runtime, "desk", Mock(return_value={"ok": True}))
    monkeypatch.setattr(check, "_key", Mock(return_value=None))
    return check, teach, work


@pytest.mark.parametrize("origin", ["recording", "upload", "unknown", None])
def test_confirmation_alone_never_starts_claims_work(review, origin):
    check, teach, work = review
    learned = teach.flow["learned"]
    if origin:
        learned["origin"] = origin
    steps = ["Open warehouse stock list", "Recount low stock"]
    assert teach.api_confirm_steps({"steps": steps, "learned": learned})["steps"] == steps
    before = deepcopy((check.board, check.flow))
    for body in (None, {}, {"origin": "sample", "scripted": True}, {"adapter": "inventory"},
                 {"adapter": True}, {"adapter": None}, {"adapter": ["harbourline_claims"]}):
        result = check.api_run(body)
        assert not result["ok"] and "Harbourline" in result["error"]
    assert not check.api_run({"adapter": "harbourline_claims", "walkthrough_id": "old"})["ok"]
    assert not work.api_answer({"run": 7, "decision": "yes"})["ok"]
    for action in (work.api_work_pay, work.api_work_screen, work.api_work_held):
        assert not action({"run": 7})["ok"]
    assert (check.board, check.flow) == before
    check._key.assert_not_called()
    check.runtime.desk.assert_not_called()


@pytest.fixture
def approval(review, monkeypatch):
    check, _, _ = review
    steps = ["Open the next claim.", "Check Decision.", "Send back to claims team."]
    check.flow.update(confirmed=True, approval_id="current", execution_approval_id="current")
    check.flow["learned"].update(origin="recording", job="Check a claim",
                                 system="Harbourline Mutual", target="harbourline_claims", steps=steps)
    actions = [{"index": i, "action": a} for i, a in enumerate(("open_claim", "decision", "send_back"))]
    planner = Mock(return_value={"eligible": True, "actions": actions, "reason": ""})
    monkeypatch.setitem(sys.modules, "orkestra.planner", Mock(harbourline_plan=planner, harbourline_constraints=lambda _: {}))
    monkeypatch.setattr(check, "PREVIEW", False)
    check._key.return_value = "fixture"
    monkeypatch.setattr(check, "threading", Mock())
    return {"adapter": "harbourline_claims", "walkthrough_id": "inventory",
            "approval_id": "current", "approved_steps": steps.copy()}, planner


@pytest.mark.parametrize("origin", ["recording", "upload"])
def test_approval_starts_only_one_live_investigation(review, approval, origin, monkeypatch):
    check, _, work = review
    request, planner = approval
    check.flow["learned"]["origin"] = origin
    investigation = Mock()
    monkeypatch.setattr(check, "_run_orchestra", investigation)
    result = check.api_run(request)
    assert result == {"ok": True, "run": 8, "model": "live"}
    assert check.api_run(request) == result
    check.threading.Thread.assert_called_once()
    check.threading.Thread.call_args.kwargs["target"]()
    assert investigation.call_args.args[0]["steps"] == request["approved_steps"]
    assert investigation.call_args.args[1] is True
    planner.assert_called_once_with(check.flow["learned"])
    assert check.board["batches"] == [[dict(row, expected={}) for row in planner.return_value["actions"]]]
    assert not work.can_work({"run": 8})
    check.board["running"] = False
    check.flow.update(question={}, answer={"decision": "yes"})
    before = deepcopy((check.board, check.flow))
    assert check.api_run(request) == result
    assert (check.board, check.flow) == before
    assert not work.api_work_pay({"run": 8, "claim": "CM000869"})["ok"]
    check.runtime.desk.assert_called_once_with("/api/reset", {})


def test_only_matching_live_approval_can_reset(review, approval, monkeypatch):
    check, _, _ = review
    request, planner = approval
    before = deepcopy((check.board, check.flow))
    for field in request:
        assert not check.api_run({k: v for k, v in request.items() if k != field})["ok"]
        assert not check.api_run({**request, field: "stale"})["ok"]
    assert not check.api_run(dict(request, approved_steps=request["approved_steps"][::-1]))["ok"]
    planner.assert_not_called()
    assert not check.api_run(dict(request, scripted=True))["ok"]
    check._key.return_value = None
    assert not check.api_run(request)["ok"]
    check._key.return_value = "fixture"
    monkeypatch.setattr(check, "PREVIEW", True)
    assert not check.api_run(request)["ok"]
    monkeypatch.setattr(check, "PREVIEW", False)
    planner.return_value = {"eligible": False, "actions": [], "reason": "Unsupported step"}
    assert check.api_run(request) == {"ok": False, "error": "Unsupported step"}
    assert (check.board, check.flow) == before
    check.runtime.desk.assert_not_called()


@pytest.mark.parametrize("token", [None, "previous"])
def test_edited_plan_cannot_override_rejected_source_boundaries(review, approval, token):
    check, _, _ = review
    request, planner = approval
    check.flow["execution_approval_id"] = token
    before = deepcopy((check.board, check.flow))
    assert not check.api_run(dict(request, execution_approval_id="current"))["ok"]
    assert (check.board, check.flow) == before
    check.runtime.desk.assert_not_called()
    planner.assert_not_called()


def test_uncertain_reset_does_not_repeat_or_start_agents(review, approval):
    check, _, _ = review
    request, _ = approval
    started, release = Event(), Event()

    def delayed_reset(*args):
        started.set()
        assert release.wait(3)
        raise TimeoutError

    check.runtime.desk.side_effect = delayed_reset
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(check.api_run, request)
        assert started.wait(3)
        try:
            duplicate = check.api_run(request)
            assert not duplicate["ok"] and duplicate["pending"] and "model" not in duplicate
        finally:
            release.set()
        first = future.result()
    assert not first["ok"] and first == check.api_run(request)
    check.runtime.desk.assert_called_once_with("/api/reset", {})
    check.threading.Thread.assert_not_called()


def test_sample_does_not_override_an_invalid_selection(review):
    check, teach, _ = review
    teach.flow["learned"]["origin"] = "sample"
    assert teach.api_confirm_steps({"steps": ["Review the reference"]})["ok"]
    for adapter in ("inventory", None, ""):
        assert not check.api_run({"adapter": adapter})["ok"]
    check.runtime.desk.assert_not_called()


@pytest.mark.parametrize("origin,choice", [("upload", "yes"), ("recording", "no")])
def test_recognised_analysis_uses_saved_steps_once_without_approval(review, monkeypatch, origin, choice):
    check, teach, work = review
    monkeypatch.setattr(check, "PREVIEW", False)
    monkeypatch.setattr(check, "threading", Mock())
    monkeypatch.setattr(check, "_run_orchestra", Mock())
    check.flow["learned"].update(origin=origin, target="harbourline_claims", steps=["An ambiguous action"])
    request = {"walkthrough_id": "inventory", "saved_sample": True}
    result = check.api_run(request)
    sample = result["sample"]
    assert sample["origin"] == "sample" and sample["steps"] == check.runtime.saved_walkthrough()["steps"]
    assert not check.flow["confirmed"] and not check.board["approval_id"]
    assert not teach.api_confirm_steps({"steps": ["A late edit"]})["ok"]
    check.threading.Thread.assert_called_once()
    check.threading.Thread.call_args.kwargs["target"]()
    assert check._run_orchestra.call_args.args[0]["steps"] == sample["steps"]
    assert result["model"] == "scripted" and check.api_run(request) == result
    assert not work.can_work({"run": 8})
    check.board["running"] = False
    check.flow["question"] = {"job": "Claims", "spoken": "Hold?", "if_yes": "Hold"}
    assert work.api_question(Mock())["waiting"]
    assert not work.can_work({"run": 8})
    check.runtime.desk.assert_called_once_with("/api/reset", {})
    check.runtime.desk.return_value = {"gate": choice == "yes"}
    assert work.api_answer({"run": 8, "decision": choice})["ok"]
    assert check.api_run(request) == result and work.can_work({"run": 8})
    assert check.runtime.desk.call_count == 2
    check.runtime.desk.assert_called_with("/api/gate", {"on": choice == "yes"})


def test_saved_start_rejects_stale_unmatched_pending_and_replayed_resets(review, monkeypatch):
    check, _, _ = review
    monkeypatch.setattr(check, "PREVIEW", False)
    request = {"walkthrough_id": "inventory", "saved_sample": True}
    check.flow["learned"]["origin"] = "upload"
    assert not check.api_run(request)["ok"]
    check.flow["learned"]["target"] = "harbourline_claims"
    assert not check.api_run(dict(request, walkthrough_id="old"))["ok"]
    assert not check.api_run(dict(request, approved_steps=["Pay"]))["ok"]
    check.flow["pending_walkthrough"] = "new"
    assert not check.api_run(request)["ok"]
    check.flow["pending_walkthrough"] = None
    check.runtime.desk.assert_not_called()

    def failed_reset(*args):
        assert check.api_run(request) == {"ok": False, "pending": True}
        return {"ok": False}

    check.runtime.desk.side_effect = failed_reset
    assert not check.api_run(request)["ok"]
    assert not check.api_run(request)["ok"]
    check.runtime.desk.assert_called_once_with("/api/reset", {})


@pytest.mark.parametrize("approved", [False, True])
def test_unmatched_clip_requires_explicit_saved_example_even_after_reference_approval(review, monkeypatch, approved):
    check, teach, work = review
    monkeypatch.setattr(check, "PREVIEW", False)
    monkeypatch.setattr(check, "threading", Mock())
    original = check.flow["learned"]
    original.update(origin="upload", target=None, demo_target=None)
    if approved:
        result = teach.api_confirm_steps({"steps": ["Open claim CM000869."], "learned": original})
        assert result["ok"] and not result["execution"]["supported"]
    request = {"walkthrough_id": "inventory", "saved_sample": True}
    manual = dict(request, explicit_sample=True)
    for invalid in (request, dict(request, demo_target="harbourline_claims"), dict(request, explicit_sample="yes"),
                    dict(manual, walkthrough_id="old"), dict(manual, approved_steps=["Pay"])):
        assert not check.api_run(invalid)["ok"]
    check.runtime.desk.assert_not_called()
    result = check.api_run(manual)
    assert result["ok"] and result["sample"]["steps"] == check.runtime.saved_walkthrough()["steps"]
    assert not check.flow["confirmed"] and not check.flow["approval_id"] and not work.can_work({"run": 8})
    assert check.api_run(manual) == result
    check.runtime.desk.assert_called_once_with("/api/reset", {})
    check.threading.Thread.assert_called_once()


def test_demo_only_target_can_start_saved_check_but_not_replay(review, monkeypatch):
    check, _, _ = review
    monkeypatch.setattr(check, "PREVIEW", False)
    monkeypatch.setattr(check, "threading", Mock())
    check.flow["learned"].update(origin="recording", target=None, demo_target="harbourline_claims",
                                 visible_but_never_opened=["Payments and returns", "Special investigations"])
    assert not check.api_run({"walkthrough_id": "inventory", "adapter": "harbourline_claims"})["ok"]
    result = check.api_run({"walkthrough_id": "inventory", "saved_sample": True})
    assert result["ok"] and result["sample"]["origin"] == "sample" and not check.board["batches"]
    check.runtime.desk.assert_called_once_with("/api/reset", {})


def test_manual_example_cannot_replace_approved_replay(review, approval):
    check, _, _ = review
    assert not check.api_run({"walkthrough_id": "inventory", "saved_sample": True, "explicit_sample": True})["ok"]
    check.runtime.desk.assert_not_called()
