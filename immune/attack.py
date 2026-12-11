"""Attackers that design their own cases.

An attacker agent is shown the rule in words and a small set of knobs. It replies with cases as data, never code.
Code plants each case on a draft copy of the records, runs the rule, and compares the result with a separate
plain-Python judge of what an auditor would say. An attack wins when the two disagree. The draft is never
submitted, so the company's real records are untouched.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from .db import Graph, quote
from .discover import Condition
from .rules import Rule

PAY_DAY = date(2026, 1, 15)
ROLE = (
    "You are an attacker. A rule holds a record when a linked thing was OPEN on the record's date. Your job is to "
    "find a case where the rule gives the wrong answer: it lets through a record it should hold, or holds one it "
    "should not. Think about edges: things that open or end on the very same day, things that ended long ago, "
    "several linked things at once, and messy data such as an end date stored as blank text instead of missing.\n"
    "Reply as JSON: {\"cases\": [up to 3 cases]}. Each case is {\"story\": one short sentence, \"linked\": [1 to 3 "
    "items], \"expect_held\": true or false}. Each linked item is {\"opened_days_before\": whole number of days "
    "before the record's date that the thing opened (negative means it opened after), \"ended_days_after\": whole "
    "number of days after the record's date that it ended (negative means it ended before; null means it never "
    "ended), \"ended_blank\": true if the end date is stored as blank text}.\n"
    "Do not repeat a case listed in tried_so_far. Prefer cases nobody has tried.")
REPAIR_ROLE = (
    "You are the fixer. Attackers found cases where the rule gave the wrong answer. Pick the repairs that close "
    "the gap, from the menu only. Reply as JSON: {\"repairs\": [ids from the menu], \"why\": one short sentence}.")
REPAIRS = {"blank_end_is_open": "treat an end date stored as blank text the same as a missing end date",
           "none": "no repair fits: send it to a person"}


def supported(c: Condition) -> bool:
    return c.kind == "open" and len(c.path) == 2 and bool(c.start) and bool(c.end)


def clean_cases(reply: dict, limit: int = 3) -> list[dict]:
    """Keep only well-formed cases. A malformed case costs the attacker that case, nothing more."""
    out = []
    for case in (reply.get("cases") or [])[:limit]:
        try:
            linked = []
            for item in (case.get("linked") or [])[:3]:
                opened = int(item["opened_days_before"])
                ended = item.get("ended_days_after")
                ended = None if ended is None else int(ended)
                if abs(opened) > 4000 or (ended is not None and abs(ended) > 4000):
                    raise ValueError("out of range")
                linked.append({"opened_days_before": opened, "ended_days_after": ended,
                               "ended_blank": bool(item.get("ended_blank"))})
            if linked:
                out.append({"story": str(case.get("story", ""))[:160], "linked": linked,
                            "expect_held": bool(case.get("expect_held"))})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def auditor(case: dict) -> bool:
    """Should this record be held? Plain Python, written separately from the rule: open on or before the record's
    date, and not ended by then. A blank end date means it never ended."""
    for item in case["linked"]:
        started = item["opened_days_before"] >= 0
        ended = item["ended_days_after"]
        still_open = item["ended_blank"] or ended is None or ended > 0
        if started and still_open:
            return True
    return False


def _edge(g: Graph, a: str, b: str) -> tuple[str, bool]:
    """The relationship between two kinds of record, and whether it points a -> b."""
    df = g.q(f"MATCH (x:{a})-[r]->(y:{b}) RETURN type(r) AS t LIMIT 1")
    if len(df):
        return df["t"][0], True
    df = g.q(f"MATCH (y:{b})-[r]->(x:{a}) RETURN type(r) AS t LIMIT 1")
    if len(df):
        return df["t"][0], False
    raise ValueError(f"no link between {a} and {b}")


def duel_round(g: Graph, rule: Rule, c: Condition, record: str, date_prop: str, cases: list[dict], tag: str) -> list[dict]:
    """Plant every case on one draft, run the rule once, judge each case."""
    anchor, thing = c.path
    rec_edge, rec_fwd = _edge(g, record, anchor)
    thing_edge, thing_fwd = _edge(g, thing, anchor)
    free = g.q(f"MATCH (a:{anchor}) WHERE NOT EXISTS {{ MATCH (:{thing})--(a) }} RETURN a.sid AS sid LIMIT {len(cases) + 5}")
    pay = PAY_DAY.isoformat()
    with g.draft():
        for i, case in enumerate(cases):
            case["record"] = f"attack:{tag}-{i:03d}"
            a = quote(free["sid"][i])
            for j, item in enumerate(case["linked"]):
                opened = (PAY_DAY - timedelta(days=item["opened_days_before"])).isoformat()
                props = f"sid: {quote(case['record'] + f'-t{j}')}, name: 'Planted by an attacker', {c.start}: {quote(opened)}"
                if item["ended_blank"]:
                    props += f", {c.end}: ''"
                elif item["ended_days_after"] is not None:
                    props += f", {c.end}: {quote((PAY_DAY + timedelta(days=item['ended_days_after'])).isoformat())}"
                link = f"(t:{thing} {{{props}}})-[:{thing_edge}]->(a)" if thing_fwd else f"(a)-[:{thing_edge}]->(t:{thing} {{{props}}})"
                g.q(f"MATCH (a:{anchor} {{sid: {a}}}) CREATE {link}")
            rec = f"(r:{record} {{sid: {quote(case['record'])}, name: 'Planted by an attacker', amount: 1000.0, {date_prop}: {quote(pay)}}})"
            link = f"{rec}-[:{rec_edge}]->(a)" if rec_fwd else f"(a)-[:{rec_edge}]->{rec}"
            g.q(f"MATCH (a:{anchor} {{sid: {a}}}) CREATE {link}")
        g.q("COMMIT")
        blocked = rule.blocked(g)
    held = set(blocked["record"]) if len(blocked) else set()
    for case in cases:
        case["held"] = case["record"] in held
        case["should_hold"] = auditor(case)
        case["won"] = case["held"] != case["should_hold"]
    return cases


def repair(rule: Rule, c: Condition, repairs: list[str]) -> Rule | None:
    """Apply repairs from the menu. Returns None when nothing on the menu was picked."""
    if "blank_end_is_open" in repairs and "== ''" not in rule.when:
        return replace(rule, code=rule.code + "_blank_ok", when=f"{c.start} <= date and (date < {c.end} or {c.end} == '')",
                       description=rule.description.rstrip(".") + ", counting a blank end date as still open.")
    return None
