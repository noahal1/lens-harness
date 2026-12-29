/* Real Chrome against a two-trace CLI service. Invoked with BASE_URL, EXPECTED_A,
 * EXPECTED_B, EXPECT_RELATED by LENS_COMPARE_BROWSER=1 tests.test_compare_startup.
 * The caller owns/cleans its CLI process and fixtures; this file cleans Chrome.
 * Node >=22, no packages. A missing browser is a failure, never a passing skip. */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const {spawn} = require('node:child_process');
const base = process.env.BASE_URL;
const expected = [process.env.EXPECTED_A, process.env.EXPECTED_B];
const related = process.env.EXPECT_RELATED === '1';
const chromePath = process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const output = path.resolve(__dirname, '../.lens-test-tmp/compare-browser');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(fn, label) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) { if (await fn()) return; await pause(75); }
  throw new Error('Timeout: ' + label);
}
class CDP {
  constructor(url) {
    this.ws = new WebSocket(url); this.id = 0; this.pending = new Map();
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener('open', resolve, {once:true});
      this.ws.addEventListener('error', reject, {once:true});
    });
    this.ws.addEventListener('message', event => {
      const message = JSON.parse(event.data), request = this.pending.get(message.id);
      if (request) { this.pending.delete(message.id); clearTimeout(request.timer);
        message.error ? request.reject(new Error(JSON.stringify(message.error))) : request.resolve(message.result); }
    });
  }
  async call(method, params = {}) {
    await this.ready;
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error('CDP timeout: ' + method)); }, 15000);
      this.pending.set(id, {resolve, reject, timer});
      this.ws.send(JSON.stringify({id, method, params}));
    });
  }
  async evaluate(expression) {
    const result = await this.call('Runtime.evaluate', {expression, returnByValue:true, awaitPromise:true});
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
  }
}
(async () => {
  let chrome, cdp, profile;
  const evidence = [];
  try {
    assert.ok(fs.existsSync(chromePath), 'Chrome missing; set CHROME_PATH');
    fs.mkdirSync(output, {recursive:true});
    profile = fs.mkdtempSync(path.join(os.tmpdir(), 'lens-compare-browser-'));
    chrome = spawn(chromePath, ['--headless=new','--remote-debugging-port=0', '--user-data-dir=' + profile,
      '--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update',
      '--disable-extensions','about:blank'], {stdio:['ignore','ignore','pipe']});
    let launchError = ''; chrome.stderr.on('data', d => { launchError = (launchError + d).slice(-2000); });
    chrome.on('error', error => { launchError = error.message; });
    const portfile = path.join(profile, 'DevToolsActivePort');
    await until(() => fs.existsSync(portfile), 'Chrome debugger ' + launchError);
    const port = Number(fs.readFileSync(portfile, 'utf8').split('\n')[0]);
    const target = await (await fetch('http://127.0.0.1:' + port + '/json/new?about:blank', {method:'PUT'})).json();
    cdp = new CDP(target.webSocketDebuggerUrl);
    await cdp.call('Page.enable'); await cdp.call('Runtime.enable');
    await cdp.call('Emulation.setDeviceMetricsOverride', {width:1440,height:900,deviceScaleFactor:1,mobile:false});
    async function rendered(pair) {
      await until(() => cdp.evaluate(`typeof DATA !== 'undefined' && DATA && DATA.a.trace === ${JSON.stringify(pair[0])} && DATA.b.trace === ${JSON.stringify(pair[1])} && document.querySelector('#meta').innerText.includes(${JSON.stringify(pair[0])})`), 'Compare rendered ' + pair);
      return cdp.evaluate(`({a:DATA.a.trace,b:DATA.b.trace,selA:document.querySelector('#selA').value,selB:document.querySelector('#selB').value,meta:document.querySelector('#meta').textContent,div:document.querySelector('#divHost').textContent,first:DATA.first_divergence,url:location.href})`);
    }
    async function check(search) {
      await cdp.call('Page.navigate', {url:base + '/compare' + search});
      const initial = await rendered(expected);
      assert.deepEqual([initial.selA,initial.selB], expected);
      if (related) {
        assert.ok(initial.meta.includes('A · Parent') && initial.meta.includes('B · Fork'), initial.meta);
        assert.equal(initial.first.kind, 'node_end');
        assert.ok(initial.div.includes('First behavioral divergence') && initial.div.includes('node_end'));
        assert.ok(!initial.first.changed_fields.includes('parent_run_id'));
      } else assert.ok(!initial.meta.includes(' · Parent') && !initial.meta.includes(' · Fork'));
      const screenshot = await cdp.call('Page.captureScreenshot', {format:'png',captureBeyondViewport:false});
      const filename = `compare-${new URL(base).port}-${search ? 'reverse-link' : 'startup'}.png`;
      fs.writeFileSync(path.join(output,filename), Buffer.from(screenshot.data,'base64'));
      await cdp.evaluate(`document.querySelector('#swapBtn').click()`);
      const swapped = await rendered([...expected].reverse());
      assert.deepEqual([swapped.selA,swapped.selB], [...expected].reverse());
      if (related) assert.ok(swapped.meta.includes('A · Fork') && swapped.meta.includes('B · Parent'));
      await cdp.evaluate(`document.querySelector('#goCompare').click()`);
      await rendered([...expected].reverse());
      evidence.push({search, initial, swapped, screenshot:path.join(output,filename)});
      console.log('PASS real Chrome', search || '/compare no-query', JSON.stringify({initial,swapped}));
    }
    await check('');
    if (related) await check('?a=' + expected[1] + '&b=' + expected[0]);
    fs.writeFileSync(path.join(output,`report-${new URL(base).port}.json`), JSON.stringify({base,expected,evidence},null,2));
  } finally {
    if (cdp) { try { await cdp.call('Browser.close'); } catch {} cdp.ws.close(); }
    if (chrome && chrome.exitCode === null) {
      await Promise.race([new Promise(resolve => chrome.once('exit',resolve)), pause(2000)]);
      if (chrome.exitCode === null) { chrome.kill(); await new Promise(resolve => chrome.once('exit',resolve)); }
    }
    if (profile) {
      for (let i=0; i<20; i++) { try { fs.rmSync(profile,{recursive:true,force:true}); break; }
        catch (error) { if (i===19) throw error; await pause(100); } }
    }
  }
})().catch(error => { console.error(error); process.exitCode=1; });
