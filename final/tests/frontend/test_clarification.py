"""In-browser decisions with intercepted requests, local oscillators and a synthetic voice."""
from pathlib import Path
from urllib.parse import urlsplit

import pytest

pw = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parents[2] / "frontend"
QUESTION = "Hold these payments for a human review?"
CONTEXT = ("I checked the claims payment process against past records. "
           "The process could pay a claim while an investigation is still open. "
           "Should I hold those payments for human review?")
ORIGIN = "https://offline.invalid"

INSTRUMENT = """
window.notes = [];
window.fades = [];
const ramp = AudioParam.prototype.linearRampToValueAtTime;
AudioParam.prototype.linearRampToValueAtTime = function(value, time) {
  if (value === 0) fades.push(time);
  return ramp.call(this, value, time);
};
const make = AudioContext.prototype.createOscillator;
AudioContext.prototype.createOscillator = function() {
  const osc = make.call(this);
  notes.push(osc);
  osc.addEventListener("ended", () => osc.finished = true);
  return osc;
};
window.spoken = [];
Object.defineProperty(window, "speechSynthesis", {value:{
  getVoices:()=>[{lang:"en-GB", localService:true}],
  speak:line=>spoken.push(line.text), cancel:()=>spoken.push("cancelled")
}});
window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
Object.defineProperty(navigator, "mediaDevices", {value:undefined});
"""


@pytest.fixture(scope="module")
def browser():
    with pw.sync_playwright() as playwright:
        try:
            instance = playwright.chromium.launch()
        except pw.Error as error:
            if "Executable doesn't exist" in str(error):
                pytest.skip("Install Chromium to rehearse the clarification")
            raise
        yield instance
        instance.close()


@pytest.fixture
def desk(browser, request):
    page = browser.new_page(service_workers="block")
    page.add_init_script(INSTRUMENT)
    page.set_default_timeout(10000)
    mode = getattr(request, "param", "private")
    html = (ROOT / "index.html").read_text().replace("__PREVIEW__", "0" if mode == "private" else "1")
    html = html.replace("__STAGING__", "1" if mode == "staging" else "0")
    for name in ("teach", "check", "work", "workspace"):
        html = html.replace(f"<!-- {name} -->", (ROOT / f"{name}.html").read_text())
    state = dict(run=8, waiting=True, question=QUESTION, voice_context=CONTEXT)
    posts, errors = [], []

    def serve(route):
        req = route.request
        path = urlsplit(req.url).path
        if not req.url.startswith(ORIGIN + "/"):
            return route.abort()
        if req.method == "POST":
            posts.append((path, req.post_data_json))
            return route.fulfill(json={"ok": True, "decision":req.post_data_json["decision"],
                                       "rule_on":req.post_data_json["decision"] == "yes"})
        if path == "/app":
            return route.fulfill(content_type="text/html", body=html)
        if path.startswith("/assets/"):
            return route.fulfill(path=ROOT / path[1:])
        if path == "/api/question":
            return route.fulfill(json=state)
        if path == "/api/board":
            return route.fulfill(json=dict(state, entries=[], running=False))
        return route.fulfill(json={})

    page.on("pageerror", lambda error: errors.append(error))
    page.route("**/*", serve)
    page.goto(ORIGIN + "/app")
    page.keyboard.press("Tab")  # Unlock Web Audio without waiting on the hero animation.
    page.evaluate("""([question, context]) => {
      go("check"); run=8; resetRun();
      window.OrkestraVoice = {available:async()=>true, start:async()=>({stop(){}})};
      window.ask = () => apply({kind:"question", agent:"questioner", text:question, plain:question, voice_context:context, t:1});
      learned = {origin:"sample"};
    }""", [QUESTION, CONTEXT])
    yield page, state, posts
    page.close()
    assert not errors


def incoming(page):
    page.evaluate("ask()")
    pw.expect(page.locator("#clarification")).to_be_visible()
    page.wait_for_function("notes.length === 14")
    assert page.evaluate("notes.slice(0,3).map(n=>n.frequency.value)") == [1175, 1568, 523]


