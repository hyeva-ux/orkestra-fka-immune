const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");

const script=fs.readFileSync(path.join(__dirname,"../../frontend/assets/workspace.js"),"utf8");
function tracker(preview=false){
  let poll,visibility;
  const elements={},requests=[];
  const $=id=>elements[id]??={classList:{contains:()=>true,add(){}},innerHTML:""};
  const document={hidden:false,querySelectorAll:()=>[],querySelector:()=>null,
    addEventListener(_,fn){visibility=fn}};
  const context={$,document,preview,cap:s=>s[0].toUpperCase()+s.slice(1),location:{pathname:"/app"},
    deskURL:"",reached:new Set(),AbortController,setTimeout,clearTimeout,
    MutationObserver:class{observe(){}},setInterval(fn){poll=fn},
    fetch(url,options){return new Promise(resolve=>requests.push({url,options,resolve}))}};
  vm.runInNewContext(script,context);
  async function finish(activity,board={run:1,entries:[]},index=0){
    for(const req of requests.slice(index,index+2)){
      const data=req.url==="/api/activity"?activity:board;
      req.resolve({ok:data!==null,json:async()=>data});
    }
    await new Promise(resolve=>setImmediate(resolve));
  }
  return {poll,finish,requests,previewHidden:()=>$("agentPreview").hidden,hide(value){document.hidden=value;visibility()},
    rows:()=>$("agentRows").innerHTML,stats:()=>$("agentStats").innerHTML,note:()=>$("agentNote").textContent};
}
const row={id:1,agent:"reader",action:"handbook",provider:"Firecrawl",status:"running",attempt:1,fallback:false,duration_ms:null};
const feed=(...entries)=>({walkthrough_id:"mock",run:1,entries});

test("one row per operation, including retries, independent of message count",async()=>{
  const t=tracker();t.poll();t.poll();
  assert.deepEqual(t.requests.map(r=>r.url),["/api/activity","/api/board?since=0"]);
  await t.finish(feed(row,{...row,status:"failed",duration_ms:78},
    {...row,id:2,provider:"Direct",fallback:true,status:"succeeded",attempt:2,duration_ms:0},
    {...row,id:3,status:"skipped"},{...row,id:4,status:"fallback"},{...row,id:5}),
    {run:1,entries:Array(7).fill({text:"ignored"})});
  assert.equal(t.rows().match(/<tr /g).length,5);
  for(const word of ["Running","Failed","Succeeded","Fallback","Skipped","Direct","0 ms","78 ms"])assert.ok(t.rows().includes(word));
  assert.match(t.stats(),/4<\/strong><span>recorded attempts/);
  assert.match(t.stats(),/7<\/strong><span>board messages/);
  assert.doesNotMatch(t.rows(),/ignored/);
});

test("each snapshot replaces previous evidence and mismatched board messages stay hidden",async()=>{
  const t=tracker();t.poll();await t.finish(feed(row));
  t.poll();await t.finish({...feed(),run:0,walkthrough_id:"next"},{run:1,entries:[{}]},2);
  assert.equal(t.rows(),"");
  assert.match(t.note(),/No operations/);
  assert.match(t.stats(),/—<\/strong><span>board messages/);
  t.poll();await t.finish(feed(row),null,4);
  assert.match(t.rows(),/Running/);
  assert.match(t.note(),/messages unavailable/);
  t.poll();await t.finish(null,undefined,6);
  assert.equal(t.rows()+t.stats(),"");
  assert.match(t.note(),/Activity unavailable/);
});

test("a hidden tab drops running states and ignores late responses from before re-entry",async()=>{
  const t=tracker();t.poll();await t.finish(feed(row));
  t.poll();t.hide(true);
  assert.equal(t.rows(),"");
  assert.ok(t.requests[2].options.signal.aborted);
  t.hide(false);
  await t.finish(feed({...row,status:"failed"}),undefined,4);
  await t.finish(feed(row),undefined,2);
  assert.match(t.rows(),/Failed/);
  assert.doesNotMatch(t.rows(),/Running/);
});

test("the tracker never renders arbitrary labels, identifiers or board text",async()=>{
  const t=tracker();t.poll();
  const unsafe="untrusted-value";
  await t.finish({run:1,walkthrough_id:unsafe,entries:[{...row,provider:unsafe,agent:unsafe,
    action:"__proto__",status:"constructor",attempt:unsafe,duration_ms:unsafe,detail:unsafe,source:unsafe}]},
    {run:1,entries:[{text:unsafe}]});
  assert.match(t.rows(),/Unknown/);
  assert.doesNotMatch(t.rows()+t.stats()+t.note(),/untrusted-value|__proto__|constructor/);
});

test("the latest completed scrapes stay distinct without burying running work",async()=>{
  const t=tracker();t.poll();
  await t.finish(feed(row,
    {...row,id:2,action:"scrape",source:"fca",status:"succeeded"},
    {...row,id:3,action:"scrape",source:"secondary",status:"succeeded"},
    {...row,id:4,action:"backtest",provider:"TuringDB",status:"succeeded"}));
  assert.ok(t.rows().indexOf("Running")<t.rows().indexOf("Test on history"));
  assert.match(t.rows(),/Secondary source/);
  assert.match(t.rows(),/FCA/);
  assert.equal(t.rows().match(/Read source/g).length,2);
});

test("the preview notice survives both feed failures and successful snapshots",async()=>{
  for(const preview of [true,false]){
    const t=tracker(preview);
    t.poll();await t.finish(null);
    assert.equal(t.previewHidden(),!preview);
    t.poll();await t.finish(feed(row),undefined,2);
    assert.equal(t.previewHidden(),!preview);
  }
});
