"""A fix is a Rule: a query that gathers candidate records plus a plain condition that says which to block.

The condition is code, not AI judgment. Agents may write rules; only this module evaluates them.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .db import Graph, quote


@dataclass(frozen=True)
class Rule:
    code: str
    control: str                     # the check this rule enforces
    description: str                 # one plain sentence
    candidates: str                  # Cypher returning at least: record, amount, date
    when: str                        # pandas query expression over the candidate columns
    defaults: dict = field(default_factory=dict)   # values for missing fields before `when` runs
    probe: str | None = None         # Cypher with {claim} placeholder, for checking one new action live

    def blocked(self, g: Graph) -> pd.DataFrame:
        """Every record in history that this rule would have blocked."""
        df = g.q(self.candidates)
        return self.apply(df)

    def apply(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty:
            return df
        df = df.fillna(self.defaults) if self.defaults else df
        return df.query(self.when).drop_duplicates("record")


# ---- rule library for the insurer -------------------------------------------------------------

SIU_HOLD = Rule(
    code="siu_hold_open_case",
    control="siu_hold",
    description="Block any payment issued while a fraud investigation on its claim is open.",
    candidates=(
        "MATCH (s:SIUInvestigation)-[:INVESTIGATES]->(c:Claim)<-[:FOR_CLAIM]-(p:ClaimPayment) "
        "RETURN p.sid AS record, p.amount AS amount, p.issued_date AS date, c.claim_id AS claim, "
        "s.sid AS investigation, s.opened_date AS opened, s.closed_date AS closed"),
    when="opened <= date and date < closed",
    defaults={"closed": "9999-12-31"},
    probe=(
        "MATCH (s:SIUInvestigation)-[:INVESTIGATES]->(c:Claim {{claim_id: {claim}}}) "
        "RETURN s.sid AS investigation, s.opened_date AS opened, s.closed_date AS closed"),
)


def shared_account(threshold: int) -> Rule:
    """Flag a payment to a bank account that `threshold` or more claimants share."""
    return Rule(
        code=f"shared_account_{threshold}",
        control="shared_account",
        description=f"Block any payment to a bank account shared by {threshold} or more claimants.",
        candidates=(
            "MATCH (p:ClaimPayment)-[:PAID_TO]->(b:BankAccount)<-[:HAS_BANK_ACCOUNT]-(cl:Claimant) "
            "RETURN p.sid AS record, p.amount AS amount, p.issued_date AS date, b.code AS account, "
            "count(DISTINCT cl) AS holders"),
        when=f"holders >= {int(threshold)}",
    )


def check_one(g: Graph, rule: Rule, claim: str, date: str) -> dict:
    """Live gate: would this rule block a new action on `claim` dated `date`? Returns the evidence."""
    if not rule.probe:
        raise ValueError(f"rule {rule.code} has no live probe")
    df = g.q(rule.probe.format(claim=quote(claim)))
    if df.empty:
        return {"blocked": False, "rule": rule.code, "evidence": []}
    df = df.assign(date=date, record="new", amount=0.0)
    hits = rule.apply(df)
    return {"blocked": not hits.empty, "rule": rule.code, "reason": rule.description if not hits.empty else "",
            "evidence": hits.drop(columns=["record", "amount"]).to_dict("records")}
