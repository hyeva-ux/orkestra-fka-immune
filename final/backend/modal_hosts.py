"""Shared hostname checks for deployment and the private demo. No SDK dependencies."""
import re

DESK = "harbourline-payments"
DOCS = "harbourline-docs"
STAGING_DESK = "harbourline-payments-staging"
STAGING_DOCS = "harbourline-docs-staging"
STAGING_APP = "orkestra-staging"


def modal_workspace(origin, label):
    """Accept only the original Modal domain and the team's observed US East domain."""
    match = re.fullmatch(r"https://([a-z0-9][a-z0-9-]*)--" + re.escape(label)
                         + r"(?:\.us-east)?\.modal\.run", origin or "")
    return match[1] if match else None
