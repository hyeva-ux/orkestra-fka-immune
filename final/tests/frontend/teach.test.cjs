const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../../frontend/assets/teach.js"), "utf8");

function teach(post) {
  const elements = {};
  const $ = id => elements[id] ??= {
    style:{},replaceChildren(){},remove(){},focus(){},closest:()=>({classList:{toggle(){}}})
  };
  const context = vm.createContext({
    $, post, window:{}, preview:false, configuredMode:"scripted",
    document:{querySelector:()=>null},reached:new Set(),
    cap:String, esc:String, renderMode:()=>{}, startRun:()=>{},
    go:page => { elements.page = page; }
  });
  vm.runInContext(source, context);
  return {context, $, elements};
}

test("failed and empty walkthroughs leave the sample available for retry", async () => {
  const {context, $, elements} = teach(async (path, body) => {
    if (!body) throw Error("connection lost");
    return {ok:true, learned:{steps:[" "]}};
  });
  await context.window.sample();
  assert.match($("teachNote").innerHTML, /try again/);
  assert.equal($("teachActions").style.display, "flex");
  await context.loadWalkthrough({frames:["sample"]});
  assert.match($("teachNote").innerHTML, /No steps/);
  assert.equal($("teachActions").style.display, "flex");
  assert.equal(elements.page, undefined);
});

test("only selected edits go to confirmation, even after reorder, failure and retry", async () => {
  const requests=[];
  const {context, $} = teach(async (path, body) => {
    if (path === "/api/saved-recording") return {ok:true, learned:{
      steps:["Original","Other","Original"],walkthrough_id:"example"
    }};
    assert.equal(path, "/api/confirm-steps");
    requests.push(JSON.parse(JSON.stringify(body)));
    if (requests.length===1) throw Error("connection lost");
    if (requests.length===2) return {ok:true,steps:[...body.steps,"Other"]};
    return {ok:true, steps:body.steps};
  });
  await context.window.sample();
  function include(i,value){
    const box=$("include"+i);
    box.checked=value;
    box.onchange();
  }
  $("stepText0").value=" Check approval. ";
  $("stepText0").oninput();
  for(let i=0;i<3;i++)include(i,false);
  assert.equal($("okBtn").disabled,true);
  await $("okBtn").onclick();
  assert.equal(requests.length,0);
  include(0,true);
  include(2,true);
  $("later0").onclick();
  $("later1").onclick();
  assert.equal($("stepText2").value," Check approval. ");
  $("addStep").onclick();
  assert.equal($("okBtn").disabled,true);
  $("stepText3").value="Next";
  $("stepText3").oninput();
  assert.equal($("stepCount").textContent,"3 of 4 selected");
  for(let i=0;i<2;i++){
    await $("okBtn").onclick();
    assert.match($("runNote").innerHTML, /try again/);
    assert.equal($("okBtn").disabled,false);
    assert.equal($("stepList").inert,false);
  }
  await $("okBtn").onclick();
  const steps=["Original","Check approval.","Next"];
  assert.deepEqual(requests,Array(3).fill({steps,step_indices:[2,0,null],learned:{walkthrough_id:"example"}}));
  assert.equal($("runNote").innerHTML,"");
  assert.doesNotMatch($("stepList").innerHTML,/Other|textarea/);
  assert.deepEqual([...context.learned.steps],steps);
  assert.match($("learnedActions").innerHTML,/Steps approved/);
});

function lookup(post, preview=false, walkthroughId) {
  const {context,$}=teach(post);
  context.preview=preview;
  context.URL=URL;
  const node=()=>({children:[],append(...items){this.children.push(...items)}});
  context.document.createElement=node;
  const region=$("jurisdiction"), button=$("findRegulations"), results=Object.assign($("regulationResults"),node());
  button.disabled=true;
  context.setupRegulations(walkthroughId);
  return {region,button,results};
}

test("lookup is explicit, UK only and sends no walkthrough or handbook", async()=>{
  const requests=[];
  const {region,button,results}=lookup(async (url,body)=>{
    requests.push([url,JSON.stringify(body)]);
    return {status:"found",sources:[
      {provenance:"official",title:"<img>",quote:"<script>",url:"https://www.legislation.gov.uk/ukpga/2015/4/section/13A",date:""},
      {provenance:"official",title:"FCA",quote:"Second example",url:"https://handbook.fca.org.uk/handbook/icobs8/icobs8s1",date:"2025"},
      {title:"Unsafe",quote:"Skip",url:"javascript:alert(1)",date:""},
      ...["https://example.invalid/path","https://www.legislation.gov.uk/other","https://handbook.fca.org.uk/other","https://www.legislation.gov.uk.evil.invalid/ukpga/2015/4/section/13A",
        "https://www.legislation.gov.uk:8443/ukpga/2015/4/section/13A","http://www.legislation.gov.uk/ukpga/2015/4/section/13A",
        "https://www.legislation.gov.uk@evil.invalid/ukpga/2015/4/section/13A","https://www.legislation.gov.uk./ukpga/2015/4/section/13A"]
        .map(url=>({title:"Unsafe",quote:"Skip",url,date:""})),
      {title:"Unsafe",quote:"Skip",url:"https://user@www.legislation.gov.uk/ukpga/2015/4/section/13A",date:""}
    ]};
  });
  for(const value of ["","US"]){
    region.value=value;region.onchange();await button.onclick();
  }
  region.value="GB";region.onchange();
  assert.equal(requests.length,0);
  await Promise.all([button.onclick(),button.onclick()]);
  assert.deepEqual(requests,[["/api/regulations",'{"jurisdiction":"GB"}']]);
  assert.equal(results.children.length,2);
  assert.equal(results.children[1].children[0].href,"https://handbook.fca.org.uk/handbook/icobs8/icobs8s1");
  const [link,metadata,,quote]=results.children[0].children;
  assert.equal(link.textContent,"<img>");
  assert.equal(link.rel,"noopener noreferrer");
  assert.equal(link.href,"https://www.legislation.gov.uk/ukpga/2015/4/section/13A");
  assert.match(metadata,/Date unknown/);
  assert.equal(quote,"“<script>”");
});

