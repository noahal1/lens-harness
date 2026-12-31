/* Independent real Play/Fork/Compare motion regression. Native Node WebSocket,
 * Python stdlib fixture replay servers, isolated Chrome profile; no runtime runs.
 * node tests/test_motion_browser.cjs
 */
'use strict';
const fs=require('node:fs'),path=require('node:path'),{spawn}=require('node:child_process');
const root=path.resolve(__dirname,'..'),output=path.join(root,'.lens-test-tmp','motion-browser');
const chromePath=process.env.CHROME_PATH||'C:/Program Files/Google/Chrome/Application/chrome.exe';
const pause=ms=>new Promise(r=>setTimeout(r,ms)),results=[],captures=[];
function record(name,ok,evidence){results.push({name,status:ok?'PASS':'FAIL',evidence});console.log(ok?'PASS':'FAIL',name,JSON.stringify(evidence));}
async function until(fn,label,ms=15000){const start=Date.now();while(Date.now()-start<ms){const v=await fn();if(v)return v;await pause(15);}throw Error('Timeout: '+label);}
class CDP{
 constructor(url){this.ws=new WebSocket(url);this.id=0;this.pending=new Map();this.ready=new Promise((r,j)=>{this.ws.addEventListener('open',r,{once:true});this.ws.addEventListener('error',j,{once:true});});this.ws.addEventListener('message',e=>{const m=JSON.parse(e.data),p=this.pending.get(m.id);if(p){this.pending.delete(m.id);clearTimeout(p.timer);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}});}
 async call(method,params={}){await this.ready;const id=++this.id;return new Promise((resolve,reject)=>{const timer=setTimeout(()=>{this.pending.delete(id);reject(Error('CDP timeout '+method));},15000);this.pending.set(id,{resolve,reject,timer});this.ws.send(JSON.stringify({id,method,params}));});}
 async evaluate(expression){const r=await this.call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description||r.exceptionDetails.text);return r.result.value;}
}
async function click(cdp,selector){const p=await cdp.evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});if(!e)throw Error('Missing '+${JSON.stringify(selector)});e.scrollIntoView({block:'nearest'});const r=e.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2;return {x,y,reachable:!!document.elementFromPoint(x,y)?.closest(${JSON.stringify(selector)})};})()`);if(!p.reachable)throw Error('Obscured '+selector+' '+JSON.stringify(p));await cdp.call('Input.dispatchMouseEvent',{type:'mousePressed',x:p.x,y:p.y,button:'left',clickCount:1});await cdp.call('Input.dispatchMouseEvent',{type:'mouseReleased',x:p.x,y:p.y,button:'left',clickCount:1});}
const fixture=`
import json,os,sys,threading
from lens_harness.events import Emitter,JsonlSink
from lens_harness.serve import make_server
folder=sys.argv[1]
graph={'name':'motion-fixture','entry':'risk','nodes':[{'name':n,'tags':[]} for n in ('risk','shift_approval','done')],'edges':[{'source':'shift_approval','target':'done'}],'conditional_edges':[{'source':'risk','router':'route_risk','candidates':['high','low'],'mapping':{'high':'shift_approval','low':'done'}}],'channels':[{'name':'risk','reducer':'overwrite'}]}
for name in ('parent','fork'):
 with JsonlSink(folder,name) as sink:
  e=Emitter(sink,run_id='r_'+name)
  info={'graph':graph,'inputs':{'risk':'low'}}
  if name=='fork': info.update(forked_from='parent_cp',parent_run_id='r_parent')
  e.emit('run_start',**info)
  e.superstep=0
  e.emit('superstep_start',index=0,nodes=['risk'])
  e.emit('node_start',node='risk',input={'risk':'low'})
  value='high' if name=='fork' else 'low'
  e.emit('node_end',node='risk',writes={'risk':value},duration_ms=1)
  e.emit('state_merge',state={'risk':value},changed_channels=['risk'],patches={'risk':{'risk':value}},diff={'risk':{'before':'low','after':value}})
  e.emit('route_decision',source='risk',condition='route_risk',returned=value,selected=['shift_approval' if name=='fork' else 'done'],candidates=['high','low'])
  e.emit('checkpoint_created',checkpoint_id=name+'_cp',parent_id='parent_cp' if name=='fork' else None,next_nodes=['shift_approval'],status='ready')
  e.superstep=1
  e.emit('superstep_start',index=1,nodes=['shift_approval'])
  e.emit('node_start',node='shift_approval',input={'risk':value})
  e.emit('node_end',node='shift_approval',writes={},duration_ms=1)
  e.emit('checkpoint_created',checkpoint_id=name+'_cp_2',parent_id=name+'_cp',next_nodes=[],status='complete')
  e.emit('run_end',status='complete',supersteps=2,final_state={'risk':value})
