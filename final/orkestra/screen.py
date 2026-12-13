"""An agent that does the job in a real browser: it reads the page, clicks, types and submits, one action at a time.

The agent sees the page as a person would find it: the visible text and the things that can be clicked or filled in.
It replies with one action as data. Code checks the action is possible, performs it, and takes a picture.
What finally happened to the claim is read back from the payment system, never taken from the agent's word.
"""
from __future__ import annotations

import base64
import re
import time

ROLE = (
    "You operate a company's web application through a browser, doing a job exactly the way an expert showed you. "
    "You get: steps_the_expert_took, rules_the_expert_said, the claim to handle, what you have done so far, and the "
    "current page (its visible text and a numbered list of things you can click or fill in).\n"
    "Reply with ONE next action as JSON: {\"action\": \"click\" | \"type\" | \"select\" | \"done\", \"id\": the number of "
    "the thing on the page, \"text\": what to type or which option to choose, \"why\": one short plain sentence}.\n"
    "Look where the expert looked before deciding: open the same tabs. Decide by the expert's rules: pay only when "
    "the rules say so, otherwise send the claim back with the reason that fits. Tick a confirmation box only after "
    "you have really checked what it says. Use action done as soon as the page shows the claim was paid, held or "
    "sent back. Never do anything the expert did not show.")
LOOK = """() => {
  let n = 0; const out = [];
  document.querySelectorAll('[data-iid]').forEach(e => e.removeAttribute('data-iid'));
  document.querySelectorAll('a,button,input,select,textarea').forEach(el => {
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || el.type === 'hidden') return;
    el.setAttribute('data-iid', ++n);
    const lab = (el.labels && el.labels[0] ? el.labels[0].innerText : '') || el.getAttribute('aria-label') || el.placeholder || '';
    const here = el.tagName === 'A' && el.href === location.href;
    const item = {id: n, kind: el.tagName.toLowerCase() + (el.type && el.tagName === 'INPUT' ? ':' + el.type : ''),
                  label: ((el.innerText || '').trim() || lab || el.value || '').slice(0, 70)};
    if (el.tagName === 'SELECT') { item.value = el.options[el.selectedIndex] ? el.options[el.selectedIndex].text : ''; item.options = [...el.options].map(o => o.text); }
    else if (el.type === 'checkbox') item.value = el.checked ? 'ticked' : 'not ticked';
    else if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') item.value = el.value;
    if (el.disabled || el.readOnly) item.locked = true;
    if (here) item.here = true;
    if (el.tagName === 'A') item.path = el.pathname;
    if (el.tagName === 'BUTTON' && el.form) {
      item.submit = el.form.getAttribute('action');
      item.claim = el.form.elements.namedItem('claim')?.value;
    }
    out.push(item);
  });
  const main = document.querySelector('main') || document.body;
  return {page: document.title, address: location.pathname + location.search, text: main.innerText.replace(/\\n{2,}/g, '\\n').slice(0, 1400), things: out};
}"""
MARK = """(id) => { document.querySelectorAll('[data-mark]').forEach(e => { e.style.outline = ''; e.style.boxShadow = ''; e.removeAttribute('data-mark'); });
  const el = document.querySelector('[data-iid="' + id + '"]'); if (!el) return false; el.setAttribute('data-mark', '1');
  el.scrollIntoView({block: 'center'}); el.style.outline = '3px solid #2456E6'; el.style.outlineOffset = '3px'; el.style.boxShadow = '0 0 0 8px rgba(36,86,230,.18)'; return true; }"""


_SKIP = {"the", "to", "a", "an", "of", "and", "i", "have", "it"}


def _words(text: str) -> list[str]:
    return [w.rstrip("s") for w in re.findall(r"[a-z]+", text.lower()) if w not in _SKIP]


def _mentions(step: str, label: str) -> bool:
    """True when the label's words appear in the step, in the same order."""
    want, have = _words(label), iter(_words(step))
    return bool(want) and all(w in have for w in want)


def looked_first(steps: list[str], things: list[dict], button: str, opened: set[str]) -> list[str]:
    """What the expert opened before pressing this button, that the agent has not opened yet.

    Read from the expert's own steps: every link on this page that the steps mention between the previous button
    press and this one. The agent may not press the button until it has opened them too."""
    buttons = [t["label"] for t in things if t["kind"].startswith("button") and t["label"]]
    links = [t["label"] for t in things if t["kind"] == "a" and t["label"]]
    hit = next((i for i, st in enumerate(steps) if _mentions(st, button)), None)
    if hit is None:
        return []
    start = max([i for i, st in enumerate(steps[:hit]) if any(_mentions(st, b) for b in buttons)] or [-1]) + 1
    need = [lab for lab in links if any(_mentions(st, lab) for st in steps[start:hit + 1])]
    return [lab for lab in need if lab.lower() not in opened]


def _shot(page) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(page.screenshot(type="jpeg", quality=55)).decode()


