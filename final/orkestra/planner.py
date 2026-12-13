"""Translate a confirmed recording into Harbourline desk actions without performing them."""
import re


# The app banner and page title use these names. A job description, transcript,
# editable steps or client-supplied adapter cannot identify a site.
_DESK = r"(?:claims? payments?|payment queue|claims? payment desk|claim cm[0-9]{6})"
_SYSTEM = re.compile(rf"(?:harbourline(?: mutual)? (?:{_DESK}|payments)|{_DESK} harbourline mutual)")
_READ = r"(?:open|view|review|read|inspect|check|click(?: on)?|select|visit|go to|navigate to|switch to)"
_CLICK = r"(?:click(?: on)?|press|select)"
_QUEUE = r"(?:the )?(?:claims? )?payment queue"
_CLAIM = r"(?:(?:the (?:next |first )?|a )?claim|(?:the )?(?:claim(?: number| id)? )?#?(?P<claim>cm[0-9]{6}))"
_TAB = r"(?:the )?(?:claim(?:'s)? )?(summary|decision|policy|documents|bank account)(?: tab| details| page)?"
_CONFIRM = (
    r"(?:check|tick|select|click|mark) (?:the )?(?:(?:check)?box (?:to confirm |confirming |for )?)?"
    r"(?:i have checked the decision and the bank account(?: checkbox)?|(?:that )?(?:the )?decision and "
    r"(?:the )?bank account (?:checkbox|were checked|have been checked)|confirmation (?:check)?box)"
)
_REFERENCE = (r"(?:enter|type|use|fill in) (?:the )?(?P<reference>claim (?:number|id)|cm[0-9]{6}) "
              r"(?:as|in|into|for) (?:the )?(?:payment )?reference(?: field)?")
_DECISION = (
    rf"(?:{_READ} (?:the )?decision(?: tab)? and )?(?:confirm|verify|check|see) (?:that )?"
    r"(?:the claim|the decision|it) (?:is|was|has been) (?P<decision>approved|denied|under review)"
    r"(?: for \$(?P<amount>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,9})(?:\.[0-9]{2})?)|(?P<pending> with no decision yet))?"
)
_BANK = (rf"{_READ} (?:the )?bank account(?: tab)? for (?P<holder>[\w.' -]+)'s "
         r"(?:(?P<account>[a-z0-9]+-[a-z0-9]+) )?bank transfer details")
_RETURN = (r"(?:(?:select|choose) (?P<reason>no decision yet|claim was denied) and )?"
           rf"(?:{_CLICK} (?:the )?)?send (?:the claim |it )?back to (?:the )?claims team(?: button)?")


def _observed_desk(learned, *, generic):
    """Corroborate a weak title before Teach freezes the target for editing."""
    steps = learned.get("steps")
    if not isinstance(steps, list):
        return False
    actions = set()
    named = False
    for step in steps:
        action, values = _parse(step)
        actions.add(action)
        named |= "claim" in values
    inputs = learned.get("decision_inputs")
    fields = {s.strip().lower() for s in inputs if isinstance(s, str)} if isinstance(inputs, list) else set()
    bank = bool(fields & {"bank account", "account holder", "payment reference", "amount approved", "approved amount"})
    if not {"open_claim", "decision"} <= actions:
        return False
    if generic:
        # Common labels are used by other insurers. Require the distinctive
        # claim format, a desk control and separate observed field evidence.
        return named and bank and bool(actions & {"pay", "send_back", "confirm"})
    return bank or bool(actions & {"bank", "reference", "confirm", "pay", "send_back"})


def harbourline_target(learned) -> bool:
    """Inspect original Watcher observations. Never upgrade a frozen non-match."""
    if not isinstance(learned, dict) or learned.get("origin") not in ("recording", "upload"):
        return False
    system = learned.get("system")
    if not isinstance(system, str) or len(system) > 120 or not system.isprintable():
        return False
    name = re.sub(r"[ ·:|–—()-]+", " ", system.lower()).strip().removeprefix("staging ")
    branded = bool(_SYSTEM.fullmatch(name))
    company = name == "harbourline mutual"
    generic = name in ("claims payments", "claim payments", "payment queue")
    if not (branded or company or generic):
        return False
    # Only Teach sets this field before selection. A null target stays null.
    if "target" in learned and learned["target"] != "harbourline_claims":
        return False
    return branded or _observed_desk(learned, generic=generic)


def harbourline_demo_target(learned) -> bool:
    """At publication only, recognise the saved example. Never authorise replay."""
    if not isinstance(learned, dict) or learned.get("origin") not in ("recording", "upload"):
        return False
    if "demo_target" in learned:
        # Teach has already frozen the result. Do not infer it from later edits.
        return False
    if harbourline_target(learned):
        return True

    # Watcher reports these two distinct navigation links even if the clerk
    # never visits either page. Match whole labels, not prose or narration.
    pages = learned.get("visible_but_never_opened")
    if not isinstance(pages, list):
        return False
    labels = {" ".join(page.casefold().replace("&", " and ").split())
              for page in pages if isinstance(page, str)}
    if not {"payments and returns", "special investigations"} <= labels:
        return False

    # Watcher may describe the active page instead of naming the application.
    # The navigation pair plus the task is enough unless the evidence conflicts.
    system = learned.get("system", "")
    job = learned.get("job", "")
    if not isinstance(system, str) or not isinstance(job, str):
        return False
    if re.search(r"\b(?:payroll|leave|salaries|salary|(?:other|another|different) insurer)\b",
                 f"{system} {job}", re.I):
        return False
    task = system if job.strip().casefold() in ("", "the job", "unknown") else job
    return bool(re.search(r"\b(?:claims?|pay|paying|payments?|payouts?)\b", task, re.I))


