/* Actual inline playback functions, plus optional isolated Chrome integration.
 * node tests/test_lens_motion.cjs [--browser]
 * No dependency, runtime execution, existing browser profile or replay server. */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '..');
const page = fs.readFileSync(path.join(root, 'lens_harness/web/index.html'), 'utf8');
for (const match of page.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)) new Function(match[1]);
const calls = [], cards = [], boxes = [], flows = [], selected = [];
let reduced = false, preferenceChange;
function element(channel) {
  return { classes: new Set(), getAttribute: () => channel,
    classList: { toggle(name, on) { on ? this.owner.classes.add(name) : this.owner.classes.delete(name); } },
    animate(frames, options) { const result = {frames, options, cancelled:false, cancel(){this.cancelled=true;}}; calls.push(result); return result; } };
}
function card(channel) { const el=element(channel); el.classList.owner=el; return el; }
const context = vm.createContext({
  S: {events: [], upto: -1, playing: false, subPath: []},
  window: {matchMedia: () => ({get matches(){return reduced;}, addEventListener(_, fn){preferenceChange=fn;}})},
  document: {querySelectorAll(selector) {
    if(selector === '.chcard[data-channel]') return cards;
    if(selector === '.chcard.playback-changed') return cards.filter(el=>el.classes.has('playback-changed'));
    if(selector.includes('.node.')) return boxes;
    if(selector.includes('.edge.playback-flow')) return flows;
    if(selector.includes('.edge.playback-selected')) return selected;
    return [];
  }},
  candTarget: (ce, key) => ce.mapping?.[key] || key
});
vm.runInContext(page.slice(page.indexOf('  function playbackFrame('), page.indexOf('  function updateGraph(')), context);
const graph = {name:'motion-fixture', entry:'risk', nodes:[{name:'risk',tags:[]},{name:'shift_approval',tags:[]},{name:'done',tags:[]}],
  edges:[{source:'shift_approval',target:'done'}], conditional_edges:[{source:'risk',router:'route_risk',candidates:['high','low'],mapping:{high:'shift_approval',low:'done'}}], channels:[{name:'risk',reducer:'overwrite'}]};
