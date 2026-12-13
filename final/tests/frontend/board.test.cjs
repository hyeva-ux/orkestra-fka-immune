// Exercise the real board handler with a small DOM substitute, using Node alone.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function page(preview = false, learned = null) {
  const log=[];
  const nodes = {logRows:{appendChild(row){log.push(row.innerHTML)}}};
  const story = [];
  const context = vm.createContext({
    $: id => nodes[id] ??= {appendChild() {}, children: [], querySelector: () => ({})},
    document: {createElement: () => ({})},
    setInterval() {}, addEventListener() {}, cap: String, esc: s => String(s).replaceAll("<","&lt;"),
    preview, run: 1, learned, answerState: null, deskURL:"https://desk.invalid", go() {}
  });
  const source = ["check", "work"].map(name =>
    fs.readFileSync(path.join(__dirname, "../../frontend/assets/" + name + ".js"), "utf8")
  ).join("\n");
  vm.runInContext(source, context);
  for (const fn of ["lit", "wire", "appear", "build", "offerCall"]) context[fn] = () => {};
  context.tell = (...args) => {
    story.push(...args);
    return {querySelector: () => ({})};
  };
  context.resetRun();
  function emit(agent, kind, text, data) {context.apply({agent, kind, text, t:0.1, ...data})}
  function ask(evidence = {}) {
    emit("questioner","question","Approve?",{plain:"Approve?",...evidence});
    return nodes.storyAsk.innerHTML;
  }
  function desk(choice){
    context.answerState=choice;
    context.$=id=>id==="workBtn"?null:nodes[id];
    context.toWork();
    return nodes.workBody.innerHTML;
  }
  return {emit, ask, story, nodes, desk, log, summary:context.eventSummary};
}

function board() {
  const {emit, ask} = page();
  return data => {
    emit("code","backtest",data.text,data);
    return ask();
  };
}

test("approval uses numeric fields even if the wording changes", () => {
  const html = board()({text:"New wording", stopped:3, flagged:4, wrongly_blocked:1, normal:1620});
  assert.match(html, /3 of 4/);
  assert.match(html, /of 1,620 normal/);
  assert.match(html, /class="bad">1</);
});
test("older backtest events still render", () => {
  const html = board()({text:"Hold: stopped 4 of 4 (900), missed 0, wrongly blocked 0 of 96 normal"});
  assert.match(html, /4 of 4/);
  assert.match(html, /class="good">0</);
});

test("partial coverage and a skipped duel do not imply every payment matched or false holds", () => {
  const {emit, ask, story} = page();
  emit("explorer","history","History",{flagged:4,total:100,amount:1200});
  emit("fixer","rule","Hold the payment when an investigation is open.",{code:"hold"});
  emit("conductor","decision","No duel: the rule is not clean, so it goes to a person.");
  emit("code","backtest","New wording",{stopped:3,flagged:4,wrongly_blocked:0,normal:96});
  const html = ask();
  assert.match(html,/caught 3 of 4 flagged payments and missed 1/);
  assert.match(html,/No stress test completed/);
  assert.doesNotMatch(html + story.join(" "),/every one|also holds normal records|would repeat them/i);
  assert.match(board()({text:"No totals"}),/Backtest totals unavailable/);
});

test("the decision distinguishes unresolved attacks, a repair and a new test", () => {
  const {emit, ask} = page();
  emit("conductor","decision","Duel round 1: 5 attackers design cases to beat the rule.");
  emit("attacker 1","attack","Failure",{won:true,cases:3,story:"Missing <end> date"});
  emit("attacker 2","attack","Failure",{won:true,cases:2});
  emit("conductor","decision","Duel round 1: 2 of 5 attackers beat the rule.");
  emit("code","backtest","Perfect history",{stopped:4,flagged:4,wrongly_blocked:0,normal:96});
  assert.match(ask(),/Unresolved failures.*2 attackers.*Missing &lt;end> date/);
  emit("fixer","rule","Repaired the rule: handle blank dates.",{repaired:true,code:"updated"});
  assert.doesNotMatch(ask(),/Unresolved failures|Missing/);
  assert.match(ask(),/repair remains unverified/);
  emit("conductor","decision","Duel round 2: 5 attackers design cases to beat the rule.");
  emit("attacker 1","attack","Passed",{won:false,cases:3});
  assert.match(ask(),/repair remains unverified/);
  assert.match(ask({duel_verified:false,attacker_wins:1}),/Unresolved failures.*1 attacker found errors/);
  assert.match(ask({duel_verified:true,attacker_wins:0}),/Stress test verified. No unresolved failures/);
});