test("preview never sends requests and missing providers or offline results allow retry", async()=>{
  let calls=0;
  const demo=lookup(()=>calls++,true);
  assert.equal(demo.button.disabled,true);
  assert.equal(demo.button.onclick,undefined);
  assert.match(demo.results.textContent,/offline in preview/);
  assert.equal(calls,0);
  for(const [status,expected] of [["none",/may still apply/],["unavailable",/unavailable/],
    ["needs_jurisdiction",/Choose/],["unsupported",/Only/],["preview",/preview/],
    ["found",/may still apply/],["offline",/unavailable/],[undefined,/unavailable/]]){
    const {region,button,results}=lookup(async()=>{
      if(status==="offline")throw Error("offline");
      return {status,sources:[]};
    });
    region.value="GB";region.onchange();await button.onclick();
    assert.match(results.textContent,expected);
    assert.equal(button.disabled,false);
    assert.equal(region.disabled,false);
  }
});

const primary = {
  title:"FCA Handbook · ICOBS 8.1.1",url:"https://handbook.fca.org.uk/handbook/icobs8/icobs8s1",
  quote:"A complete example with an exception.",date:"",provenance:"official"
};
const copy = {...primary,title:"Copy of "+primary.title,url:"https://journal.example.com/claims-guide",provenance:"secondary"};

async function sources(...items){
  const ui=lookup(async()=>({status:"found",sources:items}));
  ui.region.value="GB";
  ui.region.onchange();
  await ui.button.onclick();
  return ui.results;
}

test("a matching public copy links to its hostname and is clearly unofficial",async()=>{
  for(const url of [copy.url, "https://law.example.org/cases?section=13A","https://JOURNAL.example.com:443/guide"]){
    const result=await sources(primary,{...copy,url});
    assert.equal(result.children.length,2);
    const link=result.children[1].children[0];
    assert.equal(link.href,new URL(url).href);
    assert.equal(link.rel,"noopener noreferrer");
    assert.equal(link.textContent,"Unofficial copy · "+new URL(url).hostname);
  }
});

test("a secondary page cannot stand alone, replace official evidence or change its scope",async()=>{
  for(const first of [copy, {...primary,quote:" "}, {...primary,url:copy.url}, {...primary,provenance:"secondary"}]){
    assert.equal((await sources(first,copy)).children.length,0);
  }
  for(const second of [primary,{...copy,title:"FCA"},{...copy,quote:primary.quote.slice(0,12)},
    {...copy,quote:primary.quote+" Extra"},{...copy,provenance:"official"},{...copy,provenance:undefined}]){
    assert.equal((await sources(primary,second)).children.length,1);
  }
});

test("copies must use public HTTPS names without credentials or official lookalikes",async()=>{
  for(const url of [
    "http://journal.example.com/","javascript:alert(1)","file:///guide","https://user:pass@journal.example.com/",
    "https://@journal.example.com/","https://journal.example.com:8443/","https://journal.example.com./",
    "https://127.0.0.1/","https://[::1]/","https://10.0.0.7/","https://localhost","https://0x7f000001/",
    "https://intranet/","https://host.local/","https://lan.internal/","https://home.arpa/","https://host.test/",
    "https://host.invalid/","https://host.onion/","https://host.lan/","https://host.home/","https://bad..com/",
    "https://host.example.com\\@other.org/","https://bad.example.com/\npath","https://%31%32%37.0.0.1/",
    "https://handbook.fca.org.uk/other","https://www.legislation.gov.uk/other",
    "https://www.legislation.gov.uk.evil.com/law","https://handbook.fca.org.uk.evil.com/guide",
    "https://handbook-fca-org-uk.example.com/","https://handbook.fca.org.uk@journal.example.com/"
  ])assert.equal((await sources(primary,{...copy,url})).children.length,1,url);
});

test("a late reply cannot restore a cleared lookup and an offline attempt can be retried",async()=>{
  let finish, calls=0;
  const ui=lookup(async()=>{
    if(++calls===1)return new Promise(resolve=>finish=resolve);
    if(calls===2)throw Error("offline");
    return {status:"found",sources:[primary,copy]};
  });
  ui.region.value="GB";ui.region.onchange();
  const pending=ui.button.onclick();
  ui.region.value="";ui.region.onchange();
  finish({status:"found",sources:[primary,copy]});
  await pending;
  assert.equal(ui.results.children.length,0);
  assert.equal(ui.results.textContent,"");
  ui.region.value="GB";ui.region.onchange();
  await ui.button.onclick();
  assert.match(ui.results.textContent,/unavailable/);
  await ui.button.onclick();
  assert.equal(ui.results.children.length,2);
});

test("a lookup can be bound to the accepted walkthrough without sending its contents",async()=>{
  const requests=[];
  const {region,button}=lookup(async (_,body)=>{
    requests.push(JSON.parse(JSON.stringify(body)));
    return {status:"none"};
  },false,"fixture");
  region.value="GB";
  region.onchange();
  await button.onclick();
  assert.deepEqual(requests,[{jurisdiction:"GB",walkthrough_id:"fixture"}]);
});
