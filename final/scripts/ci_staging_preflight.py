"""Exercise staging factories, authentication and both decisions entirely in process."""
from collections import Counter
from contextlib import ExitStack
from io import BytesIO
import os
from pathlib import Path
import secrets
import time
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.modal_hosts import STAGING_APP, STAGING_DESK, STAGING_DOCS
from deploy.modal_staging import service
from scripts.ci_deploy_staging import verify


def rehearse(client, answer, expected):
    def post(path, **body):
        result = client.post(path, json=body).json()
        assert result["ok"], path
        return result

    learned = post("/api/saved-recording")["learned"]
    post("/api/confirm-steps", learned=learned, steps=learned["steps"])
    run = post("/api/run")["run"]
    for _ in range(200):
        question = client.get("/api/question").json()
        if question["waiting"]:
            break
        time.sleep(0.01)
    assert question["waiting"] and not question["call_token"]
    assert post("/api/answer", run=run, decision=answer)["rule_on"] == (answer == "yes")
    assert client.get("/api/work/log").json() == []
    for claim in client.get("/api/work/queue").json():
        client.post("/api/work/pay", json={"run": run, "claim": claim["claim"]}).raise_for_status()
    log = client.get("/api/work/log").json()
    assert Counter(entry["result"] for entry in log) == expected
    print(f"Staging rehearsal passed for {answer}")


def main():
    key = secrets.token_urlsafe(32)
    desk = f"https://offline--{STAGING_DESK}.modal.run"
    os.environ.update(ORKESTRA_STAGING_WORKSPACE="offline", DESK_URL=desk, STAGING_DEMO_PASSWORD=key)
    with ExitStack() as stack:
        def open_service(label):
            app, endpoint = service(Path.cwd(), label, key, "offline", desk)
            assert app.name == label
            client = stack.enter_context(TestClient(endpoint.local(), follow_redirects=False))
            verify(client, label, key, desk)
            if label != STAGING_APP:
                page = "/" if label == STAGING_DESK else "/d/claims-and-payments-handbook"
                assert "Staging · " in client.get(page, auth=("demo", key)).text
            return client

        payments = open_service(STAGING_DESK)
        open_service(STAGING_DOCS)

        def route(_opener, request, timeout):
            assert request.full_url.startswith(desk + "/api/")
            assert request.get_header("Authorization") == "Bearer " + key
            response = payments.request(request.method, request.selector, content=request.data,
                                        headers=dict(request.header_items()))
            response.raise_for_status()
            return BytesIO(response.content)

        stack.enter_context(patch("urllib.request.OpenerDirector.open", route))
        client = open_service(STAGING_APP)
        client.auth = ("demo", key)
        assert not client.post("/api/recording", json={"frames": ["fictional"]}).json()["ok"]
        rehearse(client, "yes", {"paid": 17, "sent back": 5, "held": 2})
        rehearse(client, "no", {"paid": 19, "sent back": 5})


if __name__ == "__main__":
    main()
