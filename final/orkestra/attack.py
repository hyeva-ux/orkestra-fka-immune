"""Attackers that design their own cases.

An attacker agent is shown the rule in words and a small set of knobs. It replies with cases as data, never code.
Code plants each case on a draft copy of the records, runs the rule, and compares the result with a separate
plain-Python judge of what an auditor would say. An attack wins when the two disagree. The draft is never
submitted, so the company's real records are untouched.

Two kinds of rule can be attacked: "a linked thing was open on the record's date" and "a detail on a linked
thing has a certain value". Every repair comes from a fixed menu and is applied by code.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, fields, replace
from datetime import date, timedelta

import pandas as pd

from .db import Graph, quote
from .discover import OPS, Condition
from .rules import Rule

PAY_DAY = date(2026, 1, 15)
A_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
A_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
ROLE = (
    "You are an attacker. A rule holds a record when a linked thing was OPEN on the record's date. Your job is to "
    "find a case where the rule gives the wrong answer: it lets through a record it should hold, or holds one it "
    "should not. Think about edges: things that open or end on the very same day, things that ended long ago, "
    "several linked things at once, and messy data such as an end date stored as blank text instead of missing, "
    "an end date holding a word such as TBD instead of a date, or a date stored with a time of day.\n"
    "Reply as JSON: {\"cases\": [up to 3 cases]}. Each case is {\"story\": one short sentence, \"linked\": [1 to 3 "
    "items], \"expect_held\": true or false}. Each linked item is {\"opened_days_before\": whole number of days "
    "before the record's date that the thing opened (negative means it opened after), \"ended_days_after\": whole "
    "number of days after the record's date that it ended (negative means it ended before; null means it never "
    "ended), \"ended_blank\": true if the end date is stored as blank text, \"ended_text\": optional short word "
    "stored in place of the end date, \"opened_time\" and \"ended_time\": optional time of day as HH:MM stored "
    "with that date}.\n"
    "Do not repeat a case listed in tried_so_far. Prefer cases nobody has tried.")
VALUE_ROLE = (
    "You are an attacker. A rule holds a record when a detail on a linked thing has a certain value. Your job is "
    "to find a case where the rule gives the wrong answer: it lets through a record it should hold, or holds one "
    "it should not. Think about edges: a value exactly on the limit, just under and just over it, zero, a negative "
    "or a very large number, a missing value, the same word in different capitals or with spaces around it.\n"
    "Reply as JSON: {\"cases\": [up to 3 cases]}. Each case is {\"story\": one short sentence, \"linked\": "
    "[{\"value\": the value stored in that detail, or null when it is missing}], \"expect_held\": true or false}. "
    "The value must be the same type as the one in the rule: true or false, a number, or a short word.\n"
    "Do not repeat a case listed in tried_so_far. Prefer cases nobody has tried.")
REPAIR_ROLE = (
    "You are the fixer. Attackers found cases where the rule gave the wrong answer. Pick the repairs that close "
    "the gap, from the menu only. Reply as JSON: {\"repairs\": [ids from the menu], \"why\": one short sentence}.")
REPAIRS = {"blank_end_is_open": "treat an end date stored as blank text the same as a missing end date",
           "unreadable_end_is_open": "treat an end date that is not a date, such as a word, as still open",
           "compare_by_day": "ignore the time of day on dates, and compare by day",
           "ignore_spaces": "ignore spaces around a stored word before comparing it",
           "none": "no repair fits: send it to a person"}
FOR_OPEN = ("blank_end_is_open", "unreadable_end_is_open", "compare_by_day")
FOR_VALUE = ("ignore_spaces",)


def _open(c: Condition) -> bool:
    return c.kind == "open" and len(c.path) == 2 and bool(c.start) and bool(c.end)


def _value(c: Condition) -> bool:
    plain_value = isinstance(c.value, (bool, int, float, str))
    return c.kind == "value" and len(c.path) in (1, 2) and c.op in ("is", "at_least", "at_most") and plain_value


def role(c: Condition) -> str:
    """The attacker's instructions for this kind of rule."""
    if not _value(c):
        return ROLE
    kind = "true or false" if isinstance(c.value, bool) else "a number" if isinstance(c.value, (int, float)) else "a short word"
    return VALUE_ROLE + f"\nIn this rule the detail is {c.field_name}, it holds {kind}, and the rule holds the record when it {OPS[c.op].format(v=c.value)}."