a=os.path.join(folder,'parent.jsonl');b=os.path.join(folder,'fork.jsonl')
servers=[make_server(b,port=0),make_server(a,port=0,compare_path=b)]
for s in servers: threading.Thread(target=s.serve_forever,daemon=True).start()
print(json.dumps([s.server_address[1] for s in servers]),flush=True)
try: sys.stdin.readline()
finally:
 for s in servers: s.shutdown();s.server_close()
`;
const probe=`(()=>{const pick=s=>[...document.querySelectorAll(s)].map(e=>({tag:e.tagName,classes:e.getAttribute('class'),node:e.dataset.node,edge:e.dataset.edge,channel:e.dataset.channel,text:(e.matches('.elabel-pill')?e.querySelector('text').textContent:e.textContent).slice(0,180),opacity:getComputedStyle(e).opacity,transform:getComputedStyle(e).transform}));return {cursor:window.LENS_DEBUG?.S.upto,playing:window.LENS_DEBUG?.S.playing,event:window.LENS_DEBUG?.S.events[window.LENS_DEBUG.S.upto]?.kind,current:pick('.playback-current'),selected:pick('g.edge.playback-selected'),dim:pick('g.edge.playback-dim'),labels:pick('.elabel-pill.playback-selected'),changed:pick('.playback-changed'),fork:pick('.fork-source,.cp.fork-branch'),jump:pick('.entry.jump-focus'),focus:document.activeElement?.className,scrolls:window.__scrolls,animations:document.getAnimations().map(a=>({type:a.constructor.name,target:a.effect?.target?.getAttribute('class'),playState:a.playState,currentTime:a.currentTime,timing:a.effect?.getTiming(),computed:a.effect?.getComputedTiming()})),errors:window.__errors||[]};})()`;
async function sample(cdp,mode,name,region,delay=0){if(delay)await pause(delay);const metrics=await cdp.evaluate(`(()=>{const r=document.querySelector(${JSON.stringify(region)}).getBoundingClientRect();return {time:performance.now(),clip:{x:Math.max(0,r.left),y:Math.max(0,r.top),width:Math.min(r.width,innerWidth-Math.max(0,r.left)),height:Math.min(r.height,innerHeight-Math.max(0,r.top)),scale:1}};})()`);const observation=await cdp.evaluate(probe),image=await cdp.call('Page.captureScreenshot',{format:'png',clip:metrics.clip,captureBeyondViewport:false});const file=path.join(output,mode,name+'.png');fs.mkdirSync(path.dirname(file),{recursive:true});fs.writeFileSync(file,Buffer.from(image.data,'base64'));const entry={mode,name,region,file,time:metrics.time,clip:metrics.clip,observation};captures.push(entry);return observation;}
async function sequence(cdp,mode,name,region){const start=Date.now(),obs=[];for(const t of [0,120,350,800]){await pause(Math.max(0,t-(Date.now()-start)));obs.push(await sample(cdp,mode,name+'-'+t,region));}return obs;}
async function stop(child){if(!child||child.exitCode!==null)return;child.kill();await Promise.race([new Promise(r=>child.once('exit',r)),pause(3000)]);}
(async()=>{let server,chrome,cdp,scratch;try{
 if(!fs.existsSync(chromePath))throw Error('Chrome missing; no automatic installation');fs.mkdirSync(output,{recursive:true});scratch=fs.mkdtempSync(path.join(output,'independent-fixture-'));
 server=spawn(process.env.PYTHON_LAUNCHER||'py',['-3','-u','-c',fixture,scratch],{cwd:root,stdio:['pipe','pipe','pipe']});let out='',err='';server.stdout.on('data',d=>out+=d);server.stderr.on('data',d=>err+=d);server.on('error',e=>err+=e.message);
 const ports=await until(()=>{if(server.exitCode!==null)throw Error('Fixture server failed '+err);const line=out.split('\n').find(l=>l.startsWith('['));return line?JSON.parse(line):false;},'fixture servers');
 const profile=path.join(scratch,'chrome-profile');chrome=spawn(chromePath,['--headless=new','--remote-debugging-port=0','--user-data-dir='+profile,'--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-extensions','about:blank'],{stdio:['ignore','ignore','pipe']});let chromeErr='';chrome.stderr.on('data',d=>chromeErr=(chromeErr+d).slice(-3000));const port=await until(()=>fs.existsSync(path.join(profile,'DevToolsActivePort'))?Number(fs.readFileSync(path.join(profile,'DevToolsActivePort'),'utf8').split('\n')[0]):false,'Chrome '+chromeErr);
 const target=await(await fetch('http://127.0.0.1:'+port+'/json/new?about:blank',{method:'PUT'})).json();cdp=new CDP(target.webSocketDebuggerUrl);await cdp.call('Page.enable');await cdp.call('Runtime.enable');await cdp.call('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
 await cdp.call('Page.addScriptToEvaluateOnNewDocument',{source:`window.__errors=[];addEventListener('error',e=>window.__errors.push(e.message));localStorage.setItem('lens-lang','en');window.__scrolls=[];const original=Element.prototype.scrollIntoView;Element.prototype.scrollIntoView=function(o){window.__scrolls.push({className:this.className,options:o});return original.call(this,o);};`});
 for(const reduced of [false,true]){const mode=reduced?'reduced':'normal';await cdp.call('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:reduced?'reduce':'no-preference'}]});
  await cdp.call('Page.navigate',{url:'http://127.0.0.1:'+ports[0]+'/lens'});await until(()=>cdp.evaluate('window.LENS_DEBUG?.S.events.length===12&&!document.body.classList.contains("prism-loading")&&!document.body.classList.contains("prisming")'),'lens loaded');await sample(cdp,mode,'play-before','#graphWrap');await click(cdp,'#play');
  await until(()=>cdp.evaluate('LENS_DEBUG.S.upto===1'),'real Play superstep');const node=await sample(cdp,mode,'node-first','#graphWrap');record(mode+' real Play current superstep',node.current.some(e=>e.node==='risk')&&node.playing,{cursor:node.cursor,current:node.current,animations:node.animations});
  await until(()=>cdp.evaluate('LENS_DEBUG.S.upto===4'),'real Play state merge');const state=await sequence(cdp,mode,'state','[data-pane=state]');record(mode+' state merge fade only recorded channel',state[0].changed.length===1&&state[0].changed[0].channel==='risk'&&(reduced?state[0].animations.length===0:state[0].animations.some(a=>a.target?.includes('playback-changed'))),state[0]);
  await until(()=>cdp.evaluate('LENS_DEBUG.S.upto===5'),'real Play route');const route=await sequence(cdp,mode,'route','#graphWrap');record(mode+' recorded high route, unselected dim, one-shot motion',route[0].selected.some(e=>e.edge==='risk->shift_approval')&&route[0].dim.some(e=>e.edge==='risk->done')&&route[0].labels.some(e=>e.text==='high → shift_approval')&&(reduced?route[0].animations.length===0:route[0].animations.some(a=>a.timing?.iterations===1)),route[0]);
  await click(cdp,'#play');await pause(100);const paused=await cdp.evaluate(probe);record(mode+' pause cancels playback and future event leakage',!paused.playing&&paused.selected.length===0&&paused.dim.length===0&&paused.changed.length===0&&paused.current.length===0,paused);await click(cdp,'#prev');const backward=await cdp.evaluate(probe);record(mode+' backward navigation has no route feedback',backward.selected.length===0&&backward.dim.length===0&&backward.animations.filter(a=>a.type==='Animation').length===0,backward);
  await click(cdp,'#live');await sample(cdp,mode,'fork-before','[data-pane=state]');await click(cdp,'[data-tab=cps]');const forks=await sequence(cdp,mode,'fork','[data-pane=cps]');record(mode+' Fork source and checkpoint branch visibly unfold',forks[0].fork.some(e=>e.text.includes('parent_cp')&&e.text.includes('r_fork'))&&forks[0].fork.some(e=>e.classes.includes('fork-branch'))&&(reduced?forks[0].animations.length===0:forks[0].animations.some(a=>a.target?.includes('fork-branch'))),forks[0]);
  await cdp.call('Page.navigate',{url:'http://127.0.0.1:'+ports[1]+'/compare'});await until(()=>cdp.evaluate('typeof DATA!=="undefined"&&DATA?.first_divergence&&document.querySelector("#jumpDiv")'),'compare loaded');const related=await cdp.evaluate('({meta:document.querySelector("#meta").textContent,first:DATA.first_divergence})');record(mode+' Compare parent/fork fixture association',related.meta.includes('A · Parent')&&related.meta.includes('B · Fork'),related);
  await sample(cdp,mode,'compare-before','main');await click(cdp,'#jumpDiv');const jumps=await sequence(cdp,mode,'compare','main');const scroll=jumps[0].scrolls.find(s=>s.options?.behavior==='smooth'||s.options?.behavior==='auto');record(mode+' Compare jump focus persistent with motion preference',jumps[0].jump.length===1&&jumps[0].focus.includes('jump-focus')&&jumps[3].jump.length===1&&scroll?.options.behavior===(reduced?'auto':'smooth')&&(reduced?jumps[0].animations.length===0:jumps[0].animations.some(a=>a.type==='Animation'&&a.target?.includes('jump-focus')&&a.timing.duration===600&&a.timing.iterations===1)),{first:jumps[0],settled:jumps[3],scroll});
  const errors=jumps[3].errors.filter(e=>!e.includes('ResizeObserver loop'));record(mode+' no uncaught script errors',errors.length===0,{errors,notifications:jumps[3].errors});
 }
}catch(e){record('independent browser execution',false,{error:e.stack});}finally{if(cdp){try{await cdp.call('Browser.close');}catch{}cdp.ws.close();}await stop(chrome);if(server&&server.exitCode===null)server.stdin.end('\n');if(server&&server.exitCode===null)await Promise.race([new Promise(r=>server.once('exit',r)),pause(3000)]);await stop(server);if(scratch)for(let i=0;i<20;i++){try{fs.rmSync(scratch,{recursive:true,force:true});break;}catch(e){if(i===19)record('isolated child/profile cleanup',false,{error:e.message});await pause(150);}}const summary={counts:{PASS:results.filter(r=>r.status==='PASS').length,FAIL:results.filter(r=>r.status==='FAIL').length},limitations:['1440x1000 Chrome desktop only; mobile coverage belongs to test_lens_motion.cjs.','Samples use real CDP screenshots; nominal 0/120/350/800ms include protocol and capture latency, exact performance timestamps retained.','No subjective smoothness or performance budget claim; no external runtime execution.'],results,captures};fs.writeFileSync(path.join(output,'independent-report.json'),JSON.stringify(summary,null,2)+'\n');console.log('SUMMARY',JSON.stringify(summary.counts));process.exitCode=summary.counts.FAIL?1:0;}})();
