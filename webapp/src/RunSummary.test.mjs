import test, { after, before } from 'node:test'
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

let server
let RunSummary
before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL('..', import.meta.url)),
    configFile: false,
    server: { middlewareMode: true, watch: null },
    appType: 'custom',
  })
  RunSummary = (await server.ssrLoadModule('/src/RunSummary.jsx')).default
})
after(async () => { await server?.close() })

const render = (learning_recap, zh = false) => renderToStaticMarkup(React.createElement(RunSummary, {
  run: { run_id: 'test-run', status: 'complete', summary: { learning_recap } }, zh,
}))
const recapMarkup = (html) => html.slice(html.indexOf('<details class="run-call-details learning-recap"'), html.indexOf('<div class="run-summary-actions"'))

test('ordinary summaries omit the optional learning recap', () => {
  for (const value of [undefined, null, false, 'invalid', []]) {
    assert.doesNotMatch(render(value), /learning-recap/)
  }
})

test('learning recap renders its recorded fields and stays collapsed without a failure', () => {
  const html = recapMarkup(render({
    learning_goal: 'Understand routing', expected_route: ['start', 'answer', '__end__'],
    actual_route: ['start', 'answer'], model_calls: 2,
    tokens: { total: 42, prompt: 30, completion: 12 }, duration_ms: 125,
    stop_reason: 'completed', error: 'recorded warning',
    key_state_changes: ['answer', 'messages'], failure_point: null, takeaway: 'Check route conditions',
  }))
  assert.match(html, /^<details class="run-call-details learning-recap"><summary>Learning recap<\/summary>/)
  for (const text of ['Understand routing', 'Expected route', 'start → answer → END', 'Actual route', 'Model calls', '>2<', 'Total tokens', '>42<', 'Input tokens', '>30<', 'Output tokens', '>12<', '125 ms', 'completed', 'recorded warning', 'Key state changes', '<code>answer</code>', '<code>messages</code>', 'Check route conditions']) {
    assert.ok(html.includes(text), `Missing recorded field: ${text}`)
  }
  assert.doesNotMatch(html, /learning-failure-point|Not recorded/)
})

test('failure point opens both recap and failure details with exact node and sequence', () => {
  const html = recapMarkup(render({ failure_point: { node: 'validate', kind: 'node_error', error: '<bad input>', seq: 0 }, takeaway: 'Validate before model call' }, true))
  assert.match(html, /^<details class="run-call-details learning-recap" open="">/)
  assert.match(html, /<details class="run-call-details learning-failure-point" open=""><summary>失败详情<\/summary>/)
  for (const text of ['学习复盘', '<dt>node</dt><dd>validate</dd>', '<dt>kind</dt><dd>node_error</dd>', '<dt>seq</dt><dd>0</dd>', '&lt;bad input&gt;', 'Validate before model call']) {
    assert.ok(html.includes(text), `Missing failure field: ${text}`)
  }
})

test('sparse recap omits unrecorded fields instead of placeholders and preserves zero metrics', () => {
  const html = recapMarkup(render({ learning_goal: 'One goal', actual_route: [], expected_route: null, tokens: {}, key_state_changes: [], error: '', model_calls: 0, duration_ms: 0 }))
  assert.ok(html.includes('One goal'))
  assert.match(html, /<dt>Model calls<\/dt><dd>0<\/dd>/)
  assert.match(html, /<dt>Run duration<\/dt><dd>0 ms<\/dd>/)
  assert.doesNotMatch(html, /Expected route|Actual route|Total tokens|Input tokens|Output tokens|stop_reason|Key state changes|Failure details|Takeaway|Not recorded|<h4>Error/)
})

test('numeric token totals and partial failure records remain renderable', () => {
  const html = recapMarkup(render({ tokens: 0, failure_point: { node: 'answer' } }))
  assert.match(html, /<dt>Total tokens<\/dt><dd>0<\/dd>/)
  assert.match(html, /<dt>node<\/dt><dd>answer<\/dd>/)
  assert.doesNotMatch(html, /<dt>kind|<dt>seq|Not recorded/)
})

test('an empty failure record opens disclosures without inventing detail fields', () => {
  const html = recapMarkup(render({ failure_point: {} }))
  assert.match(html, /^<details class="run-call-details learning-recap" open="">/)
  assert.match(html, /<details class="run-call-details learning-failure-point" open="">/)
  assert.doesNotMatch(html, /<dl|<p|Not recorded/)
})
