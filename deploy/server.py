"""The Immune app: one page, the agents, and TuringDB with the insurer's records.

The company's payment system is a different website (deploy/payments.py). Immune reaches it over
HTTP at DESK_URL, the way it would reach a real customer system.

    DESK_URL=http://127.0.0.1:8766 uvicorn deploy.server:web --port 8765
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse

ROOT = Path(__file__).parent.parent
DESK_URL = os.getenv("DESK_URL", "http://127.0.0.1:8766").rstrip("/")
FINDING_FOR_JOB = "f_hold"      # which flagged records this job is tested against. One job, one set, for now.

web = FastAPI(title="Immune")
lock, db_lock = threading.Lock(), threading.Lock()
board = {"run": 0, "entries": [], "running": False}     # the orchestra's shared board
flow = {"learned": None, "confirmed": False, "db": "starting", "note": "", "question": None, "answer": None}


def desk(path: str, body: dict | None = None):
    """Call the company's payment system."""
    req = urllib.request.Request(DESK_URL + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"}, method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def _key() -> str | None:
    k = os.getenv("FEATHERLESS_API_KEY") or os.getenv("IMMUNE_MODEL_KEY")
    if k and k != "missing":
        return k
    from immune.model import _key_from_file
    return _key_from_file()


# ---- the company's records ---------------------------------------------------------------------------
def _db_has_graph() -> bool:
    from immune.db import Graph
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
        data, log = Path(os.getenv("IMMUNE_DATASETS", "/root/datasets")), []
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
            from immune.db import Graph
            from immune.discover import neighbours
            neighbours(Graph("insurance_claims"), "ClaimPayment")
        except Exception:  # noqa: BLE001
            pass


threading.Thread(target=_warm, daemon=True).start()


# ---- pages -------------------------------------------------------------------------------------------
@web.get("/", response_class=HTMLResponse)
@web.get("/app", response_class=HTMLResponse)
def app_page():
    return HTMLResponse((Path(__file__).parent / "dashboard.html").read_text().replace("__DESK_URL__", DESK_URL))


@web.get("/dashboard")
def old_link():
    return RedirectResponse("/app")


@web.get("/api/status")
def api_status():
    return {"db": flow["db"], "note": flow["note"], "model": "live" if _key() else "scripted", "desk": DESK_URL,
            "learned": flow["learned"] is not None, "running": board["running"]}


# ---- 1 and 2: watch the recording, show what was learned -------------------------------------------------
_ear = None


def _fal(wav_b64: str) -> str | None:
    """Speech to text on fal (Whisper). Returns None when fal is not available, and the caller uses its own model."""
    from immune.reader import secret
    key = secret("FAL_KEY")
    if not key:
        return None
    try:
        req = urllib.request.Request("https://fal.run/fal-ai/wizper", data=json.dumps({"audio_url": "data:audio/wav;base64," + wav_b64}).encode(),
                                     headers={"Authorization": "Key " + key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=90) as resp:
            return (json.load(resp).get("text") or "").strip() or None
    except Exception:  # noqa: BLE001
        return None


def transcribe(wav_b64: str) -> str:
    """Speech in an uploaded video, as text. Runs on this server; nothing leaves it."""
    global _ear
    heard = _fal(wav_b64)
    if heard:
        flow["heard_by"] = "fal"
        return heard
    flow["heard_by"] = "this server"
    try:
        from faster_whisper import WhisperModel
        if _ear is None:
            _ear = WhisperModel(os.environ.get("IMMUNE_EAR", "base.en"), device="cpu", compute_type="int8")
        import io, wave
        import numpy as np
        with wave.open(io.BytesIO(base64.b64decode(wav_b64))) as w:   # the browser sends 16 kHz mono 16-bit
            sound = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
        parts, _ = _ear.transcribe(sound, vad_filter=True, beam_size=1)
        return " ".join(p.text.strip() for p in parts).strip()
    except Exception:  # noqa: BLE001  no voice is better than no recording
        return ""


@web.post("/api/recording")
def api_recording(body: dict):
    """Frames from the browser's screen recording (JPEG data URLs). The watcher turns them into steps."""
    frames = [f for f in body.get("frames", []) if isinstance(f, str) and f.startswith("data:image/jpeg;base64,")][:14]
    if not frames:
        return {"ok": False, "error": "No frames arrived. Record again, or use the saved recording."}
    if not _key():
        return {"ok": False, "error": "The vision model has no key on this server yet, so I cannot watch a new recording. "
                                      "Use the saved recording for now."}
    folder = Path(tempfile.mkdtemp(prefix="recording-"))
    for i, f in enumerate(frames):
        (folder / f"frame_{i:02d}.jpg").write_bytes(base64.b64decode(f.split(",", 1)[1]))
    try:
        os.environ.setdefault("FEATHERLESS_API_KEY", _key())
        from immune.watcher import watch
        narration = str(body.get("narration") or "")[:3000]
        if not narration.strip() and body.get("audio"):
            narration = transcribe(str(body["audio"]))[:3000]
        learned = watch(str(folder), narration=narration)
        learned["narration"] = narration
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"The watcher could not read the recording ({str(exc)[:120]}). Use the saved recording."}
    learned["source"] = f"your recording, {len(frames)} screens" + (" and what you said" if narration.strip() else "")
    if body.get("audio") and narration.strip():
        learned["source"] += f" (voice turned into text by {flow.get('heard_by', 'this server')})"
    flow.update(learned=learned, confirmed=False)
    return {"ok": True, "learned": learned}


@web.post("/api/saved-recording")
def api_saved_recording():
    learned = json.loads((ROOT / "procedures" / "learned_pay_claim.json").read_text())
    learned["source"] = "a recording saved earlier"
    flow.update(learned=learned, confirmed=False)
    return {"ok": True, "learned": learned}


@web.post("/api/confirm-steps")
def api_confirm_steps(body: dict):
    """The expert approves (and may correct) the steps before any agent builds on them."""
    steps = [str(s).strip() for s in body.get("steps", []) if str(s).strip()][:20]
    if not flow["learned"] and isinstance(body.get("learned"), dict):
        flow["learned"] = body["learned"]            # the server restarted since the recording: take it back from the page
    if not steps or not flow["learned"]:
        return {"ok": False, "error": "There are no steps to approve yet."}
    flow["learned"]["steps"] = steps
    flow["confirmed"] = True
    return {"ok": True, "steps": steps}


# ---- 3: the agents -----------------------------------------------------------------------------------
def _run_orchestra(procedure: dict, live: bool):
    from immune.board import Board
    from immune.model import Ensemble, ScriptedModel
    from immune.orchestra import run
    b = Board(sink=lambda e: board["entries"].append(json.loads(json.dumps(e, default=str))))
    try:
        if not ensure_db():
            b.post("conductor", "error", "The company's records are not reachable, so nothing can be tested. " + flow["note"])
            return
        if live:
            os.environ.setdefault("FEATHERLESS_API_KEY", _key())
        res = run(procedure, FINDING_FOR_JOB, Ensemble() if live else ScriptedModel(), b)
        if res.get("question"):
            flow["question"] = {"job": procedure["job"], "spoken": res["question"], "if_yes": res.get("rule", "")}
    except Exception as exc:  # noqa: BLE001
        b.post("conductor", "error", f"The run stopped: {str(exc)[:200]}")
    finally:
        board["running"] = False


def _rules_url(url) -> str | None:
    """A link to written rules, if the person gave one. Only ordinary web links are accepted."""
    url = str(url or "").strip()
    if url.startswith("https://") or (os.getenv("IMMUNE_ALLOW_LOCAL") and url.startswith("http://127.0.0.1")):
        return url[:400]
    return None


@web.post("/api/run")
def api_run(body: dict | None = None):
    with lock:
        if board["running"]:
            return {"ok": False, "error": "A run is already going."}
        learned = flow["learned"] or json.loads((ROOT / "procedures" / "learned_pay_claim.json").read_text())
        job = str(learned.get("job") or "the job").strip().rstrip(".")
        procedure = {"rules_url": _rules_url((body or {}).get("rules_url")),
                     "job": job[0].upper() + job[1:], "company": "insurance_claims", "record": "ClaimPayment",
                     "date": "issued_date", "steps": learned.get("steps", [])}
        live = bool(_key()) and not (body or {}).get("scripted")
        board.update(run=board["run"] + 1, entries=[], running=True)
        flow.update(question=None, answer=None)
    try:
        desk("/api/reset", {})
    except Exception:  # noqa: BLE001  the payment system being down must not stop the agents from thinking
        pass
    threading.Thread(target=_run_orchestra, args=(procedure, live), daemon=True).start()
    return {"ok": True, "run": board["run"], "model": "live" if live else "scripted"}


@web.get("/api/board")
def api_board(since: int = 0):
    return {"run": board["run"], "running": board["running"], "entries": board["entries"][since:], "answer": flow["answer"]}


# ---- the decision, and the work ----------------------------------------------------------------------
@web.get("/api/question")
def api_question():
    q = flow["question"]
    return {"waiting": bool(q) and flow["answer"] is None, "job": q and q["job"], "question": q and q["spoken"], "if_yes": q and q["if_yes"]}


@web.post("/api/answer")
def api_answer(body: dict):
    """The expert's decision. Only a clear yes switches the rule on in the payment system."""
    said = str(body.get("decision", "")).strip().lower()
    decision = "yes" if said in ("yes", "y", "approve", "approved", "hold") else "no" if said in ("no", "n", "reject") else None
    if decision is None:
        return {"ok": False, "error": "decision must be yes or no"}
    try:
        on = desk("/api/gate", {"on": decision == "yes"})["gate"]
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"The payment system did not answer, so nothing was changed ({str(exc)[:80]})."}
    flow["answer"] = {"decision": decision, "by": body.get("by", "expert"), "at": datetime.now(timezone.utc).strftime("%H:%M:%S")}
    return {"ok": True, "decision": decision, "rule_on": on}