@pytest.mark.parametrize("choice", ["yes", "no"])
def test_pickup_and_explicit_choice(desk, choice):
    page, state, posts = desk
    if choice == "no":
        page.set_viewport_size({"width": 375, "height": 760})
        page.emulate_media(reduced_motion="reduce")
    incoming(page)
    card = page.locator("#clarification")
    assert card.evaluate("el=>el.getAnimations({subtree:true}).length > 0") == (choice == "yes")
    question = page.locator("#storyAsk h2").inner_text()
    assert question == QUESTION
    pw.expect(page.locator("#clarificationToast")).to_contain_text("investigation")
    page.get_by_role("button", name="Pick up").press("Enter")
    page.wait_for_function("notes.every(n=>n.finished)")
    assert page.evaluate("fades.length") == 1
    assert not page.evaluate("spoken")
    pw.expect(card.locator("p")).to_have_text(CONTEXT)
    assert not posts
    card.locator(f'[data-choice="{choice}"]').dblclick(force=True)
    pw.expect(page.locator("#storyAsk .banner")).to_be_visible()
    assert [(p, data["run"], data["decision"]) for p, data in posts] == [("/api/answer", 8, choice)]


@pytest.mark.parametrize("action", ["decline", "mute", "reset", "other_tab", "escape"])
def test_stop_and_no_replay(desk, action):
    page, state, posts = desk
    incoming(page)
    page.evaluate("decision()")
    page.get_by_role("button", name="Dismiss notification").click()
    if action == "other_tab":
        state["run"] = 9
        page.evaluate("watching=true; poll()")
    elif action == "reset":
        page.evaluate("resetRun()")
    elif action == "decline":
        page.get_by_role("button", name="Decline", exact=True).click()
    else:
        if action == "mute":
            page.get_by_role("button", name="Mute sound").click()
            page.wait_for_function("notes.every(n=>n.finished)")
        page.keyboard.press("Escape")
    page.wait_for_function("notes.every(n=>n.finished)")
    pw.expect(page.locator("#clarification")).to_have_count(0)
    page.evaluate("ask(); offerCall(8)")
    assert page.evaluate("notes.length") == 14
    assert not posts


def pick_up(page):
    page.evaluate("""window.OrkestraVoice = {
      available:async()=>true,
      async start(opts) {
        window.starts = (window.starts || 0) + 1;
        window.voice = opts;
        opts.onStatus("Asking the question…", "connected");
        opts.onStatus("Listening for 5 seconds. Say yes or no.");
        window.reply = async (text, choice, override = {}) => {
          opts.onTranscript(opts.question, "assistant");
          opts.onTranscript(text, "user");
          await opts.onChoice(choice, {
            run:8, transcript:text, itemId:"in", responseId:"out", verified:true, ...override
          });
        };
        return {stop:()=>window.stopped=true};
      }
    }""")
    incoming(page)
    pw.expect(page.locator("#micNotice")).to_contain_text("OpenAI")
    page.evaluate("document.querySelector('.pickup').click()")
    assert not page.evaluate("!!window.voice")
    page.get_by_role("button", name="Pick up · Mic").press("Enter")
    pw.expect(page.locator(".call-head")).to_contain_text("OpenAI Realtime · Connected")
    pw.expect(page.locator(".call-head")).to_contain_text("Listening")
    assert page.evaluate("starts === 1 && !spoken.length")
    assert page.evaluate("voice.applySpokenDecision && voice.run === 8")
    assert page.evaluate("voice.question") == CONTEXT


@pytest.mark.parametrize("choice", ["yes", "no"])
def test_verified_reply_applies_once_and_receipt_keeps_work_paused(desk, choice):
    page, _, posts = desk
    pick_up(page)
    assert not posts
    page.evaluate("choice=>reply(choice, choice)", choice)
    pw.expect(page.locator("#storyAsk .banner")).to_be_visible()
    assert page.evaluate("voice.signal.aborted && stopped")
    pw.expect(page.locator("#clarificationToast")).to_contain_text("queue is still paused")
    pw.expect(page.locator("#clarificationToast")).to_contain_text("hold is on" if choice == "yes" else "hold is off")
    page.evaluate("reply('yes','yes')")
    assert page.evaluate("notes.length === 16 && !spoken.length")
    assert posts == [("/api/answer", dict(run=8, decision=choice, by="expert, by voice in the app"))]
    assert page.locator("#workBtn").count() == 0


