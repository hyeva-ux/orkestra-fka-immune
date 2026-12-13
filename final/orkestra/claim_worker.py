"""Agent decision only. The backend owns all payment actions."""

from orkestra import activity

WORKER = ("You are a worker doing a job exactly as an expert taught you. You are given the steps the expert took, any rules "
          "the expert said aloud, and what one case shows on its screens. Decide what the expert would do with this case: "
          "pay it, or send it back. Use only what the expert showed or said. If nothing the expert showed or said gives a "
          "reason to stop, pay. Reply as JSON: {\"action\": \"pay\" or \"send_back\", \"reason\": one short plain sentence "
          "naming what you saw on the screens}.")


def decide(view: dict, learned: dict, key: str | None) -> dict:
    """The worker agent reads the claim's screens and decides as the expert would. Unavailable or ambiguous decisions go to a person."""
    scope = activity.capture()

    def review():
        activity.start("worker", "review", "Local", fallback=True, scope=scope).finish("fallback")

    if not key:
        activity.start("worker", "model", "Local", scope=scope).finish("skipped")
        return {"action": "send_back", "reason": "No worker model available. Human review required."}
    try:
        from orkestra.model import LiveModel
        out = LiveModel(key=key, role="WORKER").ask(
            "worker", WORKER, {"steps_the_expert_took": learned.get("steps", []), "rules_the_expert_said": learned.get("rules_said", []),
                               "this_case": view})
        action = str(out.get("action", "")).strip().lower()
        if action not in {"pay", "send_back"}:
            review()
            action = "send_back"
        return {"action": action, "reason": str(out.get("reason", ""))[:160]}
    except Exception:  # noqa: BLE001  an unsure worker never pays: it hands the case to a person
        review()
        return {"action": "send_back", "reason": "The worker could not decide, so a person should look."}
