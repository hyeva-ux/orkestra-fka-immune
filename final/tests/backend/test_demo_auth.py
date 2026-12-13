"""Exercise the deployed access boundary without Modal, network calls or real keys."""
from io import BytesIO
import secrets

import pytest
from fastapi.testclient import TestClient

from backend.demo_auth import desk_credentials, private_demo


@pytest.fixture
def key(monkeypatch):
    value = secrets.token_urlsafe(32)
    monkeypatch.setenv("DEMO_PASSWORD", value)
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    return value


def test_no_unprotected_fallback(monkeypatch):
    for value in ("", "missing", "a" * 22 + "\n"):
        monkeypatch.setenv("DEMO_PASSWORD", value)
        with pytest.raises(RuntimeError, match="DEMO_PASSWORD"):
            private_demo(None)


def test_all_services_require_login(key):
    from backend.docs import docs
    from backend.payments import site
    from backend.server import web
    for service, paths in (
        (web, ["/", "/assets/app.js", "/api/status", "/docs", "/openapi.json"]),
        (site, ["/", "/api/queue"]),
        (docs, ["/", "/d/claims-and-payments-handbook"]),
    ):
        with TestClient(private_demo(service), base_url="https://demo.test") as client:
            for path in paths:
                response = client.get(path)
                assert response.status_code == 401
                assert response.headers["www-authenticate"].startswith("Basic ")
                assert client.get(path, auth=("demo", "invalid")).status_code == 401
                assert client.get(path, headers={"Authorization": "Bearer wrong"}).status_code == 401
                for response in (client.get(path, auth=("demo", key)),
                                 client.get(path, headers={"Authorization": "Bearer " + key})):
                    assert response.status_code == 200
                    assert response.headers["cache-control"] == "no-store"
                    assert response.headers["referrer-policy"] == "no-referrer"
                    assert key not in response.text


def test_write_access(key):
    from backend.payments import site
    with TestClient(private_demo(site), base_url="https://demo.test") as client:
        assert client.post("/api/reset").status_code == 401
        for headers in ({"Origin": "https://other.test"}, {"Sec-Fetch-Site": "cross-site"}):
            assert client.post("/api/reset", auth=("demo", key), headers=headers).status_code == 403
        assert client.post("/api/reset", auth=("demo", key), headers={"Origin": "https://demo.test"}).json()["ok"]


def test_authenticated_claim_forms_preserve_origin(key, monkeypatch):
    from backend import payments
    monkeypatch.setattr(payments, "state", {"gate": True, "log": []})
    origin = "https://team--harbourline-payments.us-east.modal.run"
    headers = {"Origin": origin, "Sec-Fetch-Site": "same-origin"}
    held = next(c for c, row in payments.CLAIMS.items() if row["investigation"])
    returned = next(iter(payments.NOT_APPROVED))
    with TestClient(private_demo(payments.site), base_url=origin, follow_redirects=False) as client:
        client.auth = ("demo", key)
        for path, claim in [("/pay", held), ("/held", held), ("/send-back", returned)]:
            page = client.get(f"/claim/{claim}?tab=bank")
            assert page.headers["referrer-policy"] == "same-origin"
            assert f'action="{path}"' in page.text
            assert client.post(path, data={"claim": claim}, headers=headers).status_code == 303
    assert [entry["result"] for entry in payments.state["log"]] == ["held", "held", "sent back"]


@pytest.mark.parametrize("path", ["/pay", "/send-back", "/held", "/api/held-decision", "/api/confirm-steps"])
def test_private_writes_reject_invalid_browser_origins(key, path):
    from backend.payments import site
    from backend.server import web
    origin = "https://demo.test"
    app = web if path == "/api/confirm-steps" else site
    with TestClient(private_demo(app), base_url=origin) as client:
        client.auth = ("demo", key)
        for headers in (
            {"Origin": "null", "Sec-Fetch-Site": "same-origin"},
            {"Origin": "https://other.test", "Sec-Fetch-Site": "same-origin",
             "X-Forwarded-Host": "other.test", "Forwarded": "host=other.test"},
            {"Origin": origin, "Sec-Fetch-Site": "cross-site"},
            {"Origin": origin, "Sec-Fetch-Site": "same-site"},
            {"Origin": "http://demo.test"},
            {"Origin": origin + ".invalid"},
        ):
            assert client.post(path, headers=headers).status_code == 403
        if app is web:
            # The empty steps reach application validation without starting work.
            response = client.post(path, json={"steps": []}, headers={"Origin": origin})
            assert response.status_code == 200 and not response.json()["ok"]


