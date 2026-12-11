"""The shared board: every agent reads it and writes to it. It is also what the dashboard shows."""
from __future__ import annotations

import json
import threading
import time


class Board:
    def __init__(self, sink=None):
        """`sink` receives each entry as it is posted (the dashboard feed). It must never break the run."""
        self._lock, self._t0, self.entries, self._sink = threading.Lock(), time.time(), [], sink

    def post(self, agent: str, kind: str, text: str, **data) -> dict:
        with self._lock:
            entry = {"seq": len(self.entries) + 1, "t": round(time.time() - self._t0, 2), "agent": agent,
                     "kind": kind, "text": text, **data}
            self.entries.append(entry)
        if self._sink:
            try:
                self._sink(entry)
            except Exception:  # noqa: BLE001
                pass
        return entry

    def of(self, kind: str) -> list[dict]:
        return [e for e in self.entries if e["kind"] == kind]

    def agents(self) -> list[str]:
        return sorted({e["agent"] for e in self.entries})

    def to_json(self) -> str:
        return json.dumps(self.entries, indent=2, default=str)

    def transcript(self) -> str:
        return "\n".join(f"{e['t']:6.2f}s  {e['agent']:<13} {e['text']}" for e in self.entries)
