// The server default can differ from the model selected for a particular run.
const modeBar = $("modeBar");
const modeMessages = {
  configured: ["AI configured", "Waiting for the first live reply."],
  waiting: ["Checking AI", "Waiting for a live proposal for this check."],
  live: ["Live AI confirmed", "Orkestra scored a model’s proposal for this check."],
  recording: ["Live AI confirmed", "A vision model read your recording."],
  unconfirmed: ["AI unconfirmed", "This check ended without a usable live proposal."],
  stopped: ["Check stopped", "See the activity feed for details."],
  scripted: ["Scripted mode", "Agents use prewritten replies. Code still checks the records."],
  preview: [document.documentElement?.dataset?.staging === "1" ? "Staging preview" : "Local preview", "Agent activity and results are simulated."],
  unknown: ["Mode unknown", "Couldn’t verify the agent mode."]
};

function renderMode(mode) {
  if (preview) mode = "preview";
  if (modeBar.dataset.mode === mode) return;
  modeBar.dataset.mode = mode;
  [$("modeTitle").textContent, $("modeDetail").textContent] = modeMessages[mode];
}

let configuredMode = "unknown";
function showAgentMode(model) {
  if (model === "live") renderMode("waiting");
  else renderMode(model === "scripted" ? "scripted" : "unknown");
}

function updateRunMode(feed) {
  if (preview || feed.run !== run || !["waiting", "live"].includes(modeBar.dataset.mode)) return;
  if (feed.entries.some(event => event.kind === "error")) {
    renderMode("stopped");
    return;
  }
  for (const event of feed.entries) {
    if (event.kind !== "guess") continue;
    if (event.live_reply === false) return renderMode("scripted");
    if (event.live_reply === true) renderMode("live");
  }
  if (!feed.running && modeBar.dataset.mode === "waiting") renderMode("unconfirmed");
}

new ResizeObserver(() => {
  document.documentElement.style.setProperty("--mode-height", modeBar.offsetHeight + "px");
}).observe(modeBar);

if (preview) {
  renderMode("preview");
} else {
  getJSON("/api/status").then(status => {
    if (status.model === "live") configuredMode = "configured";
    if (status.model === "scripted") configuredMode = "scripted";
    if (run === null && modeBar.dataset.mode !== "recording") renderMode(configuredMode);
  }).catch(() => {
    if (run === null && !modeBar.dataset.mode) renderMode("unknown");
  });
}