@pytest.mark.parametrize("domain", ["modal.run", "us-east.modal.run"])
def test_desk_access_is_scoped(key, monkeypatch, domain):
    from backend import runtime
    origin = f"https://team--harbourline-payments.{domain}"
    monkeypatch.setattr(runtime, "PRIVATE", True)
    monkeypatch.setattr(runtime, "DESK_URL", origin)
    for wrong in ("http://team--harbourline-payments.modal.run", "https://team.modal.run.example.org",
                  "https://other.modal.run", "https://a@team.modal.run",
                  origin + ".example.org", origin + "/extra", origin + "@example.org",
                  "https://team--harbourline-payments.untrusted.modal.run"):
        with pytest.raises(RuntimeError):
            desk_credentials(wrong)
    assert desk_credentials(origin) == {"origin": origin, "username": "demo", "password": key}

    def verify(self, req, timeout):
        assert req.full_url == origin + "/api/queue"
        assert req.get_header("Authorization") == "Bearer " + key
        assert "Authorization" not in req.headers
        assert any(isinstance(h, runtime.NoRedirect) and h.redirect_request() is None for h in self.handlers)
        return BytesIO(b"[]")

    monkeypatch.setattr(runtime.urllib.request.OpenerDirector, "open", verify)
    assert runtime.desk("/api/queue") == []


@pytest.mark.parametrize("domain", ["modal.run", "us-east.modal.run"])
def test_bundled_handbook_never_sends_credentials(key, monkeypatch, domain):
    from orkestra import reader
    monkeypatch.setenv("ORKESTRA_PRIVATE", "1")
    monkeypatch.setenv("DESK_URL", f"https://team--harbourline-payments.{domain}")
    monkeypatch.setattr(reader, "secret", lambda *_: pytest.fail("unexpected provider lookup"))
    for path in ("/", "/d/claims-and-payments-handbook", "/d/claims-and-payments-handbook#rules"):
        text, via = reader.fetch(f"https://team--harbourline-docs.{domain}" + path)
        assert "Claims and payments handbook" in text and key not in text
        assert via == "the bundled private handbook"


@pytest.mark.parametrize("domain", ["modal.run", "us-east.modal.run"])
def test_staging_credentials_never_cross_desks(key, monkeypatch, domain):
    stage = f"https://team--harbourline-payments-staging.{domain}"
    with pytest.raises(RuntimeError):
        desk_credentials(stage)
    monkeypatch.setenv("ORKESTRA_STAGING_WORKSPACE", "team")
    with pytest.raises(RuntimeError, match="STAGING_DEMO_PASSWORD"):
        desk_credentials(stage)
    staging_key = secrets.token_urlsafe(32)
    monkeypatch.setenv("STAGING_DEMO_PASSWORD", staging_key)
    assert desk_credentials(stage)["password"] == staging_key
    for wrong in (stage.replace("-staging", ""), stage.replace("team", "other"), stage + "/extra",
                  stage.replace("https:", "http:"), stage + ".example", stage.replace("payments", "docs")):
        with pytest.raises(RuntimeError):
            desk_credentials(wrong)
    from backend.payments import site
    with TestClient(private_demo(site)) as client:
        assert client.get("/api/queue", auth=("demo", key)).status_code == 401
        assert client.get("/api/queue", auth=("demo", staging_key)).status_code == 200


def test_private_reader_rejects_staging_handbook(key, monkeypatch):
    from orkestra import reader
    monkeypatch.setenv("ORKESTRA_PRIVATE", "1")
    monkeypatch.setenv("DESK_URL", "https://team--harbourline-payments.modal.run")
    monkeypatch.setattr(reader, "secret", lambda *_: pytest.fail("unexpected provider lookup"))
    with pytest.raises(ValueError, match="Staging"):
        reader.fetch("https://team--harbourline-docs-staging.modal.run/d/claims-and-payments-handbook")
