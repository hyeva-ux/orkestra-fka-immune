const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function desk() {
  const nodes = {workBtn:{}, screenBtn:{}, workRows:{appendChild() {}}, workTotals:{},
                 workNote:{}, workResult:{}, heldBox:{}, auditBox:{}};
  const ctx = vm.createContext({
    $:id=>nodes[id], run:1, S:{}, esc:String, deskURL:"", answerState:null,
    setInterval(){}, appear(){}, lit(){}, status(){},
    document:{createElement:()=>({dataset:{},querySelector:()=>null})}
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../../frontend/assets/work.js"),"utf8"), ctx);
  ctx.copyAgent = async()=>{};
  return {ctx,nodes};
}

test("a failed batch waits for its in-flight requests and retries only unfinished claims", async () => {
  const {ctx,nodes} = desk();
  const claims = ["A","B","C","D","E"];
  const log = [], attempts = [];
  const requests = {};
  ctx.getJSON = async path => {
    if(path==="/api/work/log") return log.slice();
    assert.equal(path,"/api/work/queue");
    return claims.map(claim=>({claim, status:log.some(e=>e.claim===claim)?"paid":"in queue"}));
  };
  ctx.post = async (_, {claim}) => {
    attempts.push(claim);
    if(claim==="A") throw new Error("Response lost");
    if(claim==="B") await new Promise(resolve=>requests.finish=resolve);
    const entry={claim,result:"paid",amount:10};
    log.push(entry);
    return entry;
  };
  const first = ctx.work();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(nodes.workBtn.disabled,true);
  await ctx.work();
  assert.deepEqual(attempts,["A","B","C","D"]);
  requests.finish();
  await first;
  assert.match(nodes.workNote.textContent,/Worker stopped/);
  assert.equal(nodes.workBtn.disabled,false);
  // The desk committed A despite the lost response.
  log.push({claim:"A",result:"paid",amount:10});
  await ctx.work();
  assert.deepEqual(attempts,claims);
  assert.match(nodes.workTotals.innerHTML,/<strong>5<\/strong>/);
  assert.equal(nodes.workNote.textContent,"");
});

test("the log keeps both events but totals reflect only the final status", () => {
  const {ctx,nodes} = desk();
  const held = {claim:"A", amount:10, result:"held", under_investigation:true, reason:"SIU-1"};
  const keep = {...held, claim:"B"};
  const log = [held,keep,{...held,by_person:true,result:"paid"},{...keep,by_person:true}];
  const rows = [];
  nodes.workRows.appendChild = row=>rows.push(row);
  const summary = ctx.renderWork(log);
  assert.equal(summary.paid,1);
  assert.equal(summary.held,1);
  assert.equal(rows.length,2);
  assert.match(rows[0].innerHTML,/Kept on hold/);
  assert.match(rows[1].innerHTML,/Paid by a person/);
  assert.match(rows[1].innerHTML,/SIU-1/);
  assert.doesNotMatch(rows.map(row=>row.innerHTML).join(""),/Pay anyway/);
  assert.match(nodes.workTotals.innerHTML,/class="good">0<\/strong><span>paid that should/);
});

test("double clicks cannot submit competing decisions, and a dropped reply is checked", async()=>{
  const {ctx,nodes} = desk();
  nodes.storyAsk = {querySelectorAll:()=>[]};
  nodes["st-worker"] = {};
  ctx.tell=ctx.decision=ctx.wire=()=>{};
  const attempts=[];
  ctx.post=async (_,body)=>{attempts.push(body.decision);throw new Error("lost")};
  ctx.getJSON=async ()=>({run:1,answer:{decision:"yes"}});
  await Promise.all([ctx.answer("yes"),ctx.answer("no")]);
  assert.deepEqual(attempts,["yes"]);
  assert.equal(ctx.answerState,"yes");
});

function browserDesk(){
  const {ctx,nodes}=desk();
  Object.assign(nodes, {screenBtn:{isConnected:true},screenBox:{},scResult:{},scChip:{}});
  const starts=[], labels=[];
  ctx.post=async path=>{
    starts.push(path);
    return {ok:true,run:"job",claim:"A"};
  };
  ctx.lit=(_,label)=>labels.push(label);
  ctx.refreshWork=async()=>{};
  return {ctx,nodes,starts,labels};
}

test("reconnect resumes the same browser job and leaves a queued claim retryable",async()=>{
  const {ctx,nodes,starts,labels}=browserDesk();
  ctx.getJSON=async()=>{throw new Error("connection lost")};
  await ctx.watchScreen();
  assert.match(nodes.screenBtn.textContent,/Reconnect/);
  assert.equal(nodes.screenBtn.disabled,false);
  ctx.getJSON=async path=>{
    assert.equal(path,"/api/work/screen/job?since=0");
    return {ok:true,claim:"A",frames:[],done:true,result:{status:"in queue",actions:[],seconds:1}};
  };
  await ctx.watchScreen();
  assert.deepEqual(starts,["/api/work/screen"]);
  assert.equal(nodes.workBtn.disabled,false);
  assert.match(nodes.screenBtn.textContent,/Retry/);
  assert.equal(nodes.scChip.textContent,"Left in the queue");
  assert.ok(!labels.some(label=>label.startsWith("Handled")));
});

test("stale browser frames cannot paint a new run",async()=>{
  const {ctx,nodes}=browserDesk();
  ctx.getJSON=async()=>{
    ctx.run=2;
    nodes.screenBox.textContent="New run";
    return {ok:false};
  };
  await ctx.watchScreen();
  assert.equal(nodes.screenBox.textContent,"New run");
});

test("an unavailable totals refresh preserves a confirmed browser receipt",async()=>{
  const {ctx,nodes}=browserDesk();
  ctx.getJSON=async()=>({ok:true,claim:"A",frames:[],done:true,result:{status:"paid",actions:[{}],seconds:1}});
  ctx.refreshWork=async()=>{throw new Error("offline")};
  await ctx.watchScreen();
  assert.equal(nodes.scChip.textContent,"Paid");
  assert.match(nodes.workNote.textContent,/Totals unavailable/);
  assert.equal(nodes.screenBtn.disabled,false);
});

test("a repeated log keeps review controls and animates only newly handled claims", () => {
  const {ctx,nodes}=desk();
  const rows=[];
  const entered=[];
  ctx.deskMotion={enter:el=>entered.push(el)};
  nodes.workRows={children:rows, appendChild(tr){rows.push(tr)},
    insertBefore(tr,before){rows.splice(rows.indexOf(before),0,tr)}};
  const held={claim:"A", amount:10, result:"held", reason:"Review"};
  const paid={claim:"B", amount:20, result:"paid"};
  ctx.renderWork([held]);
  const first=rows[0];
  // A second innerHTML assignment would discard focus and the running animation.
  Object.defineProperty(first,"innerHTML",{set(){assert.fail("replaced existing controls")}});
  entered.length=0;
  ctx.renderWork([held,paid]);
  ctx.renderWork([held,paid]);
  assert.equal(rows.length,2);
  assert.equal(rows[1],first);
  assert.deepEqual(entered,[rows[0]]);
});

test("spoken decisions acknowledge only a matching desk response or recorded voice decision", async () => {
  for (const result of ["yes", "no", "lost", "rejected", "opposite", "other", "stale"]) {
    const {ctx, nodes} = desk();
    const receipts = [], posted = [];
    nodes.storyAsk = {querySelectorAll:()=>[]};
    nodes["st-worker"] = {};
    ctx.tell = ctx.decision = ctx.wire = () => {};
    ctx.OrkestraClarification = {close(){}, receipt:d=>receipts.push(d)};
    const choice = result === "no" ? "no" : "yes";
    ctx.post = async (path, body) => {
      assert.equal(path, "/api/answer");
      posted.push(body);
      if (result === "stale") ctx.run++;
      if (["lost", "other"].includes(result)) throw new Error("lost");
      return {ok:result !== "rejected", rule_on: choice === "yes", decision:result === "opposite" ? "no" : choice};
    };
    ctx.getJSON = async () => ({run:1,answer:["lost", "other"].includes(result)
      ? {decision:choice, by:result === "lost" ? posted[0].by : "another tab"} : null});
    const pending = ctx.answer(choice, true);
    assert.deepEqual(receipts, []);
    await pending;
    assert.equal(posted.length, 1);
    assert.match(posted[0].by, /voice/);
    const accepted = ["yes", "no", "lost"].includes(result);
    assert.deepEqual(receipts, result === "stale" ? [] : [accepted ? choice : null]);
    assert.equal(ctx.answerState, accepted ? choice : null);
  }
});

test("the final approved receipt ends recorded work without another claim or bulk action",async()=>{
  const {ctx,nodes,starts}=browserDesk();
  delete nodes.workBtn;
  ctx.S.approval={approved_steps:["Open claim A","Issue payment"]};
  ctx.getJSON=async()=>({ok:true,claim:"A",frames:[],done:true,result:{status:"paid",
    actions:[{index:0,did:"Open claim A"},{index:1,did:"Issue payment"}],seconds:1}});
  await ctx.watchScreen();
  assert.equal(nodes.screenBtn.disabled,true);
  assert.match(nodes.screenBtn.textContent,/complete/);
  await ctx.watchScreen();
  await ctx.work();
  assert.deepEqual(starts,["/api/work/screen"]);
});
