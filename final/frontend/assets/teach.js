/* A capture or upload stays local until Analyse. Only recognised Harbourline clips start the saved check. */
let clip=null,walkthroughRevision=0;
function note(html,warn){
  $("teachNote").innerHTML=html?`<div class="note${warn?" warn":""}">${html}</div>`:"";
}

function clearWalkthrough(){
  walkthroughRevision++;
  releaseStepFrames();
  if(typeof clearCheck==="function")clearCheck();
  // Don't let navigation revive the last walkthrough while this one is being reviewed.
  for(const page of ["learned","check","work"]){
    reached.delete(page);
    document.querySelector(`.side a[data-page="${page}"]`)?.classList.remove("reached");
  }
  globalThis.activityView?.stop();
  learned=null;
  window.jobName="";
  $("crumb").textContent="Show the job";
  $("learnedBody").replaceChildren();
  $("reviewInstructions").hidden=false;
  renderMode(configuredMode);
}

function beginClip(){
  clearWalkthrough();
  $("captureSetup").hidden=true;
  note("");
  clip={tracks:[],chunks:[],cancel:new AbortController()};
  return clip;
}

function stopCapture(c){
  if(c.stopped)return;
  c.stopped=true;
  clearInterval(c.timer);
  try{
    if(c.recorder?.state==="recording")c.recorder.stop();
  }catch{
    captureFailed(c,"Could not finish this recording. Please try again.");
  }finally{
    for(const track of c.tracks)track.stop();
    $("recbar").classList.remove("on");
  }
}

function discardClip(){
  const old=clip;
  clip=null;
  if(!old)return;
  globalThis.activityView?.stop();
  old.cancel.abort();
  stopCapture(old);
  if(old.url){
    const player=$("clipPlayer");
    player.pause();
    player.removeAttribute("src");
    player.load();
    URL.revokeObjectURL(old.url);
  }
  $("clipReview").hidden=true;
  $("captureSetup").hidden=false;
  $("teachActions").style.display="flex";
  note("");
}

function captureFailed(c,message){
  if(clip!==c)return;
  discardClip();
  note(message,true);
}

async function recordScreen(){
  if(clip||preview)return;
  if(!navigator.mediaDevices?.getDisplayMedia||!window.MediaRecorder){
    note("This browser cannot record the screen. Use a desktop browser with screen sharing or upload a video.",true);
    return;
  }
  const c=beginClip();
  note("Choose a screen or tab to share.");
  try{
    const display=await navigator.mediaDevices.getDisplayMedia({video:{frameRate:15},audio:false});
    if(clip!==c){display.getTracks().forEach(t=>t.stop());return}
    c.tracks=display.getTracks();
    const screen=display.getVideoTracks()[0];
    if(screen?.readyState!=="live")throw Error();
    screen.onended=()=>{
      if(clip!==c)return;
      if(c.recorder)stopCapture(c);
      else captureFailed(c,"Screen sharing ended before recording started. Try again.");
    };
    if($("recordMic").checked){
      note("Allow microphone access to include your narration.");
      try{
        const mic=await navigator.mediaDevices.getUserMedia({audio:true,video:false});
        if(clip!==c){mic.getTracks().forEach(t=>t.stop());return}
        c.tracks.push(...mic.getTracks());
        c.mic=mic.getAudioTracks()[0];
      }catch{
        // Permission is optional. The recording bar and review identify silent clips.
      }
    }
    if(screen.readyState!=="live")throw Error();
    const recorder=new MediaRecorder(new MediaStream(c.tracks));
    c.recorder=recorder;
    recorder.ondataavailable=e=>{if(clip===c&&e.data.size)c.chunks.push(e.data)};
    recorder.onerror=()=>captureFailed(c,"The recording failed. Record again or upload a video.");
    recorder.onstop=()=>{
      if(clip!==c)return;
      stopCapture(c);
      const video=new Blob(c.chunks,{type:recorder.mimeType||c.chunks[0]?.type});
      c.chunks=[];
      reviewClip(c,video);
    };
    recorder.start();
    const start=Date.now();
    const tick=()=>{
      const seconds=Math.floor((Date.now()-start)/1000);
      $("recText").textContent=`Recording · ${seconds}s · ${c.mic?.readyState==="live"?"Microphone on":"Screen only"}`;
      if(seconds>=600)stopCapture(c);
    };
    tick();
    c.timer=setInterval(tick,500);
    $("recbar").classList.add("on");
    note($("recordMic").checked&&!c.mic?"Microphone unavailable. Recording the screen only.":"",true);
  }catch{
    captureFailed(c,"Recording could not start. Check screen sharing permission and try again, or upload a video.");
  }
}

