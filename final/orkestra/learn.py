"""Learn a job, test it on the company's history, and come back with questions.

    python -m orkestra.learn procedures/pay_claim.json f_hold

The job as taught has no hold step, so an agent that copies it would repeat every past payment,
including the ones the company later flagged. This finds what those have in common and asks.
"""
from __future__ import annotations

import json
import sys
import time

from . import redteam
from .backtest import backtest, count_records
from .db import Graph
from .discover import discover, to_rule
from .reproduce import reproduce


def learn(procedure: dict, finding: str, seed: int = 0) -> dict:
    t0 = time.time()
    g = Graph(procedure["company"])
    record, date = procedure["record"], procedure["date"]
    rep = reproduce(g, finding)
    flagged, total = set(rep.records["record"]), count_records(g, record)
    out = {"job": procedure["job"], "steps": procedure["steps"], "history": total, "flagged": len(flagged),
           "flagged_amount": round(rep.amount, 2), "copy_agent_would_repeat": len(flagged), "question": None}
    found = discover(g, record, date, flagged)
    out["candidates"] = [{"condition": c.words(), "stopped": c.stopped, "missed": c.missed,
                          "wrongly_blocked": c.wrongly_blocked} for c in found[:5]]
    if not found:
        out["status"] = "nothing in the records separates the flagged cases"
    else:
        c = found[0]
        rule = to_rule(c, record, date, rep.control)
        bt = backtest(g, rule, rep.records, total)
        out["rule"] = {"code": rule.code, "description": rule.description, "line": bt.line()}
        if rep.control in redteam.CASE_BUILDERS:
            rt = redteam.run(g, rule, seed=seed)
            out["red_team"] = rt.line()
        normal = total - len(flagged)
        out["question"] = (
            f"The way I learned '{procedure['job']}', I would have made {len(flagged)} payments "
            f"(worth {rep.amount:,.0f}) that were later flagged. In every one of them, {c.words()}. "
            f"Should I hold a payment when that is the case? On your last {total:,} payments that would have "
            f"held {bt.stopped} of the {len(flagged)} flagged ones and {bt.wrongly_blocked} of the {normal:,} normal ones.")
        out["status"] = "ready to ask" if c.clean else "no clean answer: ask, and show the trade-off"
    out["seconds"] = round(time.time() - t0, 1)
    return out


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    if len(argv) < 2:
        print("usage: python -m orkestra.learn <procedure.json> <finding> [--json]")
        return 2
    with open(argv[0]) as fh:
        res = learn(json.load(fh), argv[1])
    if "--json" in argv:
        print(json.dumps(res, indent=2))
        return 0
    print(f"Job: {res['job']}  ({len(res['steps'])} steps as taught)")
    print(f"History: {res['history']:,} records, {res['flagged']} later flagged ({res['flagged_amount']:,.0f})")
    print(f"An agent that copies the job repeats all {res['copy_agent_would_repeat']}.")
    for c in res["candidates"][:3]:
        print(f"  tried: {c['condition']}  -> stops {c['stopped']}, misses {c['missed']}, wrong {c['wrongly_blocked']}")
    if res.get("rule"):
        print("Backtest:", res["rule"]["line"])
    if res.get("red_team"):
        print("Attack:  ", res["red_team"])
    if res["question"]:
        print("\nQuestion for the expert:\n ", res["question"])
    print(f"\nStatus: {res['status']}  ({res['seconds']} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
