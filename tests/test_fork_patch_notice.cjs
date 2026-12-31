const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const page = fs.readFileSync(require('node:path').join(__dirname, '../lens_harness/web/index.html'), 'utf8');
const source = page.slice(page.indexOf('  function forkSourceHTML('), page.indexOf('  function paintInspector('));
const host = {innerHTML:''};
const state = {events:[], forkCp:'cp-test',forkDraft:'{"value": 2}'};
let language='zh';
const context = vm.createContext({S:state, $:()=>host,tLang:()=>language,window:{},document:{querySelector:()=>null,querySelectorAll:()=>[]},
  esc:v=>String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;'),
  t:key=>key==='evStatus'?(v=>v):key});
vm.runInContext(source, context);
const snapshot={cpOrder:['cp-test'],cpById:{'cp-test':{id:'cp-test',seq:1,next:['calculate'],status:'complete',superstep:0}}};
for(const lang of ['zh','en']) {
  language=lang;
  const before=JSON.stringify(snapshot);context.paintCps(snapshot);
  assert.ok(host.innerHTML.includes('cp-fork-ta'));
  if(lang==='zh')for(const text of ['未修改的派生字段不会自动重算','同步 patch 派生字段','从计算节点重新执行'])assert.ok(host.innerHTML.includes(text));
  else for(const text of ['not recalculated automatically','Patch derived fields too','re-execute from the calculation node'])assert.ok(host.innerHTML.includes(text));
  assert.equal(JSON.stringify(snapshot),before);assert.equal(state.forkDraft,'{"value": 2}');
}
state.forkCp=null;context.paintCps(snapshot);assert.ok(!host.innerHTML.includes('cp-fork-ta'));
console.log('3 Fork patch notice checks passed: Chinese, English, closed form; no state mutation.');
