/* Run with node tests/test_lens_viewport.cjs. Execute the real inline Lens
   functions with a minimal DOM; no copied implementation or backend access. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const page = fs.readFileSync(path.join(__dirname, '../lens_harness/web/index.html'), 'utf8');
const scripts = [...page.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)];
assert.ok(scripts.length > 0, 'must actually compile inline scripts');
for (const match of scripts) new Function(match[1]);

function element() {
  return { innerHTML: '', textContent: '', style: { setProperty(k, v) { this[k] = v; } },
    attrs: {}, events: {}, clientWidth: 720, clientHeight: 480, scrollLeft: 0, scrollTop: 0,
    getBoundingClientRect() { return { left: 0, top: 0 }; },
    setAttribute(k, v) { this.attrs[k] = v; }, removeAttribute(k) { delete this.attrs[k]; },
    addEventListener(k, fn) { this.events[k] = fn; }, classList: { add() {}, remove() {} } };
}
const elements = new Map();
const $ = selector => {
  if (selector === '#copyStateBtn') return null;
  if (!elements.has(selector)) elements.set(selector, element());
  return elements.get(selector);
};
const window = element();
let resize;
const context = vm.createContext({
  document: { querySelector: $ }, window, $, console,
  getComputedStyle: () => ({ paddingLeft: '24px', paddingRight: '24px', paddingTop: '20px', paddingBottom: '52px' }),
  ResizeObserver: class { constructor(fn) { resize = fn; } observe(target) { assert.equal(target, $('#graphWrap')); } },
  S: { events: [], upto: -1, subPath: [], built: false, sig: '' },
  t: key => ['nodesChannels', 'channelsAt', 'reducedAt'].includes(key) ? (...args) => key + args.join(',') : key,
  tLang: () => 'en', TERMINAL: '__end__',
  fitTextPx: text => text, resolveNodeDesc: () => '', measureTextPx: () => 20,
  paintIoBubble() {}, candTarget: (ce, key) => ce.mapping?.[key] || key, candProse: () => '',
  paintCps() {}, paintEvents() {}, icon: () => '',
});
function load(from, to) {
  const start = page.indexOf(from), end = page.indexOf(to, start + from.length);
  assert.ok(start >= 0 && end > start, `real inline section ${from}`);
  vm.runInContext(page.slice(start, end), context);
}
load('  function esc(', '  function fmtMs(');
load('  function fmtMs(', '  /* ---- header ---- */');
load('  function nodeClass(', '  var HOT_EDGES =');
load('  var GZ =', '  function goTo(');
load('  function isMsgList(', '  function paneWrites(');
load('  function paneWrites(', '  function evSummary(');
load('  function paintInspector(', '  function paintCursor(');
load('  var pending =', '  /* ---- subgraph expand:');

