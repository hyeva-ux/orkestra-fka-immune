"""Reproduce a reported failure from the records, and give a verdict backed by evidence."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .company import control_context, findings
from .db import Graph, quote

REAL, NOT_FOUND = "real failure", "not found in the records"


@dataclass
class Reproduction:
    finding: str
    control: str
    verdict: str
    records: pd.DataFrame            # the records that got past the check
    cited: pd.DataFrame              # records the audit itself cited
    context: pd.DataFrame            # requirement and regulation behind the check

    @property
    def count(self) -> int:
        return len(self.records)

    @property
    def amount(self) -> float:
        return float(self.records["amount"].sum()) if "amount" in self.records and self.count else 0.0

    def summary(self) -> str:
        if self.verdict != REAL:
            return f"{self.finding}: {self.verdict}"
        return (f"{self.finding}: {self.verdict}. {self.count} records got past check "
                f"'{self.control}', worth {self.amount:,.0f}.")


def reproduce(g: Graph, finding: str) -> Reproduction:
    """Find the check a finding is against, then every record that got past that check."""
    fs = findings(g)
    row = fs[fs["finding"] == finding]
    if row.empty:
        raise KeyError(f"no audit finding with code {finding!r}")
    control = row.iloc[0]["control"]
    records = g.q(
        f"MATCH (x)-[e:EXCEPTION_TO]->(k:Control {{code: {quote(control)}}}) "
        "RETURN x.sid AS record, labels(x)[0] AS label, x.amount AS amount, x.issued_date AS date, e.reason AS reason")
    cited = g.q(
        f"MATCH (x)-[:CITED_IN]->(f:AuditFinding {{code: {quote(finding)}}}) "
        "RETURN x.sid AS record, labels(x)[0] AS label")
    verdict = REAL if len(records) else NOT_FOUND
    return Reproduction(finding, control, verdict, records, cited, control_context(g, control))
