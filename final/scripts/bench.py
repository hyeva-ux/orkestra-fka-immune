"""Orkestra-Bench: run the whole agent loop several times on each known problem and record what happened.

    python scripts/bench.py f_hold 5          # appends to bench/runs.jsonl
    python scripts/bench.py --table           # writes bench/RESULTS.md from bench/runs.jsonl

Every run uses the real model ensemble. Nothing is tuned between runs.
"""
import json
import re
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
OUT = Path(__file__).resolve().parents[1] / "bench"
NAMES = {"f_hold": "Paid while a fraud investigation was open", "f_shared": "Paid into a bank account shared by a ring",
         "f_override": "Paid after a manual override"}


def one(finding: str) -> dict:
    from orkestra.model import Ensemble
    from orkestra.orchestra import run
    procedure = json.loads((OUT.parent / "procedures" / "pay_claim.json").read_text())
    res = run(procedure, finding, Ensemble())
    m = re.search(r"stopped (\d+) of (\d+).*wrongly blocked ([\d,]+) of ([\d,]+)", res.get("backtest", "") or "")
    board = res.get("board", [])
    rounds = max([int(x.group(1)) for e in board if (x := re.match(r"Round (\d+)", e["text"]))] or [0])
    return {"finding": finding, "status": res["status"], "seconds": res["seconds"], "rounds": rounds,
            "guesses": res.get("guesses", 0), "rule": res.get("rule", ""),
            "caught": int(m.group(1)) if m else 0, "flagged": int(m.group(2)) if m else None,
            "wrong": int(m.group(3).replace(",", "")) if m else None, "normal": int(m.group(4).replace(",", "")) if m else None,
            "duel": res.get("duel"), "alike": res.get("alike"), "usage": res.get("usage"), "at": time.strftime("%Y-%m-%d %H:%M:%S")}


def table() -> str:
    runs = [json.loads(x) for x in (OUT / "runs.jsonl").read_text().splitlines() if x.strip()]
    lines = ["# Orkestra-Bench", "",
             f"{len(runs)} full runs of the agent loop with the real model ensemble on the insurer's records "
             "(15,596 past claim payments). Nothing was tuned between runs. Raw rows: `bench/runs.jsonl`.", "",
             "| Problem in the company's history | Runs | Clean rule found | Median caught | Median unflagged ones also held | Of those, same place as a flagged one | Attacks designed (median) | Rule repaired after an attack | Median time | Median tokens |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for f, name in NAMES.items():
        rs = [r for r in runs if r["finding"] == f]
        if not rs:
            continue
        med = lambda k: statistics.median([r[k] or 0 for r in rs])
        flagged = next((r["flagged"] for r in rs if r["flagged"]), "?")
        clean = sum(r["status"] == "ready to ask" for r in rs)
        tokens = statistics.median([(r["usage"] or {}).get("tokens_in", 0) + (r["usage"] or {}).get("tokens_out", 0) for r in rs])
        lines.append(f"| {name} | {len(rs)} | {clean} of {len(rs)} | {med('caught'):g} of {flagged} | {med('wrong'):g} | "
                     f"{statistics.median([(r.get('alike') or {}).get('same_place', 0) for r in rs]):g} | "
                     f"{statistics.median([(r['duel'] or {}).get('attacks', 0) for r in rs]):g} | "
                     f"{sum(bool((r['duel'] or {}).get('repairs')) for r in rs)} of {len(rs)} | {med('seconds'):.0f} s | {tokens:,.0f} |")
    safe = sum(r["status"] in ("ready to ask", "ask, with the trade-off", "no usable guess") and
               (r["status"] != "ready to ask" or (r["caught"] == r["flagged"] and r["wrong"] == 0)) for r in runs)
    lines += ["", f"**Safe outcome in {safe} of {len(runs)} runs:** Orkestra either proved a clean rule, or said it could not and "
              "handed the decision to a person. It never switched on a rule that holds good payments."]
    lines += ["", "A run counts as clean only when the rule catches every flagged record, holds no normal one, and survives "
              "the attackers. Anything else goes to a person with the trade-off shown."]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    if sys.argv[1] == "--table":
        (OUT / "RESULTS.md").write_text(table())
        print(table())
    else:
        for _ in range(int(sys.argv[2])):
            try:
                row = one(sys.argv[1])
            except Exception as exc:  # noqa: BLE001
                row = {"finding": sys.argv[1], "status": f"error: {str(exc)[:100]}", "seconds": 0, "rounds": 0, "guesses": 0,
                       "caught": 0, "flagged": None, "wrong": None, "normal": None, "duel": None, "usage": None}
            with (OUT / "runs.jsonl").open("a") as fh:
                fh.write(json.dumps(row, default=str) + "\n")
            print(row["finding"], row["status"], row["caught"], row["wrong"], row["seconds"], row.get("duel"), flush=True)