def _parse(text):
    """Match the entire instruction, never a button name embedded in prose."""
    if not isinstance(text, str) or len(text) > 400 or not text.isprintable():
        return None, {}
    text = " ".join(text.strip().removesuffix(".").split()).translate(str.maketrans("‘’“”", "''\"\""))
    text = re.sub(r"""(["'])([a-zA-Z0-9 ]+)\1""", r"\2", text)
    lower = text.lower()
    if re.fullmatch(rf"(?:{_READ}|return to|go back to) {_QUEUE}(?: and confirm the updated statuses)?", lower):
        return "queue", {}
    if m := re.fullmatch(rf"(?:return to {_QUEUE} and )?(?:open|select|click(?: on)?|choose|view) "
                         rf"{_CLAIM}(?: (?:from|in|on) {_QUEUE})?", lower):
        return "open_claim", {"claim": m["claim"].upper()} if m["claim"] else {}
    if m := re.fullmatch(rf"{_READ} {_TAB}", lower):
        return ("bank" if m[1] == "bank account" else m[1]), {}
    if m := re.fullmatch(_DECISION, lower):
        if ((m["pending"] and m["decision"] != "under review")
                or (m["amount"] and m["decision"] != "approved")):
            return None, {}
        values = {"decision": m["decision"]}
        if m["amount"]:
            values["amount"] = float(m["amount"].replace(",", ""))
        return "decision", values
    if m := re.fullmatch(_BANK, text, flags=re.I):
        return "bank", m.groupdict() if m["account"] else {"holder": m["holder"]}
    if m := re.fullmatch(_REFERENCE, lower):
        value = m["reference"]
        return "reference", {"reference": "claim_id" if value.startswith("claim ") else value.upper()}
    if re.fullmatch(_CONFIRM, lower):
        return "confirm", {}
    if re.fullmatch(rf"(?:{_CLICK} (?:the )?)?issue payment(?: button)?", lower):
        return "pay", {}
    if m := re.fullmatch(_RETURN, lower):
        return "send_back", {"reason": m["reason"].capitalize()} if m["reason"] else {}
    return None, {}


def harbourline_action(text) -> str | None:
    """Classify one original row for Teach, even in an incomplete walkthrough."""
    return _parse(text)[0]


def harbourline_constraints(text) -> dict:
    """Explicit constraints for Work to compare locally. Never log this data."""
    return _parse(text)[1]


def _pause(reason):
    return {"eligible": False, "actions": [], "reason": reason}


def harbourline_plan(learned) -> dict:
    """Map selected rows in order, retaining indices into the approved text.

    This does not authorise a payment. Work must bind the current claim, check
    its decision, resolve any values from the indexed step and honour the gate.
    """
    if not harbourline_target(learned):
        return _pause("The recording does not identify the Harbourline claims desk.")
    steps = learned.get("steps")
    if not isinstance(steps, list) or not steps:
        return _pause("Select the claim steps in the order you want to run them.")
    actions = []
    seen = set()
    constraints = {}
    submitted = set()
    for index, text in enumerate(steps):
        action, values = _parse(text)
        if action is None:
            return _pause(f"Step {index + 1} needs a single supported desk action.")
        if action in ("open_claim", "queue"):
            if "open_claim" in seen and not seen.intersection(("pay", "send_back")):
                return _pause(f"Finish the previous claim before step {index + 1}.")
            if values.get("claim") in submitted:
                return _pause(f"Step {index + 1} would reopen a claim already submitted.")
            seen.clear()
            constraints.clear()
        elif "open_claim" not in seen or seen.intersection(("pay", "send_back")):
            return _pause(f"Open a claim before step {index + 1}.")
        if action in ("summary", "decision", "bank", "documents", "policy") and seen.intersection(("reference", "confirm")):
            return _pause(f"Move step {index + 1} before filling the form. Changing tabs resets the form.")
        if any(key in constraints and constraints[key] != value for key, value in values.items()):
            return _pause(f"Step {index + 1} conflicts with the earlier claim details.")
        constraints.update(values)
        if action == "reference" and values["reference"] not in ("claim_id", constraints.get("claim")):
            return _pause(f"Use the opened claim for the payment reference in step {index + 1}.")
        if action in ("confirm", "pay") and constraints.get("decision") in ("denied", "under review"):
            return _pause(f"Step {index + 1} cannot pay a claim without approval.")
        if action == "send_back" and (constraints.get("decision") == "approved" or seen.intersection(("reference", "confirm"))):
            return _pause(f"Step {index + 1} conflicts with the payment steps.")
        if action == "send_back" and "reason" in values and "decision" in constraints:
            expected = {"No decision yet": "under review", "Claim was denied": "denied"}
            if values["reason"] in expected and expected[values["reason"]] != constraints["decision"]:
                return _pause(f"The return reason in step {index + 1} conflicts with the decision.")
        if action in ("confirm", "pay") and not {"decision", "bank"} <= seen:
            return _pause(f"Check the decision and bank account before step {index + 1}.")
        if action == "pay" and "confirm" not in seen:
            return _pause(f"Include the desk confirmation checkbox before step {index + 1}.")
        if action == "send_back" and "decision" not in seen:
            return _pause(f"Check the decision before step {index + 1}.")
        if action in ("pay", "send_back") and "claim" in constraints:
            submitted.add(constraints["claim"])
        actions.append({"index": index, "action": action})
        seen.add(action)
    if not any(item["action"] in ("pay", "send_back") for item in actions) or (
            "open_claim" in seen and not seen.intersection(("pay", "send_back"))):
        return _pause("Each selected claim needs its own payment or return action.")
    return {"eligible": True, "actions": actions, "reason": ""}
