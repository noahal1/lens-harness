/* Presentation only: execution truth and metrics come from server events. */
export function executionLabel(execution, zh = true) {
  const mode = execution?.mode || 'unknown'
  const model = execution?.provider_model || [execution?.provider, execution?.model].filter(Boolean).join(':')
  if (mode === 'deterministic') return zh ? '确定性流程：未调用模型' : 'Deterministic flow: no model calls'
  if (mode === 'mock') return zh ? 'Mock 演示' : 'Mock demo'
  if (mode === 'real') return (zh ? '真实模型：' : 'Real model: ') + (model || (zh ? '未记录型号' : 'model not recorded'))
  if (mode === 'mixed') return (zh ? '混合执行：真实模型 + Mock' : 'Mixed: real model + Mock') + (model ? ' · ' + model : '')
  return zh ? '模型状态：待确认' : 'Model status: unconfirmed'
}

export function formatMetric(value, zh = true, suffix = '') {
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toLocaleString(zh ? 'zh-CN' : 'en-US', { maximumFractionDigits: 2 }) + suffix
    : (zh ? '未记录' : 'Not recorded')
}

export function resultText(value, fallback) {
  if (value == null || value === '') return fallback
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}

export function runStatus(status, zh = true) {
  const labels = {
    complete: ['已完成', 'Complete'], interrupted: ['等待审批 / 已中断', 'Interrupted / awaiting approval'],
    incomplete: ['未完成', 'Incomplete'], error: ['运行失败', 'Failed'], failed: ['运行失败', 'Failed'],
  }
  return labels[status]?.[zh ? 0 : 1] || status || (zh ? '未知状态' : 'Unknown status')
}

export function latestRuns(runs) {
  const byId = new Map()
  for (const run of runs || []) {
    const id = run.run_id || run.id
    byId.delete(id)
    byId.set(id, run)
  }
  return [...byId.values()]
}