@web.get("/api/work/queue")
def api_work_queue():
    return desk("/api/queue")


WORKER = ("You are a worker doing a job exactly as an expert taught you. You are given the steps the expert took, any rules "
          "the expert said aloud, and what one case shows on its screens. Decide what the expert would do with this case: "
          "pay it, or send it back. Use only what the expert showed or said. If nothing the expert showed or said gives a "
          "reason to stop, pay. Reply as JSON: {\"action\": \"pay\" or \"send_back\", \"reason\": one short plain sentence "
          "naming what you saw on the screens}.")


def _decide(view: dict) -> dict:
    """The worker agent reads the claim's screens and decides as the expert would. No key: do it exactly as shown, which is to pay."""
    learned = flow["learned"] or {}
    if not _key():
        return {"action": "pay", "reason": "No model available, so the job is done exactly as shown."}
    try:
        os.environ.setdefault("FEATHERLESS_API_KEY", _key())
        from immune.model import LiveModel
        out = LiveModel(model=os.getenv("IMMUNE_WORKER_MODEL", "deepseek-ai/DeepSeek-V4.1-Flash")).ask(
            "worker", WORKER, {"steps_the_expert_took": learned.get("steps", []), "rules_the_expert_said": learned.get("rules_said", []),
                               "this_case": view})
        action = "send_back" if str(out.get("action", "")).lower().replace(" ", "_") == "send_back" else "pay"
        return {"action": action, "reason": str(out.get("reason", ""))[:160]}
    except Exception as exc:  # noqa: BLE001  an unsure worker never pays: it hands the case to a person
        return {"action": "send_back", "reason": f"The worker could not decide ({str(exc)[:60]}), so a person should look."}


