import test from 'node:test'
import assert from 'node:assert/strict'
import { executionLabel, formatMetric, resultText, runStatus, latestRuns } from './execution-view.mjs'

test('execution labels distinguish deterministic, mock, real, mixed and unknown', () => {
  assert.equal(executionLabel({ mode: 'deterministic', provider_model: 'configured:model' }), '确定性流程：未调用模型')
  assert.equal(executionLabel({ mode: 'mock' }), 'Mock 演示')
  assert.equal(executionLabel({ mode: 'real', provider_model: 'openai:gpt-test' }), '真实模型：openai:gpt-test')
  assert.match(executionLabel({ mode: 'mixed' }, false), /Mixed/)
  assert.equal(executionLabel(null), '模型状态：待确认')
})

test('unobserved metrics are not invented as zero', () => {
  assert.equal(formatMetric(null), '未记录')
  assert.equal(formatMetric(undefined, false), 'Not recorded')
  assert.equal(formatMetric(0), '0')
  assert.equal(formatMetric(NaN), '未记录')
  assert.equal(formatMetric(123.456, false, ' ms'), '123.46 ms')
})

test('final answer preserves false, zero and structured values', () => {
  assert.equal(resultText(0, 'none'), '0')
  assert.equal(resultText(false, 'none'), 'false')
  assert.equal(resultText(null, 'none'), 'none')
  assert.equal(resultText({ answer: 'yes' }, 'none'), '{\n  "answer": "yes"\n}')
  assert.equal(runStatus('incomplete'), '未完成')
  assert.equal(runStatus('error', false), 'Failed')
})

test('resume replaces the interrupted status and does not create a self-diff', () => {
  const runs = [{ run_id: 'a', status: 'interrupted' }, { run_id: 'b', status: 'complete' }, { run_id: 'a', status: 'complete' }]
  assert.deepEqual(latestRuns(runs), [runs[1], runs[2]])
  assert.equal(latestRuns([runs[0], runs[2]]).length, 1)
  assert.equal(latestRuns(runs).at(-1).status, 'complete')
})
