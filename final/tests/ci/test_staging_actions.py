"""Check the staging deploy boundary without a Modal account."""
from pathlib import Path
import re
import secrets
from unittest.mock import Mock

import httpx
import pytest

from scripts import ci_deploy_staging as staging

SHA = "e" * 40
DESK = "https://team--harbourline-payments-staging.us-east.modal.run"


def test_staging_dispatch_is_manual_main_only():
    workflow = Path(".github/workflows/deploy-staging.yml").read_text()
    assert "workflow_dispatch:" in workflow and "default: false" in workflow
    assert "push:" not in workflow and "pull_request:" not in workflow
    assert workflow.count("github.ref == 'refs/heads/main' && inputs.confirm") == 2
    assert workflow.count("git/ref/heads/main") == workflow.count("git/ref/heads/staging") == 2
    assert "environment: private-demo" in workflow
    assert "needs: checks" in workflow and "staging_sha: ${{ inputs.staging_sha }}" in workflow
    assert 'test -z "$UNPROTECTED_SHA"' in workflow.split("  checks:")[0]
    assert workflow.count("APPROVED_SHA: ${{ vars.ORKESTRA_APPROVED_STAGING_SHA }}") == 2
    approval = workflow.index('test "$APPROVED_SHA" = "$STAGING_SHA"')
    assert workflow.index("environment: private-demo") < approval < workflow.index("secrets.")
    assert "working-directory: candidate" not in workflow
    assert workflow.count("persist-credentials: false") == 2
    assert set(re.findall(r"secrets\.(\w+)", workflow)) == {
        "MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET", "STAGING_DEMO_PASSWORD"}
    assert "STAGING_DEMO_PASSWORD" not in Path(".github/workflows/deploy.yml").read_text()


@pytest.mark.parametrize("name,invalid", [
    ("GITHUB_EVENT_NAME", "push"), ("GITHUB_REPOSITORY", "other/Orkestra"),
    ("GITHUB_REF", "refs/heads/staging"), ("STAGING_SHA", "staging"),
    ("APPROVED_SHA", ""), ("APPROVED_SHA", "a" * 40), ("APPROVED_SHA", SHA[:7]),
    ("STAGING_DEMO_PASSWORD", ""), ("MODAL_TOKEN_ID", ""), ("MODAL_TOKEN_SECRET", ""),
])
def test_staging_requires_dispatch_and_own_password(monkeypatch, name, invalid):
    for key, value in dict(GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_REPOSITORY="5hadowblaze/Orkestra",
                           GITHUB_REF="refs/heads/main", STAGING_SHA=SHA, APPROVED_SHA=SHA, DEMO_PASSWORD=secrets.token_urlsafe(),
                           MODAL_TOKEN_ID="test", MODAL_TOKEN_SECRET="test",
                           STAGING_DEMO_PASSWORD=secrets.token_urlsafe()).items():
        monkeypatch.setenv(key, value)
    if name == "APPROVED_SHA" and not invalid:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, invalid)
    monkeypatch.setattr(staging, "validate_source", lambda *_: pytest.fail("invalid dispatch"))
    with pytest.raises(SystemExit, match="approval" if name == "APPROVED_SHA" else None):
        staging.main()


def test_only_trusted_auth_and_regular_source_files(tmp_path):
    for name in staging.DIRECTORIES:
        (tmp_path / name).mkdir()
    for name in ("backend/__init__.py", "backend/demo_auth.py", "backend/modal_hosts.py"):
        (tmp_path / name).write_bytes(Path(name).read_bytes())
    staging.validate_source(tmp_path)
    (tmp_path / "backend/demo_auth.py").write_text("raise RuntimeError")
    with pytest.raises(SystemExit, match="authentication"):
        staging.validate_source(tmp_path)
    (tmp_path / "frontend/link.js").symlink_to(Path.cwd())
    with pytest.raises(SystemExit, match="symbolic link"):
        staging.validate_source(tmp_path)


@pytest.mark.parametrize("override", [{"model": "live"}, {"db": "ready"},
                                      {"desk": DESK.replace("-staging", "")}])
def test_staging_readiness_rejects_live_or_misdirected_app(override):
    client = Mock()
    client.get.side_effect = [httpx.Response(401), httpx.Response(200, json={
        "db": "preview", "model": "scripted", "desk": DESK, **override})]
    with pytest.raises(SystemExit, match="Unexpected staging"):
        staging.verify(client, staging.STAGING_APP, secrets.token_urlsafe(), DESK)


@pytest.mark.parametrize("wrong_label", [None, "harbourline-payments", "orkestra", "other"])
def test_fixed_targets_and_verified_origins_only(monkeypatch, tmp_path, wrong_label):
    password = secrets.token_urlsafe()
    calls = []
    verified = []

    def build(root, label, key, workspace, desk):
        assert key == password and root == tmp_path
        assert workspace == ("team" if calls else None)
        assert desk == (DESK if calls else None)
        calls.append(label)
        app, endpoint = Mock(), Mock()
        app.deploy.side_effect = lambda **kw: kw == {"strategy": "recreate", "tag": SHA} or pytest.fail()
        host = f"team--{label}.us-east.modal.run"
        if wrong_label and len(calls) == 2:
            host = host.replace("team--", "other--") if wrong_label == "other" else f"team--{wrong_label}.modal.run"
        endpoint.get_web_url.return_value = "https://" + host
        return app, endpoint

    def check(client, label, key, desk):
        assert client.base_url.host == f"team--{label}.us-east.modal.run"
        assert key == password and not client.follow_redirects and not client.trust_env
        verified.append(label)

    monkeypatch.setattr(staging, "service", build)
    monkeypatch.setattr(staging, "verify", check)
    if wrong_label:
        with pytest.raises(SystemExit, match="origin"):
            staging.publish(tmp_path, SHA, password)
        assert verified == [staging.STAGING_DESK]
    else:
        staging.publish(tmp_path, SHA, password)
        assert calls == verified == ["harbourline-payments-staging", "harbourline-docs-staging", "orkestra-staging"]
