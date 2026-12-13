"""Shared checks for the private workflow and server. Never include values in errors."""
import re

REGIONS = {"studio", "us", "uk", "eu"}
SETTINGS = ("POLY_API_KEY", "POLY_REGION", "POLY_AGENT_ID", "POLY_ENVIRONMENT",
            "POLY_DEMO_NUMBER", "POLY_CALLS_ENABLED")


def invalid_setting(env):
    """Return the first missing or malformed field for an enabled call."""
    for name in SETTINGS:
        value = env.get(name, "")
        if not re.fullmatch(r"[!-~]+", value) or value.lower() == "missing":
            return name
    if env["POLY_REGION"] not in REGIONS:
        return "POLY_REGION"
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", env["POLY_AGENT_ID"]):
        return "POLY_AGENT_ID"
    if env["POLY_ENVIRONMENT"] not in {"sandbox", "pre-release", "live"}:
        return "POLY_ENVIRONMENT"
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", env["POLY_DEMO_NUMBER"]):
        return "POLY_DEMO_NUMBER"
    if env["POLY_CALLS_ENABLED"] != "1":
        return "POLY_CALLS_ENABLED"
    return None
