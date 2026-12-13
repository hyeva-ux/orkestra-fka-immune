const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../../frontend/assets/work.js"), "utf8");

test("a phone token never adds an alternate voice provider to the clarification", async () => {
  const requests = [];
  let offered;
  const box = {isConnected:true, querySelector:()=>({textContent:"Hold?"}), classList:{contains:()=>true}};
  const ctx = vm.createContext({
    setInterval() {}, $: () => box, run: 1, answerState: null, status(){}, S:{question:"Hold?"},
    getJSON: async () => ({run: 1, waiting: true, question:"Hold?", call_token: "current"}),
    post: async (path, body) => requests.push([path, body]),
    OrkestraClarification:{show:options=>offered=options}
  });
  vm.runInContext(source, ctx);
  await ctx.offerCall(1);
  assert.ok(offered.isCurrent());
  assert.equal(offered.verifyWaiting, null);
  assert.equal(box.textContent, "");
  assert.deepEqual(requests, []);
  assert.equal(ctx.answerState, null);
});
