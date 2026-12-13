// Read-only views. The activity feed reports operations and the board reports messages.
(function(){
  const on=id=>{const p=$(id);return p&&p.classList.contains("on")&&$("app").classList.contains("on")};
  const money=n=>"$"+Number(n).toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2});
  // Rewrite a block only when its content changed, so the page does not flicker on every refresh.
  const html=new Map(),put=(id,v)=>{if(html.get(id)!==v){html.set(id,v);$(id).innerHTML=v}};
  const stat=(n,label,cls)=>`<div><strong class="${cls||""}">${n}</strong><span>${label}</span></div>`;

  // Only fixed activity labels and numeric fields are suitable for this view.
  // Board prose, identifiers, errors and private input must never reach the DOM.
  const roles=new Set(["watcher","reader","explorer","conductor","code","fixer","questioner",
    "worker","detective","attacker","reviewer","browser","regulations","transcriber"]);
  const services=new Set(["Firecrawl","Direct","Bundled","Gemini","Custom","TuringDB","PolyAI",
    "fal","Whisper","Browser","Local","Playwright","Desk","Scripted","Preview"]);
  const actions={
    search:"Search sources",scrape:"Read source",handbook:"Read handbook",verify:"Verify passage",
    transcribe:"Transcribe audio",vision:"Read screens",model:"Model request",propose:"Propose rule",
    score:"Score proposal",query:"Query records",repair:"Repair rule",attack:"Test rule",
    question:"Prepare question",call:"Request call",review:"Review",work:"Process queue",
    browser:"Browser task",payment:"Payment check",decide:"Decide",submit:"Submit",
    lookup:"Look up rules",regulations:"Regulations",check:"Check",recording:"Read recording",
    transcription:"Transcribe audio",watch:"Read walkthrough",sample:"Load sample",history:"Read history",
    backtest:"Test on history",draft:"Test draft",guess:"Propose rule"
  };
  const sources={fca:"FCA",legislation:"Legislation",secondary:"Secondary source",handbook:"Handbook"};
  const states={running:"Running",succeeded:"Succeeded",failed:"Failed",skipped:"Skipped",fallback:"Fallback"};
  function snapshot(feed){
    if(!Number.isSafeInteger(feed?.run)||feed.run<0||!Array.isArray(feed.entries))return null;
    const rows=new Map();
    for(const e of feed.entries){
      if(!Number.isSafeInteger(e?.id)||e.id<1)continue;
      const agent=typeof e.agent==="string"&&(roles.has(e.agent)||/^(detective|attacker) [1-5]$/.test(e.agent))?cap(e.agent):"Other";
      const action=typeof e.action==="string"&&Object.hasOwn(actions,e.action)?actions[e.action]:"Operation";
      const provider=services.has(e.provider)?e.provider:"Other";
      const state=typeof e.status==="string"&&Object.hasOwn(states,e.status)?e.status:"unknown";
      const source=typeof e.source==="string"&&Object.hasOwn(sources,e.source)?sources[e.source]:"";
      const attempt=state!=="skipped"&&Number.isInteger(e.attempt)&&e.attempt>0&&e.attempt<=100?e.attempt:"—";
      const duration=state!=="skipped"&&Number.isSafeInteger(e.duration_ms)&&e.duration_ms>=0&&state!=="running"?e.duration_ms+" ms":"—";
      rows.set(e.id,{agent,action,provider,state,source,attempt,duration,fallback:e.fallback===true});
    }
    // Keep ongoing attempts in view even when newer operations finish first.
    const latest=[...rows.values()].reverse();
    return {run:feed.run,rows:latest.sort((a,b)=>Number(b.state==="running")-Number(a.state==="running"))};
  }
  function render(activity,board,notice=""){
    const rows=activity?.rows||[];
    const count=state=>rows.filter(r=>r.state===state).length;
    const messages=activity?.run>0&&activity.run===board?.run?board.count:"—";
    const stats=activity?stat(rows.length-count("skipped"),"recorded attempts")+
      stat(count("running"),"running")+stat(count("failed"),"failed")+stat(count("skipped"),"skipped")+
      stat(messages,"board messages"):"";
    put("agentStats",stats);
    put("agentRows",rows.map(r=>{
      const cls=r.state==="running"?"working":r.state==="succeeded"?"done":r.state;
      return `<tr class="${cls}"><td><b>${r.agent}</b><small>${r.action}</small></td>
        <td><span class="ws-state ${cls}"><i></i>${states[r.state]||"Unknown"}</span></td>
        <td>${r.provider}${r.source?`<small>${r.source}</small>`:""}${r.fallback&&r.state!=="fallback"?"<small>Fallback</small>":""}</td>
        <td class="num" data-label="Attempt">${r.attempt}</td><td class="num" data-label="Duration">${r.duration}</td></tr>`;
    }).join(""));
    $("agentTable").hidden=!rows.length;
    const note=$("agentNote");
    const message=notice||(!rows.length?"No operations reported for this walkthrough yet.":
      activity.run>0&&messages==="—"?"Board messages unavailable for this run.":"");
    if(note.textContent!==message)note.textContent=message;
    note.hidden=!message;
  }

  $("agentPreview").hidden=!preview;
  let generation=0, pending=null;
  function stopAgents(){
    generation++;
    pending?.abort();
    pending=null;
    render(null,null,"Loading activity…");
  }
  async function agents(){
    if(pending||document.hidden)return;
    const request=pending=new AbortController(), current=generation;
    const timeout=setTimeout(()=>request.abort(),4500);
    async function read(path){
      const response=await fetch(path,{cache:"no-store",signal:request.signal});
      if(!response.ok)return null;
      return response.json();
    }
    try{
      const [operations,messages]=await Promise.allSettled([read("/api/activity"),read("/api/board?since=0")]);
      if(current!==generation||!on("p-agents"))return;
      const activity=snapshot(operations.value);
      const board=messages.value;
      const counts=Array.isArray(board?.entries)?{run:board.run,count:board.entries.length}:null;
      render(activity,counts,activity?"":"Activity unavailable. Retrying…");
    }finally{
      clearTimeout(timeout);
      if(current===generation)pending=null;
    }
  }

  let tab="queue";
  async function claims(){
    const note=$("claimNote");
    try{
      const [queue,log,sum]=await Promise.all([getJSON("/api/work/queue"),getJSON("/api/work/log"),getJSON("/api/work/summary")]);
      if(!Array.isArray(queue)||!Array.isArray(log))throw new Error("bad reply");
      note.hidden=true;
      const cls=s=>s==="paid"?"paid":s==="held"?"held":s==="sent back"?"sent":"queue";
      const waiting=queue.filter(c=>c.status==="in queue").length;
      put("claimStats",stat(queue.length,"fictional claims")+stat(waiting,"still in the queue")+stat(sum.paid??0,"paid","good")
        +stat(sum.sent_back??0,"sent back")+stat(sum.held??0,"held for a person",sum.held?"hold":"")
        +`<div class="ws-host"><span>Hold rule</span><b class="ws-rule ${sum.gate?"on":""}">${sum.gate?"On":"Off"}</b></div>`);
      put("claimRows",queue.map(c=>`<tr><td><a href="${deskURL}/claim/${encodeURIComponent(c.claim)}" target="_blank" rel="noopener">${esc(c.claim)}</a></td><td>${esc(c.payee)}</td><td class="num">${money(c.amount)}</td><td><span class="ws-tag ${cls(c.status)}">${esc(cap(c.status))}</span></td></tr>`).join(""));
      put("claimLogRows",log.length?log.slice().reverse().map(e=>`<tr><td>${esc(e.at)}</td><td>${esc(e.claim)}</td><td>${esc(e.payee)}</td><td class="num">${money(e.amount)}</td><td>${esc(e.by)}</td><td><span class="ws-tag ${cls(e.result)}">${esc(cap(e.result))}</span></td><td>${esc(e.reason||"")}</td></tr>`).join("")
        :'<tr><td colspan="7" class="ws-empty">Nothing recorded yet. Payments, returns and holds appear here as the claims system records them.</td></tr>');
    }catch{note.hidden=false;note.textContent="The claims system did not answer. It runs separately from Orkestra, so check that it is up and try again."}
  }
  document.querySelectorAll(".ws-tabs button").forEach(b=>b.onclick=()=>{tab=b.dataset.tab;
    document.querySelectorAll(".ws-tabs button").forEach(x=>x.classList.toggle("on",x===b));
    $("claimQueue").hidden=tab!=="queue";$("claimLog").hidden=tab!=="log"});
  $("claimsOpen").href=deskURL+"/";

  // Always reachable, unlike the four steps, which open in order.
  for(const p of ["agents","claims"])reached.add(p);
  document.querySelectorAll('.side a.nav[data-page="agents"],.side a.nav[data-page="claims"]').forEach(a=>a.classList.add("reached"));
  document.querySelectorAll("[data-open]").forEach(a=>a.onclick=e=>{e.preventDefault();go(a.dataset.open);scrollTo(0,0)});
  let was="";
  document.addEventListener("visibilitychange",()=>{
    if(document.hidden)stopAgents();
    else if(on("p-agents"))agents();
  });
  const tick=()=>{const now=on("p-agents")?"agents":on("p-claims")?"claims":"";
    if(was==="agents"&&now!=="agents")stopAgents();
    if(now==="agents")agents();if(now==="claims")claims();was=now};
  new MutationObserver(()=>{const now=on("p-agents")?"agents":on("p-claims")?"claims":"";if(now&&now!==was)tick()})
    .observe(document.querySelector("main"),{subtree:true,attributes:true,attributeFilter:["class"]});
  setInterval(tick,1500);
  // /agents and /claims open the same app on that page, so each can sit in its own browser tab.
  const direct=location.pathname.replace(/^\/|\/$/g,"");
  if(direct==="agents"||direct==="claims")go(direct);
})();