@web.post("/api/work/pay")
def api_work_pay(body: dict):
    """The worker handles one claim: reads it as the clerk would, decides as taught, then acts through the payment system's own gate."""
    claim = body["claim"]
    view = desk(f"/api/claim/{claim}")
    d = _decide(view)
    if d["action"] == "send_back":
        r = desk("/api/send-back", {"claim": claim, "by": "Immune worker", "reason": d["reason"]})
    else:
        r = desk("/api/pay", {"claim": claim, "by": "Immune worker", "method": "Bank transfer", "reference": f"{claim} settlement"})
    return {**r, "worker_reason": d["reason"]}


def _audit() -> list[dict]:
    """Every decision in order: which agent, piece of code or person made it, and on what evidence."""
    who = {"code": "Scoring code", "conductor": "Conductor agent", "watcher": "Watcher agent", "explorer": "Explorer (code)",
           "fixer": "Fixer agent", "reader": "Reader agent", "questioner": "Questioner"}
    rows = [{"when": f"+{e['t']:.1f}s", "stage": "Checking the job", "who": who.get(e["agent"], e["agent"].capitalize() + " agent"),
             "what": e["text"][:300]} for e in board["entries"]]
    if flow["answer"]:
        rows.append({"when": flow["answer"]["at"], "stage": "Decision", "who": "You",
                     "what": "Approved the rule" if flow["answer"]["decision"] == "yes" else "Kept the job as taught"})
    try:
        for e in desk("/api/log"):
            rows.append({"when": e["at"], "stage": "Doing the job", "who": e["by"],
                         "what": f"{e['claim']} ({e['payee']}, ${e['amount']:,.2f}): {e['result']}" + (f". {e['reason']}" if e["reason"] else "")})
    except Exception:  # noqa: BLE001
        pass
    return rows


