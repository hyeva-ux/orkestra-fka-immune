"""Exercise the deployment boundary without credentials, network, or the Modal SDK."""
import os
from pathlib import Path
import secrets
from unittest.mock import Mock, call, patch

import httpx
import pytest

from scripts import ci_deploy_private as deploy


@pytest.fixture
def environment():
    values = {name: secrets.token_urlsafe(24) for name in
              ("MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET", "DEMO_PASSWORD")}
    with patch.dict(os.environ, values, clear=True):
        yield


@pytest.mark.parametrize("name", ["MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET", "DEMO_PASSWORD"])
@pytest.mark.parametrize("invalid", ["", "missing", " "])
def test_required_secrets_fail_closed(environment, name, invalid):
    os.environ[name] = invalid
    with pytest.raises(SystemExit, match=name):
        deploy.runtime_keys()


def test_short_password_fails_closed(environment):
    os.environ["DEMO_PASSWORD"] = secrets.token_hex(8)
    with pytest.raises(SystemExit, match="DEMO_PASSWORD"):
        deploy.runtime_keys()


def test_invalid_optional_key_fails_closed(environment):
    os.environ["POLY_API_KEY"] = "missing"
    with pytest.raises(SystemExit, match="POLY_API_KEY"):
        deploy.runtime_keys()


@pytest.mark.parametrize("setting", ["ORKESTRA_MODEL_URL", "ORKESTRA_MODEL_KEY"])
def test_partial_model_configuration_is_rejected(environment, setting):
    os.environ[setting] = "https://model.invalid/v1" if setting.endswith("_URL") else secrets.token_urlsafe()
    with pytest.raises(SystemExit, match="together"):
        deploy.runtime_keys()


@pytest.mark.parametrize("url", [
    "http://model.invalid", "https://", "https://user@model.invalid", "https://model.invalid:abc",
    "https://model.invalid/v1?query", "https://model.invalid/#fragment", "https://[invalid",
])
def test_reject_invalid_model_base_url(environment, url):
    os.environ.update(ORKESTRA_MODEL_KEY=secrets.token_urlsafe(), ORKESTRA_MODEL_URL=url)
    with pytest.raises(SystemExit, match="HTTPS base URL") as error:
        deploy.runtime_keys()
    assert url not in str(error.value)


@pytest.mark.parametrize("expected,reported", [("scripted", "live"), ("live", "scripted")])
def test_status_requires_matching_model_mode(environment, expected, reported):
    os.environ["DESK_URL"] = "https://desk.invalid"
    client = Mock()
    client.get.side_effect = [httpx.Response(401), httpx.Response(200, json={
        "desk": os.environ["DESK_URL"], "model": reported, "db": "ready",
    })]
    with pytest.raises(SystemExit, match="configuration"):
        deploy.check_access(client, "orkestra", secrets.token_urlsafe(), expected_model=expected)


def graph_status(state, **overrides):
    return httpx.Response(200, json={"desk": os.environ["DESK_URL"], "model": "live",
                                     "db": state, **overrides})


def test_offline_access_check_does_not_wait_for_graph(environment):
    os.environ["DESK_URL"] = "https://desk.invalid"
    client = Mock()
    client.get.side_effect = [httpx.Response(401), graph_status("starting")]
    with patch.object(deploy, "time") as clock:
        deploy.check_access(client, "orkestra", secrets.token_urlsafe(), expected_model="live")
    clock.sleep.assert_not_called()
    assert client.get.call_count == 2


@pytest.mark.parametrize("failure", ["failed", "unknown", "model", "desk", "auth"])
def test_graph_poll_rechecks_configuration_and_fails_closed(environment, failure):
    os.environ["DESK_URL"] = "https://desk.invalid"
    client = Mock()
    last = {"model": graph_status("ready", model="scripted"),
            "desk": graph_status("ready", desk="https://changed.invalid"),
            "auth": httpx.Response(401)}.get(failure, graph_status(failure, note="private diagnostic"))
    client.get.side_effect = [httpx.Response(401), graph_status("starting"), last]
    with patch.object(deploy, "time") as clock, pytest.raises(SystemExit) as error:
        clock.monotonic.return_value = 0
        deploy.check_access(client, "orkestra", secrets.token_urlsafe(),
                            expected_model="live", wait_for_graph=True)
    assert "private diagnostic" not in str(error.value)
    clock.sleep.assert_called_once_with(deploy.GRAPH_POLL_INTERVAL)
    assert client.get.call_count == 3


