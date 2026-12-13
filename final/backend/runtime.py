"""Process-wide state for one hackathon demo instance and its payment desk."""
import json
import os
import urllib.request
from pathlib import Path

from .demo_auth import desk_credentials

ROOT = Path(__file__).parent.parent
FRONTEND = ROOT / "frontend"
STAGING = "ORKESTRA_STAGING_WORKSPACE" in os.environ
PREVIEW = STAGING or os.getenv("ORKESTRA_PREVIEW") == "1"
PRIVATE = STAGING or (not PREVIEW and os.getenv("ORKESTRA_PRIVATE") == "1")
LOCAL_DESK = "http://127.0.0.1:8766"
DESK_URL = LOCAL_DESK if PREVIEW and not STAGING else os.getenv("DESK_URL", LOCAL_DESK).rstrip("/")
if STAGING:
    desk_credentials(DESK_URL)  # Fail before serving requests or resetting any queue.
board = {"run": 0, "entries": [], "running": False}     # the orchestra's shared board
flow = {"learned": None, "confirmed": False, "db": "starting", "note": "", "question": None, "answer": None}


def saved_walkthrough():
    learned = json.loads((ROOT / "procedures" / "learned_pay_claim.json").read_text())
    return {**learned, "origin": "sample", "source": "the saved sample walkthrough"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A desk redirect must never replay an authenticated operation elsewhere."""
    def redirect_request(self, *args, **kwargs):
        return None


def desk(path: str, body: dict | None = None):
    """Call the company's payment system."""
    req = urllib.request.Request(DESK_URL + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"}, method="POST" if body is not None else "GET")
    if PRIVATE:
        token = desk_credentials(DESK_URL)["password"]
        req.add_unredirected_header("Authorization", "Bearer " + token)
        open_request = urllib.request.build_opener(NoRedirect()).open
    else:
        open_request = urllib.request.urlopen
    with open_request(req, timeout=60) as resp:
        return json.load(resp)


def _key() -> str | None:
    if PREVIEW:
        return None
    from orkestra.model import connection, settings
    pair = connection(settings())
    return pair[1] if pair else None
