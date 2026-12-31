/* Real inline header functions; no runtime/backend/dependencies.
   Run with node tests/test_trace_contract.cjs. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const page = fs.readFileSync(path.join(__dirname, '../lens_harness/web/index.html'), 'utf8');
for (const match of page.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)) new Function(match[1]);
const hosts = {};
const $ = key => hosts[key] || (hosts[key] = {textContent: '', innerHTML: '', setAttribute() {}, removeAttribute() {}});
let language = 'en';
const context = vm.createContext({ $, S: { events: [], upto: -1 }, tLang: () => language,
  t: key => key === 'events' ? (applied, total) => `${applied}/${total}` : key,
  esc: value => String(value ?? '').replace(/[&<>"']/g, char => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[char])),
});
vm.runInContext(page.slice(page.indexOf('  function traceContractValue('), page.indexOf('  /* ---- graph ---- */', page.indexOf('  function traceContractValue('))), context);
let passed = 0;
function test(name, fn) { fn(); passed++; console.log('PASS', name); }
test('legacy missing metadata stays unknown even with completed run', () => {
  const html = context.renderTraceContract({kind:'run_end', data:{status:'complete'}, seq:99});
  assert.ok(html.includes('<dd>Unknown</dd>'));
  assert.ok(html.includes('Unknown · Unknown'));
  assert.ok(!html.includes('Not redacted'));
  assert.ok(html.includes('does not prove full capture or redaction'));
});
test('null and malformed metadata cannot manufacture contract claims', () => {
  for (const event of [{schema_version:null,source:null,completeness:null,redaction:null},
    {schema_version:'1',source:[],completeness:'complete',redaction:true}]) {
    const html = context.renderTraceContract(event);
    assert.ok(html.includes('<dd>Unknown</dd>'));
    assert.ok(!html.includes('Not redacted'));
  }
});
const native = { schema_version:1, source:{kind:'local_engine',producer:'lens-harness',provenance:'native_emitter'},
  completeness:{status:'partial',scope:'kernel_events',limitations:['state_snapshots_may_be_summarized']},
  redaction:{status:'not_redacted'} };
test('native envelope explicitly shows partial scope and not redacted', () => {
  const html = context.renderTraceContract(native);
  for (const text of ['<dd>1</dd>', 'local_engine', 'native_emitter', 'partial · kernel_events', 'Not redacted', 'state_snapshots_may_be_summarized']) assert.ok(html.includes(text));
});
test('header reads current file first event rather than replay or run outcome', () => {
  context.S.events = [native, {kind:'run_end',data:{status:'complete'}}]; context.S.upto = -1;
  context.paintHeader({graph:null,status:'complete',nApplied:0},2);
  assert.ok(hosts['#traceContractBody'].innerHTML.includes('Not redacted'));
  context.S.events = [{kind:'run_start',data:{}}, native]; context.S.upto = 1;
  context.paintHeader({graph:null,status:'complete',nApplied:2},2);
  assert.ok(hosts['#traceContractBody'].innerHTML.includes('<dd>Unknown</dd>'));
  assert.ok(!hosts['#traceContractBody'].innerHTML.includes('Not redacted'));
});
test('unknown labels and unredacted warning are available in Chinese', () => {
  language = 'zh';
  assert.ok(context.renderTraceContract({}).includes('未知'));
  assert.ok(context.renderTraceContract(native).includes('未脱敏'));
  language = 'en';
});
test('recorded metadata is escaped and never executed as markup', () => {
  const html = context.renderTraceContract({source:{kind:'<img src=x onerror=alert(1)>'},
    completeness:{limitations:['<script>bad()</script>']},redaction:{status:'<b>redacted</b>'}});
  assert.ok(html.includes('&lt;img')); assert.ok(html.includes('&lt;script'));
  assert.ok(!html.includes('<img')); assert.ok(!html.includes('<script>'));
});
test('native details disclosure and independent header slot exist', () => {
  assert.ok(page.includes('<details class="trace-contract" id="traceContract">'));
  assert.ok(page.includes('id="traceContractBody"'));
});
console.log(`${passed} trace contract header tests passed; all inline scripts compile.`);
