// Only the illustration changes here. Recording and work still start inside the app.
(() => {
  const story = document.querySelector("#how .walkthrough");
  const approval = document.getElementById("approval");
  const outcome = story.querySelector(".outcome");
  const motion = matchMedia("(prefers-reduced-motion: reduce)");

  function showAction() {
    const yes = approval.checked;
    approval.nextElementSibling.textContent = yes ? "Approved" : "Pending";
    outcome.classList.toggle("approved", yes);
    outcome.querySelector("strong").textContent = yes ? "Set up access" : "Ask the manager";
    outcome.querySelector("path").setAttribute("d", yes ? "m4 12 5 5L20 6" : "M20 18v-3q0-5-5-5H4m6-6-6 6 6 6");
  }
  approval.addEventListener("change", showAction);
  showAction();

  const welcome = document.getElementById("welcome");
  const views = new Map();
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      views.get(entry.target).visible = entry.intersectionRatio >= .15;
    }
    sync();
  }, {threshold:.15});
  function playback(view, update) {
    views.set(view, {visible:false, update});
    observer.observe(view);
  }
  function sync() {
    const running = !document.hidden && !motion.matches;
    for (const view of views.values()) {
      const active = view.visible && running;
      if (active !== view.active || motion.matches) view.update(active);
      view.active = active;
    }
  }
  motion.addEventListener("change", sync);
  document.addEventListener("visibilitychange", sync);

  // One timeline for the desktop and stacked layouts. Measure at rest so
  // each window lands on the same mark even after rotation or resizing.
  const animations = [];
  const hub = story.querySelector(".transfer img");
  // A travelling highlight follows each existing output curve.
  const signals = Array.from(story.querySelectorAll(".transfer path")).slice(-3).map(path => {
    const signal = path.cloneNode();
    signal.classList.add("signal");
    const length = path.getTotalLength();
    signal.style.strokeDasharray = `18 ${length + 20}`;
    path.after(signal);
    return {signal, length};
  });
  function clearStory() {
    animations.splice(0).forEach(animation => animation.cancel());
  }
  function buildStory() {
    const duration = 9500;
    function animate(el, cues) {
      const frames = cues.map(([time, state]) => ({
        ...state, offset: time / duration, easing: "ease-in-out"
      }));
      animations.push(el.animate(frames, {duration, iterations: Infinity}));
    }
    const target = hub.getBoundingClientRect();
    const windows = [
      [".sheet-file", 950], [".portal", 1250], [".policy", 2200],
      [".spoken", 2500], [".message", 3750]
    ];
    for (const [selector, start] of windows) {
      const el = story.querySelector(selector);
      const box = el.getBoundingClientRect();
      const dx = target.x - box.x + (target.width - box.width) / 2;
      const dy = target.y - box.y + (target.height - box.height) / 2;
      const rest = {translate:"0px 0px", scale:1, opacity:1};
      animate(el, [
        [0, rest], [start, rest],
        [start + 240, {translate:"-5px -10px", scale:1.04, opacity:1}],
        [start + 1000, {translate:`${dx}px ${dy}px`, scale:.1, opacity:0}],
        [start + 1080, {translate:"-25px 14px", scale:.88, opacity:0}],
        [start + 1640, rest], [duration, rest]
      ]);
    }
    const arrivals = [2250, 3500, 4750];
    animate(hub, [[0,{scale:1}], ...arrivals.flatMap(t => [
      [t-300,{scale:1}], [t,{scale:1.16}], [t+360,{scale:1}]
    ]), [duration,{scale:1}]]);
    const stacked = story.querySelector(".ordered").offsetTop > hub.parentElement.offsetTop;
    story.querySelectorAll(".task").forEach((row, i) => {
      const t = arrivals[i] + 450;
      const {signal, length} = signals[i];
      animate(signal, [
        [0,{opacity:0}], [t-480,{strokeDashoffset:18, opacity:0}],
        [t-400,{strokeDashoffset:0, opacity:1}], [t,{strokeDashoffset:-length, opacity:1}],
        [t+20,{opacity:0}], [duration,{opacity:0}]
      ]);
      // Keep the switch still and usable throughout playback.
      const ready = {opacity:1, translate:"0px 0px"};
      const waiting = {opacity:.7, translate:i === 1 ? "0px 0px" : stacked ? "0px 10px" : "-16px 8px"};
      animate(row, [[0,ready], [650,waiting], [t,waiting], [t+480,ready], [duration,ready]]);
      animate(row.querySelector(".symbol"), [
        [0,{scale:1}], [t,{scale:1}], [t+240,{scale:1.2}], [t+540,{scale:1}], [duration,{scale:1}]
      ]);
    });
    animate(story.querySelector(".cursor"), [
      [0,{transform:"translate(-58px,-42px)"}], [680,{transform:"none"}],
      [850,{transform:"scale(.8)"}], [1100,{transform:"none"}],
      [8100,{transform:"none"}], [duration,{transform:"translate(-58px,-42px)"}]
    ]);
    story.querySelectorAll(".wave i").forEach((bar, index) => {
      const beats = Array.from({length:11}, (_, i) =>
        [160 + i*225 + (index%3)*60, {scale:i%2 ? "1 1" : "1 .32"}]);
      animate(bar, [[0,{scale:"1 1"}], ...beats, [2700,{scale:"1 1"}], [duration,{scale:"1 1"}]]);
    });
    story.querySelectorAll(".tangle, .transfer svg").forEach(svg => {
      animate(svg, [[0,{strokeDashoffset:0}], [5600,{strokeDashoffset:-200}], [duration,{strokeDashoffset:-200}]]);
    });
  }
  let playing = false;
  function updateStory(running) {
    playing = running;
    if (motion.matches) return clearStory();
    if (running && !animations.length) buildStory();
    animations.forEach(animation => running ? animation.play() : animation.pause());
  }
  playback(story, updateStory);

  const counter = welcome.querySelector("[data-timer]");
  let seconds = 0;
  let clock;
  for (const art of welcome.querySelectorAll(".hc .art")) {
    playback(art, running => {
      art.classList.toggle("visible", running);
      if (!art.contains(counter)) return;
      clearInterval(clock);
      if (running) clock = setInterval(() => {
        seconds = (seconds + 1) % 60;
        counter.textContent = "00:" + String(seconds).padStart(2, "0");
      }, 1000);
    });
  }

  let width = story.clientWidth;
  new ResizeObserver(() => {
    if (width === story.clientWidth) return;
    width = story.clientWidth;
    clearStory();
    if (width && playing) buildStory();
  }).observe(story);
})();
