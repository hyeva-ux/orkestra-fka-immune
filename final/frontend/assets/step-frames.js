// Local thumbnails only. The editor owns any URL it makes from a returned Blob.
window.OrkestraStepFrames = (() => {
  const batches = new WeakMap();

  // Install listeners before starting a load or seek. An encoder callback can
  // arrive after cancellation, so it must use the same completion guard.
  function wait(video, signal, event, start) {
    return new Promise((resolve, reject) => {
      let settled = false;
      const timer = setTimeout(fail, 10000);
      function finish(value) {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (event) video.removeEventListener(event, finish);
        video.removeEventListener("error", fail);
        signal?.removeEventListener("abort", fail);
        if (value) resolve(value);
        else reject(new Error("Frame unavailable"));
      }
      function fail() { finish(null); }
      if (signal?.aborted) return fail();
      if (event) video.addEventListener(event, finish);
      video.addEventListener("error", fail);
      signal?.addEventListener("abort", fail);
      try { start(finish); } catch { fail(); }
    });
  }

  function close(batch) {
    if (!batch.video) return;
    batch.video.removeAttribute("src");
    batch.video.load();
    URL.revokeObjectURL(batch.url);
    batch.video = null;
  }

  async function frame(batch, clip, ms, signal) {
    if (!batch.video) {
      const video = document.createElement("video");
      video.muted = true;
      video.playsInline = true;
      video.preload = "auto";
      batch.url = URL.createObjectURL(clip);
      batch.video = video;
      await wait(video, signal, "loadeddata", () => { video.src = batch.url; });
      // MediaRecorder WebM often lacks a duration. Discover the actual end
      // before validating the requested offset. Never use this probe as a frame.
      if (!Number.isFinite(video.duration)) {
        await wait(video, signal, "seeked", () => { video.currentTime = 1e7; });
      }
    }
    const video = batch.video;
    const time = ms / 1000;
    if (!Number.isFinite(video.duration) || time >= video.duration) return null;
    if (video.currentTime !== time || video.seeking || video.readyState < 2) {
      await wait(video, signal, "seeked", () => { video.currentTime = time; });
    }
    if (signal?.aborted || video.readyState < 2 || Math.abs(video.currentTime - time) > 0.001) return null;
    const {videoWidth: w, videoHeight: h} = video;
    if (!w || !h) return null;
    const scale = Math.min(1, 480 / Math.max(w, h));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(w * scale));
    canvas.height = Math.max(1, Math.round(h * scale));
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    return wait(video, signal, null, done => canvas.toBlob(done, "image/jpeg", 0.78));
  }

  // A single detached decoder serialises seeks for this Blob. A different
  // recording can start immediately, even while an earlier one is decoding.
  async function drain(clip, batch) {
    batch.busy = true;
    while (batch.queue.length) {
      const job = batch.queue.shift();
      job.signal?.removeEventListener("abort", job.cancel);
      let image = null;
      try {
        image = await frame(batch, clip, job.ms, job.signal);
      } catch {
        // Discard a partially loaded or interrupted decoder before another seek.
        close(batch);
      }
      job.resolve(job.signal?.aborted ? null : image);
    }
    batch.busy = false;
    // Allow a caller awaiting consecutive captures to reuse the same decoder.
    batch.release = setTimeout(() => {
      batches.delete(clip);
      close(batch);
    }, 0);
  }

  function capture(clip, timestamp_ms, options) {
    const signal = options?.signal;
    if (!(clip instanceof Blob) || !clip.size || !Number.isFinite(timestamp_ms) ||
        timestamp_ms < 0 || signal?.aborted) return Promise.resolve(null);
    let batch = batches.get(clip);
    if (!batch) {
      batch = {queue: []};
      batches.set(clip, batch);
    }
    clearTimeout(batch.release);
    return new Promise(resolve => {
      const job = {ms: timestamp_ms, signal, resolve};
      job.cancel = () => {
        batch.queue.splice(batch.queue.indexOf(job), 1);
        resolve(null);
      };
      signal?.addEventListener("abort", job.cancel, {once: true});
      batch.queue.push(job);
      if (!batch.busy) drain(clip, batch);
    });
  }

  return {capture};
})();
