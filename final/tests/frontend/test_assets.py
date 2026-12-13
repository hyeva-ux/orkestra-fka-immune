import re
from fastapi.testclient import TestClient


def test_ui_assets(monkeypatch):
    monkeypatch.setenv("ORKESTRA_PREVIEW", "1")
    from backend.server import web
    with TestClient(web) as app:
        html = app.get("/app").text
        assert html == app.get("/").text == app.get("/dashboard").text
        assert '__DESK_URL__' not in html and 'data-preview="1"' in html
        urls = re.findall(r'(?:href|src)="(/assets/[^"]+)"', html)
        files = [url.partition("?")[0] for url in urls]
        assert '/assets/styles.css' in files and any(f.endswith('.js') for f in files)
        for path, url in zip(files, urls):
            response = app.get(url)
            if path in ("/assets/realtime.js", "/assets/clarification.js", "/assets/work.js"):
                assert url.startswith(path + "?v="), "Bypass previously cached two-step voice scripts"
            if path.endswith(".js"):
                for legacy in ("speechSynthesis", "SpeechSynthesisUtterance", "SpeechRecognition",
                               "Ask me out loud", "Read question", "Use microphone with OpenAI", "/api/question/call"):
                    assert legacy not in response.text, (path, legacy)
            assert response.is_success and response.content
            assert "__DESK_URL__" not in response.text
        assert app.get("/assets/inter.woff2").content.startswith(b"wOF2")

        for feature in ("teach", "check", "work"):
            assert f'id="p-{feature}"' in html
            assert f"/assets/{feature}.js" in files
            assert f"/assets/{feature}.css" in files
            assert f"<!-- {feature} -->" not in html
        assert files[-1] == "/assets/preview.js"
        assert files.count("/assets/motion.js") == 1
        assert files.index("/assets/motion.js") < files.index("/assets/app.js")
        assert "/assets/clarification.css" in files
        assert files.index("/assets/realtime.js") < files.index("/assets/clarification.js") < files.index("/assets/work.js")
        assert "/assets/transitions.js" not in files

        # The agent tracker and the claims system are pages of the same app, each with its own address.
        assert html == app.get("/agents").text == app.get("/claims").text
        assert 'id="p-agents"' in html and 'id="p-claims"' in html and "<!-- workspace -->" not in html
        assert "/assets/workspace.js" in files and "/assets/workspace.css" in files
        for partner in ("gemini", "turingdb", "firecrawl", "polyai", "modal", "fal", "pano"):
            assert app.get(f"/assets/logos/{partner}.svg").text.startswith("<svg")
