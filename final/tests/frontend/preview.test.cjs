const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../../frontend/assets/preview.js"),"utf8");

async function visit(start, preview=true, staging=false) {
  const log = [];
  const context = vm.createContext({
    preview, document:{documentElement:{dataset:{staging: staging ? "1" : "0"}}}, location:{search:"?start=" + start}, URLSearchParams,
    go: page => log.push(page), window: {sample: async () => log.push("sample")},
    $: id => ({onclick:async () => log.push(id)}),
    watching:true, seen:0, run:7,
    startRun: async () => log.push("run"),
    getJSON:async () => ({run:7, running:false,entries:[{kind:"question"}]}),
    apply:event => log.push(event.kind), status:() => {}
  });
  vm.runInContext(source, context);
  await new Promise(resolve => setImmediate(resolve));
  return log;
}
test("live page ignores preview shortcuts", async () => {
  assert.deepEqual(await visit("work", false), []);
});
test("preview shortcuts never answer the question", async () => {
  assert.deepEqual(await visit("teach"), ["teach"]);
  assert.deepEqual(await visit("check"), ["teach","sample","okBtn","run"]);
  assert.deepEqual(await visit("work"), ["teach","sample","okBtn","run","question"]);
});
test("staging links cannot reset the shared queue", async () => {
  assert.deepEqual(await visit("work", true, true), []);
});

test("home has Try now without a separate sample action",()=>{
  const shell=fs.readFileSync(path.join(__dirname,"../../frontend/index.html"),"utf8");
  const home=shell.split('id="welcome"')[1].split('id="app"')[0];
  assert.match(home,/id="tryBtn"[^>]*>Try now/);
  assert.doesNotMatch(home,/heroTry|<(?:a|button)\b[^>]*>[^<]*\bsample\b/i);
});