def test_graph_poll_stops_at_deadline(environment):
    os.environ["DESK_URL"] = "https://desk.invalid"
    client = Mock()
    client.get.side_effect = [httpx.Response(401), graph_status("starting"), graph_status("starting")]
    with patch.object(deploy, "time") as clock, patch.object(deploy, "GRAPH_TIMEOUT", 7):
        clock.monotonic.return_value = 0

        def advance(seconds):
            clock.monotonic.return_value += seconds

        clock.sleep.side_effect = advance
        with pytest.raises(SystemExit, match="Timed out"):
            deploy.check_access(client, "orkestra", secrets.token_urlsafe(),
                                expected_model="live", wait_for_graph=True)
        assert clock.sleep.call_args_list == [call(5), call(2)]
        assert client.get.call_args.kwargs["timeout"] == 2


@pytest.mark.parametrize("url", [
    None, "http://team--orkestra.modal.run", "https://team--orkestra.modal.run.invalid",
    "https://team--orkestra.modal.run@elsewhere.invalid", "https://team--orkestra.modal.run/app",
    "https://other--orkestra.modal.run", "https://team--orkestra-dev.modal.run",
    "https://other--orkestra.us-east.modal.run", "https://team--orkestra.us-east.modal.run.invalid",
    "https://team--orkestra.invalid.modal.run", "https://team--orkestra.us-east.modal.run@other.invalid",
    "https://team--orkestra.us-east.modal.run//", "https://team--orkestra.us-east.modal.run?test",
])
def test_reject_unexpected_origins(url):
    with pytest.raises(SystemExit):
        deploy.modal_origin(url, "orkestra", "team")


