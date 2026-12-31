/* Inline Compare startup and manual controls against an actual CLI HTTP service.
 * Invoked by tests.test_compare_startup; no dependencies or mocked API payloads. */
'use strict';
const assert = require('node:assert/strict');
const vm = require('node:vm');
const base = process.env.BASE_URL;
const expected = [process.env.EXPECTED_A, process.env.EXPECTED_B];
const selectors = [process.env.SELECTOR_A || expected[0], process.env.SELECTOR_B || expected[1]];
const escape = text => String(text).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
class Element {
  constructor() { this.html = ''; this.listeners = {}; this.options = []; this.index = 0; }
  set innerHTML(html) { this.html = html; this.options = [...html.matchAll(/<option value="([^"]*)"/g)].map(m => m[1]); this.index = 0; }
  get innerHTML() { return this.html; }
  set textContent(text) { this.html = escape(text); }
  get textContent() { return this.html; }
  set value(value) { this.index = this.options.indexOf(value); }
  get value() { return this.options[this.index] || ''; }
  set selectedIndex(index) { this.index = index; }
  addEventListener(name, callback) { this.listeners[name] = callback; }
}
async function run(search, shouldNormalize) {
  const elements = new Map();
  const element = id => { if (!elements.has(id)) elements.set(id, new Element()); return elements.get(id); };
  let url = '/compare' + search;
  const requests = [];
  const context = vm.createContext({
    document: {getElementById: element, createElement: () => new Element(), querySelectorAll: () => []},
    location: {search}, URLSearchParams, window: {},
    history: {replaceState: (_, __, next) => { url = next; }},
    fetch: route => { requests.push(route); return fetch(base + route); },
  });
  const html = await (await fetch(base + '/compare' + search)).text();
  const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
  new Function(script);
  vm.runInContext(script, context);
  // Wait for the page's fetch/render completion, never infer success from a click.
  async function rendered(want) {
    const deadline = Date.now() + 10000;
    while (Date.now() < deadline) {
      if (context.DATA && context.DATA.a.trace === want[0] && context.DATA.b.trace === want[1]) return;
      await new Promise(resolve => setTimeout(resolve, 20));
    }
    throw new Error('Page failed to render ' + want + ': ' + element('main').innerHTML);
  }
  await rendered(expected);
  assert.deepEqual([element('selA').value, element('selB').value], selectors);
  assert.equal(element('pickerBar').hidden, false);
  assert.ok(url.includes('a=' + selectors[0]) && url.includes('b=' + selectors[1]));
  if (process.env.EXPECT_RELATED === '1') {
    assert.ok(element('meta').innerHTML.includes('A · Parent'));
    assert.ok(element('meta').innerHTML.includes('B · Fork'));
  } else {
    assert.ok(!element('meta').innerHTML.includes(' · Parent'));
    assert.ok(!element('meta').innerHTML.includes(' · Fork'));
  }
  assert.ok(requests.includes('/api/studio_traces'));
  element('swapBtn').listeners.click();
  await rendered([...expected].reverse());
  assert.deepEqual([element('selA').value, element('selB').value], [...selectors].reverse());
  // Compare explicitly chosen direction must not auto-normalize back.
  element('goCompare').listeners.click();
  await rendered([...expected].reverse());
  assert.ok(requests.at(-1).includes('a=' + selectors[1]));
  console.log('PASS actual HTTP inline page', shouldNormalize ? 'reversed link' : 'no-query startup', 'and manual Swap/Compare');
}
(async () => {
  await run('', false);
  if (process.env.EXPECT_RELATED === '1') await run('?a=' + selectors[1] + '&b=' + selectors[0], true);
})().catch(error => { console.error(error); process.exitCode = 1; });
