// The activity ledger is independent of the paced agent story. Never copy
// server text, identifiers, request bodies or arbitrary metadata into the DOM.
globalThis.activityView = (() => {
  const states = {running:"Running",succeeded:"Succeeded",failed:"Failed",skipped:"Skipped",fallback:"Fallback"};
  const agents = {
    watcher:"Watcher", transcriber:"Transcriber", reader:"Reader", regulations:"Regulations",
    explorer:"Explorer", conductor:"Conductor", detective:"Detective", attacker:"Attacker",
    fixer:"Fixer", worker:"Worker", questioner:"Questioner", code:"Scoring", reviewer:"Reviewer", browser:"Browser"
  };
  for(const role of ["detective","attacker"]){
    for(let i=1;i<=5;i++)agents[role+" "+i]=agents[role]+" "+i;
  }
  const actions = {
    model:"Model request", propose:"Propose rule", query:"Query records", review:"Review result",
    work:"Process queue", browser:"Browser task", decide:"Decide", submit:"Submit", check:"Check",
    recording:"Read recording", transcription:"Transcribe audio", transcribe:"Transcribe audio",
    watch:"Read walkthrough", vision:"Read screens", sample:"Load sample", handbook:"Read handbook",
    regulations:"Regulation lookup", lookup:"Look up rules", search:"Search sources",
    scrape:"Read source", verify:"Verify passage", history:"Read history", score:"Score proposal",
    backtest:"Test on history", draft:"Test draft", guess:"Propose rule", attack:"Test edge case",
    repair:"Repair rule", question:"Prepare question", call:"Request call", payment:"Process claim"
  };
  const sources = {fca:"FCA Handbook",legislation:"UK legislation",secondary:"Secondary source",handbook:"Handbook"};
  const providers = {
    direct:"Direct", bundled:"Bundled", custom:"Custom", playwright:"Playwright", desk:"Desk",
    firecrawl:"Firecrawl", gemini:"Gemini", fal:"fal", whisper:"Whisper", local:"Local",
    turingdb:"TuringDB", polyai:"PolyAI", browser:"Browser", scripted:"Scripted", preview:"Preview"
  };
  function label(labels, value) {
    const key=typeof value==="string" ? value.toLowerCase() : "";
    return Object.hasOwn(labels,key) ? labels[key] : "";
  }

  function project(snapshot) {
    const entries=new Map();
    for(const item of snapshot.entries){
      if(!item || !(Number.isSafeInteger(item.id) || typeof item.id==="string" && item.id))continue;
      const state=label(states,item.status) ? item.status.toLowerCase() : "unknown";
      const actor=label(agents,item.agent);
      const action=label(actions,item.action);
      const provider=label(providers,item.provider);
      const source=label(sources,item.source);
      const operation=source && item.action==="scrape" ? source : action || actor || "Background step";
      const lookup=item.agent==="reader" && ["search","scrape"].includes(item.action);
      const context=[lookup ? "Regulations" : action && actor,provider].filter(Boolean).join(" · ");
      const details=[];
      if(Number.isSafeInteger(item.attempt) && item.attempt>0)details.push("Attempt "+item.attempt);
      if(item.fallback===true && state!=="fallback")details.push("Fallback");
      if(state!=="running" && Number.isFinite(item.duration_ms) && item.duration_ms>=0)details.push(item.duration_ms+" ms");
      entries.set(item.id,{id:item.id,operation,context,state,details:details.join(" · ")});
    }
    return [...entries.values()];
  }

  function listView(list) {
    const nodes=new Map(), seen=new Set();
    return entries=>{
      const keep=new Set(entries.map(entry=>entry.id));
      for(const [id,node] of nodes){
        if(!keep.has(id)){node.remove();nodes.delete(id)}
      }
      entries.forEach(({id,operation,context,state,details},index)=>{
        let row=nodes.get(id);
        const fresh=!row;
        if(fresh){
          row=document.createElement("li");
          row.innerHTML='<strong></strong><span class="state"></span><small></small>';
          nodes.set(id,row);
        }
        const parts=[operation,states[state]||"Unknown",[context,details].filter(Boolean).join(" · ")];
        parts.forEach((value,i)=>{
          if(row.children[i].textContent!==value)row.children[i].textContent=value;
        });
        if(row.dataset.state!==state){
          row.dataset.state=state;
          if(!fresh)globalThis.deskMotion?.highlight(row.children[1]);
        }
        if(list.children[index]!==row)list.insertBefore(row,list.children[index]||null);
        if(!seen.has(id) && list.classList.contains("history") && list.parentElement.open){
          globalThis.deskMotion?.enter(row,0,4,160);
        }
        seen.add(id);
      });
      list.hidden=!entries.length;
    };
  }

  function create() {
    const root=document.createElement("section");
    root.className="activity";
    root.setAttribute("aria-label","Background activity");
    root.innerHTML=`<header><h2>Background activity</h2><span role="status"></span></header>
      <ol class="branches" tabindex="0" aria-label="Current operations"></ol>
      <details><summary></summary><ol class="history" tabindex="0" aria-label="Reported attempts"></ol></details>`;
    const graph=listView(root.querySelector(".branches"));
    const history=listView(root.querySelector(".history"));
    const summary=root.querySelector("summary"), status=root.querySelector('[role="status"]');
    function render(entries, message){
      const running=entries.filter(e=>e.state==="running");
      const failures=entries.filter(e=>e.state==="failed").length;
      const latest=entries.filter(e=>e.state!=="running").reverse();
      const text=message || (entries.length ?
        [running.length ? running.length+" running" : entries.length+" reported", failures && failures+" failed"].filter(Boolean).join(" · ")
        : "No operations reported");
      if(status.textContent!==text)status.textContent=text;
      // Keep every active attempt plus the latest results on the graph.
      graph([...running,...latest.slice(0,Math.max(1,4-running.length))]);
      history(entries);
      summary.parentElement.hidden=!entries.length;
      const title="All attempts ("+entries.length+")";
      if(summary.textContent!==title)summary.textContent=title;
    }
    return {root,render};
  }

  // One view moves with this walkthrough. A later page, clip or retry cancels
  // the previous read before it can paint a different run.
  let target, view, timer, request;
  function stop(){
    clearTimeout(timer);
    request?.abort();
    request=null;
    target=null;
    view?.root.remove();
  }

  function matches(snapshot,scope){
    if(!snapshot?.walkthrough_id || !Array.isArray(snapshot.entries))return false;
    if(scope.pending){
      // The server only publishes the new ID after analysis. While pending,
      // accept only active recording stages on a pre-check feed, never a prior run.
      return snapshot.run===0 && snapshot.entries.some(e=>
        ["watcher","transcriber","reviewer"].includes(e?.agent) && e.status==="running");
    }
    return snapshot.walkthrough_id===scope.id && snapshot.run===scope.run;
  }

  async function read(){
    const scope=target;
    if(!scope || request)return;
    clearTimeout(timer);
    const current=new AbortController();
    request=current;
    let retry=true;
    const timeout=setTimeout(()=>current.abort(),5000);
    try{
      const response=await fetch("/api/activity",{signal:current.signal,cache:"no-store"});
      if(!response.ok){
        retry=response.status!==404;
        throw new Error();
      }
      const snapshot=await response.json();
      if(target!==scope || request!==current)return;
      if(!matches(snapshot,scope)){
        view.render([],scope.pending?"Waiting for reported steps":"Activity unavailable for this walkthrough");
        return;
      }
      view.render(project(snapshot));
    }catch{
      if(target===scope && request===current)view.render([],"Activity unavailable");
    }finally{
      clearTimeout(timeout);
      if(target===scope && request===current){
        request=null;
        if(retry)timer=setTimeout(read,1000);
      }
    }
  }

  function navigate(page){
    const pending=page==="analysis";
    const checking=page==="check";
    if(!pending && !checking && page!=="learned")return stop();
    const id=learned?.walkthrough_id;
    if(!pending && !id)return stop();
    const scope={id,run:(checking || S?.walkthrough===learned) ? run : 0,pending};
    if(checking && S?.walkthrough!==learned)return stop();
    // Keep the phone summary above the floating question and the sticky action.
    const host=pending ? $("teachNote") : !checking ? $("learnedActions")
      : matchMedia("(max-width:760px)").matches ? $("p-check").querySelector(".lede") : $("nowLine");
    if(!host)return stop();
    if(!pending && view?.root.parentNode===host.parentNode && target?.id===id && target.run===scope.run)return;
    stop();
    if(!view || pending || view.id!==id){
      view=create();
      view.id=id;
    }
    target=scope;
    if(pending)host.after(view.root);
    else host.before(view.root);
    if(view.run!==scope.run || pending)view.render([],"Waiting for reported steps");
    view.run=scope.run;
    if(pending)timer=setTimeout(read,300);
    else read();
  }

  return {project,create,matches,navigate,stop,read};
})();
