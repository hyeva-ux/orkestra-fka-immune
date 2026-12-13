"""Build the staff handbook the payment site shows, from the insurer dataset only: its procedures (SOP nodes) and
its written requirements (Requirement nodes, with the regulation or standard each one comes from). Nothing is invented."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from orkestra.db import Graph

g = Graph("insurance_claims")
edge = g.q("MATCH (r:Requirement)-[e]-(x:Regulation) RETURN type(e) AS t, count(*) AS n")
print(edge.to_dict("records"))
reqs = g.q("MATCH (r:Requirement)--(x:Regulation) RETURN r.name AS name, r.text AS text, x.name AS source")
sops = g.q("MATCH (s:SOP) RETURN s.name AS name, s.summary AS summary, s.instructions AS steps")
book = {"requirements": sorted(reqs.drop_duplicates("name").to_dict("records"), key=lambda r: (r["source"], r["name"])),
        "procedures": [{"name": r["name"], "summary": r["summary"], "steps": list(r["steps"]) if r["steps"] is not None else []}
                       for r in sops.sort_values("name").to_dict("records")]}
Path(__file__).resolve().parents[1].joinpath("backend", "handbook.json").write_text(json.dumps(book, indent=1, default=str))
print(len(book["requirements"]), "requirements,", len(book["procedures"]), "procedures")
print([r for r in book["requirements"] if "SIU" in r["name"] or "5 business" in r["name"]])
print(next(p for p in book["procedures"] if "issuing claim payments" in p["name"]))