function mediaReady(video,event,signal){
  return new Promise((resolve,reject)=>{
    const timer=setTimeout(fail,15000);
    function done(){
      clearTimeout(timer);
      video.removeEventListener(event,ok);
      video.removeEventListener("error",fail);
      signal.removeEventListener("abort",fail);
    }
    function ok(){done();resolve()}
    function fail(){done();reject(Error("Video unavailable"))}
    video.addEventListener(event,ok);
    video.addEventListener("error",fail);
    signal.addEventListener("abort",fail);
  });
}

async function seek(video,time,signal){
  if(video.currentTime===time&&video.readyState>=2)return;
  const ready=mediaReady(video,"seeked",signal);
  video.currentTime=time;
  await ready;
}

async function reviewClip(c,video){
  if(!video.size)return captureFailed(c,"Nothing was recorded. Try a longer recording or choose another video.");
  const player=$("clipPlayer");
  note("Preparing your local preview…");
  try{
    c.video=video;
    c.url=URL.createObjectURL(video);
    player.src=c.url;
    await mediaReady(player,"loadeddata",c.cancel.signal);
    if(clip!==c)return;
    // Browser-recorded WebM can omit the duration. Seek to the end to build a timeline.
    if(!Number.isFinite(player.duration)){
      await seek(player,1e7,c.cancel.signal);
      if(clip!==c)return;
      await seek(player,0,c.cancel.signal);
    }
    if(!player.videoWidth||!Number.isFinite(player.duration)||player.duration<=0)throw Error();
    if(clip!==c)return;
    c.duration=player.duration;
    const sound=c.recorder?(c.mic?"Microphone included.":"Screen only."):"Uploaded video.";
    const limit=player.duration>600?" Only the first 10 minutes will be analysed.":"";
    $("clipInfo").textContent=`${sound} Review locally before sending selected frames and any audio for analysis.${limit}`.trim();
    $("clipReview").hidden=false;
    $("analyseClip").disabled=false;
    $("analyseClip").textContent="Analyse recording";
    note("");
    $("clipReview").scrollIntoView({block:"center"});
  }catch{
    captureFailed(c,"This clip could not be played. Record again or upload a playable MP4 or WebM video.");
  }
}

$("recBtn").onclick=recordScreen;
$("doneBtn").onclick=()=>{if(clip?.recorder)stopCapture(clip)};
$("discardClip").onclick=discardClip;
$("retakeClip").onclick=()=>{discardClip();recordScreen()};
$("savedBtn").onclick=()=>$("upFile").click();
$("upFile").onchange=e=>{
  const file=e.target.files[0];
  e.target.value="";
  if(file&&!clip&&!preview)reviewClip(beginClip(),file);
};
window.addEventListener?.("pagehide",()=>{
  discardClip();
  releaseStepFrames();
});

// Sample a separate decoder so a seek in the player cannot change the evidence.
async function readFrames(c){
  const video=document.createElement("video");
  video.muted=true;
  video.preload="auto";
  video.src=c.url;
  try{
    await mediaReady(video,"loadeddata",c.cancel.signal);
    return await sampleFrames(video,c);
  }finally{
    video.removeAttribute("src");
    video.load();
  }
}

