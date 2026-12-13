"""Harbourline Mutual's shared documents: a separate site from the payment system, the way a company keeps its
handbook in a document store. The one document here is built only from the insurer dataset's own procedures and
written requirements (see scripts/build_handbook.py)."""
import json
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, RedirectResponse

docs = FastAPI(title="Harbourline documents")
BOOK = json.loads((Path(__file__).parent / "handbook.json").read_text())
CSS = """body{margin:0;background:#F1F3F4;font:16px/1.6 Georgia,'Times New Roman',serif;color:#202124}
.bar{background:#fff;border-bottom:1px solid #DADCE0;padding:12px 22px;font:500 15px/1.3 system-ui,sans-serif;display:flex;gap:14px;align-items:center}
.bar i{width:26px;height:32px;border-radius:3px;background:#12304D;display:block}.bar span{color:#5F6368;font-weight:400;font-size:13px}
.sheet{max-width:820px;margin:26px auto 60px;background:#fff;border:1px solid #DADCE0;padding:64px 76px;box-shadow:0 1px 3px rgba(60,64,67,.15)}
h1{font-size:30px;margin:0 0 6px}h2{font-size:22px;margin:38px 0 8px;border-bottom:1px solid #DADCE0;padding-bottom:6px}h3{font-size:17px;margin:24px 0 4px}
p.meta{color:#5F6368;font:14px/1.4 system-ui,sans-serif;margin:0 0 20px}ul,ol{margin:6px 0 10px;padding-left:24px}li{margin:3px 0}"""


@docs.get("/", include_in_schema=False)
def home():
    return RedirectResponse("/d/claims-and-payments-handbook")


@docs.get("/d/claims-and-payments-handbook", response_class=HTMLResponse)
def handbook():
    prefix = "Staging · " if "ORKESTRA_STAGING_WORKSPACE" in os.environ else ""
    by_source: dict = {}
    for r in BOOK["requirements"]:
        by_source.setdefault(r["source"], []).append(r)
    reqs = "".join(f"<h3>{src}</h3><ul>" + "".join(f'<li><b>{r["name"]}.</b> {r["text"]}</li>' for r in rows) + "</ul>"
                   for src, rows in by_source.items())
    procs = "".join(f'<h3>{p["name"]}</h3><p>{p["summary"]}</p><ol>' + "".join(f"<li>{s}</li>" for s in p["steps"]) + "</ol>"
                    for p in BOOK["procedures"])
    return HTMLResponse(
        f"<!doctype html><meta charset=utf-8><title>{prefix}Claims and payments handbook · Harbourline Mutual</title><style>{CSS}</style>"
        f"<div class=bar><i></i><div>{prefix}Claims and payments handbook<br><span>Harbourline Mutual · shared with Claims operations · view only</span></div></div>"
        "<main class=sheet><h1>Claims and payments handbook</h1><p class=meta>Harbourline Mutual. For claims, payments and special investigations staff.</p>"
        f"<h2>Part 1. What we are required to do</h2>{reqs}<h2>Part 2. How we do it</h2>{procs}</main>")
