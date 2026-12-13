"""The orchestra: a conductor, a shared board, detectives who guess in parallel, attackers who duel the fixer.

    python -m orkestra.orchestra procedures/pay_claim.json f_hold [--live] [--json]

Agents propose. Code proves: every guess is scored on the company's whole history, and every attack
is run on a draft copy of the records. The human decides.
"""
from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait

from . import attack, redteam
from .backtest import backtest, count_records
from .board import Board
from .db import Graph
from .discover import Condition, contrasts, date_fields, detail_fields, neighbours, plain, score_guess, to_rule
from .model import Ensemble, LiveModel, ScriptedModel
from .reproduce import reproduce

ROLES = {
    "watcher": "You watch a recording of a person doing a job and list the steps they took, in order.",
    "detective": (
        "You are one of several detectives working on the same case. A company has past records of one kind. Some "
        "were later flagged as a problem. Guess what the flagged ones have in common that normal ones lack.\n"
        "You get: `record` (the kind of record), `paths` (kinds of record reachable from it; a path [A, B] means "
        "record -> A -> B), `date_fields` (date fields on each kind), and `scored_so_far` (other detectives' guesses "
        "with how many flagged records each caught and how many normal ones it wrongly held).\n"
        "Make ONE guess from your `angle`. Never repeat a guess that is already in scored_so_far. If a scored guess "
        "caught most flagged records but held too many normal ones, make it stricter (for count, raise min_count; "
        "if it caught too few, lower it). If all are poor, try a different path. Think briefly.\n"
        "You also get `details`: ordinary fields on each kind of record (numbers, yes/no, lists), and "
        "`leads_from_the_explorer`: details that look different on flagged records than on normal ones, with counts. "
        "A lead is a clue, not a rule: test it as a value guess, or combine it with another condition.\n"
        "A guess is JSON with: path (one of the given paths), kind, why (one short sentence).\n"
        "kind is one of: exists (such a linked record exists); started (needs start: a date field of the last kind "
        "in the path; true when that date is on or before the record's date); open (needs start and end date "
        "fields; true when start is on or before the record's date and end is missing or later); count (needs "
        "min_count >= 2; true when that many different linked records exist).\n"
        "Two more kinds. value: a detail on the last kind in the path passes a test; needs field (from details), op "
        "(at_least, at_most, is, contains) and value. For a list, at_least counts its items. all_of: two simple "
        "guesses that must both hold; give them as parts: [guess, guess] (no path needed). Use all_of to make a guess "
        "that catches everything but holds too many normal records stricter, by adding a second condition.\n"
        'Example shapes only: {"path": ["Order", "Dispute"], "kind": "open", "start": "raised_date", '
        '"end": "resolved_date", "why": "a dispute was unresolved when it shipped"} or {"kind": "all_of", "parts": '
        '[{"path": ["Depot", "Driver"], "kind": "count", "min_count": 4}, {"path": ["Order"], "kind": "value", '
        '"field": "warnings", "op": "at_least", "value": 2}], "why": "a busy depot and an order with warnings"}'),
    "conductor": (
        "You conduct a team of detectives. After each round you see every guess with its score: how many flagged "
        "records it caught, how many it missed, and how many normal records it wrongly held. Decide the next move.\n"
        "another_round: the detectives guess again. Give one short hint, in plain words, telling them what to try "
        "next based on the scores (for example: which guess is close and how to tighten it, or which idea to drop).\n"
        "stop: use the best guess so far. Choose this when more rounds are unlikely to help.\n"
        "Reply as JSON: {\"next\": \"another_round\" or \"stop\", \"hint\": one short sentence or empty, "
        "\"why\": one short plain sentence}."),
    "attacker": ("You try to get a bad record past the rule you are shown, or to make it hold a good one. "
                 "Reply as JSON: {attack: one sentence, seed: integer}."),
    "questioner": (
        "You ask the person who taught the job one question, in everyday words they would use at work. You get the "
        "job, the proposed check in technical words, and the numbers. Rewrite it. No jargon, no field names, spell "
        "out abbreviations the first time (for example SIU means the fraud investigation team). Never blame anyone.\n"
        "Reply as JSON: {\"question\": one short question, at most 22 words, that starts with 'Should I'; "
        "\"if_yes\": one short sentence on what will change in how the job is done; \"if_no\": one short sentence "
        "on what stays the same and what the risk is}."),
}
SEATS, MAX_ROUNDS, CALM_ROUNDS, PATIENCE = 5, 6, 2, 2
ROUND_SECONDS = 12                   # the conductor does not wait for a slow player: its guess joins the next round
ANGLES = ["timing: was something linked still open, or already started, on the record's date? (kind open or started)",
          "sharing: do unusually many different people or things link to the same place? (kind count; try a path "
          "that ends in a kind of person, and pick min_count with care)",
          "who was involved: is a particular kind of party linked at all? (kind exists)",
          "details: is a number, yes/no or list on a linked record unusual? (kind value; lists of warnings or scores "
          "are often telling)",
          "combine: take the scored guess that catches the most and add a second condition to it (kind all_of), so it "
          "keeps catching flagged records but holds fewer normal ones; if nothing is scored yet, make a value guess"]


