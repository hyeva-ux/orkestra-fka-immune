"""Bounded, in-memory activity for the single demo desk. Never store request or response data."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import count
from threading import Lock
from time import monotonic, strftime, gmtime

# Only fixed labels can reach the UI or audit. Never pass through prompts, URLs or exceptions.
AGENTS = {"watcher", "reader", "explorer", "conductor", "code", "fixer", "questioner",
          "worker", "detective", "attacker", "reviewer", "browser", "regulations", "transcriber"} | {
              f"{role} {n}" for role in ("detective", "attacker") for n in range(1, 6)}
PROVIDERS = {"Firecrawl", "Direct", "Bundled", "Gemini", "Custom", "TuringDB", "PolyAI",
             "fal", "Whisper", "Browser", "Local", "Playwright", "Desk", "Scripted", "Preview"}
ACTIONS = {"search", "scrape", "handbook", "verify", "transcribe", "vision", "model", "propose",
           "score", "query", "repair", "attack", "question", "call", "review", "work", "browser",
           "payment", "decide", "submit", "lookup", "regulations", "check", "recording", "transcription",
           "watch", "sample", "history", "backtest", "draft", "guess"}
TERMINAL = {"succeeded", "failed", "skipped", "fallback"}
SOURCES = {"fca", "legislation", "secondary", "handbook"}
_lock = Lock()
_ids = count(1)
_scope = ContextVar("activity_scope", default=None)


class Feed:
    def __init__(self, walkthrough_id=None, run=0, limit=128):
        self.walkthrough_id = walkthrough_id
        self.run = run
        self.rows = deque(maxlen=limit)


_teach = Feed(limit=48)
_check = Feed()
_pending = None


def prepare(token):
    """Called under the desk lock. Keep the accepted walkthrough if a replacement fails."""
    global _pending
    with _lock:
        _pending = Feed(token, limit=48)
        return _pending


def discard(token):
    global _pending
    with _lock:
        if _pending and _pending.walkthrough_id == token:
            _pending = None


def publish(token):
    global _teach, _check, _pending
    with _lock:
        if _pending and _pending.walkthrough_id == token:
            _teach, _check, _pending = _pending, Feed(token), None


def begin_run(token, run):
    global _teach, _check, _pending
    with _lock:
        if _teach.walkthrough_id != token:
            _teach = Feed(token, limit=48)
        _pending = None
        _check = Feed(token, run)
        return _check


def capture():
    """Capture before dispatching asynchronous work. Use bind(scope) inside the worker."""
    return _scope.get() or _check


def walkthrough():
    return _teach


@contextmanager
def bind(scope):
    previous = _scope.set(scope)
    try:
        yield
    finally:
        _scope.reset(previous)


def snapshot():
    with _lock:
        feeds = (_pending,) if _pending else (_teach, _check)
        current = feeds[-1]
        rows = sorted((row.copy() for feed in feeds for row in feed.rows), key=lambda row: row["id"])
        return {"run": current.run, "walkthrough_id": current.walkthrough_id, "entries": rows}


class Operation:
    def __init__(self, row):
        self._row = row
        self._start = monotonic()

    def finish(self, status="succeeded"):
        with _lock:
            if self._row["status"] == "running":
                self._row.update(status=status if status in TERMINAL else "failed",
                                 duration_ms=round((monotonic() - self._start) * 1000))

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *args):
        self.finish("failed" if exc_type else "succeeded")


def start(agent, action, provider, *, attempt=1, fallback=False, scope=None, source=None):
    """Record one attempt. Use as a context manager or finish explicitly on non-exception failures."""
    feed = scope or capture()
    with _lock:
        row = dict(id=next(_ids), agent=agent if agent in AGENTS else "other",
                   action=action if action in ACTIONS else "operation",
                   provider=provider if provider in PROVIDERS else "Other",
                   attempt=attempt if type(attempt) is int and 1 <= attempt <= 100 else 1,
                   fallback=fallback is True, status="running", duration_ms=None,
                   at=strftime("%H:%M:%S", gmtime()))
        if isinstance(source, str) and source in SOURCES:
            row["source"] = source
        elif row["action"] == "handbook":
            row["source"] = "handbook"
        feed.rows.append(row)
        return Operation(row)
