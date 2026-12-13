// Single-turn clarification. Only the UI can apply an answer to the current run.
(() => {
  const fallback = "Voice is unavailable. Please choose on screen.";
  let busy = false;

  // Compare words in order. Punctuation, case and spacing can differ in speech.
  const words = text => typeof text === "string"
    ? text.toLowerCase().replace(/[.,!?;:“”"()–—-]/g, " ").trim().replace(/\s+/g, " ") : "";
  const validId = id => typeof id === "string" && id.trim().length > 0;

  function confidentChoice(text, tokens) {
    const match = /^(yes|no)[.!]?$/i.exec(text);
    if (!match || !Array.isArray(tokens) || !tokens.length) return null;
    // Require the transcriber's actual decision tokens, not just a plausible caption.
    if (tokens.some(t => typeof t.token !== "string" || !Number.isFinite(t.logprob) || t.logprob > 0 ||
        (/[a-z]/i.test(t.token) && t.logprob < Math.log(0.90)))) return null;
    return words(tokens.map(t => t.token).join("")) === match[1].toLowerCase() ? match[1].toLowerCase() : null;
  }

  const reasons = new Set(["preview", "unconfigured", "not_waiting", "session_used", "unavailable"]);
  const unavailable = reason => ({available:false, reason:reasons.has(reason) ? reason : "unavailable"});

  async function readyRun(signal, run) {
    const {preview, staging} = document.documentElement.dataset;
    if (preview === "1" || staging === "1") return unavailable("preview");
    if (!window.isSecureContext || !window.RTCPeerConnection || !navigator.mediaDevices?.getUserMedia) {
      return unavailable();
    }
    try {
      const scoped = Number.isSafeInteger(run);
      const response = await fetch("/api/realtime/available" + (scoped ? "?run=" + run : ""), {
        signal: AbortSignal.any([signal, AbortSignal.timeout(4000)]),
        cache: "no-store", redirect: "error"
      });
      if (!response.ok) return unavailable();
      const data = await response.json();
      if (scoped && data.available === false && data.reason === "cooldown" &&
          Number.isSafeInteger(data.retry_after_ms) && data.retry_after_ms > 0 && data.retry_after_ms <= 60000) {
        return {available:false, reason:"cooldown", retry_after_ms:data.retry_after_ms};
      }
      if (data.available === false) return unavailable(data.reason);
      if (scoped && data.run !== run) return unavailable("not_waiting");
      return data.available === true && Number.isSafeInteger(data.run) && words(data.voice_context)
        ? data : unavailable();
    } catch {
      return unavailable();
    }
  }

  async function availability({run} = {}) {
    if (busy) return unavailable();
    const ready = await readyRun(new AbortController().signal, run);
    return ready.available ? {available:true} : ready;
  }

  async function available() {
    return (await availability()).available;
  }

  // Call synchronously from Pick up, while the microphone action is user-activated.
  async function start({run, question, applySpokenDecision, signal, onStatus, onTranscript, onChoice, onError}) {
    if (signal?.aborted) throw new DOMException("Cancelled", "AbortError");
    if (busy || !Number.isSafeInteger(run) || !navigator.userActivation?.isActive ||
        applySpokenDecision !== true || !words(question)) {
      throw new Error(fallback);
    }
    busy = true;
    const controller = new AbortController();
    let peer, events, stream, player, remote, timer, replyTimer;
    let stopped = false, listening = false, asked = false, connected = false;
    let responseId, assistantId, expected, replyId, caption, inputDelta = "";
    let started = false, finished = false, drained = false, playing = false, cleared = false, commitSent = false;
    let audio, meter, samples = 0, playbackTimer, played = false;

    function stop() {
      if (stopped) return;
      stopped = true;
      busy = false;
      clearTimeout(timer);
      clearTimeout(replyTimer);
      clearTimeout(playbackTimer);
      clearInterval(meter);
      audio?.close().catch(() => {});
      signal?.removeEventListener("abort", stop);
      window.removeEventListener("pagehide", stop);
      controller.abort();
      stream?.getTracks().forEach(track => track.stop());
      remote?.stop();
      if (player) {
        player.pause();
        player.srcObject = null;
      }
      events?.close();
      peer?.close();
    }

    function fail() {
      if (stopped) return;
      stop();
      if (connected) onError?.(fallback);
    }

    // Observe non-silent frames locally. Never retain samples or send audio to the app.
    function monitor(track) {
      clearInterval(meter);
      samples = 0;
      const source = audio.createMediaStreamSource(new MediaStream([track]));
      const analyser = audio.createAnalyser();
      analyser.fftSize = 1024;
      source.connect(analyser);
      const frame = new Float32Array(analyser.fftSize);
      meter = setInterval(() => {
        analyser.getFloatTimeDomainData(frame);
        if (frame.some(value => Math.abs(value) > 0.01)) samples++;
      }, 25);
    }

    function finishReply() {
      if (stopped || commitSent) return;
      try {
        stream.getAudioTracks()[0].enabled = false;
        clearInterval(meter);
        if (!cleared || samples < 4) return fail();
        commitSent = true;
        events.send(JSON.stringify({type: "input_audio_buffer.commit"}));
        onStatus?.("Checking your reply…");
      } catch {
        fail();
      }
    }

    function listen() {
      if (stopped || listening || !played || !finished) return;
      try {
        clearTimeout(playbackTimer);
        listening = true;
        events.send(JSON.stringify({type: "input_audio_buffer.clear"}));
        const mic = stream.getAudioTracks()[0];
        monitor(mic);
        mic.enabled = true;
        replyTimer = setTimeout(finishReply, 5000);
        onStatus?.("Listening for 5 seconds. Say yes or no.");
      } catch {
        fail();
      }
    }

    function checkQuestion(event) {
      const response = event.response;
      if (!responseId || response.id !== responseId || response.status !== "completed" ||
          response.output?.length !== 1 || finished) return fail();
      const item = response.output[0];
      const part = item.content?.[0];
      if (item.type !== "message" || item.role !== "assistant" || !validId(item.id) ||
          (assistantId && item.id !== assistantId) || item.content?.length !== 1 ||
          part?.type !== "output_audio" || words(part.transcript ?? caption) !== expected) return fail();
      assistantId = item.id;
      finished = true;
      onTranscript?.((part.transcript ?? caption).trim(), "assistant");
      listen();
    }

    function message({data}) {
      if (stopped) return;
      try {
        const event = JSON.parse(data);
        switch (event.type) {
          case "session.created":
            if (asked) return;
            asked = true;
            events.send(JSON.stringify({type: "response.create"}));
            onStatus?.("Asking the question…", "connected");
            break;
          case "response.created":
            if (!asked || responseId || !validId(event.response.id)) return fail();
            responseId = event.response.id;
            break;
          case "output_audio_buffer.started":
            if (!responseId || event.response_id !== responseId || started || !remote) return fail();
            started = true;
            monitor(remote);
            break;
          case "response.output_audio_transcript.done":
            if (!responseId || event.response_id !== responseId || !validId(event.item_id) ||
                (assistantId && event.item_id !== assistantId) || words(event.transcript) !== expected) return fail();
            assistantId = event.item_id;
            caption = event.transcript;
            break;
          case "response.done":
            checkQuestion(event);
            break;
          case "output_audio_buffer.stopped":
            if (!started || event.response_id !== responseId || drained) return fail();
            drained = true;
            // Allow playout to drain. Final response metadata can arrive later.
            playbackTimer = setTimeout(() => {
              clearInterval(meter);
              if (!playing || samples < 4) return fail();
              played = true;
              if (finished) listen();
              else playbackTimer = setTimeout(fail, 2000);
            }, 300);
            break;
          case "input_audio_buffer.cleared":
            if (listening && !commitSent) cleared = true;
            break;
          case "input_audio_buffer.committed":
            if (!commitSent || replyId || !validId(event.item_id) || event.item_id === assistantId ||
                event.previous_item_id !== assistantId) return fail();
            replyId = event.item_id;
            break;
          case "conversation.item.input_audio_transcription.delta":
            if (!replyId || event.item_id !== replyId || typeof event.delta !== "string") return fail();
            inputDelta += event.delta;
            break;
          case "conversation.item.input_audio_transcription.completed": {
            if (!replyId || event.item_id !== replyId) return fail();
            const text = event.transcript.trim();
            if (inputDelta && words(inputDelta) !== words(text)) return fail();
            const choice = confidentChoice(text, event.logprobs);
            stop();
            onTranscript?.(text, "user");
            if (signal?.aborted) return;
            if (choice) onChoice?.(choice, {run, transcript: text, itemId: replyId, responseId, verified: true});
            else onError?.("I didn’t catch a clear yes or no. Please choose on screen.");
            break;
          }
          case "output_audio_buffer.cleared":
          case "conversation.item.input_audio_transcription.failed":
          case "error":
            fail();
        }
      } catch {
        fail();
      }
    }

    async function connect() {
      audio = new AudioContext();
      await audio.resume();
      const ready = await readyRun(controller.signal);
      if (stopped || ready?.run !== run || words(ready.voice_context) !== words(question)) throw new Error(fallback);
      expected = words(ready.voice_context);
      // Permission prompts can't be cancelled. Release a late grant even after abort.
      const media = await navigator.mediaDevices.getUserMedia({audio: true, video: false});
      if (stopped) {
        media.getTracks().forEach(track => track.stop());
        return;
      }
      stream = media;
      const [mic] = stream.getAudioTracks();
      mic.enabled = false;
      mic.onended = fail;
      peer = new RTCPeerConnection();
      player = new Audio();
      peer.ontrack = ({track, streams}) => {
        if (stopped || remote) return track.stop();
        remote = track;
        remote.onended = fail;
        try {
          player.srcObject = streams[0] || new MediaStream([track]);
          player.play().then(() => { playing = true; }).catch(fail);
        } catch {
          fail();
        }
      };
      peer.onconnectionstatechange = () => {
        if (["failed", "closed", "disconnected"].includes(peer.connectionState)) fail();
      };
      peer.addTrack(mic, stream);
      events = peer.createDataChannel("oai-events");
      events.onmessage = message;
      events.onclose = events.onerror = fail;
      const offer = await peer.createOffer();
      if (stopped) return;
      await peer.setLocalDescription(offer);
      if (stopped) return;
      const response = await fetch("/api/realtime/session", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({run, consent: true, sdp: offer.sdp}),
        signal: controller.signal, redirect: "error", referrerPolicy: "same-origin"
      });
      if (!response.ok) throw new Error(fallback);
      const sdp = await response.text();
      if (!stopped) await peer.setRemoteDescription({type: "answer", sdp});
    }

    try {
      const cancelled = new Promise((_, reject) => {
        controller.signal.addEventListener("abort", () => reject(new Error(fallback)), {once: true});
      });
      signal?.addEventListener("abort", stop, {once: true});
      window.addEventListener("pagehide", stop, {once: true});
      timer = setTimeout(fail, 30000);
      onStatus?.("Connecting to OpenAI…");
      await Promise.race([connect(), cancelled]);
      if (stopped) throw new Error(fallback);
      // Native permission and SDP setup must not consume the spoken turn's timeout.
      clearTimeout(timer);
      timer = setTimeout(fail, 30000);
      connected = true;
      return {stop};
    } catch {
      stop();
      if (signal?.aborted) throw new DOMException("Cancelled", "AbortError");
      throw new Error(fallback);
    }
  }

  window.OrkestraVoice = {availability, available, start};
})();
