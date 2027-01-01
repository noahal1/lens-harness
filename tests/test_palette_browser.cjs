/* Real make_server + isolated Chrome CDP; no npm deps, no user run or model calls.
 * Run only after the Studio build: node tests/test_palette_browser.cjs
 * Fixtures execute the local Python kernel and its real fork API, never fake DOM.
 */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {spawn} = require('node:child_process');
const root = path.resolve(__dirname, '..');
const output = path.join(root, '.lens-test-tmp', 'palette-browser');
const chromePath = process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const results = [], requests = [], exceptions = [], screenshots = [], uncovered = [];
// Independent, fixed design expectations: never read the product CSS to derive these.
const HEX = {bg:'#17181c',panel:'#1f2026',border:'#2c2e36',ink:'#f3ead9',secondary:'#a49e90',orange:'#e0951a',cyan:'#67c7c2',neutral:'#25262d'};
function record(name, ok, evidence) { results.push({name,status:ok?'PASS':'FAIL',evidence}); console.log(ok?'PASS':'FAIL',name,JSON.stringify(evidence)); }
async function until(fn,label,ms=20000) { const start=Date.now(); while(Date.now()-start<ms) { const value=await fn(); if(value)return value; await pause(100); } throw new Error('Timeout: '+label); }
class CDP {
  constructor(url) {
    this.ws=new WebSocket(url);this.id=0;this.pending=new Map();
    this.ready=new Promise((resolve,reject)=>{this.ws.addEventListener('open',resolve,{once:true});this.ws.addEventListener('error',reject,{once:true});});
    this.ws.addEventListener('message',e=>{const m=JSON.parse(e.data),p=this.pending.get(m.id);if(p){this.pending.delete(m.id);clearTimeout(p.timer);m.error?p.reject(new Error(JSON.stringify(m.error))):p.resolve(m.result);}
      if(m.method==='Runtime.exceptionThrown')exceptions.push(m.params.exceptionDetails);
      if(m.method==='Network.requestWillBeSent'){const r=m.params.request;let cmd=null;try{cmd=JSON.parse(r.postData||'null')?.cmd||null;}catch{}requests.push({method:r.method,url:r.url,cmd});}
    });
  }
  async call(method,params={}) { await this.ready;const id=++this.id;return new Promise((resolve,reject)=>{const timer=setTimeout(()=>{this.pending.delete(id);reject(new Error('CDP timeout: '+method));},15000);this.pending.set(id,{resolve,reject,timer});this.ws.send(JSON.stringify({id,method,params}));}); }
  async evaluate(expression) { const r=await this.call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw new Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value; }
}
const serverCode = `
import json, os, sys, threading
from typing import TypedDict
from lens_harness.graph import StateGraph, END
from lens_harness.checkpoint import CheckpointStore
from lens_harness.runtime import Runtime, RunConfig
from lens_harness.events import JsonlSink
from lens_harness.serve import make_server
folder = sys.argv[1]
os.chdir(folder)
class State(TypedDict):
    text: str
g = StateGraph(State, name='palette-local-fixture')
g.add_node('seed', lambda state, ctx: {'text': state['text']})
g.add_node('writer', lambda state, ctx: {'text': state['text'] + '-written'})
g.set_entry('seed')
g.add_edge('seed', 'writer')
g.add_edge('writer', END)
compiled = g.compile()
store = CheckpointStore(os.path.join(folder, 'checkpoints'))
with JsonlSink(folder, 'parent') as sink:
    parent_path = sink.path
    Runtime(compiled, store, sink).invoke({'text':'parent'}, RunConfig(thread_id='palette'))
with open(parent_path, encoding='utf-8') as f:
    events = [json.loads(line) for line in f if line.strip()]
cp = next(e['data']['checkpoint_id'] for e in events if e['kind']=='checkpoint_created')
with JsonlSink(folder, 'child') as sink:
    child_path = sink.path
    Runtime(compiled, store, sink).fork(cp, patch={'text':'fork'}, next_nodes=['writer'])
server = make_server(parent_path, compare_path=child_path, port=0)
threading.Thread(target=server.serve_forever, daemon=True).start()
print(json.dumps({'port':server.server_address[1], 'a':'parent.jsonl', 'b':'child.jsonl', 'checkpoint':cp}), flush=True)
try: sys.stdin.readline()
finally: server.shutdown(); server.server_close()
`;
function exited(child) { return !child || child.exitCode!==null || child.signalCode!==null; }
async function stop(child) { if(exited(child))return;child.kill();await Promise.race([new Promise(resolve=>child.once('exit',resolve)),pause(3000)]);if(!exited(child))throw new Error('Child failed to terminate: '+child.pid); }
async function styles(cdp,selectors) {
  return cdp.evaluate(`(() => {
    const hex = v => {const m=v.match(/^rgb\\(\\s*(\\d+),\\s*(\\d+),\\s*(\\d+)\\s*\\)$/);return m?'#'+m.slice(1).map(x=>Number(x).toString(16).padStart(2,'0')).join(''):v;};
    const read=e=>{const s=getComputedStyle(e),r=e.getBoundingClientRect();return {text:e.textContent.trim().slice(0,120),tag:e.tagName,class:e.className,background:hex(s.backgroundColor),color:hex(s.color),border:hex(s.borderTopColor),borderRight:hex(s.borderRightColor),fill:hex(s.fill),stroke:hex(s.stroke),display:s.display,visible:r.width>0&&r.height>0&&s.visibility!=='hidden',href:e.getAttribute('href')};};
    return Object.fromEntries(${JSON.stringify(selectors)}.map(selector=>[selector,[...document.querySelectorAll(selector)].map(read)]));
  })()`);
}
async function capture(cdp,page,width,language) {
  const metrics=await cdp.call('Page.getLayoutMetrics');
  const height=Math.max(900,Math.ceil(metrics.cssContentSize?.height||metrics.contentSize.height));
  const png=await cdp.call('Page.captureScreenshot',{format:'png',captureBeyondViewport:true,clip:{x:0,y:0,width,height,scale:1}});
  const target=path.join(output,`${page}-${width}-${language}-full.png`);fs.writeFileSync(target,Buffer.from(png.data,'base64'));screenshots.push(target);
}
// Only local layout controls are exercised. Never select a template, run, init,
// configure a model, or mutate the API; Network's final read-only gate stays intact.
async function clickLocal(cdp,selector) {
  const allowed=['.sidebar-toggle','.library-close','.sb-search input','.sb-search-clear','.sb-stage-pill'];
  if(!allowed.some(s=>selector===s||selector.startsWith(s+':')))throw new Error('Not a local layout control: '+selector);
  const point=await cdp.evaluate(`(() => {const e=document.querySelector(${JSON.stringify(selector)});if(!e||e.disabled)throw new Error('Missing/disabled local control');e.scrollIntoView({block:'nearest'});const r=e.getBoundingClientRect();if(!e.checkVisibility()||r.width<=0||r.height<=0)throw new Error('Hidden local control');return {x:r.x+r.width/2,y:r.y+r.height/2};})()`);
  await cdp.call('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...point});
  await cdp.call('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...point});
  await cdp.evaluate('new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))');
}
async function studioHomeRegressions(cdp,label,width,language) {
  await until(()=>cdp.evaluate('Boolean(document.querySelector(".starter-card")) && Boolean(document.querySelector(".sb-cat"))'),'home templates '+label);
  const cards=await cdp.evaluate(`(() => {const items=[...document.querySelectorAll('.starter-card')];return {count:items.length,names:items.map(e=>e.querySelector('.sc-name')?.textContent.trim()),stages:items.map(e=>e.querySelector('.sc-meta .tpl-chip')?.textContent.trim()),stripCount:document.querySelectorAll('.lp-strip,.lp-stages,.lp-stage').length,head:document.querySelector('.starter-head > span')?.textContent.trim()};})()`);
  const expectedNames=['sequential','llm_tool_loop','approval','supervisor','oee_investigation'];
  record(label+': home has one five-stage learning route with unique real starter templates',cards.count===5&&cards.stripCount===0&&JSON.stringify(cards.names)===JSON.stringify(expectedNames)&&new Set(cards.names).size===5&&cards.stages.every((s,i)=>s?.startsWith('0'+(i+1)+' '))&&cards.head===(language==='zh'?'学习路线':'Learning path'),cards);
  const welcome=await cdp.evaluate(`(() => {const e=document.querySelector('.welcome-sub'),lines=new Map(),walker=document.createTreeWalker(e,NodeFilter.SHOW_TEXT);let n;while(n=walker.nextNode()){for(let i=0;i<n.textContent.length;i++){const c=n.textContent[i];if(!c.trim())continue;const range=document.createRange();range.setStart(n,i);range.setEnd(n,i+1);const r=range.getBoundingClientRect();if(r.width&&r.height){const y=Math.round(r.top*2)/2;lines.set(y,(lines.get(y)||'')+c);}}}return {text:e.textContent.trim(),lines:[...lines].sort((a,b)=>a[0]-b[0]).map(([top,text])=>({top,text,characters:[...text].length})),oldCopy:document.querySelector('.welcome-wrap')?.textContent.includes('全部摊开')};})()`);
  record(label+': welcome copy is concise and Chinese final line is not a single character',welcome.text===(language==='zh'?'看清每一步的状态、路由与检查点。':'Follow each state update, route, and checkpoint.')&&!welcome.oldCopy&&welcome.lines.length>0&&(language!=='zh'||welcome.lines.at(-1).characters>1),welcome);
  const header=await cdp.evaluate(`(() => {const rect=e=>{if(!e)return null;const r=e.getBoundingClientRect();return {left:r.left,right:r.right,top:r.top,bottom:r.bottom,width:r.width,height:r.height};};const h=document.querySelector('.studio-header'),meta=h?.querySelector('.hdr-meta'),actions=h?.querySelector('.hdr-actions'),chip=meta?.querySelector('.chip-spec'),model=actions?.querySelector('button.execution-banner'),status=document.querySelector('.header-run-status'),tools=document.querySelector('.result-tools');const inside=(a,b)=>!!a&&!!b&&a.width>0&&a.height>0&&a.left>=b.left-1&&a.right<=b.right+1&&a.top>=b.top-1&&a.bottom<=b.bottom+1;const overlaps=(a,b)=>!!a&&!!b&&Math.min(a.right,b.right)-Math.max(a.left,b.left)>1&&Math.min(a.bottom,b.bottom)-Math.max(a.top,b.top)>1;const hr=rect(h),cr=rect(chip),mr=rect(model),sr=rect(status),tr=rect(tools);return {header:hr,chip:cr,model:mr,status:sr,tools:tr,metaChildren:meta?.children.length,statusInHeader:!!h?.contains(status),statusInTools:!!tools?.contains(status),statusRole:status?.getAttribute('role'),statusText:status?.textContent.trim(),modelTitle:model?.getAttribute('title'),modelDisabled:model?.disabled,chipInHeader:inside(cr,hr),modelInHeader:inside(mr,hr),statusInBounds:inside(sr,tr),overlap:overlaps(cr,mr),groupsOverlap:overlaps(rect(meta),rect(actions))};})()`);
  record(label+': header separates graph and model controls and moves accessible run status into result tools',header.metaChildren===1&&!header.statusInHeader&&header.statusInTools&&header.statusRole==='status'&&header.statusText===(language==='zh'?'就绪':'Ready')&&!!header.modelTitle&&header.modelDisabled===false&&header.chipInHeader&&header.modelInHeader&&header.statusInBounds&&!header.overlap&&!header.groupsOverlap,header);
  let drawerOpened=false;
  const sidebar={};
  const state=()=>cdp.evaluate(`(() => {const groups=[...document.querySelectorAll('.sb-cat')],items=[...document.querySelectorAll('.sb-cat .tpl-card')];const painted=e=>e.checkVisibility()&&!e.closest('[inert]')&&!e.closest('details:not([open])');return {groups:groups.map(e=>({tag:e.tagName,open:e.open,summary:e.querySelector(':scope > summary.sb-cat-head')?.textContent.trim(),items:e.querySelectorAll('.tpl-card').length})),items:items.length,paintedItems:items.filter(painted).length,names:items.map(e=>e.querySelector('.tpl-id')?.textContent.trim()),query:document.querySelector('.sb-search input')?.value,active:[...document.querySelectorAll('.sb-stage-pill')].findIndex(e=>e.getAttribute('aria-pressed')==='true')};})()`);
  try {
    if(width===390){await clickLocal(cdp,'.sidebar-toggle');drawerOpened=true;await until(()=>cdp.evaluate('document.querySelector(".sidebar-toggle")?.getAttribute("aria-expanded")==="true"'),'open library drawer');}
    sidebar.default=await state();
    // Native summary activation only: do not set details.open or inject DOM.
    await cdp.evaluate('document.querySelector(".sb-cat > summary.sb-cat-head")?.click()');
    await until(()=>cdp.evaluate('document.querySelector(".sb-cat")?.open===true'),'summary opens category');sidebar.opened=await state();
    await cdp.evaluate('document.querySelector(".sb-cat > summary.sb-cat-head")?.click()');
    await until(()=>cdp.evaluate('document.querySelector(".sb-cat")?.open===false'),'summary closes category');sidebar.closed=await state();
    await clickLocal(cdp,'.sb-search input');await cdp.call('Input.insertText',{text:'sequential'});
    await until(()=>cdp.evaluate('document.querySelector(".sb-search-clear") && document.querySelector(".sb-search input")?.value==="sequential"'),'real React search input');sidebar.search=await state();
    await clickLocal(cdp,'.sb-search-clear');
    await until(()=>cdp.evaluate('document.querySelector(".sb-search input")?.value==="" && !document.querySelector(".sb-search-clear")'),'clear search');sidebar.cleared=await state();
    await clickLocal(cdp,'.sb-stage-pill:nth-of-type(2)');
    await until(()=>cdp.evaluate('document.querySelectorAll(".sb-stage-pill")[1]?.getAttribute("aria-pressed")==="true"'),'actual stage filter');sidebar.filtered=await state();
    await clickLocal(cdp,'.sb-stage-pill:first-of-type');
    await until(()=>cdp.evaluate('document.querySelector(".sb-stage-pill")?.getAttribute("aria-pressed")==="true"'),'reset to all stages');sidebar.reset=await state();
  } catch(error){sidebar.error=error.stack;}
  finally {
    if(drawerOpened){try{await clickLocal(cdp,'.library-close');await until(()=>cdp.evaluate('document.querySelector(".sidebar-toggle")?.getAttribute("aria-expanded")==="false"'),'restore closed library drawer');sidebar.drawerRestored=true;}catch(error){sidebar.restoreError=error.stack;}}
  }
  const collapsed=s=>s?.groups.length===5&&s.groups.every(g=>g.tag==='DETAILS'&&!!g.summary&&!g.open)&&s.items===17&&s.paintedItems===0&&s.active===0;
  record(label+': sidebar keeps 17 templates collapsed and native summary/search/stage controls restore defaults',!sidebar.error&&!sidebar.restoreError&&collapsed(sidebar.default)&&sidebar.opened?.groups.filter(g=>g.open).length===1&&sidebar.opened.paintedItems>0&&collapsed(sidebar.closed)&&sidebar.search?.query==='sequential'&&sidebar.search.names.includes('sequential')&&sidebar.search.groups.length>0&&sidebar.search.groups.every(g=>g.open)&&sidebar.search.paintedItems>0&&collapsed(sidebar.cleared)&&sidebar.filtered?.active===1&&sidebar.filtered.groups.length===1&&sidebar.filtered.groups.every(g=>g.open)&&sidebar.filtered.paintedItems>0&&collapsed(sidebar.reset)&&(width!==390||sidebar.drawerRestored),sidebar);
}
(async()=>{
  let server,chrome,cdp,scratch;
  try {
    if(!fs.existsSync(chromePath))throw new Error('Chrome not found; no automatic installation');
    fs.mkdirSync(output,{recursive:true});scratch=fs.mkdtempSync(path.join(output,'fixture-'));const profile=path.join(scratch,'chrome-profile');
    server=spawn(process.env.PYTHON_LAUNCHER||'py',['-3','-u','-c',serverCode,scratch],{cwd:root,stdio:['pipe','pipe','pipe']});
    let serverOutput='',serverError='';server.stdout.on('data',chunk=>serverOutput+=chunk);server.stderr.on('data',chunk=>serverError=(serverError+chunk).slice(-8000));server.on('error',error=>serverError+=error.message);
    const fixture=await until(()=>{if(server.exitCode!==null)throw new Error('Fixture server failed: '+serverError);const line=serverOutput.split('\n').find(line=>line.startsWith('{'));return line?JSON.parse(line):false;},'ephemeral fixture server');
    const origin='http://127.0.0.1:'+fixture.port;
    const diff=await(await fetch(origin+'/api/diff?a='+fixture.a+'&b='+fixture.b)).json();
    record('real local kernel parent/fork fixture with changed node payload',diff.a.trace===fixture.a&&diff.b.trace===fixture.b&&diff.b.parent_run_id===diff.a.run_id&&diff.entries.some(e=>e.status==='changed'&&e.kind==='node_end'),{a:diff.a,b:diff.b,first:diff.first_divergence,checkpoint:fixture.checkpoint});
    chrome=spawn(chromePath,['--headless=new','--remote-debugging-port=0','--user-data-dir='+profile,'--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-extensions','about:blank'],{stdio:['ignore','ignore','pipe']});
    let chromeError='';chrome.stderr.on('data',chunk=>chromeError=(chromeError+chunk).slice(-4000));chrome.on('error',error=>chromeError+=error.message);
    const portFile=path.join(profile,'DevToolsActivePort'),debugPort=await until(()=>fs.existsSync(portFile)?Number(fs.readFileSync(portFile,'utf8').split('\n')[0]):false,'Chrome debugger '+chromeError);
    const target=await(await fetch('http://127.0.0.1:'+debugPort+'/json/new?about:blank',{method:'PUT'})).json();
    cdp=new CDP(target.webSocketDebuggerUrl);await cdp.call('Page.enable');await cdp.call('Runtime.enable');await cdp.call('Network.enable',{maxPostDataSize:16384});
    for(const width of [1440,390])for(const page of ['studio','lens','compare'])for(const language of ['zh','en']) {
      const label=page+' '+width+' '+language,exceptionStart=exceptions.length;
      try {
        await cdp.call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
        const languageScript=await cdp.call('Page.addScriptToEvaluateOnNewDocument',{source:'localStorage.setItem("lens-lang",'+JSON.stringify(language)+')'});
        const route=page==='compare'?'/compare?a='+fixture.a+'&b='+fixture.b:'/'+page;
        await cdp.call('Page.navigate',{url:origin+route});
        await until(()=>cdp.evaluate(page==='studio'?'Boolean(document.querySelector(".welcome-mark"))':page==='lens'?'Boolean(window.LENS_DEBUG?.S.events.length) && !document.body.classList.contains("prism-loading") && !document.body.classList.contains("prisming")':'typeof DATA!=="undefined" && DATA && Boolean(document.querySelector(".pair .side-a .tag"))'),'rendered '+label);
        await cdp.call('Page.removeScriptToEvaluateOnNewDocument',{identifier:languageScript.identifier});
        await cdp.evaluate('document.fonts.ready.then(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))');
        const layout=await cdp.evaluate(`({width:innerWidth,document:document.documentElement.scrollWidth,body:document.body.scrollWidth,language:localStorage.getItem('lens-lang'),errors:[...document.querySelectorAll('.error-card,.plugerr')].filter(e=>e.getBoundingClientRect().width>0).map(e=>e.textContent),offenders:[...document.querySelectorAll('body *')].filter(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.position!=='fixed'&&s.visibility!=='hidden'&&(r.right>innerWidth+1||r.left< -1)&&!e.closest('[inert]');}).slice(0,15).map(e=>({tag:e.tagName,id:e.id,class:String(e.className),right:e.getBoundingClientRect().right}))})`);
        record(label+': renders without JS/UI errors or document horizontal overflow',exceptions.length===exceptionStart&&layout.errors.length===0&&layout.document<=width+1&&layout.body<=width+1&&layout.language===language,{...layout,exceptions:exceptions.slice(exceptionStart)});
        if(page==='studio') {
          const s=await styles(cdp,['.studio-page','.studio-sidebar','.welcome-head h2','.welcome-sub','#quickRun','.tpl-diff.beg','.tpl-diff.mid','.tpl-diff.adv','a[href="/docs"]','a[href="/overview/"]','.welcome-mark']);
          record(label+': global charcoal / panel / border / warm main / secondary',s['.studio-page'][0]?.background===HEX.bg&&s['.studio-page'][0]?.color===HEX.ink&&s['.studio-sidebar'][0]?.background===HEX.panel&&s['.studio-sidebar'][0]?.borderRight===HEX.border&&s['.welcome-head h2'][0]?.color===HEX.ink&&s['.welcome-sub'][0]?.color===HEX.secondary,s);
          record(label+': send is checkpoint orange',s['#quickRun'][0]?.background===HEX.orange,s['#quickRun']);
          const badges=['beg','mid','adv'].map(k=>({kind:k,items:s['.tpl-diff.'+k]}));
          record(label+': all three real difficulty badges use identical neutral styles',badges.every(b=>b.items.length>0&&b.items.every(x=>x.background===HEX.neutral&&x.color===HEX.secondary&&x.border===HEX.border)),badges);
          const logo=await cdp.evaluate(`(() => {const mark=document.querySelector('.welcome-mark'),img=mark?.querySelector('img');return {image:img?{src:img.getAttribute('src'),complete:img.complete,width:img.naturalWidth,height:img.naturalHeight}:null,oldSvgCount:mark?.querySelectorAll('svg').length};})()`);
          record(label+': welcome uses successfully loaded canonical logo, not old Prism SVG',logo.image?.src==='/assets/logo.svg'&&logo.image.complete&&logo.image.width>0&&logo.image.height>0&&logo.oldSvgCount===0,logo);
          const links=[...s['a[href="/docs"]'],...s['a[href="/overview/"]']];
          record(label+': existing navigation link text uses cyan',links.length>0&&links.every(x=>x.color===HEX.cyan),links);
          // currentColor is reported even on border:none. Reject only painted borders.
          const cyan=await cdp.evaluate(`(() => {const cyan='rgb(103, 199, 194)',bad=[],texts=[];for(const e of document.querySelectorAll('.studio-page *')){const s=getComputedStyle(e);const border=['Top','Right','Bottom','Left'].some(side=>s['border'+side+'Color']===cyan&&parseFloat(s['border'+side+'Width'])>0&&!['none','hidden'].includes(s['border'+side+'Style']));if(s.backgroundColor===cyan||border)bad.push({tag:e.tagName,class:String(e.className),background:s.backgroundColor,border:s.borderTopColor,width:s.borderTopWidth,style:s.borderTopStyle});if(s.color===cyan&&[...e.childNodes].some(n=>n.nodeType===3&&n.textContent.trim()))texts.push({tag:e.tagName,class:String(e.className),text:e.textContent.slice(0,80),link:!!e.closest('a,.starter-edit,.sb-diff-link,.msg-diff-link,.eval-act,.kbdoc-links')});}return {bad,texts};})()`);
          record(label+': cyan is text-link treatment, not badges/panels/borders',cyan.bad.length===0&&cyan.texts.every(x=>x.link),cyan);
          await studioHomeRegressions(cdp,label,width,language);
        } else if(page==='lens') {
          const cp=await styles(cdp,['#cpBadge','#cpBadge .cpb-ic','#cpBadge .cpb-ic svg','#cpBadge .cpb-next']);
          const icon=cp['#cpBadge .cpb-ic'];
          record(label+': real checkpoint icon is checkpoint orange',cp['#cpBadge'][0]?.visible&&icon.length>0&&icon.every(x=>x.color===HEX.orange)&&cp['#cpBadge .cpb-ic svg'].every(x=>x.color===HEX.orange),cp);
        } else {
          const s=await styles(cdp,['#meta .tpill.a .lbl','#meta .tpill.b .lbl','.pair .side-a .tag','.pair .side-b .tag']);
          record(label+': A parent cream / B fork orange and matching pair tags',s['#meta .tpill.a .lbl'][0]?.text.includes('Parent')&&s['#meta .tpill.a .lbl'][0]?.color===HEX.ink&&s['#meta .tpill.b .lbl'][0]?.text.includes('Fork')&&s['#meta .tpill.b .lbl'][0]?.color===HEX.orange&&s['.pair .side-a .tag'].length>0&&s['.pair .side-a .tag'].every(x=>x.color===HEX.ink)&&s['.pair .side-b .tag'].length>0&&s['.pair .side-b .tag'].every(x=>x.color===HEX.orange),s);
        }
        await capture(cdp,page,width,language);
      } catch(error) { record(label+': execution',false,{error:error.stack}); }
    }
    uncovered.push('Studio .msg-diff-link is absent in the empty welcome state. Cyan verified on existing real /docs and /overview/ anchors instead; no fake transcript or DOM node injected.');
    const reads=new Set(['get_spec','templates','llm_status','plugins','list_tools','kb_docs','kg_triples','vars','portfolio_status']);
    const safe=r=>['GET','HEAD'].includes(r.method)||(r.method==='POST'&&new URL(r.url).pathname==='/api/studio'&&reads.has(r.cmd));
    record('browser makes no user run / mutation / model requests',requests.every(safe),{count:requests.length,nonReads:requests.filter(r=>!safe(r)),commands:[...new Set(requests.filter(r=>r.cmd).map(r=>r.cmd))]});
  } catch(error) { record('browser test execution',false,{error:error.stack}); }
  finally {
    if(cdp){try{await cdp.call('Browser.close')}catch{}cdp.ws.close();}
    try{await stop(chrome);}catch(error){record('Chrome termination',false,{error:error.message});}
    if(server&&server.exitCode===null)server.stdin.end('\n');
    if(server&&server.exitCode===null)await Promise.race([new Promise(resolve=>server.once('exit',resolve)),pause(3000)]);
    try{await stop(server);}catch(error){record('server termination',false,{error:error.message});}
    let clean=!scratch;
    if(scratch)for(let attempt=0;attempt<20;attempt++){try{fs.rmSync(scratch,{recursive:true,force:true});clean=true;break;}catch(error){if(attempt===19)record('isolated fixture/profile cleanup',false,{error:error.message});await pause(150);}}
    record('all child processes stopped and isolated fixture/profile removed',clean&&exited(chrome)&&exited(server),{clean,chromeExit:chrome?.exitCode,serverExit:server?.exitCode});
    fs.mkdirSync(output,{recursive:true});const summary={counts:{PASS:results.filter(r=>r.status==='PASS').length,FAIL:results.filter(r=>r.status==='FAIL').length},matrix:{pages:3,widths:[1440,390],languages:['zh','en'],renderCases:12},expectations:HEX,uncovered,screenshots,results};fs.writeFileSync(path.join(output,'report.json'),JSON.stringify(summary,null,2)+'\n');console.log('SUMMARY',JSON.stringify(summary.counts));process.exitCode=summary.counts.FAIL?1:0;
  }
})();