async function sampleFrames(video,c){
  const canvas=document.createElement("canvas"),small=document.createElement("canvas");
  canvas.width=Math.min(1100,video.videoWidth);
  canvas.height=Math.max(1,Math.round(video.videoHeight*canvas.width/video.videoWidth));
  small.width=32;small.height=18;
  const ctx=canvas.getContext("2d"),thumb=small.getContext("2d",{willReadFrequently:true});
  const duration=Math.min(c.duration,600),count=Math.min(150,Math.ceil(duration*1.5));
  let last="",frames=[];
  for(let i=0;i<count;i++){
    const timestamp_ms=Math.floor((i+.5)*duration*1000/count);
    await seek(video,timestamp_ms/1000,c.cancel.signal);
    if(clip!==c)throw Error();
    thumb.drawImage(video,0,0,32,18);
    const pixels=thumb.getImageData(0,0,32,18).data;
    let signature="";
    for(let j=0;j<pixels.length;j+=4){
      signature+=String.fromCharCode((pixels[j]>>4)*256+(pixels[j+1]>>4)*16+(pixels[j+2]>>4));
    }
    if(signature!==last){
      last=signature;
      ctx.drawImage(video,0,0,canvas.width,canvas.height);
      frames.push({jpeg:canvas.toDataURL("image/jpeg",.7),timestamp_ms});
    }
  }
  if(!frames.length)throw Error();
  return frames.length<=12?frames:Array.from({length:12},(_,i)=>frames[Math.round(i*(frames.length-1)/11)]);
}

// The existing recording API expects mono 16 kHz PCM wrapped in a WAV file.
async function wavFrom(bytes){
  const AC=window.AudioContext||window.webkitAudioContext;
  const ctx=new AC();
  let buf;
  try{buf=await ctx.decodeAudioData(bytes)}
  finally{await ctx.close()}
  const n=Math.min(Math.floor(buf.duration*16000),16000*600);
  if(n<8000)return "";
  const off=new OfflineAudioContext(1,n,16000),src=off.createBufferSource();
  src.buffer=buf;src.connect(off.destination);src.start();
  const pcm=(await off.startRendering()).getChannelData(0);
  const wav=new DataView(new ArrayBuffer(44+pcm.length*2));
  const w=(o,t)=>{for(let i=0;i<t.length;i++)wav.setUint8(o+i,t.charCodeAt(i))};
  w(0,"RIFF");wav.setUint32(4,36+pcm.length*2,true);w(8,"WAVEfmt ");
  wav.setUint32(16,16,true);wav.setUint16(20,1,true);wav.setUint16(22,1,true);
  wav.setUint32(24,16000,true);wav.setUint32(28,32000,true);
  wav.setUint16(32,2,true);wav.setUint16(34,16,true);w(36,"data");wav.setUint32(40,pcm.length*2,true);
  for(let i=0;i<pcm.length;i++)wav.setInt16(44+i*2,Math.max(-1,Math.min(1,pcm[i]))*32767,true);
  const data=new Uint8Array(wav.buffer);
  let bin="";
  for(let i=0;i<data.length;i+=32768)bin+=String.fromCharCode(...data.subarray(i,i+32768));
  return btoa(bin);
}

$("analyseClip").onclick=async()=>{
  const c=clip,button=$("analyseClip");
  if(!c?.video||button.disabled)return;
  button.disabled=true;
  const player=$("clipPlayer");
  player.pause();
  note("Reading your clip…");
  try{
    const samples=await readFrames(c);
    const frames=samples.map(frame=>frame.jpeg);
    const frame_timestamps_ms=samples.map(frame=>frame.timestamp_ms);
    if(clip!==c)return;
    let audio="";
    if(c.mic||!c.recorder)audio=await c.video.arrayBuffer().then(wavFrom).catch(()=>"");
    if(clip!==c)return;
    note(`Analysing ${frames.length} screens${audio?" with audio":" without audio"}…`);
    await loadWalkthrough({frames,frame_timestamps_ms,audio,narration:"",origin:c.recorder?"recording":"upload"},c);
  }catch{
    if(clip===c)note("Could not read this clip. Try again or record a new walkthrough.",true);
  }finally{
    if(clip===c){button.disabled=false;button.textContent="Retry analysis"}
  }
};

window.sample=()=>{
  if(clip||$("sampleBtn").disabled)return;
  clearWalkthrough();
  $("sampleBtn").disabled=true;
  return loadWalkthrough().finally(()=>{$("sampleBtn").disabled=false});
};

