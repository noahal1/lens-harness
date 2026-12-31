/* Real Chrome, real make_server(port=0), isolated fixture/profile; no npm deps.
 * Run after building Studio: node tests/test_logo_browser.cjs
 * Only reads pages/assets and clicks existing home links; never submits a run.
 * Optional LOGO_REFERENCE_PATH compares the supplied original SVG byte-for-byte.
 */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {spawn} = require('node:child_process');
const root = path.resolve(__dirname, '..');
const output = path.join(root, '.lens-test-tmp', 'logo-browser');
const logoPath = path.join(root, 'lens_harness', 'web', 'assets', 'logo.svg');
const suppliedSVG = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <rect width="512" height="512" rx="112" fill="#17181c"/>
  <circle cx="256" cy="256" r="140" fill="none" stroke="#f3ead9" stroke-width="44"/>
  <path d="M116 256 H256 M256 256 L340 172 M256 256 L340 340" fill="none" stroke="#f3ead9" stroke-width="44" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="256" cy="256" r="24" fill="#e0951a"/>
</svg>
`;
const chromePath = process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const results = [], requests = [];
function record(name, ok, evidence) { results.push({name,status:ok?'PASS':'FAIL',evidence}); console.log(ok?'PASS':'FAIL',name,JSON.stringify(evidence)); }
async function until(fn,label,ms=15000) { const start=Date.now(); while(Date.now()-start<ms) { const value=await fn(); if(value)return value; await pause(100); } throw new Error('Timeout: '+label); }
class CDP {
  constructor(url) {
    this.ws=new WebSocket(url);this.id=0;this.pending=new Map();
    this.ready=new Promise((resolve,reject)=>{this.ws.addEventListener('open',resolve,{once:true});this.ws.addEventListener('error',reject,{once:true});});
    this.ws.addEventListener('message',e=>{const m=JSON.parse(e.data),p=this.pending.get(m.id);if(p){this.pending.delete(m.id);clearTimeout(p.timer);m.error?p.reject(new Error(JSON.stringify(m.error))):p.resolve(m.result);}if(m.method==='Network.requestWillBeSent'){const r=m.params.request;let cmd=null;try{cmd=JSON.parse(r.postData||'null')?.cmd||null;}catch{}requests.push({method:r.method,url:r.url,cmd});}});
  }
  async call(method,params={}) { await this.ready;const id=++this.id;return new Promise((resolve,reject)=>{const timer=setTimeout(()=>{this.pending.delete(id);reject(new Error('CDP timeout: '+method));},15000);this.pending.set(id,{resolve,reject,timer});this.ws.send(JSON.stringify({id,method,params}));}); }
  async evaluate(expression) { const r=await this.call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw new Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value; }
}
async function click(cdp,selector) {
  const point=await cdp.evaluate(`(() => {const el=document.querySelector(${JSON.stringify(selector)});if(!el)throw new Error('Missing click target');const r=el.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;return {x,y,reachable:!!document.elementFromPoint(x,y)?.closest(${JSON.stringify(selector)})};})()`);
  if(!point.reachable)throw new Error('Home link obscured: '+JSON.stringify(point));
  await cdp.call('Input.dispatchMouseEvent',{type:'mousePressed',x:point.x,y:point.y,button:'left',clickCount:1});
  await cdp.call('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x,y:point.y,button:'left',clickCount:1});
}
const serverCode = `
import json, os, sys, threading
from lens_harness.events import Emitter, JsonlSink, RUN_START, RUN_END
from lens_harness.serve import make_server
directory = sys.argv[1]
os.chdir(directory)
graph = {"name":"logo-fixture","entry":"done","nodes":[{"name":"done","tags":[]}],"edges":[{"source":"done","target":"__end__"}],"conditional_edges":[],"channels":[]}
with JsonlSink(directory, "logo") as sink:
    e = Emitter(sink, run_id="r_logo_browser")
    e.emit(RUN_START, graph=graph, inputs={})
    e.emit(RUN_END, status="complete", supersteps=0, final_state={})
