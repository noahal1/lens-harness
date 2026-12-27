/* Run with node tests/test_lens_diff.cjs. Tests real inline inspector functions
   against synthetic trace-only snapshots; no server or backend access. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const page = fs.readFileSync(path.join(__dirname, '../lens_harness/web/index.html'), 'utf8');
for (const match of page.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)) new Function(match[1]);
const host = { innerHTML: '' };
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const context = vm.createContext({
  document: { querySelector: () => host }, S: { events: [], upto: -1 },
  t: key => key, tLang: () => 'en', esc, pretty: v => JSON.stringify(v, null, 2), colorize: esc,
  TERMINAL: '__end__', candTarget: (ce, c) => ce.mapping?.[c] || c,
});
vm.runInContext(page.slice(page.indexOf('  function isMsgList('), page.indexOf('  function paneWrites(')), context);
vm.runInContext(page.slice(page.indexOf('  function derive('), page.indexOf('  var $ =')), context);
const delta = d => JSON.parse(JSON.stringify(context.stateDelta(d)));
const message = (speaker, content) => ({ role: 'assistant', speaker, content });
const render = (diff, extra = {}) => {
  context.paneDiff({ diff, graph: { channels: [] }, routes: [], patches: {}, changed: Object.keys(diff || {}),
    lastMerge: { superstep: 0, seq: 5 }, currentSuperstep: 0, ...extra });
  return host.innerHTML;
};
let passed = 0;
function test(name, fn) { fn(); passed++; console.log('PASS', name); }
test('dictionary additions, modifications and deletions omit unchanged keys', () => {
  assert.deepEqual(delta({ before: {keep: 1, gone: 2, edit: 3}, after: {keep: 1, edit: 4, new: 5} }).entries.map(e => [e.key,e.op]), [['edit','mod'],['new','add'],['gone','del']]);
});
test('append excludes existing items and attempted duplicate writes', () => {
  assert.deepEqual(delta({before: ['old'], after: ['old','new']}).entries.map(e=>e.value), ['new']);
  context.S.events = [{kind:'node_end',superstep:0,data:{node:'n',writes:{items:['old','new']}}}]; context.S.upto = 0;
  const html = render({items:{before:['old'],after:['old','new']}}, {graph:{channels:[{name:'items',reducer:'add_unique'}]}});
  assert.equal((html.match(/\+ Added/g)||[]).length, 2); // count + one row, not duplicate attempted write
  assert.ok(!html.split('<details')[0].includes('>old<'));
  context.S.events = []; context.S.upto = -1;
});
test('array overwrite, reorder and removal are not labelled as appends', () => {
  assert.deepEqual(delta({before:['a','b'],after:['b','a']}).entries.map(e=>e.op), ['mod','mod']);
  assert.deepEqual(delta({before:['a','b'],after:['b']}).entries.map(e=>[e.op,e.value]), [['del','a']]);
  assert.deepEqual(delta({before:['a','a'],after:['a']}).entries.map(e=>e.op), ['del']);
});
test('absent and null stay distinct', () => {
  assert.equal(delta({after:null}).entries[0].op,'add');
  assert.equal(delta({before:null}).entries[0].op,'del');
  assert.equal(delta({before:1,after:null}).entries[0].op,'mod');
});
test('missing-sentinel spelling is resolved from event state presence, never guessed', () => {
  assert.equal(context.stateDelta({before:'MISSING',after:'new'}, {before:false,after:true}).entries[0].op,'add');
  assert.equal(context.stateDelta({before:'old',after:'MISSING'}, {before:true,after:false}).entries[0].op,'del');
  assert.equal(context.stateDelta({before:'MISSING',after:'new'}, {before:true,after:true}).entries[0].op,'mod');
  const html=render({x:{before:'MISSING',after:'new'}}, {diffPresence:{x:{before:false,after:true}}});
  assert.ok(html.split('<details')[0].includes('+ Added')); assert.ok(!html.split('<details')[0].includes('~ Modified'));
});
test('event-prefix derive retains raw diff and records exact key presence across replay', () => {
  const events=[{kind:'run_start',seq:0,data:{inputs:{literal:'MISSING'}}},
    {kind:'state_merge',seq:1,superstep:0,data:{state:{literal:'new',added:1},diff:{literal:{before:'MISSING',after:'new'},added:{before:'MISSING',after:1}}}},
    {kind:'state_merge',seq:2,superstep:1,data:{state:{added:1},diff:{literal:{before:'new',after:'MISSING'}}}}];
  const before=JSON.stringify(events);
  let view=context.derive(events,1);
  assert.equal(view.diffPresence.literal.before,true); assert.equal(view.diffPresence.added.before,false);
  assert.equal(view.diff.added.before,'MISSING');
  view=context.derive(events,2); assert.equal(view.diffPresence.literal.after,false);
  assert.equal(JSON.stringify(events),before);
});
test('message additions group by speaker, continue ordinals and retain long text', () => {
  const long = 'new content '.repeat(80)+'FINAL_SENTENCE';
  const before=[message('A','first')], after=[...before,message('B',long),message('B','second')];
  const html=render({messages:{before,after}});
  const visible=html.split('<details class="diff-raw">')[0];
  assert.ok(visible.includes('FINAL_SENTENCE')); assert.ok(visible.includes('B')); assert.ok(visible.includes('×2'));
  assert.ok(!visible.includes('first')); assert.ok(!visible.includes('Show full'));
  const single=render({messages:{before,after:[...before,message('B','new')]}});
  assert.ok(single.includes('#2'));
});
test('message edits and removals retain their true operation', () => {
  let html=render({messages:{before:[message('A','old')],after:[message('A','edited')]}});
  assert.ok(html.includes('~ Modified')); assert.ok(!html.includes('+NEW'));
  html=render({messages:{before:[message('A','old')],after:[]}});
  assert.ok(html.includes('− Removed')); assert.ok(html.includes('old'));
});
test('new message channel renders messages, not array-as-user placeholder', () => {
  const html=render({messages:{after:[message('A','hello')]}});
  assert.ok(html.includes('hello')); assert.ok(html.includes('mgrp-spk'));
});
test('speaker names and edited-message ordinals remain accurate', () => {
  assert.equal(context.extractSpeaker({role:'assistant',name:'Reviewer',content:'hello'}).label,'Reviewer');
  assert.equal(context.extractSpeaker({role:'assistant',content:'[Reviewer] hello'}).label,'Reviewer');
  const before=[message('A','first'),message('B','second'),message('A','third')];
  const html=render({messages:{before,after:[before[0],before[1],message('A','edited')]}});
  assert.ok(html.includes('#3')); assert.ok(html.includes('~ Modified'));
});
test('long string and nested structured value are not UI-truncated', () => {
  const long='x'.repeat(400)+'END_OF_VALUE';
  assert.ok(render({report:{before:'old',after:long}}).split('<details')[0].includes('END_OF_VALUE'));
  assert.ok(render({data:{before:{nested:{}},after:{nested:{long}}}}).split('<details')[0].includes('END_OF_VALUE'));
});
test('upstream summary markers explicitly limit claims and preserve full trace writes', () => {
  assert.equal(delta({before:['a'],after:['a','…(+2 more)']}).incomplete,true);
  assert.equal(delta({before:'a',after:'short…(500 chars)'}).incomplete,true);
  context.S.events=[{kind:'node_end',superstep:0,data:{node:'n',writes:{messages:[message('A','FULL_TRACE_WRITE')]}}}];context.S.upto=0;
  const html=render({messages:{before:[],after:[message('A','old'),'…(+3 more)']}});
  assert.ok(html.includes('delta unconfirmed')); assert.ok(html.includes('FULL_TRACE_WRITE')); assert.ok(html.includes('Step write'));
  assert.ok(!html.includes('+NEW')); assert.ok(html.includes('not full state'));
  context.S.events=[];context.S.upto=-1;
});
test('JSON is native collapsed disclosure with complete before and after', () => {
  const html=render({x:{before:'old',after:'new'}});
  assert.ok(html.includes('<details class="diff-raw"><summary>Expand full JSON'));
  assert.ok(!html.includes('<details class="diff-raw" open')); assert.ok(html.includes('old'));assert.ok(html.includes('new'));
});
test('route explains returned branch, selected target and complete recorded fields', () => {
  const html=context.renderRouteWhy([{src:'gate',cond:'route',ret:'ok',sel:['dispatch'],cands:['ok','bad'],desc:{ok:'a reason that is deliberately longer than twenty-six characters'},seq:6}], {graph:{conditional_edges:[{source:'gate',router:'route',mapping:{ok:'dispatch',bad:'stop'}}]},state:{risk:'low'},changed:['risk']});
  assert.ok(html.includes('Why this edge'));assert.ok(html.includes('Condition returned'));assert.ok(html.includes('dispatch'));
  assert.ok(html.includes('longer than twenty-six characters'));assert.ok(html.includes('not causal evidence'));
  assert.ok(html.includes('<section'));assert.ok(html.includes('aria-label="Route decision"'));assert.ok(html.includes('Expand route event JSON'));
});
test('user content is escaped in summaries and grouped messages', () => {
  const html=render({messages:{before:[],after:[message('A','<img src=x onerror=alert(1)>')]}});
  assert.ok(html.includes('&lt;img'));assert.ok(!html.includes('<img'));
});
console.log(`${passed} Lens diff behavior tests passed; all inline scripts compile.`);
