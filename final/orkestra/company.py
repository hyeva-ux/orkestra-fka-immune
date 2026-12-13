"""Read the layer every company graph shares: regulations, checks, audit findings and their fixes."""
from __future__ import annotations

import pandas as pd

from .db import Graph, quote


def findings(g: Graph) -> pd.DataFrame:
    """Every audit finding with the check it is against and the state of the promised fix."""
    return g.q(
        "MATCH (f:AuditFinding)-[:AGAINST]->(k:Control) "
        "OPTIONAL MATCH (rem:RemediationAction)-[:ADDRESSES]->(f) "
        "RETURN f.code AS finding, f.severity AS severity, f.text AS text, k.code AS control, "
        "k.name AS control_name, k.kind AS kind, k.effectiveness AS effectiveness, "
        "rem.name AS fix, rem.status AS fix_status, rem.due AS fix_due ORDER BY finding")


def control_context(g: Graph, control: str) -> pd.DataFrame:
    """The requirement and regulation behind a check."""
    return g.q(
        f"MATCH (k:Control {{code: {quote(control)}}}) "
        "OPTIONAL MATCH (q:Requirement)-[:SATISFIED_BY]->(k) "
        "OPTIONAL MATCH (reg:Regulation)-[:HAS_REQUIREMENT]->(q) "
        "RETURN k.code AS control, k.name AS control_name, k.effectiveness AS effectiveness, "
        "q.name AS requirement, q.text AS requirement_text, reg.name AS regulation, reg.authority AS authority")


def exceptions_by_control(g: Graph) -> pd.DataFrame:
    """How many records got past each check, by record type."""
    return g.q("MATCH (x)-[:EXCEPTION_TO]->(k:Control) "
               "RETURN k.code AS control, labels(x)[0] AS record_label, count(x) AS records ORDER BY records DESC")
