"""Advisory UK candidates only. A person must check scope, dates and exceptions."""
from ipaddress import ip_address
import re
import socket
from urllib.parse import urlsplit

import httpx

from . import activity
from .reader import _plain_text, secret

SEARCH = "https://api.firecrawl.dev/v2/search"
SCRAPE = "https://api.firecrawl.dev/v2/scrape"
QUERY = "UK insurer claims handling settlement payment investigation ICOBS 8 Insurance Act 2015"
FCA = "https://handbook.fca.org.uk/handbook/icobs8/icobs8s1"
ACT = "https://www.legislation.gov.uk/ukpga/2015/4/section/13A"


def _candidate(value):
    # Only Firecrawl sees candidate URLs. The app never connects to a search hit.
    if (not isinstance(value, str) or len(value) > 2048 or not value.startswith("https://")
            or "\\" in value or re.search(r"[\s\x00-\x1f\x7f]", value)):
        return None
    try:
        url = urlsplit(value)
    except ValueError:
        return None
    host = url.hostname or ""
    if url.netloc.lower() not in (host, host + ":443") or len(host) > 253:
        return None
    labels = host.split(".")
    if (len(labels) < 2 or not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]+", labels[-1])
            or labels[-1] in {"localhost", "local", "internal", "invalid", "test", "onion", "home", "lan"}
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)):
        return None

    # Prefer the current provision when a result points to a historical view.
    if host == urlsplit(FCA).hostname and re.fullmatch(
            r"/handbook/(icobs8(/icobs8s1)?|icobs/8(/1)?(\.html|\.pdf)?)/?", url.path.lower()):
        return FCA
    if host == urlsplit(ACT).hostname and re.fullmatch(
            r"/ukpga/2015/4(/section/13a|/body)?/?", url.path.lower()):
        return ACT
    return url._replace(fragment="").geturl()


def _public_host(url):
    # Check all local DNS answers before sharing a secondary URL with Firecrawl.
    # Firecrawl resolves independently. We never send it a user-specified target.
    try:
        answers = socket.getaddrinfo(urlsplit(url).hostname + ".", 443, type=socket.SOCK_STREAM)
        addresses = [ip_address(answer[4][0]) for answer in answers]
    except (OSError, ValueError):
        return False
    return bool(addresses) and all(ip.is_global and not ip.is_multicast for ip in addresses)


def _source(url, text):
    # Require the whole numbered provision, including any intervening qualifications.
    if url == FCA:
        title = "FCA Handbook · ICOBS 8.1.1"
        pattern = (r"An insurer must\s*:\s*\(1\)\s*handle claims promptly and fairly"
                   r".{1,600}?\(2\).{1,600}?\(3\).{1,600}?\(4\)\s*"
                   r"settle claims promptly once settlement terms are agreed\.")
    else:
        title = "Insurance Act 2015 · Section 13A"
        pattern = (r"\(1\)\s*It is an implied term of every contract of insurance"
                   r".{1,600}?\(2\).{1,600}?investigate and assess the claim\."
                   r".{0,100}?\(3\).{1,900}?\(4\).{1,600}?reasonable grounds for disputing"
                   r".{1,900}?\(5\).{1,600}?or otherwise\)\s*\.")
    match = re.search(pattern, text)
    if match:
        return {"title": title, "url": url, "quote": match.group(), "date": "",
                "provenance": "official"}


def _post(client, endpoint, body):
    response = client.post(endpoint, json=body)
    response.raise_for_status()
    payload = response.json()
    if response.status_code != 200 or payload["success"] is not True:
        raise ValueError("Provider unavailable")
    return payload["data"]


def _read(client, url):
    source = {FCA: "fca", ACT: "legislation"}.get(url, "secondary")
    with activity.start("reader", "scrape", "Firecrawl", source=source):
        page = _post(client, SCRAPE, {"url": url, "formats": ["html"],
                                      "onlyMainContent": False, "maxAge": 0})
        meta = page["metadata"]
        if (meta["sourceURL"] != url or meta["url"] != url or meta["statusCode"] != 200
                or meta.get("error") or not isinstance(page["html"], str)):
            raise ValueError("Unverified page")
        return " ".join(_plain_text(page["html"]).split())


def _sources(client, hits):
    # Keep the two-scrape budget. Prefer primary sources, then search rank.
    candidates = [_candidate(hit["url"]) for hit in hits[:8]]
    primary = [url for url in (FCA, ACT) if url in candidates]
    if len(primary) == 2:
        return [source for url in primary if (source := _source(url, _read(client, url)))]

    link = next((url for url in candidates if url and url not in primary), None)
    text = _read(client, link) if link and _public_host(link) else ""
    if primary:
        official = primary[0]
    elif "handle claims promptly and fairly" in text:
        official = FCA
    elif "investigate and assess the claim" in text:
        official = ACT
    else:
        return []

    source = _source(official, _read(client, official))
    if not source:
        return []
    if link and source["quote"] in text:
        copy = {**source, "url": link, "title": "Copy of " + source["title"],
                "provenance": "secondary"}
        return [source, copy]
    return [source]


def discover():
    try:
        key = (secret("FIRECRAWL_API_KEY") or "").strip()
        if not key or key == "missing":
            activity.start("reader", "search", "Firecrawl").finish("skipped")
            return {"status": "unavailable", "sources": []}
        with httpx.Client(timeout=8, follow_redirects=False, trust_env=False,
                          headers={"Authorization": "Bearer " + key}) as client:
            with activity.start("reader", "search", "Firecrawl"):
                hits = _post(client, SEARCH, {"query": QUERY, "limit": 8,
                                              "sources": [{"type": "web"}], "country": "GB"})["web"]
                if not isinstance(hits, list):
                    raise ValueError("Malformed search")
            sources = _sources(client, hits)
            return {"status": "found" if sources else "none", "sources": sources}
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
        return {"status": "unavailable", "sources": []}
