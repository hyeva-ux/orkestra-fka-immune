const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

function model(){
  const src=fs.readFileSync(path.join(__dirname,"../../frontend/assets/activity.js"),"utf8");
  return vm.runInNewContext(src+"\nactivityView");
}

test("stable IDs update in place, retries and fallback attempts stay distinct",()=>{
  const {project}=model();
  const op={id:1,agent:"reader",action:"handbook",provider:"Firecrawl",status:"running",attempt:1};
  const entries=[op,{...op,status:"failed",duration_ms:0},
    {...op,id:2,attempt:2,status:"fallback"},
    {...op,id:3,provider:"Direct",fallback:true,status:"succeeded",duration_ms:13}];
  const result=project({entries});
  assert.deepEqual(Array.from(result,row=>row.state),["failed","fallback","succeeded"]);
  assert.match(result[0].details,/0 ms/);
  assert.match(result[1].details,/Attempt 2/);
  assert.match(result[2].details,/Fallback · 13 ms/);
  assert.match(result[2].context,/Direct/);
  assert.equal(project({entries:[]}).length,0);
});

test("unknown fields and unreported durations cannot become visible evidence",()=>{
  const {project}=model();
  const unsafe="untrusted";
  const rows=project({entries:[{id:4,agent:unsafe,action:unsafe,provider:unsafe,status:unsafe,
    attempt:unsafe,duration_ms:unsafe,detail:unsafe},null,{id:5,agent:"detective 2",action:"propose",
    provider:"Gemini",status:"running",duration_ms:21}]});
  assert.doesNotMatch(JSON.stringify(rows),/untrusted|ms/);
  assert.equal(rows[0].state,"unknown");
  assert.match(rows[1].context,/Detective 2/);
});

test("matching requires both the walkthrough and the current check",()=>{
  const {matches}=model();
  const snapshot={walkthrough_id:"first",run:3,entries:[]};
  assert.equal(matches(snapshot,{id:"first",run:3}),true);
  assert.equal(matches(snapshot,{id:"second",run:3}),false);
  assert.equal(matches(snapshot,{id:"first",run:2}),false);
  assert.equal(matches(snapshot,{pending:true}),false);
  const preparing={walkthrough_id:"next",run:0,entries:[{agent:"watcher",status:"running"}]};
  assert.equal(matches(preparing,{pending:true}),true);
  preparing.entries[0].status="succeeded";
  assert.equal(matches(preparing,{pending:true}),false);
});

test("a source must be identified explicitly and never inferred from order",()=>{
  const {project}=model();
  const op={agent:"regulations",action:"scrape",provider:"Firecrawl",status:"failed"};
  const rows=project({entries:[{...op,id:1},{...op,id:2,source:"untrusted"},{...op,id:3,source:"fca"}]});
  assert.equal(rows[0].operation,"Read source");
  assert.equal(rows[1].operation,rows[0].operation);
  assert.match(rows[2].operation,/FCA Handbook/);
});

test("recording analysis includes the separate transcriber, vision and review operations",()=>{
  const {matches,project}=model();
  for(const agent of ["transcriber","watcher","reviewer"]){
    const entry={id:1,agent,action:agent==="transcriber"?"transcribe":"vision",status:"running"};
    const snapshot={run:0,walkthrough_id:"pending",entries:[entry]};
    assert.equal(matches(snapshot,{pending:true}),true);
    if(agent==="transcriber"){
      assert.equal(project(snapshot)[0].operation,"Transcribe audio");
      assert.equal(project(snapshot)[0].context,"Transcriber");
    }
  }
});
