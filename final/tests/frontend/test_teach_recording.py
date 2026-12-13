"""Offline only. Exercise native browser recording with a canvas and a generated tone."""
import base64
import io
import wave
from pathlib import Path
from urllib.parse import urlsplit

import pytest

pw = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parents[2] / "frontend"

CAPTURE = """
window.tracks = [];
window.revoked = [];
const revoke = URL.revokeObjectURL.bind(URL);
URL.revokeObjectURL = url => { revoked.push(url); revoke(url) };
Object.defineProperty(navigator, "mediaDevices", {value:{
  async getDisplayMedia() {
    if(window.deny) throw new DOMException("Cancelled", "NotAllowedError");
    const canvas = document.createElement("canvas");
    canvas.width=320; canvas.height=180;
    const ctx = canvas.getContext("2d"), stream = canvas.captureStream(12);
    const [track] = stream.getVideoTracks();
    window.displayTrack=track;
    tracks.push(track);
    let x=0;
    const draw=()=>{
      ctx.fillStyle=window.colour; ctx.fillRect(0,0,320,180);
      ctx.fillStyle="white"; ctx.fillRect(x++ % 320,140,12,12);
      if (track.readyState==="live") requestAnimationFrame(draw);
    };
    draw();
    return stream;
  },
  async getUserMedia() {
    if(window.denyMic) throw new DOMException("Blocked", "NotAllowedError");
    const ctx = new AudioContext(), tone=ctx.createOscillator();
    const output=ctx.createMediaStreamDestination();
    tone.connect(output); tone.start();
    tracks.push(...output.stream.getTracks());
    return output.stream;
  }
}});
"""


@pytest.fixture
def browser():
    with pw.sync_playwright() as playwright:
        try:
            instance = playwright.chromium.launch()
        except pw.Error as error:
            if "Executable doesn't exist" in str(error):
                pytest.skip("Install Playwright Chromium to exercise screen recording")
            raise
        yield instance
        instance.close()


