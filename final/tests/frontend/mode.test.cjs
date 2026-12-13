const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = ["mode", "check"].map(name =>
  fs.readFileSync(path.join(__dirname, "../../frontend/assets/" + name + ".js"), "utf8")
).join("\n");

function page(preview = false) {
  const nodes = {}, timers = {};
  const status = {};
  status.promise = new Promise((resolve, reject) => Object.assign(status, {resolve, reject}));
  const context = vm.createContext({
    preview, run: null, seen: 0, S: {}, learned: null, esc: String, cap: String,
    document: {createElement: () => ({}), querySelectorAll: () => []}, ResizeObserver: class { observe() {} },
    $: id => nodes[id] ??= {dataset: {}, appendChild() {}},
    getJSON: () => status.promise,
    setInterval(fn, ms) { timers[ms] = fn; }, addEventListener() {}, go() {}, status() {}
  });
  vm.runInContext(source, context);
  for (const fn of ["resetRun", "appear", "lit", "tell"]) context[fn] = () => {};
  return {
    nodes, status, context, tick: timers[900],
    async feed(entries, running = true, run = context.run) {
      context.getJSON = async () => ({entries, running, run});
      await context.poll();
    },
    async start(model) {
      context.post = async () => ({ok: true, run: context.run + 1, model});
      await context.startRun();
    }
  };
}

test("server defaults give way to the actual mode of each run", async () => {
  const {nodes, status, start} = page();
  status.resolve({model: "scripted"});
  await status.promise;
  assert.equal(nodes.modeTitle.textContent, "Scripted mode");
  await start("live");
  assert.equal(nodes.modeBar.dataset.mode, "waiting");
  await start("scripted");
  assert.equal(nodes.modeBar.dataset.mode, "scripted");
});

test("late status cannot hide a scripted run", async () => {
  const {nodes, status, start} = page();
  await start("scripted");
  status.resolve({model: "live"});
  await status.promise;
  assert.equal(nodes.modeBar.dataset.mode, "scripted");
});

test("a missing status is distinct from scripted and live", async () => {
  const {nodes, status, start} = page();
  status.reject(new Error("offline"));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(nodes.modeBar.dataset.mode, "unknown");
  await start("scripted");
  assert.equal(nodes.modeBar.dataset.mode, "scripted");
});

test("the local preview keeps its simulation label", async () => {
  const {nodes, start} = page(true);
  await start("scripted");
  assert.equal(nodes.modeBar.dataset.mode, "preview");
  assert.equal(nodes.modeTitle.textContent, "Local preview");
});

const liveGuess = {kind: "guess", live_reply: true};

test("green requires a scored live proposal from this run", async () => {
  const {nodes, status, start, feed} = page();
  status.resolve({model: "live"});
  await status.promise;
  assert.equal(nodes.modeBar.dataset.mode, "configured");
  await start("live");
  await feed([{kind: "seats"}, {kind: "rejected"}, {kind: "guess"}]);
  assert.equal(nodes.modeBar.dataset.mode, "waiting");
  await feed([liveGuess]);
  assert.equal(nodes.modeTitle.textContent, "Live AI confirmed");
  await feed([], false);
  assert.equal(nodes.modeBar.dataset.mode, "live");
  await start("live");
  await feed([liveGuess], true, 1);
  assert.equal(nodes.modeBar.dataset.mode, "waiting");
  await feed([], false);
  assert.equal(nodes.modeBar.dataset.mode, "unconfirmed");
});

test("errors and scripted proposals remove live confirmation", async () => {
  const {nodes, start, feed} = page();
  await start("live");
  await feed([liveGuess]);
  await feed([{kind: "error"}], false);
  assert.equal(nodes.modeBar.dataset.mode, "stopped");
  await start("live");
  await feed([liveGuess, {kind: "guess", live_reply: false}]);
  assert.equal(nodes.modeBar.dataset.mode, "scripted");
});