async function loadWalkthrough(recording,owner){
  const revision=walkthroughRevision;
  $("teachActions").style.display="none";
  if(!recording)note("Loading the sample walkthrough…");
  const retry=recording?"The recording could not be sent.":"The sample could not be loaded.";
  if(recording)globalThis.activityView?.navigate("analysis");
  const r=await post(recording?"/api/recording":"/api/saved-recording",recording).catch(()=>null);
  if(revision!==walkthroughRevision||owner&&owner!==clip)return;
  if(recording)globalThis.activityView?.stop();
  $("teachActions").style.display="flex";
  if(!r?.ok)return note(esc(r?.error||retry+" Check the connection and try again."),true);
  const steps=r.learned?.steps;
  if(!Array.isArray(steps)||!steps.length||!steps.every(step=>typeof step==="string"&&step.trim())){
    return note(recording?"No steps were found. Retry analysis or record again.":"The sample has no steps. Try loading it again.",true);
  }
  if(recording && (r.learned.origin==="sample" || (r.learned.origin && r.learned.origin!==recording.origin))){
    return note("The result did not match this clip. Please retry analysis.",true);
  }
  const video=owner?.video;
  if(owner)discardClip();
  const {origin,target,demo_target,walkthrough_id}=r.learned;
  if(!preview&&recording&&origin===recording.origin&&["upload","recording"].includes(origin)&&
     (demo_target==="harbourline_claims"||target==="harbourline_claims")&&walkthrough_id){
    return startSavedCheck(r.learned);
  }
  show(r.learned,recording ? recording.origin||"recording" : "sample");
  if(video)loadStepFrames(video,recording.frame_timestamps_ms,r.learned);
}

function startSavedCheck(source,explicit=false){
  if(explicit){
    if(learned!==source)return;
    clearWalkthrough();
  }
  learned={origin:"sample",walkthrough_id:source.walkthrough_id};
  window.jobName=$("crumb").textContent="Harbourline claims check";
  return startRun({saved:true,explicit});
}

function offerSavedCheck(source){
  if(preview||!source?.walkthrough_id||!["upload","recording"].includes(source.origin))return;
  const actions=$("learnedActions");
  actions.insertAdjacentHTML("beforeend",`
    <p class="sublabel" id="savedScope" style="width:100%">The saved example uses its own steps and resets the fictional queue. You start payments separately.</p>
    <button id="savedCheck" class="primary" aria-describedby="savedScope">Run saved Harbourline example</button>`);
  $("savedCheck").onclick=()=>startSavedCheck(source,true);
}

function approvedActions(sample,approval){
  const actions=$("learnedActions");
  if(sample){
    actions.innerHTML=`<div class="banner yes" style="width:100%">Steps approved.</div>
      <button class="primary big" id="runBtn">Run Orkestra</button>
      <span>Test the built-in claims workflow on the fictional Harbourline desk.</span>`;
    $("runBtn").onclick=startRun;
    return;
  }
  actions.innerHTML=approval
    ? '<button id="viewCheck">View agent check</button>'
    : '<div class="banner yes">Steps approved for reference. No run started.</div><button id="teachAnother">Teach another job</button>';
  if(!approval){
    $("teachAnother").onclick=teachAgain;
    offerSavedCheck(learned);
    return;
  }
  $("viewCheck").onclick=()=>go("check");
  return startRun({approval});
}

