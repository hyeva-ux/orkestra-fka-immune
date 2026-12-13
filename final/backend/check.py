"""Evidence, policy retrieval and the event feed."""
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi import APIRouter, Response
from orkestra import activity

from . import runtime
from .runtime import PREVIEW, board, flow, _key
from .voice_context import narration

router = APIRouter(tags=["check"])

# The only investigation and worker supported by the fictional payment desk.
CLAIMS_ADAPTER = "harbourline_claims"
FINDING_FOR_JOB = "f_hold"
lock, db_lock = threading.Lock(), threading.Lock()


# ---- the company's records ---------------------------------------------------------------------------
def _db_has_graph() -> bool:
    from orkestra.db import Graph
    try:
        return int(Graph("insurance_claims").q("MATCH (p:ClaimPayment) RETURN count(p) AS n").iloc[0]["n"]) > 0
    except Exception:  # noqa: BLE001
        return False


def ensure_db() -> bool:
    """Start TuringDB in this container and load the insurer, once. True when the records answer."""
    with db_lock:
        if _db_has_graph():
            flow["db"] = "ready"
            return True
        data, log = Path(os.getenv("ORKESTRA_DATASETS", "/root/datasets")), []
        try:
            r = subprocess.run(["turingdb", "start", "-turing-dir", str(data / ".turing"), "-p", "6666", "-i", "127.0.0.1", "-demon"],
                               cwd=data, capture_output=True, text=True, timeout=60)
            log.append("start: " + (r.stdout + r.stderr)[-150:])
            time.sleep(4)
            r = subprocess.run([sys.executable, "scripts/load_graphs.py", "--port", "6666", "insurance_claims"],
                               cwd=data, capture_output=True, text=True, timeout=600)
            log.append("load: " + (r.stdout + r.stderr)[-300:])
        except Exception as exc:  # noqa: BLE001
            log.append(f"error: {exc}")
        ok = _db_has_graph()
        flow["db"], flow["note"] = ("ready", "") if ok else ("failed", " | ".join(log)[-600:])
        return ok


def _warm():
    if ensure_db():
        try:
            from orkestra.db import Graph
            from orkestra.discover import neighbours
            neighbours(Graph("insurance_claims"), "ClaimPayment")
        except Exception:  # noqa: BLE001
            pass


if PREVIEW:
    flow["db"] = "preview"
else:
    threading.Thread(target=_warm, daemon=True).start()


def _require_desk_rule(condition):
    """The payment desk has one gate. Date repairs keep this underlying condition."""
    if (condition.kind != "open" or condition.path != ("Claim", "SIUInvestigation")
            or condition.start != "opened_date" or condition.end != "closed_date"):
        raise ValueError("The payment desk can only hold claims with an open investigation. "
                         "The selected rule is different. Retry the check.")


def _run_orchestra(procedure: dict, live: bool):
    from orkestra.board import Board
    context = None

    def publish(entry):
        nonlocal context
        event = json.loads(json.dumps(entry, default=str))
        if event["agent"] == "questioner" and event["kind"] == "question":
            context = narration(board["entries"], event, preview=PREVIEW, live=live)
            event["voice_context"] = context
        board["entries"].append(event)

    b = Board(sink=publish)
    question = None
    try:
        if PREVIEW:
            from backend.preview import simulate
            res = simulate(procedure, b)
        else:
            from orkestra.model import Ensemble, ScriptedModel
            from orkestra.orchestra import run
            if not ensure_db():
                b.post("conductor", "error", "The company's records are not reachable, so nothing can be tested. " + flow["note"])
                return
            res = run(procedure, FINDING_FOR_JOB, Ensemble() if live else ScriptedModel(), b,
                      validate_proposal=_require_desk_rule)
        if res.get("question"):
            question = {"job": procedure["job"], "spoken": res["question"], "if_yes": res.get("rule", ""),
                        "voice_context": context, "voice_available": bool(context and runtime.PRIVATE and not PREVIEW),
                        "call_token": secrets.token_urlsafe(20) if live and runtime.PRIVATE else None}
    except Exception as exc:  # noqa: BLE001
        b.post("conductor", "error", f"The run stopped: {str(exc)[:200]}")
    finally:
        with lock:
            flow["question"] = question
            board["running"] = False


def _rules_url(url) -> str | None:
    """A link to written rules, if the person gave one. Only ordinary web links are accepted."""
    url = str(url or "").strip()
    if url.startswith("https://") or (os.getenv("ORKESTRA_ALLOW_LOCAL") and url.startswith("http://127.0.0.1")):
        return url[:400]
    return None


