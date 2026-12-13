"""Publish the one private demo. Only invoked by the confirmed main workflow."""
from importlib import import_module
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import httpx

from backend import polyai_config
from backend.modal_hosts import DESK, DOCS, modal_workspace

# Import the app last. Its image captures DESK_URL at module import time.
SERVICES = (
    ("deploy.modal_payments", "payments", DESK),
    ("deploy.modal_docs", "documents", DOCS),
    ("deploy.modal_app", "orkestra_app", "orkestra"),
)
SECRET = "orkestra-keys"
# Allow the graph's 60s startup and 600s import limits plus a small margin.
GRAPH_TIMEOUT = 720
GRAPH_POLL_INTERVAL = 5
MODEL_SETTINGS = ("GEMINI_API_KEY", "ORKESTRA_MODEL_KEY", "ORKESTRA_MODEL_URL")
REALTIME_SETTINGS = ("ORKESTRA_REALTIME_ENABLED", "OPENAI_API_KEY")
OPTIONAL_KEYS = (*MODEL_SETTINGS, "FIRECRAWL_API_KEY", "FAL_KEY", *REALTIME_SETTINGS, *polyai_config.SETTINGS)
RUNTIME_KEYS = ("DEMO_PASSWORD", *OPTIONAL_KEYS)


def runtime_keys():
    realtime = os.getenv("ORKESTRA_REALTIME_ENABLED", "")
    if realtime not in ("", "0", "1"):
        raise SystemExit("Invalid ORKESTRA_REALTIME_ENABLED")
    if realtime == "1":
        if not os.getenv("OPENAI_API_KEY"):
            raise SystemExit("Realtime requires OPENAI_API_KEY")
    else:
        # Even a leftover key must become an explicit blank on the next secret update.
        for name in REALTIME_SETTINGS:
            os.environ.pop(name, None)
    for name in ("MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET", *RUNTIME_KEYS):
        value = os.environ.get(name, "")
        if not value and name in OPTIONAL_KEYS:
            continue
        if not re.fullmatch(r"[!-~]+", value) or value.lower() == "missing":
            raise SystemExit(f"Missing or invalid private-demo secret {name}")
    if not 20 <= len(os.environ["DEMO_PASSWORD"]) <= 128:
        raise SystemExit("Invalid DEMO_PASSWORD length")
    if os.getenv("POLY_CALLS_ENABLED", "") not in ("", "0"):
        invalid = polyai_config.invalid_setting(os.environ)
        if invalid:
            raise SystemExit(f"Missing or invalid private-demo secret {invalid}")
    url = os.getenv("ORKESTRA_MODEL_URL", "")
    if os.getenv("GEMINI_API_KEY") and (url or os.getenv("ORKESTRA_MODEL_KEY")):
        raise SystemExit("Use GEMINI_API_KEY alone or the custom model settings, never both")
    if bool(os.getenv("ORKESTRA_MODEL_KEY")) != bool(url):
        raise SystemExit("Configure ORKESTRA_MODEL_KEY and ORKESTRA_MODEL_URL together or leave both unset")
    if url:
        try:
            endpoint = urlsplit(url)
            if (endpoint.scheme != "https" or not endpoint.hostname or endpoint.port == 0
                    or endpoint.username is not None or any(char in url for char in "?#\\")):
                raise ValueError
        except ValueError:
            raise SystemExit("ORKESTRA_MODEL_URL must be an HTTPS base URL without credentials, query or fragment") from None
    # Keep provider keys out of the environment when importing deployment code.
    # Explicit blanks also clear stale optional values when updating a named secret.
    return {name: os.environ.pop(name, "") for name in RUNTIME_KEYS}


def modal_origin(url, label, workspace):
    # Only use metadata from the function we just deployed with the team's token.
    # No workflow input, repository variable, build log, or HTTP redirect supplies a host.
    origin = (url or "").removesuffix("/")
    owner = modal_workspace(origin, label)
    if not owner or (workspace and workspace != owner):
        raise SystemExit(f"Unexpected Modal origin for {label}")
    return origin, owner


