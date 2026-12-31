/* Real Chrome + isolated ephemeral replay servers, stdlib/native Node only.
 * node tests/test_trace_contract_browser.cjs
 * Never uses an existing profile, server, trace or runtime execution.
 */
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {spawn} = require('node:child_process');
const root = path.resolve(__dirname, '..');
const output = path.join(root, '.lens-test-tmp', 'trace-contract-browser');
const chromePath = process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const results = [];
function record(name, ok, evidence) { results.push({name, status:ok?'PASS':'FAIL', evidence}); console.log(ok?'PASS':'FAIL', name, JSON.stringify(evidence)); }
async function until(fn, label, ms=15000) { const start=Date.now(); while(Date.now()-start<ms) { const value=await fn(); if(value)return value; await pause(100); } throw new Error('Timeout: '+label); }
class CDP {
  constructor(url) {
    this.ws=new WebSocket(url); this.id=0; this.pending=new Map();
    this.ready=new Promise((resolve,reject)=>{this.ws.addEventListener('open',resolve,{once:true});this.ws.addEventListener('error',reject,{once:true});});
    this.ws.addEventListener('message',e=>{const m=JSON.parse(e.data),p=this.pending.get(m.id);if(p){this.pending.delete(m.id);clearTimeout(p.timer);m.error?p.reject(new Error(JSON.stringify(m.error))):p.resolve(m.result);}});
  }
  async call(method,params={}) { await this.ready;const id=++this.id;return new Promise((resolve,reject)=>{const timer=setTimeout(()=>{this.pending.delete(id);reject(new Error('CDP timeout: '+method));},15000);this.pending.set(id,{resolve,reject,timer});this.ws.send(JSON.stringify({id,method,params}));}); }
  async evaluate(expression) { const r=await this.call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw new Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value; }
}
async function click(cdp, selector) {
  const point=await cdp.evaluate(`(() => {const el=document.querySelector(${JSON.stringify(selector)});if(!el)throw new Error('Missing click target');el.scrollIntoView({block:'nearest'});const r=el.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;return {x,y,reachable:!!document.elementFromPoint(x,y)?.closest(${JSON.stringify(selector)})};})()`);
  if(!point.reachable)throw new Error('Click target obscured: '+selector+' '+JSON.stringify(point));
  await cdp.call('Input.dispatchMouseEvent',{type:'mousePressed',x:point.x,y:point.y,button:'left',clickCount:1});
  await cdp.call('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x,y:point.y,button:'left',clickCount:1});
}
const serverCode = `
import json, os, sys, threading
from lens_harness.events import Emitter, JsonlSink, RUN_START, RUN_END, SUPERSTEP_START, NODE_START, NODE_END, STATE_MERGE, CHECKPOINT_CREATED
from lens_harness.serve import make_server
directory = sys.argv[1]
graph = {"name":"contract-fixture","entry":"done","nodes":[{"name":"done","tags":[]}],"edges":[{"source":"done","target":"__end__"}],"conditional_edges":[],"channels":[{"name":"answer","reducer":"overwrite"}]}
with JsonlSink(directory, "native") as sink:
    e = Emitter(sink, run_id="r_contract_browser")
    e.emit(RUN_START, graph=graph, inputs={"answer":"before"})
    e.superstep = 0
    e.emit(SUPERSTEP_START, index=0, nodes=["done"])
    e.emit(CHECKPOINT_CREATED, checkpoint_id="cp_contract_fixture", parent_id=None, next_nodes=["done"], status="ready")
    e.emit(NODE_START, node="done", input={"answer":"before"})
    e.emit(NODE_END, node="done", writes={"answer":"after"}, duration_ms=1)
    e.emit(STATE_MERGE, patches={"done":{"answer":"after"}}, changed_channels=["answer"], state={"answer":"after"})
    e.emit(RUN_END, status="complete", supersteps=1, final_state={"answer":"after"})
with open(sink.path, encoding="utf-8") as source, open(os.path.join(directory,"legacy.jsonl"),"w",encoding="utf-8") as target:
    for line in source:
        raw=json.loads(line)
        for key in ("schema_version","source","completeness","redaction"): raw.pop(key,None)
        target.write(json.dumps(raw)+"\\n")
servers = [make_server(os.path.join(directory,name+".jsonl"),port=0) for name in ("native","legacy")]
for server in servers: threading.Thread(target=server.serve_forever,daemon=True).start()
print(json.dumps([server.server_address[1] for server in servers]),flush=True)
try: sys.stdin.readline()
finally:
    for server in servers: server.shutdown(); server.server_close()
`;
async function stop(child) { if(!child||child.exitCode!==null)return;child.kill();await Promise.race([new Promise(resolve=>child.once('exit',resolve)),pause(3000)]); }
(async()=>{
  let server,chrome,cdp,scratch,profile;
  try {
    if(!fs.existsSync(chromePath))throw new Error('Chrome not found; no automatic installation');
    fs.mkdirSync(output,{recursive:true});scratch=fs.mkdtempSync(path.join(output,'fixture-'));profile=path.join(scratch,'chrome-profile');
    server=spawn(process.env.PYTHON_LAUNCHER||'py',['-3','-u','-c',serverCode,scratch],{cwd:root,stdio:['pipe','pipe','pipe']});
    let serverOutput='',serverError='';server.stdout.on('data',chunk=>{serverOutput+=chunk});server.stderr.on('data',chunk=>{serverError+=chunk});
    const ports=await until(()=>{if(server.exitCode!==null)throw new Error('Replay server failed: '+serverError);const line=serverOutput.split('\n').find(line=>line.startsWith('['));return line?JSON.parse(line):false;},'ephemeral replay server');
    chrome=spawn(chromePath,['--headless=new','--remote-debugging-port=0','--user-data-dir='+profile,'--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-extensions','about:blank'],{stdio:['ignore','ignore','pipe']});
    let chromeError='';chrome.stderr.on('data',chunk=>{chromeError=(chromeError+chunk).slice(-4000)});
    const portFile=path.join(profile,'DevToolsActivePort');
    const port=await until(()=>fs.existsSync(portFile)?Number(fs.readFileSync(portFile,'utf8').split('\n')[0]):false,'Chrome debugger '+chromeError);
    const target=await(await fetch('http://127.0.0.1:'+port+'/json/new?about:blank',{method:'PUT'})).json();
    cdp=new CDP(target.webSocketDebuggerUrl);await cdp.call('Page.enable');await cdp.call('Runtime.enable');
    for(const width of [1440,390]) for(const [index,kind] of ['native','legacy'].entries()) for(const language of ['zh','en']) {
      await cdp.call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
      const languageScript=await cdp.call('Page.addScriptToEvaluateOnNewDocument',{source:'localStorage.setItem("lens-lang",'+JSON.stringify(language)+')'});
      await cdp.call('Page.navigate',{url:'http://127.0.0.1:'+ports[index]+'/lens'});
      try { await until(()=>cdp.evaluate('window.LENS_DEBUG && window.LENS_DEBUG.S.events.length === 7 && document.querySelector("#traceContractBody").innerHTML.length > 0'),'trace loaded '+kind); }
      catch(error) { const diagnostic=await cdp.evaluate('({events:window.LENS_DEBUG?.S.events,errors:window.__errs,text:document.body.innerText.slice(0,2500)})');throw new Error(error.message+' '+JSON.stringify(diagnostic)+' server: '+serverError); }
      await cdp.call('Page.removeScriptToEvaluateOnNewDocument',{identifier:languageScript.identifier});
      await until(()=>cdp.evaluate('!document.body.classList.contains("prism-loading") && !document.body.classList.contains("prisming")'),'loading overlay finished');
      await click(cdp, '#traceContractLabel');
      const evidence=await cdp.evaluate(`(() => {const body=document.querySelector('#traceContractBody'),box=body.getBoundingClientRect();return {open:document.querySelector('#traceContract').open,text:body.innerText,rows:[...body.querySelectorAll('dd')].map(e=>e.innerText),left:box.left,right:box.right,viewport:innerWidth,errors:window.__errs||[]};})()`);
      const label=kind+' '+width+' '+language;
      record(label+': real disclosure opens with four recorded fields',evidence.open&&evidence.rows.length===4,evidence);
      record(label+': truthful contract',kind==='native'?evidence.rows[0]==='1'&&evidence.rows[2].includes('partial')&&evidence.rows[2].includes('kernel_events')&&/Not redacted|未脱敏/.test(evidence.rows[3]):evidence.rows.every(row=>/Unknown|未知/.test(row))&&!/Not redacted|未脱敏/.test(evidence.rows[3]),evidence.rows);
      // Chrome's ResizeObserver delivery notification is not a thrown contract
      // exception; retain it in evidence rather than hiding or fixing Graph UI.
      const scriptErrors=evidence.errors.filter(error=>!error.endsWith('ResizeObserver loop completed with undelivered notifications.'));
      record(label+': popover visible, no contract script exceptions',evidence.left>=0&&evidence.right<=width+1&&scriptErrors.length===0,{left:evidence.left,right:evidence.right,scriptErrors,browserNotifications:evidence.errors.filter(error=>!scriptErrors.includes(error))});
      const screenshot=await cdp.call('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});fs.writeFileSync(path.join(output,kind+'-'+width+'-'+language+'.png'),Buffer.from(screenshot.data,'base64'));
      await click(cdp, '#traceContractLabel');
      await click(cdp, '[data-tab="cps"]');
      await until(()=>cdp.evaluate('document.querySelector("[data-pane=cps]").classList.contains("on")'),'checkpoint tab selected');
      await click(cdp, '[data-fork-cp]');
      await until(()=>cdp.evaluate('Boolean(document.querySelector(".cp-fork-box .diff-note"))'),'Fork notice');
      const fork=await cdp.evaluate('({notice:document.querySelector(".cp-fork-box .diff-note").innerText,events:window.LENS_DEBUG.S.events.length,draft:document.querySelector(".cp-fork-ta").value})');
      record(label+': Fork form explains derived fields without submitting',language==='zh'?fork.notice.includes('未修改的派生字段不会自动重算')&&fork.notice.includes('从计算节点重新执行')&&fork.events===7&&fork.draft==='':fork.notice.includes('not recalculated automatically')&&fork.notice.includes('re-execute from the calculation node')&&fork.events===7&&fork.draft==='',fork);
    }
  }catch(error){record('browser test execution',false,{error:error.stack});}
  finally {
    if(cdp){try{await cdp.call('Browser.close')}catch{}cdp.ws.close();}
    await stop(chrome);if(server&&server.exitCode===null)server.stdin.end('\n');
    if(server&&server.exitCode===null)await Promise.race([new Promise(resolve=>server.once('exit',resolve)),pause(3000)]);
    await stop(server);
    if(scratch)for(let attempt=0;attempt<20;attempt++){try{fs.rmSync(scratch,{recursive:true,force:true});break}catch(error){if(attempt===19)record('isolated fixture/profile cleanup',false,{error:error.message});await pause(150);}}
    fs.mkdirSync(output,{recursive:true});const summary={counts:{PASS:results.filter(r=>r.status==='PASS').length,FAIL:results.filter(r=>r.status==='FAIL').length},results};fs.writeFileSync(path.join(output,'report.json'),JSON.stringify(summary,null,2)+'\n');console.log('SUMMARY',JSON.stringify(summary.counts));process.exitCode=summary.counts.FAIL?1:0;
  }
})();
