/* ---------- 3. the agents ---------- */
function walkthroughSource(){
  const origin=learned?.origin;
  if(origin==="sample")return {label:"Saved sample walkthrough",sample:true};
  const label=origin==="upload"?"Your uploaded video":origin==="recording"?"Your recording":"Confirmed walkthrough";
  return {label,sample:false};
}
function build(){const map=$("map");map.querySelectorAll(".node").forEach(n=>n.remove());
  if(preview)$("guessRows").closest(".panel").querySelector("p").textContent="This preview shows one simulated proposal and its score on simulated payments.";
  for(const [k,[x,y,name,role,cls,n,team]] of Object.entries(NODES)){const d=document.createElement("div");d.className="node hid "+(cls||"");d.id="n-"+k;d.style.left=x+"%";d.style.top=y+"%";
    d.innerHTML=`<b>${name}</b><small>${k==="watcher"?walkthroughSource().label:role}</small>`+(n?`<div class="pips" id="pips-${k}">${"<i></i>".repeat(n)}</div>`:"")+`<div class="st" id="st-${k}"></div>`+(team?`<div class="orbit ${k}" aria-hidden="true">${[...Array(team)].map((_,i)=>`<i style="--k:${i}"></i>`).join("")}</div>`:"");map.appendChild(d)}
  $("wires").innerHTML=""}
// Keep the same SVG paths as nodes appear and resize. Replacing a hot path
// would restart its moving dashes on every message.
function wires(){
  const map=$("map"), box=map.getBoundingClientRect();
  if(!box.width)return;
  const centers=new Map();
  for(const node of map.querySelectorAll(".node:not(.hid)")){
    const r=node.getBoundingClientRect();
    centers.set(node.id.slice(2),[r.left-box.left-map.clientLeft+r.width/2,r.top-box.top-map.clientTop+r.height/2]);
  }
  for(const [a,b] of WIRES){
    if(!centers.has(a)||!centers.has(b))continue;
    const id=`w-${a}-${b}`;
    let path=$(id);
    if(!path){
      path=document.createElementNS("http://www.w3.org/2000/svg","path");
      path.id=id;
      $("wires").appendChild(path);
    }
    path.setAttribute("d",`M${centers.get(a)} L${centers.get(b)}`);
  }
}
function appear(k){const n=$("n-"+k);if(n&&n.classList.contains("hid")){n.classList.remove("hid");wires()}}
function lit(node,text,done){appear(node);document.querySelectorAll(".node.active").forEach(n=>n.classList.remove("active"));const n=$("n-"+node);n.classList.add("active");if(done)n.classList.add("done");if(text!==undefined)$("st-"+node).textContent=text;$("nowLine").innerHTML="<b>"+esc(NODES[node][2])+"</b>"+(text?"<span>"+esc(text)+"</span>":"");wires()}
function wire(a,b){
  appear(a);appear(b);
  const path=$(`w-${a}-${b}`)||$(`w-${b}-${a}`);
  if(!path)return;
  path.classList.add("hot");
  clearTimeout(path.cooldown);
  path.cooldown=setTimeout(()=>path.classList.remove("hot"),1800);
}
function tell(html,sub){const st=$("story");st.querySelectorAll("li.new").forEach(l=>l.classList.remove("new"));
  const li=document.createElement("li");li.className="new";li.innerHTML=`<span class="n">${++S.n}</span><div><p>${html}</p><p class="sub">${sub||""}</p></div>`;st.appendChild(li);st.scrollTop=st.scrollHeight;globalThis.deskMotion?.enter(li,0,-5,200);return li}
function pip(group,i,cls){const p=$("pips-"+group);if(p&&p.children[i])p.children[i].className=cls}
function resetRun(){S={flagged:0,total:0,round:0,best:null,guesses:{},rows:[],roundCases:0,roundWon:0,n:0,rule:"",bt:null,question:null};answerState=null;seen=0;
  build();$("story").innerHTML="";$("storyAsk").innerHTML="";$("guessRows").innerHTML="";$("logRows").innerHTML="";$("workBody").innerHTML=""}

