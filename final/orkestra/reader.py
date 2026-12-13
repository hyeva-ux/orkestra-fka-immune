"""The reader: reads the company's written rules from a web page and checks them against a proposed rule.

A model selects passages. Code checks whole sentences and supplies the source text and section headings.
"""
from __future__ import annotations

import html
import json
import os
import re
import urllib.parse
import urllib.request

from . import activity

ROLE = (
    "You read a company's written rules and procedures. You are given the document and a proposed new rule. Find: "
    "(1) passages that already require the same thing as the proposed rule; (2) passages that limit it or pull the "
    "other way, such as deadlines for when a payment must be made. Reply as JSON: {\"same\": [up to 2 items], "
    "\"limits\": [up to 2 items]}. Each item is {\"quote\": a sentence copied exactly from the document, word for "
    "word including any exceptions, \"why\": one short plain sentence}. If nothing fits, "
    "use an empty list. Never paraphrase a quote.")


def secret(name: str) -> str | None:
    value = os.getenv(name)
    if value and value != "missing":
        return value
    for path in (os.getenv("ORKESTRA_KEYS_FILE"), "keys.env", ".env"):
        if path and os.path.exists(path):
            for line in open(path):
                key, _, val = line.partition("=")
                if key.strip() == name and val.strip():
                    return val.strip().strip('"').strip("'")
    return None


def _plain_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    # Keep section and paragraph boundaries for the same checks as scraped Markdown.
    raw = re.sub(r"\s+", " ", raw)
    raw = re.sub(r"(?i)<h[1-6]\b[^>]*>", "\n\n## ", raw)
    raw = re.sub(r"(?i)</(?:h[1-6]|li|p|div|title)>", "\n\n", raw)
    return html.unescape(re.sub(r"<[^>]+>", " ", raw)).strip()


def fetch(url: str) -> tuple[str, str]:
    """The page as plain text, and how it was read."""
    # Use the same bundled handbook as the private docs site. Do not send
    # its URL or credentials to a scraper, even when Firecrawl is configured.
    if os.getenv("ORKESTRA_PRIVATE") == "1":
        from backend.modal_hosts import DESK, DOCS, STAGING_DOCS, modal_workspace
        desk = os.environ["DESK_URL"].rstrip("/")
        workspace = modal_workspace(desk, DESK)
        target = urllib.parse.urlsplit(url)
        if modal_workspace(f"https://{target.hostname}", STAGING_DOCS):
            raise ValueError("Use the handbook for the live demo. Staging uses simulated events.")
        if workspace and modal_workspace(f"https://{target.hostname}", DOCS) == workspace:
            activity.start("reader", "handbook", "Firecrawl").finish("skipped")
            with activity.start("reader", "handbook", "Bundled"):
                if target.path.rstrip("/") not in {"", "/d/claims-and-payments-handbook"}:
                    raise ValueError("Use the private claims and payments handbook link.")
                from backend.docs import handbook
                return _plain_text(handbook().body.decode()), "the bundled private handbook"
    key = secret("FIRECRAWL_API_KEY")
    if key and key != "missing":
        try:
            with activity.start("reader", "handbook", "Firecrawl"):
                req = urllib.request.Request("https://api.firecrawl.dev/v2/scrape",
                                             data=json.dumps({"url": url, "formats": ["markdown"], "onlyMainContent": False}).encode(),
                                             headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=60) as resp:
                    text = json.load(resp)["data"]["markdown"]
                if not isinstance(text, str) or len(text.strip()) <= 200:
                    raise ValueError("No usable handbook")
                return text, "Firecrawl"
        except Exception:  # noqa: BLE001  fall back to reading the page directly
            pass
    else:
        activity.start("reader", "handbook", "Firecrawl").finish("skipped")
    host = urllib.parse.urlparse(url).hostname or ""
    if not os.getenv("ORKESTRA_ALLOW_LOCAL") and (not url.startswith("https://") or host == "localhost" or re.fullmatch(r"[\d.:\[\]a-f]+", host)):
        activity.start("reader", "handbook", "Direct", fallback=True).finish("skipped")
        raise ValueError("that link cannot be read from here")
    with activity.start("reader", "handbook", "Direct", fallback=True) as op:
        with urllib.request.urlopen(url, timeout=30) as resp:
            raw = resp.read().decode("utf8", "replace")
        text = _plain_text(raw)
        if not text:
            raise ValueError("No usable handbook")
        op.finish("fallback")
        return text, "a direct read"


def _flat(text: str) -> str:
    return " ".join(text.replace("**", "").replace("__", "").split())


def _passages(text: str) -> dict[str, tuple[str, str]]:
    """Index whole sentences. A soft line break can precede an exception."""
    passages = {}
    heading = ""
    # Blank lines, list items and headings start new blocks.
    boundary = r"\n[ \t\r]*\n|^[ \t]*(?:[-*+]|\d+\.)[ \t]+|(?=^[ \t]*#{1,6}[ \t])"
    for block in re.split(boundary, text, flags=re.MULTILINE):
        block = block.strip()
        if re.match(r"^#{1,6}[ \t]", block):
            title, _, block = block.partition("\n")
            heading = _flat(title.lstrip("#"))
        for sentence in re.split(r"(?<=[.!?])\s+", _flat(block)):
            if len(sentence) <= 12:
                continue
            key = sentence.casefold()
            # A repeated sentence alone cannot identify which section was quoted.
            ambiguous = key in passages and passages[key][1] != heading
            passages[key] = (sentence, "" if ambiguous else heading)
    return passages


def read(url: str, rule: str, model) -> dict:
    text, via = fetch(url)
    reply = model.ask("reader", ROLE, {"seat": 0, "proposed_rule": rule, "document": text[:24000]})
    passages = _passages(text)
    out = {"via": via, "url": url, "chars": len(text), "same": [], "limits": [], "dropped": 0}
    for kind in ("same", "limits"):
        for item in (reply.get(kind) or [])[:2]:
            match = passages.get(_flat(str(item.get("quote", ""))).casefold()) if isinstance(item, dict) else None
            if match:
                quote, heading = match
                out[kind].append({"quote": quote, "heading": heading, "why": str(item.get("why", ""))[:140]})
            else:
                out["dropped"] += 1
    return out
