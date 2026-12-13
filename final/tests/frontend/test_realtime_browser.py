"""Offline Chromium. Replace media capture, WebRTC, audio playback and HTTP."""
from pathlib import Path
from urllib.parse import urlsplit

import pytest

pw = pytest.importorskip("playwright.sync_api")
ASSET = Path(__file__).resolve().parents[2] / "frontend/assets/realtime.js"

MOCKS = """
let optIn=true, speakerLoud=true, micLoud=true;
const proofLog=[], order=[];
window.MediaStream=class {constructor([track]){this.track=track}};
window.AudioContext=class {
  async resume() {}
  async close() {}
  createMediaStreamSource(stream){return {connect(meter){meter.source=stream.track}}}
  createAnalyser(){return {getFloatTimeDomainData(frame){frame[0]=(this.source===mic?micLoud:speakerLoud)?0.2:0}}}
};
const aborter = new AbortController(), choices = [], transcripts = [], errors = [];
let peer, channel, handle, rejected, grant, captures = 0, delay = false;
const track = () => ({enabled:true, stop(){this.ended = true}});
const mic = track(), speaker = track();
Object.defineProperty(navigator, "mediaDevices", {value:{
  async getUserMedia({audio, video}) {
    if (!audio || video !== false) throw Error("Audio only");
    captures++;
    if (delay) await new Promise(resolve => grant = resolve);
    return {getTracks:()=>[mic], getAudioTracks:()=>[mic]};
  }
}});
window.Audio = class { async play() {} pause() {} };
window.RTCPeerConnection = class {
  constructor() { peer = this; }
  addTrack(t) { if (t.enabled || t !== mic) throw Error("Not muted"); }
  createDataChannel(label) {
    return channel = {label, sent:[], send(msg){this.sent.push(JSON.parse(msg))},
                      close(){this.closed=true;this.onclose()}};
  }
  async createOffer() { return {sdp:"synthetic offer"}; }
  async setLocalDescription() {}
  async setRemoteDescription({sdp}) {
    if (sdp !== "synthetic answer") throw Error("wrong SDP");
    this.ontrack({track:speaker, streams:[{}]});
  }
  close(){this.closed=true}
};
const emit = (type, data={}) => channel.onmessage({data:JSON.stringify({type,...data})});
const begin = () => {
  emit("session.created"); emit("session.created");
  emit("response.created",{response:{id:"resp"}});
  emit("output_audio_buffer.started",{response_id:"resp"});
};
const questionDone = (text="Hold?",id="resp") => {
  emit("response.done", {response:{id,status:"completed",output:[
    {id:"assistant",type:"message",role:"assistant",content:[{type:"output_audio",transcript:text}]}
  ]}});
};
const finalQuestion = (text="Hold?",id="resp") => {
  questionDone(text,id);
  emit("output_audio_buffer.stopped",{response_id:id});
};
const ack = (previous="assistant") => emit("input_audio_buffer.committed",{item_id:"reply",previous_item_id:previous});
const reply = (text, more={}) => emit("conversation.item.input_audio_transcription.completed",
  {item_id:"reply",transcript:text,logprobs:[{token:text,logprob:-0.01}],...more});
const start = async () => {
  try {
    handle = await OrkestraVoice.start({
      run:7, signal:aborter.signal, question:"Hold?", applySpokenDecision:optIn,
      onTranscript:(text,role)=>{order.push(role);transcripts.push([text,role])},
      onChoice:(value,proof)=>{order.push("choice");choices.push(value);proofLog.push(proof)}, onError:message=>errors.push(message)
    });
  } catch(e) { rejected = e.name + ": " + e.message; }
};
"""


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as playwright:
        try:
            instance = playwright.chromium.launch()
        except pw.Error as error:
            if "Executable doesn't exist" in str(error):
                pytest.skip("Install Playwright Chromium for mocked WebRTC")
            raise
        yield instance
        instance.close()


