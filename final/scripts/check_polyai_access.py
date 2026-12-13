"""Interactive, read-only Agents API check. Never places a call or saves the key."""
import getpass
import re
import warnings

import httpx

from backend.polyai_config import REGIONS


def check(region, workspace, agent):
    if region not in REGIONS or not all(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)
                                        for value in (workspace, agent)):
        raise SystemExit("Check the region, workspace ID and agent ID in Studio.")
    with warnings.catch_warnings():
        # getpass normally falls back to echoed input without a controlling terminal.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            key = getpass.getpass("Original workspace API key (hidden): ")
        except (getpass.GetPassWarning, EOFError):
            raise SystemExit("A terminal with hidden input is required.") from None
    if not re.fullmatch(r"[!-~]+", key) or key.lower() == "missing":
        raise SystemExit("Invalid key format.")
    url = f"https://api.{region}.poly.ai/v1/accounts/{workspace}/agents"
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=10) as client:
            response = client.get(url, headers={"X-API-KEY": key})
        if response.status_code != 200:
            raise SystemExit(f"Agents API returned HTTP {response.status_code}. No access confirmed.")
        rows = response.json()
    except (httpx.HTTPError, ValueError):
        raise SystemExit("Could not read the Agents API response.") from None
    if not isinstance(rows, list) or not any(isinstance(row, dict) and row.get("agentId") == agent
                                             and row.get("accountId") == workspace for row in rows):
        raise SystemExit("The expected agent and workspace were not found together.")
    print("Agents API read access verified for this workspace and agent. Telephony remains unverified.")


if __name__ == "__main__":
    check(input("Region (studio, us, eu, uk): ").strip(),
          input("Workspace ID (ws-…): ").strip(), input("Agent ID: ").strip())