def balance(c: Condition) -> float:
    """One number for 'catches the flagged ones without holding normal ones' (the F1 score)."""
    caught = c.stopped / max(c.stopped + c.missed, 1)
    right = c.stopped / max(c.stopped + c.wrongly_blocked, 1)
    return 0.0 if caught + right == 0 else 2 * caught * right / (caught + right)


def as_guess(c: Condition) -> dict:
    """A scored condition written back as the JSON a detective would send, so another detective can build on it."""
    if c.kind == "all_of":
        return {"kind": "all_of", "parts": [as_guess(p) for p in c.parts]}
    out = {"path": list(c.path), "kind": c.kind}
    for k, v in (("start", c.start), ("end", c.end), ("min_count", c.min_count), ("field", c.field_name), ("op", c.op), ("value", c.value)):
        if v is not None:
            out[k] = v
    return out


def combine(g, record: str, date: str, flagged: set, scored: list) -> tuple[list, int]:
    """Code, not an agent: take the ideas the detectives proposed, try nearby thresholds, and test every pair of
    ideas together. Returns the best combinations and how many were tested. Nothing new is invented here: every
    ingredient came from a detective's guess."""
    from itertools import combinations
    pool: dict = {}

    def add(c):
        if c.kind == "all_of":
            for part in c.parts:
                add(part)
        elif c.stopped > 0:
            pool.setdefault(json.dumps(as_guess(c), sort_keys=True, default=str), c)

    for c in scored:
        add(c)
    for c in list(pool.values()):
        base, variants = as_guess(c), []
        if c.kind == "count":
            variants = [{**base, "min_count": k} for k in (2, 3, 4, 5, 6, 8, 10) if k != c.min_count]
        elif c.kind == "value" and c.op == "at_least" and isinstance(c.value, int) and not isinstance(c.value, bool):
            variants = [{**base, "value": v} for v in (c.value - 1, c.value + 1, c.value + 2) if v >= 1]
        for v in variants:
            try:
                add(score_guess(g, record, date, flagged, v))
            except Exception:  # noqa: BLE001
                pass
    items = sorted((c for c in pool.values() if c.stopped >= len(flagged) / 2), key=lambda c: -c.stopped)[:30]
    out = []
    for a, b in combinations(items, 2):
        ids = a.blocked_ids & b.blocked_ids
        c = Condition(a.path, "all_of", parts=(a, b), stopped=len(ids & flagged), missed=len(flagged - ids),
                      wrongly_blocked=len(ids - flagged), blocked_ids=ids)
        out.append(c)
    out.sort(key=lambda c: (-balance(c), c.wrongly_blocked))
    return out[:3], len(out)