@pytest.fixture
def voice(browser):
    page = browser.new_page(service_workers="block")
    page.set_default_timeout(3000)
    state = dict(available=True, run=7, voice_context="Hold?", fail=False)
    posts, unexpected = [], []
    page.on("pageerror", lambda error: unexpected.append(str(error)))

    def route_request(route):
        request = route.request
        url = urlsplit(request.url)
        if url.hostname == "offline.invalid":
            if url.path == "/":
                return route.fulfill(content_type="text/html", headers={"Referrer-Policy": "no-referrer"},
                                     body='<script>' + MOCKS + '</script><button onclick="start()">Pick up</button><script src="/voice.js"></script>')
            if url.path == "/voice.js":
                return route.fulfill(path=ASSET)
            if url.path == "/api/realtime/available" and request.method == "GET":
                return route.fulfill(json=state)
            if url.path == "/api/realtime/session" and request.method == "POST":
                posts.append((request.headers.get("origin"), request.post_data_json))
                if state["fail"]:
                    return route.fulfill(status=502, body="private error")
                return route.fulfill(body="synthetic answer", content_type="application/sdp")
        unexpected.append(url.path)
        route.abort()

    page.route("**/*", route_request)
    page.goto("https://offline.invalid/")
    yield page, posts, state
    page.close()
    assert not unexpected


def play_question(page, script="finalQuestion()"):
    page.clock.install()
    page.click("button")
    page.wait_for_function("!!handle")
    page.evaluate("begin()")
    assert not page.evaluate("mic.enabled")
    page.clock.run_for(200)
    page.evaluate(script)
    page.clock.run_for(350)


def finish_turn(page):
    page.evaluate('emit("input_audio_buffer.cleared")')
    page.clock.run_for(5100)
    assert not page.evaluate("mic.enabled")


@pytest.mark.parametrize("text,choice", [("Yes.", "yes"), ("NO!", "no")])
def test_verified_transcript_precedes_one_choice(voice, text, choice):
    page, posts, _ = voice
    assert page.evaluate("OrkestraVoice.available()")
    assert page.evaluate("captures") == 0 and not posts
    play_question(page, """emit("response.output_audio_transcript.done",
                             {item_id:"assistant",response_id:"resp",transcript:"hold!"}); finalQuestion()""")
    assert posts == [("https://offline.invalid", {"run": 7, "consent": True, "sdp": "synthetic offer"})]
    assert page.evaluate("mic.enabled")
    finish_turn(page)
    assert page.evaluate("channel.sent") == [{"type": "response.create"}, {"type": "input_audio_buffer.clear"},
                                             {"type": "input_audio_buffer.commit"}]
    page.evaluate('text => {ack(); reply(text); reply("yes"); handle.stop()}', text)
    assert page.evaluate("transcripts") == [["Hold?", "assistant"], [text, "user"]]
    assert page.evaluate("order") == ["assistant", "user", "choice"]
    assert page.evaluate("choices") == [choice]
    assert page.evaluate("proofLog") == [dict(run=7, transcript=text, itemId="reply", responseId="resp", verified=True)]
    assert page.evaluate("mic.ended && speaker.ended && channel.closed && peer.closed")
    assert len(posts) == 1


@pytest.mark.parametrize("script", [
    'ack(); reply("Yes or no")', 'ack(); reply("No?")', 'ack(); reply("yes",{logprobs:null})',
    'ack(); reply("yes",{logprobs:[{token:"yes",logprob:-1}]})',
    'ack(); reply("yes",{logprobs:[{token:"no",logprob:-0.001}]})',
    'ack(); reply("yes",{item_id:"stale"})', 'ack("other"); reply("yes")', 'reply("yes")',
    'ack(); ack(); reply("yes")',
    'ack(); emit("conversation.item.input_audio_transcription.delta",{item_id:"reply",delta:"no"}); reply("yes")',
    'ack(); emit("conversation.item.input_audio_transcription.failed",{item_id:"reply"})',
])
def test_unverified_replies_fall_back(voice, script):
    page, _, _ = voice
    play_question(page)
    finish_turn(page)
    page.evaluate(script)
    page.evaluate('reply("Yes")')
    assert page.evaluate("errors.length === 1 && !choices.length && mic.ended && speaker.ended && peer.closed")


@pytest.mark.parametrize("script", [
    'finalQuestion("Do not hold?")', 'finalQuestion("Hold?", "other")',
    'emit("output_audio_buffer.stopped",{response_id:"other"})',
    'emit("response.output_audio_transcript.done",{response_id:"resp",item_id:"assistant",transcript:"Release?"})',
    'emit("response.output_audio_transcript.done",{response_id:"resp",item_id:"wrong",transcript:"Hold?"}); finalQuestion()',
    'emit("output_audio_buffer.cleared")', 'emit("response.created",{response:{id:"resp"}})',
])
def test_wrong_or_incomplete_prompt_never_unmutes(voice, script):
    page, _, _ = voice
    play_question(page, script)
    assert page.evaluate("errors.length === 1 && !mic.enabled && !choices.length && peer.closed")