test("a partial round or incomplete question cannot certify the final rule", () => {
  const {emit, ask} = page();
  emit("conductor","decision","Duel round 1: 5 attackers design cases to beat the rule.");
  emit("attacker 1","attack","Passed",{won:false,cases:2});
  emit("conductor","decision","Duel round 1: 0 of 5 attackers beat the rule.");
  for(const fields of [{},{duel_verified:true},{attacker_wins:0},
    {duel_verified:false,attacker_wins:0},{duel_verified:"true",attacker_wins:0}]){
    assert.match(ask(fields),/tested 2 cases. Full stress test unverified/);
  }
});

function rankedPage() {
  const {nodes, emit} = page();
  emit("explorer","history","History",{flagged:4,total:100});
  function score(id, stopped, wrongly_blocked) {
    const by = "detective " + id;
    emit(by,"guess","A guess");
    emit("code","score","Scored",{by,stopped,missed:4-stopped,wrongly_blocked});
  }
  function chosen() {
    emit("fixer","rule","Hold the payment when an investigation is open.",{code:"hold"});
    return nodes.guessRows.innerHTML.split("</tr>").filter(row => row.includes("Chosen"));
  }
  return {score, chosen, emit, nodes};
}

test("the table and the map agree when fewer false holds outweigh a missed payment", () => {
  const {score, chosen, nodes} = rankedPage();
  score(1,4,10);
  score(2,3,0);
  assert.match(nodes["st-detectives"].textContent,/Detective 2/);
  assert.doesNotMatch(nodes.guessRows.innerHTML,/Chosen/);
  const rows = chosen();
  assert.equal(rows.length,1);
  assert.match(rows[0],/Detective 2/);
});

test("equal F1 scores prefer fewer false holds and then the first guess", () => {
  const {score, chosen, emit, nodes} = rankedPage();
  score(1,4,4);
  emit("conductor","decision","Round 2: 5 detectives, what do the flagged records have in common?");
  score(2,2,0);
  score(3,2,0);
  assert.match(nodes["st-detectives"].textContent,/Detective 2/);
  assert.match(chosen()[0],/Detective 2 \(round 2\)/);
});

test("a winning combination supersedes single guesses and zero catches never lead", () => {
  const {score, chosen, emit, nodes} = rankedPage();
  score(1,0,0);
  assert.doesNotMatch(nodes.guessRows.innerHTML,/Leading|Chosen/);
  score(2,3,0);
  emit("code","combine","A better pair",{tested:12,stopped:4,missed:0,wrongly_blocked:0});
  assert.match(nodes["st-detectives"].textContent,/Combined guess/);
  const rows = chosen();
  assert.equal(rows.length,1);
  assert.match(rows[0],/Combined guess/);
});

test("attack examples distinguish false holds from missed holds", () => {
  for (const [should_hold, label] of [
    [false,"False hold"], [true,"Missed hold"], [undefined,"Rule failed"]
  ]) {
    const {emit, ask} = page();
    emit("attacker 1","attack","New wording",{won:true,cases:2,story:"Dates overlap",should_hold});
    assert.ok(ask({duel_verified:false,attacker_wins:1}).includes(label + " — Dates overlap"));
  }
});

test("no verified match leaves policy open and retains any verified limits", () => {
  const {emit, story, ask} = page();
  emit("reader","written","The written rules say nothing about this.",{
    via:"a direct read",same:[],limits:[{quote:"Escalate within one day.",heading:"Review deadlines"}]
  });
  const html = ask();
  assert.match(story.join(" "),/No matching passage was verified/);
  assert.doesNotMatch(story.join(" ") + html,/nothing in writing|say nothing/i);
  assert.match(html,/No matching passage was verified/);
  assert.match(html,/Escalate within one day.*Review deadlines/);
});