def useful_now(scored: list) -> bool:
    return any(c.stopped > 0 for c in scored)


def run(procedure: dict, finding: str, model=None, board: Board | None = None, desk: str | None = None, *,
        validate_proposal: Callable[[Condition], None] | None = None) -> dict:
    t0, model, board = time.time(), model or ScriptedModel(), board or Board()
    g = Graph(procedure["company"])
    record, date = procedure["record"], procedure["date"]
    pool = ThreadPoolExecutor(max_workers=SEATS * 2)
    say = board.post

    # -- learn ---------------------------------------------------------------------------------------
    steps = procedure["steps"]          # typed by hand until the recording step exists
    say("watcher", "steps", f"Learned '{procedure['job']}' as {len(steps)} steps.", steps=steps)
    if hasattr(model, "models"):
        say("conductor", "seats", "Five detectives take different approaches.",
            models=[model.seat(i).name.split("/")[-1] for i in range(SEATS)])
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
    fields = {k: v for k, v in date_fields(g, {p[-1] for p in paths}).items() if v}
    details = detail_fields(g, {p[-1] for p in paths})
    leads = contrasts(g, record, flagged, paths, details)
    if leads:
        top_lead = leads[0]
        say("explorer", "leads", f"Noticed {len(leads)} details that look different on the flagged records. The sharpest: "
            f"{plain(top_lead['path'][-1])} {top_lead['field'].replace('_', ' ')} {top_lead['op'].replace('_', ' ')} {top_lead['value']} "
            f"on {top_lead['flagged_with_it']} of {top_lead['flagged']} flagged and {top_lead['normal_with_it']:,} of {top_lead['normal']:,} normal ones.",
            leads=leads)
    scored: list[Condition] = []
    tried, best_so_far, stale, asks, hint = set(), 0.0, 0, {}, ""
    for rnd in range(1, MAX_ROUNDS + 1):
        say("conductor", "decision", f"Round {rnd}: {SEATS} detectives, what do the flagged records have in common?")
        seen = [{"guess": c.words(), "path": list(c.path), "kind": c.kind, "min_count": c.min_count, "as_json": as_guess(c),
                 "stopped": c.stopped, "missed": c.missed, "wrong": c.wrongly_blocked}
                for c in sorted(scored, key=balance, reverse=True)[:10]]
        for i in range(SEATS):
            if i not in asks:           # a seat still thinking from last round keeps its turn
                asks[i] = pool.submit(model.ask, "detective", ROLES["detective"],
                                      {"round": rnd, "seat": i, "angle": ANGLES[i % len(ANGLES)], "record": record,
                                       "paths": paths, "date_fields": fields, "flagged": len(flagged),
                                       # only the two detail-minded seats see details and leads, so the other three keep
                                       # thinking about links and timing instead of all chasing the same clue
                                       "details": details if i % 5 >= 3 else {}, "leads_from_the_explorer": leads if i % 5 >= 3 else [],
                                       "total": total, "scored_so_far": seen, "conductor_says": hint})
        wait(list(asks.values()), timeout=ROUND_SECONDS)
        for i in range(SEATS):
            who, fut = f"detective {i + 1}", asks[i]
            if not fut.done():
                say(who, "late", "Still thinking: this guess joins the next round.")
                continue
            del asks[i]
            try:
                guess = fut.result()
                key = json.dumps({k: guess.get(k) for k in ("path", "kind", "start", "end", "min_count", "field", "op", "value", "parts")},
                                 sort_keys=True, default=str)
                if key in tried:
                    say(who, "repeat", "Repeated a guess already on the board: turn skipped.")
                    continue
                tried.add(key)
                c = score_guess(g, record, date, flagged, guess)
            except Exception as exc:  # noqa: BLE001  a bad guess costs that detective its turn, nothing more
                say(who, "rejected", f"Guess rejected: {exc}")
                continue
            scored.append(c)
            say(who, "guess", f"{guess.get('why', 'guess')}: {c.words()}", why=str(guess.get("why", "")).strip().rstrip("."),
                condition=c.spoken(), live_reply=isinstance(model, (LiveModel, Ensemble)))
            say("code", "score", f"stops {c.stopped} of {len(flagged)}, wrongly holds {c.wrongly_blocked}",
                stopped=c.stopped, missed=c.missed, wrongly_blocked=c.wrongly_blocked, by=who)
        if any(c.clean for c in scored):
            break
        now = max((balance(c) for c in scored), default=0.0)
        stale = stale + 1 if now <= best_so_far else 0
        best_so_far = max(best_so_far, now)
        if stale >= PATIENCE:
            say("conductor", "decision", f"No better guess for {PATIENCE} rounds. Stopping the search.")
            break
        if rnd < MAX_ROUNDS:            # the conductor reads the scores and steers the next round; code keeps the limits above
            try:
                board_now = [{"guess": c.spoken(), "kind": c.kind, "min_count": c.min_count, "caught": c.stopped, "missed": c.missed,
                              "wrongly_held": c.wrongly_blocked} for c in sorted(scored, key=balance, reverse=True)[:8]]
                move = pool.submit(model.ask, "conductor", ROLES["conductor"],
                                   {"seat": 0, "round": rnd, "rounds_left": MAX_ROUNDS - rnd, "flagged": len(flagged),
                                    "normal": total - len(flagged), "scores": board_now}).result(timeout=ROUND_SECONDS)
                hint = str(move.get("hint") or "").strip()[:200]
                why = str(move.get("why") or "").strip()[:200]
                if str(move.get("next", "")).lower().startswith("stop") and useful_now(scored):
                    lead = max((c for c in scored if c.stopped > 0), key=lambda c: (balance(c), -c.wrongly_blocked))
                    stricter = any(c.kind == "count" and c.path == lead.path and c.min_count == lead.min_count + 1 for c in scored)
                    if lead.kind == "count" and lead.missed == 0 and not stricter:   # code rule: never stop one step short
                        hint = f"Test exactly {lead.min_count + 1} or more on the same path as the best guess."
                        say("conductor", "decision", "Next move: another round. The conductor wanted to stop, but a stricter "
                            "version of the best guess has not been tested yet.", move="another_round", hint=hint)
                        continue
                    say("conductor", "decision", f"Next move: stop. {why}", move="stop")
                    break
                say("conductor", "decision", f"Next move: another round. {why}", move="another_round", hint=hint)
            except Exception:  # noqa: BLE001  no answer from the conductor: carry on with no hint
                hint = ""
    if not scored:
        say("conductor", "decision", "No usable guess. Ask the expert what these records have in common.")
        return {"status": "no usable guess", "board": board.entries, "seconds": round(time.time() - t0, 1)}
    useful = [c for c in scored if c.stopped > 0]
    if not useful:
        say("conductor", "decision", "No guess caught a single flagged record. Ask the expert what they have in common.")
        return {"status": "no usable guess", "board": board.entries, "seconds": round(time.time() - t0, 1)}
    if not any(c.clean for c in scored):     # no clean guess: let code combine the detectives' ideas
        try:
            combos, tested = combine(g, record, date, flagged, scored)
            before = max(balance(c) for c in useful)
            better = [c for c in combos if balance(c) > before + 1e-9]
            if better:
                say("code", "combine", f"Code tested {tested} pairs of the detectives' ideas together. Best pair: {better[0].spoken()}. "
                    f"It stops {better[0].stopped} of {len(flagged)} and wrongly holds {better[0].wrongly_blocked}.",
                    stopped=better[0].stopped, missed=better[0].missed, wrongly_blocked=better[0].wrongly_blocked, tested=tested)
                scored += better
                useful += better
            else:
                say("code", "combine", f"Code tested {tested} pairs of the detectives' ideas together. None beat the best single guess.", tested=tested)
        except Exception as exc:  # noqa: BLE001
            say("code", "combine", f"Could not combine guesses ({str(exc)[:80]}).")
    top = max(useful, key=lambda c: (balance(c), -c.wrongly_blocked))
    say("conductor", "decision", f"Best guess after {rnd} round(s): {top.words()}.")
    if validate_proposal is not None:
        validate_proposal(top)

    # -- fixer and the duel --------------------------------------------------------------------------
    rule = to_rule(top, record, date, rep.control)
    say("fixer", "rule", f"Hold the {plain(record)} when {top.spoken()}.", code=rule.code)
    duel = {"rounds": 0, "attacks": 0, "attacker_wins": 0, "repairs": 0}
    duel_verified = False
    if top.clean and attack.supported(top):
        tried_cases, failures = [], []
        while duel["rounds"] < 3:
            duel["rounds"] += 1
            say("conductor", "decision", f"Duel round {duel['rounds']}: {SEATS} attackers design cases to beat the rule.")
            jobs = {i: pool.submit(model.ask, "attacker", attack.role(top),
                                   {"round": duel["rounds"], "seat": i, "rule": f"Hold the {plain(record)} when {top.spoken()}",
                                    "tried_so_far": tried_cases[-20:]}) for i in range(SEATS)}
            wait(list(jobs.values()), timeout=ROUND_SECONDS + 2)
            cases, owner = [], []
            for i, fut in jobs.items():
                if not fut.done():
                    say(f"attacker {i + 1}", "late", "Too slow: no attack this round.")
                    continue
                try:
                    mine = attack.clean_cases(fut.result(), top)
                except Exception as exc:  # noqa: BLE001
                    say(f"attacker {i + 1}", "rejected", f"Attack rejected: {exc}")
                    continue
                cases += mine
                owner += [i] * len(mine)
            if not cases:
                say("conductor", "decision", "No attacker produced a usable case.")
                break
            judged = attack.duel_round(g, rule, top, record, date, cases, f"{duel['rounds']}")
            wins = 0
            for i in range(SEATS):
                mine = [c for c, o in zip(judged, owner) if o == i]
                if not mine:
                    continue
                won = [c for c in mine if c["won"]]
                wins += bool(won)
                show = won[0] if won else mine[0]
                verdict = ("the rule let it through" if show["should_hold"] else "the rule held a good record") if won else "the rule got every case right"
                expected = {"should_hold": show["should_hold"]} if isinstance(show.get("should_hold"), bool) else {}
                say(f"attacker {i + 1}", "attack", f"{show['story'] or 'case'}: {verdict} ({len(mine)} case(s) planted on a safe copy)",
                    won=bool(won), cases=len(mine), story=show["story"], **expected)
            duel["attacks"] += len(judged)
            # Each new repair needs fresh evidence for every earlier counterexample.
            failures.extend((seat, c["linked"]) for seat, c in zip(owner, judged) if c["won"])
            passed = [c["linked"] for c in judged if not c["won"]]
            unresolved = {seat for seat, linked in failures if linked not in passed}
            duel["attacker_wins"] = len(unresolved)
            tried_cases += [{"story": c["story"], "linked": c["linked"], "beat_the_rule": c["won"]} for c in judged]
            say("conductor", "decision", f"Duel round {duel['rounds']}: {wins} of {SEATS} attackers beat the rule.")
            if not wins:
                duel_verified = len(set(owner)) == SEATS and len(judged) == len(cases) and not unresolved
                break
            beaten = [{"story": c["story"], "linked": c["linked"], "rule_held_it": c["held"], "should_hold": c["should_hold"]}
                      for c in judged if c["won"]][:6]
            pick, fixed = {}, None
            for _ in range(2):          # the fixer gets a second try if its first answer cannot be used
                try:
                    pick = model.ask("fixer", attack.REPAIR_ROLE, {"seat": 0, "rule": f"Hold the {plain(record)} when {top.spoken()}",
                                                                   "beaten_by": beaten, "menu": attack.menu(top)})
                    fixed = attack.repair(rule, top, [str(x) for x in (pick.get("repairs") or [])])
                except Exception:  # noqa: BLE001
                    fixed = None
                if fixed is not None:
                    break
            if fixed is None:
                say("fixer", "rule", "An attack got through and no repair on the menu fits: send to a person.")
                break
            check = backtest(g, fixed, rep.records, total)
            if check.stopped < top.stopped or check.wrongly_blocked > top.wrongly_blocked:
                say("fixer", "rule", "The repair made the rule worse on real history, so it was dropped: send to a person.")
                break
            rule = fixed
            duel["repairs"] += 1
            duel["attacker_wins"] = len({seat for seat, _ in failures})
            say("fixer", "rule", f"Repaired the rule: {attack.applied(fixed)}. {str(pick.get('why', '')).strip()}",
                code=rule.code, repaired=True)
    else:
        say("conductor", "decision", "No duel: " + ("attackers cannot yet design cases for this kind of rule."
                                                    if top.clean else "the rule is not clean, so it goes to a person."))

    # -- the written rules ---------------------------------------------------------------------------
    written = None
    if procedure.get("rules_url"):
        say("conductor", "decision", "Read the company's written rules before asking.")
        try:
            from . import reader
            written = reader.read(procedure["rules_url"], f"Hold the {plain(record)} when {top.spoken()}", model)
            if written["same"]:
                text = f"The written rules already say this: “{written['same'][0]['quote']}”"
            else:
                text = "The written rules say nothing about this."
            say("reader", "written", text, **written)
        except Exception as exc:  # noqa: BLE001  the written rules are a help, not a requirement
            say("reader", "written", f"Could not read the written rules ({str(exc)[:80]}).", same=[], limits=[], via="", url=procedure["rules_url"])

    # -- when the rule also holds unflagged records: are they the same kind of case? ------------------
    alike = None
    if not top.clean and top.wrongly_blocked:
        try:
            anchor = top.path[0]
            where = g.q(f"MATCH (r:{record})--(a:{anchor}) RETURN r.sid AS record, a.sid AS place")
            held = set(rule.blocked(g)["record"])
            where = where[where["record"].isin(held)]
            hot = set(where[where["record"].isin(flagged)]["place"])
            extra = where[~where["record"].isin(flagged)].drop_duplicates("record")
            alike = {"also_held": int(len(extra)), "same_place": int(extra["place"].isin(hot).sum()), "places": len(hot),
                     "place_kind": plain(anchor)}
            say("code", "alike", f"The rule also holds {alike['also_held']:,} records nobody flagged. {alike['same_place']:,} of them "
                f"involve the same {alike['places']} {alike['place_kind']} records as the flagged ones.", **alike)
        except Exception:  # noqa: BLE001
            alike = None

    # -- proof and the question ----------------------------------------------------------------------
    bt = backtest(g, rule, rep.records, total)
    say("code", "backtest", bt.line(), stopped=bt.stopped, flagged=bt.bad,
        wrongly_blocked=bt.wrongly_blocked, normal=bt.universe - bt.bad)
    normal = total - len(flagged)
    draft = (f"The way I learned '{procedure['job']}', I would have repeated {len(flagged)} records, worth "
             f"{rep.amount:,.0f}, that were later flagged. In them, {top.words()}. Should I hold a record when that "
             f"is the case? On your last {total:,} records it would have held {bt.stopped} of the {len(flagged)} "
             f"flagged ones and {bt.wrongly_blocked} of the {normal:,} normal ones.")
    question = draft                    # the questioner agent will reword this for a phone call
    thing = plain(record)
    spoken = (f"The way I learned to {procedure['job'][0].lower() + procedure['job'][1:]}, I would have repeated "
              f"{len(flagged)} {thing} records, worth about {round(rep.amount / 1000)} thousand, that your company "
              f"later flagged. In them, {top.spoken()}. Should I hold a {thing} when that is the case? On your last "
              f"{total:,} records, that would have held {bt.stopped} of the {len(flagged)} flagged ones and "
              f"{bt.wrongly_blocked} of the {normal:,} normal ones.")
    if alike and alike["same_place"]:
        spoken += (f" Of those {bt.wrongly_blocked} unflagged ones, {alike['same_place']} involve the same {alike['places']} "
                   f"{alike['place_kind']} records as the flagged ones. That does not prove anything about them, so a person should look.")
    question = spoken
    clean = bool(bt.passes and duel_verified)
    if desk:
        _post(desk, "/api/question", {"job": procedure["job"], "spoken": spoken, "if_yes": rule.description,
                                      "rule": rule.code, "clean": clean})
        say("questioner", "posted", f"Question posted to the desk at {desk}. The expert can call in to answer.")
    plain_q = {}
    try:
        got = pool.submit(model.ask, "questioner", ROLES["questioner"],
                          {"seat": 0, "draft": question, "job": procedure["job"], "proposed_check": f"Hold the {plain(record)} when {top.spoken()}",
                           "caught": bt.stopped, "flagged": len(flagged), "good_ones_held": bt.wrongly_blocked}).result(timeout=ROUND_SECONDS)
        if str(got.get("question", "")).strip() and got.get("question") != question:
            plain_q = {"plain": str(got["question"]).strip()[:200], "if_yes": str(got.get("if_yes", "")).strip()[:200],
                       "if_no": str(got.get("if_no", "")).strip()[:200]}
    except Exception:  # noqa: BLE001  no plain wording: the page shows the rule's own words
        plain_q = {}
    # Zero unresolved seats can also mean no cases were tested.
    say("questioner", "question", question, duel_verified=duel_verified, attacker_wins=duel["attacker_wins"], **plain_q)
    say("conductor", "decision", "Waiting for the expert's answer." if clean else
        "No clean answer. Waiting for the expert, with the trade-off shown.")
    return {"status": "ready to ask" if clean else "ask, with the trade-off", "model": model.name,
            "usage": model.usage() if hasattr(model, "usage") else None,
            "rule": rule.description, "backtest": bt.line(), "duel": duel, "question": question, "written": written, "alike": alike,
            "agents": board.agents(), "guesses": len(scored), "board": board.entries,
            "seconds": round(time.time() - t0, 1)}


def _post(base: str, path: str, body: dict) -> dict:
    import urllib.request
    req = urllib.request.Request(base.rstrip("/") + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    if len(argv) < 2:
        print("usage: python -m orkestra.orchestra <procedure.json> <finding> [--live] [--desk URL] [--json]")
        return 2
    with open(argv[0]) as fh:
        procedure = json.load(fh)
    desk_url = argv[argv.index("--desk") + 1] if "--desk" in argv else None
    board = Board()
    if desk_url:
        _post(desk_url, "/api/board", {"start": True})
        board = Board(sink=lambda e: _post(desk_url, "/api/board", {"entries": [json.loads(json.dumps(e, default=str))]}))
    res = run(procedure, argv[1], (Ensemble() if "--live" in argv else LiveModel() if "--one" in argv else ScriptedModel()), board,
              desk=desk_url)
    if desk_url:
        _post(desk_url, "/api/board", {"done": True})
    if "--json" in argv:
        print(json.dumps(res, indent=2, default=str))
        return 0
    print(board.transcript())
    print(f"\nStatus: {res['status']}   model: {res.get('model')}   agents: {len(res.get('agents', []))}   "
          f"{res['seconds']} s   usage: {res.get('usage')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
