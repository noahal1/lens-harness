/* Real Chrome regression. Node >=22 (native WebSocket), no npm dependencies.
 * node tests/test_studio_browser.cjs
 * BASE_URL=http://127.0.0.1:8000 CHROME_PATH=... LENS_BROWSER_TRACE_DIR=...
 * The existing server is NEVER started/stopped. A unique replay-only fixture is
 * created under traces/studio and removed in finally; no Studio commands run.
 * Reports/screenshots: .lens-test-tmp/studio-browser. A skip is NOT a pass.
 */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const {spawn} = require('node:child_process');
const root = path.resolve(__dirname, '..');
const base = (process.env.BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');
const output = path.join(root, '.lens-test-tmp', 'studio-browser');
const chromePath = process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const results = [];
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const record = (name, ok, evidence) => { results.push({name, status: ok ? 'PASS' : 'FAIL', evidence}); console.log(ok ? 'PASS' : 'FAIL', name, JSON.stringify(evidence)); };
const skip = (name, reason) => { results.push({name, status: 'SKIP', reason}); console.log('SKIP', name, reason); };
async function until(fn, label, ms = 15000) {
  const start = Date.now(); let last;
  while (Date.now() - start < ms) { try { const v = await fn(); if (v) return v; } catch(e) { last = e.message; } await pause(100); }
  throw new Error(`Timeout: ${label}${last ? ' (' + last + ')' : ''}`);
}
class CDP {
  constructor(url) {
    this.ws = new WebSocket(url); this.id = 0; this.pending = new Map();
    this.ready = new Promise((resolve, reject) => { this.ws.addEventListener('open', resolve, {once:true}); this.ws.addEventListener('error', reject, {once:true}); });
    this.ws.addEventListener('message', e => { const m = JSON.parse(e.data); const p = this.pending.get(m.id); if (p) {this.pending.delete(m.id); clearTimeout(p.timer); m.error ? p.reject(new Error(JSON.stringify(m.error))) : p.resolve(m.result);} });
    this.ws.addEventListener('close', () => { for (const p of this.pending.values()) { clearTimeout(p.timer); p.reject(new Error('Chrome connection closed')); } this.pending.clear(); });
  }
  async call(method, params = {}) { await this.ready; const id = ++this.id; return new Promise((resolve, reject) => { const timer = setTimeout(() => {this.pending.delete(id); reject(new Error('CDP timeout: ' + method));}, 20000); this.pending.set(id,{resolve,reject,timer}); this.ws.send(JSON.stringify({id,method,params})); }); }
  async evaluate(expression) { const r = await this.call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true}); if(r.exceptionDetails) throw new Error(r.exceptionDetails.text + ': ' + (r.exceptionDetails.exception?.description || expression)); return r.result.value; }
  close() { this.ws.close(); }
}
async function screenshot(cdp, name) { const shot = await cdp.call('Page.captureScreenshot',{format:'png',captureBeyondViewport:false}); const file=path.join(output,name+'.png'); fs.writeFileSync(file,Buffer.from(shot.data,'base64')); return path.relative(root,file); }
async function viewport(cdp,width,height=900) { await cdp.call('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false}); }
async function navigate(cdp, url, selector) {
  await cdp.call('Page.navigate',{url});
  await until(() => cdp.evaluate(`document.readyState === 'complete' && Boolean(document.querySelector(${JSON.stringify(selector)}))`),url);
  await cdp.evaluate('document.fonts.ready.then(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))))');
}
async function studio(cdp,width,lang) {
  await viewport(cdp,width);
  await cdp.evaluate(`localStorage.setItem('lens-lang',${JSON.stringify(lang)})`);
  await navigate(cdp,base+'/studio','.starter-card');
  await until(() => cdp.evaluate('document.querySelectorAll(".starter-card").length >= 5'),'all starter cards');
  const top=await cdp.evaluate(`(() => {
    const chat=document.querySelector('#chat'); chat.scrollTop=0;
    const box=e=>{const r=e.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height}};
    return {lang:localStorage.getItem('lens-lang'),title:document.querySelector('.welcome-head h2').textContent,chat:box(chat),heading:box(document.querySelector('.welcome-head h2')),viewport:innerWidth,docWidth:document.documentElement.scrollWidth,
    chatWidth:chat.clientWidth,chatScrollWidth:chat.scrollWidth,cards:[...document.querySelectorAll('.starter-card')].map(e=>({name:e.querySelector('.sc-name').textContent,...box(e),clientWidth:e.clientWidth,scrollWidth:e.scrollWidth})), hint:document.querySelector('.lp-strip-hint').textContent};})()`);
  record(`studio ${width} ${lang}: correct language`,lang==='zh' ? /[\u3400-\u9fff]/.test(top.title) : !/[\u3400-\u9fff]/.test(top.title),{title:top.title,stored:top.lang});
  record(`studio ${width} ${lang}: title reachable at scroll start`,top.heading.top>=top.chat.top-1&&top.heading.bottom<=top.chat.bottom+1,top);
  record(`studio ${width} ${lang}: every card inside chat with no horizontal overflow`,top.cards.length>=5&&top.cards.every(r=>r.left>=top.chat.left-1&&r.right<=top.chat.right+1&&r.scrollWidth<=r.clientWidth+1)&&top.chatScrollWidth<=top.chatWidth+1&&top.docWidth<=top.viewport+1,top);
  await screenshot(cdp,`studio-${width}-${lang}-top`);
  await cdp.evaluate(`document.querySelector('#chat').scrollTop=document.querySelector('#chat').scrollHeight`);
  await cdp.evaluate('new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))');
  const bottom=await cdp.evaluate(`(() => {const chat=document.querySelector('#chat'),card=[...document.querySelectorAll('.starter-card')].at(-1),composer=document.querySelector('.studio-composer');const a=chat.getBoundingClientRect(),b=card.getBoundingClientRect(),c=composer.getBoundingClientRect();const x=Math.max(b.left,Math.min(b.right-2,b.left+b.width/2)),y=b.bottom-2;return {lastCard:card.querySelector('.sc-name').textContent,cardBottom:b.bottom,cardTop:b.top,chatBottom:a.bottom,chatTop:a.top,composerTop:c.top,scrollTop:chat.scrollTop,maxScroll:chat.scrollHeight-chat.clientHeight,bottomHit:!!document.elementFromPoint(x,y)?.closest('.starter-card')};})()`);
  record(`studio ${width} ${lang}: final card bottom visible above composer`,bottom.cardBottom<=Math.min(bottom.chatBottom,bottom.composerTop)+1&&bottom.cardBottom>bottom.chatTop&&bottom.bottomHit,bottom);
  await screenshot(cdp,`studio-${width}-${lang}-bottom`);
  if(lang==='en') {
    // Range measures actual layout advances, including spaces in flex children.
    const spaces=await cdp.evaluate(`(() => { const data=[]; for(const [selector,text] of [['.lp-strip-hint','stage to'],['.sb-model-hint','Template labels']]) { const el=document.querySelector(selector); const walker=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);let node;let found=false;while(node=walker.nextNode()){const i=node.textContent.indexOf(text);if(i<0)continue;found=true;const offset=i+text.indexOf(' '),range=document.createRange();range.setStart(node,offset);range.setEnd(node,offset+1);const rect=range.getBoundingClientRect();const style=getComputedStyle(el);const canvas=document.createElement('canvas'),ctx=canvas.getContext('2d');ctx.font=style.font;data.push({selector,text,spaceWidth:rect.width,canvasSpace:ctx.measureText(' ').width,whiteSpace:style.whiteSpace,textContent:el.textContent,rendered:!!el.getClientRects().length});}if(!found)data.push({selector,text,missing:true});}return data;})()`);
    // Open compact library via the real button so the sidebar space is rendered.
    if(spaces.some(s=>!s.rendered)) {
      const opened=await cdp.evaluate(`(() => {const b=[...document.querySelectorAll('button')].find(b=>b.getAttribute('aria-controls')==='studio-library');if(b){b.click();return true}return false})()`);
      if(opened) await pause(200);
    }
    const finalSpaces=await cdp.evaluate(`(() => {const data=[]; for(const [selector,text] of [['.lp-strip-hint','stage to'],['.sb-model-hint','Template labels']]){const el=document.querySelector(selector);if(!el){data.push({selector,missing:true});continue;}const walker=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);let node,found=false;while(node=walker.nextNode()){const i=node.textContent.indexOf(text);if(i<0)continue;found=true;const k=i+text.indexOf(' '),r=document.createRange();r.setStart(node,k);r.setEnd(node,k+1);data.push({selector,text,width:r.getBoundingClientRect().width,rendered:!!el.getClientRects().length,textContent:el.textContent});}if(!found)data.push({selector,missing:true});}return data;})()`);
    record(`studio ${width} en: stage to / Template labels visible word spaces`,finalSpaces.length===2&&finalSpaces.every(s=>s.rendered&&s.width>0.5),finalSpaces);
    await screenshot(cdp,`studio-${width}-en-spaces`);
  }
}
function fixture() {
  const spec=JSON.parse(fs.readFileSync(path.join(root,'examples/oee_investigation/oee_flow.json'),'utf8'));
  const id='browser-layout-'+process.pid+'-'+Date.now();
  const dir=path.resolve(process.env.LENS_BROWSER_TRACE_DIR||path.join(root,'traces/studio')); fs.mkdirSync(dir,{recursive:true});
  const filename=path.join(dir,id+'.jsonl');
  const graph={name:'Replay-only browser OEE layout fixture',entry:spec.entry,nodes:Object.entries(spec.nodes).map(([name,n])=>({name,description:n.desc,tags:[n.kind]})),channels:[{name:'approval',reducer:'overwrite'}],edges:[],conditional_edges:[]};
  for(const [source,dest] of Object.entries(spec.edges)){if(typeof dest==='string'||Array.isArray(dest)){for(const target of [dest].flat())graph.edges.push({source,target});}else graph.conditional_edges.push({source,router:dest.condition,mapping:dest.then,candidates:Object.keys(dest.then),descriptions:dest.then});}
  const approval={prompt:'Approve release?\nPlease review:\n- First item\n- Second item',nested:[{text:'Tabs\tand newline\nFINAL_SENTENCE '+ 'long '.repeat(30)}],literal:'C:\\new\\test'};
  const events=[]; const emit=(kind,data,superstep=0)=>events.push({seq:events.length,ts:Date.now()/1000,run_id:id,thread_id:'browser-layout-fixture',superstep,kind,data});
  emit('run_start',{graph,inputs:{approval},config:{}},-1);
  emit('superstep_start',{index:0,nodes:['shift_approval']});
  emit('node_start',{node:'shift_approval',input:{approval}});
  emit('node_end',{node:'shift_approval',writes:{approval},duration_ms:1});
  emit('state_merge',{state:{approval},changed_channels:['approval'],diff:{approval:{before:approval,after:approval}},patches:{}});
  emit('interrupt',{node:'shift_approval',payload:approval,checkpoint_id:'browser-cp'});
  emit('run_end',{status:'interrupted',state:{approval},supersteps:1});
  fs.writeFileSync(filename,events.map(e=>JSON.stringify(e)).join('\n')+'\n',{flag:'wx'});
  return {id,filename};
}
async function lens(cdp,f) {
  for(const width of [768,1440]) {
    await viewport(cdp,width);await navigate(cdp,base+'/lens?studio='+encodeURIComponent(f.id),'#graphWrap');
    await until(()=>cdp.evaluate('document.querySelectorAll("#graph [data-node]").length >= 10 && !document.body.classList.contains("prism-loading") && !document.body.classList.contains("prisming")'),'Lens fixture loaded');
    const fit=await cdp.evaluate(`(() => {const wrap=document.querySelector('#graphWrap').getBoundingClientRect();const nodes=[...document.querySelectorAll('#graph [data-node]')].filter(e=>e.getAttribute('data-node')!=='__end__');return {viewport:{width:innerWidth,height:innerHeight},documentWidth:document.documentElement.scrollWidth,wrap:{left:wrap.left,right:wrap.right,top:wrap.top,bottom:wrap.bottom},nodes:nodes.map(e=>{const r=e.getBoundingClientRect();return {name:e.getAttribute('data-node'),left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height}})};})()`);
    record(`lens ${width}: all ten OEE nodes inside graph viewport`,fit.nodes.length===10&&fit.nodes.every(n=>n.width>0&&n.height>0&&n.left>=Math.max(0,fit.wrap.left)-1&&n.right<=Math.min(fit.viewport.width,fit.wrap.right)+1&&n.top>=Math.max(0,fit.wrap.top)-1&&n.bottom<=Math.min(fit.viewport.height,fit.wrap.bottom)+1),fit);
    await screenshot(cdp,`lens-${width}`);
    const readable=await cdp.evaluate(`(() => {const pane=document.querySelector('[data-pane="state"]');const values=[...pane.querySelectorAll('*')].filter(e=>e.childElementCount===0&&e.textContent.includes('Approve release?'));return {values:values.map(e=>({text:e.textContent,whiteSpace:getComputedStyle(e).whiteSpace,height:e.getBoundingClientRect().height,lineHeight:getComputedStyle(e).lineHeight})),text:pane.innerText,raw:[...pane.querySelectorAll('details')].map(e=>({open:e.open,text:e.querySelector('summary')?.textContent}))};})()`);
    record(`lens ${width}: approval Inspector preserves real multiline readable text`,readable.values.some(v=>v.text.includes('\nPlease review:\n')&&['pre-wrap','pre','break-spaces'].includes(v.whiteSpace)&&v.height>30)&&readable.text.includes('FINAL_SENTENCE')&&readable.raw.some(r=>!r.open),readable);
    const button=await cdp.evaluate(`(() => {const r=document.querySelector('#zoomStep').getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2};})()`);
    await cdp.call('Input.dispatchMouseEvent',{type:'mouseMoved',...button});
    await cdp.call('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...button});
    await cdp.call('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...button});
    await cdp.evaluate('new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))');
    const focus=await cdp.evaluate(`(() => {const wrap=document.querySelector('#graphWrap').getBoundingClientRect(),node=document.querySelector('#graph [data-node="shift_approval"]').getBoundingClientRect();return {disabled:document.querySelector('#zoomStep').disabled,ioHidden:document.querySelector('#ioBubble').hidden,zoom:document.querySelector('#zoomReset').textContent,wrap:{left:wrap.left,right:wrap.right,top:wrap.top,bottom:wrap.bottom},node:{left:node.left,right:node.right,top:node.top,bottom:node.bottom,width:node.width},cursor:document.querySelector('#range').value};})()`);
    record(`lens ${width}: current superstep zoom is readable and centered`,!focus.disabled&&focus.ioHidden&&parseInt(focus.zoom)>=100&&focus.node.left>=focus.wrap.left&&focus.node.right<=focus.wrap.right&&focus.node.top>=focus.wrap.top&&focus.node.bottom<=focus.wrap.bottom,focus);
    await screenshot(cdp,`lens-${width}-current-step`);
    await cdp.evaluate(`document.querySelector('#zoomReset').click()`);
    const reset=await cdp.evaluate(`({zoom:document.querySelector('#zoomReset').textContent,cursor:document.querySelector('#range').value})`);
    record(`lens ${width}: Fit restores overview without moving replay cursor`,parseInt(reset.zoom)<100&&reset.cursor===focus.cursor,reset);
  }
}
async function compare(cdp) {
  const response=await fetch(base+'/api/studio_traces'); const data=await response.json();
  const fork=data.runs?.find(r=>r.parent_run_id&&data.runs.some(p=>p.run_id===r.parent_run_id));
  if(!fork){skip('Compare parent A / fork B','No actual parent/fork pair in existing server session; no mock result fabricated or Studio mutation attempted.');return;}
  const parent=fork.parent_run_id;
  await viewport(cdp,1440);await navigate(cdp,base+'/compare?a='+encodeURIComponent(fork.run_id)+'&b='+encodeURIComponent(parent),'#selA');
  await until(()=>cdp.evaluate('document.querySelector("#selA").options.length >= 2'),'Compare runs');
  const pair=await cdp.evaluate(`({a:document.querySelector('#selA').value,b:document.querySelector('#selB').value,text:document.body.innerText})`);
  record('Compare parent A / fork B even with reverse URL',pair.a===parent&&pair.b===fork.run_id,{...pair,expected:{a:parent,b:fork.run_id}});
  await screenshot(cdp,'compare-parent-fork');
}
(async()=>{
  fs.mkdirSync(output,{recursive:true}); let chrome,cdp,profile,f;
  try {
    if(typeof WebSocket!=='function')throw new Error('Native WebSocket missing: use Node >=22.');
    if(!fs.existsSync(chromePath))throw new Error('Chrome not found: set CHROME_PATH (no automatic installation).');
    const health=await fetch(base+'/studio');if(!health.ok)throw new Error('Existing Studio server returned HTTP '+health.status);
    profile=fs.mkdtempSync(path.join(os.tmpdir(),'lens-browser-'));
    chrome=spawn(chromePath,['--headless=new','--remote-debugging-port=0','--user-data-dir='+profile,'--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-extensions','about:blank'],{stdio:['ignore','ignore','pipe']});
    let chromeError='';chrome.stderr.on('data',d=>{chromeError=(chromeError+d.toString()).slice(-10000)});
    chrome.on('error',e=>{chromeError=e.message});
    const portfile=path.join(profile,'DevToolsActivePort');
    const port=await until(()=>fs.existsSync(portfile)?Number(fs.readFileSync(portfile,'utf8').split('\n')[0]):false,'Chrome debugger port '+chromeError);
    const target=await (await fetch('http://127.0.0.1:'+port+'/json/new?about:blank',{method:'PUT'})).json();
    cdp=new CDP(target.webSocketDebuggerUrl);await cdp.call('Page.enable');await cdp.call('Runtime.enable');
    await viewport(cdp,390);await navigate(cdp,base+'/studio','.welcome-head h2');
    const defaults=await cdp.evaluate(`({stored:localStorage.getItem('lens-lang'),title:document.querySelector('.welcome-head h2').textContent})`);
    record('fresh isolated profile defaults to Chinese',(!defaults.stored||defaults.stored==='zh')&&/[\u3400-\u9fff]/.test(defaults.title),defaults);
    await cdp.evaluate(`localStorage.setItem('lens-lang','en')`);await navigate(cdp,base+'/studio','.welcome-head h2');
    const persisted=await cdp.evaluate(`({stored:localStorage.getItem('lens-lang'),title:document.querySelector('.welcome-head h2').textContent})`);
    record('explicit English survives reload',persisted.stored==='en'&&!/[\u3400-\u9fff]/.test(persisted.title),persisted);
    for(const width of [320,390,768,1440])for(const lang of ['zh','en'])await studio(cdp,width,lang);
    f=fixture();await lens(cdp,f);await compare(cdp);
  }catch(e){record('browser regression execution',false,{error:e.stack});}
  finally {
    if(f)fs.rmSync(f.filename,{force:true});
    if(cdp){try{await cdp.call('Browser.close')}catch{}cdp.close();}
    if(chrome&&chrome.exitCode===null){await Promise.race([new Promise(r=>chrome.once('exit',r)),pause(3000)]);if(chrome.exitCode===null){chrome.kill();await Promise.race([new Promise(r=>chrome.once('exit',r)),pause(3000)]);}}
    if(profile){for(let i=0;i<20;i++){try{fs.rmSync(profile,{recursive:true,force:true});break}catch(e){if(i===19)record('isolated Chrome profile cleanup',false,{error:e.message});await pause(150)}}}
    const summary={base,chromePath,generatedAt:new Date().toISOString(),counts:Object.fromEntries(['PASS','FAIL','SKIP'].map(s=>[s,results.filter(r=>r.status===s).length])),scope:'Actual server + isolated real Chrome, replay-only temporary OEE-shaped fixture; does not test backend OEE execution.',results};
    fs.writeFileSync(path.join(output,'report.json'),JSON.stringify(summary,null,2)+'\n');console.log('SUMMARY',JSON.stringify(summary.counts),'Report:',path.join(output,'report.json'));
    process.exitCode=summary.counts.FAIL?1:0;
  }
})();
