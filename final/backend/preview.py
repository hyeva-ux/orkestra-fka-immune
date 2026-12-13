"""Local UI development only. Run with python -m backend.preview from the repo root."""
import os


def simulate(procedure, board):
    """Synthetic event sequence for rendering. No graph, external calls or model."""
    post = board.post
    post("watcher", "steps", "Loaded the sample job.", steps=procedure["steps"])
    post("conductor", "decision", "Before doing the job, check historical cases.")
    post("explorer", "history", "Simulated history of 100 payments.", total=100, flagged=4, amount=1200)
    post("conductor", "decision", "Round 1: look for a common cause.")
    post("detective 1", "guess", "An investigation was open.", why="An investigation was open.", condition="open")
    post("code", "score", "Four flagged records caught.", by="detective 1",
         stopped=4, missed=0, wrongly_blocked=0)
    rule = "Hold the payment when an investigation is open."
    post("fixer", "rule", rule, code="preview")
    post("code", "backtest", "Preview only. Four flagged cases caught, no false holds.",
         stopped=4, flagged=4, wrongly_blocked=0, normal=96)
    question = "Should I hold payments with an open investigation?"
    post("questioner", "question", question, plain=question,
         if_yes="Hold these claims for a person.", if_no="Keep the taught steps.")
    return {"question": question, "rule": rule}


def decide(view):
    approved = view["decision"]["decision"] == "approved"
    return {"action": "pay" if approved else "send_back",
            "reason": "Preview. Approved." if approved else "Preview. Approval missing."}


def main():
    import threading
    import uvicorn

    os.environ.pop("ORKESTRA_STAGING_WORKSPACE", None)
    os.environ["ORKESTRA_PREVIEW"] = "1"
    from backend.payments import site
    from backend.server import web

    # Bind both first so a busy port cannot redirect a reset to someone else's desk.
    desk = uvicorn.Server(uvicorn.Config(site, host="127.0.0.1", port=8766))
    app = uvicorn.Server(uvicorn.Config(web, host="127.0.0.1", port=8765))
    with desk.config.bind_socket() as ds, app.config.bind_socket() as ui:
        thread = threading.Thread(target=desk.run, kwargs={"sockets": [ds]}, daemon=True)
        thread.start()
        try:
            print("Local preview at http://127.0.0.1:8765/app", flush=True)
            app.run(sockets=[ui])
        finally:
            desk.should_exit = True
            thread.join(timeout=5)


if __name__ == "__main__":
    main()
