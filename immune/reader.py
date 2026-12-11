"""The reader: reads the company's written rules from a web page and checks them against a proposed rule.

The page is fetched with Firecrawl, which returns it as clean text. A model picks out passages; code then keeps
only the quotes that appear word for word in the page, so the reader cannot invent a rule that is not written down.
"""
from __future__ import annotations

import html
import json
import os
import re
import urllib.parse
import urllib.request

ROLE = (
    "You read a company's written rules and procedures. You are given the document and a proposed new rule. Find: "
    "(1) passages that already require the same thing as the proposed rule; (2) passages that limit it or pull the "
    "other way, such as deadlines for when a payment must be made. Reply as JSON: {\"same\": [up to 2 items], "
    "\"limits\": [up to 2 items]}. Each item is {\"quote\": a sentence copied exactly from the document, word for "
    "word, \"heading\": the heading or name it sits under, \"why\": one short plain sentence}. If nothing fits, "
    "use an empty list. Never paraphrase a quote.")


def secret(name: str) -> str | None:
    value = os.getenv(name)
    if value and value != "missing":
        return value
    for path in (os.getenv("IMMUNE_KEYS_FILE"), "keys.env", ".env"):
        if path and os.path.exists(path):
            for line in open(path):
                key, _, val = line.partition("=")
                if key.strip() == name and val.strip():
                    return val.strip().strip('"').strip("'")
    return None


def fetch(url: str) -> tuple[str, str]:
    """The page as plain text, and how it was read."""
    key = secret("FIRECRAWL_API_KEY")
    if key:
        try:
            req = urllib.request.Request("https://api.firecrawl.dev/v2/scrape",
                                         data=json.dumps({"url": url, "formats": ["markdown"], "onlyMainContent": False}).encode(),
                                         headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                text = json.load(resp)["data"]["markdown"]
            if text and len(text) > 200:
                return text, "Firecrawl"
        except Exception:  # noqa: BLE001  fall back to reading the page directly
            pass
    host = urllib.parse.urlparse(url).hostname or ""
    if not os.getenv("IMMUNE_ALLOW_LOCAL") and (not url.startswith("https://") or host == "localhost" or re.fullmatch(r"[\d.:\[\]a-f]+", host)):
        raise ValueError("that link cannot be read from here")
    with urllib.request.urlopen(url, timeout=30) as resp:
        raw = resp.read().decode("utf8", "replace")
    raw = re.sub(r"(?s)<(script|style).*?</\1>", " ", raw)
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "\n", raw))), "a direct read"


def _flat(text: str) -> str:
    return re.sub(r"[\s*_#|>\\-]+", " ", text).strip().lower()


def read(url: str, rule: str, model) -> dict:
    text, via = fetch(url)
    reply = model.ask("reader", ROLE, {"seat": 0, "proposed_rule": rule, "document": text[:24000]})
    page = _flat(text)
    out = {"via": via, "url": url, "chars": len(text), "same": [], "limits": [], "dropped": 0}
    for kind in ("same", "limits"):
        for item in (reply.get(kind) or [])[:2]:
            quote = str((item or {}).get("quote", "")).strip()
            if len(quote) > 12 and _flat(quote) in page:
                out[kind].append({"quote": quote[:260], "heading": str(item.get("heading", ""))[:90], "why": str(item.get("why", ""))[:140]})
            else:
                out["dropped"] += 1
    return out
