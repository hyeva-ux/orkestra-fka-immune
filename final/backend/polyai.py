"""Optional private-demo question delivery. A phone call never changes the rule."""
import json
import os
import urllib.request

from . import runtime
from .polyai_config import invalid_setting

FALLBACK = "PolyAI could not confirm the call. Decide on screen. No retry will be made."


def configured():
    return runtime.PRIVATE and not runtime.PREVIEW and invalid_setting(os.environ) is None


def request_call(run, question):
    """Submit once to the configured agent and recipient. No callbacks or automatic retries."""
    if not configured():
        return False
    try:
        region, agent = os.environ["POLY_REGION"], os.environ["POLY_AGENT_ID"]
        url = f"https://api.{region}.poly.ai/v1/agents/{agent}/telephony/outbound-calls"
        payload = {
            "environment": os.environ["POLY_ENVIRONMENT"],
            "toNumber": os.environ["POLY_DEMO_NUMBER"],
            "metadata": {"orkestra_run": str(run), "orkestra_question": " ".join(question.split())[:1500]},
        }
        req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        req.add_unredirected_header("X-API-KEY", os.environ["POLY_API_KEY"])
        with urllib.request.build_opener(runtime.NoRedirect()).open(req, timeout=8) as response:
            result = json.loads(response.read(16384))
            return (response.status == 200 and result.get("status") == "QUEUED"
                    and str(result.get("callSid", "")).startswith("OUT-"))
    except Exception:
        # An ambiguous timeout can mean that a call was placed. Never echo provider data.
        return False
