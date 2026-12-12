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


# Fields that state the answer outright. A detective may not read them.
ANSWER_FIELDS = {"is_fraud"}
OPS = {"at_least": "is {v} or more", "at_most": "is {v} or less", "is": "is {v}", "contains": "includes {v}"}


@dataclass
class Condition:
    path: tuple[str, ...]            # labels walked from the record, e.g. ("Claim", "SIUInvestigation")
    kind: str                        # "exists", "started", "open" or "count"
    start: str | None = None
    end: str | None = None
    min_count: int | None = None     # for "count": this many distinct linked things or more
    field_name: str | None = None    # for "value": a detail on the linked record, e.g. red_flags
    op: str | None = None            # at_least, at_most, is, contains
    value: object = None
    parts: tuple = ()                # for "all_of": the conditions that must all hold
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
        for lab in set(self.path) | {x for p in self.parts for x in p.path}:
            text = text.replace(lab, plain(lab))
        return re.sub(r"\s*\([^)]*\)", "", text).replace("the record's date", "the day of the record")

    def words(self) -> str:
        if self.kind == "all_of":
            return " and ".join(p.words() for p in self.parts)
        if self.kind == "value":
            via = " through its ".join(self.path[:-1])
            what = OPS[self.op].format(v=self.value)
            nice = self.field_name.replace("_", " ")
            many = isinstance(self.value, (int, float)) and not isinstance(self.value, bool) and self.op in ("at_least", "at_most")
            if many and isinstance(self.value, int) and nice.endswith("s") and self.op == "at_least":
                return f"the {self.path[-1]}{' linked through its ' + via if via else ''} has {self.value} or more {nice}"
            return f"the {self.path[-1]}{' linked through its ' + via if via else ''} has {nice} that {what}" if not many else \
                f"the {self.path[-1]}{' linked through its ' + via if via else ''} has {nice} of {self.value} or {'more' if self.op == 'at_least' else 'less'}"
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


def detail_fields(g: Graph, labels: set[str]) -> dict[str, dict[str, str]]:
    """The ordinary details each kind of record carries (numbers, yes/no, lists, short text), for 'value' guesses.
    Identifiers, names, dates and answer fields are left out."""
    out = {}
    for lab in sorted(labels):
        try:
            every = sorted({k for ks in g.q(f"MATCH (n:{lab}) RETURN keys(n) AS k LIMIT 300")["k"] for k in ks})
            keys = [k for k in every
                    if k not in ANSWER_FIELDS and k not in ("sid", "name", "code") and not k.endswith(("_id", "date", "_due"))]
            if not keys:
                continue
            sample = {}
            for k in keys:           # one field at a time: records of one kind do not all carry the same fields
                try:
                    sample[k] = list(g.q(f"MATCH (n:{lab}) WHERE n.{k} IS NOT NULL RETURN n.{k} AS v LIMIT 60")["v"])
                except Exception:  # noqa: BLE001
                    sample[k] = []
        except Exception:  # noqa: BLE001
            continue
        kinds = {}
        for k in keys:
            vals = [v for v in sample[k] if v is not None and not (isinstance(v, float) and v != v)]
            if not vals:
                continue
            v = vals[0]
            if isinstance(v, (bool,)) or type(v).__name__ in ("bool", "bool_"):
                kinds[k] = "yes/no"
            elif isinstance(v, (int, float)) or "int" in type(v).__name__ or "float" in type(v).__name__:
                kinds[k] = "number"
            elif isinstance(v, str):
                options = sorted({str(x) for x in vals})
                if len(options) <= 8:
                    kinds[k] = "one of: " + ", ".join(options)
            elif hasattr(v, "__len__"):
                kinds[k] = "list of text (use at_least on how many, or contains)"
        if kinds:
            out[lab] = kinds
    return out


def contrasts(g: Graph, record: str, bad: set[str], paths: list, details: dict, top: int = 10) -> list[dict]:
    """What the explorer notices before anyone guesses: details that look different on the flagged records than on
    the rest. Plain counting over allowed fields only. These are leads for the detectives, not rules."""
    found, n_bad = [], len(bad)
    total = int(g.q(f"MATCH (r:{_ident(record)}) RETURN count(r) AS n")["n"][0])
    n_ok = max(total - n_bad, 1)
    for path in paths:
        fields = details.get(path[-1])
        if not fields or len(path) > 2:
            continue
        walk = "".join(f"--(x{i}:{lab})" for i, lab in enumerate(path[:-1])) + f"--(n:{path[-1]})"
        try:
            rows = g.q(f"MATCH (r:{_ident(record)}){walk} RETURN r.sid AS record, " + ", ".join(f"n.{k} AS {k}" for k in fields))
        except Exception:  # noqa: BLE001
            continue
        if rows.empty:
            continue
        is_bad = rows["record"].isin(bad)

        def note(name, op, value, mask):
            hit = set(rows[mask]["record"])
            b, o = len(hit & bad), len(hit - bad)
            gap = b / max(n_bad, 1) - o / n_ok
            if b and abs(gap) >= 0.25:
                found.append({"gap": round(gap, 2), "path": list(path), "field": name, "op": op, "value": value,
                              "flagged_with_it": b, "flagged": n_bad, "normal_with_it": o, "normal": n_ok})

        for name, kind in fields.items():
            col = rows[name]
            if kind == "yes/no":
                note(name, "is", True, pd.Series([(not pd.isna(v)) and bool(v) for v in col], index=col.index))
            elif kind.startswith("one of"):
                for opt in kind[8:].split(", "):
                    note(name, "is", opt, col.astype(str) == opt)
            elif kind.startswith("list"):
                size = pd.Series([len(v) if hasattr(v, "__len__") else 0 for v in col], index=col.index)
                for k in (1, 2, 3, 4):
                    note(name, "at_least", k, size >= k)
            elif kind == "number":
                nums = pd.to_numeric(col, errors="coerce")
                if nums[is_bad].notna().any():
                    for q in (0.25, 0.5, 0.75):
                        cut = float(nums[is_bad].quantile(q))
                        note(name, "at_least", round(cut, 2), nums >= cut)
    found.sort(key=lambda f: -abs(f["gap"]))
    seen, out = set(), []
    for f in found:          # one lead per field, the sharpest
        key = (tuple(f["path"]), f["field"])
        if key not in seen:
            seen.add(key)
            out.append(f)
    return out[:top]


