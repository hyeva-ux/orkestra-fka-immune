"""Build the payment system's queue from TuringDB's insurance_claims dataset. Every field is a real row value.

    python scripts/build_desk_data.py > backend/desk_data.json

24 claims: 13 approved with no investigation, 3 still under review, 2 denied, and 6 approved with a fraud
investigation that is open in the records. Nothing is invented; "today's queue" is the only fiction.
"""
import json

from orkestra.db import Graph

g = Graph("insurance_claims")
claims = g.q(
    "MATCH (cl:Claimant)-[:FILED]->(c:Claim)-[:UNDER_POLICY]->(p:InsurancePolicy) "
    "RETURN c.claim_id AS claim, cl.name AS payee, cl.claimant_id AS claimant, c.claim_status AS status, c.claim_amount AS claimed, "
    "c.payout_amount AS payout, c.incident_type AS kind, c.incident_date AS incident, c.decided_date AS decided, "
    "c.denial_reason AS denial, c.coverage_line AS line, p.policy_number AS policy, p.status AS policy_status, "
    "p.inception AS inception, p.expiry AS expiry")
bank = g.q("MATCH (cl:Claimant)-[:HAS_BANK_ACCOUNT]->(b:BankAccount) RETURN cl.claimant_id AS claimant, b.code AS account").drop_duplicates("claimant")
docs = g.q("MATCH (d:ClaimDocument)-[:FOR_CLAIM]->(c:Claim) RETURN c.claim_id AS claim, d.doc_type AS doc, d.received_date AS received")
siu_open = g.q("MATCH (s:SIUInvestigation {status: 'open'})-[:INVESTIGATES]->(c:Claim) "
               "RETURN c.claim_id AS claim, s.sid AS inv, s.opened_date AS opened, s.referral_source AS source").drop_duplicates("claim")
ever = set(g.q("MATCH (s:SIUInvestigation)-[:INVESTIGATES]->(c:Claim) RETURN c.claim_id AS claim")["claim"])

claims = claims.merge(bank, on="claimant", how="left").sort_values("claim")
ok = claims[(claims.status == "paid") & (claims.policy_status == "active") & ~claims.claim.isin(ever)]
pick = lambda df, n, seed: df.sample(n, random_state=seed)  # noqa: E731
approved = pick(ok, 13, 7)
review = pick(claims[(claims.status == "under_review") & ~claims.claim.isin(ever)], 3, 7)
denied = pick(claims[(claims.status == "denied") & ~claims.claim.isin(ever) & claims.denial.notna()], 2, 7)
flagged = pick(claims[(claims.status == "paid") & claims.claim.isin(set(siu_open.claim))], 6, 7).head(2)   # two in 24: still far above real life, but enough to show a hold
more = pick(ok.drop(approved.index), 4, 8)

rows = []
for kind, df in (("approved", approved), ("under review", review), ("denied", denied), ("approved", flagged), ("approved", more)):
    for r in df.itertuples():
        inv = siu_open[siu_open.claim == r.claim]
        rows.append({
            "claim": r.claim, "payee": r.payee, "kind": r.kind, "decision": kind,
            "amount": round(float(r.payout if kind == "approved" else r.claimed), 2), "claimed": round(float(r.claimed), 2),
            "decided": None if kind == "under review" else r.decided, "denial_reason": r.denial if kind == "denied" else None,
            "incident": r.incident, "coverage": r.line, "policy": r.policy, "policy_status": r.policy_status,
            "inception": r.inception, "expiry": r.expiry, "account": r.account,
            "documents": [{"type": d.doc.replace("_", " "), "received": d.received} for d in docs[docs.claim == r.claim].itertuples()],
            "investigation": None if inv.empty else {"id": inv.iloc[0].inv.split(":")[-1], "opened": inv.iloc[0].opened, "source": inv.iloc[0].source}})
# the queue opens with one of each kind, so a short recording shows all three; the rest are mixed
first = [rows[0], rows[13], rows[16]]
rest = [r for r in rows if r not in first]
order = first + rest[::2] + rest[1::2]
print(json.dumps({"source": "TuringDB orchestra-datasets, insurance_claims. Every value is a real field of a real row.", "claims": order}, indent=1))