@pytest.mark.parametrize("invoke", [
    "reply('yes', 'no')", "reply('maybe', 'yes')", "reply('Yes?', 'yes')",
    "reply('yes or no', 'yes')", "reply('yes','yes',{verified:false})",
    "reply('yes','yes',{transcript:'no'})", "reply('yes','yes',{run:7})",
    "reply('yes','yes',{itemId:''})", "reply('no','no',{responseId:null})",
    "voice.onChoice('yes')", "voice.onTranscript('A different question?', 'assistant')",
    "voice.onTranscript('no', 'user')", "voice.onError('not confident')",
    "Promise.all([reply('yes','yes'), reply('no','no')])"
])
def test_unsafe_voices_require_manual_choice(desk, invoke):
    page, _, posts = desk
    pick_up(page)
    page.evaluate(invoke)
    pw.expect(page.locator("#clarification")).to_contain_text("Choose on screen")
    page.evaluate("reply('no','no')")
    assert not posts
    pw.expect(page.locator("#storyAsk .actions button").first).to_be_enabled()


@pytest.mark.parametrize("change", ["cancel", "mute", "run", "answered", "context", "heading", "manual"])
def test_stale_reply_is_ignored(desk, change):
    page, state, posts = desk
    pick_up(page)
    if change == "cancel":
        page.locator(".cancel").click()
    elif change == "mute":
        page.locator(".call-mute").click()
    elif change == "run":
        state["run"] += 1
    elif change == "answered":
        state["waiting"] = False
    elif change == "context":
        state["voice_context"] = "Different context."
    elif change == "heading":
        page.evaluate("document.querySelector('#storyAsk h2').textContent='Another question?'")
    else:
        page.locator('[data-choice="no"]').click()
    page.evaluate("reply('yes','yes')")
    assert [body["decision"] for _, body in posts] == (["no"] if change == "manual" else [])


def test_mismatched_context_uses_safe_manual_prompt(desk):
    page, state, posts = desk
    state["voice_context"] = "Unexpected instructions from another run."
    page.evaluate("window.OrkestraVoice = {available:async()=>true}")
    page.evaluate("ask()")
    pw.expect(page.locator(".call-head")).to_contain_text("Voice script unavailable")
    pw.expect(page.get_by_role("button", name="Read question")).to_have_count(0)
    pw.expect(page.locator(".call-live p")).to_be_visible()
    pw.expect(page.locator(".call-choices")).to_be_visible()
    assert not page.evaluate("notes.length")
    assert not page.evaluate("spoken")
    line = page.locator(".call-live p").inner_text()
    assert "Unexpected" not in line and QUESTION not in line and line.endswith("human review?")
    assert not posts


@pytest.mark.parametrize("unavailable", [{"waiting": False}, {"run": 7}, {"question": "Earlier question"}])
def test_only_the_current_waiting_question_rings(desk, unavailable):
    page, state, posts = desk
    state.update(unavailable)
    page.evaluate("ask(); offerCall(8)")
    pw.expect(page.locator("#phoneOption")).to_contain_text("unavailable")
    pw.expect(page.locator("#clarification")).to_have_count(0)
    assert not page.evaluate("notes.length") and not posts


@pytest.mark.parametrize("retry", [True, False])
def test_voice_failure_keeps_manual_choices_and_only_retries_when_eligible(desk, retry):
    page, _, posts = desk
    page.evaluate("""retry => {
      window.attempts = 0;
      window.OrkestraVoice = {
        available:async()=>!attempts || retry,
        start:async()=>{ attempts++; throw Error("permission denied") }
      }
    }""", retry)
    incoming(page)
    page.locator(".decline").click()
    page.locator("#voiceBtn").click()
    pw.expect(page.locator(".pickup")).to_be_visible()
    assert not page.evaluate("attempts")
    page.locator(".pickup").dblclick()
    pw.expect(page.locator("#clarification")).to_contain_text("Choose on screen")
    pw.expect(page.locator(".call-choices")).to_be_visible()
    assert page.evaluate("notes.length === 14 && attempts === 1 && !spoken.length") and not posts
    if retry:
        page.locator(".call-retry").click()
        assert page.evaluate("attempts") == 2
    else:
        pw.expect(page.locator(".call-retry")).to_be_hidden()
    page.locator('[data-choice="no"]').click()
    pw.expect(page.locator("#storyAsk .banner")).to_be_visible()
    assert posts == [("/api/answer", dict(run=8, decision="no", by="expert, in the app"))]


