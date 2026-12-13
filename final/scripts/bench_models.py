"""Time each model on one real detective turn: seconds, valid JSON or not, and how the guess scored."""
import json
import sys
import time

from orkestra.db import Graph
from orkestra.discover import date_fields, neighbours, score_guess
from orkestra.model import LiveModel
from orkestra.orchestra import ANGLES, ROLES
from orkestra.reproduce import reproduce

g = Graph("insurance_claims")
bad = set(reproduce(g, sys.argv[1]).records["record"])
paths = [list(p) for p in neighbours(g, "ClaimPayment")]
fields = {k: v for k, v in date_fields(g, {p[-1] for p in paths}).items() if v}
for name in sys.argv[2:]:
    for seat in (0, 1):
        m = LiveModel(model=name)
        payload = {"round": 1, "seat": seat, "angle": ANGLES[seat], "record": "ClaimPayment", "paths": paths,
                   "date_fields": fields, "flagged": len(bad), "total": 15596, "scored_so_far": []}
        t = time.time()
        try:
            guess = m._ask(ROLES["detective"], payload)
            c = score_guess(g, "ClaimPayment", "issued_date", bad, guess)
            out = f"ok  stops {c.stopped}, wrong {c.wrongly_blocked}: {c.words()[:70]}"
        except Exception as exc:  # noqa: BLE001
            out = f"FAIL {str(exc)[:60]}"
        print(f"{name:<38} seat {seat} {time.time() - t:6.1f}s  out_tokens {m.tokens_out:5d}  {out}", flush=True)