let starting=null;
function clearCheck(){
  starting=null;
  watching=live=false;
  Q=[];
  run=null;
  S=null;
  $("workBody").replaceChildren();
  answerState=null;
  globalThis.OrkestraClarification?.close();
  status(false,"No agents running");
}

function showApprovedPlan(approval){
  const plan=$("approvedPlan");
  plan.hidden=!approval;
  plan.open=false;
  if(!approval){plan.innerHTML="";return}
  const steps=approval.approved_steps;
  plan.innerHTML=`<summary>${steps.length} approved ${steps.length===1?"step":"steps"} · ${walkthroughSource().label}</summary>
    <ol class="steps">${steps.map(text=>`<li>${esc(text)}</li>`).join("")}</ol>
    <p class="sublabel">The agents check the hold rule first. You start work on the fictional desk separately.</p>`;
}

async function startRun(options={}){
  // A native click can start the saved sample only. Recorded runs must carry
  // the server's approval for exactly the steps shown on the agent page.
  const {scripted=false,approval,saved=false,explicit=false}=options.type ? {} : options;
  const walkthrough=learned;
  const button=$("runBtn");
  if(starting)return;
  const immediate=approval||saved;
  if(saved&&(preview||approval||walkthrough?.origin!=="sample"||!walkthrough.walkthrough_id))return;
  if(approval){
    if(preview||!["recording","upload"].includes(walkthrough?.origin)||
       walkthrough.target!=="harbourline_claims"||approval.adapter!==walkthrough.target||
       !approval.approval_id||approval.walkthrough_id!==walkthrough.walkthrough_id||
       !approval.approved_steps?.length||approval.approved_steps.length!==walkthrough.steps.length||
       approval.approved_steps.some((step,i)=>step!==walkthrough.steps[i]))return;
  }else if(!saved&&(!button||walkthrough&&walkthrough.origin!=="sample"))return;
  const attempt={};
  starting=attempt;
  if(button)button.disabled=true;
  if($("runNote"))$("runNote").innerHTML="";
  showApprovedPlan(approval);
  if(immediate){
    watching=live=false;
    Q=[];
    resetRun();
    go("check");
    status(true,"Starting Harbourline check");
    lit("conductor","Connecting to Harbourline…");
    renderMode("waiting");
  }
  const body=saved?{walkthrough_id:walkthrough.walkthrough_id,saved_sample:true}:{rules_url:($("rulesUrl")||{}).value||"",scripted,
    walkthrough_id:walkthrough?.walkthrough_id,...approval};
  if(saved&&explicit)body.explicit_sample=true;
  const r=await post("/api/run",body).catch(()=>null);
  if(starting!==attempt)return;
  starting=null;
  if(walkthrough!==learned)return;
  if(immediate&&r?.pending===true){
    status(false,"Waiting for Harbourline");
    lit("conductor","Waiting for the queue reset");
    $("storyAsk").innerHTML=`<div role="status" class="note">Harbourline is still resetting the fictional queue. Refresh this check in a moment.</div>
      <div class="actions"><button id="retryCheck">Refresh status</button></div>`;
    $("retryCheck").onclick=()=>{if(walkthrough===learned)return startRun({approval,saved,explicit})};
    return;
  }
  if(r?.ok!==true||!Number.isInteger(r.run)||saved&&(
      r.sample?.origin!=="sample"||r.sample.walkthrough_id!==walkthrough.walkthrough_id)){
    const message=esc(r?.error||"Could not confirm the check started. Check your connection and retry.");
    if(immediate){
      status(false,"Check unconfirmed");
      renderMode("stopped");
      lit("conductor","Start unconfirmed");
      $("storyAsk").innerHTML=`<div role="alert" class="note warn">${message}</div>
        <div class="actions"><button id="retryCheck">Retry connection</button><button id="teachAnother">Teach another job</button></div>`;
      $("retryCheck").onclick=()=>{if(walkthrough===learned)return startRun({approval,saved,explicit})};
      $("teachAnother").onclick=teachAgain;
    }else{
      button.disabled=false;
      $("runNote").innerHTML=`<div class="note warn">${message}</div>`;
      if($("retryCheck"))go("learned");
    }
    return;
  }
  if(saved)Object.assign(walkthrough,r.sample,{directSample:true});
  run=r.run;
  showAgentMode(r.model);
  if(!immediate)resetRun();
  watching=true;live=true;Q=[];
  S.walkthrough=walkthrough;
  S.approval=approval;
  checkModel=r.model;
  go("check");status(true,"Agents working");
  appear("conductor");lit("conductor","Starting");
  if(preview)tell("<strong>Preview</strong> · Simulated events for UI testing.");
  else if(r.model!=="live")tell("<strong>Note:</strong> the detectives are using scripted replies. Live work requires Gemini or a custom model.")}