def check_access(client, label, password, *, expected_model="scripted", wait_for_graph=False):
    path = "/api/status" if label == "orkestra" else "/"
    if client.get(path).status_code != 401:
        raise SystemExit(f"{label} did not reject anonymous access")
    # The handbook root normally redirects. Read its fixed page directly.
    if label == DOCS:
        path = "/d/claims-and-payments-handbook"
        if client.get(path).status_code != 401:
            raise SystemExit("Handbook did not reject anonymous access")
    headers = {"Authorization": f"Bearer {password}"}
    deadline = time.monotonic() + GRAPH_TIMEOUT if wait_for_graph else None

    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise SystemExit("Timed out waiting for the insurance graph to become ready")
        return seconds

    while True:
        options = {"timeout": min(120, remaining())} if wait_for_graph else {}
        response = client.get(path, headers=headers, **options)
        if response.status_code != 200:
            raise SystemExit(f"{label} failed its authenticated read")
        if label == DESK:
            # Read a bundled fictional claim without submitting a form or touching the queue.
            page = client.get("/claim/CM000869", headers=headers)
            if page.status_code != 200 or page.headers.get("referrer-policy") != "same-origin":
                raise SystemExit("Desk claim page did not preserve the same-origin form policy")
        if label != "orkestra":
            return
        # Model mode reports configuration only. No provider request is made here.
        status = response.json()
        if status.get("desk") != os.environ["DESK_URL"] or status.get("model") != expected_model:
            raise SystemExit("Unexpected app configuration")
        if status.get("db") not in {"starting", "ready"}:
            raise SystemExit("Insurance graph failed to start or returned an unexpected state")
        if not wait_for_graph:  # Offline preflight suppresses graph startup.
            return
        budget = remaining()
        if status["db"] == "ready":
            print("Verified insurance graph readiness", flush=True)
            return
        time.sleep(min(GRAPH_POLL_INTERVAL, budget))


def store_secret(modal, name, keys):
    # Use the SDK so values never appear in command arguments or a dotenv file.
    try:
        modal.Secret.objects.create(name, keys)
    except modal.exception.AlreadyExistsError:
        modal.Secret.from_name(name).update(keys)


def publish(modal, keys):
    store_secret(modal, SECRET, keys)
    store_secret(modal, "orkestra-demo-auth", {"DEMO_PASSWORD": keys["DEMO_PASSWORD"]})
    workspace = None
    for module, function, label in SERVICES:
        print(f"Deploying {label}", flush=True)
        service = import_module(module)
        service.app.deploy(tag=os.environ["GITHUB_SHA"], strategy="recreate")
        url = getattr(service, function).get_web_url()
        origin, workspace = modal_origin(url, label, workspace)
        with httpx.Client(base_url=origin, timeout=120, trust_env=False, follow_redirects=False) as client:
            mode = "live" if keys["GEMINI_API_KEY"] or keys["ORKESTRA_MODEL_KEY"] else "scripted"
            check_access(client, label, keys["DEMO_PASSWORD"], expected_model=mode,
                         wait_for_graph=label == "orkestra")
        if label == DESK:
            os.environ["DESK_URL"] = origin
        print(f"Verified private access for {label}", flush=True)


def main():
    if (os.getenv("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or os.getenv("GITHUB_REPOSITORY") != "5hadowblaze/Orkestra"
            or os.getenv("GITHUB_REF") != "refs/heads/main"
            or not Path("backend/demo_auth.py").is_file()):
        raise SystemExit("Requires the private main deployment workflow and demo authentication")
    keys = runtime_keys()
    import modal
    try:
        publish(modal, keys)
    except Exception as exc:
        # SDK and HTTP exceptions can include request data. Never echo them.
        raise SystemExit(f"Private deployment failed ({type(exc).__name__})") from None


if __name__ == "__main__":
    main()
