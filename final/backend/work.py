"""Approval, worker actions, payment decisions and audit."""
import threading
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from orkestra import activity

from . import polyai, runtime
from .check import lock as run_lock
from .runtime import PREVIEW, DESK_URL, board, flow, _key

router = APIRouter(tags=["work"])

def current_run(body: dict) -> bool:
    learned = flow.get("learned") or {}
    approval = board.get("approval_id")
    if approval or learned.get("origin") in ("recording", "upload"):
        if (not approval or approval != flow.get("approval_id") or approval != flow.get("execution_approval_id")
                or board.get("approved_steps") != tuple(learned.get("steps", ()))
                or learned.get("origin") not in ("recording", "upload")):
            return False
    saved = (learned.get("origin") == "sample" and board.get("sample_for")
             and board["sample_for"] == learned.get("walkthrough_id"))
    return (bool(flow["confirmed"] or saved) and flow["question"] is not None and not board["running"]
            and type(body.get("run")) is int and body["run"] == board["run"])


def can_work(body: dict) -> bool:
    return current_run(body) and flow["answer"] is not None


@router.get("/api/question")
def api_question(request: Request):
    q = flow["question"]
    waiting = bool(q) and flow["answer"] is None and current_run({"run": board["run"]})
    signed_in = getattr(request.state, "demo_authenticated", False)
    token = q.get("call_token") if waiting and signed_in and polyai.configured() else None
    return {"run": board["run"], "waiting": waiting, "job": q and q["job"],
            "question": q and q["spoken"], "if_yes": q and q["if_yes"], "call_token": token,
            "voice_context": q.get("voice_context") if waiting else None}


_call_lock = threading.Lock()


@router.post("/api/question/call")
def call_expert(body: dict, request: Request):
    """Only the team's preconfigured number. Consume consent once, even on ambiguous failure."""
    with _call_lock:
        q = flow["question"]
        if (not getattr(request.state, "demo_authenticated", False) or not polyai.configured()
                or not q or not current_run(body) or flow["answer"] is not None
                or body.get("consent") is not True or not q.get("call_token")
                or body.get("call_token") != q["call_token"]
                or set(body) != {"run", "consent", "call_token"}):
            return {"ok": False, "message": "Calling is unavailable for this question. Decide on screen."}
        q.pop("call_token")
    queued = polyai.request_call(body["run"], q["spoken"])
    return {"ok": queued, "message": "PolyAI queued the call. Confirm your decision on screen."
            if queued else polyai.FALLBACK}


@router.post("/api/answer")
def api_answer(body: dict):
    """The expert's decision. Only a clear yes switches the rule on in the payment system."""
    decision = str(body.get("decision", "")).strip().lower()
    if decision not in ("yes", "no"):
        return {"ok": False, "error": "decision must be yes or no"}
    # Serialise the gate write with other answers and the start of a new run.
    with run_lock:
        if not current_run(body) or flow["answer"] is not None:
            return {"ok": False, "error": "There is no unanswered question for this run."}
        enable = decision == "yes"
        try:
            on = runtime.desk("/api/gate", {"on": enable})["gate"]
        except Exception:
            return {"ok": False, "error": "The payment desk did not confirm the rule. Retry before starting work."}
        if on is not enable or not current_run(body):
            return {"ok": False, "error": "The rule could not be confirmed for this run. Work remains paused."}
        flow["answer"] = {"decision": decision, "by": body.get("by", "expert"),
                          "at": datetime.now(timezone.utc).strftime("%H:%M:%S")}
        return {"ok": True, "decision": decision, "rule_on": on}


@router.get("/api/work/queue")
def api_work_queue():
    return runtime.desk("/api/queue")


@router.post("/api/work/pay")
def api_work_pay(body: dict):
    """The worker handles one claim: reads it as the clerk would, decides as taught, then acts through the payment system's own gate."""
    if not can_work(body):
        return {"ok": False, "error": "Answer the current run’s question before starting work."}
    if board.get("approval_id"):
        return {"ok": False, "error": "Use the browser worker to follow the approved recording one claim at a time."}
    key = None if PREVIEW else _key()
    if not PREVIEW and not key:
        return {"ok": False, "error": "Live worker unavailable. Configure Gemini or a custom model. The queue is unchanged."}
    claim = body["claim"]
    view = runtime.desk(f"/api/claim/{claim}")
    if view["status"] != "in queue":
        return {"ok": False, "error": "This claim has already been handled. Check the payment log."}
    if PREVIEW:
        from backend.preview import decide
        d = decide(view)
    else:
        from orkestra.claim_worker import decide
        d = decide(view, flow["learned"] or {}, key)
    # The model call can outlive this run. Recheck before committing any action.
    with run_lock:
        if not can_work(body):
            return {"ok": False, "error": "The run changed. Check the current queue."}
        if d["action"] == "pay":
            r = runtime.desk("/api/pay", {"claim": claim, "by": "Orkestra worker", "method": "Bank transfer", "reference": f"{claim} settlement"})
        else:
            r = runtime.desk("/api/send-back", {"claim": claim, "by": "Orkestra worker", "reason": d["reason"]})
    return {**r, "worker_reason": d["reason"]}


