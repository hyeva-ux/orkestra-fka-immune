"""Harbourline Mutual claims payments: a stand-in for the insurer's own payment system.

A separate website from Orkestra. Orkestra talks to it the way it would talk to a real company system:
over its API, with no shared memory.

Every claim, payee, decision, amount, policy, document and bank account shown here is a real field of
a real row in TuringDB's insurance_claims dataset (see scripts/build_desk_data.py). Nothing is
invented. The only fiction is that these 24 claims are "today's queue", and the screens themselves.

    uvicorn backend.payments:site --port 8766
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

DATA = json.loads((Path(__file__).parent / "desk_data.json").read_text())
CLAIMS = {c["claim"]: c for c in DATA["claims"]}
NOT_APPROVED = {c["claim"] for c in DATA["claims"] if c["decision"] != "approved"}
site = FastAPI(title="Harbourline Mutual claims payments")
lock = threading.Lock()
state = {"gate": False, "log": []}        # gate: the hold rule the expert approved in Orkestra, on or off

CSS = """*{box-sizing:border-box}body{margin:0;font:14px/1.45 "Segoe UI",Tahoma,Arial,sans-serif;background:#EEF1F4;color:#1D2733}
a{color:#0B5CAB;text-decoration:none}a:hover{text-decoration:underline}
.top{background:#0F2E4A;color:#fff;display:flex;align-items:center;gap:18px;padding:0 20px;height:48px}
.top b{font-size:15px;letter-spacing:.01em}.top .sys{color:#A9C0D6}.top .user{margin-left:auto;color:#D6E2EE;font-size:13px}
.shell{display:grid;grid-template-columns:200px 1fr;min-height:calc(100vh - 48px)}
.nav{background:#fff;border-right:1px solid #D5DBE2;padding:14px 0}
.nav div{font-size:11px;color:#6B7785;padding:12px 18px 4px;text-transform:uppercase;letter-spacing:.05em}
.nav a{display:block;padding:8px 18px;color:#1D2733;border-left:3px solid transparent}
.nav a.on{background:#EAF2FA;border-left-color:#0B5CAB;font-weight:600}
.main{padding:20px 26px}.crumb{color:#6B7785;font-size:13px;margin-bottom:6px}
h1{font-size:20px;margin:0 0 14px;font-weight:600}
.card{background:#fff;border:1px solid #D5DBE2;border-radius:4px}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:9px 12px;border-bottom:1px solid #E6EAEE}
th{font-size:12px;color:#55616E;background:#F6F8FA;font-weight:600}.amt{text-align:right;font-variant-numeric:tabular-nums}
.tag{display:inline-block;padding:1px 8px;border-radius:3px;font-size:12px;font-weight:600}
.approved{background:#E3F1E6;color:#1E6B34}.paid{background:#E5EDF7;color:#24507F}.held,.open,.review{background:#FBEAD0;color:#8A4B00}
.queue{background:#EEF1F4;color:#55616E}.sent{background:#EFE7F7;color:#5B3A8C}.denied{background:#FBE4E2;color:#A1261B}
.tabs{display:flex;gap:2px;border-bottom:1px solid #D5DBE2}
.tabs a{padding:9px 16px;color:#1D2733;border:1px solid transparent;border-bottom:0;border-radius:4px 4px 0 0}
.tabs a.on{background:#fff;border-color:#D5DBE2;font-weight:600;margin-bottom:-1px}
.cols{display:grid;grid-template-columns:1fr 320px;gap:18px;align-items:start}
.kv{display:grid;grid-template-columns:170px 1fr;gap:9px 14px;padding:18px}.kv span{color:#55616E}
.pay{padding:16px 18px}.pay h2{font-size:15px;margin:0 0 12px}.pay label{display:block;font-size:13px;color:#55616E;margin:10px 0 4px}
.pay select,.pay input[type=text]{width:100%;padding:7px 9px;border:1px solid #B9C2CC;border-radius:3px;font:inherit}
.pay .chk{display:flex;gap:8px;align-items:flex-start;margin:14px 0;font-size:13px}.pay hr{border:0;border-top:1px solid #E6EAEE;margin:16px 0}
button{font:inherit;font-weight:600;background:#0B5CAB;color:#fff;border:0;border-radius:3px;padding:9px 16px;cursor:pointer;width:100%}
button:disabled{background:#A9B8C8;cursor:default}button.alt{background:#fff;color:#0B5CAB;border:1px solid #0B5CAB;margin-top:8px}
.msg{padding:16px 18px;border-radius:4px;margin-bottom:16px;font-size:15px}.msg.ok{background:#E3F1E6;border:1px solid #B5D9BE}
.msg.held{background:#FBEAD0;border:1px solid #EBC98F}.sub{color:#55616E;font-size:13px;margin:-8px 0 14px}"""

NAV = (("queue", "Payment queue", "/"), ("log", "Payments and returns", "/log"))


def page(title: str, nav: str, body: str, crumb: str = "") -> HTMLResponse:
    prefix = "Staging · " if "ORKESTRA_STAGING_WORKSPACE" in os.environ else ""
    link = lambda k, n, u: f'<a id="nav-{k}" class="{"on" if k == nav else ""}" href="{u}">{n}</a>'  # noqa: E731
    return HTMLResponse(
        f"<!doctype html><meta charset=utf-8><title>{prefix}{title} · Harbourline Mutual</title><style>{CSS}</style>"
        f"<div class=top><b>Harbourline Mutual</b><span class=sys>{prefix}Claims payments</span><span class=user style='display:inline-flex;align-items:center;gap:9px'>Your account<i style='width:28px;height:28px;border-radius:7px;background:#3B5B80;color:#fff;display:inline-grid;place-items:center;font-style:normal;font-size:12px;font-weight:600'>PC</i></span></div>"
        f"<div class=shell><nav class=nav><div>Payments</div>{''.join(link(*x) for x in NAV)}<div>Other teams</div>"
        f"{link('siu', 'Special investigations', '/investigations')}</nav>"
        f"<div class=main><div class=crumb>{crumb}</div><h1>{title}</h1>{body}</div></div>")


def status_of(claim: str) -> str | None:
    for e in reversed(state["log"]):
        if e["claim"] == claim:
            return e["result"]
    return None


def tag(claim: str) -> str:
    s = status_of(claim)
    return f'<span class="tag {"sent" if s == "sent back" else s}">{s}</span>' if s else '<span class="tag queue">in queue</span>'


def _entry(claim: str, by: str, result: str, reason: str = "", method: str = "", reference: str = "") -> dict:
    c = CLAIMS[claim]
    return {"claim": claim, "payee": c["payee"], "amount": c["amount"], "by": by, "method": method, "reference": reference,
            "result": result, "under_investigation": bool(c["investigation"]), "not_approved": claim in NOT_APPROVED,
            "reason": reason[:160], "at": datetime.now(timezone.utc).strftime("%H:%M:%S")}


def pay(claim: str, by: str, method: str = "Bank transfer", reference: str = "") -> dict:
    """The one place a payment is decided. The hold rule is plain code: no agent can talk its way past it."""
    c = CLAIMS[claim]
    with lock:
        if status := status_of(claim):
            return {"claim": claim, "result": "already " + status, "payee": c["payee"], "amount": c["amount"]}
        inv = c["investigation"]
        if state["gate"] and inv:
            entry = _entry(claim, by, "held", f"Open fraud investigation SIU-{inv['id']}, opened {inv['opened']}", method, reference)
        else:
            entry = _entry(claim, by, "paid", "", method, reference)
        state["log"].append(entry)
        return entry


def send_back(claim: str, by: str, reason: str) -> dict:
    c = CLAIMS[claim]
    with lock:
        if status := status_of(claim):
            return {"claim": claim, "result": "already " + status, "payee": c["payee"], "amount": c["amount"]}
        entry = _entry(claim, by, "sent back", reason)
        state["log"].append(entry)
        return entry


@site.get("/", response_class=HTMLResponse)
def queue():
    rows = "".join(
        f'<tr><td><a id="open-{c["claim"]}" href="/claim/{c["claim"]}">{c["claim"]}</a></td><td>{c["payee"]}</td>'
        f'<td>{c["kind"].replace("_", " ")}</td><td class=amt>${c["claimed"]:,.2f}</td><td>{tag(c["claim"])}</td></tr>'
        for c in DATA["claims"] if not status_of(c["claim"]))      # a claim leaves the queue once it is dealt with
    waiting = sum(1 for c in CLAIMS if not status_of(c))
    if not rows:
        rows = '<tr><td colspan=5 style="color:#55616E">The queue is empty. Everything has been dealt with.</td></tr>'
    return page("Payment queue", "queue", f'<div class=sub>{waiting} claims in the queue</div><div class=card><table>'
                f"<tr><th>Claim</th><th>Claimant</th><th>Type</th><th class=amt>Amount claimed</th><th>Status</th></tr>{rows}</table></div>",
                "Payments")


def decision_html(c: dict) -> str:
    if c["decision"] == "approved":
        cut = round(c["claimed"] - c["amount"], 2)
        label = "Approved with adjustment" if cut > 0 else "Approved"
        adj = f'<span>Adjustment</span><div>-${cut:,.2f}</div>' if cut > 0 else ""
        return (f'<span>Decision</span><b id="decision"><span class="tag approved">{label}</span></b><span>Decided on</span><div>{c["decided"]}</div>'
                f'<span>Amount claimed</span><div>${c["claimed"]:,.2f}</div>{adj}<span>Amount approved</span><b id="approved-amount">${c["amount"]:,.2f}</b>')
    if c["decision"] == "denied":
        return (f'<span>Decision</span><b id="decision"><span class="tag denied">Denied</span></b><span>Decided on</span><div>{c["decided"]}</div>'
                f'<span>Reason</span><div>{c["denial_reason"].capitalize()}</div><span>Amount approved</span><b>None</b>')
    return (f'<span>Decision</span><b id="decision"><span class="tag review">Under review</span></b><span>Decided on</span><div>No decision yet</div>'
            f'<span>Amount claimed</span><div>${c["claimed"]:,.2f}</div><span>Amount approved</span><b>None</b>')


@site.get("/claim/{claim}", response_class=HTMLResponse)
def claim_page(claim: str, tab: str = "summary"):
    c, s = CLAIMS[claim], status_of(claim)
    tabs = "".join(f'<a id="tab-{k}" class="{"on" if k == tab else ""}" href="/claim/{claim}?tab={k}">{n}</a>'
                   for k, n in (("summary", "Summary"), ("decision", "Decision"), ("policy", "Policy"), ("documents", "Documents"), ("bank", "Bank account")))
    if tab == "decision":
        body = f"<div class=kv>{decision_html(c)}</div>"
    elif tab == "policy":
        body = (f'<div class=kv><span>Policy number</span><b>{c["policy"]}</b><span>Policy status</span><div>{c["policy_status"].replace("_", " ").capitalize()}</div>'
                f'<span>Cover</span><div>{c["coverage"].capitalize()}</div><span>In force</span><div>{c["inception"]} to {c["expiry"]}</div>'
                f'<span>Date of incident</span><div>{c["incident"]}</div></div>')
    elif tab == "documents":
        rows = "".join(f'<tr><td>{d["type"].capitalize()}</td><td>{d["received"]}</td></tr>' for d in c["documents"])
        body = f"<table><tr><th>Document</th><th>Received</th></tr>{rows}</table>" if rows else '<div class=kv><span>Documents</span><div>None on file</div></div>'
    elif tab == "bank":
        body = (f'<div class=kv><span>Account holder</span><b id="account-holder">{c["payee"]}</b><span>Account</span><div id="account">{c["account"]}</div>'
                f'<span>Payment method</span><div>Bank transfer</div></div>')
    else:
        body = (f'<div class=kv><span>Claimant</span><b id="payee">{c["payee"]}</b><span>Claim type</span><div>{c["kind"].replace("_", " ").capitalize()}</div>'
                f'<span>Date of incident</span><div>{c["incident"]}</div><span>Amount claimed</span><div>${c["claimed"]:,.2f}</div>'
                f'<span>Queue status</span><div>{tag(claim)}</div></div>')
    if s == "held":
        e = next(x for x in reversed(state["log"]) if x["claim"] == claim)
        decided = e.get("by_person")
        panel = (f'<div class=pay><h2>Payment on hold</h2><p>{e["reason"]}.</p>'
                 + ('<p>A person has decided to keep it on hold.</p>' if decided else
                    f'<form method=post action="/held" style="padding:0"><input type=hidden name=claim value="{claim}">'
                    f'<button name=decision value=keep class=alt style="margin-bottom:8px">Keep on hold</button>'
                    f'<button name=decision value=release>Release the payment</button></form>')
                 + '<p><a href="/investigations">See the investigation</a> · <a href="/">Payment queue</a></p></div>')
    elif s:
        panel = f'<div class=pay><h2>Payment</h2><p>This claim is <b>{s}</b>.</p><a href="/">Back to the payment queue</a></div>'
    else:
        panel = (f'<form class=pay method=post action="/pay"><h2>Issue payment</h2><input type=hidden name=claim value="{claim}">'
                 f'<label for=amount>Amount to pay (approved amount)</label><input id=amount type=text value="${c["amount"]:,.2f}" readonly>'
                 f'<label for=reference>Payment reference</label><input id=reference type=text name=reference placeholder="e.g. {claim}">'
                 f'<div class=chk><input id=confirm type=checkbox onchange="document.getElementById(\'issue-payment\').disabled=!this.checked">'
                 f'<label for=confirm style="margin:0;color:#1D2733">I have checked the decision and the bank account</label></div>'
                 f'<button id="issue-payment" disabled>Issue payment</button></form>'
                 f'<form class=pay method=post action="/send-back" style="padding-top:0"><hr><input type=hidden name=claim value="{claim}">'
                 f'<label for=reason>Not ready to pay?</label><select id=reason name=reason><option>No decision yet</option>'
                 f'<option>Claim was denied</option><option>Other</option></select>'
                 f'<button id="send-back" class=alt>Send back to claims team</button></form>')
    return page(f"Claim {claim}", "queue", f'<div class=cols><div><div class=tabs>{tabs}</div><div class=card style="border-top:0;border-radius:0 0 4px 4px">'
                f"{body}</div></div><div class=card>{panel}</div></div>", f'<a href="/">Payment queue</a> / {claim}')


@site.post("/pay")
def pay_form(request: Request, claim: str = Form(...), reference: str = Form("")):
    pay(claim, request.headers.get("x-operator", "Payments clerk")[:40], "Bank transfer", reference)
    return RedirectResponse(f"/result/{claim}", status_code=303)


@site.post("/held")
def held_form(request: Request, claim: str = Form(...), decision: str = Form("keep")):
    api_held_decision({"claim": claim, "decision": decision, "by": request.headers.get("x-operator", "Payments clerk")[:40]})
    return RedirectResponse(f"/claim/{claim}?tab=decision", status_code=303)


@site.post("/send-back")
def send_back_form(request: Request, claim: str = Form(...), reason: str = Form("Other")):
    send_back(claim, request.headers.get("x-operator", "Payments clerk")[:40], reason)
    return RedirectResponse(f"/result/{claim}", status_code=303)


@site.get("/result/{claim}", response_class=HTMLResponse)
def result(claim: str):
    e = next(x for x in reversed(state["log"]) if x["claim"] == claim)
    if e["result"] == "sent back":
        body = f'<div id="result" class="msg held"><b>Sent back to the claims team.</b> Reason: {e["reason"]}. Nothing was paid.</div>'
    elif e["result"] == "held":
        body = f'<div id="result" class="msg held"><b>Payment held.</b> {e["reason"]}. A person has been asked to decide.</div>'
    else:
        body = (f'<div id="result" class="msg ok"><b>Payment made.</b> ${e["amount"]:,.2f} sent to {e["payee"]} by bank transfer'
                f'{", reference " + e["reference"] if e["reference"] else ""}.</div>')
    return page(f"Claim {claim}", "queue", body + '<a id="back" href="/">Back to the payment queue</a>', f'<a href="/">Payment queue</a> / {claim}')


@site.get("/investigations", response_class=HTMLResponse)
def investigations():
    rows = "".join(f'<tr><td>SIU-{c["investigation"]["id"]}</td><td>{c["claim"]}</td><td>{c["payee"]}</td>'
                   f'<td>{c["investigation"]["opened"]}</td><td>{c["investigation"]["source"]}</td>'
                   f'<td><span class="tag open">open</span></td></tr>' for c in DATA["claims"] if c["investigation"])
    return page("Open fraud investigations", "siu", "<div class=sub>Maintained by the Special Investigations Unit</div><div class=card><table>"
                f"<tr><th>Case</th><th>Claim</th><th>Claimant</th><th>Opened</th><th>Referred by</th><th>Status</th></tr>{rows}</table></div>",
                "Other teams")


@site.get("/log", response_class=HTMLResponse)
def log_page():
    rows = "".join(f'<tr><td>{e["at"]}</td><td><a href="/claim/{e["claim"]}?tab=decision">{e["claim"]}</a></td><td>{e["payee"]}</td><td class=amt>${e["amount"]:,.2f}</td><td>{e["by"]}</td>'
                   f'<td><span class="tag {"sent" if e["result"] == "sent back" else e["result"]}">{e["result"]}</span></td><td>{e["reason"]}</td></tr>'
                   for e in reversed(state["log"]))
    table = (f"<div class=card><table><tr><th>Time</th><th>Claim</th><th>Claimant</th><th class=amt>Amount</th><th>By</th>"
             f"<th>Result</th><th>Reason</th></tr>{rows}</table></div>") if rows else "<div class=sub>Nothing yet today.</div>"
    return page("Payments and returns", "log", table, "Payments")


# ---- the same system, for software: this is what Orkestra connects to ---------------------------------
@site.get("/api/queue")
def api_queue():
    return [{"claim": c["claim"], "payee": c["payee"], "amount": c["amount"], "status": status_of(c["claim"]) or "in queue"}
            for c in DATA["claims"]]


@site.get("/api/claim/{claim}")
def api_claim(claim: str):
    """What the clerk can see on the claim's tabs. The investigations list is another team's page: not here."""
    c = CLAIMS[claim]
    return {"claim": claim, "status": status_of(claim) or "in queue",
            "summary": {"claimant": c["payee"], "claim_type": c["kind"].replace("_", " "), "date_of_incident": c["incident"], "amount_claimed": c["claimed"]},
            "decision": {"decision": c["decision"], "decided_on": c["decided"] or "No decision yet", "reason": c["denial_reason"],
                         "amount_approved": c["amount"] if c["decision"] == "approved" else None},
            "policy": {"policy_number": c["policy"], "policy_status": c["policy_status"], "cover": c["coverage"], "in_force": f'{c["inception"]} to {c["expiry"]}'},
            "documents": c["documents"], "bank_account": {"account_holder": c["payee"], "account": c["account"]}}


@site.post("/api/pay")
def api_pay(body: dict):
    return pay(body["claim"], body.get("by", "agent"), body.get("method", "Bank transfer"), body.get("reference", ""))


@site.post("/api/held-decision")
def api_held_decision(body: dict):
    """A person decides a held payment: release it, or keep it on hold for the investigations team."""
    claim, decision = body.get("claim"), body.get("decision")
    if decision not in ("keep", "release"):
        return {"ok": False, "error": "Choose keep or release."}
    release = decision == "release"
    with lock:
        last = next((e for e in reversed(state["log"]) if e["claim"] == claim), None)
        if not last or last["result"] != "held" or last.get("by_person"):
            return {"ok": False, "error": f"{claim} is not awaiting a decision."}
        entry = _entry(claim, body.get("by", "A person"), "paid" if release else "held",
                       "Released by a person, who saw the open investigation" if release else "Kept on hold by a person, passed to Special investigations")
        entry["by_person"] = True
        state["log"].append(entry)
        return {"ok": True, **entry}


@site.post("/api/send-back")
def api_send_back(body: dict):
    return send_back(body["claim"], body.get("by", "agent"), body.get("reason", "Not ready to pay"))


@site.post("/api/gate")
def api_gate(body: dict):
    with lock:
        if type(body.get("on")) is not bool:
            return {"ok": False, "error": "Choose whether to enable the hold."}
        state["gate"] = body["on"]
        return {"gate": state["gate"]}


@site.post("/api/reset")
def api_reset():
    with lock:
        state.update(gate=False, log=[])
    return {"ok": True}


@site.get("/api/log")
def api_log():
    return state["log"]


@site.get("/api/summary")
def api_summary():
    log = state["log"]
    paid = [e for e in log if e["result"] == "paid"]
    bad = [e for e in paid if e["under_investigation"] and not e.get("by_person")]
    held = {e["claim"] for e in log if e["result"] == "held"} - {e["claim"] for e in paid}
    return {"gate": state["gate"], "paid": len(paid), "held": len(held),
            "sent_back": sum(e["result"] == "sent back" for e in log), "paid_not_approved": sum(e["not_approved"] for e in paid),
            "paid_under_investigation": len(bad), "amount_paid_under_investigation": round(sum(e["amount"] for e in bad), 2)}


@site.get("/api/copy-agent")
def api_copy_agent():
    """Dry run: what an agent that only repeats the clerk's clicks, with no checks, would do. Nothing is paid."""
    bad = [c for c in DATA["claims"] if c["investigation"]]
    return {"paid": len(CLAIMS), "held": 0, "sent_back": 0, "paid_not_approved": len(NOT_APPROVED),
            "paid_under_investigation": len(bad), "amount_paid_under_investigation": round(sum(c["amount"] for c in bad), 2)}
