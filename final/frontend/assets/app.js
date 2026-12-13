const $=id=>document.getElementById(id), esc=s=>String(s??"").replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c])), cap=s=>s?s[0].toUpperCase()+s.slice(1):s;
const NODES={
  expert:[12,11,"You","The person who knows the job","outside"],
  watcher:[36,11,"Watcher",preview?"Loads the sample walkthrough":"Uses the confirmed walkthrough"],
  conductor:[60,11,"Conductor","Decides who works next","lead"],
  explorer:[85,11,"Explorer","Finds past records"],
  records:[85,37,preview?"Simulated records":"Harbourline data","Payment history","outside"],
  questioner:[12,40,"Questioner","Asks you to decide"],
  reader:[12,63,"Reader","Reads the written rules"],
  detectives:[50,45,"Detectives",preview?"Five seats, one simulated proposal":"Guess what went wrong before","",preview?1:5,5],
  scoring:[85,63,"Scoring code",preview?"Shows simulated scores":"Checks guesses against history"],
  worker:[12,86,"Worker","Works the demo queue"],
  fixer:[40,86,"Fixer","Turns the best guess into a rule"],
  attackers:[66,86,"Attackers","Try to beat the rule","",5,5],
};
const WIRES=[["conductor","reader"],["expert","watcher"],["watcher","conductor"],["conductor","explorer"],["explorer","records"],["conductor","detectives"],["detectives","scoring"],["scoring","records"],["conductor","fixer"],["fixer","attackers"],["attackers","scoring"],["conductor","questioner"],["questioner","expert"],["questioner","worker"]];
let S,seen=0,run=null,watching=false,answerState=null,learned=null,reached=new Set();

/* ---------- navigation ---------- */
function go(p){
  const page=$("p-"+p), changing=!page.classList.contains("on");
  reached.add(p);$("welcome").style.display="none";$("app").classList.add("on");
  document.querySelectorAll(".page").forEach(x=>x.classList.toggle("on",x.id==="p-"+p));
  document.querySelectorAll(".side a.nav").forEach(a=>{a.classList.toggle("on",a.dataset.page===p);a.classList.toggle("reached",reached.has(a.dataset.page));if(a.dataset.page===p&&!window.jobName)$("crumb").textContent=a.querySelector("span").firstChild.textContent});
  globalThis.activityView?.navigate(p);
  if(changing) globalThis.deskMotion?.page(page);
  if(p==="check")requestAnimationFrame(wires)}
document.querySelectorAll(".side a.nav").forEach(a=>a.onclick=()=>{if(reached.has(a.dataset.page))go(a.dataset.page)});
$("tryBtn").onclick=()=>{go("teach");scrollTo(0,0)};
function status(on,text){$("status").className="status"+(on?" on":"");$("statusText").textContent=text}
