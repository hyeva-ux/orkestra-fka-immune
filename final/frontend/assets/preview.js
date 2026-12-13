// Local shortcuts only. Never trigger the live run or choose a human answer.
if (preview && globalThis.document?.documentElement?.dataset.staging !== "1") {
  const start = new URLSearchParams(location.search).get("start");
  if (["teach", "check", "work"].includes(start)) {
    openPreview(start).catch(error => {
      go("teach");
      $("teachNote").textContent = "Preview unavailable. " + error.message;
    });
  }
}

async function openPreview(start) {
  if (!preview) return;
  go("teach");
  if (start === "teach") return;
  await window.sample();
  if (!$("okBtn")) throw new Error("No saved steps.");
  await $("okBtn").onclick();
  if (!$("runBtn")) throw new Error("Steps could not be confirmed.");
  await startRun();
  if (!watching) throw new Error("Check could not start.");
  if (start === "check") return;
  // Show the simulated question immediately, leaving the decision to the person.
  const feed = await getJSON("/api/board?since=0");
  if (!feed.running && feed.run === run && seen === 0) {
    seen = feed.entries.length;
    feed.entries.forEach(apply);
    status(false, "Waiting for your answer");
  }
}