test("a scripted or preview run cannot turn green", async () => {
  for (const preview of [true, false]) {
    const {nodes, start, feed} = page(preview);
    await start("scripted");
    await feed([liveGuess]);
    assert.equal(nodes.modeBar.dataset.mode, preview ? "preview" : "scripted");
  }
});

test("a check without a decision can retry explicitly with scripted replies", async () => {
  const {nodes, start, feed, tick, context} = page();
  await start("live");
  await feed([], true);
  tick();
  assert.equal(nodes.runBtn.disabled, true);
  await feed([{agent:"conductor", kind:"decision", text:"No usable guess.", t:1}], false);
  tick();
  tick();
  assert.equal(nodes.runBtn.disabled, false);
  assert.match(nodes.storyAsk.innerHTML, /No usable guess/);
  assert.equal(nodes.modeBar.dataset.mode, "unconfirmed");
  let request;
  context.post = async (_, body) => {
    request = body;
    return {ok:true, run:2, model:"scripted"};
  };
  await nodes.scriptedCheck.onclick();
  assert.equal(request.scripted, true);
  assert.equal(nodes.modeBar.dataset.mode, "scripted");
  assert.equal(nodes.runBtn.disabled, true);
  await feed([{agent:"conductor", kind:"error", text:"Graph unavailable.", t:1}], false);
  tick();
  tick();
  assert.match(nodes.storyAsk.innerHTML, /Graph unavailable/);
  request = null;
  await nodes.retryCheck.onclick();
  assert.equal(request.scripted, true);
});

test("a failed start or an empty final feed leaves a retry available", async () => {
  const {nodes, start, feed, tick, context} = page();
  context.post = async () => { throw Error("offline"); };
  await context.startRun();
  assert.equal(nodes.runBtn.disabled, false);
  assert.match(nodes.runNote.innerHTML, /connection/);
  await start("scripted");
  await feed([], false);
  tick();
  assert.match(nodes.storyAsk.innerHTML, /Retry check/);
  assert.doesNotMatch(nodes.storyAsk.innerHTML, /scriptedCheck/);
});

test("a recording starts only with its own approved sequence, and retries reuse its approval",async()=>{
  const {context,nodes}=page(),requests=[];
  const steps=["Open queue","Check decision"];
  const approval={walkthrough_id:"desk",adapter:"harbourline_claims",approved_steps:steps,approval_id:"approval"};
  context.teachAgain=()=>{};
  context.learned={walkthrough_id:"desk",origin:"upload",steps,target:"harbourline_claims"};
  context.post=async(path,body)=>{
    requests.push(JSON.parse(JSON.stringify(body)));
    if(requests.length===1)throw Error("connection lost");
    if(requests.length===2)return {ok:true,pending:true,run:7};
    return {ok:true,run:7,model:"live"};
  };
  await context.startRun();
  await context.startRun({type:"click",approval});
  await context.startRun({approval:{...approval,approved_steps:[...steps].reverse()}});
  await context.startRun({approval:{...approval,walkthrough_id:"wrong"}});
  await context.startRun({approval:{...approval,approval_id:""}});
  assert.equal(requests.length,0);
  await Promise.all([context.startRun({approval}),context.startRun({approval})]);
  assert.equal(requests.length,1);
  assert.match(nodes.storyAsk.innerHTML,/Retry connection/);
  await nodes.retryCheck.onclick();
  assert.equal(context.run,null);
  assert.match(nodes.storyAsk.innerHTML,/Refresh status/);
  await nodes.retryCheck.onclick();
  assert.equal(context.run,7);
  assert.deepEqual(requests,Array(3).fill({...approval,rules_url:"",scripted:false}));
  context.learned={walkthrough_id:"different",origin:"recording"};
  await nodes.retryCheck.onclick();
  assert.equal(requests.length,3);
  context.learned={walkthrough_id:"sample",origin:"sample"};
  await context.startRun({type:"click",approval,scripted:true});
  assert.deepEqual(requests[3],{walkthrough_id:"sample",rules_url:"",scripted:false});
});