const events = [
  {kind:'run_start',seq:0,run_id:'motion-fixture',data:{graph,inputs:{risk:'low'}}},
  {kind:'superstep_start',seq:1,superstep:0,data:{index:0,nodes:['risk']}},
  {kind:'node_start',seq:2,superstep:0,data:{node:'risk',input:{risk:'low'}}},
  {kind:'node_end',seq:3,superstep:0,data:{node:'risk',writes:{risk:'high'},duration_ms:1}},
  {kind:'state_merge',seq:4,superstep:0,data:{state:{risk:'high'},changed_channels:['risk'],patches:{risk:{risk:'high'}},diff:{risk:{before:'low',after:'high'}}}},
  {kind:'route_decision',seq:5,superstep:0,data:{source:'risk',condition:'route_risk',returned:'high',selected:['shift_approval'],candidates:['high','low']}},
  {kind:'superstep_start',seq:6,superstep:1,data:{index:1,nodes:['shift_approval']}},
  {kind:'node_start',seq:7,superstep:1,data:{node:'shift_approval',input:{risk:'high'}}},
  {kind:'run_end',seq:8,superstep:1,data:{status:'complete'}}
];
const view = {graph, steps:{0:{nodes:['risk']}}, currentSuperstep:0, edgeUse:{'risk->shift_approval':1}, lastEdges:['risk->shift_approval']};
const json = value => JSON.parse(JSON.stringify(value));
let count=0;
function test(name, fn) {fn();count++;console.log('PASS', name);}
test('script parses and animations are scoped, one-shot, dependency-free',()=>{
  assert.ok(page.includes('preparePlayback(vm);'));assert.ok(page.includes('paintPlayback();'));
  assert.ok(!/\.edge\.flow path.*infinite/.test(page));assert.ok(!/animation: haloSpin/.test(page));
  assert.ok(!/\.chcard\.fresh.*animation/.test(page));
});
test('frame is a pure function of the cursor event and prefix',()=>{
  const before=JSON.stringify({events,view}); const frame=context.playbackFrame(events[1],view);
  assert.deepEqual(json(frame.nodes),['risk']);assert.deepEqual(json(frame.edges),[]);assert.equal(frame.route,null);
  assert.deepEqual(json(context.playbackFrame(events[2],view).edges),[],'node_start cannot replay a previous route');
  assert.equal(JSON.stringify({events,view}),before);
});
test('conditional selection uses recorded result and target, not a guessed risk expression',()=>{
  const frame=context.playbackFrame(events[5],view);
  assert.deepEqual(json(frame.edges),['risk->shift_approval']);
  assert.equal(context.playbackEdgeState(frame,'risk->shift_approval','high','route_risk').label,'high → shift_approval');
  assert.equal(context.playbackEdgeState(frame,'risk->done','low','route_risk').dim,true);
  assert.equal(context.playbackEdgeState(frame,'risk->done','low','other_router').dim,false);
  assert.equal(context.playbackEdgeState(frame,'risk->shift_approval','high','other_router').picked,false);
  assert.ok(!context.playbackEdgeState(frame,'risk->shift_approval','high','route_risk').label.includes('risk='));
});
test('mapped results work when selected is absent and unknown branches are not invented',()=>{
  const data={...events[5].data};delete data.selected;
  const frame=context.playbackFrame({...events[5],data},view);
  assert.deepEqual(json(frame.edges),['risk->shift_approval']);
  assert.deepEqual(json(context.playbackFrame({...events[5],data:{...data,selected:[]}},view).edges),[]);
  const unknown=context.playbackFrame({...events[5],data:{source:'risk',condition:'route_risk'}},view);
  assert.deepEqual(json(unknown.edges),[]);assert.equal(context.playbackEdgeState(unknown,'risk->done','low','route_risk').picked,false);
});
test('parallel branches to one target still dim only the unselected branch',()=>{
  const frame=context.playbackFrame(events[5],view);
  assert.equal(context.playbackEdgeState(frame,'risk->shift_approval','low','route_risk').picked,false);
  assert.equal(context.playbackEdgeState(frame,'risk->shift_approval','low','route_risk').dim,true);
});
test('multi-branch returns label each selected edge with its own recorded branch',()=>{
  const frame=context.playbackFrame({...events[5],data:{...events[5].data,returned:['high','low'],selected:['shift_approval','done']}},view);
  assert.equal(context.playbackEdgeState(frame,'risk->shift_approval','high','route_risk').label,'high → shift_approval');
  assert.equal(context.playbackEdgeState(frame,'risk->done','low','route_risk').label,'low → done');
});
test('only state_merge cursor data marks changed channels',()=>{
  assert.deepEqual(json(context.playbackFrame(events[4],view).changed),['risk']);
  assert.deepEqual(json(context.playbackFrame(events[5],{...view,changed:['risk']}).changed),[]);
});
test('forward beat starts once; unrelated repaint cannot replay animations',()=>{
  cards.push(card('risk'),card('unchanged'));boxes.push(element());
  context.S.events=events;context.S.upto=4;context.S.playing=true;
  context.preparePlayback(view);context.paintPlayback();
  assert.equal(cards[0].classes.has('playback-changed'),true);assert.equal(cards[1].classes.has('playback-changed'),false);
  const n=calls.length;assert.ok(n>0);assert.ok(calls.every(call=>call.options.iterations===1&&call.options.duration<=460));
  context.preparePlayback(view);context.paintPlayback();assert.equal(calls.length,n);
});
test('pause clears animations and feedback; resume at same cursor does not replay',()=>{
  const n=calls.length;context.S.playing=false;context.preparePlayback(view);context.paintPlayback();
  assert.ok(calls.every(call=>call.cancelled));assert.equal(cards[0].classes.has('playback-changed'),false);assert.equal(context.PLAYBACK.frame,null);
  context.S.playing=true;context.preparePlayback(view);context.paintPlayback();assert.equal(calls.length,n);
});
test('backward navigation clears and never animates; repeated same-key merge can animate on next forward beat',()=>{
  context.S.upto=2;context.preparePlayback(view);context.paintPlayback();const n=calls.length;assert.equal(context.PLAYBACK.fresh,false);
  context.S.upto=4;context.preparePlayback(view);context.paintPlayback();assert.ok(calls.length>n);
});
test('reduced motion keeps recorded feedback but creates no WAAPI motion; live preference cancels',()=>{
  reduced=true;context.S.upto=5;context.preparePlayback(view);const n=calls.length;context.paintPlayback();assert.equal(calls.length,n);
  assert.deepEqual(json(context.PLAYBACK.frame.edges),['risk->shift_approval']);preferenceChange();assert.ok(calls.every(call=>call.cancelled));
  reduced=false;
});
test('actual Play timer closure cannot advance a paused or backward-scrubbed cursor',()=>{
  let tick, paints=0, clears=0;
  context.setInterval=fn=>{tick=fn;return 1;};context.clearInterval=()=>{clears++;};context.paint=()=>{paints++;};
  vm.runInContext(page.slice(page.indexOf('  function togglePlay('),page.indexOf('  /* i18n: fill every static string')),context);
  context.S.playing=false;context.S.upto=2;context.S.timer=null;
  context.togglePlay();assert.equal(context.S.playing,true);assert.equal(typeof tick,'function');
  context.S.playing=false;context.S.upto=1;const before=paints;tick();
  assert.equal(context.S.upto,1);assert.equal(context.S.timer,null);assert.equal(paints,before);assert.ok(clears>0);
  context.togglePlay();tick();assert.equal(context.S.upto,2);assert.ok(paints>before);
  context.togglePlay();assert.equal(context.S.playing,false);assert.equal(context.S.timer,null);
});
console.log('SUMMARY unit',count,'PASS');