@pytest.mark.parametrize("complete", [True, False])
def test_waits_for_delayed_prompt_confirmation_after_playback(voice, complete):
    page, posts, _ = voice
    play_question(page, 'emit("output_audio_buffer.stopped",{response_id:"resp"})')
    page.clock.run_for(800)
    assert page.evaluate("!mic.enabled && !errors.length && !peer.closed")
    if complete:
        page.evaluate("questionDone()")
        assert page.evaluate("mic.enabled")
        finish_turn(page)
        page.evaluate('ack(); reply("No.")')
        assert page.evaluate("choices") == ["no"]
    else:
        page.clock.fast_forward(2100)
        assert page.evaluate("errors.length === 1 && !mic.enabled && !choices.length")
    assert len(posts) == 1 and page.evaluate("mic.ended && speaker.ended && peer.closed")


def test_pickup_does_not_capture_twice_while_permission_pending(voice):
    page, posts, _ = voice
    page.evaluate("delay = true")
    page.click("button")
    page.wait_for_function("!!grant")
    page.click("button")
    page.wait_for_function("!!rejected")
    assert page.evaluate("captures") == 1 and not posts
    page.evaluate("grant()")
    page.wait_for_function("!!handle")
    assert len(posts) == 1 and page.evaluate("captures === 1 && !mic.enabled")
    page.evaluate("handle.stop()")
    assert page.evaluate("mic.ended && speaker.ended && peer.closed")


def test_slow_permission_does_not_cut_short_the_answer_window(voice):
    page, posts, _ = voice
    page.clock.install()
    page.evaluate("delay = true")
    page.click("button")
    page.wait_for_function("!!grant")
    page.clock.fast_forward(21000)
    assert not posts
    page.evaluate("grant()")
    page.wait_for_function("!!handle")
    page.evaluate("begin()")
    page.clock.run_for(11000)
    assert page.evaluate("!mic.enabled && !peer.closed")
    page.evaluate("finalQuestion()")
    page.clock.run_for(350)
    assert page.evaluate("mic.enabled")
    finish_turn(page)
    page.evaluate('ack(); reply("Yes.")')
    assert len(posts) == 1 and page.evaluate("choices") == ["yes"]
    assert page.evaluate("mic.ended && speaker.ended && peer.closed")


def test_permission_timeout_releases_late_grant_without_post(voice):
    page, posts, _ = voice
    page.clock.install()
    page.evaluate("delay = true")
    page.click("button")
    page.wait_for_function("!!grant")
    page.clock.fast_forward(31000)
    page.wait_for_function("!!rejected")
    page.evaluate("grant()")
    page.wait_for_function("mic.ended")
    assert not posts and page.evaluate("!choices.length")


def test_playback_denied_stops_session_without_listening(voice):
    page, posts, _ = voice
    page.evaluate('() => {window.Audio.prototype.play = async () => {throw Error("autoplay denied")}}')
    page.click("button")
    page.wait_for_function("!!rejected || errors.length")
    assert len(posts) == 1
    assert page.evaluate("mic.ended && !mic.enabled && speaker.ended && peer.closed && !choices.length")


@pytest.mark.parametrize("silence", ["speakerLoud=false", "micLoud=false"])
def test_silence_never_submits_a_turn(voice, silence):
    page, _, _ = voice
    page.evaluate(silence)
    play_question(page)
    finish_turn(page)
    page.evaluate('ack(); reply("Yes")')
    assert page.evaluate("errors.length === 1 && !choices.length && mic.ended && speaker.ended && peer.closed")
    assert page.evaluate("!channel.sent.some(e=>e.type==='input_audio_buffer.commit')")


@pytest.mark.parametrize("setting", ["optIn=false", "mismatch"])
def test_requires_explicit_consent_and_current_context(voice, setting):
    page, posts, state = voice
    if setting == "mismatch":
        state["voice_context"] = "Something else"
    else:
        page.evaluate(setting)
    page.click("button")
    page.wait_for_function("!!rejected")
    assert page.evaluate("captures") == 0 and not posts


def test_final_question_only_and_cancel_during_reply(voice):
    page, _, _ = voice
    play_question(page)
    assert page.evaluate("transcripts") == [["Hold?", "assistant"]]
    assert page.evaluate("mic.enabled")
    page.evaluate("aborter.abort()")
    page.clock.fast_forward(31000)
    assert page.evaluate("channel.sent") == [{"type": "response.create"}, {"type": "input_audio_buffer.clear"}]
    assert page.evaluate("mic.ended && speaker.ended && channel.closed && peer.closed")
    assert page.evaluate("choices") == []