function show(l,origin){
  learned=l;
  note("");
  const sample=origin==="sample";
  const target=!preview&&!sample&&l.target==="harbourline_claims"&&
    ["recording","upload"].includes(l.origin)&&l.origin===origin&&Boolean(l.walkthrough_id);
  const label=sample?"Built-in Harbourline claims sample":origin==="upload"?"Your uploaded video":"Your screen recording";
  $("learnedBody").classList?.toggle("reviewOnly",!sample&&!target);
  renderMode(!sample && l.watched_by ? "recording" : configuredMode);
  const never=l.visible_but_never_opened||[];
  window.jobName=cap(l.job||"The job");
  $("crumb").textContent=window.jobName;
  $("learnedBody").innerHTML=`<p class="stepOrigin">${label} · ${sample?"Prewritten steps and narration · No video":"Steps inferred from this clip"}</p>
    <h2>${esc(window.jobName)}</h2>
    ${sample?"":`<p id="runScope" class="runScope">${target
      ? "<strong>Harbourline claims desk</strong> Approval resets the fictional queue and starts the agent check. You decide on the hold and start payments separately."
      : "Review only. Orkestra can run steps from the fictional Harbourline claims desk. This clip could not be matched to that desk."}</p>`}
    <div class="stepTools"><span id="stepCount" role="status"></span><button id="addStep">+ Add step</button></div>
    <ol class="steps" id="stepList"></ol>`
    +(l.transcribed_by && l.narration ? `<details class="transcript"><summary>Transcript · ${esc(l.transcribed_by)}</summary><p>${esc(l.narration)}</p></details>` : "")
    +((l.rules_said||[]).length?`<div class="rule"><b>${sample?"Rules from the sample narration":"Rules from your narration"}</b>${l.rules_said.map(x=>`<p>${esc(x)}</p>`).join("")}</div>`:"")
    +(never.length?`<p class="sublabel">On screen, but you never opened</p><div class="chips">${never.map(x=>`<span>${esc(x)}</span>`).join("")}</div>`:"")
    +(!sample && l.source?`<p class="sublabel">Analysed from ${esc(l.source)}.</p>`:"")
    +`<p id="editSummary" class="sublabel" role="status"></p>
     <div class="rulelink"><label for="rulesUrl">Written rules for this job, if you have any</label><input id="rulesUrl" type="url" placeholder="Paste a link to the handbook or procedure document (optional)"><small>Orkestra reads it and checks it against what it finds in your history. Leave it empty if nothing is written down.</small></div>
     <details class="regulations"><summary>Regulations for claims payments · optional</summary>
       <p>Search public sources for UK claims rules. Public searches use only the jurisdiction. Review dates, scope and exceptions before relying on a passage. Results do not change this workflow.</p>
       <div class="actions"><label for="jurisdiction">Jurisdiction</label>
         <select id="jurisdiction"><option value="">Choose a jurisdiction</option><option value="GB">United Kingdom</option></select>
         <button type="button" id="findRegulations" disabled>Find regulations</button>
       </div>
       <div id="regulationResults" role="status"></div>
     </details>
     <div class="actions" id="learnedActions"><button class="primary" id="okBtn"${sample?"":' aria-describedby="runScope"'}>${target?"Approve and run on Harbourline":"Approve selected steps"}</button><button id="againBtn">${preview?"Back to sample":"Record again"}</button></div><div id="runNote" role="alert"></div>`;
  setupRegulations(l.walkthrough_id);
  $("againBtn").onclick=teachAgain;
  if(!sample&&!target)offerSavedCheck(l);
  reviewSteps(l,sample,target);
  go("learned");
}

function teachAgain(){
  clearWalkthrough();
  go("teach");
}

// The review owns only local image URLs. Never keep media in learned or the confirmation.
let stepFrames=null;
function releaseStepFrames(){
  if(!stepFrames)return;
  stepFrames.cancel.abort();
  for(const url of stepFrames.urls.values())URL.revokeObjectURL(url);
  for(const index of stepFrames.times.keys()){
    const slot=$("stepFrame"+index);
    if(slot)slot.textContent="Screenshot unavailable";
  }
  stepFrames=null;
}

function displayFrame(slot,url,ms){
  const time=Math.floor(ms/60000)+":"+((ms%60000)/1000).toFixed(3).padStart(6,"0");
  const image=document.createElement("img");
  image.alt="Walkthrough at "+time;
  image.src=url;
  const caption=document.createElement("span");
  caption.textContent=time;
  slot.replaceChildren(image,caption);
}