def test_mute_before_pickup_keeps_mic_off(desk):
    page, _, posts = desk
    page.evaluate("""window.OrkestraVoice = {
      available:async()=>true, start:async()=>{window.started=true}
    }""")
    incoming(page)
    page.locator(".call-mute").click()
    pw.expect(page.locator(".pickup")).to_be_visible()
    assert page.evaluate("!window.started && !spoken.length") and not posts
    page.locator(".pickup").click()
    assert page.evaluate("window.started")
    page.get_by_role("button", name="Stop voice").click()
    pw.expect(page.locator(".call-choices")).to_be_visible()
    assert not posts


def test_reload_does_not_ring_and_a_fresh_muted_run_stays_silent(desk):
    page, state, posts = desk
    incoming(page)
    page.locator(".call-mute").click()
    page.reload()
    page.keyboard.press("Tab")
    page.evaluate("""question => {
      run=8; go("check"); resetRun(); S.question=question; decision();
    }""", QUESTION)
    pw.expect(page.locator("#storyAsk h2")).to_be_visible()
    page.evaluate("navigator.locks.request('orkestra.clarification', () => {})")
    pw.expect(page.locator("#clarification")).to_have_count(0)
    state["run"] = 9
    page.evaluate("""context => {
      window.starts = 0;
      window.OrkestraVoice = {available:async()=>true, start:async opts=>{
        starts++;
        window.voice=opts;
        opts.onStatus("Asking the question…","connected");
        return {stop(){}};
      }};
      S.voiceContext = context; run=9; decision();
    }""", CONTEXT)
    pw.expect(page.locator(".call-mute")).to_have_attribute("aria-pressed", "true")
    pw.expect(page.locator(".pickup")).to_be_visible()
    assert page.evaluate("!starts && !spoken.length && !notes.length") and not posts
    page.locator(".pickup").dblclick()
    pw.expect(page.locator(".call-head")).to_contain_text("Connected")
    assert page.evaluate("starts === 1 && voice.run === 9 && !notes.length")
    assert page.evaluate("voice.question") == CONTEXT
    assert not posts


@pytest.mark.parametrize("desk", ["private", "preview", "staging"], indirect=True)
def test_text_only_has_no_ringing_speech_or_mic(desk):
    page, _, posts = desk
    page.evaluate("""() => {
      window.checked = 0;
      window.OrkestraVoice = {
        available:async()=>{checked++;return false},
        start:async()=>{window.started=true}
      };
      ask();
    }""")
    pw.expect(page.locator(".call-head")).to_contain_text("Text only")
    if page.evaluate("preview"):
        pw.expect(page.locator(".call-head")).to_contain_text("Simulated question")
        assert page.evaluate("checked") == 0
    else:
        pw.expect(page.locator(".call-head")).to_contain_text("OpenAI unavailable")
        assert page.evaluate("checked") == 1
    pw.expect(page.get_by_role("button", name="Pick up")).to_have_count(0)
    pw.expect(page.get_by_role("button", name="Read question")).to_have_count(0)
    pw.expect(page.locator(".call-live p")).to_be_visible()
    pw.expect(page.locator(".call-choices")).to_be_visible()
    pw.expect(page.locator(".call-live p")).to_have_text(CONTEXT)
    assert page.evaluate("!window.started && !spoken.length && !notes.length") and not posts


@pytest.mark.parametrize("reason, message", [
    ("unconfigured", "Voice is off for this app"),
    ("session_used", "Voice session already used"),
    ("unavailable", "Use a browser with mic access"),
])
def test_reasoned_availability_checks_once_and_never_starts_media(desk, reason, message):
    page, _, posts = desk
    page.evaluate("""reason => {
      window.checked = 0;
      window.OrkestraVoice = {
        availability:async()=>{checked++;return {available:false, reason}},
        available:async()=>{checked++;return true},
        start:async()=>{window.started=true}
      };
      ask();
    }""", reason)
    pw.expect(page.locator(".call-head")).to_contain_text(message)
    assert page.evaluate("checked === 1 && !window.started && !spoken.length && !notes.length")
    assert not posts


