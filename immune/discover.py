"""Learn from outcomes: what do the records the company flagged have in common that normal ones lack?

No rule book and no language model are used here. The engine walks the graph around a kind of
record, builds simple candidate conditions from what it finds (something linked exists, something
linked had started by the record's date, something linked was open on the record's date) and scores
every candidate against the records the company itself marked as a problem.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import permutations

import pandas as pd

from .db import Graph
from .rules import Rule

# Labels that hold the answer rather than the evidence: governance records that point at the flagged
# records, and labels the dataset uses to mark ground truth. Looking at them would be cheating.
ANSWER_LABELS = {"Control", "AuditFinding", "Audit", "RemediationAction", "Dataset", "WorkItem", "FraudRing",
                 "Risk", "KPI", "SOP", "ProcessStep", "BusinessProcess", "Requirement", "Regulation", "Policy"}


@dataclass
class Condition:
    path: tuple[str, ...]            # labels walked from the record, e.g. ("Claim", "SIUInvestigation")
    kind: str                        # "exists", "started", "open" or "count"
    start: str | None = None
    end: str | None = None
    min_count: int | None = None     # for "count": this many distinct linked things or more
    stopped: int = 0
    missed: int = 0
    wrongly_blocked: int = 0
    blocked_ids: set = field(default_factory=set, repr=False)

    @property
    def clean(self) -> bool:
        return self.missed == 0 and self.wrongly_blocked == 0 and self.stopped > 0

    def score(self) -> int:
        return self.stopped - self.missed - self.wrongly_blocked

    def spoken(self) -> str:
        """The same condition in words a person would say aloud: 'SIUInvestigation' becomes 'SIU investigation'."""
        text = self.words()
        for lab in self.path:
            text = text.replace(lab, plain(lab))
        return re.sub(r"\s*\([^)]*\)", "", text).replace("the record's date", "the day of the record")

    def words(self) -> str:
        thing, via = self.path[-1], " through its ".join(self.path[:-1])
        where = f"linked through its {via}" if via else "linked to it"
        if self.kind == "count":
            return f"{self.min_count} or more different {thing} records are {where}"
        if self.kind == "exists":
            return f"a {thing} {where} exists"
        if self.kind == "started":
            return f"a {thing} {where} had {self.start} on or before the record's date"
        dates = f" ({self.start} reached, {self.end} not yet)" if self.start and self.end else ""
        return f"a {thing} {where} was open on the record's date{dates}"


def plain(label: str) -> str:
    """'BankAccount' -> 'bank account', 'SIUInvestigation' -> 'SIU investigation'."""
    parts = re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", label)
    return " ".join(w if w.isupper() and len(w) > 1 else w.lower() for w in parts)


def _labels(g: Graph) -> list[str]:
    return [x for x in g.q("CALL db.labels()")["label"] if x not in ANSWER_LABELS]


def _date_props(g: Graph) -> list[str]:
    p = g.q("CALL db.propertyTypes()")
    return [n for n, t in zip(p["propertyType"], p["valueType"]) if t == "String" and n.endswith("date")]


def _count(g: Graph, pattern: str) -> int:
    return int(g.q(f"MATCH {pattern} RETURN count(n) AS n").iloc[0]["n"])


def neighbours(g: Graph, record: str, hops: int = 2, cap: int = 20) -> list[tuple[str, ...]]:
    """Label paths reachable from the record label. Skips hubs that would multiply rows past cap x records."""
    total = _count(g, f"(n:{record})")
    labels, paths = _labels(g), []
    first = [a for a in labels if a != record and 0 < _count(g, f"(r:{record})--(n:{a})") <= cap * total]
    paths += [(a,) for a in first]
    if hops > 1:
        for a in first:
            for b in labels:
                if b in (record, a):
                    continue
                if 0 < _count(g, f"(r:{record})--(a:{a})--(n:{b})") <= cap * total:
                    paths.append((a, b))
    return paths


def date_fields(g: Graph, labels: set[str]) -> dict[str, list[str]]:
    """Which date fields each kind of record carries. Detectives need these to guess about timing."""
    dates = _date_props(g)
    return {lab: [p for p in dates if _count(g, f"(n:{lab}) WHERE n.{p} IS NOT NULL") > 0] for lab in sorted(labels)}


def discover(g: Graph, record: str, date_prop: str, bad: set[str], hops: int = 2, top: int = 10) -> list[Condition]:
    """Score every candidate condition against the flagged records. Best first."""
    universe = g.q(f"MATCH (r:{record}) RETURN r.sid AS record, r.{date_prop} AS date")
    all_ids, dates = set(universe["record"]), _date_props(g)
    out: list[Condition] = []

    def add(path, kind, ids, start=None, end=None):
        ids = set(ids)
        out.append(Condition(path, kind, start, end, stopped=len(ids & bad), missed=len(bad - ids),
                             wrongly_blocked=len(ids - bad), blocked_ids=ids))

    for path in neighbours(g, record, hops):
        last = path[-1]
        props = [p for p in dates if _count(g, f"(n:{last}) WHERE n.{p} IS NOT NULL") > 0]
        walk = "".join(f"--(x{i}:{lab})" for i, lab in enumerate(path[:-1])) + f"--(n:{last})"
        cols = "".join(f", n.{p} AS {p}" for p in props)
        rows = g.q(f"MATCH (r:{record}){walk} RETURN r.sid AS record, r.{date_prop} AS date{cols}")
        if rows.empty:
            continue
        add(path, "exists", rows["record"])
        for p in props:
            add(path, "started", rows[rows[p].notna() & (rows[p] <= rows["date"])]["record"], p)
        for p, q in permutations(props, 2):
            started = rows[p].notna() & (rows[p] <= rows["date"])
            not_ended = rows[q].isna() | (rows["date"] < rows[q])
            add(path, "open", rows[started & not_ended]["record"], p, q)
    out = [c for c in out if c.stopped > 0 and c.blocked_ids != all_ids]
    out.sort(key=lambda c: (-c.score(), c.wrongly_blocked, len(c.path), c.kind != "open"))
    return out[:top]


def _ident(x: str) -> str:
    if not isinstance(x, str) or not x.isidentifier():
        raise ValueError(f"not a valid name: {x!r}")
    return x


def score_guess(g: Graph, record: str, date_prop: str, bad: set[str], guess: dict) -> Condition:
    """Score one guess from a detective. The guess is data, never code: every name is validated first."""
    path = tuple(_ident(x) for x in guess.get("path", []))
    kind = guess.get("kind")
    if not path or len(path) > 3 or kind not in ("exists", "started", "open", "count"):
        raise ValueError("a guess needs a path of 1 to 3 labels and a kind of exists, started, open or count")
    known = set(g.q("CALL db.labels()")["label"])
    for lab in path:
        if lab not in known:
            raise ValueError(f"no such kind of record: {lab}")
        if lab in ANSWER_LABELS:
            raise ValueError(f"{lab} holds the answer, not the evidence: not allowed")
    walk = "".join(f"--(x{i}:{lab})" for i, lab in enumerate(path[:-1])) + f"--(n:{path[-1]})"
    c = Condition(path, kind)
    if kind == "count":
        c.min_count = int(guess.get("min_count", 2))
        if c.min_count < 2:
            raise ValueError("min_count must be 2 or more")
        rows = g.q(f"MATCH (r:{_ident(record)}){walk} RETURN r.sid AS record, count(DISTINCT n) AS things")
        ids = set(rows[rows["things"] >= c.min_count]["record"]) if len(rows) else set()
    else:
        props = [_ident(guess[k]) for k in ("start", "end") if guess.get(k)]
        if kind == "started" and len(props) < 1 or kind == "open" and len(props) < 2:
            raise ValueError(f"a '{kind}' guess needs its date fields")
        unknown = [p for p in props if p not in _date_props(g)]
        if unknown:
            raise ValueError(f"not a date field in this company's records: {unknown[0]}")
        cols = "".join(f", n.{p} AS {p}" for p in props)
        rows = g.q(f"MATCH (r:{_ident(record)}){walk} RETURN r.sid AS record, r.{_ident(date_prop)} AS date{cols}")
        if rows.empty:
            ids = set()
        elif kind == "exists":
            ids = set(rows["record"])
        else:
            c.start = props[0]
            keep = rows[c.start].notna() & (rows[c.start] <= rows["date"])
            if kind == "open":
                c.end = props[1]
                keep &= rows[c.end].isna() | (rows["date"] < rows[c.end])
            ids = set(rows[keep]["record"])
    c.stopped, c.missed, c.wrongly_blocked, c.blocked_ids = len(ids & bad), len(bad - ids), len(ids - bad), ids
    return c


def to_rule(c: Condition, record: str, date_prop: str, control: str) -> Rule:
    """Turn a learned condition into a rule the backtest and the red team can run."""
    walk = "".join(f"--(x{i}:{lab})" for i, lab in enumerate(c.path[:-1])) + f"--(n:{c.path[-1]})"
    if c.kind == "count":
        return Rule(code="learned_" + "_".join(x.lower() for x in c.path) + f"_count{c.min_count}", control=control,
                    description=f"Hold the record when {c.words()}.",
                    candidates=f"MATCH (r:{record}){walk} RETURN r.sid AS record, r.amount AS amount, "
                               f"r.{date_prop} AS date, count(DISTINCT n) AS things",
                    when=f"things >= {int(c.min_count)}")
    extra = "".join(f", n.{p} AS {p}" for p in (c.start, c.end) if p)
    when = {"exists": "date == date", "started": f"{c.start} <= date",
            "open": f"{c.start} <= date and date < {c.end}"}[c.kind]
    return Rule(code="learned_" + "_".join(x.lower() for x in c.path) + "_" + c.kind, control=control,
                description=f"Hold the record when {c.words()}.",
                candidates=f"MATCH (r:{record}){walk} RETURN r.sid AS record, r.amount AS amount, "
                           f"r.{date_prop} AS date{extra}",
                when=when, defaults={c.end: "9999-12-31"} if c.end else {})