async function loadStepFrames(video,offsets,l){
  const details=l.step_details;
  if(!Array.isArray(details)||details.length!==l.steps.length||!Array.isArray(offsets))return;
  const times=new Map();
  details.forEach((detail,i)=>{
    const ms=detail?.timestamp_ms;
    if(detail?.text===l.steps[i]&&Number.isSafeInteger(ms)&&ms>=0&&offsets.includes(ms)){
      times.set(i,ms);
      $("stepFrame"+i).textContent="Loading screenshot…";
    }
  });
  if(!times.size)return;
  const state=stepFrames={times,urls:new Map(),loading:true,cancel:new AbortController()};
  const {signal}=state.cancel;
  try{
    if(!window.OrkestraStepFrames)await import("/assets/step-frames.js");
    if(signal.aborted)return;
    await Promise.all([...times].map(async ([index,ms])=>{
      const image=await window.OrkestraStepFrames.capture(video,ms,{signal}).catch(()=>null);
      if(signal.aborted)return;
      const slot=$("stepFrame"+index);
      if(!slot)return; // Excluded during capture.
      if(!image)return;
      const url=URL.createObjectURL(image);
      state.urls.set(index,url);
      displayFrame(slot,url,ms);
    }));
  }catch{
    // A decoder or asset failure must never block editing and approval.
  }finally{
    state.loading=false;
    if(!signal.aborted)for(const index of times.keys()){
      const slot=$("stepFrame"+index);
      if(slot&&!state.urls.has(index))slot.textContent="Screenshot unavailable";
    }
  }
}

