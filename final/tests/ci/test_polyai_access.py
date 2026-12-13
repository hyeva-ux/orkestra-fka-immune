"""Only artificial credentials and in-memory HTTP responses."""
import secrets
from unittest.mock import patch

import httpx
import pytest

from scripts.check_polyai_access import check


@pytest.mark.parametrize("status,agent", [(200, "AGENT-test"), (200, "other"), (302, ""), (403, "")])
def test_read_only_access_check(status, agent, capsys):
    key = secrets.token_urlsafe()
    seen = []

    def respond(request):
        seen.append(request.method)
        assert str(request.url) == "https://api.studio.poly.ai/v1/accounts/ws-test/agents"
        assert request.headers["x-api-key"] == key
        return httpx.Response(status, headers={"Location": "https://other.invalid/"},
                              json=[{"agentId": agent, "accountId": "ws-test", "agentName": key}])

    client = httpx.Client
    with (patch("getpass.getpass", return_value=key),
          patch("httpx.Client", side_effect=lambda **kw: client(transport=httpx.MockTransport(respond), **kw))):
        if status == 200 and agent == "AGENT-test":
            check("studio", "ws-test", "AGENT-test")
        else:
            with pytest.raises(SystemExit) as error:
                check("studio", "ws-test", "AGENT-test")
            assert key not in str(error.value)
    assert seen == ["GET"]
    assert key not in str(capsys.readouterr())


def test_untrusted_region_rejected_before_key_entry():
    with patch("getpass.getpass") as prompt, pytest.raises(SystemExit):
        check("us.example.invalid", "ws-test", "AGENT-test")
    prompt.assert_not_called()