def check_target(target: dict, claim: str, address: str):
    """Limit the worker to its claim and the two clerk actions. Held decisions belong to a person."""
    path = f"/claim/{claim}"
    if target["kind"] == "a" and target.get("path") not in ("/", path):
        raise ValueError(f"Only open the assigned claim {claim}")
    if target["kind"] == "button" and (
        address.partition("?")[0] != path or target.get("claim") != claim
        or target.get("submit") not in ("/pay", "/send-back")
    ):
        raise ValueError("This is not an available action for the assigned claim")


class Stopped(Exception):
    """A cancelled run or uncertain desk submission must not be retried by the model."""


def run(base: str, claim: str, learned: dict, model, on_frame, max_actions: int = 18, operator: str = "Orkestra browser agent",
        *, submit, active, http_credentials=None, approved_actions=None) -> dict:
    """Handle one claim in the browser. `on_frame(picture, caption, kind)` is called after every look and action."""
    from playwright.sync_api import sync_playwright
    done, t0, why_stopped = [], time.time(), ""
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(args=["--no-sandbox"])
        except Exception:  # noqa: BLE001  no bundled browser here: use the installed Chrome
            browser = p.chromium.launch(channel="chrome", args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1180, "height": 700}, extra_http_headers={"X-Operator": operator},
                                  http_credentials=http_credentials)
        page = ctx.new_page()
        page.goto(base.rstrip("/") + "/", wait_until="domcontentloaded", timeout=30000)
        on_frame(_shot(page), "Opened the payment system", "look")
        if approved_actions is not None:
            from .replay import execute
            try:
                return execute(page, base, claim, learned["steps"], approved_actions, on_frame, submit, active)
            finally:
                browser.close()
        bad, opened = 0, set()
        steps = [str(x) for x in learned.get("steps", [])]
        for _ in range(max_actions):
            if not active():
                raise Stopped("The run changed. Check the current queue.")
            seen = page.evaluate(LOOK)
            opened |= {t["label"].lower() for t in seen["things"] if t.get("here")}
            try:
                act = model.ask("browser", ROLE, {"steps_the_expert_took": learned.get("steps", []),
                                                  "rules_the_expert_said": learned.get("rules_said", []),
                                                  "claim_to_handle": claim, "done_so_far": done[-12:], "current_page": seen})
                kind = str(act.get("action", "")).lower()
                why = str(act.get("why", "")).strip()[:140]
                if kind == "done":
                    raise ValueError("not finished: no payment or return has been submitted")
                ids = {t["id"]: t for t in seen["things"]}
                target = ids.get(int(act.get("id", -1)))
                if kind not in ("click", "type", "select") or target is None or target.get("locked") and kind != "click":
                    raise ValueError("not possible on this page")
                check_target(target, claim, seen["address"])
                sel = f'[data-iid="{target["id"]}"]'
                page.evaluate(MARK, target["id"])
                label = target["label"] or target["kind"]
                if kind == "click" and target["kind"].startswith("button"):
                    missing = looked_first(steps, seen["things"], label, opened)
                    if missing:
                        raise ValueError("not yet: the expert looked at " + " and ".join(missing) + " before pressing " + label)
                if kind == "click":
                    opened.add(label.lower())
                    caption = f"Click “{label}”"
                    on_frame(_shot(page), caption, "act")
                    if target.get("locked"):
                        raise ValueError("that button is switched off")
                    if target["kind"] == "button":
                        submit(lambda: page.click(sel, timeout=5000))
                        done.append({"did": caption, "why": why})
                        on_frame(None, why, "why")
                        why_stopped = "Submitted. Checking the payment log."
                        break
                    page.click(sel, timeout=5000)
                elif kind == "type":
                    text = str(act.get("text", ""))[:80]
                    caption = f"Type “{text}” into “{label}”"
                    page.fill(sel, text, timeout=5000)
                    on_frame(_shot(page), caption, "act")
                else:
                    text = str(act.get("text", ""))
                    if text not in (target.get("options") or []):
                        raise ValueError("no such option")
                    caption = f"Choose “{text}”"
                    page.select_option(sel, label=text, timeout=5000)
                    on_frame(_shot(page), caption, "act")
                page.wait_for_load_state("domcontentloaded", timeout=15000)
                done.append({"did": caption, "why": why})
                on_frame(None, why, "why")
                bad = 0
            except Stopped:
                raise
            except Exception as exc:  # noqa: BLE001  an impossible action costs a turn; three in a row hands the claim to a person
                bad += 1
                done.append({"did": "nothing", "why": f"that was not possible ({str(exc)[:60]})"})
                if bad >= 3:
                    why_stopped = "The agent could not work out the next step, so a person should look."
                    break
        page.wait_for_timeout(300)
        on_frame(_shot(page), why_stopped or "Stopped after the most actions allowed", "end")
        browser.close()
    return {"claim": claim, "actions": [d for d in done if d["did"] != "nothing"], "said": why_stopped, "seconds": round(time.time() - t0, 1)}
