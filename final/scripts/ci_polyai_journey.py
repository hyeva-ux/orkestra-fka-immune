"""Drive the private app through an in-process HTTPS client. No real credentials or calls."""
import io
import json
import os
import secrets
from unittest.mock import patch
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ORIGIN = "https://offline.invalid"
CALL = "/api/question/call"
QUESTION = "Should I hold claims with open investigations?"


def investigate(procedure, finding, model, board, *, validate_proposal):
    from orkestra.discover import Condition
    validate_proposal(Condition(("Claim", "SIUInvestigation"), "open", "opened_date", "closed_date"))
    board.post("questioner", "question", QUESTION, plain=QUESTION)
    return {"question": QUESTION}


def rehearse(browser, client, runtime, case, approve):
    calls, submissions, gates, errors = [], [], [], []
    page = browser.new_page(service_workers="block")
    page.on("pageerror", lambda error: errors.append(error))

    def desk(path, body):
        if path == "/api/reset":
            return {"ok": True}
        assert path == "/api/gate"
        gates.append(body["on"])
        return {"gate": body["on"]}

    def provider(request, timeout):
        calls.append(request)
        if case == "timeout":
            raise TimeoutError(os.environ["POLY_API_KEY"])
        response = io.BytesIO(b'{"status":"QUEUED","callSid":"OUT-mock"}')
        response.status = 200
        return response

    def route_request(route):
        req = route.request
        if not req.url.startswith(ORIGIN + "/"):
            return route.abort()
        path = urlsplit(req.url).path
        if path == CALL:
            submissions.append(req.post_data_json)
            if case == "disconnect":
                return route.abort()
        headers = {k: v for k, v in req.headers.items() if k in ("origin", "content-type", "sec-fetch-site")}
        response = client.request(req.method, req.url, headers=headers, content=req.post_data_buffer)
        for name in ("POLY_API_KEY", "POLY_DEMO_NUMBER", "DEMO_PASSWORD"):
            assert os.environ[name] not in response.text
        route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

    page.route("**/*", route_request)
    page.set_default_timeout(6000)
    with patch.object(runtime, "desk", desk), patch("urllib.request.OpenerDirector.open", side_effect=provider):
        page.goto(ORIGIN + "/app")
        expect(page.locator('[data-preview="0"]')).to_have_count(1)
        page.get_by_role("button", name="Try now").click()
        page.locator("#sampleBtn").click()
        page.locator("#okBtn").click()
        page.locator("#runBtn").click()
        # The manual choice appears immediately and never dials the independent phone API.
        card = page.locator("#clarification")
        expect(card).to_contain_text("Text only")
        expect(page.locator("#storyAsk")).not_to_contain_text("PolyAI")
        expect(card.locator(".pickup")).to_be_hidden()
        expect(card.locator(".call-live p")).to_be_visible()
        expect(card.locator(".call-choices")).to_be_visible()
        card.locator(".cancel").click()
        assert not submissions and not calls

        # Exercise the existing authenticated endpoint separately with a mocked provider.
        question = client.get("/api/question").json()
        if case in {"disabled", "scripted"}:
            assert not question["call_token"]
        else:
            body = dict(run=question["run"], consent=True, call_token=question["call_token"])
            if case == "stale":
                runtime.flow["question"]["call_token"] = secrets.token_urlsafe()
            submit = """async body => {
                try {
                    return await (await fetch('/api/question/call', {
                        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
                    })).json()
                } catch { return null }
            }"""
            result = page.evaluate(submit, body)
            assert submissions == [body]
            if case == "disconnect":
                assert result is None
            else:
                assert {"queued":"queued", "timeout":"could not confirm", "stale":"unavailable"}[case] in result["message"]
                assert not page.evaluate(submit, body)["ok"]
        assert runtime.flow["answer"] is None and not gates
        name = "Approve the rule" if approve else "Keep the job as taught"
        page.get_by_role("button", name=name).click()
        expect(page.locator("#storyAsk").get_by_role("button", name="Put it to work")).to_be_visible()
        assert gates == [approve] and not errors
        assert len(calls) == int(case in {"queued", "timeout"})
        if calls:
            assert json.loads(calls[0].data)["metadata"] == {
                "orkestra_run": str(runtime.board["run"]), "orkestra_question": QUESTION}
    page.close()
    print(f"Simulated {case} and independent decision passed")


def main():
    os.environ.update(ORKESTRA_REALTIME_ENABLED="0", ORKESTRA_PRIVATE="1", ORKESTRA_PREVIEW="0", DEMO_PASSWORD=secrets.token_urlsafe(),
                      ORKESTRA_MODEL_KEY=secrets.token_urlsafe(), ORKESTRA_MODEL_URL=ORIGIN,
                      ORKESTRA_KEYS_FILE=os.devnull, GEMINI_API_KEY="",
                      POLY_API_KEY=secrets.token_urlsafe(),
                      POLY_REGION="studio", POLY_AGENT_ID="AGENT-demo", POLY_ENVIRONMENT="sandbox",
                      POLY_DEMO_NUMBER="+" + "1" * 11, POLY_CALLS_ENABLED="1", DESK_URL=ORIGIN)
    with patch("threading.Thread.start"):
        from backend import runtime, check
        from backend.server import web
        from backend.demo_auth import private_demo
    with (patch.object(check, "ensure_db", return_value=True), patch("orkestra.model.Ensemble"),
          patch("orkestra.orchestra.run", investigate), sync_playwright() as playwright,
          TestClient(private_demo(web), base_url=ORIGIN) as client):
        assert client.get("/api/question").status_code == 401
        client.headers["Authorization"] = "Bearer " + os.environ["DEMO_PASSWORD"]
        assert client.post(CALL, json={}, headers={"Origin": "https://other.invalid"}).status_code == 403
        browser = playwright.chromium.launch()
        for case in ("queued", "timeout", "stale", "disconnect", "scripted", "disabled"):
            if case == "disabled":
                os.environ.pop("POLY_CALLS_ENABLED")
            with patch.dict(os.environ, ORKESTRA_MODEL_URL="" if case == "scripted" else ORIGIN):
                rehearse(browser, client, runtime, case, case in {"queued", "stale"})
        browser.close()


if __name__ == "__main__":
    main()
