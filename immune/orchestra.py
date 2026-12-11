"""The orchestra: a conductor, a shared board, detectives who guess in parallel, attackers who duel the fixer.

    python -m immune.orchestra procedures/pay_claim.json f_hold [--live] [--json]

Agents propose. Code proves: every guess is scored on the company's whole history, and every attack
is run on a draft copy of the records. The human decides.
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from . import redteam
from .backtest import backtest, count_records
from .board import Board
from .db import Graph
from .discover import Condition, neighbours, score_guess, to_rule
from .model import LiveModel, ScriptedModel
from .reproduce import reproduce

ROLES = {
    "watcher": "You watch a recording of a person doing a job and list the steps they took, in order.",
    "detective": ("You are one of several detectives. Some past records were later flagged by the company. Guess what "
                  "the flagged ones have in common that normal ones lack. Read the other detectives' scored guesses "
                  "and build on the best or try a new angle. Reply as JSON: {path: [labels walked from the record], "
                  "kind: exists|started|open|count, start, end, min_count, why}."),
    "attacker": ("You try to get a bad record past the rule you are shown, or to make it hold a good one. "
                 "Reply as JSON: {attack: one sentence, seed: integer}."),
    "questioner": "You phone the expert. Ask one clear question with the numbers. Never blame anyone.",
}
SEATS, MAX_ROUNDS, CALM_ROUNDS = 5, 3, 2


def balance(c: Condition) -> float:
    """One number for 'catches the flagged ones without holding normal ones' (the F1 score)."""
    caught = c.stopped / max(c.stopped + c.missed, 1)
    right = c.stopped / max(c.stopped + c.wrongly_blocked, 1)
    return 0.0 if caught + right == 0 else 2 * caught * right / (caught + right)


def run(procedure: dict, finding: str, model=None, board: Board | None = None) -> dict:
    t0, model, board = time.time(), model or ScriptedModel(), board or Board()
    g = Graph(procedure["company"])
    record, date = procedure["record"], procedure["date"]
    pool = ThreadPoolExecutor(max_workers=SEATS)
    say = board.post

    # -- learn ---------------------------------------------------------------------------------------
    steps = model.ask("watcher", ROLES["watcher"], {"steps": procedure["steps"]})["steps"]
    say("watcher", "steps", f"Learned '{procedure['job']}' as {len(steps)} steps.", steps=steps)
    say("conductor", "decision", "Before doing this job, test it on the company's history.")

    # -- history -------------------------------------------------------------------------------------
    rep = reproduce(g, finding)
    flagged, total = set(rep.records["record"]), count_records(g, record)
    say("explorer", "history", f"{total:,} past records, {len(flagged)} later flagged, worth {rep.amount:,.0f}.",
        total=total, flagged=len(flagged), amount=round(rep.amount, 2))
    say("code", "selftest", f"The job as taught would repeat all {len(flagged)} flagged records.")
    if not flagged:
        say("conductor", "decision", "Nothing was flagged for this job. Nothing to ask.")
        return {"status": "nothing flagged", "board": board.entries, "seconds": round(time.time() - t0, 1)}

    # -- detectives, in parallel, in rounds ----------------------------------------------------------
    paths = [list(p) for p in neighbours(g, record)]
    scored: list[Condition] = []
    for rnd in range(1, MAX_ROUNDS + 1):
        say("conductor", "decision", f"Round {rnd}: {SEATS} detectives, what do the flagged records have in common?")
        seen = [{"guess": c.words(), "stopped": c.stopped, "missed": c.missed, "wrong": c.wrongly_blocked}
                for c in sorted(scored, key=Condition.score, reverse=True)[:8]]
        asks = [pool.submit(model.ask, "detective", ROLES["detective"],
                            {"round": rnd, "seat": i, "record": record, "paths": paths, "flagged": len(flagged),
                             "total": total, "scored_so_far": seen}) for i in range(SEATS)]
        for i, fut in enumerate(asks):
            who = f"detective {i + 1}"
            try:
                guess = fut.result()
                c = score_guess(g, record, date, flagged, guess)
            except Exception as exc:  # noqa: BLE001  a bad guess costs that detective its turn, nothing more
                say(who, "rejected", f"Guess rejected: {exc}")
                continue
            scored.append(c)
            say(who, "guess", f"{guess.get('why', 'guess')}: {c.words()}")
            say("code", "score", f"stops {c.stopped} of {len(flagged)}, wrongly holds {c.wrongly_blocked}",
                stopped=c.stopped, missed=c.missed, wrongly_blocked=c.wrongly_blocked, by=who)
        if any(c.clean for c in scored):
            break
    if not scored:
        say("conductor", "decision", "No usable guess. Ask the expert what these records have in common.")
        return {"status": "no usable guess", "board": board.entries, "seconds": round(time.time() - t0, 1)}
    useful = [c for c in scored if c.stopped > 0]
    if not useful:
        say("conductor", "decision", "No guess caught a single flagged record. Ask the expert what they have in common.")
        return {"status": "no usable guess", "board": board.entries, "seconds": round(time.time() - t0, 1)}
    top = max(useful, key=lambda c: (balance(c), -c.wrongly_blocked))
    say("conductor", "decision", f"Best guess after {rnd} round(s): {top.words()}.")

    # -- fixer and the duel --------------------------------------------------------------------------
    rule = to_rule(top, record, date, rep.control)
    say("fixer", "rule", rule.description, code=rule.code)
    duel = {"rounds": 0, "attacks": 0, "attacker_wins": 0}
    if rule.control in redteam.CASE_BUILDERS and top.clean:
        calm = 0
        while calm < CALM_ROUNDS and duel["rounds"] < 6:
            duel["rounds"] += 1
            asks = [pool.submit(model.ask, "attacker", ROLES["attacker"],
                                {"round": duel["rounds"], "seat": i, "rule": rule.description}) for i in range(SEATS)]
            wins = 0
            for i, fut in enumerate(asks):
                plan = fut.result()
                rt = redteam.run(g, rule, n_bad=4, n_clean=6, seed=int(plan.get("seed", i)))
                duel["attacks"] += rt.planted_bad + rt.planted_clean
                won = rt.missed > 0 or rt.false_alarms > 0
                wins += won
                kinds = ", ".join(sorted(set(rt.cases["kind"])))
                say(f"attacker {i + 1}", "attack", f"planted {rt.planted_bad} bad and {rt.planted_clean} clean "
                    f"look-alikes ({kinds}): {'got through' if won else 'rule held'}, {rt.caught}/{rt.planted_bad} "
                    f"bad caught, {rt.false_alarms}/{rt.planted_clean} clean wrongly held", won=bool(won))
            duel["attacker_wins"] += wins
            calm = 0 if wins else calm + 1
            say("conductor", "decision", f"Duel round {duel['rounds']}: attackers won {wins} of {SEATS}.")
            if wins:
                say("fixer", "rule", "An attack got through. No tighter version available yet: send to a person.")
                break
    else:
        say("conductor", "decision", "No duel: " + ("no attack cases exist yet for this kind of rule."
                                                    if top.clean else "the rule is not clean, so it goes to a person."))

    # -- proof and the question ----------------------------------------------------------------------
    bt = backtest(g, rule, rep.records, total)
    say("code", "backtest", bt.line())
    normal = total - len(flagged)
    draft = (f"The way I learned '{procedure['job']}', I would have repeated {len(flagged)} records, worth "
             f"{rep.amount:,.0f}, that were later flagged. In them, {top.words()}. Should I hold a record when that "
             f"is the case? On your last {total:,} records it would have held {bt.stopped} of the {len(flagged)} "
             f"flagged ones and {bt.wrongly_blocked} of the {normal:,} normal ones.")
    question = model.ask("questioner", ROLES["questioner"], {"draft": draft}).get("question", draft)
    clean = bt.passes and duel["attacker_wins"] == 0
    say("questioner", "question", question)
    say("conductor", "decision", "Waiting for the expert's answer." if clean else
        "No clean answer. Waiting for the expert, with the trade-off shown.")
    return {"status": "ready to ask" if clean else "ask, with the trade-off", "model": model.name,
            "rule": rule.description, "backtest": bt.line(), "duel": duel, "question": question,
            "agents": board.agents(), "guesses": len(scored), "board": board.entries,
            "seconds": round(time.time() - t0, 1)}


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    if len(argv) < 2:
        print("usage: python -m immune.orchestra <procedure.json> <finding> [--live] [--json]")
        return 2
    with open(argv[0]) as fh:
        procedure = json.load(fh)
    board = Board()
    res = run(procedure, argv[1], LiveModel() if "--live" in argv else ScriptedModel(), board)
    if "--json" in argv:
        print(json.dumps(res, indent=2, default=str))
        return 0
    print(board.transcript())
    print(f"\nStatus: {res['status']}   model: {res.get('model')}   agents: {len(res.get('agents', []))}   "
          f"{res['seconds']} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