def menu(c: Condition) -> dict:
    """The repairs the fixer may pick from for this kind of rule."""
    return {k: REPAIRS[k] for k in (FOR_VALUE if _value(c) else FOR_OPEN) + ("none",)}


def applied(rule) -> str:
    """The repairs a rule carries, in words."""
    return "; ".join(REPAIRS[r] for r in getattr(rule, "repairs", ())) or REPAIRS["blank_end_is_open"]


def supported(c: Condition) -> bool:
    return _open(c) or _value(c)


def _word(text, limit: int = 20):
    """A short stored word, or None. Only characters that are safe to plant."""
    if text is None:
        return None
    text = str(text)[:limit]
    quote(text)
    return text


def _clock(text):
    if text is None:
        return None
    if not A_TIME.match(str(text)):
        raise ValueError("a time is HH:MM")
    return str(text)


def _stored(value, like):
    """A planted value must be the same type as the rule's own value. The records refuse anything else."""
    if value is None:
        return None
    if isinstance(like, bool):
        if not isinstance(value, bool):
            raise ValueError("needs true or false")
        return value
    if isinstance(like, (int, float)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or abs(value) > 1e9:
            raise ValueError("needs a number")
        return int(value) if isinstance(like, int) and float(value).is_integer() else float(value)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("needs a word")
    return _word(value, 40)


def clean_cases(reply: dict, c: Condition | None = None, limit: int = 3) -> list[dict]:
    """Keep only well-formed cases. A malformed case costs the attacker that case, nothing more."""
    by_value = c is not None and _value(c)
    out = []
    for case in (reply.get("cases") or [])[:limit]:
        try:
            linked = []
            for item in (case.get("linked") or [])[:1 if by_value and len(c.path) == 1 else 3]:
                if by_value:
                    linked.append({"value": _stored(item["value"], c.value)})
                    continue
                opened = int(item["opened_days_before"])
                ended = item.get("ended_days_after")
                ended = None if ended is None else int(ended)
                if abs(opened) > 4000 or (ended is not None and abs(ended) > 4000):
                    raise ValueError("out of range")
                text = _word(item.get("ended_text"))
                if text is not None and A_DATE.match(text):
                    raise ValueError("ended_text is for a word, not a date")
                linked.append({"opened_days_before": opened, "ended_days_after": ended,
                               "ended_blank": bool(item.get("ended_blank")) or text == "" or (text is not None and not text.strip()),
                               "ended_text": text if text and text.strip() else None,
                               "opened_time": _clock(item.get("opened_time")), "ended_time": _clock(item.get("ended_time"))})
            if linked:
                out.append({"story": str(case.get("story", ""))[:160], "linked": linked,
                            "expect_held": bool(case.get("expect_held"))})
        except (KeyError, TypeError, ValueError):
            continue
    return out


def auditor(case: dict, c: Condition | None = None) -> bool:
    """Should this record be held? Plain Python, written separately from the rule.

    Open rules: opened on or before the record's day, and not ended by then. Days count, the time of day does
    not. An end date that is blank or is not a date is no proof that the thing ended, so it counts as open.
    Value rules: the stored value meets the rule's test. Capitals and spaces around a word do not matter."""
    if c is not None and _value(c):
        return any(_meets(item["value"], c) for item in case["linked"])
    for item in case["linked"]:
        started = item["opened_days_before"] >= 0
        ended = item["ended_days_after"]
        still_open = item["ended_blank"] or bool(item.get("ended_text")) or ended is None or ended > 0
        if started and still_open:
            return True
    return False


def _meets(value, c: Condition) -> bool:
    if value is None:
        return False
    if isinstance(c.value, bool):
        return value is c.value
    if isinstance(c.value, (int, float)):
        return value >= c.value if c.op == "at_least" else value <= c.value if c.op == "at_most" else value == c.value
    return c.op == "is" and str(value).strip().casefold() == str(c.value).strip().casefold()


def _edge(g: Graph, a: str, b: str) -> tuple[str, bool]:
    """The relationship between two kinds of record, and whether it points a -> b."""
    df = g.q(f"MATCH (x:{a})-[r]->(y:{b}) RETURN type(r) AS t LIMIT 1")
    if len(df):
        return df["t"][0], True
    df = g.q(f"MATCH (y:{b})-[r]->(x:{a}) RETURN type(r) AS t LIMIT 1")
    if len(df):
        return df["t"][0], False
    raise ValueError(f"no link between {a} and {b}")


def _stamp(day: date, time: str | None) -> str:
    return day.isoformat() + (f"T{time}:00" if time else "")


def _literal(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return repr(value) if isinstance(value, (int, float)) else quote(value)


def _plant_open(g: Graph, c: Condition, record: str, date_prop: str, cases: list[dict]) -> None:
    anchor, thing = c.path
    rec_edge, rec_fwd = _edge(g, record, anchor)
    thing_edge, thing_fwd = _edge(g, thing, anchor)
    free = g.q(f"MATCH (a:{anchor}) WHERE NOT EXISTS {{ MATCH (:{thing})--(a) }} RETURN a.sid AS sid LIMIT {len(cases) + 5}")
    pay = PAY_DAY.isoformat()
    for i, case in enumerate(cases):
        a = quote(free["sid"][i])
        for j, item in enumerate(case["linked"]):
            opened = _stamp(PAY_DAY - timedelta(days=item["opened_days_before"]), item.get("opened_time"))
            props = f"sid: {quote(case['record'] + f'-t{j}')}, name: 'Planted by an attacker', {c.start}: {quote(opened)}"
            if item.get("ended_text"):
                props += f", {c.end}: {quote(item['ended_text'])}"
            elif item["ended_blank"]:
                props += f", {c.end}: ''"
            elif item["ended_days_after"] is not None:
                ended = _stamp(PAY_DAY + timedelta(days=item["ended_days_after"]), item.get("ended_time"))
                props += f", {c.end}: {quote(ended)}"
            link = f"(t:{thing} {{{props}}})-[:{thing_edge}]->(a)" if thing_fwd else f"(a)-[:{thing_edge}]->(t:{thing} {{{props}}})"
            g.q(f"MATCH (a:{anchor} {{sid: {a}}}) CREATE {link}")
        rec = f"(r:{record} {{sid: {quote(case['record'])}, name: 'Planted by an attacker', amount: 1000.0, {date_prop}: {quote(pay)}}})"
        link = f"{rec}-[:{rec_edge}]->(a)" if rec_fwd else f"(a)-[:{rec_edge}]->{rec}"
        g.q(f"MATCH (a:{anchor} {{sid: {a}}}) CREATE {link}")


def _plant_value(g: Graph, c: Condition, record: str, date_prop: str, cases: list[dict]) -> None:
    thing = c.path[-1]
    rec = lambda case: (f"(r:{record} {{sid: {quote(case['record'])}, name: 'Planted by an attacker', "   # noqa: E731
                        f"amount: 1000.0, {date_prop}: {quote(PAY_DAY.isoformat())}}})")
    new = lambda case, j, item: (f"(t:{thing} {{sid: {quote(case['record'] + f'-t{j}')}, name: 'Planted by an attacker'"  # noqa: E731
                                 + ("" if item["value"] is None else f", {c.field_name}: {_literal(item['value'])}") + "})")
    if len(c.path) == 1:                # the detail sits on the thing the record links to: plant both together
        edge, fwd = _edge(g, record, thing)
        for case in cases:
            t = new(case, 0, case["linked"][0])
            g.q(f"CREATE {rec(case)}-[:{edge}]->{t}" if fwd else f"CREATE {t}-[:{edge}]->{rec(case)}")
        return
    anchor = c.path[0]
    rec_edge, rec_fwd = _edge(g, record, anchor)
    thing_edge, thing_fwd = _edge(g, thing, anchor)
    free = g.q(f"MATCH (a:{anchor}) WHERE NOT EXISTS {{ MATCH (:{thing})--(a) }} RETURN a.sid AS sid LIMIT {len(cases) + 5}")
    for i, case in enumerate(cases):
        a = quote(free["sid"][i])
        for j, item in enumerate(case["linked"]):
            t = new(case, j, item)
            g.q(f"MATCH (a:{anchor} {{sid: {a}}}) CREATE " + (f"{t}-[:{thing_edge}]->(a)" if thing_fwd else f"(a)-[:{thing_edge}]->{t}"))
        g.q(f"MATCH (a:{anchor} {{sid: {a}}}) CREATE " + (f"{rec(case)}-[:{rec_edge}]->(a)" if rec_fwd else f"(a)-[:{rec_edge}]->{rec(case)}"))


def duel_round(g: Graph, rule: Rule, c: Condition, record: str, date_prop: str, cases: list[dict], tag: str) -> list[dict]:
    """Plant every case on one draft, run the rule once, judge each case."""
    for i, case in enumerate(cases):
        case["record"] = f"attack:{tag}-{i:03d}"
    with g.draft():
        (_plant_value if _value(c) else _plant_open)(g, c, record, date_prop, cases)
        g.q("COMMIT")
        blocked = rule.blocked(g)
    held = set(blocked["record"]) if len(blocked) else set()
    for case in cases:
        case["held"] = case["record"] in held
        case["should_hold"] = auditor(case, c)
        case["won"] = case["held"] != case["should_hold"]
    return cases


@dataclass(frozen=True)
class RepairedRule(Rule):
    """A rule plus repairs from the menu. Each repair tidies the stored dates before the rule's test runs."""
    repairs: tuple = ()
    start: str = ""
    end: str = ""

    def apply(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return df
        df = df.copy()
        cols = [x for x in (self.start, self.end, "date") if x in df.columns]
        if "unreadable_end_is_open" in self.repairs and self.end in df.columns:
            end = df[self.end]
            df[self.end] = end.where(end.isna() | end.astype(str).str.match(A_DATE.pattern), "9999-12-31")
        if "compare_by_day" in self.repairs:
            for col in cols:
                df[col] = df[col].where(df[col].isna(), df[col].astype(str).str.slice(0, 10))
        return super().apply(df)


class RepairedValueRule:
    """A value rule that ignores spaces around a stored word. Same shape as the learned rule it replaces."""
    when, candidates, defaults, probe = "", "", {}, None
    repairs = ("ignore_spaces",)

    def __init__(self, rule, c: Condition):
        self.c, self.record, self.date_prop, self.control = c, rule.record, rule.date_prop, rule.control
        self.code = rule.code + "_spaces_ok"
        self.description = rule.description.rstrip(".") + ", ignoring spaces around the stored word."

    def blocked(self, g: Graph) -> pd.DataFrame:
        c = self.c
        walk = "".join(f"--(x{i}:{lab})" for i, lab in enumerate(c.path[:-1])) + f"--(n:{c.path[-1]})"
        seen = g.q(f"MATCH (r:{self.record}){walk} RETURN r.sid AS record, n.{c.field_name} AS v")
        want = str(c.value).strip().casefold()
        ids = {rec for rec, v in zip(seen["record"], seen["v"]) if isinstance(v, str) and v.strip().casefold() == want}
        rows = g.q(f"MATCH (r:{self.record}) RETURN r.sid AS record, r.amount AS amount, r.{self.date_prop} AS date")
        return rows[rows["record"].isin(ids)]


def repair(rule: Rule, c: Condition, repairs: list[str]):
    """Apply repairs from the menu. Returns None when nothing new on the menu was picked."""
    have = tuple(getattr(rule, "repairs", ()))
    if _value(c):
        if "ignore_spaces" in repairs and not have and isinstance(c.value, str) and c.op == "is":
            return RepairedValueRule(rule, c)
        return None
    new = tuple(r for r in FOR_OPEN if r in repairs and r not in have)
    if not new:
        return None
    base = {f.name: getattr(rule, f.name) for f in fields(Rule)}
    said = rule.description.rstrip(".")
    if "blank_end_is_open" in new:
        base.update(code=rule.code + "_blank_ok", when=f"{c.start} <= date and (date < {c.end} or {c.end} == '')")
        said += ", counting a blank end date as still open"
    if "unreadable_end_is_open" in new:
        base["code"] += "_word_ok"
        said += ", counting an end date that is not a date as still open"
    if "compare_by_day" in new:
        base["code"] += "_by_day"
        said += ", comparing dates by day"
    return RepairedRule(**{**base, "description": said + "."}, repairs=have + new, start=c.start, end=c.end)
