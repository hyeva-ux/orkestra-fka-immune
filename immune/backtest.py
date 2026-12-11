"""Backtest a rule on history: what would it have stopped, missed and wrongly blocked?"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .db import Graph
from .rules import Rule


@dataclass
class BacktestResult:
    rule: str
    universe: int                    # every record of this kind in history
    bad: int                         # records that really got past the check
    stopped: int                     # bad records the rule blocks
    missed: int                      # bad records the rule lets through
    wrongly_blocked: int             # normal records the rule blocks
    amount_stopped: float
    amount_wrongly_blocked: float
    by_month: pd.DataFrame           # stopped / wrongly blocked per month, for the timeline

    @property
    def passes(self) -> bool:
        return self.bad > 0 and self.missed == 0 and self.wrongly_blocked == 0

    def score(self) -> float:
        """Higher is better. A wrong block costs as much as a miss."""
        return self.stopped - self.missed - self.wrongly_blocked

    def line(self) -> str:
        normal = self.universe - self.bad
        return (f"{self.rule}: stopped {self.stopped} of {self.bad} ({self.amount_stopped:,.0f}), "
                f"missed {self.missed}, wrongly blocked {self.wrongly_blocked} of {normal:,} normal")


def backtest(g: Graph, rule: Rule, bad: pd.DataFrame, universe: int) -> BacktestResult:
    """`bad` is the reproduced failure (columns: record, amount). `universe` is the record count."""
    blocked = rule.blocked(g)
    bad_ids, blocked_ids = set(bad["record"]), set(blocked["record"]) if len(blocked) else set()
    stopped, missed, wrong = bad_ids & blocked_ids, bad_ids - blocked_ids, blocked_ids - bad_ids
    amt = lambda df, ids: float(df[df["record"].isin(ids)]["amount"].sum()) if len(df) else 0.0  # noqa: E731
    if len(blocked):
        b = blocked.assign(month=blocked["date"].str.slice(0, 7), is_bad=blocked["record"].isin(bad_ids))
        by_month = (b.groupby("month")["is_bad"].agg(stopped="sum", blocked="count").reset_index()
                    .assign(wrongly_blocked=lambda d: d["blocked"] - d["stopped"]).drop(columns="blocked"))
    else:
        by_month = pd.DataFrame(columns=["month", "stopped", "wrongly_blocked"])
    return BacktestResult(rule.code, universe, len(bad_ids), len(stopped), len(missed), len(wrong),
                        amt(blocked, stopped), amt(blocked, wrong), by_month)


def best(results: list[BacktestResult]) -> BacktestResult:
    """Pick the version that stops the most with the fewest wrong blocks."""
    return max(results, key=lambda r: (r.score(), -r.wrongly_blocked))


def count_records(g: Graph, label: str) -> int:
    if not label.isidentifier():
        raise ValueError(label)
    return int(g.q(f"MATCH (x:{label}) RETURN count(x) AS n").iloc[0]["n"])
