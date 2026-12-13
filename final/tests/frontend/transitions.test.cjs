const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

test("navigation leaves edits alone and reduced motion cancels pending entrances", () => {
  let change;
  const media = {matches:false, addEventListener(type, fn){change=fn}};
  const context = vm.createContext({matchMedia:()=>media, window:{}});
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../../frontend/assets/motion.js"), "utf8"), context);
  const {deskMotion} = context;
  const started = [], cancelled = [];
  function element() {
    return {classList:{contains:()=>false}, animate(frames, options) {
      started.push(options.delay);
      return {cancel:()=>cancelled.push(options.delay)};
    }};
  }
  const steps = {children:[element(),element()]};
  const section = {children:[element()], querySelector:()=>steps};
  deskMotion.page(section);
  assert.equal(started.length,3);
  assert.ok(started[1] < started[2]);
  deskMotion.page(section);
  assert.equal(started.length,4); // Only the panel returns.
  media.matches=true;
  change();
  assert.deepEqual(cancelled,started);
  deskMotion.page(section);
  assert.equal(started.length,4);
});

test("resizing the evidence map keeps an active path and moves its endpoints", () => {
  const nodes = {};
  let x=50;
  const agent = id=>({id, getBoundingClientRect:()=>({left:id==="n-a"?10:x, top:10, width:20, height:10})});
  nodes.map = {clientLeft:1, clientTop:1, getBoundingClientRect:()=>({left:0,top:0,width:200}),
               querySelectorAll:()=>[agent("n-a"),agent("n-b")]};
  nodes.wires = {appendChild:p=>nodes[p.id]=p};
  const context = vm.createContext({
    $:id=>nodes[id], WIRES:[["a","b"]], setInterval(){}, addEventListener(){},
    document:{createElementNS:()=>({setAttribute(key,value){this[key]=value}})}
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../../frontend/assets/check.js"), "utf8"), context);
  context.wires();
  const wire=nodes["w-a-b"];
  assert.equal(wire.d,"M19,14 L59,14");
  wire.className="hot";
  x=80;
  context.wires();
  assert.equal(nodes["w-a-b"],wire);
  assert.equal(wire.className,"hot");
  assert.equal(wire.d,"M19,14 L89,14");
});
