"""The worker: does the job on the payments desk through the same endpoint a clerk's button uses.

    python -m orkestra.worker http://127.0.0.1:8000

Runs the queue twice. First as a copy of what it was shown. Then with the rule the expert approved.
"""
from __future__ import annotations

import json
import sys
import urllib.request


def call(base: str, path: str, body: dict | None = None):
    req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"}, method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def work_queue(base: str, who: str, approved_rule: bool) -> dict:
    call(base, "/api/reset", {})
    call(base, "/api/gate", {"on": approved_rule})
    results = [call(base, "/api/pay", {"claim": c["claim"], "by": who}) for c in call(base, "/api/queue")]
    held = [r for r in results if r["result"] == "held"]
    return {"who": who, **call(base, "/api/summary"), "held_claims": [r["claim"] for r in held],
            "asks": [f"Claim {r['claim']}, {r['amount']:,.2f} to {r['payee']}: {r['reason']}. Pay or keep holding?" for r in held]}


def main(argv: list[str] | None = None) -> int:
    base = (argv or sys.argv[1:] or ["http://127.0.0.1:8000"])[0].rstrip("/")
    for who, rule in (("agent that copies the clerk", False), ("Orkestra worker", True)):
        r = work_queue(base, who, rule)
        print(f"{who}: paid {r['paid']}, held {r['held']}, paid while under investigation "
              f"{r['paid_under_investigation']} ({r['amount_paid_under_investigation']:,.2f})")
        for a in r["asks"][:2]:
            print("   asks:", a)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