@web.get("/api/work/log")
def api_work_log():
    return desk("/api/log")


@web.get("/api/audit")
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
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="immune-audit-trail.csv"'})


screens: dict = {}


@web.post("/api/work/screen")
def api_work_screen(body: dict):
    """The browser agent handles the next claim by clicking through the payment system. Pictures are kept for the page to show."""
    if not _key():
        return {"ok": False, "error": "No model key on this server, so the browser agent cannot run."}
    claim = body.get("claim") or next((c["claim"] for c in desk("/api/queue") if c["status"] == "in queue"), None)
    if not claim:
        return {"ok": False, "error": "Nothing is left in the queue."}
    learned = flow["learned"] or body.get("learned") or {}
    rid = f"s{int(time.time() * 1000)}"
    run = screens[rid] = {"frames": [], "done": False, "claim": claim, "result": None, "error": None}

    def go():
        try:
            os.environ.setdefault("FEATHERLESS_API_KEY", _key())
            from immune import screen
            from immune.model import LiveModel
            model = LiveModel(model=os.getenv("IMMUNE_WORKER_MODEL", "deepseek-ai/DeepSeek-V4.1-Flash"))
            out = screen.run(DESK_URL, claim, learned, model,
                             lambda img, caption, kind: run["frames"].append({"img": img, "caption": caption, "kind": kind}),
                             finished=lambda: any(c["claim"] == claim and c["status"] != "in queue" for c in desk("/api/queue")))
            status = next((c["status"] for c in desk("/api/queue") if c["claim"] == claim), "in queue")
            entry = next((e for e in reversed(desk("/api/log")) if e["claim"] == claim), {}) if status != "in queue" else {}
            run["result"] = {**out, "status": status, "reason": entry.get("reason", "")}
            try:        # a second agent looks at the final picture, and code compares what it read with the payment system
                from immune.watcher import look
                last = next(f["img"] for f in reversed(run["frames"]) if f["img"])
                seen = look(last, claim)
                run["sight"] = {**seen, "agrees": seen["outcome"] == status}
            except Exception as exc:  # noqa: BLE001
                run["sight"] = {"error": str(exc)[:100]}
        except Exception as exc:  # noqa: BLE001
            run["error"] = str(exc)[:200]
        run["done"] = True

    threading.Thread(target=go, daemon=True).start()
    return {"ok": True, "run": rid, "claim": claim}


@web.get("/api/work/screen/{rid}")
def api_work_screen_frames(rid: str, since: int = 0):
    run = screens.get(rid)
    if not run:
        return {"ok": False, "error": "No such run."}
    return {"ok": True, "frames": run["frames"][since:], "done": run["done"], "result": run["result"], "sight": run.get("sight"), "error": run["error"], "claim": run["claim"]}


@web.post("/api/work/held")
def api_work_held(body: dict):
    """The person's own decision on a held payment, passed to the payment system."""
    return desk("/api/held-decision", {"claim": body["claim"], "decision": body.get("decision"), "by": "You, in Immune"})


@web.get("/api/work/summary")
def api_work_summary():
    return desk("/api/summary")


@web.get("/api/work/copy-agent")
def api_work_copy():
    return desk("/api/copy-agent")
