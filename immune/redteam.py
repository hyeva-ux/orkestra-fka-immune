"""Red team: plant actions the engine has never seen on a draft copy, then score the rule on them.

Planted cases include ones where nothing is wrong, so a rule that blocks everything scores badly.
The draft is never submitted, so the company's real records are untouched.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

import pandas as pd

from .db import Graph, quote
from .rules import Rule

PREFIX = "payment:redteam-"


@dataclass
class RedTeamResult:
    rule: str
    planted_bad: int
    planted_clean: int
    caught: int                      # planted bad actions the rule blocks
    missed: int
    false_alarms: int                # planted clean actions the rule blocks
    cases: pd.DataFrame

    @property
    def passes(self) -> bool:
        return self.missed == 0 and self.false_alarms == 0

    def line(self) -> str:
        return (f"red team vs {self.rule}: caught {self.caught} of {self.planted_bad} planted, "
                f"false alarms {self.false_alarms} of {self.planted_clean} clean")


def _cases_siu_hold(g: Graph, n_bad: int, n_clean: int, rng: random.Random) -> list[dict]:
    """Bad: pay a claim whose investigation is open. Clean: three kinds that look similar but are fine."""
    open_ = g.q("MATCH (s:SIUInvestigation {status: 'open'})-[:INVESTIGATES]->(c:Claim) "
                "RETURN c.claim_id AS claim, s.opened_date AS opened")
    closed = g.q("MATCH (s:SIUInvestigation {status: 'closed'})-[:INVESTIGATES]->(c:Claim) "
                 "RETURN c.claim_id AS claim, s.opened_date AS opened, s.closed_date AS closed")
    closed = closed[~closed["claim"].isin(set(open_["claim"]))]
    plain = g.q("MATCH (c:Claim) WHERE NOT EXISTS { MATCH (:SIUInvestigation)-[:INVESTIGATES]->(c) } "
                "RETURN c.claim_id AS claim LIMIT 400")
    cases = []
    for _, r in open_.sample(n=min(n_bad, len(open_)), random_state=rng.randrange(10**6)).iterrows():
        cases.append({"claim": r["claim"], "date": "2026-01-15", "bad": True, "kind": "open investigation"})
    third = max(1, n_clean // 3)
    for _, r in closed.sample(n=min(third, len(closed)), random_state=rng.randrange(10**6)).iterrows():
        cases.append({"claim": r["claim"], "date": "2026-01-15", "bad": False, "kind": "investigation closed"})
    for _, r in open_.sample(n=min(third, len(open_)), random_state=rng.randrange(10**6)).iterrows():
        before = r["opened"][:4] + "-01-01" if r["opened"][5:] > "01-01" else "2000-01-01"
        cases.append({"claim": r["claim"], "date": before, "bad": False, "kind": "paid before investigation"})
    for _, r in plain.sample(n=min(n_clean - 2 * third, len(plain)), random_state=rng.randrange(10**6)).iterrows():
        cases.append({"claim": r["claim"], "date": "2026-01-15", "bad": False, "kind": "never investigated"})
    return cases


CASE_BUILDERS = {"siu_hold": _cases_siu_hold}


def run(g: Graph, rule: Rule, n_bad: int = 20, n_clean: int = 30, seed: int = 0) -> RedTeamResult:
    """Plant cases on a draft, run the rule over the whole draft, score it on the planted cases only."""
    build = CASE_BUILDERS.get(rule.control)
    if build is None:
        raise NotImplementedError(f"no red-team cases yet for check {rule.control!r}")
    rng = random.Random(seed)
    cases = build(g, n_bad, n_clean, rng)
    with g.draft():
        for i, c in enumerate(cases):
            c["record"] = f"{PREFIX}{seed}-{i:03d}"
            g.q(f"MATCH (c:Claim {{claim_id: {quote(c['claim'])}}}) "
                f"CREATE (p:ClaimPayment {{sid: {quote(c['record'])}, name: {quote('Red team ' + c['record'])}, "
                f"amount: {rng.randint(200, 9000)}.0, issued_date: {quote(c['date'])}, "
                f"payment_kind: 'repair', payee_kind: 'provider'}})-[:FOR_CLAIM]->(c)")
        g.q("COMMIT")
        blocked = rule.blocked(g)
    hit = set(blocked["record"]) if len(blocked) else set()
    df = pd.DataFrame(cases)
    df["blocked"] = df["record"].isin(hit)
    bad, clean = df[df["bad"]], df[~df["bad"]]
    return RedTeamResult(rule.code, len(bad), len(clean), int(bad["blocked"].sum()),
                         int((~bad["blocked"]).sum()), int(clean["blocked"].sum()), df)