@pytest.mark.parametrize("anonymous", [200, 302, 401, 503])
def test_reject_public_or_redirected_services(anonymous):
    def respond(request):
        seen.append("authorization" in request.headers)
        return httpx.Response(302 if seen[-1] else anonymous,
                              headers={"Location": "https://elsewhere.invalid/"})

    seen = []
    with httpx.Client(base_url="https://offline.invalid", transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(SystemExit):
            deploy.check_access(client, deploy.DESK, secrets.token_urlsafe())
    assert seen == ([False, True] if anonymous == 401 else [False])


def test_deployment_rejects_broken_desk_form_policy():
    client = Mock()
    client.get.side_effect = [httpx.Response(401), httpx.Response(200),
                              httpx.Response(200, headers={"Referrer-Policy": "no-referrer"})]
    with pytest.raises(SystemExit, match="form policy"):
        deploy.check_access(client, deploy.DESK, secrets.token_urlsafe())
    assert client.get.call_args.args[0] == "/claim/CM000869"


@pytest.mark.parametrize("flag", [None, "", "0"])
@pytest.mark.parametrize("key_present", [False, True])
def test_realtime_defaults_off_and_clears_both_settings(environment, flag, key_present):
    if flag is not None:
        os.environ["ORKESTRA_REALTIME_ENABLED"] = flag
    if key_present:
        os.environ["OPENAI_API_KEY"] = secrets.token_urlsafe()
    keys = deploy.runtime_keys()
    assert keys["ORKESTRA_REALTIME_ENABLED"] == keys["OPENAI_API_KEY"] == ""
    assert not set(deploy.REALTIME_SETTINGS).intersection(os.environ)


@pytest.mark.parametrize("flag,key", [("true", "unused"), ("01", "unused"), ("1", ""),
                                       ("1", " "), ("1", "missing"), ("1", "invalid value")])
def test_realtime_rejects_invalid_opt_in_before_publish(environment, flag, key):
    os.environ.update(ORKESTRA_REALTIME_ENABLED=flag, OPENAI_API_KEY=key)
    with pytest.raises(SystemExit, match="OPENAI_API_KEY|ORKESTRA_REALTIME_ENABLED") as error:
        deploy.runtime_keys()
    if key.strip():
        assert key not in str(error.value)


def test_realtime_forwarding_is_main_only_and_opt_in():
    workflow = Path(".github/workflows/deploy.yml").read_text()
    assert "ORKESTRA_REALTIME_ENABLED: ${{ secrets.ORKESTRA_REALTIME_ENABLED }}" in workflow
    assert "OPENAI_API_KEY: ${{ secrets.ORKESTRA_REALTIME_ENABLED == '1' && secrets.OPENAI_API_KEY || '' }}" in workflow
    for path in (".github/workflows/deploy-staging.yml", "scripts/ci_deploy_staging.py", "deploy/modal_staging.py"):
        assert all(name not in Path(path).read_text() for name in deploy.REALTIME_SETTINGS)


@pytest.mark.parametrize("with_realtime", [False, True])
@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("with_poly", ["absent", "key_only", "complete"])
@pytest.mark.parametrize("with_model", [None, "custom", "gemini"])
def test_publish_only_uses_fresh_desk_metadata(environment, existing, with_poly, with_model, with_realtime):
    os.environ["GITHUB_SHA"] = "a" * 40
    os.environ["DESK_URL"] = "https://legacy.invalid"
    modal = Mock()
    modal.exception.AlreadyExistsError = FileExistsError
    if existing:
        modal.Secret.objects.create.side_effect = FileExistsError
    supplied = {"absent": {}, "key_only": {"POLY_API_KEY": POLY["POLY_API_KEY"]}, "complete": POLY}[with_poly]
    os.environ.update(supplied)
    model_key = secrets.token_urlsafe(24) if with_model == "custom" else ""
    model_url = "https://model.invalid/v1" if with_model == "custom" else ""
    gemini_key = secrets.token_urlsafe(24) if with_model == "gemini" else ""
    os.environ.update(ORKESTRA_MODEL_KEY=model_key, ORKESTRA_MODEL_URL=model_url, GEMINI_API_KEY=gemini_key)
    voice_key = secrets.token_urlsafe()
    os.environ.update(ORKESTRA_REALTIME_ENABLED="1" if with_realtime else "", OPENAI_API_KEY=voice_key)
    keys = deploy.runtime_keys()
    assert keys["ORKESTRA_REALTIME_ENABLED"] == ("1" if with_realtime else "")
    assert keys["OPENAI_API_KEY"] == (voice_key if with_realtime else "")
    assert all(keys[name] == supplied.get(name, "") for name in POLY)
    assert set(keys) == {"DEMO_PASSWORD", "GEMINI_API_KEY", "ORKESTRA_MODEL_KEY", "ORKESTRA_MODEL_URL",
                         "FIRECRAWL_API_KEY", "FAL_KEY", "OPENAI_API_KEY", "ORKESTRA_REALTIME_ENABLED", *POLY}
    assert (keys["ORKESTRA_MODEL_KEY"], keys["ORKESTRA_MODEL_URL"]) == (model_key, model_url)
    assert keys["GEMINI_API_KEY"] == gemini_key
    assert not set(keys).intersection(os.environ)
    assert not keys["FIRECRAWL_API_KEY"] and not keys["FAL_KEY"]
    domain = "us-east.modal.run" if existing else "modal.run"
    desk = f"https://team--harbourline-payments.{domain}"
    calls = []
    graph_states = iter(["starting", "ready"])

    def load(module):
        _, function, label = next(item for item in deploy.SERVICES if item[0] == module)
        if label == "orkestra":
            assert os.environ["DESK_URL"] == desk
        service = Mock()
        service.app.deploy.side_effect = lambda **kwargs: calls.append(label)
        getattr(service, function).get_web_url.return_value = f"https://team--{label}.{domain}/"
        return service

    def respond(request):
        assert request.method == "GET" and request.url.host == f"team--{calls[-1]}.{domain}"
        if "authorization" not in request.headers:
            return httpx.Response(401)
        assert request.headers["authorization"] == "Bearer " + keys["DEMO_PASSWORD"]
        if calls[-1] == deploy.DESK and request.url.path == "/claim/CM000869":
            return httpx.Response(200, headers={"Referrer-Policy": "same-origin"})
        if calls[-1] == "orkestra":
            return graph_status(next(graph_states), desk=desk, model="live" if with_model else "scripted")
        return httpx.Response(200)

    client = httpx.Client

    def offline(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return client(transport=httpx.MockTransport(respond), **kwargs)

    with (patch.object(deploy, "import_module", load), patch.object(httpx, "Client", offline),
          patch.object(deploy, "time") as clock):
        clock.monotonic.return_value = 0
        deploy.publish(modal, keys)
        clock.sleep.assert_called_once_with(deploy.GRAPH_POLL_INTERVAL)
    assert calls == [deploy.DESK, deploy.DOCS, "orkestra"]
    auth = {"DEMO_PASSWORD": keys["DEMO_PASSWORD"]}
    assert modal.Secret.objects.create.call_args_list == [
        call("orkestra-keys", keys), call("orkestra-demo-auth", auth)]
    if existing:
        assert modal.Secret.from_name.call_args_list == [call("orkestra-keys"), call("orkestra-demo-auth")]
        assert modal.Secret.from_name.return_value.update.call_args_list == [call(keys), call(auth)]


POLY = {"POLY_REGION": "studio", "POLY_AGENT_ID": "AGENT-demo", "POLY_ENVIRONMENT": "sandbox",
        "POLY_API_KEY": secrets.token_urlsafe(), "POLY_DEMO_NUMBER": "+" + "1" * 11, "POLY_CALLS_ENABLED": "1"}


def test_gemini_forwarding_and_conflicting_settings(environment):
    workflow = Path(".github/workflows/deploy.yml").read_text()
    assert workflow.count("GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}") == 1
    os.environ.update(GEMINI_API_KEY=secrets.token_urlsafe(), ORKESTRA_MODEL_URL="https://other.invalid/v1",
                      ORKESTRA_MODEL_KEY=secrets.token_urlsafe())
    with pytest.raises(SystemExit, match="GEMINI_API_KEY alone"):
        deploy.runtime_keys()


def test_polyai_forwarding(environment):
    workflow = Path(".github/workflows/deploy.yml").read_text()
    assert "environment: private-demo" in workflow
    assert "workflow_dispatch:" in workflow and "default: false" in workflow and "push:" not in workflow
    os.environ.update(POLY)
    keys = deploy.runtime_keys()
    for name, value in POLY.items():
        assert workflow.count(name + ": ${{ secrets." + name + " }}") == 1
        assert keys[name] == value and name not in os.environ


@pytest.mark.parametrize("name", set(POLY) - {"POLY_CALLS_ENABLED"})
@pytest.mark.parametrize("value", ["", "missing"])
def test_incomplete_enabled_config_stops_before_publish(environment, name, value):
    os.environ.update(POLY)
    os.environ[name] = value
    with pytest.raises(SystemExit, match=name):
        deploy.runtime_keys()


@pytest.mark.parametrize("name,value", [
    ("POLY_CALLS_ENABLED", "true"), ("POLY_AGENT_ID", "../wrong"), ("POLY_REGION", "us.invalid"),
    ("POLY_ENVIRONMENT", "default"), ("POLY_DEMO_NUMBER", "invalid"),
])
def test_invalid_polyai_config_redacted(environment, name, value):
    os.environ.update(POLY)
    os.environ[name] = value
    with pytest.raises(SystemExit) as exc:
        deploy.runtime_keys()
    assert str(exc.value) == f"Missing or invalid private-demo secret {name}"