def test_recording_review(browser):
    page = browser.new_page(service_workers="block", reduced_motion="reduce")
    page.set_default_timeout(5000)
    page.add_init_script(CAPTURE)
    requests, errors, pending, confirmations = [], [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    html = (ROOT / "index.html").read_text().replace("__PREVIEW__", "0")
    for feature in ("teach", "check", "work", "workspace"):
        if (ROOT / f"{feature}.html").exists():
            html = html.replace(f"<!-- {feature} -->", (ROOT / f"{feature}.html").read_text())

    def respond(route):
        url = urlsplit(route.request.url)
        if url.hostname != "offline.invalid":
            return route.abort()
        if url.path == "/app":
            return route.fulfill(body=html, content_type="text/html")
        if url.path.startswith("/assets/"):
            return route.fulfill(path=ROOT / url.path.lstrip("/"))
        if url.path == "/api/status":
            return route.fulfill(json={"model": "live"})
        if url.path == "/api/activity":
            return route.fulfill(json={"run": 0, "walkthrough_id": None, "entries": []})
        requests.append(url.path)
        if url.path == "/api/recording":
            pending.append(route)
        elif url.path == "/api/confirm-steps":
            confirmations.append(route.request.post_data_json)
            route.fulfill(json={"ok": True, "steps": confirmations[-1]["steps"]})
        else:
            route.abort()

    def analyse():
        page.click("#analyseClip")
        for _ in range(200):
            if pending:
                return pending.pop()
            page.wait_for_timeout(25)
        pytest.fail(page.inner_text("#teachNote"))

    page.route("**/*", respond)
    page.goto("https://offline.invalid/app")
    page.evaluate('go("teach")')
    page.check("#recordMic")

    # A recorder failure must release both devices and allow a fresh capture.
    page.click("#recBtn")
    page.wait_for_selector("#doneBtn")
    assert page.evaluate("tracks.map(t=>[t.kind,t.readyState])") == [["video", "live"], ["audio", "live"]]
    page.evaluate("() => { clip.recorder.stop=()=>{throw new DOMException('Stop failed')} }")
    page.click("#doneBtn")
    assert page.evaluate("tracks.map(t=>t.readyState)") == ["ended", "ended"]
    assert "Could not finish" in page.inner_text("#teachNote")
    assert page.is_visible("#recBtn") and not page.is_visible("#recbar")
    assert not requests and not errors

    for index, colour in enumerate(("red", "blue")):
        page.evaluate("colour => { window.colour=colour }", colour)
        if index:
            page.uncheck("#recordMic")
        page.click("#recBtn")
        page.wait_for_selector("#doneBtn")
        page.wait_for_timeout(1350)
        if index:
            page.evaluate("displayTrack.stop(); displayTrack.dispatchEvent(new Event('ended'))")
        else:
            page.click("#doneBtn")
        page.wait_for_selector("#clipPlayer")
        assert not pending
        assert page.eval_on_selector("#analyseClip", "el=>el.getBoundingClientRect().bottom<=innerHeight")
        assert not page.locator(".nav.reached[data-page=learned]").count()
        assert page.evaluate("tracks.every(t=>t.readyState==='ended')")
        assert page.eval_on_selector("#clipPlayer", "v=>v.controls && v.duration>0 && isFinite(v.duration)")
        page.eval_on_selector("#clipPlayer", "v=>v.play()")
        page.wait_for_function("document.querySelector('#clipPlayer').currentTime > 0.1")
        colour_pixel = page.eval_on_selector("#clipPlayer", """async v=>{
            v.pause();
            await new Promise(resolve=>{ v.onseeked=resolve; v.currentTime=v.duration/2 });
            const ctx=document.createElement('canvas').getContext('2d');
            ctx.drawImage(v,0,0); return [...ctx.getImageData(80,80,1,1).data];
        }""")
        assert colour_pixel[2*index] > 200 and colour_pixel[2-2*index] < 50
        assert not pending
        route = analyse()
        body = route.request.post_data_json
        times = body["frame_timestamps_ms"]
        assert len(times) == len(body["frames"]) and times == sorted(set(times))
        assert all(0 <= ms < page.eval_on_selector("#clipPlayer", "v=>v.duration*1000") for ms in times)
        assert body["frames"] and not body["narration"] and body["origin"] == "recording"
        assert page.evaluate("""async ([url,i])=>{
            const image=new Image(); image.src=url; await image.decode();
            const ctx=document.createElement('canvas').getContext('2d');
            ctx.drawImage(image,0,0); return ctx.getImageData(80,80,1,1).data[2*i]>200;
        }""", [body["frames"][0], index])
        if index == 0:
            with wave.open(io.BytesIO(base64.b64decode(body["audio"]))) as audio:
                assert audio.getframerate() == 16000 and audio.getnchannels() == 1
                assert audio.getnframes() > 8000 and any(audio.readframes(audio.getnframes()))
            route.abort()
            page.get_by_role("button", name="Retry analysis").wait_for()
            assert page.locator("#clipPlayer").is_visible()
            route = analyse()
            route.fulfill(json={"ok": True, "learned": {"steps": ["Unrelated sample"], "origin": "sample"}})
            page.get_by_text("The result did not match", exact=False).wait_for()
            assert not page.locator("#stepList li").count()
            route = analyse()
        else:
            assert not body["audio"]
        step = f"Check {colour} inventory"
        route.fulfill(json={"ok": True, "learned": {"steps": [step], "job": "Review inventory", "origin": "recording"}})
        page.wait_for_selector("#stepList li")
        assert page.input_value("#stepList textarea") == step
        assert "No matching timestamp" in page.inner_text(".stepFrame")
        assert page.evaluate("revoked.length") == index+1
        if not index:
            page.click("#againBtn")
    page.locator("#stepList textarea").fill("Check stock levels")
    page.click("#okBtn")
    page.wait_for_selector(".banner.yes")
    assert page.inner_text("#stepList li p") == "Check stock levels"
    assert requests == ["/api/recording"]*4 + ["/api/confirm-steps"]
    assert "Your screen recording" in page.inner_text(".stepOrigin")
    assert "Edited by you" in page.inner_text("#editSummary")
    assert not page.locator("#runBtn, #useClaimsDemo").count()
    assert "Review only" in page.inner_text("#runScope")
    assert not page.is_visible("#rulesUrl")
    page.click("#teachAnother")
    page.evaluate("window.deny=true")
    page.click("#recBtn")
    page.wait_for_selector("#teachNote .warn")
    assert not page.locator("#stepList li").count()
    assert not page.locator("#useClaimsDemo").count()
    page.set_input_files("#upFile", {"name":"empty.mp4","mimeType":"video/mp4","buffer":b""})
    assert "Nothing" in page.inner_text("#teachNote")
    page.set_input_files("#upFile", {"name":"bad.mp4","mimeType":"video/mp4","buffer":b"broken"})
    page.get_by_text("This clip could not be played.", exact=False).wait_for()
    assert page.evaluate("revoked.length") == 3
    page.evaluate("window.deny=false;window.denyMic=true")
    page.check("#recordMic")
    page.set_viewport_size({"width":390,"height":844})
    page.click("#recBtn")
    page.wait_for_selector("#doneBtn")
    assert "Screen only" in page.inner_text("#recText")
    page.wait_for_timeout(800)
    page.click("#doneBtn")
    page.wait_for_selector("#clipPlayer")
    assert page.eval_on_selector("#clipReview", "el=>el.scrollWidth<=el.clientWidth")
    page.evaluate("window.upload = new File([clip.video], 'stock.webm', {type:clip.video.type})")
    stale = analyse()
    page.click("#discardClip")
    stale.fulfill(json={"ok": True, "learned": {"steps": ["Stale step"]}})
    page.evaluate("""() => {
        const files = new DataTransfer();
        files.items.add(window.upload);
        const input = document.getElementById('upFile');
        input.files = files.files;
        input.dispatchEvent(new Event('change'));
    }""")
    page.wait_for_selector("#clipPlayer")
    assert not page.locator("#stepList li").count()
    uploaded = analyse()
    assert uploaded.request.post_data_json["origin"] == "upload"
    ms = uploaded.request.post_data_json["frame_timestamps_ms"][0]
    uploaded.fulfill(json={"ok": True, "learned": {
        "steps": ["Restock", "Exclude me", "Check stock"], "origin": "upload", "walkthrough_id": "upload1",
        "step_details": [{"text": "Restock", "timestamp_ms": ms},
                         {"text": "Mismatched", "timestamp_ms": ms},
                         {"text": "Check stock", "timestamp_ms": ms + 10000}]}})
    page.wait_for_selector("#okBtn")
    assert "Your uploaded video" in page.inner_text(".stepOrigin")
    page.wait_for_selector("#stepFrame0 img")
    assert page.locator("#stepList img").count() == 1
    assert page.eval_on_selector("#stepFrame0 img", """async image=>{
        await image.decode();
        const ctx=document.createElement('canvas').getContext('2d');
        ctx.drawImage(image,0,0);
        return ctx.getImageData(80,80,1,1).data[2]>200;
    }""")
    assert page.eval_on_selector("#learnedBody", "el=>el.scrollWidth<=el.clientWidth")
    page.fill("#stepText0", "Restock shelves")
    for i in range(3):
        page.uncheck(f"#include{i}")
    assert page.is_disabled("#okBtn")
    page.press("#include0", "Space")
    assert page.input_value("#stepText0") == "Restock shelves"
    page.check("#include2")
    page.click("#later0")
    page.click("#later1")
    assert page.locator("#stepList li").nth(2).locator("img").count() == 1
    page.click("#addStep")
    assert page.is_disabled("#okBtn")
    page.keyboard.type("Close the list")
    page.click("#okBtn")
    page.wait_for_selector("#teachAnother")
    assert not page.locator("#runBtn, #useClaimsDemo").count()
    assert "/api/saved-recording" not in requests and "/api/run" not in requests
    assert confirmations[-1] == {"steps": ["Check stock", "Restock shelves", "Close the list"],
                                 "step_indices": [2, 0, None], "learned": {"walkthrough_id": "upload1"}}
    assert "Exclude me" not in page.inner_text("#stepList")
    assert page.locator("#stepList img").count() == 1 and not page.locator("#addStep").count()
    # Five preview URLs and one for the local thumbnail decoder.
    page.wait_for_function("revoked.length===6")
    thumbnail = page.get_attribute("#stepFrame0 img", "src")
    page.click("#teachAnother")
    page.evaluate("""() => {
        const input=document.getElementById('upFile'), files=new DataTransfer();
        files.items.add(window.upload);
        input.files=files.files;
        input.dispatchEvent(new Event('change'));
    }""")
    page.wait_for_selector("#clipPlayer")
    page.click("#retakeClip")
    page.wait_for_selector("#doneBtn")
    assert page.evaluate("revoked.length") == 8
    assert thumbnail in page.evaluate("revoked")
    page.evaluate("window.dispatchEvent(new Event('pagehide'))")
    assert page.evaluate("tracks.every(t=>t.readyState==='ended')")
    assert not errors


@pytest.mark.parametrize("origin", ["recording", "upload"])
@pytest.mark.parametrize("direct", ["strict", "demo", "manual", "reference", None])
def test_harbourline_handoff(browser, origin, direct):
    page = browser.new_page(service_workers="block", reduced_motion="reduce",
                            viewport={"width": 390 if origin == "upload" else 1366, "height": 844})
    page.set_default_timeout(5000)
    errors, confirms, starts, writes = [], [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    html = (ROOT / "index.html").read_text().replace("__PREVIEW__", "0")
    for feature in ("teach", "check", "work", "workspace"):
        html = html.replace(f"<!-- {feature} -->", (ROOT / f"{feature}.html").read_text())

    def respond(route):
        url = urlsplit(route.request.url)
        if url.hostname != "offline.invalid":
            return route.abort()
        if url.path == "/app":
            return route.fulfill(body=html, content_type="text/html")
        if url.path.startswith("/assets/"):
            return route.fulfill(path=ROOT / url.path.lstrip("/"))
        if route.request.method == "POST":
            writes.append(url.path)
        if url.path == "/api/recording":
            return route.fulfill(json={"ok": True, "learned": {"steps": ["Review an unclear action"],
                                      "origin": origin, "walkthrough_id": "desk1",
                                      "target": "harbourline_claims" if direct == "strict" else None,
                                      "demo_target": "harbourline_claims" if direct == "demo" else None}})
        if url.path == "/api/confirm-steps":
            confirms.append(route.request.post_data_json)
            valid = len(confirms) > 1
            return route.fulfill(json={"ok": True, "steps": confirms[-1]["steps"], "walkthrough_id": "desk1",
                                       "approval_id": "approved1", "execution": {"supported": valid,
                                       "adapter": "harbourline_claims" if valid else None,
                                       "reason": "" if valid else "Step 2 needs a decision check."}})
        if url.path == "/api/run":
            starts.append(route)
            return
        if url.path == "/api/board":
            event = {"kind": "question", "agent": "questioner", "text": "Hold?", "t": 1}
            return route.fulfill(json={"run": 8, "running": False, "entries": [event] if url.query=="since=0" else []})
        if url.path == "/api/answer":
            return route.fulfill(json={"ok": True, "rule_on": False})
        if url.path == "/api/work/screen":
            return route.fulfill(json={"ok": False, "error": "Stopped at the decision tab."})
        if url.path == "/api/activity":
            return route.fulfill(json={"run": 8, "walkthrough_id": "desk1", "entries": []})
        return route.fulfill(json={"model": "live"})

    page.route("**/*", respond)
    page.goto("https://offline.invalid/app")
    if direct:
        expected = {"walkthrough_id": "desk1", "saved_sample": True}
        posts = ["/api/recording"]
        with page.expect_request("**/api/run"):
            page.evaluate("origin=>{void loadWalkthrough({origin,frames:['fixture']})}", origin)
            if direct in ("manual", "reference"):
                page.wait_for_selector("#savedCheck")
                page.fill("#stepText0", "Open claim CM000869.")
                assert not starts
                if direct == "reference":
                    page.click("#okBtn")
                    page.wait_for_selector("#teachAnother")
                    posts.append("/api/confirm-steps")
                assert not starts and "resets the fictional queue" in page.inner_text("#savedScope")
                page.evaluate("() => {const button=document.getElementById('savedCheck');button.click();button.click()}")
                expected["explicit_sample"] = True
        page.wait_for_selector("#p-check")
        assert not page.locator("#okBtn,#runBtn,#useClaimsDemo").count()
        assert starts[0].request.post_data_json == expected
        assert writes == posts + ["/api/run"]
        starts[0].fulfill(json={"ok": True, "run": 8, "model": "scripted", "sample": {
            "origin": "sample", "walkthrough_id": "desk1", "steps": ["Saved example"]}})
        page.locator('#storyAsk button[onclick^="answer("]').last.wait_for()
        assert "Saved sample walkthrough" in page.inner_text("#storyAsk")
        assert "Scripted mode" in page.inner_text("#modeBar")
        assert not page.is_visible("#approvedPlan")
        page.locator('#storyAsk button[onclick^="answer("]').last.click()
        page.locator('#storyAsk button[onclick="toWork()"]').click()
        assert page.is_visible("#workBtn") and "saved Harbourline steps" in page.inner_text("#workBody")
        assert writes == posts + ["/api/run", "/api/answer"] and not errors
        page.close()
        return
    page.evaluate("""origin=>show({origin,walkthrough_id:"desk1",target:"harbourline_claims",
      job:"Process a claim payment",steps:["Open the queue.","Unrelated action.","Check details."]},origin)""", origin)
    assert "resets the fictional queue" in page.inner_text("#runScope")
    assert page.inner_text("#okBtn") == "Approve and run on Harbourline"
    page.uncheck("#include1")
    page.click("#okBtn")
    page.get_by_text("Step 2 (card 3) needs a decision check.").wait_for()
    assert not starts and not page.is_checked("#include1")
    page.fill("#stepText2", "Check the Decision tab.")
    with page.expect_request("**/api/run"):
        page.evaluate("() => { const b=document.getElementById('okBtn'); b.click(); b.click() }")
    page.wait_for_selector("#p-check")
    assert not page.locator("#runBtn,#useClaimsDemo").count()
    assert "Connecting" in page.inner_text("#nowLine")
    steps = ["Open the queue.", "Check the Decision tab."]
    assert confirms[-1] == {"steps": steps, "step_indices": [0, 2], "learned": {"walkthrough_id": "desk1"}}
    assert len(starts) == 1
    assert starts[0].request.post_data_json == {
        "walkthrough_id": "desk1", "approval_id": "approved1", "approved_steps": steps,
        "adapter": "harbourline_claims", "rules_url": "", "scripted": False}
    starts[0].fulfill(json={"ok": True, "run": 8, "model": "live"})
    page.wait_for_function("run===8")
    page.click("#approvedPlan summary")
    assert page.locator("#approvedPlan li").all_inner_texts() == steps
    page.click(".side [data-page=learned]")
    page.click("#viewCheck")
    assert writes == ["/api/confirm-steps", "/api/confirm-steps", "/api/run"]
    page.locator('#storyAsk button[onclick^="answer("]').last.click()
    page.locator('#storyAsk button[onclick="toWork()"]').click()
    assert page.is_visible("#screenBtn") and not page.locator("#workBtn").count()
    assert page.locator("#workBody li").all_text_contents() == steps
    assert writes[-1] == "/api/answer" and not any(url.startswith("/api/work") for url in writes)
    page.click("#screenBtn")
    page.get_by_text("Stopped at the decision tab.").wait_for()
    assert writes[-1] == "/api/work/screen"
    assert page.is_visible("#newWalkthrough")
    assert not errors
    page.close()