test("a verified quote preserves exceptions without claiming the whole proposed rule matches", () => {
  const {emit, story, ask} = page();
  const quote="Indemnity is not released while an SIU referral is open unless the SIU lead approves.";
  emit("reader","written","The written rules already say this: "+quote,{
    via:"the bundled private handbook",same:[{quote,heading:"Claims standard"}],limits:[]
  });
  const html=ask();
  assert.ok(story.join(" ").includes(quote));
  assert.ok(html.includes(quote));
  assert.match(html,/Claims standard/);
  assert.doesNotMatch(story.join(" ")+html,/already say this|past payments broke it/i);
});

test("an unavailable handbook is distinct from a check without a handbook", () => {
  const {emit, ask} = page();
  assert.doesNotMatch(ask(),/Handbook unavailable/);
  emit("reader","written","Could not read the written rules.",{via:"",same:[],limits:[]});
  assert.match(ask(),/Handbook unavailable/);
});

test("preview identifies the sample, one simulated proposal and simulated payments", () => {
  const {emit, story, ask, nodes} = page(true,{origin:"sample"});
  emit("watcher","steps","Loaded the sample job.",{steps:["Check", "Pay"]});
  emit("conductor","decision","Before doing the job, check historical cases.");
  emit("explorer","history","Simulated history of 100 payments.",{total:100,flagged:4,amount:1200});
  emit("conductor","decision","Round 1: look for a common cause.");
  emit("detective 1","guess","An investigation was open.");
  emit("code","score","Four flagged records caught.",{by:"detective 1",stopped:4,missed:0,wrongly_blocked:0});
  emit("fixer","rule","Hold the payment when an investigation is open.",{code:"preview"});
  emit("code","backtest","Preview only.",{stopped:4,flagged:4,wrongly_blocked:0,normal:96});
  const html = ask();
  assert.match(story.join(" "),/sample walkthrough.*100 simulated records.*one simulated detective/);
  assert.match(html,/Simulated payment history/);
  assert.match(nodes.guessRows.innerHTML,/Detective 1.*Chosen/);
  assert.doesNotMatch(story.join(" ") + html,/your recording|five detectives|company's systems|real records|you never opened/i);
});

test("an inventory recording cannot make the demo look like an inventory worker", () => {
  for(const [origin,label] of [["recording","Your recording"],["upload","Your uploaded video"],["unknown","Confirmed walkthrough"]]){
    const {emit,story,ask,desk}=page(false,{origin,job:"Restock inventory",rules_said:["Order more stock."]});
    emit("watcher","steps","Loaded",{steps:["Count stock"]});
    emit("code","selftest","The job as taught would repeat all 4 flagged records.");
    const html=ask({plain:"Should I order stock?",if_yes:"Order stock now."});
    assert.ok(story.join(" ").includes(label));
    assert.match(story.join(" "),/Demo baseline.*assumes/);
    assert.ok(html.includes(label));
    assert.match(html,/fictional Harbourline payments/);
    assert.match(html,/fixed investigation hold/);
    assert.match(html,/Leave the hold off/);
    const work=desk("no");
    assert.match(work,/investigation hold is off/);
    assert.match(work,/confirmed steps as context/);
    assert.doesNotMatch(html+work+story.join(" "),/stock|as taught|sample walkthrough|would repeat all/i);
  }
});

test("saved walkthroughs stay distinct from recording and from preview execution",()=>{
  for(const preview of [false,true]){
    const {ask,desk}=page(preview,{origin:"sample",rules_said:["Pay approved claims."]});
    const html=ask();
    assert.match(html,/Saved sample walkthrough.*Pay approved claims/);
    assert.match(html,/Keep the job as taught/);
    assert.match(html,preview?/Simulated payment history/:/Harbourline claims dataset/);
    const work=desk("yes");
    assert.match(work,/Open investigations pause demo payments/);
    assert.match(work,preview?/fixed approval check/:/confirmed steps as context/);
  }
  const legacy={source:"a recording saved earlier"};
  assert.match(page(true,legacy).ask(),/Confirmed walkthrough/);
  assert.doesNotMatch(page(true,{...legacy,origin:"upload"}).ask(),/Saved sample/);
});

test("the onboarding example separates the illustrative workflow from the claims demo",()=>{
  const shell=fs.readFileSync(path.join(__dirname,"../../frontend/index.html"),"utf8");
  const welcome=shell.split('<div class="app"')[0];
  assert.match(welcome,/Show it once\.<br>Put it to work\.<br>And it always works\.[\s\S]*Employee onboarding example/);
  assert.match(welcome,/Your people do less grind and take no blame; your company spends less, loses less and can prove every decision/);
  assert.match(welcome,/Microphone narration[\s\S]*Spoken rule[\s\S]*Ask the manager/);
  assert.doesNotMatch(welcome,/Toggle approval to try|Review the steps, then decide|Try now opens|Illustrative estimate|Tasks per week|pauseMotion/);
  assert.match(welcome,/Fictional claims demo[\s\S]*Illustrative scores[\s\S]*Example backtest[\s\S]*Simulated call/);
  const captions = [...welcome.matchAll(/class="txt"><i>\d{2}<\/i><h3>[^<]+<\/h3><p>([^<]+)<\/p>/g)];
  assert.equal(captions.length, 7);
  assert.ok(captions.every(([, caption]) => caption.length <= 65));
  assert.doesNotMatch(welcome,/data-open="(agents|claims)"|heroTry|heroStage|Sample workflow|replayStory|story-intro|story-title/);
  assert.match(shell,/data-page="agents"[\s\S]*data-page="claims"/);
  for(const name of ["turingdb","gemini","firecrawl","polyai","modal","fal","pano"])
    assert.ok(welcome.includes("/assets/logos/"+name+".svg"));
});

test("the technical log explains the fixed comparison before showing agent messages",()=>{
  const view=fs.readFileSync(path.join(__dirname,"../../frontend/check.html"),"utf8");
  assert.match(view,/fictional Harbourline.*assumes every flagged payment.*never replays your steps[\s\S]*id="logRows"/);
});

test("technical summaries keep a recording separate from the fixed baseline",()=>{
  const {emit,log}=page(false,{origin:"recording"});
  emit("watcher","steps","Learned inventory.",{steps:["Count stock"]});
  emit("conductor","decision","Before doing this job, test it on the company's history.");
  emit("code","selftest","The job as taught would repeat all 4 flagged records.");
  emit("questioner","question","Your company would have repeated the inventory mistakes.");
  const text=log.join(" ");
  assert.match(text,/Your recording.*Harbourline.*Baseline assumption.*investigation hold/);
  assert.doesNotMatch(text,/inventory|as taught|company/i);
});

test("demo navigation and tracker identify fictional records and separate operations from board messages",()=>{
  const read=name=>fs.readFileSync(path.join(__dirname,"../../frontend",name),"utf8");
  const bar=read("assets/next.js"), shell=read("index.html"), tracker=read("assets/workspace.js");
  assert.match(bar,/Harbourline’s fixed set of fictional claims/);
  assert.match(shell,/data-page="claims".*Fictional Harbourline claims/);
  assert.match(read("workspace.html"),/Board messages are counted separately/);
  assert.match(tracker,/\/api\/activity/);
  assert.doesNotMatch(bar+shell+tracker,/company[’']s (own records|history)|on real records|Hosted on|Does the job once approved/i);
});

test("event summaries only report verified handbook matches and respect neutral source labels",()=>{
  const {summary}=page(false,{origin:"sample"});
  const event={kind:"written",via:"direct read",text:"The written rules say nothing about this."};
  assert.equal(summary({...event,same:[]}),"No matching passage was verified.");
  assert.match(summary({...event,same:[{quote:"Refer open cases."}]}),/Verified passage.*Refer open cases/);
  assert.equal(summary({kind:"steps",steps:["Count stock"]},"Confirmed walkthrough"),"Confirmed walkthrough · 1 confirmed step.");
});