if(process.argv.includes('--browser')) browser().catch(error=>{console.error(error);process.exitCode=1;});
async function browser() {
  const http=require('node:http'), {spawn}=require('node:child_process');
  const chromePath=process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe';
  assert.ok(fs.existsSync(chromePath),'Chrome required; no installation attempted');
  const output=path.join(root,'.lens-test-tmp','motion-browser');fs.mkdirSync(output,{recursive:true});
  const scratch=fs.mkdtempSync(path.join(output,'profile-'));
  const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  async function until(fn,label){const start=Date.now();while(Date.now()-start<15000){const v=await fn();if(v)return v;await pause(50);}throw new Error('Timeout: '+label);}
  class CDP {
    constructor(url){this.ws=new WebSocket(url);this.id=0;this.pending=new Map();this.ready=new Promise((resolve,reject)=>{this.ws.addEventListener('open',resolve,{once:true});this.ws.addEventListener('error',reject,{once:true});});this.ws.addEventListener('message',e=>{const m=JSON.parse(e.data),p=this.pending.get(m.id);if(p){this.pending.delete(m.id);clearTimeout(p.timer);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}});}
    async call(method,params={}){await this.ready;const id=++this.id;return new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(Error('CDP timeout '+method)),15000);this.pending.set(id,{resolve,reject,timer});this.ws.send(JSON.stringify({id,method,params}));});}
    async evaluate(expression){const r=await this.call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value;}
  }
  const server=http.createServer((req,res)=>{
    if(req.url==='/events') {res.writeHead(200,{'Content-Type':'text/event-stream'});res.end('event: meta\ndata: {"mode":"replay"}\n\n'+events.map(ev=>'event: lens\ndata: '+JSON.stringify(ev)+'\n\n').join('')+'event: done\ndata: {}\n\n');}
    else if(req.url==='/lens'){res.writeHead(200,{'Content-Type':'text/html; charset=utf-8'});res.end(page);}
    else {res.writeHead(404);res.end();}
  });
  let chrome,cdp;
  try {
    await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
    chrome=spawn(chromePath,['--headless=new','--remote-debugging-port=0','--user-data-dir='+scratch,'--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-extensions','about:blank'],{stdio:['ignore','ignore','pipe']});
    let errors='';chrome.stderr.on('data',chunk=>errors=(errors+chunk).slice(-3000));
    const port=await until(()=>fs.existsSync(path.join(scratch,'DevToolsActivePort'))?Number(fs.readFileSync(path.join(scratch,'DevToolsActivePort'),'utf8').split('\n')[0]):false,'Chrome '+errors);
    const target=await(await fetch('http://127.0.0.1:'+port+'/json/new?about:blank',{method:'PUT'})).json();cdp=new CDP(target.webSocketDebuggerUrl);
    await cdp.call('Page.enable');await cdp.call('Runtime.enable');
    await cdp.call('Page.addScriptToEvaluateOnNewDocument',{source:'window.__errors=[];addEventListener("error",e=>window.__errors.push(e.message));localStorage.setItem("lens-lang","en");'});
    const report=[];
    for(const width of [1440,390]) for(const reduce of [false,true]) {
      await cdp.call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
      await cdp.call('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:reduce?'reduce':'no-preference'}]});
      await cdp.call('Page.navigate',{url:'http://127.0.0.1:'+server.address().port+'/lens'});
      await until(()=>cdp.evaluate('window.LENS_DEBUG?.S.events.length===9 && !document.body.classList.contains("prism-loading") && !document.body.classList.contains("prisming")'),'trace ready');
      // Use genuine Play, then stop its timer for deterministic event-by-event rendering.
      await cdp.evaluate('document.querySelector("#play").click();clearInterval(LENS_DEBUG.S.timer);LENS_DEBUG.S.timer=null;');
      async function cursor(index){await cdp.evaluate('LENS_DEBUG.S.upto='+index+';document.querySelector("[data-tab=state]").click();');await pause(70);}
      await cursor(1);
      let evidence=await cdp.evaluate('({nodes:[...document.querySelectorAll(".playback-current")].map(e=>e.dataset.node),animations:document.querySelector("#graph").getAnimations({subtree:true}).filter(a=>a.playState==="running").length})');
      assert.deepEqual(evidence.nodes,['risk']);assert.equal(evidence.animations>0,!reduce);
      await cursor(4);
      evidence=await cdp.evaluate('({channels:[...document.querySelectorAll(".playback-changed")].map(e=>e.dataset.channel),animations:document.querySelector("[data-pane=state]").getAnimations({subtree:true}).filter(a=>a.playState==="running").length})');
      assert.deepEqual(evidence.channels,['risk']);assert.equal(evidence.animations>0,!reduce);
      const samplePrefix=width+'-'+(reduce?'reduced':'normal');
      const samples=[];
      async function sample(name){
        const metrics=await cdp.evaluate('(() => {const r=document.querySelector("#graphWrap").getBoundingClientRect();return {time:performance.now(),clip:{x:r.left,y:r.top,width:r.width,height:r.height,scale:1}}})()');
        const image=await cdp.call('Page.captureScreenshot',{format:'png',clip:metrics.clip,captureBeyondViewport:false});
        const file=samplePrefix+'-'+name+'.png';fs.writeFileSync(path.join(output,file),Buffer.from(image.data,'base64'));
        samples.push({name,file,time:metrics.time});
      }
      await sample('before');
      await cursor(5);
      evidence=await cdp.evaluate('({selected:[...document.querySelectorAll("g.edge.playback-selected")].map(e=>e.dataset.edge),dim:[...document.querySelectorAll("g.edge.playback-dim")].map(e=>e.dataset.edge),label:document.querySelector(".elabel-pill.playback-selected text")?.textContent,animations:document.querySelector("#graph").getAnimations({subtree:true}).filter(a=>a.playState==="running").length,errors:window.__errors.filter(e=>!e.includes("ResizeObserver"))})');
      assert.deepEqual(evidence.selected,['risk->shift_approval']);assert.deepEqual(evidence.dim,['risk->done']);assert.equal(evidence.label,'high → shift_approval');assert.equal(evidence.animations>0,!reduce);assert.deepEqual(evidence.errors,[]);
      await sample('first');await pause(80);await sample('middle');await pause(100);await sample('last');await pause(250);await sample('settled');
      const image=await cdp.call('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});fs.writeFileSync(path.join(output,width+'-'+(reduce?'reduced':'normal')+'.png'),Buffer.from(image.data,'base64'));
      await pause(500);await cdp.evaluate('document.querySelector("[data-tab=state]").click();');await pause(50);
      assert.equal(await cdp.evaluate('document.querySelector("#graph").getAnimations({subtree:true}).filter(a=>a.playState==="running").length'),0,'no unrelated repaint replay');
      await cdp.evaluate('document.querySelector("#play").click();');await pause(50);
      assert.equal(await cdp.evaluate('document.querySelectorAll(".playback-selected,.playback-dim,.playback-current,.playback-changed").length'),0,'pause clears feedback');
      assert.equal(await cdp.evaluate('document.querySelector(".elabel-pill[data-base=high] text").textContent.includes("→")'),false,'pause clears decision label');
      await cdp.evaluate('document.querySelector("#prev").click();');await pause(50);
      assert.equal(await cdp.evaluate('document.querySelectorAll(".playback-selected,.playback-dim").length'),0,'backward clears branch');
      report.push({width,reduced:reduce,...evidence,samples});console.log('PASS browser',width,reduce?'reduced':'normal',JSON.stringify(evidence));
    }
    fs.writeFileSync(path.join(output,'report.json'),JSON.stringify(report,null,2)+'\n');
    console.log('SUMMARY browser 4 PASS (desktop/mobile × normal/reduced)');
  } finally {
    if(cdp){try{await cdp.call('Browser.close');}catch{}cdp.ws.close();}
    if(chrome&&chrome.exitCode===null){chrome.kill();await Promise.race([new Promise(resolve=>chrome.once('exit',resolve)),pause(3000)]);}
    await new Promise(resolve=>server.close(resolve));
    for(let i=0;i<20;i++){try{fs.rmSync(scratch,{recursive:true,force:true});break;}catch(e){if(i===19)throw e;await pause(150);}}
  }
}