def _value_ids(g: Graph, record: str, c: Condition) -> set:
    walk = "".join(f"--(x{i}:{lab})" for i, lab in enumerate(c.path[:-1])) + f"--(n:{c.path[-1]})"
    rows = g.q(f"MATCH (r:{_ident(record)}){walk} RETURN r.sid AS record, n.{_ident(c.field_name)} AS v")
    hit = set()
    for rec, v in zip(rows["record"], rows["v"]):
        if v is None or (isinstance(v, float) and v != v):
            continue
        is_list = hasattr(v, "__len__") and not isinstance(v, str)
        try:
            if c.op == "contains":
                ok = is_list and str(c.value) in [str(x) for x in v]
            elif c.op == "is":
                ok = (str(v).lower() == str(c.value).lower()) or (not is_list and not isinstance(v, str) and float(v) == float(c.value))
            else:
                n = len(v) if is_list else float(v)
                ok = n >= float(c.value) if c.op == "at_least" else n <= float(c.value)
        except (TypeError, ValueError):
            ok = False
        if ok:
            hit.add(rec)
    return hit


def score_guess(g: Graph, record: str, date_prop: str, bad: set[str], guess: dict) -> Condition:
    """Score one guess from a detective. The guess is data, never code: every name is validated first."""
    kind = guess.get("kind")
    if kind == "all_of":
        parts = guess.get("parts") or []
        if len(parts) != 2 or any((p or {}).get("kind") == "all_of" for p in parts):
            raise ValueError("all_of needs exactly two simple guesses in parts")
        made = tuple(score_guess(g, record, date_prop, bad, p) for p in parts)
        ids = made[0].blocked_ids & made[1].blocked_ids
        c = Condition(made[0].path, "all_of", parts=made)
        c.stopped, c.missed, c.wrongly_blocked, c.blocked_ids = len(ids & bad), len(bad - ids), len(ids - bad), ids
        return c
    path = tuple(_ident(x) for x in guess.get("path", []))
    if not path or len(path) > 3 or kind not in ("exists", "started", "open", "count", "value"):
        raise ValueError("a guess needs a path of 1 to 3 labels and a kind of exists, started, open, count, value or all_of")
    if kind == "value":
        for lab in path:
            if lab in ANSWER_LABELS:
                raise ValueError(f"{lab} holds the answer, not the evidence: not allowed")
        name, op, value = _ident(guess.get("field", "")), guess.get("op"), guess.get("value")
        if name in ANSWER_FIELDS:
            raise ValueError(f"{name} states the answer: not allowed")
        if op not in OPS or value is None or isinstance(value, (dict, list)):
            raise ValueError("a value guess needs field, op (at_least, at_most, is, contains) and a single value")
        if name not in detail_fields(g, {path[-1]}).get(path[-1], {}):
            raise ValueError(f"{path[-1]} has no usable detail called {name}")
        c = Condition(path, "value", field_name=name, op=op, value=value if isinstance(value, (int, float, bool)) else str(value)[:60])
        ids = _value_ids(g, record, c)
        c.stopped, c.missed, c.wrongly_blocked, c.blocked_ids = len(ids & bad), len(bad - ids), len(ids - bad), ids
        return c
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


class LearnedRule:
    """A rule built from a 'value' or 'all_of' condition. Same shape as Rule where the rest of the code needs it."""
    when, candidates, defaults, probe = "", "", {}, None

    def __init__(self, c: Condition, record: str, date_prop: str, control: str):
        self.c, self.record, self.date_prop, self.control = c, record, date_prop, control
        self.code = "learned_" + re.sub(r"[^a-z0-9]+", "_", c.words().lower())[:70].strip("_")
        self.description = f"Hold the record when {c.words()}."

    def _ids(self, g: Graph, c: Condition) -> set:
        if c.kind == "all_of":
            return self._ids(g, c.parts[0]) & self._ids(g, c.parts[1])
        if c.kind == "value":
            return _value_ids(g, self.record, c)
        hit = to_rule(c, self.record, self.date_prop, self.control).blocked(g)
        return set(hit["record"]) if len(hit) else set()

    def blocked(self, g: Graph) -> pd.DataFrame:
        ids = self._ids(g, self.c)
        rows = g.q(f"MATCH (r:{self.record}) RETURN r.sid AS record, r.amount AS amount, r.{self.date_prop} AS date")
        return rows[rows["record"].isin(ids)]


def to_rule(c: Condition, record: str, date_prop: str, control: str):
    """Turn a learned condition into a rule the backtest and the red team can run."""
    if c.kind in ("value", "all_of"):
        return LearnedRule(c, record, date_prop, control)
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