let passed = 0;
function test(name, fn) { fn(); passed++; console.log('PASS', name); }
function graphSnapshot(w = 1800, h = 1000) {
  const nodes = Array.from({ length: 10 }, (_, i) => ({ name: 'node_' + i }));
  return { graph: { nodes, channels: [], edges: [], conditional_edges: [] },
    lay: { w, h, order: nodes.map(n => n.name), pos: Object.fromEntries(nodes.map((n, i) =>
      [n.name, { x: 30 + (i % 5) * 300, y: 30 + Math.floor(i / 5) * 350, w: 200, h: 80 }])) },
    errored: {}, nodeStatus: {}, visits: {} };
}
function assertFits() {
  assert.ok(context.GRAPH_W * context.GZ <= $('#graphWrap').clientWidth - 48 + 1e-8);
  assert.ok(context.GRAPH_H * context.GZ <= $('#graphWrap').clientHeight - 72 + 1e-8);
  assert.equal(context.PANX, 0); assert.equal(context.PANY, 0);
  assert.equal($('#graphWrap').scrollLeft, 0); assert.equal($('#graphWrap').scrollTop, 0);
}
test('initial graph fits all ten nodes in both dimensions, without a legibility floor', () => {
  context.buildGraph(graphSnapshot());
  assert.equal(($('#graph').innerHTML.match(/data-node="node_/g) || []).length, 10);
  assertFits();
  assert.equal($('#graph').attrs.viewBox, '0 0 1800 1000');
  assert.ok(!page.includes('min-width: calc(var(--gnw'));
});
test('automatic fit responds to panel resize, tall graphs and temporarily hidden panels', () => {
  $('#graphWrap').clientWidth = 340; $('#graphWrap').clientHeight = 300;
  resize(); assertFits();
  context.buildGraph(graphSnapshot(500, 3500)); assertFits();
  const last = context.GZ;
  $('#graphWrap').clientWidth = 0; resize(); assert.equal(context.GZ, last);
  $('#graphWrap').clientWidth = 500; resize(); assertFits();
});
test('manual zoom survives resize and Fit restores automatic sizing and pan', () => {
  $('#zoomIn').events.click();
  const manual = context.GZ;
  assert.equal(context.GRAPH_AUTO_FIT, false);
  $('#graphWrap').clientHeight = 500; resize(); assert.equal(context.GZ, manual);
  context.PANX = 60; context.PANY = -10;
  $('#zoomReset').events.click(); assertFits(); assert.equal(context.GRAPH_AUTO_FIT, true);
  assert.equal($('#zoomReset').title, 'Fit all nodes');
});
test('plain wheel scroll is preserved, modifier wheel zoom and drag disable automatic fit', () => {
  const initial = context.GZ;
  $('#graphWrap').events.wheel({ deltaY: -1 }); assert.equal(context.GZ, initial);
  let prevented = false;
  $('#graphWrap').events.wheel({ ctrlKey: true, deltaY: -1, preventDefault() { prevented = true; } });
  assert.equal(prevented, true); assert.equal(context.GRAPH_AUTO_FIT, false);
  $('#zoomReset').events.click();
  $('#graphWrap').events.mousedown({ target: { closest: () => null }, clientX: 0, clientY: 0 });
  window.events.mousemove({ clientX: 1, clientY: 1 }); assert.equal(context.GRAPH_AUTO_FIT, true);
  window.events.mousemove({ clientX: 20, clientY: 10 });
  assert.equal(context.GRAPH_AUTO_FIT, false); assert.equal(context.PANX, 20);
  const pan = $('#graph').style.translate; resize(); assert.equal($('#graph').style.translate, pan);
  window.events.mouseup();
});
test('build signature agrees with paint, avoiding event-by-event rebuilds and preserving manual view', () => {
  context.S.subPath = ['child'];
  const snapshot = graphSnapshot(); context.buildGraph(snapshot);
  assert.equal(context.S.sig, JSON.stringify(snapshot.graph) + '|child');
  // This is the exact conditional used by the real paint function.
  assert.ok(page.includes('if (!S.built || S.sig !== sig) buildGraph(vm);'));
  $('#zoomIn').events.click();
  assert.equal(context.S.built, true);
  assert.equal(context.S.sig, JSON.stringify(snapshot.graph) + '|' + context.S.subPath.join('>'));
});
test('real paint preserves manual zoom on event updates and fits a changed graph', () => {
  let graph = graphSnapshot(), builds = 0;
  const originalBuild = context.buildGraph, originalInspector = context.paintInspector;
  Object.assign(context, { requestAnimationFrame: fn => fn(), derive: () => graph, layout: () => graph.lay,
    viewGraph: g => g, paintHeader() {}, hotEdgesFrom() {}, paintSubCrumbs() {}, updateGraph() {},
    // Motion has its own actual-function suite; isolate only its paint hooks here.
    preparePlayback() {}, paintPlayback() {},
    paintSteps() {}, paintInspector() {}, paintCursor() {} });
  context.buildGraph = function (value) { builds++; originalBuild(value); };
  context.S.built = false;
  context.paint(); assert.equal(builds, 1); assertFits();
  $('#zoomIn').events.click(); const manual = context.GZ;
  context.S.events.push({ kind: 'node_end', seq: 1 });
  context.paint(); assert.equal(builds, 1); assert.equal(context.GZ, manual);
  graph = graphSnapshot(900, 2000); graph.graph.nodes.push({ name: 'new_node' });
  context.paint(); assert.equal(builds, 2); assertFits();
  context.buildGraph = originalBuild; context.paintInspector = originalInspector;
});
test('current superstep focuses observed nodes at readable scale without changing the cursor', () => {
  const graph = graphSnapshot(); graph.currentSuperstep = 0;
  graph.steps = { 0: { nodes: ['node_7', 'not_in_this_subgraph'] } };
  context.S.lastVm = graph; context.S.upto = 3;
  context.buildGraph(graph); const overview = context.GZ;
  context.updateFocusControl(graph); assert.equal($('#zoomStep').disabled, false);
  $('#zoomStep').events.click();
  assert.ok(context.GZ >= 1 && context.GZ > overview);
  assert.equal(context.GRAPH_AUTO_FIT, false); assert.equal(context.S.upto, 3);
  assert.equal(context.S.hideIo, true); assert.equal($('#ioBubble').hidden, true);
  const box = graph.lay.pos.node_7;
  assert.equal(context.PANX + (box.x + box.w / 2) * context.GZ, $('#graphWrap').clientWidth / 2);
  assert.equal(context.PANY + (box.y + box.h / 2) * context.GZ, $('#graphWrap').clientHeight / 2);
  const zoom = context.GZ; resize(); assert.equal(context.GZ, zoom);
  $('#zoomReset').events.click(); assertFits();
});
test('focus handles parallel steps and disables itself before execution or for absent subgraph nodes', () => {
  const graph = graphSnapshot(); graph.currentSuperstep = 0;
  graph.steps = { 0: { nodes: ['node_0', 'node_9'] } }; context.S.lastVm = graph;
  $('#zoomStep').events.click(); assert.ok(context.GZ >= 1);
  for (const state of [null, { currentSuperstep: -1, steps: {} },
      { ...graph, steps: { 0: { nodes: ['missing'] } } }]) {
    context.S.lastVm = state; context.updateFocusControl(state);
    assert.equal($('#zoomStep').disabled, true);
    const old = context.GZ; $('#zoomStep').events.click(); assert.equal(context.GZ, old);
  }
});

const approval = { prompt: 'Approve release?\nPlease review:\n- First item\n- Second item',
  nested: [{ text: 'Tabs\tand newline\nFINAL_SENTENCE ' + 'long '.repeat(100) }],
  literal: 'C:\\new\\test', attack: '<img src=x onerror=alert(1)>', '<script>key</script>': false };
function visible(html) { return html.split('<details')[0]; }
function snapshot(extra = {}) {
  return { state: { approval }, changed: ['approval'], routes: [], graph: { channels: [] },
    currentSuperstep: 0, lastSeq: 3, steps: [{ index: 0, nodes: ['request_approval'] }],
    writes: { request_approval: { approval } }, durations: {}, tokens: {}, tokenDropped: {},
    diff: {}, patches: {}, errors: [], interrupts: [], ...extra };
}
test('structured values show real newlines, nested strings and full text, without decoding literal escapes', () => {
  const before = JSON.stringify(approval);
  const html = context.traceValue(approval), text = visible(html);
  assert.ok(text.includes('release?\nPlease review:\n- First item'));
  assert.ok(text.includes('Tabs\tand newline\nFINAL_SENTENCE'));
  assert.ok(text.includes('long '.repeat(100)));
  assert.ok(text.includes('C:\\new\\test')); assert.ok(!text.includes('C:\new'));
  assert.equal(JSON.stringify(approval), before);
});
test('raw JSON stays complete, safely escaped and collapsed; scalars and empty containers stay distinct', () => {
  const html = context.traceValue(approval);
  assert.ok(html.includes('<details class="diff-raw"><summary>Expand original JSON'));
  assert.ok(!html.includes('<details class="diff-raw" open'));
  assert.ok(html.includes('release?\\nPlease review:'));
  assert.ok(html.includes('&lt;img')); assert.ok(!html.includes('<img'));
  assert.ok(html.includes('&lt;script&gt;key')); assert.ok(!html.includes('<script>'));
  for (const [value, text] of [[null, 'null'], [false, 'false'], [0, '0'], [[], '[]'], [{}, '{}']])
    assert.ok(visible(context.traceValue(value)).includes('>' + text + '<'));
});
test('real State and Writes panes render readable approval values with raw JSON available', () => {
  context.paneState(snapshot());
  const state = $('[data-pane="state"]').innerHTML;
  assert.ok(visible(state).includes('release?\nPlease review:'));
  assert.ok(state.includes('FINAL_SENTENCE')); assert.ok(state.includes('raw-state'));
  context.paneWrites(snapshot());
  const writes = $('[data-pane="writes"]').innerHTML;
  assert.ok(visible(writes).includes('release?\nPlease review:'));
  assert.ok(writes.includes('Expand original JSON'));
});
test('real interrupted banner reads the approval payload and disappears after resume', () => {
  context.paintInspector(snapshot({ status: 'interrupted', interrupts: [{ node: 'request_approval', checkpoint: 'cp1', payload: approval }] }));
  assert.ok(visible($('#banners').innerHTML).includes('release?\nPlease review:'));
  assert.ok($('#banners').innerHTML.includes('Expand original JSON'));
  context.paintInspector(snapshot({ status: 'complete', interrupts: [{ node: 'request_approval', payload: approval }] }));
  assert.equal($('#banners').innerHTML, '');
});
console.log(`${passed} Lens viewport/readability behavior tests passed; all ${scripts.length} inline scripts compile.`);
