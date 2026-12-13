// Local cues only. This surface never requests a phone call or starts work.
window.OrkestraClarification = (() => {
  const muteKey = "orkestra.muted";
  const seenKey = "orkestra.lastClarification";
  let audio, output, active, seen, alertsMuted = false;
  const tones = new Set();
  try { alertsMuted = localStorage.getItem(muteKey) === "true"; } catch {}

  let reloading = performance.getEntriesByType("navigation")[0]?.type === "reload";
  function unlock(event) {
    if (event.isTrusted) reloading = false;
    if (alertsMuted || audio?.state === "running") return;
    try {
      audio ??= new (window.AudioContext || window.webkitAudioContext)();
      audio.resume().catch(() => {});
    } catch {} // The visual prompt works without audio.
  }
  for (const event of ["pointerdown", "keydown", "click"]) {
    addEventListener(event, unlock, {capture:true});
  }

  function quiet() {
    if (output) {
      // Fade the whole cue before stopping its oscillators to avoid a mid-wave click.
      const now = audio.currentTime, end = now + .010;
      output.gain.setValueAtTime(1, now);
      output.gain.linearRampToValueAtTime(0, end);
      for (const tone of tones) tone.stop(end);
      tones.clear();
      output = null;
    }
  }
  function cue(notes) {
    if (alertsMuted || audio?.state !== "running") return;
    const start = audio.currentTime;
    output = audio.createGain();
    output.connect(audio.destination);
    function note(offset, hz, duration, volume) {
      const tone = audio.createOscillator(), gain = audio.createGain();
      const t = start + offset;
      tone.frequency.value = hz;
      gain.gain.setValueAtTime(0, t);
      gain.gain.linearRampToValueAtTime(volume, t + .018);
      gain.gain.exponentialRampToValueAtTime(.0001, t + duration);
      tone.connect(gain).connect(output);
      tones.add(tone);
      tone.onended = () => tones.delete(tone);
      tone.start(t);
      tone.stop(t + duration);
    }
    notes(note);
  }
  function ring() {
    cue(note => {
      // A high double tap, then three soft, separated arpeggios.
      note(0, 1175, .22, .046);
      note(.105, 1568, .36, .038);
      for (const beat of [.72, 3.32, 5.92]) {
        [523, 659, 784, 659].forEach((hz, i) => note(beat + i * .155, hz, .62, .07));
      }
    });
  }
  // Only a confirmed voice answer gets an affirmative acknowledgement.
  let dismissReceipt;
  function receipt(choice) {
    const page = document.querySelector("#p-check.on");
    if (!page || document.hidden || active) return;
    dismissReceipt?.();
    const text = choice === "yes"
      ? "The investigation hold is on. The queue is still paused."
      : choice === "no" ? "The investigation hold is off. The queue is still paused."
      : "I couldn't confirm your decision. Please check the screen.";
    const notice = document.createElement("aside");
    notice.id = "clarificationToast";
    notice.innerHTML = '<div role="status"></div><button aria-label="Dismiss voice update">×</button>';
    document.body.append(notice);
    notice.firstChild.textContent = text;
    const observer = new MutationObserver(() => {
      if (!page.classList.contains("on") || !document.querySelector("#storyAsk h2")) dismiss();
    });
    function dismiss() {
      clearTimeout(timer);
      observer.disconnect();
      notice.remove();
      quiet();
      dismissReceipt = null;
    }
    const timer = setTimeout(dismiss, 7500);
    observer.observe(page, {attributes:true, attributeFilter:["class"]});
    observer.observe(document.getElementById("storyAsk"), {childList:true});
    dismissReceipt = notice.lastChild.onclick = dismiss;
    cue(note => {
      const pitches = choice === "yes" ? [523,784] : choice === "no" ? [784,523] : [392,392];
      pitches.forEach((hz,i) => note(i * .2, hz, .4, .06));
    });
  }

  const usedReplies = new Set();
  const words = text => text.toLowerCase().replace(/[.,?!]/g, "").replace(/\s+/g, " ").trim();

  async function availability(run) {
    const voice = window.OrkestraVoice;
    try {
      if (voice?.availability) return await voice.availability({run});
      if (voice?.available) return {available:await voice.available()};
    } catch {}
    return {available:false};
  }

  function textOnlyReason(reason) {
    switch (reason) {
      case "preview": return "Simulated question";
      case "unconfigured": return "Voice is off for this app";
      case "not_waiting": return "Check the current question";
      case "session_used": return "Voice session already used";
      case "script": return "Voice script unavailable";
    }
    if (!window.isSecureContext) return "Voice requires HTTPS";
    if (!window.OrkestraVoice) return "Reload to reconnect";
    if (!navigator.mediaDevices?.getUserMedia || !window.RTCPeerConnection) return "Use a browser with mic access";
    return "Choose on screen";
  }

  async function startVoice({run, question, isCurrent, verifyWaiting, answer}, card, signal) {
    const find = selector => card.querySelector(selector);
    const status = find(".call-head span"), label = find("small");
    const log = find(".call-transcript"), retry = find(".call-retry");
    retry.hidden = true;
    delete card.dataset.connected;
    log.textContent = "";
    const connection = new AbortController();
    const current = () => !connection.signal.aborted && currentCard();
    let session, heard, prompted = false, checking = false;
    function stop() {
      if (connection.signal.aborted) return;
      connection.abort();
      session?.stop();
    }
    function fallback(stoppedByUser = false) {
      if (connection.signal.aborted || signal.aborted) return;
      stop();
      const connected = card.dataset.connected === "true";
      delete card.dataset.connected;
      stopVoice.hidden = true;
      label.textContent = stoppedByUser || connected ? "OpenAI call ended · Mic off" : "OpenAI unavailable · Mic off";
      card.setAttribute("aria-label", "Questioner · Mic off");
      status.textContent = "Choose on screen";
      // Permission denial can be retried. A consumed session cannot.
      if (!stoppedByUser && currentCard()) {
        availability(run).then(result => {
          if (result?.available !== true || !currentCard()) return;
          status.textContent = "Choose on screen or check mic access";
          // A second tap on pickup must not hit the newly exposed retry.
          retry.disabled = true;
          retry.hidden = false;
          setTimeout(() => { if (currentCard()) retry.disabled = false; }, 450);
        }).catch(() => {});
      }
    }
    function currentCard() {
      return !signal.aborted && card.isConnected && !document.hidden && isCurrent();
    }
    signal.addEventListener("abort", stop, {once:true, signal:connection.signal});
    const stopVoice = find(".call-mute");
    stopVoice.hidden = false;
    stopVoice.setAttribute("aria-label", "Stop voice");
    stopVoice.removeAttribute("aria-pressed");
    stopVoice.addEventListener("click", () => fallback(true), {signal:connection.signal});
    const visibility = new IntersectionObserver(([entry]) => { if (!entry.isIntersecting) fallback(); });
    visibility.observe(card);
    connection.signal.addEventListener("abort", () => visibility.disconnect(), {once:true});
    label.textContent = "OpenAI Realtime";
    card.setAttribute("aria-label", "Questioner · Spoken decision");
    status.tabIndex = -1;
    status.focus({preventScroll:true});
    status.textContent = "Connecting microphone…";
    try {
      session = await window.OrkestraVoice.start({
        run, question, applySpokenDecision:true, signal:connection.signal,
        onStatus(text, phase) {
          if (!current()) return;
          // Only the transport's session.created event confirms the connection.
          if (phase === "connected") {
            label.textContent = "OpenAI Realtime · Connected";
            card.dataset.connected = "true";
          }
          status.textContent = text;
        },
        onError: () => fallback(),
        onTranscript(text, role) {
          if (!current()) return;
          if (typeof text !== "string" || !text.trim() || checking) return fallback();
          if (role === "assistant") {
            if (prompted || words(text) !== words(question)) return fallback();
            prompted = true;
            find("p").textContent = text;
            return;
          }
          if (role !== "user" || !prompted || heard) return fallback();
          heard = text.trim();
          log.textContent = "You · " + heard;
        },
        async onChoice(choice, proof) {
          if (!current()) return;
          // The transport verifies prompt playback, the committed audio turn and
          // confidence. Independently bind its proof to this card and transcript.
          if (checking || !prompted || !heard || !/^(yes|no)[.!]?$/i.test(heard) ||
              heard.toLowerCase().replace(/[.!]$/, "") !== choice ||
              proof?.verified !== true || proof.run !== run || proof.transcript !== heard ||
              ![proof.itemId, proof.responseId].every(id =>
                typeof id === "string" && id.trim() && !usedReplies.has(id))) return fallback();
          checking = true;
          usedReplies.add(proof.itemId);
          usedReplies.add(proof.responseId);
          status.textContent = "Checking the current decision…";
          try {
            const signal = AbortSignal.any([connection.signal, AbortSignal.timeout(4000)]);
            if (!await verifyWaiting(signal) || !current()) return fallback();
          } catch { return fallback(); }
          stop();
          await answer(choice, true);
        }
      });
      if (!current()) session?.stop();
    } catch { fallback(); }
  }

  const mic = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4"/></svg>';
  const phone = '<svg aria-hidden="true" viewBox="0 0 24 24"><path fill="currentColor" d="M6.3 2.3c.8-.2 1.5.2 1.8 1l1.5 4c.2.6.1 1.2-.4 1.7l-1.5 1.5a15 15 0 0 0 5.8 5.8l1.5-1.5c.5-.5 1.1-.6 1.7-.4l4 1.5c.8.3 1.2 1 1 1.8l-.6 2.7c-.2.9-1 1.6-2 1.5C10 21.3 2.7 14 2.1 4.9c-.1-1 .6-1.8 1.5-2z"/></svg>';
  const slack = `<svg viewBox="0 0 40 40" aria-hidden="true">${["#36C5F0","#2EB67D","#ECB22E","#E01E5A"].map((color,i) =>
    `<g fill="${color}" transform="rotate(${i*90} 20 20)"><rect x="1" y="11" width="18" height="8" rx="4"/><path d="M19 9h-4a4 4 0 1 1 4-4z"/></g>`).join("")}</svg>`;

  function close() {
    dismissReceipt?.();
    if (!active) return;
    const {card, toast, space, events, resize, observer, timer} = active;
    active = null;
    quiet();
    events.abort();
    clearTimeout(timer);
    resize.disconnect();
    observer.disconnect();
    const focused = card.contains(document.activeElement) || toast.contains(document.activeElement);
    card.remove();
    toast.remove();
    space.remove();
    document.getElementById("story").style.removeProperty("max-height");
    if (focused) document.querySelector("#storyAsk h2")?.focus({preventScroll:true});
  }

  function claimed(run) {
    if (reloading || seen === run) return true;
    try {
      const last = JSON.parse(localStorage.getItem(seenKey));
      if (last?.run === run && Date.now() - last.at < 4*3600000) return true;
      localStorage.setItem(seenKey, JSON.stringify({run, at:Date.now()}));
    } catch {}
    seen = run;
    return false;
  }

  function present(options, eligibility) {
    let available = eligibility?.available === true;
    const {run, question, isCurrent, answer, reopen} = options;
    if (document.hidden || !isCurrent() || (!reopen && claimed(run))) return;
    close();
    const card = document.createElement("section"), toast = document.createElement("aside");
    card.id = "clarification";
    card.innerHTML = `
      <div class="call-head">
        <div class="call-orb" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></div>
        <div><small></small><strong>Questioner</strong><span role="status">Needs clarification</span></div>
        <button class="call-mute" aria-label="Mute sound"><svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 9h4l5-4v14l-5-4H3z"/><path class="sound" d="M16 8q3 4 0 8m3-11q5 7 0 14"/><path class="silent" d="m16 10 5 5m0-5-5 5"/></svg></button>
      </div>
      <div id="micNotice" hidden>OpenAI uses your mic. Say yes to enable the hold or no to leave it off.</div>
      <div class="call-in" hidden><button class="decline">${phone}Decline</button><button class="pickup" aria-describedby="micNotice">${mic}Pick up · Mic</button></div>
      <div class="call-live" hidden>
        <p tabindex="-1"></p>
        <div class="call-transcript" role="log" aria-label="Voice transcript"></div>
        <button class="call-retry" hidden>${mic}Retry OpenAI mic</button>
        <div class="call-choices"><button data-choice="yes">Yes, approve</button><button data-choice="no">No, leave off</button></div>
        <button class="cancel">Cancel</button>
      </div>`;
    toast.id = "clarificationToast";
    toast.innerHTML = `<div class="slack-mark">${slack}</div><div role="status"><strong>Questioner</strong> <small>Slack preview · now</small><div></div></div><button aria-label="Dismiss notification">×</button>`;
    toast.querySelector('[role="status"] div').textContent = "Should I hold payments for review while an investigation is open?";
    const find = selector => card.querySelector(selector);
    const transcript = find("p");
    transcript.textContent = question;
    const ask = document.getElementById("storyAsk");
    ask.querySelector("h2").tabIndex = -1;
    const space = document.createElement("div");
    ask.before(space);
    if (!reopen) document.body.append(toast);
    document.body.append(card);

    // Leave a slot above the evidence. As it scrolls into view the card
    // travels with it, keeping both the next-step bar and answers reachable.
    const bar = document.getElementById("nextBar");
    const story = document.getElementById("story");
    function reserve() {
      const nearEnd = story.scrollHeight - story.scrollTop - story.clientHeight < 4;
      const room = innerHeight - bar.offsetHeight - 34 - card.offsetHeight - story.getBoundingClientRect().top;
      story.style.maxHeight = room > 0 ? Math.min(430, Math.max(120, room)) + "px" : "";
      if (nearEnd) story.scrollTop = story.scrollHeight;
      position();
    }
    function position() {
      const gap = bar.offsetHeight + 14;
      card.style.setProperty("--bar-gap", gap+"px");
      space.style.height = card.offsetHeight + 18 + "px";
      card.style.bottom = Math.max(gap, innerHeight - ask.getBoundingClientRect().top + 8) + "px";
      if (card.getBoundingClientRect().bottom <= 0) quiet();
    }
    const events = new AbortController(), {signal} = events;
    const resize = new ResizeObserver(reserve);
    resize.observe(bar);
    resize.observe(card);
    const observer = new MutationObserver(() => { if (!isCurrent()) close(); });
    observer.observe(ask, {childList:true});
    observer.observe(document.getElementById("p-check"), {attributes:true, attributeFilter:["class"]});
    const timer = setTimeout(() => { if (!toast.matches(":focus-within")) toast.remove(); }, 7500);
    active = {card, toast, space, events, resize, observer, timer};
    position();
    addEventListener("scroll", position, {signal, passive:true});
    addEventListener("resize", reserve, {signal});
    card.addEventListener("focusin", () => {
      if (card.getBoundingClientRect().top < 0) space.scrollIntoView({block:"center", behavior:"instant"});
    });
    addEventListener("keydown", e => { if (e.key === "Escape") close(); }, {signal});
    const incoming = find(".call-in"), panel = find(".call-live");
    const mute = find(".call-mute");
    const pickup = find(".pickup"), retry = find(".call-retry");
    const label = find("small"), status = find(".call-head span");
    const focusTarget = () => incoming.hidden ? transcript : pickup;
    toast.querySelector("button").onclick = () => { toast.remove(); focusTarget().focus(); };
    function offerPickup() {
      card.setAttribute("aria-label", "Questioner · OpenAI Realtime");
      label.textContent = "OpenAI Realtime · Incoming";
      status.textContent = "Needs clarification";
      incoming.hidden = mute.hidden = find("#micNotice").hidden = false;
      if (!reopen && card.getBoundingClientRect().bottom > 0) ring();
    }
    if (available) offerPickup();
    else {
      card.setAttribute("aria-label", "Questioner · Text only");
      label.textContent = preview ? "Preview · Text only" : "OpenAI unavailable · Text only";
      status.textContent = textOnlyReason(eligibility?.reason);
      mute.hidden = true;
      panel.hidden = false;
      const delay = eligibility?.retry_after_ms;
      if (eligibility?.reason === "cooldown" && Number.isInteger(delay) && delay > 0 && delay <= 60000) {
        status.textContent = "Voice paused · Choose on screen";
        const current = () => !signal.aborted && !document.hidden && isCurrent() && card.isConnected;
        const timer = setTimeout(async () => {
          if (!current()) return;
          try {
            if (!await options.verifyWaiting(AbortSignal.any([signal, AbortSignal.timeout(4000)])) || !current()) return;
            const fresh = await availability(run);
            if (!current()) return;
            if (fresh?.available !== true) {
              status.textContent = textOnlyReason(fresh?.reason);
              return;
            }
            // Leave both manual options in place. No media until trusted pickup.
            available = true;
            offerPickup();
          } catch { if (current()) status.textContent = "Choose on screen"; }
        }, delay);
        signal.addEventListener("abort", () => clearTimeout(timer), {once:true});
      }
    }

    // Muting cues persists across runs. Only a trusted pickup authorises voice.
    mute.setAttribute("aria-pressed", alertsMuted);
    mute.onclick = () => {
      alertsMuted = !alertsMuted;
      quiet();
      mute.setAttribute("aria-pressed", alertsMuted);
      try { localStorage.setItem(muteKey, alertsMuted); } catch {}
    };
    find(".decline").onclick = find(".cancel").onclick = close;
    pickup.onclick = event => {
      if (!event.isTrusted || !available || incoming.hidden ||
          signal.aborted || document.hidden || !isCurrent()) return;
      mute.onclick = null;
      quiet();
      toast.remove();
      incoming.hidden = find("#micNotice").hidden = true;
      panel.hidden = false;
      position();
      return startVoice(options, card, signal);
    };
    retry.onclick = event => {
      if (event.isTrusted && !retry.hidden && !retry.disabled && !signal.aborted && !document.hidden && isCurrent()) {
        startVoice(options, card, signal);
      }
    };
    for (const button of card.querySelectorAll("[data-choice]")) {
      button.onclick = event => {
        if (event.detail <= 1 && !signal.aborted && isCurrent() && !panel.hidden) answer(button.dataset.choice);
      };
    }
    if (reopen) {
      space.scrollIntoView({block:"center", behavior:"instant"});
      focusTarget().focus({preventScroll:true});
    }
  }

  addEventListener("pagehide", close);
  document.addEventListener("visibilitychange", () => { if (document.hidden) close(); });
  return {close, receipt, async show(options) {
    // Check eligibility without media access. Start synchronously from the labelled click.
    let eligibility = preview ? {reason:"preview"} :
      !options.verifyWaiting ? {reason:"script"} : await availability(options.run);
    // Only retry the initial readiness race. Never start or retry a session here.
    if (!options.reopen && eligibility?.reason === "not_waiting") {
      await new Promise(resolve => setTimeout(resolve, 300));
      if (document.hidden || !options.isCurrent()) return;
      try {
        if (!await options.verifyWaiting(AbortSignal.timeout(4000))) return;
      } catch { return; }
      if (document.hidden || !options.isCurrent()) return;
      eligibility = await availability(options.run);
    }
    // Serialise simultaneous tabs where available. Storage contains no transcript.
    const show = () => present(options, eligibility);
    if (navigator.locks) navigator.locks.request("orkestra.clarification", show).catch(() => {});
    else show();
  }};
})();