def _activity_rows(snapshot):
    """A safe summary of actual attempts. Retrieval alone does not verify a passage."""
    for row in snapshot["entries"]:
        duration = row["duration_ms"]
        detail = f"{row['action']} · {row['status']} · attempt {row['attempt']}"
        if row.get("source") and row["source"] != row["action"]:
            detail += f" · {row['source']}"
        if row["fallback"] and row["status"] != "fallback":
            detail += " · fallback"
        if duration is not None:
            detail += f" · {duration} ms"
        yield {"when": row["at"], "stage": "Provider activity",
               "who": f"{row['agent'].capitalize()} · {row['provider']}", "what": detail}


def _audit() -> list[dict]:
    """Every decision in order: which agent, piece of code or person made it, and on what evidence."""
    who = {"code": "Scoring code", "conductor": "Conductor agent", "watcher": "Watcher agent", "explorer": "Explorer (code)",
           "fixer": "Fixer agent", "reader": "Reader agent", "questioner": "Questioner"}
    snapshot = activity.snapshot()
    token = (flow.get("learned") or {}).get("walkthrough_id")
    current = snapshot["walkthrough_id"] == token
    rows = list(_activity_rows(snapshot)) if current else []
    # Teach can already have lookups while the board and desk still hold the previous run.
    if token and (not current or not snapshot["run"] or snapshot["run"] != board["run"]):
        return rows
    rows.extend({"when": f"+{e['t']:.1f}s", "stage": "Checking the job", "who": who.get(e["agent"], e["agent"].capitalize() + " agent"),
                 "what": e["text"][:300]} for e in board["entries"])
    if flow["answer"]:
        rows.append({"when": flow["answer"]["at"], "stage": "Decision", "who": "You",
                     "what": "Approved the rule" if flow["answer"]["decision"] == "yes" else "Kept the job as taught"})
    try:
        for e in runtime.desk("/api/log"):
            rows.append({"when": e["at"], "stage": "Doing the job", "who": e["by"],
                         "what": f"{e['claim']} ({e['payee']}, ${e['amount']:,.2f}): {e['result']}" + (f". {e['reason']}" if e["reason"] else "")})
    except Exception:
        rows.append({"when": "", "stage": "Doing the job", "who": "Payment desk",
                     "what": "Incomplete audit. The payment log is unavailable."})
    return rows


@router.get("/api/work/log")
def api_work_log():
    return runtime.desk("/api/log")


@router.get("/api/audit")
def api_audit(fmt: str = "json"):
    rows = _audit()
    if fmt != "csv":
        return rows
    import csv
    import io
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=["when", "stage", "who", "what"])
    w.writeheader()
    w.writerows(rows)
    from fastapi.responses import Response
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="orkestra-audit-trail.csv"'})


screens: dict = {}


