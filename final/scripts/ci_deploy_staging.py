"""Run only from the protected main checkout, with staging in a sibling directory."""
import os
from pathlib import Path
import re

import httpx

from backend.modal_hosts import STAGING_APP, STAGING_DESK, STAGING_DOCS
from deploy.modal_staging import DIRECTORIES, LABELS, service
from scripts.ci_deploy_private import check_access, modal_origin, DESK, DOCS


def validate_source(root):
    for name in DIRECTORIES:
        directory = root / name
        if directory.is_symlink() or not directory.is_dir():
            raise SystemExit("Missing or unsafe staging directory")
        for path in directory.rglob("*"):
            if path.is_symlink() or (not path.is_dir() and path.suffix not in {
                ".py", ".json", ".html", ".css", ".js", ".svg", ".woff2",
            }):
                raise SystemExit("Unexpected staging source file or symbolic link")
    for name in ("backend/__init__.py", "backend/demo_auth.py", "backend/modal_hosts.py"):
        if (root / name).read_bytes() != Path(name).read_bytes():
            raise SystemExit("Review and release authentication changes on main before staging")


def verify(client, label, password, desk):
    if label != STAGING_APP:
        check_access(client, {STAGING_DESK: DESK, STAGING_DOCS: DOCS}[label], password)
    paths = {STAGING_DESK: ("/api/queue",), STAGING_DOCS: (),
             STAGING_APP: ("/api/status", "/app", "/api/work/queue")}
    for path in paths[label]:
        if client.get(path).status_code != 401:
            raise SystemExit("Staging allowed anonymous access")
        response = client.get(path, headers={"Authorization": "Bearer " + password})
        if response.status_code != 200:
            raise SystemExit("Staging failed its authenticated read")
        if path == "/api/status":
            status = response.json()
            if (status.get("desk"), status.get("db"), status.get("model")) != (desk, "preview", "scripted"):
                raise SystemExit("Unexpected staging desk or agent mode")
        elif path == "/app":
            if 'data-staging="1"' not in response.text or f'data-desk="{desk}"' not in response.text:
                raise SystemExit("Staging UI points at the wrong desk or mode")
        elif len(response.json()) != 24:
            raise SystemExit("Staging queue is unavailable")


def publish(root, sha, password):
    workspace = desk = None
    for label in LABELS:
        app, endpoint = service(root, label, password, workspace, desk)
        app.deploy(tag=sha, strategy="recreate")
        origin, workspace = modal_origin(endpoint.get_web_url(), label, workspace)
        with httpx.Client(base_url=origin, timeout=120, trust_env=False, follow_redirects=False) as client:
            verify(client, label, password, desk)
        if label == STAGING_DESK:
            desk = origin
        print(f"Verified private staging service {origin}", flush=True)


def main():
    sha = os.getenv("STAGING_SHA", "")
    if (os.getenv("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or os.getenv("GITHUB_REPOSITORY") != "5hadowblaze/Orkestra"
            or os.getenv("GITHUB_REF") != "refs/heads/main"
            or not re.fullmatch("[0-9a-f]{40}", sha)):
        raise SystemExit("Requires the private main workflow and reviewed staging SHA")
    if os.getenv("APPROVED_SHA") != sha:
        raise SystemExit("Missing or stale release-owner approval for staging")
    password = os.environ.pop("STAGING_DEMO_PASSWORD", "")
    if not re.fullmatch(r"[!-~]{20,128}", password):
        raise SystemExit("Invalid STAGING_DEMO_PASSWORD")
    if not all(os.getenv(name) for name in ("MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET")):
        raise SystemExit("Missing deployment credentials")
    root = Path.cwd().parent / "candidate"
    validate_source(root)
    try:
        publish(root, sha, password)
    except Exception as exc:
        raise SystemExit(f"Staging deployment failed ({type(exc).__name__})") from None


if __name__ == "__main__":
    main()
