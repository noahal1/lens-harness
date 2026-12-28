import React from 'react'
import { Ic } from './icons.jsx'
import { executionLabel, formatMetric, resultText, runStatus } from './execution-view.mjs'

function LearningRecap({ recap, zh }) {
  if (!recap || typeof recap !== 'object' || Array.isArray(recap)) return null
  const hasValue = (value) => value != null && value !== ''
  const routeText = (route) => Array.isArray(route)
    ? route.map((node) => node === '__end__' ? 'END' : resultText(node, '')).join(' → ')
    : resultText(route, '')
  const failure = recap.failure_point && typeof recap.failure_point === 'object' && !Array.isArray(recap.failure_point)
    ? recap.failure_point : null
  const failureFields = failure
    ? [['node', failure.node], ['kind', failure.kind], ['seq', failure.seq]].filter(([, value]) => hasValue(value))
    : []
  const tokenMetrics = typeof recap.tokens === 'number'
    ? [[zh ? 'Token 总数' : 'Total tokens', recap.tokens]]
    : recap.tokens && typeof recap.tokens === 'object'
      ? [[zh ? 'Token 总数' : 'Total tokens', recap.tokens.total], [zh ? '输入 token' : 'Input tokens', recap.tokens.prompt], [zh ? '输出 token' : 'Output tokens', recap.tokens.completion]]
      : []
  const metrics = [
    [zh ? '模型调用' : 'Model calls', recap.model_calls, ''],
    ...tokenMetrics.map(([label, value]) => [label, value, '']),
    [zh ? '运行耗时' : 'Run duration', recap.duration_ms, ' ms'],
  ].filter(([, value]) => typeof value === 'number' && Number.isFinite(value))
  return (
    <details className="run-call-details learning-recap" open={Boolean(failure)}>
      <summary>{zh ? '学习复盘' : 'Learning recap'}</summary>
      {hasValue(recap.learning_goal) && <div><h4>{zh ? '学习目标' : 'Learning goal'}</h4><p>{resultText(recap.learning_goal, '')}</p></div>}
      {hasValue(recap.expected_route) && (!Array.isArray(recap.expected_route) || recap.expected_route.length > 0) && <div><h4>{zh ? '预期路由' : 'Expected route'}</h4><p>{routeText(recap.expected_route)}</p></div>}
      {hasValue(recap.actual_route) && (!Array.isArray(recap.actual_route) || recap.actual_route.length > 0) && <div><h4>{zh ? '实际路由' : 'Actual route'}</h4><p>{routeText(recap.actual_route)}</p></div>}
      {metrics.length > 0 && <dl className="run-metrics">{metrics.map(([label, value, suffix]) => <div key={label}><dt>{label}</dt><dd>{formatMetric(value, zh, suffix)}</dd></div>)}</dl>}
      {hasValue(recap.stop_reason) && <p><strong>stop_reason: </strong>{resultText(recap.stop_reason, '')}</p>}
      {hasValue(recap.error) && <div><h4>{zh ? '错误' : 'Error'}</h4><p>{resultText(recap.error, '')}</p></div>}
      {Array.isArray(recap.key_state_changes) && recap.key_state_changes.length > 0 && <div><h4>{zh ? '关键状态变更' : 'Key state changes'}</h4><ul>{recap.key_state_changes.map((field, index) => <li key={index}><code>{resultText(field, '')}</code></li>)}</ul></div>}
      {failure && <details className="run-call-details learning-failure-point" open>
        <summary>{zh ? '失败详情' : 'Failure details'}</summary>
        {failureFields.length > 0 && <dl>{failureFields.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{resultText(value, '')}</dd></div>)}</dl>}
        {hasValue(failure.error) && <p>{resultText(failure.error, '')}</p>}
      </details>}
      {hasValue(recap.takeaway) && <div><h4>{zh ? '学习要点' : 'Takeaway'}</h4><p>{resultText(recap.takeaway, '')}</p></div>}
    </details>
  )
}

