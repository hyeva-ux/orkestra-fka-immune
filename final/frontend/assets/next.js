// Low-friction navigation: a start button on the landing page, each step opening at its top, and a bar that keeps
// the current step's action on screen. The bar only presses the page's own buttons, so every rule in the flow
// (confirm steps first, a person answers the question, starting work is separate) stays where it is.
(function(){
  const app=$("app"),main=document.querySelector("main"),order=["teach","learned","check","work"];
  const bar=document.createElement("div");bar.id="nextBar";bar.hidden=true;bar.setAttribute("role","region");bar.setAttribute("aria-label","Next step");
  bar.innerHTML='<span class="nb-step"></span><span class="nb-hint"></span><span class="nb-acts"></span>';
  app.appendChild(bar);
  const [stepEl,hintEl,actsEl]=bar.children;
  let sig="",lastPage="",queued=false;

  const page=()=>{const p=document.querySelector(".page.on");return p?p.id.slice(2):""};
  const usable=b=>!b.disabled&&b.offsetParent!==null;
  // The real buttons for the step on screen, and one line saying what they are for.
  function current(p){
    if(p==="learned"){const g=$("learnedActions");if(!g)return null;
      if(g.querySelector("#viewCheck"))return null;
      const saved=g.querySelector("#savedCheck");
      if(saved)return {group:g,buttons:[saved],hint:"Uses saved steps and resets the fictional queue. Start work separately."};
      const run=g.querySelector("#runBtn");
      return run?{group:g,buttons:[run],hint:"Test a payment rule on Harbourline’s fixed set of fictional claims."}
                :{group:g,buttons:[...g.querySelectorAll("button.primary")],hint:$("runScope")?.querySelector("strong")?"Resets the fictional queue. Start payments separately.":"Check the steps, then approve them."}}
    if(p==="check"){const g=document.querySelector("#storyAsk .actions");if(!g)return null;
      // The decision is never made from the bar: it takes the person to the evidence and the question.
      if(g.querySelector('[onclick^="answer("]'))return {group:g,jump:$("storyAsk"),label:"See the question",hint:"Review the evidence for the demo hold."};
      return {group:g,buttons:[...g.querySelectorAll("button")],hint:g.querySelector("#retryCheck")?"The claims check stopped.":"Demo decision recorded."}}
    if(p==="work"){const g=document.querySelector("#workBody .actions");if(!g)return null;
      return {group:g,buttons:[...g.querySelectorAll("button:not(.text)")],hint:$("workBtn")?"Run the fictional claims queue when ready.":"Run one fictional claim with your approved steps."}}
    return null}
  const inView=el=>{const r=el.getBoundingClientRect();return r.bottom>90&&r.top<innerHeight-24};

  function update(){queued=false;
    const p=app.classList.contains("on")?page():"";
    if(p&&p!==lastPage)scrollTo(0,0);          // a new step opens at its top
    lastPage=p;
    const c=p?current(p):null,buttons=c?(c.buttons||[]).filter(usable).slice(0,2):[];
    const show=!!c&&(c.jump?usable(c.group.querySelector("button")||c.group):buttons.length>0)&&!inView(c.group);
    const next=show?[p,c.hint,c.jump?c.label:buttons.map(b=>b.textContent+"|"+b.className).join(";")].join("~"):"";
    if(show)bar.style.left=Math.max(0,main.getBoundingClientRect().left)+"px";
    if(next===sig)return;
    sig=next;bar.hidden=!show;document.body.classList.toggle("has-next",show);
    if(!show)return;
    const nav=document.querySelector(`.side a.nav[data-page="${p}"] span`);
    stepEl.textContent=`Step ${order.indexOf(p)+1} of ${order.length}`+(nav?" · "+nav.firstChild.textContent:"");
    hintEl.textContent=c.hint;actsEl.textContent="";
    const add=(text,cls,fn)=>{const b=document.createElement("button");b.textContent=text;b.className=cls;b.onclick=fn;actsEl.appendChild(b)};
    if(c.jump)add(c.label,"primary",()=>c.jump.scrollIntoView({behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"instant":"smooth",block:"center"}));
    else buttons.forEach((real,i)=>add(real.textContent,real.classList.contains("primary")||i===0&&!buttons.some(b=>b.classList.contains("primary"))?"primary":"",()=>real.click()));
  }
  const queue=()=>{if(!queued){queued=true;requestAnimationFrame(update)}};
  new MutationObserver(queue).observe(main,{childList:true,subtree:true,attributes:true,attributeFilter:["class","disabled","style"]});
  new MutationObserver(queue).observe(app,{attributes:true,attributeFilter:["class"]});
  addEventListener("scroll",queue,{passive:true});addEventListener("resize",queue);
})();

// Keep the native click path into Teach. Only a deliberate hold also loads the sample.
(function(){
  const button=$("tryBtn");
  const holdMs=700, slop=10;
  button.setAttribute("aria-description","Hold for 0.7 seconds to use the sample walkthrough.");
  let press=null, suppressClick=false;

  function cancel(){
    if(!press)return;
    clearTimeout(press.timer);
    if(press.pointerId!==undefined)suppressClick=true;
    press=null;
  }
  function start(input){
    press=input;
    input.timer=setTimeout(()=>{
      if(press!==input)return;
      cancel();
      if(document.hidden || button.disabled || !button.getClientRects().length)return;
      button.click();
      window.sample();
    },holdMs);
  }

  // The home button disappears on activation. A delayed compatibility click
  // can then land on a Teach control. A new physical press always starts fresh.
  window.addEventListener("click",e=>{
    if(suppressClick && e.detail>0){
      e.preventDefault();
      e.stopImmediatePropagation();
    }
  },true);
  window.addEventListener("pointerdown",e=>{
    if(press){cancel();return}
    suppressClick=false;
    if(e.target.closest?.("#tryBtn")===button && e.isPrimary && e.button===0){
      start({pointerId:e.pointerId,x:e.clientX,y:e.clientY});
    }
  },true);
  window.addEventListener("pointermove",e=>{
    if(press?.pointerId!==e.pointerId)return;
    const box=button.getBoundingClientRect();
    if(Math.hypot(e.clientX-press.x,e.clientY-press.y)>slop ||
       e.clientX<box.left || e.clientX>=box.right || e.clientY<box.top || e.clientY>=box.bottom)cancel();
  },true);
  window.addEventListener("pointerup",e=>{
    if(press?.pointerId!==e.pointerId)return;
    clearTimeout(press.timer);
    press=null;
  },true);
  button.addEventListener("pointerleave",e=>{if(press?.pointerId===e.pointerId)cancel()});
  button.addEventListener("contextmenu",e=>e.preventDefault());
  button.addEventListener("dragstart",cancel);

  // Enter normally clicks on keydown. Defer it to keyup just like Space,
  // so a held key never opens Teach first or fires again on auto-repeat.
  window.addEventListener("keydown",e=>{
    if(e.target!==button || !["Enter"," "].includes(e.key)){
      cancel();
      return;
    }
    e.preventDefault();
    if(e.repeat)return;
    if(press){cancel();return}
    start({key:e.key});
  },true);
  button.addEventListener("keyup",e=>{
    if(press?.key!==e.key)return;
    e.preventDefault();
    cancel();
    button.click();
  });
  button.addEventListener("blur",cancel);
  window.addEventListener("blur",cancel);
  document.addEventListener("focusin",e=>{if(e.target!==button)cancel()});
  for(const event of ["pointercancel","lostpointercapture","scroll","pagehide"]){
    window.addEventListener(event,cancel,true);
  }
  document.addEventListener("visibilitychange",cancel);
})();
