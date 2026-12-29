import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'
import { curLang } from './studio-i18n.js'

// Node has no browser storage by default; keep explicit preference cases isolated.
test('first visit defaults to Chinese even with an English browser locale', () => {
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => null } })
  try { assert.equal(curLang(), 'zh') } finally {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous)
    else delete globalThis.localStorage
  }
})
test('explicit language preferences survive reload and inaccessible storage falls back', () => {
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  try {
    for (const value of ['en', 'zh', 'invalid']) {
      Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => value } })
      assert.equal(curLang(), value === 'en' ? 'en' : 'zh')
    }
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: () => { throw Error('blocked') } } })
    assert.equal(curLang(), 'zh')
  } finally {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous)
    else delete globalThis.localStorage
  }
})
const compare = readFileSync(new URL('../../lens_harness/web/compare.html', import.meta.url), 'utf8')
const helpers = compare.slice(compare.indexOf('function comparisonRun('), compare.indexOf('var COMPARISON_RUNS'))
const context = vm.createContext({})
vm.runInContext(helpers, context)
const runs = [{ run_id: 'fork', parent_run_id: 'parent' }, { run_id: 'parent' }, { run_id: 'other' }]
test('initial reversed fork links normalize to parent A and fork B', () => {
  assert.deepEqual(Array.from(context.parentFirst('fork', 'parent', runs)), ['parent', 'fork'])
  assert.deepEqual(Array.from(context.parentFirst('parent', 'fork', runs)), ['parent', 'fork'])
})
test('unrelated traces and unavailable metadata preserve requested direction', () => {
  assert.deepEqual(Array.from(context.parentFirst('fork', 'other', runs)), ['fork', 'other'])
  assert.deepEqual(Array.from(context.parentFirst('fork', 'parent', [])), ['fork', 'parent'])
})
test('comparison labels distinguish parent and fork without claiming unrelated roles', () => {
  assert.equal(context.comparisonRole('parent', 'fork', runs), ' · Parent')
  assert.equal(context.comparisonRole('fork', 'parent', runs), ' · Fork')
  assert.equal(context.comparisonRole('parent', 'other', runs), '')
})
test('manual Compare and Swap keep the selected direction', () => {
  assert.match(compare, /loadDiff\(selA\.value, selB\.value\)/)
  const manual = compare.slice(compare.indexOf('document.getElementById("goCompare")'), compare.indexOf('if (!qa && !qb)'))
  assert.doesNotMatch(manual, /parentFirst/)
})
test('Lens also defaults to Chinese and respects the explicit English choice', () => {
  const lens = readFileSync(new URL('../../lens_harness/web/index.html', import.meta.url), 'utf8')
  const source = lens.slice(lens.indexOf('function t(key)'), lens.indexOf('var TERMINAL ='))
  for (const choice of [null, 'en', 'zh', 'invalid']) {
    const page = vm.createContext({ LANG: null, localStorage: { getItem: () => choice },
      navigator: { language: 'en-US' }, I18N: { zh: { connecting: '连接' }, en: { connecting: 'connecting' } } })
    vm.runInContext(source, page)
    assert.equal(page.tLang(), choice === 'en' ? 'en' : 'zh')
  }
})