export default function RunSummary({ run, zh, onTrace, compareWith }) {
  const summary = run.summary
  if (!summary) return null
  const missing = zh ? '未记录' : 'Not recorded'
  const tokens = summary.tokens || {}
  const routes = summary.routes || []
  const issues = summary.issues || []
  const execution = { mode: summary.mode, provider_model: summary.provider_model }
  return (
    <section className={'run-summary status-' + run.status} aria-label={zh ? '运行结论' : 'Run conclusion'}>
      <div className="run-summary-head">
        <h3><Ic name={issues.length ? 'triangle-alert' : 'check'} size={16} />{runStatus(run.status, zh)}</h3>
        <code>{run.run_id}</code>
      </div>
      <div className={'execution-banner mode-' + summary.mode}>{executionLabel(execution, zh)}</div>
      <dl className="run-metrics">
        <div><dt>{zh ? '模型调用' : 'Model calls'}</dt><dd>{formatMetric(summary.model_calls, zh)}</dd></div>
        <div><dt>{zh ? '运行耗时' : 'Run duration'}</dt><dd>{formatMetric(summary.duration_ms, zh, ' ms')}</dd></div>
        <div><dt>{zh ? 'Token 总数' : 'Total tokens'}</dt><dd>{formatMetric(tokens.total, zh)}{!tokens.complete && tokens.total != null ? (zh ? '（部分）' : ' (partial)') : ''}</dd></div>
        <div><dt>stop_reason</dt><dd>{summary.stop_reason || missing}</dd></div>
      </dl>
      <div className="run-answer"><h4>{zh ? '最终答案' : 'Final answer'}</h4><p>{resultText(summary.final_answer, zh ? '本次未提供明确的最终答案，查看原始输出、路由或中断点。' : 'No explicit final answer recorded. Check raw output, routes or interruptions.')}</p></div>
      <div className="run-route"><h4>{zh ? '关键路由' : 'Key route'}</h4>
        {routes.length ? <ol>{routes.map((route, index) => <li key={index}>
          <code>{route.source}</code><span aria-hidden="true"> → </span><code>{Array.isArray(route.selected) ? route.selected.map((node) => node === '__end__' ? 'END' : node).join(' + ') : resultText(route.selected, missing)}</code>
          {route.condition && <span className="route-reason">{zh ? '条件：' : 'Condition: '}{resultText(route.condition, missing)}</span>}
        </li>)}</ol> : <p>{zh ? '没有记录条件路由。' : 'No conditional route recorded.'}</p>}
      </div>
      <div className={'run-issues' + (issues.length ? ' has-issues' : '')}><h4>{zh ? '异常 / 中断点' : 'Issues / interruptions'}</h4>
        {issues.length ? issues.map((issue, index) => <p key={index}><strong>{issue.kind}</strong>{issue.node ? ' · ' + issue.node : ''}{issue.checkpoint_id ? ' · ' + issue.checkpoint_id : ''}<br />{resultText(issue.error || issue.problem || issue.payload, '')}</p>) : <p>{zh ? '未记录异常或中断。' : 'No issues or interruptions recorded.'}</p>}
      </div>
      <details className="run-call-details"><summary>{zh ? '模型调用明细与 token' : 'Model calls and token details'}</summary>
        <p>{zh ? '输入 / 输出 token：' : 'Input / output tokens: '}{formatMetric(tokens.prompt, zh)} / {formatMetric(tokens.completion, zh)}</p>
        {(summary.calls || []).map((call, index) => <div className="run-call" key={index}><code>{call.node}</code><span>{call.source} · {[call.provider, call.model].filter(Boolean).join(':') || missing} · {formatMetric(call.duration_ms, zh, ' ms')}</span><pre>{JSON.stringify(call.usage, null, 2)}</pre></div>)}
        <p className="run-scope">{zh ? '仅统计本次执行片段；恢复与分叉不重复计入历史调用。未记录不等于 0。' : 'This execution segment only; resume/fork exclude historical calls. Not recorded does not mean zero.'}</p>
      </details>
      <LearningRecap recap={summary.learning_recap} zh={zh} />
      <div className="run-summary-actions">
        <button type="button" onClick={onTrace}><Ic name="eye" size={14} />{zh ? '展开 Trace' : 'Open trace'}</button>
        {compareWith && <a href={'/compare?a=' + encodeURIComponent(compareWith) + '&b=' + encodeURIComponent(run.run_id)} target="_blank" rel="noreferrer"><Ic name="git-compare" size={14} />{zh ? '对比原运行' : 'Compare parent'}</a>}
      </div>
    </section>
  )
}
