"""The loop: reproduce a failure, try each version of the fix on history, attack the winner, report."""
from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict

from . import redteam
from .db import Graph
from .backtest import backtest, best, count_records
from .reproduce import REAL, reproduce
from .rules import SIU_HOLD, Rule, shared_account

# Candidate fixes per check. Agents add to this; the backtest decides which version wins.
RULES: dict[str, list[Rule]] = {
    "siu_hold": [SIU_HOLD],
    "shared_account": [shared_account(n) for n in (2, 3, 5, 10, 25)],
}


def run(graph: str, finding: str, attack: bool = True, seed: int = 0) -> dict:
    t0 = time.time()
    g = Graph(graph)
    rep = reproduce(g, finding)
    out = {"graph": graph, "finding": finding, "control": rep.control, "verdict": rep.verdict,
           "records": rep.count, "amount": round(rep.amount, 2), "summary": rep.summary(),
           "context": rep.context.fillna("").to_dict("records"), "versions": [], "fix": None, "red_team": None}
    candidates = RULES.get(rep.control, [])
    if rep.verdict != REAL or not candidates:
        out["status"] = "reproduced, no fix written yet" if rep.verdict == REAL else "closed"
        out["seconds"] = round(time.time() - t0, 2)
        return out
    label = rep.records.iloc[0]["label"]
    universe = count_records(g, label)
    results = [backtest(g, r, rep.records, universe) for r in candidates]
    for r in results:
        d = asdict(r)
        d["by_month"] = r.by_month.to_dict("records")
        d["line"] = r.line()
        out["versions"].append(d)
    win = best(results)
    rule = next(r for r in candidates if r.code == win.rule)
    out["fix"] = {"rule": rule.code, "description": rule.description, "when": rule.when,
                  "proven": win.passes, "line": win.line()}
    if attack and rule.control in redteam.CASE_BUILDERS:
        rt = redteam.run(g, rule, seed=seed)
        out["red_team"] = {"planted_bad": rt.planted_bad, "planted_clean": rt.planted_clean, "caught": rt.caught,
                           "missed": rt.missed, "false_alarms": rt.false_alarms, "line": rt.line()}
    proven = win.passes and (out["red_team"] is None or (out["red_team"]["missed"] == 0
                                                          and out["red_team"]["false_alarms"] == 0))
    out["status"] = "fix proven" if proven else "fix needs a person"
    out["seconds"] = round(time.time() - t0, 2)
    return out


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    if len(argv) < 2:
        print("usage: python -m orkestra <graph> <finding> [--json]")
        return 2
    res = run(argv[0], argv[1])
    if "--json" in argv:
        print(json.dumps(res, indent=2, default=str))
        return 0
    print(res["summary"])
    for v in res["versions"]:
        print("  backtest", v["line"])
    if res["fix"]:
        print("  fix    ", res["fix"]["description"])
    if res["red_team"]:
        print("  attack ", res["red_team"]["line"])
    print(f"  status  {res['status']}  ({res['seconds']} s)")
    return 0