// The event stream also serves the general-purpose agents. Keep the original
// text for event matching, but describe what this claims demo actually tested.
function eventSummary(e,source){
  // A verified passage may still include exceptions to the proposed rule.
  if(e.kind==="written"&&e.via)return e.same?.length?`Verified passage · “${e.same[0].quote}”`:"No matching passage was verified.";
  if(e.kind==="steps")return `${source??walkthroughSource().label} · ${e.steps.length} ${learned?.directSample?"saved":"confirmed"} ${e.steps.length===1?"step":"steps"}.`;
  if(e.kind==="selftest")return "Baseline assumption · all flagged payments go through without the hold.";
  if(e.kind==="question")return "Asked whether to enable Harbourline’s investigation hold.";
  if(e.kind==="decision"){
    if(/^Before doing/.test(e.text))return preview?"Check simulated payments.":"Check Harbourline’s fictional payment history.";
    if(/^Nothing was flagged/.test(e.text))return "No flagged Harbourline payments to check.";
    if(/^Read the company's written rules/.test(e.text))return "Check the supplied handbook.";
  }
  if(e.kind==="error")return e.text.replace("The company's records","Harbourline’s claims records");
  if(e.kind==="rule")return e.text.replace("on real history","on Harbourline’s payment history");
  return e.text;
}

function apply(e){
  const summary=eventSummary(e);
  const tr=document.createElement("tr");tr.innerHTML=`<td>${e.t.toFixed(1)}s</td><td>${esc(cap(e.agent))}</td><td>${esc(summary)}</td>`;$("logRows").appendChild(tr);
  const d=+(e.agent.match(/^detective (\d)/)||[])[1];
  if(e.kind==="error"){S.stopReason=summary;lit("conductor","Stopped");tell(`<strong>Conductor</strong> stopped the run.`,esc(summary))}
  if(e.kind==="steps"){lit("watcher",`Handed over ${e.steps.length} ${e.steps.length===1?"step":"steps"}`,true);wire("expert","watcher");wire("watcher","conductor");
    tell(`<strong>${walkthroughSource().label}</strong> · ${e.steps.length} ${learned?.directSample?"saved":"confirmed"} ${e.steps.length===1?"step":"steps"}. The demo uses a fixed claims dataset.`)}
  if(e.agent==="conductor"&&e.kind==="decision"){const r=e.text.match(/^Round (\d+)/);
    if(/^(No usable guess|No guess caught|Nothing was flagged)/.test(e.text))S.stopReason=summary;
    if(/^Before doing/.test(e.text)){lit("conductor","Test it on history first");wire("conductor","explorer");tell(`<strong>Conductor</strong> asked for a check against ${preview?"simulated":"Harbourline"} payments.`)}
    else if(r){S.round=+r[1];lit("conductor",`Looking for patterns, round ${r[1]}`);wire("conductor","detectives");
      for(const p of $("pips-detectives").children)p.className="think";
      $("st-detectives").textContent="Thinking";
      S.roundLi=tell(`<strong>Conductor</strong> asked ${preview?"one simulated detective":"the detectives"} what the ${S.flagged} flagged records have in common.`,"Waiting for a proposal.")}
    else if(/^Next move/.test(e.text)){const stop=e.move==="stop";lit("conductor",stop?"Stopped the search":"Steering the next round");
      tell(`<strong>Conductor</strong> read the scores and decided: ${stop?"stop here and use the best guess":"go another round"}.`,esc(e.text.replace(/^Next move: [a-z ]+\. ?/,""))+(e.hint?` Its hint to the detectives: “${esc(e.hint)}”`:""))}
    else if(/^No better guess/.test(e.text)){lit("conductor","Stopped the search");tell(`<strong>Conductor</strong> stopped the search: no detective improved on the best guess for two rounds.`)}
    else if(/^No duel|^No attacker produced/.test(e.text)){
      lit("conductor","No stress test completed");
      tell("<strong>Conductor</strong> could not stress-test this version of the rule.",esc(e.text))}}
  if(e.kind==="history"){S.total=e.total;S.flagged=e.flagged;S.amount=e.amount;lit("explorer",`Found ${e.total.toLocaleString()}`,true);wire("explorer","records");
    tell(`<strong>Explorer</strong> found ${e.flagged} flagged payments among ${e.total.toLocaleString()} ${preview?"simulated":"Harbourline"} records.`)}
  if(e.kind==="selftest"){lit("scoring","Set the comparison baseline");wire("scoring","records");
    tell(`<strong>Demo baseline</strong> assumes all ${S.flagged} flagged payments would go through without an investigation hold.`)}
  if(d&&e.kind==="guess"){appear("detectives");S.guesses[d]={d,round:S.round,why:e.why||e.text,condition:e.condition};pip("detectives",d-1,"ok")}
  if(d&&["late","rejected","repeat"].includes(e.kind)){pip("detectives",d-1,"out");
    S.rows.push({round:S.round,d,why:{late:"Too slow, left out of this round",rejected:"No usable reply",repeat:"Repeated an earlier guess, skipped"}[e.kind],stopped:null});guesses()}
  if(e.kind==="score"){
    const k=+(e.by.match(/\d/)||[])[0],g=S.guesses[k];if(!g)return;
    lit("scoring",`Checked Detective ${k}'s guess`);wire("detectives","scoring");wire("scoring","records");
    recordScore(g,e);
  }
  // The backend includes scores on a combine event only when the pair wins.
  if(e.kind==="combine"&&e.stopped>0){
    recordScore({why:`Best of ${e.tested} pairs tested`},e);
    tell("<strong>Scoring code</strong> found a stronger combination.",esc(e.text));
  }
  if(e.kind==="rule"&&e.repaired){
    S.roundWon=0;S.repaired=true;S.roundCases=0;
    lit("fixer","Revised the rule",true);wire("attackers","fixer");
    tell("<strong>Fixer</strong> revised the rule after the failed test.",esc(e.text.replace(/^Repaired the rule: /,"")))}
  else if(e.kind==="rule"&&e.code){S.rule=e.text;guesses();lit("fixer","Wrote the rule",true);wire("conductor","fixer");tell(`<strong>Fixer</strong> turned the best guess into a rule.`,esc(e.text))}
  else if(e.kind==="rule"){lit("fixer","Could not repair it");tell(`<strong>Fixer</strong> could not repair the rule.`,esc(e.text))}
  const dr=e.agent==="conductor"&&e.text.match(/^Duel round (\d+): (\d+) attackers design/);
  if(dr){S.duel=+dr[1];S.roundWon=0;S.roundCases=0;appear("attackers");lit("conductor",`Asked the attackers, round ${dr[1]}`);wire("conductor","attackers");for(let i=0;i<5;i++)pip("attackers",i,"think");$("st-attackers").textContent="Designing attacks";
    const li=tell(`<strong>Attackers against the rule</strong>, round ${S.duel}${S.duel>1?", after the repair":""}`,"");
    li.querySelector(".sub").innerHTML=`<div class="duel">${[1,2,3,4,5].map(i=>`<div class="drow" id="du-${S.duel}-${i}"><i></i><span>Attacker ${i} is designing a case</span><b></b></div>`).join("")}</div><div style="margin-top:6px">Test cases run on a copy of the fictional claims data.</div>`}
  const de=e.agent==="conductor"&&e.text.match(/^Duel round (\d+): (\d+) of/);
  if(de){lit("conductor",+de[2]?"Sent the rule back to the fixer":"Finished this round");if(+de[2])wire("conductor","fixer");
    tell(+de[2]?`<strong>Conductor</strong> sent the rule back to the fixer after ${de[2]} ${+de[2]===1?"attacker":"attackers"} found errors.`:
      `<strong>Conductor</strong> recorded no failures in the ${S.roundCases} cases tested this round.`)}
  const at=+(e.agent.match(/^attacker (\d)/)||[])[1];
  if(at&&e.kind!=="attack"){pip("attackers",at-1,"out");const row=$(`du-${S.duel}-${at}`);if(row){row.className="drow none";row.querySelector("span").textContent=`Attacker ${at} had no case this round`}}
  if(e.kind==="attack"&&at){appear("attackers");pip("attackers",at-1,e.won?"won":"best");
    S.roundCases+=e.cases||1;
    // The event describes one example per attacker, even if it tried several cases.
    const outcome=!e.won?"Rule held":e.should_hold===false?"False hold":e.should_hold===true?"Missed hold":"Rule failed";
    if(e.won){
      S.roundWon++;
      if(S.roundWon===1)S.failedExample=[outcome,e.story].filter(Boolean).join(" — ");
    }
    lit("attackers",S.roundWon?`${S.roundWon} beat the rule this round`:"The rule is holding",!S.roundWon);wire("attackers","scoring");
    const row=$(`du-${S.duel}-${at}`);if(row){row.className="drow "+(e.won?"lost":"held");row.querySelector("span").textContent=cap((e.story||"a new case").replace(/\.$/,""));row.querySelector("b").textContent=outcome}}
  if(e.kind==="written" && !e.via){
    S.written = null;
    lit("reader","Handbook unavailable",true);
    tell("<strong>Reader</strong> could not verify the handbook.",esc(e.text));
    return;
  }
  if(e.kind==="written"){S.written=e;appear("reader");lit("reader",e.same?.length?"Verified a passage":"No verified match",true);wire("conductor","reader");
    tell(`<strong>Reader</strong> checked the handbook.`,`${esc(e.via)}${e.chars?" · "+e.chars.toLocaleString()+" characters":""}<br>${esc(summary)}`)}
  if(e.kind==="backtest"){
    const counts = [e.stopped, e.flagged, e.wrongly_blocked, e.normal];
    if (counts.every(Number.isFinite)) {
      S.bt = {stopped: String(e.stopped), flagged: String(e.flagged),
              wrong: e.wrongly_blocked.toLocaleString("en-GB"), normal: e.normal.toLocaleString("en-GB")};
    } else {
      // Accept events from older deployments until both branches have merged.
      const m = e.text.match(/stopped (\d+) of (\d+).*wrongly blocked ([\d,]+) of ([\d,]+)/);
      S.bt = m ? {stopped:m[1], flagged:m[2], wrong:m[3], normal:m[4]} : null;
    }
    lit("scoring","Tested the final rule",true);wire("scoring","records");
    const b = S.bt;
    if (b) tell(`<strong>Scoring code</strong> checked the final rule. It would have held <strong>${b.stopped} of ${b.flagged}</strong> flagged records and <strong>${b.wrong}</strong> of <strong>${b.normal}</strong> normal ones.`);
    else tell("<strong>Backtest totals unavailable.</strong>",esc(e.text));
  }
  if(e.kind==="question"){
    // A new round need not have replayed the earlier failures. Only the backend knows.
    S.unresolved=Number.isInteger(e.attacker_wins)&&e.attacker_wins>=0?e.attacker_wins:null;
    S.duelVerified=e.duel_verified===true&&S.unresolved===0;
    S.voiceContext=e.voice_context;
    S.question=e.text;S.plain=e.plain;S.ifYes=e.if_yes;S.ifNo=e.if_no;lit("questioner","Waiting for your answer");wire("conductor","questioner");wire("questioner","expert");
    tell(`<strong>Questioner</strong> is asking you whether to switch the rule on.`);decision()}
}
// Match orchestra.balance and its tie-break, including across rounds.
function recordScore(guess,e){
  const caught=e.stopped/Math.max(e.stopped+e.missed,1);
  const right=e.stopped/Math.max(e.stopped+e.wrongly_blocked,1);
  const f=caught+right?2*caught*right/(caught+right):0;
  const row={...guess,stopped:e.stopped,wrong:e.wrongly_blocked,f};
  S.rows.push(row);
  if(row.stopped>0&&(!S.best||f>S.best.f||(f===S.best.f&&row.wrong<S.best.wrong)))S.best=row;
  guesses();
  const best=S.best;
  const leader=best?.d?`Detective ${best.d}`:"Combined guess";
  $("st-detectives").textContent=best?`Best guess: ${leader}`:"No matches yet";
  if(!best){
    if(S.roundLi)S.roundLi.querySelector(".sub").textContent="No flagged records caught so far.";
    return;
  }
  for(const p of $("pips-detectives").children)if(p.classList.contains("best"))p.className="ok";
  if(best.d)pip("detectives",best.d-1,"best");
  if(S.roundLi)S.roundLi.querySelector(".sub").innerHTML=`${leader} leads with “${esc(cap(best.why).replace(/\.$/,""))}”. It catches <strong>${best.stopped} of ${S.flagged}</strong> flagged records and wrongly holds <strong>${best.wrong.toLocaleString()}</strong> normal ones.`;
}
function guesses(){
  $("guessRows").innerHTML=S.rows.map(g=>{
    const v=g.stopped===null?"Not tested":g===S.best?(S.rule?"Chosen":"Leading"):g.stopped===0?"Caught nothing":"Scored";
    const label=g.d?`Detective ${g.d}${g.round>1?" (round "+g.round+")":""}`:"Combined guess";
    return `<tr><td>${label}</td><td>${esc(cap(g.why))}</td><td class="num">${g.stopped===null?"":g.stopped+" of "+S.flagged}</td><td class="num">${g.stopped===null?"":g.wrong.toLocaleString()}</td><td style="font-weight:500" class="${v==="Chosen"?"good":""}">${v}</td></tr>`}).join("")}
let Q=[],live=false,checkModel=null;
function offerRetry(){
  const {walkthrough,approval}=S;
  const canUseScript=checkModel==="live"&&!preview;
  watching=false;
  status(false,"Check stopped");
  if(walkthrough!==learned)return;
  if(approval||walkthrough?.directSample){
    $("storyAsk").innerHTML=`<div role="alert" class="note warn">${esc(S.stopReason||"The check ended without a decision. No queue work started.")}</div>
      <div class="actions"><button id="teachAnother">Teach another job</button></div>`;
    $("teachAnother").onclick=teachAgain;
    return;
  }
  if(!$("runBtn"))return;
  $("runBtn").disabled=false;
  $("storyAsk").innerHTML=`<div role="status" class="note warn">${esc(S.stopReason||"The check ended without a rule to review.")}</div>
    <div class="actions"><button class="primary" id="retryCheck">Retry check</button>
    ${canUseScript?'<button id="scriptedCheck">Retry with scripted replies</button>':""}</div>`;
  globalThis.deskMotion?.enter($("storyAsk"));
  const retry=scripted=>walkthrough===learned ? startRun({scripted}) : go(learned?"learned":"teach");
  $("retryCheck").onclick=()=>retry(checkModel==="scripted");
  if(canUseScript)$("scriptedCheck").onclick=()=>retry(true);
}
async function poll(){
  if(!watching)return;
  const offset=seen, requestedRun=run;
  try{
    const r=await getJSON("/api/board?since="+offset);
    // Another tab can start a new check or answer while this call is open.
    if(requestedRun===run && (r.run!==run || r.answer)) globalThis.OrkestraClarification?.close();
    if(!watching||r.run!==run||offset!==seen)return;
    updateRunMode(r);
    if(r.entries.length){Q.push(...r.entries);seen+=r.entries.length}
    live=r.running;
  }catch{
    if(watching&&live)status(true,"Reconnecting to the check…");
  }
}
setInterval(()=>{
  if(Q.length){apply(Q.shift());if(Q.length||live)status(true,"Agents running")}
  else if(!live&&watching){
    if(!S.question)offerRetry();
    else status(false,!S.answered?"Waiting for your answer":"Agents finished");
    document.querySelectorAll(".pips i.think").forEach(p=>p.className="out")
  }
},900);
setInterval(poll,600);addEventListener("resize",wires);document.fonts&&document.fonts.ready.then(wires);
