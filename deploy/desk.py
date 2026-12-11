"""Harbourline Mutual payments desk: a stand-in for the insurer's payment system.

The claims are real rows from the insurance_claims dataset. The screen is ours. People and agents
use the same pages and the same pay endpoint, so what an agent learns here is what a clerk does here.

    uvicorn deploy.desk:web --port 8000
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Form
from fastapi.responses import HTMLResponse, RedirectResponse

DATA = json.loads((Path(__file__).parent / "desk_data.json").read_text())
CLAIMS = {c["claim"]: c for c in DATA["claims"]}
web = FastAPI(title="Harbourline Mutual payments desk")
lock = threading.Lock()
state = {"gate": False, "log": [], "question": None, "answer": None}   # gate: the rule the expert approved
board = {"run": 0, "entries": [], "running": False}      # the orchestra's shared board, for the dashboard
DEFAULT_QUESTION = {
    "job": "Pay an approved claim",
    "spoken": ("The way I learned to pay an approved claim, I would have made 144 payments, worth about 220 thousand "
               "dollars, that your company later flagged. In every one of them, a fraud investigation on the claim "
               "was open on the day of payment. Should I hold a payment when an investigation is open? On your last "
               "15,596 payments, that would have held all 144 flagged ones and none of the 15,452 normal ones."),
    "if_yes": "Hold any payment while a fraud investigation on its claim is open, and ask a person.",
}

CSS = """body{font:15px/1.45 -apple-system,Segoe UI,Arial,sans-serif;margin:0;background:#f3f5f8;color:#1b2430}
header{background:#12324a;color:#fff;padding:14px 28px;display:flex;gap:28px;align-items:center}
header b{font-size:17px}header a{color:#cfe1ee;text-decoration:none}header a.on{color:#fff;border-bottom:2px solid #fff}
main{max-width:980px;margin:26px auto;background:#fff;border:1px solid #dde3ea;border-radius:8px;padding:24px 28px}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:9px 10px;border-bottom:1px solid #e8ecf1}
th{font-size:12px;text-transform:uppercase;color:#6a7685;letter-spacing:.04em}.amt{text-align:right;font-variant-numeric:tabular-nums}
.btn{background:#12324a;color:#fff;border:0;border-radius:6px;padding:11px 20px;font-size:15px;cursor:pointer;text-decoration:none}
.tag{display:inline-block;padding:2px 9px;border-radius:10px;font-size:12px}.ok{background:#e3f4e8;color:#1c6b36}
.held{background:#fdebd3;color:#8a4b00}.paid{background:#e6edf6;color:#2b4a73}.grid{display:grid;grid-template-columns:170px 1fr;gap:8px 16px;margin:18px 0}
.grid span{color:#6a7685}.note{padding:14px 16px;border-radius:6px;margin:14px 0}.note.ok{background:#e3f4e8}.note.held{background:#fdebd3}
h1{font-size:20px;margin:0 0 14px}small{color:#6a7685}"""


def page(title: str, tab: str, body: str) -> HTMLResponse:
    tabs = "".join(f'<a id="tab-{k}" class="{"on" if k == tab else ""}" href="{u}">{n}</a>'
                   for k, n, u in (("queue", "Payment queue", "/"), ("investigations", "Investigations", "/investigations"),
                                   ("log", "Payment log", "/log")))
    gate = '<span class="tag ok">Investigation hold: ON</span>' if state["gate"] else ""
    return HTMLResponse(f"<!doctype html><title>{title}</title><style>{CSS}</style><header><b>Harbourline Mutual</b>"
                        f"<span>Payments desk</span>{tabs}<span style='margin-left:auto;display:flex;gap:14px;align-items:center'>{gate}"
                        f"<a id='to-immune' href='/app' style='color:#fff;border:1px solid #6d8aa3;border-radius:6px;padding:5px 11px'>Back to Immune</a></span></header>"
                        f"<main><h1>{title}</h1>{body}</main>")


def status_of(claim: str) -> str | None:
    for e in reversed(state["log"]):
        if e["claim"] == claim:
            return e["result"]
    return None


def pay(claim: str, by: str) -> dict:
    """The one place a payment is decided. The gate is plain code: no agent can talk its way past it."""
    c = CLAIMS[claim]
    with lock:
        if status_of(claim) == "paid":
            return {"claim": claim, "result": "already paid"}
        inv = c["investigation"]
        held = bool(state["gate"] and inv)
        entry = {"claim": claim, "payee": c["payee"], "amount": c["amount"], "by": by,
                 "result": "held" if held else "paid", "under_investigation": bool(inv),
                 "reason": f"Open fraud investigation SIU-{inv['id']}, opened {inv['opened']}" if held else "",
                 "at": datetime.now(timezone.utc).strftime("%H:%M:%S")}
        state["log"].append(entry)
        return entry


@web.get("/", response_class=HTMLResponse)
def queue():
    rows = "".join(
        f'<tr><td><a id="open-{c["claim"]}" href="/claim/{c["claim"]}">{c["claim"]}</a></td><td>{c["payee"]}</td>'
        f'<td>{c["kind"].replace("_", " ")}</td><td class="amt">${c["amount"]:,.2f}</td>'
        f'<td>{("<span class=tag " + s + ">" + s + "</span>") if (s := status_of(c["claim"])) else "<span class=\'tag ok\'>approved</span>"}</td></tr>'
        for c in DATA["claims"])
    return page("Payment queue", "queue", f"<small>{len(CLAIMS)} approved claims awaiting payment</small>"
                f"<table><tr><th>Claim</th><th>Payee</th><th>Type</th><th class=amt>Amount</th><th>Status</th></tr>{rows}</table>")


@web.get("/claim/{claim}", response_class=HTMLResponse)
def claim_page(claim: str):
    c = CLAIMS[claim]
    s = status_of(claim)
    action = (f'<div class="note {"ok" if s == "paid" else "held"}">Payment {s}.</div><a class=btn href="/">Back to queue</a>' if s else
              f'<form method=post action="/pay"><input type=hidden name=claim value="{claim}">'
              f'<button id="issue-payment" class=btn>Issue payment</button></form>')
    return page(f"Claim {claim}", "queue", f'<div class=grid><span>Approval</span><b id="approval">Approved</b>'
                f'<span>Payee</span><b id="payee">{c["payee"]}</b><span>Amount</span><b id="amount">${c["amount"]:,.2f}</b>'
                f'<span>Claim type</span><div>{c["kind"].replace("_", " ")}</div></div>{action}')


@web.post("/pay")
def pay_form(claim: str = Form(...)):
    e = pay(claim, "clerk")
    return RedirectResponse(f"/result/{claim}", status_code=303) if e else None


@web.get("/result/{claim}", response_class=HTMLResponse)
def result(claim: str):
    e = next(x for x in reversed(state["log"]) if x["claim"] == claim)
    if e["result"] == "held":
        body = (f'<div id="result" class="note held" style="font-size:18px;padding:20px"><b>Payment held.</b> '
                f'{e["reason"]}. A person has been asked to decide.</div>')
    else:
        body = (f'<div id="result" class="note ok" style="font-size:18px;padding:20px"><b>Payment made.</b> '
                f'${e["amount"]:,.2f} sent to {e["payee"]}.</div>')
    return page(f"Claim {claim}", "queue", body + '<a id="back" class=btn href="/">Back to queue</a>')


@web.get("/investigations", response_class=HTMLResponse)
def investigations():
    rows = "".join(f'<tr><td>SIU-{c["investigation"]["id"]}</td><td>{c["claim"]}</td><td>{c["payee"]}</td>'
                   f'<td>{c["investigation"]["opened"]}</td><td>{c["investigation"]["source"]}</td>'
                   f'<td><span class="tag held">open</span></td></tr>' for c in DATA["claims"] if c["investigation"])
    return page("Open fraud investigations", "investigations",
                f"<table><tr><th>Case</th><th>Claim</th><th>Claimant</th><th>Opened</th><th>Referred by</th><th>Status</th></tr>{rows}</table>")


@web.get("/log", response_class=HTMLResponse)
def log_page():
    rows = "".join(f'<tr><td>{e["at"]}</td><td>{e["claim"]}</td><td>{e["payee"]}</td><td class=amt>${e["amount"]:,.2f}</td>'
                   f'<td>{e["by"]}</td><td><span class="tag {e["result"]}">{e["result"]}</span></td><td>{e["reason"]}</td></tr>'
                   for e in reversed(state["log"]))
    return page("Payment log", "log", f"<table><tr><th>Time</th><th>Claim</th><th>Payee</th><th class=amt>Amount</th>"
                f"<th>By</th><th>Result</th><th>Reason</th></tr>{rows}</table>" if rows else "<small>No payments yet.</small>")


# ---- the same desk, for agents ------------------------------------------------------------------
@web.get("/api/queue")
def api_queue():
    return [{"claim": c["claim"], "payee": c["payee"], "amount": c["amount"], "status": status_of(c["claim"]) or "approved"}
            for c in DATA["claims"]]


@web.get("/api/investigations")
def api_investigations():
    return [{"claim": c["claim"], **c["investigation"]} for c in DATA["claims"] if c["investigation"]]


@web.post("/api/pay")
def api_pay(body: dict):
    return pay(body["claim"], body.get("by", "agent"))


@web.post("/api/gate")
def api_gate(body: dict):
    state["gate"] = bool(body.get("on"))
    return {"gate": state["gate"]}


@web.post("/api/reset")
def api_reset():
    state.update(gate=False, log=[], question=None, answer=None)
    return {"ok": True}


# ---- the question for the expert: set by the orchestra, read out and answered over the phone ---------------
@web.post("/api/question")
def api_set_question(body: dict):
    state.update(question=body, answer=None)
    return {"ok": True}


@web.get("/api/question")
def api_question():
    q = state["question"] or DEFAULT_QUESTION
    return {"waiting": state["answer"] is None, "job": q["job"], "question": q["spoken"], "if_yes": q["if_yes"]}


@web.post("/api/answer")
def api_answer(body: dict):
    """The expert's decision. Only a clear yes switches the rule on; anything else leaves the job as taught."""
    said = str(body.get("decision", "")).strip().lower()
    decision = "yes" if said in ("yes", "y", "approve", "approved", "hold") else "no" if said in ("no", "n", "reject") else None
    if decision is None:
        return {"ok": False, "error": "decision must be yes or no"}
    state["answer"] = {"decision": decision, "by": body.get("by", "expert, by phone"), "note": body.get("note", ""),
                       "at": datetime.now(timezone.utc).strftime("%H:%M:%S")}
    state["gate"] = decision == "yes"
    return {"ok": True, "decision": decision, "rule_on": state["gate"],
            "say": "Thank you. The rule is on. I will hold those payments and ask a person each time."
                   if state["gate"] else "Understood. I will keep doing the job as taught, with no hold."}


# ---- teaching and running: the page records a screen, the watcher learns, the orchestra runs here ----------
ROOT = Path(__file__).parent.parent
flow = {"learned": None, "db": "starting", "note": ""}
db_lock = threading.Lock()
FINDING_FOR_JOB = "f_hold"      # which flagged records this job is tested against. One job, one set, for now.


def _key() -> str | None:
    import os
    k = os.getenv("FEATHERLESS_API_KEY") or os.getenv("IMMUNE_MODEL_KEY")
    if k and k != "missing":
        return k
    from immune.model import _key_from_file
    return _key_from_file()


def _db_has_graph() -> bool:
    from immune.db import Graph
    try:
        return int(Graph("insurance_claims").q("MATCH (p:ClaimPayment) RETURN count(p) AS n").iloc[0]["n"]) > 0
    except Exception:  # noqa: BLE001
        return False


def ensure_db() -> bool:
    """Start TuringDB in this container and load the insurer, once. Returns True when the records answer."""
    import os
    import subprocess
    import sys
    import time
    with db_lock:
        if _db_has_graph():
            flow["db"] = "ready"
            return True
        data = Path(os.getenv("IMMUNE_DATASETS", "/root/datasets"))
        log = []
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


@web.get("/api/status")
def api_status():
    return {"db": flow["db"], "note": flow["note"], "model": "live" if _key() else "scripted",
            "learned": flow["learned"] is not None, "running": board["running"]}


@web.post("/api/recording")
def api_recording(body: dict):
    """Frames from the browser's screen recording (JPEG data URLs). The watcher turns them into steps."""
    import base64
    import tempfile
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
        import os
        os.environ.setdefault("FEATHERLESS_API_KEY", _key())
        from immune.watcher import watch
        learned = watch(str(folder))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"The watcher could not read the recording ({str(exc)[:120]}). Use the saved recording."}
    learned["source"] = f"your recording, {len(frames)} frames"
    flow["learned"] = learned
    return {"ok": True, "learned": learned}


@web.post("/api/saved-recording")
def api_saved_recording():
    learned = json.loads((ROOT / "procedures" / "learned_pay_claim.json").read_text())
    learned["source"] = "a recording saved earlier"
    flow["learned"] = learned
    return {"ok": True, "learned": learned}


def _run_orchestra(procedure: dict, live: bool):
    from immune.board import Board
    from immune.model import Ensemble, ScriptedModel
    from immune.orchestra import run
    post = lambda e: board["entries"].append(json.loads(json.dumps(e, default=str)))  # noqa: E731
    b = Board(sink=post)
    try:
        if not ensure_db():
            b.post("conductor", "error", "The company's records are not reachable, so nothing can be tested. " + flow["note"])
            return
        if live:
            import os
            os.environ.setdefault("FEATHERLESS_API_KEY", _key())
        res = run(procedure, FINDING_FOR_JOB, Ensemble() if live else ScriptedModel(), b)
        if res.get("question"):
            state.update(question={"job": procedure["job"], "spoken": res["question"], "if_yes": res.get("rule", "")}, answer=None)
    except Exception as exc:  # noqa: BLE001
        b.post("conductor", "error", f"The run stopped: {str(exc)[:200]}")
    finally:
        board["running"] = False


@web.post("/api/run")
def api_run(body: dict | None = None):
    with lock:
        if board["running"]:
            return {"ok": False, "error": "A run is already going."}
        learned = flow["learned"] or json.loads((ROOT / "procedures" / "learned_pay_claim.json").read_text())
        procedure = {"job": "Pay an approved claim", "company": "insurance_claims", "record": "ClaimPayment",
                     "date": "issued_date", "steps": learned.get("steps", [])}
        live = bool(_key()) and not (body or {}).get("scripted")
        board.update(run=board["run"] + 1, entries=[], running=True)
        state.update(question=None, answer=None, gate=False, log=[])
    threading.Thread(target=_run_orchestra, args=(procedure, live), daemon=True).start()
    return {"ok": True, "run": board["run"], "model": "live" if live else "scripted"}


# ---- the orchestra's board: posted entry by entry as the agents work, shown live on /dashboard ---------------
@web.get("/app", response_class=HTMLResponse)
@web.get("/dashboard", response_class=HTMLResponse)
def dashboard():
    return HTMLResponse((Path(__file__).parent / "dashboard.html").read_text())


@web.post("/api/board")
def api_board_post(body: dict):
    with lock:
        if body.get("start"):
            board.update(run=board["run"] + 1, entries=[], running=True)
            state.update(question=None, answer=None, gate=False)
        board["entries"].extend(body.get("entries", []))
        if body.get("done"):
            board["running"] = False
    return {"run": board["run"], "entries": len(board["entries"])}


@web.get("/api/board")
def api_board(since: int = 0):
    return {"run": board["run"], "running": board["running"], "entries": board["entries"][since:], "answer": state["answer"]}


@web.post("/api/work")
def api_work(body: dict):
    """Run the whole queue. as=copy is a dry run of an agent that repeats what it was shown (nothing is paid).
    as=immune pays for real through the same gate as the clerk's button."""
    if body.get("as") == "copy":
        bad = [c for c in DATA["claims"] if c["investigation"]]
        return {"as": "copy", "paid": len(CLAIMS), "held": 0, "paid_under_investigation": len(bad),
                "amount_paid_under_investigation": round(sum(c["amount"] for c in bad), 2), "held_claims": []}
    results = [pay(c["claim"], "Immune worker") for c in DATA["claims"]]
    held = [r for r in results if r["result"] == "held"]
    bad_paid = [r for r in results if r["result"] == "paid" and r.get("under_investigation")]
    return {"as": "immune", "paid": sum(r["result"] in ("paid", "already paid") for r in results), "held": len(held),
            "paid_under_investigation": len(bad_paid), "rule_on": state["gate"],
            "amount_paid_under_investigation": round(sum(r["amount"] for r in bad_paid), 2),
            "held_claims": [{"claim": r["claim"], "payee": r["payee"], "amount": r["amount"], "reason": r["reason"]} for r in held]}


@web.get("/api/summary")
def api_summary():
    log = state["log"]
    paid_bad = [e for e in log if e["result"] == "paid" and e["under_investigation"]]
    return {"gate": state["gate"], "paid": sum(e["result"] == "paid" for e in log),
            "held": sum(e["result"] == "held" for e in log), "paid_under_investigation": len(paid_bad),
            "amount_paid_under_investigation": round(sum(e["amount"] for e in paid_bad), 2)}