server = make_server(sink.path, port=0)
threading.Thread(target=server.serve_forever, daemon=True).start()
print(json.dumps({"port":server.server_address[1]}), flush=True)
try: sys.stdin.readline()
finally: server.shutdown(); server.server_close()
`;
async function stop(child) { if(!child||child.exitCode!==null)return;child.kill();await Promise.race([new Promise(resolve=>child.once('exit',resolve)),pause(3000)]); }
async function headerEvidence(cdp,brandSelector) {
  return cdp.evaluate(`(() => {
    const header=document.querySelector('header'),brand=document.querySelector(${JSON.stringify(brandSelector)}),image=brand.querySelector('img');
    const box=e=>{const r=e.getBoundingClientRect();return {left:r.left,top:r.top,right:r.right,bottom:r.bottom,width:r.width,height:r.height};};
    const visible=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.visibility!=='hidden'&&s.display!=='none'&&!e.closest('details:not([open]) .header-menu-items')&&!e.closest('details:not([open]) .contract-body');};
    const controls=[...header.querySelectorAll('a,button,summary')].filter(visible).map(e=>({label:e.innerText||e.getAttribute('aria-label')||e.id,bounds:box(e)}));
    const overlaps=[];for(let i=0;i<controls.length;i++)for(let j=i+1;j<controls.length;j++){const a=controls[i],b=controls[j];if(Math.min(a.bounds.right,b.bounds.right)-Math.max(a.bounds.left,b.bounds.left)>0.5&&Math.min(a.bounds.bottom,b.bounds.bottom)-Math.max(a.bounds.top,b.bounds.top)>0.5)overlaps.push([a.label,b.label]);}
    return {viewport:innerWidth,header:box(header),brand:{text:brand.innerText,href:brand.getAttribute('href'),bounds:box(brand)},image:image?{src:image.getAttribute('src'),complete:image.complete,naturalWidth:image.naturalWidth,naturalHeight:image.naturalHeight,bounds:box(image),background:getComputedStyle(image).backgroundColor}:null,controls,overlaps,background:getComputedStyle(header).backgroundColor,colorScheme:getComputedStyle(document.documentElement).colorScheme,language:localStorage.getItem('lens-lang')};
  })()`);
}
(async()=>{
  let server,chrome,cdp,scratch;
  try {
    if(!fs.existsSync(chromePath))throw new Error('Chrome not found; no automatic installation');
    const original=fs.readFileSync(logoPath),svg=original.toString('utf8');
    const digest=crypto.createHash('sha256').update(original).digest('hex');
    record('canonical SVG exactly preserves supplied shape/hex/512 viewBox bytes',original.equals(Buffer.from(suppliedSVG)),{bytes:original.length,sha256:digest,viewBox:/<svg\b[^>]*viewBox=["']0 0 512 512["']/.test(svg)});
    if(process.env.LOGO_REFERENCE_PATH){const reference=fs.readFileSync(process.env.LOGO_REFERENCE_PATH);record('exact supplied original SVG bytes',reference.equals(original),{referenceBytes:reference.length,canonicalBytes:original.length});}
    const readme=fs.readFileSync(path.join(root,'README.md'),'utf8');
    const intro=readme.slice(0,2000),readmeTag=intro.match(/<img\b[^>]*src=["']([^"']*logo\.svg)["'][^>]*>/i);
    record('README top centered 120px canonical logo',!!readmeTag&&readmeTag[1]==='lens_harness/web/assets/logo.svg'&&/width=["']120["']/.test(readmeTag[0])&&/<p\b[^>]*align=["']center["']/.test(intro)&&fs.statSync(path.join(root,readmeTag[1])).isFile(),{tag:readmeTag?.[0]||null});
    fs.mkdirSync(output,{recursive:true});scratch=fs.mkdtempSync(path.join(output,'fixture-'));const profile=path.join(scratch,'chrome-profile');
    server=spawn(process.env.PYTHON_LAUNCHER||'py',['-3','-u','-c',serverCode,scratch],{cwd:root,stdio:['pipe','pipe','pipe']});
    let serverOutput='',serverError='';server.stdout.on('data',chunk=>serverOutput+=chunk);server.stderr.on('data',chunk=>serverError=(serverError+chunk).slice(-8000));
    const port=await until(()=>{if(server.exitCode!==null)throw new Error('Fixture server failed: '+serverError);const line=serverOutput.split('\n').find(line=>line.startsWith('{'));return line?JSON.parse(line).port:false;},'ephemeral fixture server');
    const origin='http://127.0.0.1:'+port;
    const assetResponse=await fetch(origin+'/assets/logo.svg'),asset=Buffer.from(await assetResponse.arrayBuffer());
    record('real server canonical SVG 200/MIME/exact bytes',assetResponse.status===200&&assetResponse.headers.get('content-type')==='image/svg+xml'&&asset.equals(original),{status:assetResponse.status,mime:assetResponse.headers.get('content-type'),bytes:asset.length,exactBytes:asset.equals(original)});
    chrome=spawn(chromePath,['--headless=new','--remote-debugging-port=0','--user-data-dir='+profile,'--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-extensions','about:blank'],{stdio:['ignore','ignore','pipe']});
    let chromeError='';chrome.stderr.on('data',chunk=>chromeError=(chromeError+chunk).slice(-4000));
    const portFile=path.join(profile,'DevToolsActivePort'),debugPort=await until(()=>fs.existsSync(portFile)?Number(fs.readFileSync(portFile,'utf8').split('\n')[0]):false,'Chrome debugger '+chromeError);
    const target=await(await fetch('http://127.0.0.1:'+debugPort+'/json/new?about:blank',{method:'PUT'})).json();
    cdp=new CDP(target.webSocketDebuggerUrl);await cdp.call('Page.enable');await cdp.call('Runtime.enable');await cdp.call('Network.enable',{maxPostDataSize:16384});
    for(const width of [1440,390])for(const page of ['studio','lens'])for(const language of ['zh','en'])for(const scheme of ['dark','light']) {
      const label=page+' '+width+' '+language+' '+scheme,selector=page==='studio'?'.hdr-brand':'.brand';
      await cdp.call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
      await cdp.call('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:scheme}]});
      const languageScript=await cdp.call('Page.addScriptToEvaluateOnNewDocument',{source:'localStorage.setItem("lens-lang",'+JSON.stringify(language)+')'});
      await cdp.call('Page.navigate',{url:origin+'/'+page});
      await until(()=>cdp.evaluate(`Boolean(document.querySelector(${JSON.stringify(selector)})?.querySelector('img')?.complete)`),'brand rendered '+label);
      if(page==='lens')await until(()=>cdp.evaluate('window.LENS_DEBUG?.S.events.length===2 && !document.body.classList.contains("prism-loading") && !document.body.classList.contains("prisming")'),'replay settled '+label);
      await cdp.call('Page.removeScriptToEvaluateOnNewDocument',{identifier:languageScript.identifier});
      await cdp.evaluate('document.fonts.ready.then(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))))');
      const evidence=await headerEvidence(cdp,selector),im=evidence.image,b=evidence.brand.bounds;
      // Supplied SVG has a viewBox but no intrinsic width/height: Chrome can
      // report 300px natural dimensions. Do not mutate the original to force 512.
      record(label+': canonical 28px unbroken brand image/full name/home href',im&&im.src==='/assets/logo.svg'&&im.complete&&im.naturalWidth>0&&im.naturalWidth===im.naturalHeight&&Math.abs(im.bounds.width-28)<0.1&&Math.abs(im.bounds.height-28)<0.1&&evidence.brand.text.includes('lens-harness')&&evidence.brand.href==='/',evidence);
      record(label+': brand and visible operation controls within header, no overlaps',b.left>=0&&b.right<=width+0.5&&b.top>=evidence.header.top&&b.bottom<=evidence.header.bottom+0.5&&evidence.controls.every(c=>c.bounds.left>=-0.5&&c.bounds.right<=width+0.5&&c.bounds.top>=evidence.header.top-0.5&&c.bounds.bottom<=evidence.header.bottom+0.5)&&evidence.overlaps.length===0,{header:evidence.header,controls:evidence.controls,overlaps:evidence.overlaps});
      const favicon=await cdp.evaluate(`(async()=>{const link=document.querySelector('link[rel~="icon"]');if(!link)return null;const r=await fetch(link.href);return {href:link.getAttribute('href'),type:link.type,status:r.status,mime:r.headers.get('content-type')};})()`);
      record(label+': SVG favicon link fetches successfully',favicon?.href==='/assets/logo.svg'&&favicon.status===200&&favicon.mime==='image/svg+xml',favicon);
      if(width===390){const png=await cdp.call('Page.captureScreenshot',{format:'png',captureBeyondViewport:false,clip:{x:0,y:0,width,height:Math.min(250,Math.ceil(evidence.header.bottom+24)),scale:1}});fs.writeFileSync(path.join(output,page+'-'+width+'-'+language+'-'+scheme+'-header.png'),Buffer.from(png.data,'base64'));}
      if(scheme==='light')record(label+': image has no extra CSS background (fixed dark app, light media)',im.background==='rgba(0, 0, 0, 0)',{imageBackground:im.background,headerBackground:evidence.background,colorScheme:evidence.colorScheme});
      await click(cdp,selector);
      await until(()=>cdp.evaluate('location.pathname==="/" && Boolean(document.querySelector(".studio-header .hdr-brand img"))'),'existing Studio home navigation '+label);
      record(label+': actual brand click reaches existing Studio home',true,{pathname:await cdp.evaluate('location.pathname')});
    }
    // A white surround is a visual asset check only, not a claim of app light-theme support.
    await cdp.call('Emulation.setDeviceMetricsOverride',{width:390,height:240,deviceScaleFactor:1,mobile:false});
    await cdp.call('Page.navigate',{url:origin+'/assets/logo.svg'});
    await until(()=>cdp.evaluate('document.querySelector("svg")!==null'),'standalone SVG');
    const shapes=await cdp.evaluate(`(()=>{const svg=document.querySelector('svg');return {viewBox:svg.getAttribute('viewBox'),elements:[...svg.querySelectorAll('*')].map(e=>({tag:e.tagName,attributes:Object.fromEntries([...e.attributes].map(a=>[a.name,a.value]))}))};})()`);
    record('SVG shape/hex evidence',shapes.viewBox==='0 0 512 512'&&shapes.elements.length>0,shapes);
    await cdp.evaluate(`document.documentElement.style.background='#fff';document.body&&(document.body.style.background='#fff');document.querySelector('svg').style.cssText='width:120px;height:120px;margin:24px;display:block;background:transparent'`);
    const png=await cdp.call('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});fs.writeFileSync(path.join(output,'logo-white-surround.png'),Buffer.from(png.data,'base64'));
    // Studio transports its boot-time read commands over POST. Distinguish
    // those from mutation/run commands instead of treating every POST as a write.
    const readCommands=new Set(['get_spec','templates','llm_status','plugins','list_tools','kb_docs','kg_triples','vars','portfolio_status']);
    const safe=r=>['GET','HEAD'].includes(r.method)||(r.method==='POST'&&new URL(r.url).pathname==='/api/studio'&&readCommands.has(r.cmd));
    const commandCounts={};for(const r of requests)if(r.method==='POST')commandCounts[r.cmd||'unknown']=(commandCounts[r.cmd||'unknown']||0)+1;
    record('browser issued no mutation/run/model requests (Studio boot reads use POST)',requests.every(safe),{requests:requests.length,bootReadCommands:commandCounts,nonReads:requests.filter(r=>!safe(r))});
  } catch(error) { record('browser test execution',false,{error:error.stack}); }
  finally {
    if(cdp){try{await cdp.call('Browser.close')}catch{}cdp.ws.close();}
    await stop(chrome);if(server&&server.exitCode===null)server.stdin.end('\n');
    if(server&&server.exitCode===null)await Promise.race([new Promise(resolve=>server.once('exit',resolve)),pause(3000)]);await stop(server);
    if(scratch)for(let attempt=0;attempt<20;attempt++){try{fs.rmSync(scratch,{recursive:true,force:true});break;}catch(error){if(attempt===19)record('isolated fixture/profile cleanup',false,{error:error.message});await pause(150);}}
    fs.mkdirSync(output,{recursive:true});const summary={counts:{PASS:results.filter(r=>r.status==='PASS').length,FAIL:results.filter(r=>r.status==='FAIL').length},results};fs.writeFileSync(path.join(output,'report.json'),JSON.stringify(summary,null,2)+'\n');console.log('SUMMARY',JSON.stringify(summary.counts));process.exitCode=summary.counts.FAIL?1:0;
  }
})();