function reviewSteps(l,sample,target){
  const list=$("stepList"),approve=$("okBtn"),add=$("addStep");
  // Keep each original index attached to its own card, even for identical actions.
  let cards=l.steps.map((text,index)=>({text,index,included:true}));
  let saving=false,confirmed=false;
  const selected=()=>cards.filter(card=>card.included);
  const valid=card=>/[\p{L}\p{N}]/u.test(card.text);
  function update(){
    const picked=selected();
    const invalid=picked.some(card=>!valid(card));
    approve.disabled=saving||!picked.length||invalid;
    $("stepCount").textContent=confirmed?`${cards.length} approved`:
      `${picked.length} of ${cards.length} selected`+(!picked.length?" · Select at least one step.":invalid?" · Enter text for each selected step.":"");
    const changes=cards.flatMap((card,i)=>card.included&&card.text.trim()!==l.steps[card.index]?[i+1]:[]);
    $("editSummary").textContent=changes.length?"Edited by you · "+(changes.length===1?"step ":"steps ")+changes.join(", "):"";
  }

  function move(i,delta){
    const target=i+delta;
    [cards[i],cards[target]]=[cards[target],cards[i]];
    render();
    const button=$((delta<0?"earlier":"later")+target);
    (button.disabled?$("stepText"+target):button).focus();
  }

  function render(){
    list.innerHTML=cards.map((card,i)=>`
      <li class="stepCard${card.included?"":" excluded"}">
        <div class="stepHead">
          ${confirmed?`Step ${i+1}`:`<label><input type="checkbox" id="include${i}" ${card.included?"checked":""} aria-label="Include step ${i+1}">Step ${i+1}</label>
          <button id="earlier${i}" aria-label="Move step ${i+1} earlier" title="Move earlier" ${i===0?"disabled":""}>↑</button>
          <button id="later${i}" aria-label="Move step ${i+1} later" title="Move later" ${i===cards.length-1?"disabled":""}>↓</button>`}
        </div>
        ${sample?"":card.index===null?`<div class="stepFrame">Added by you · No screenshot</div>`:
          `<div class="stepFrame" id="stepFrame${card.index}">${stepFrames?.times.has(card.index)?(stepFrames.loading?"Loading screenshot…":"Screenshot unavailable"):"No matching timestamp"}</div>`}
        ${confirmed?`<p>${esc(card.text)}</p>`:`<textarea id="stepText${i}" aria-label="Step ${i+1} description" rows="3" placeholder="Describe this step"></textarea>`}
      </li>`).join("");
    if(stepFrames)for(const [index,url] of stepFrames.urls){
      const slot=$("stepFrame"+index);
      if(slot)displayFrame(slot,url,stepFrames.times.get(index));
      else{
        URL.revokeObjectURL(url);
        stepFrames.urls.delete(index);
      }
    }
    if(!confirmed)cards.forEach((card,i)=>{
      const field=$("stepText"+i),box=$("include"+i);
      field.value=card.text;
      field.oninput=()=>{card.text=field.value;update()};
      box.onchange=()=>{
        card.included=box.checked;
        box.closest("li").classList.toggle("excluded",!card.included);
        update();
      };
      $("earlier"+i).onclick=()=>move(i,-1);
      $("later"+i).onclick=()=>move(i,1);
    });
    update();
  }

  add.onclick=()=>{
    cards.push({text:"",index:null,included:true});
    render();
    $("stepText"+(cards.length-1)).focus();
  };
  function warn(message){
    $("runNote").innerHTML=`<div class="note warn">${esc(message)}</div>`;
    $("runNote").scrollIntoView?.({block:"center"});
  }
  approve.onclick=async()=>{
    if(saving||confirmed||learned!==l)return;
    const picked=selected();
    if(!picked.length||!picked.every(valid))return;
    const steps=picked.map(card=>card.text.trim());
    const step_indices=picked.map(card=>card.index);
    $("runNote").innerHTML="";
    saving=approve.disabled=$("againBtn").disabled=add.disabled=list.inert=true;
    if($("savedCheck"))$("savedCheck").disabled=true;
    const r=await post("/api/confirm-steps",{steps,step_indices,learned:{walkthrough_id:l.walkthrough_id}}).catch(()=>null);
    if(learned!==l)return;
    saving=$("againBtn").disabled=add.disabled=list.inert=false;
    if($("savedCheck"))$("savedCheck").disabled=false;
    if(!r?.ok||!Array.isArray(r.steps)||r.steps.length!==steps.length||steps.some((text,i)=>text!==r.steps[i])){
      update();
      return warn(r?.error||"Could not confirm the steps. Check your connection and try again.");
    }
    let approval;
    if(target){
      if(r.execution?.supported!==true||r.execution.adapter!=="harbourline_claims"){
        update();
        // The planner numbers the selected sequence. The editor also shows unchecked cards.
        const reason=r.execution?.reason||"The desk could not match these steps.";
        const message=reason.replace(/\bstep (\d+)\b/gi,(label,n)=>{
          const card=cards.indexOf(picked[n-1]);
          return card>=0&&card+1!==Number(n)?label+" (card "+(card+1)+")":label;
        });
        return warn(message+" Review the selected steps and try again.");
      }
      if(r.walkthrough_id!==l.walkthrough_id||typeof r.approval_id!=="string"||!r.approval_id.trim()){
        update();
        return warn("Could not verify this approval. No run started. Reload the walkthrough and try again.");
      }
      approval={walkthrough_id:l.walkthrough_id,approval_id:r.approval_id,
        adapter:r.execution.adapter,approved_steps:steps.slice()};
    }
    confirmed=true;
    add.remove();
    $("reviewInstructions").hidden=true;
    cards=picked;
    cards.forEach((card,i)=>card.text=steps[i]);
    render();
    l.steps=steps;
    l.step_details=cards.map(({text,index})=>{
      const ms=stepFrames?.times.get(index);
      return ms===undefined?{text}:{text,timestamp_ms:ms};
    });
    return approvedActions(sample,approval);
  };
  render();
}

// The API checks the complete provision against the official page. A second
// site can only be linked as a copy of that exact passage, never as authority.
function publicCopyURL(source,official){
  const value=source?.url;
  if(source?.provenance!=="secondary" || source.title!=="Copy of "+official.title || source.quote!==official.quote ||
     typeof value!=="string" || value.length>2048 || /[\\\s\x00-\x1f\x7f]/.test(value))return null;
  const authority=value.match(/^https:\/\/([a-zA-Z0-9.-]+)(?::443)?(?:[/?]|$)/);
  if(!authority)return null;
  const host=authority[1].toLowerCase(),labels=host.split("."),suffix=labels.at(-1);
  if(host.length>253 || labels.length<2 || !/^(?:[a-z]{2,63}|xn--[a-z0-9-]+)$/.test(suffix) ||
     labels.some(label=>!/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label)) ||
     /^(localhost|local|internal|invalid|test|onion|home|lan|arpa|example|corp|intranet)$/.test(suffix))return null;
  // Never turn alternate paths, subdomains or imitations of the two official hosts into copies.
  if(/(?:fcaorguk|legislationgovuk)/.test(host.replace(/[.-]/g,"")))return null;
  try{
    const url=new URL(value);
    return url.hostname===host && !url.hash ? url : null;
  }catch{return null}
}