@router.post("/api/work/screen")
def api_work_screen(body: dict):
    """The browser agent handles the next claim by clicking through the payment system. Pictures are kept for the page to show."""
    if not can_work(body):
        return {"ok": False, "error": "Answer the current run’s question before starting work."}
    if not _key():
        return {"ok": False, "error": "Configure Gemini or a custom model before running the browser agent."}
    with run_lock:
        if not can_work(body):
            return {"ok": False, "error": "The run changed. Check the current queue."}
        if any(s["parent"] == body["run"] and not s["done"] for s in screens.values()):
            return {"ok": False, "error": "The browser is still working. Check the payment log before retrying."}
        waiting = [c["claim"] for c in runtime.desk("/api/queue") if c["status"] == "in queue"]
        if not waiting:
            return {"ok": False, "error": "Nothing is left in the queue."}
        learned = flow["learned"] or {}
        actions = None
        if board.get("approval_id"):
            from orkestra import replay
            if board["next_batch"] >= len(board["batches"]):
                return {"ok": False, "error": "All approved claim actions are complete. Review the payment log."}
            actions = board["batches"][board["next_batch"]]
            try:
                claim = replay.assigned_claim(actions, waiting)
            except replay.Stopped as exc:
                return {"ok": False, "error": str(exc)}
            if body.get("claim", claim) != claim or board.get("assigned_claim") not in (None, claim):
                return {"ok": False, "error": "Only the approved claim can run. Check the payment log."}
            # Pin even an unnamed queue row across a timeout or lost receipt.
            board["assigned_claim"] = claim
        else:
            claim = body.get("claim", waiting[0])
            if claim not in waiting:
                return {"ok": False, "error": "This claim is not waiting in the queue."}
        rid = uuid.uuid4().hex
        run = screens[rid] = {"parent": body["run"], "frames": [], "done": False, "claim": claim,
                              "result": None, "error": None}

    def go():
        try:
            from orkestra import screen
            from orkestra.model import LiveModel
            operator = "Orkestra browser agent"
            entry = None

            def submit(click):
                # Never lock during model deliberation. Serialise the final form submission
                # and its receipt with ordinary work and the start of a new desk run.
                nonlocal entry
                with run_lock:
                    if not can_work(body):
                        raise screen.Stopped("The run changed. Check the current queue.")
                    try:
                        view = runtime.desk(f"/api/claim/{claim}")
                        if view["status"] != "in queue":
                            raise screen.Stopped("Another worker handled this claim. Check the payment log.")
                        if actions:
                            paying = replay.verify_claim(view, claim, actions)
                            if runtime.desk("/api/summary")["gate"] is not (flow["answer"]["decision"] == "yes"):
                                raise screen.Stopped("The payment gate changed. Check the desk before continuing.")
                        click()
                        entry = next(e for e in runtime.desk("/api/log")
                                     if e["claim"] == claim and e["by"] == operator)
                        if actions:
                            replay.verify_receipt(entry, view, actions, paying)
                    except screen.Stopped:
                        raise
                    except Exception:
                        raise screen.Stopped("Could not confirm submission. Check the payment log before retrying.") from None

            # Recorded instructions already have an exact mapping. No model may invent extra clicks.
            model = None if actions else LiveModel(role="WORKER")
            out = screen.run(DESK_URL, claim, learned, model,
                             lambda img, caption, kind: run["frames"].append({"img": img, "caption": caption, "kind": kind}),
                             http_credentials=runtime.desk_credentials(DESK_URL) if runtime.PRIVATE else None,
                             operator=operator, submit=submit, active=lambda: can_work(body), approved_actions=actions)
            if not can_work(body):
                raise screen.Stopped("The run changed. Check the current queue.")
            if entry is None:
                if runtime.desk(f"/api/claim/{claim}")["status"] != "in queue":
                    raise screen.Stopped("Another worker handled this claim. Check the payment log.")
                run["result"] = {**out, "status": "in queue", "reason": ""}
                return
            if actions:
                # A receipt alone cannot advance past a failed post-submit check.
                with run_lock:
                    if not can_work(body):
                        raise screen.Stopped("The run changed. Check the current queue.")
                    if entry["result"] == "held":
                        board["recorded_holds"].append(claim)
                    board["next_batch"] += 1
                    board["assigned_claim"] = None
            status = entry["result"]
            run["result"] = {**out, "status": status, "reason": entry.get("reason", "")}
            try:        # a second agent looks at the final picture, and code compares what it read with the payment system
                from orkestra.watcher import look
                if actions:
                    # A final return to the queue can hide the receipt.
                    receipt = next(i for i, row in enumerate(actions) if row["action"] in ("pay", "send_back"))
                    last = [f["img"] for f in run["frames"] if f["kind"] == "act"][receipt]
                else:
                    last = next(f["img"] for f in reversed(run["frames"]) if f["img"])
                seen = look(last, claim)
                run["sight"] = {**seen, "agrees": seen["outcome"] == status}
            except Exception:
                run["sight"] = {"error": "Visual check unavailable."}
        except screen.Stopped as exc:
            run["error"] = str(exc)
        except Exception:
            run["error"] = "Browser unavailable. Check the payment log before retrying."
        finally:
            run["done"] = True

    threading.Thread(target=go, daemon=True).start()
    return {"ok": True, "run": rid, "claim": claim}


@router.get("/api/work/screen/{rid}")
def api_work_screen_frames(rid: str, since: int = 0):
    run = screens.get(rid)
    if not run or not can_work({"run": run["parent"]}):
        return {"ok": False, "error": "No such active run."}
    return {"ok": True, "frames": run["frames"][since:], "done": run["done"], "result": run["result"], "sight": run.get("sight"), "error": run["error"], "claim": run["claim"]}


@router.post("/api/work/held")
def api_work_held(body: dict):
    """The person's own decision on a held payment, passed to the payment system."""
    with run_lock:
        if not can_work(body):
            return {"ok": False, "error": "Answer the current run’s question before starting work."}
        claim = body["claim"]
        if board.get("approval_id") and claim not in board["recorded_holds"]:
            return {"ok": False, "error": "This claim was not held by this recording."}
        result = runtime.desk("/api/held-decision", {"claim": claim, "decision": body.get("decision"), "by": "You, in Orkestra"})
        if board.get("approval_id") and result.get("ok"):
            board["recorded_holds"].remove(claim)
        return result


@router.get("/api/work/summary")
def api_work_summary():
    return runtime.desk("/api/summary")


@router.get("/api/work/copy-agent")
def api_work_copy():
    return runtime.desk("/api/copy-agent")