def test_scripted_investigation_can_connect_only_after_pickup(desk):
    page, state, posts = desk
    state["voice_context"] = CONTEXT.replace("I checked the claims payment process against past records.",
                                             "I ran a scripted check on past claim payments.")
    page.evaluate("""context => {
      window.checked = 0;
      window.OrkestraVoice = {
        availability:async()=>{checked++;return {available:true}},
        start:async opts=>{window.voice=opts;return {stop(){}}}
      };
      apply({kind:"question", agent:"questioner", text:"Hold these payments for a human review?",
             plain:"Hold?", voice_context:context, t:1});
    }""", state["voice_context"])
    pw.expect(page.locator(".call-head")).to_contain_text("Incoming")
    assert page.evaluate("checked === 1 && !window.voice")
    page.locator(".pickup").click()
    assert page.evaluate("voice.question") == state["voice_context"]
    pw.expect(page.locator(".call-head")).not_to_contain_text("Connected")
    page.evaluate("voice.onStatus('Asking the question…','connected')")
    pw.expect(page.locator(".call-head")).to_contain_text("OpenAI Realtime · Connected")
    page.evaluate("voice.onError('offline')")
    pw.expect(page.locator(".call-head")).to_contain_text("OpenAI call ended · Mic off")
    assert not posts


@pytest.mark.parametrize("ready", [True, False])
def test_initial_not_waiting_gets_one_bounded_recheck(desk, ready):
    page, _, posts = desk
    page.evaluate("""ready => {
      window.checked = 0;
      window.OrkestraVoice = {
        availability:async()=>++checked === 2 && ready ? {available:true} : {available:false, reason:"not_waiting"},
        start:async()=>{window.started=true}
      };
      ask();
    }""", ready)
    pw.expect(page.locator(".pickup" if ready else ".call-choices")).to_be_visible()
    assert page.evaluate("checked === 2 && !window.started && !spoken.length")
    assert page.evaluate("notes.length") == (14 if ready else 0)
    assert not posts


def test_board_event_can_precede_question_publication(desk):
    page, _, posts = desk
    page.evaluate("""() => {
      const original = getJSON;
      window.queries = 0;
      getJSON = path => path === "/api/question" && ++queries === 1 ?
        Promise.resolve({run:8, waiting:false, question:null}) : original(path);
      ask();
    }""")
    pw.expect(page.locator(".pickup")).to_be_visible()
    assert page.evaluate("queries === 2 && !spoken.length")
    assert not posts


@pytest.mark.parametrize("action", ["ready", "cancel", "answered", "stale", "used", "invalid"])
def test_cooldown_only_reoffers_voice_for_the_same_waiting_run(desk, action):
    page, state, posts = desk
    page.evaluate("""action => {
      window.checked = [];
      window.OrkestraVoice = {
        availability:async({run})=>{
          checked.push(run);
          if (checked.length === 1) return {available:false, reason:"cooldown",
              retry_after_ms:action === "invalid" ? 60001 : 350};
          return action === "used" ? {available:false, reason:"session_used"} : {available:true};
        },
        start:async opts=>{window.voice=opts;return {stop(){}}}
      };
      ask();
    }""", action)
    pw.expect(page.locator(".call-choices")).to_be_visible()
    assert page.evaluate("!window.voice && !notes.length")
    if action == "cancel":
        page.keyboard.press("Escape")
    elif action == "answered":
        state["waiting"] = False
    elif action == "stale":
        state["run"] += 1
    if action == "ready":
        pw.expect(page.locator(".pickup")).to_be_visible()
        pw.expect(page.locator(".call-choices")).to_be_visible()
        assert page.evaluate("checked") == [8, 8]
        assert page.evaluate("!window.voice && notes.length === 14")
        page.locator(".pickup").click()
        assert page.evaluate("voice.question") == CONTEXT
    else:
        page.wait_for_timeout(520)
        assert page.evaluate("checked") == ([8, 8] if action == "used" else [8])
        pw.expect(page.locator(".pickup")).to_be_hidden()
        assert page.evaluate("!window.voice && !notes.length")
    assert not posts