function setupRegulations(walkthroughId){
  const region=$("jurisdiction"),button=$("findRegulations"),results=$("regulationResults");
  const officialPages=new Set([
    "https://handbook.fca.org.uk/handbook/icobs8/icobs8s1",
    "https://www.legislation.gov.uk/ukpga/2015/4/section/13A"
  ]);
  const messages={
    preview:"Regulation lookup is offline in preview.",
    needs_jurisdiction:"Choose a jurisdiction first.",
    unsupported:"Only the United Kingdom is supported.",
    unavailable:"Lookup unavailable. Try again later or continue without it.",
    none:"No verified passages were found. Relevant rules may still apply."
  };
  if(preview){
    region.disabled=button.disabled=true;
    results.textContent=messages.preview;
    return;
  }
  let revision=0;
  region.onchange=()=>{
    revision++;
    results.textContent="";
    button.disabled=region.value!=="GB";
  };
  button.onclick=async()=>{
    if(button.disabled||region.value!=="GB")return;
    const request=++revision;
    const current=()=>request===revision && $("regulationResults")===results && region.value==="GB";
    region.disabled=button.disabled=true;
    results.textContent="Looking for public sources…";
    try{
      const data=await post("/api/regulations",{jurisdiction:"GB",walkthrough_id:walkthroughId});
      if(!current())return;
      if(data?.status!=="found"){
        results.textContent=Object.hasOwn(messages,data?.status)?messages[data.status]:messages.unavailable;
        return;
      }
      const [first,second]=Array.isArray(data.sources)?data.sources:[];
      const official=source=>source?.provenance==="official" && officialPages.has(source.url) &&
        [source.title,source.quote].every(s=>typeof s==="string"&&s.trim());
      if(!official(first)){
        results.textContent=messages.none;
        return;
      }
      results.textContent="Sources for human review";
      function addSource(source,url,copy=false){
        const item=document.createElement("p"),link=document.createElement("a");
        link.href=url.href;
        link.target="_blank";
        link.rel="noopener noreferrer";
        if(copy){
          item.className="regulationCopy";
          link.textContent="Unofficial copy · "+url.hostname;
          item.append(link," · Contains the same passage as the official source above.");
        }else{
          link.textContent=source.title;
          const date=typeof source.date==="string"&&source.date.trim()||"Date unknown";
          item.append(link," · "+url.hostname+" · "+date,document.createElement("br"),"“"+source.quote+"”");
        }
        results.append(item);
      }
      addSource(first,new URL(first.url));
      if(official(second)&&second.url!==first.url)addSource(second,new URL(second.url));
      else{
        const copy=publicCopyURL(second,first);
        if(copy)addSource(second,copy,true);
      }
    }catch{
      if(current())results.textContent=messages.unavailable;
    }finally{
      if(current())globalThis.activityView?.read();
      region.disabled=false;
      button.disabled=region.value!=="GB";
    }
  };
}

if (preview) {
  document.querySelector("#p-teach .lede").textContent = "Follow a fictional claims clerk through the payment queue. You can edit the steps before you approve them.";
  document.querySelector("#p-teach .steps").hidden = true;
  for(const id of ["recBtn","recordMic","upFile","savedBtn","analyseClip"])$(id).disabled=true;
  document.querySelector("#p-learned .lede").textContent = "Edit or reorder the sample steps. Uncheck any you want to leave out.";
  $("upHint").textContent = "This preview uses saved steps and simulated events. Recording, upload, live analysis and browser control are disabled.";
}