def test_no_transcript_times_out_without_a_choice(voice):
    page, _, _ = voice
    play_question(page)
    finish_turn(page)
    page.clock.fast_forward(30000)
    assert page.evaluate("channel.sent.filter(e=>e.type==='input_audio_buffer.commit').length") == 1
    assert page.evaluate("errors.length === 1 && !mic.enabled && mic.ended && speaker.ended && peer.closed")
    assert page.evaluate("choices") == []


def test_availability_exposes_only_known_reasons_without_media(voice):
    page, posts, state = voice
    assert page.evaluate("OrkestraVoice.availability()") == {"available": True}
    for reason in ("preview", "unconfigured", "not_waiting", "session_used", "unavailable", None, "private error"):
        state.update(available=False, reason=reason)
        expected = reason if reason and reason != "private error" else "unavailable"
        assert page.evaluate("OrkestraVoice.availability()") == {"available": False, "reason": expected}
        assert not page.evaluate("OrkestraVoice.available()")
    state.update(available=True, voice_context=None)
    assert page.evaluate("OrkestraVoice.availability()") == {"available": False, "reason": "unavailable"}
    assert page.evaluate("captures") == 0 and not posts


def test_scoped_cooldown_recheck_never_starts_a_session(voice):
    page, posts, state = voice
    state.update(available=False, reason="cooldown", retry_after_ms=1500, run=None, voice_context=None)
    with page.expect_request("**/api/realtime/available?run=7") as request:
        ready = page.evaluate("OrkestraVoice.availability({run:7})")
    assert request.value.method == "GET"
    assert ready == dict(available=False, reason="cooldown", retry_after_ms=1500)
    assert page.evaluate("OrkestraVoice.availability()") == dict(available=False, reason="unavailable")
    for hint in (None, "1000", 0, -1, 1.5, 60001):
        state.update(retry_after_ms=hint)
        assert page.evaluate("OrkestraVoice.availability({run:7})") == dict(available=False, reason="unavailable")
    state.update(available=True, run=7, voice_context="Hold?")
    assert page.evaluate("OrkestraVoice.availability({run:7})") == {"available": True}
    state.update(run=8)
    assert page.evaluate("OrkestraVoice.availability({run:7})") == dict(available=False, reason="not_waiting")
    assert page.evaluate("captures") == 0 and not posts


def test_no_capture_in_preview_disabled_or_stale(voice):
    page, posts, state = voice
    for mode in ("staging", "preview"):
        page.evaluate('mode => document.documentElement.dataset[mode] = "1"', mode)
        assert page.evaluate("OrkestraVoice.availability()") == {"available": False, "reason": "preview"}
        assert not page.evaluate("OrkestraVoice.available()")
        page.evaluate('mode => document.documentElement.dataset[mode] = "0"', mode)
    state["available"] = False
    assert not page.evaluate("OrkestraVoice.available()")
    state.update(available=True, run=8)
    page.click("button")
    page.wait_for_function("!!rejected")
    assert page.evaluate("captures") == 0 and not posts


def test_cancel_pending_permission(voice):
    page, posts, _ = voice
    page.evaluate("delay = true")
    page.click("button")
    page.wait_for_function("!!grant")
    page.evaluate("aborter.abort()")
    page.wait_for_function("rejected?.startsWith('AbortError')")
    page.evaluate("grant()")
    page.wait_for_function("mic.ended")
    assert not posts and page.evaluate("errors") == []


def test_rejected_offer(voice):
    page, posts, state = voice
    state["fail"] = True
    page.click("button")
    page.wait_for_function("!!rejected")
    assert "private" not in page.evaluate("rejected")
    assert page.evaluate("mic.ended && channel.closed && peer.closed")
    assert len(posts) == 1


@pytest.mark.parametrize("end", ["handle.stop()", "aborter.abort()", 'emit("error")', "speaker.onended()",
                                 'window.dispatchEvent(new Event("pagehide"))'])
def test_stop_on_disconnect(voice, end):
    page, _, _ = voice
    page.click("button")
    page.wait_for_function("!!handle")
    page.evaluate(end)
    assert page.evaluate("mic.ended && speaker.ended && channel.closed && peer.closed")
    assert page.evaluate("choices") == []