@router.post("/api/run")
def api_run(body: dict | None = None):
    with lock:
        body = body or {}
        direct = body.get("saved_sample") is True
        if not flow["learned"] or (not direct and not flow["confirmed"]):
            return {"ok": False, "error": "Confirm the steps before starting a run."}
        learned = flow["learned"]
        if "walkthrough_id" in body and body["walkthrough_id"] != learned.get("walkthrough_id"):
            return {"ok": False, "error": "The walkthrough changed. Review the current steps before starting."}
        # A recognised clip selects the bundled procedure. Its inferred steps
        # remain unapproved and never reach either the agents or the worker.
        sample_for = None
        if direct:
            sample_for = body.get("walkthrough_id")
            explicit = body.get("explicit_sample") is True
            fields = {"walkthrough_id", "saved_sample"}
            if explicit:
                fields.add("explicit_sample")
            if PREVIEW or not sample_for or flow.get("pending_walkthrough") or set(body) != fields:
                return {"ok": False, "error": "Analyse the current Harbourline recording again."}
            if board.get("sample_for") == sample_for:
                if board.get("reset_pending"):
                    return {"ok": False, "pending": True}
                if board.get("reset_error"):
                    return {"ok": False, "error": board["reset_error"]}
                return {"ok": True, "run": board["run"], "model": board["sample_model"], "sample": learned}
            # A manual choice may replace an unmatched reference, never a
            # replay approval, open decision or running check. Use no clip text.
            recognised = CLAIMS_ADAPTER in (learned.get("target"), learned.get("demo_target"))
            if (learned.get("origin") not in ("recording", "upload")
                    or flow.get("execution_approval_id") or flow.get("question") or flow.get("answer")
                    or (not explicit and (not recognised or flow.get("approval_id") or flow["confirmed"]))):
                return {"ok": False, "error": "This walkthrough cannot start the Harbourline check."}
            learned = dict(runtime.saved_walkthrough(), walkthrough_id=sample_for)
        approval, batches = None, None
        if learned.get("origin") == "sample":
            if "adapter" in body or "approval_id" in body or "approved_steps" in body:
                return {"ok": False, "error": "Use the saved sample without a recording adapter."}
        else:
            # Only the current server-owned selection can authorise a recording run.
            approval = flow.get("approval_id")
            if (learned.get("origin") not in ("recording", "upload")
                    or learned.get("target") != CLAIMS_ADAPTER or body.get("adapter") != CLAIMS_ADAPTER
                    or flow.get("pending_walkthrough")
                    or not learned.get("walkthrough_id") or body.get("walkthrough_id") != learned["walkthrough_id"]
                    or not approval or body.get("approval_id") != approval
                    or flow.get("execution_approval_id") != approval
                    or body.get("approved_steps") != learned.get("steps")):
                return {"ok": False, "error": "Review and approve the current Harbourline steps before running."}
            if board.get("approval_id") == approval:
                if board.get("reset_pending"):
                    return {"ok": False, "pending": True, "error": "The desk reset is pending. Retry this approval shortly."}
                if board.get("reset_error"):
                    return {"ok": False, "error": board["reset_error"]}
                return {"ok": True, "run": board["run"], "model": "live"}
            from orkestra.planner import harbourline_constraints, harbourline_plan
            plan = harbourline_plan(learned)
            if not plan["eligible"] or not plan["actions"]:
                return {"ok": False, "error": plan["reason"] or "Review the unsupported Harbourline steps."}
            from orkestra import replay
            try:
                actions = [{**action, "expected": harbourline_constraints(learned["steps"][action["index"]])}
                           for action in plan["actions"]]
                batches = replay.batches(learned["steps"], actions)
            except replay.Stopped as exc:
                return {"ok": False, "error": str(exc)}
        if board["running"]:
            return {"ok": False, "error": "A run is already going."}
        live = bool(_key()) and not body.get("scripted")
        if approval and (PREVIEW or not live):
            return {"ok": False, "error": "Recorded Harbourline steps need live agents. The queue is unchanged."}
        job = str(learned.get("job") or "").strip().rstrip(".").strip() or "the job"
        procedure = {"rules_url": _rules_url(body.get("rules_url")),
                     "job": job[0].upper() + job[1:], "company": "insurance_claims", "record": "ClaimPayment",
                     "date": "issued_date", "steps": list(learned["steps"])}
        model = "live" if live else "scripted"
        if direct:
            flow.update(learned=learned, confirmed=False, approval_id=None, execution_approval_id=None,
                        step_indices=[], claim_groups={}, review_frames=None)
        board.update(run=board["run"] + 1, entries=[], running=True, sample_for=sample_for, sample_model=model,
                     approval_id=approval, batches=batches, next_batch=0, assigned_claim=None, recorded_holds=[],
                     approved_steps=tuple(learned["steps"]) if approval else None,
                     reset_pending=True, reset_error=None)
        scope = activity.begin_run(learned.get("walkthrough_id"), board["run"])
        flow.update(question=None, answer=None, pending_walkthrough=None)
    try:
        if not runtime.desk("/api/reset", {}).get("ok"):
            raise RuntimeError("Reset declined")
    except Exception:
        error = ("The desk reset was not confirmed. Check the desk and review a new walkthrough."
                 if approval else "The demo desk could not reset. Check its URL and retry.")
        with lock:
            board.update(running=False, reset_pending=False, reset_error=error)
        return {"ok": False, "error": error}
    with lock:
        board["reset_pending"] = False

    def investigate():
        with activity.bind(scope):
            _run_orchestra(procedure, live)

    threading.Thread(target=investigate, daemon=True).start()
    return {"ok": True, "run": board["run"], "model": model, **({"sample": learned} if direct else {})}


@router.get("/api/board")
def api_board(since: int = 0):
    return {"run": board["run"], "running": board["running"], "entries": board["entries"][since:], "answer": flow["answer"]}


@router.get("/api/activity")
def api_activity(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return activity.snapshot()
