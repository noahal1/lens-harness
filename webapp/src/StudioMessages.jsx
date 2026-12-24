import React from 'react'
import { esc, renderMsgText } from './studio-i18n.js'
import { Ic, PrismMark } from './icons.jsx'
import { StockDeskCard, StockScreenerCard } from './StockWidgets.jsx'
import { TPL_ICON } from './studio-protocol.js'

/* Welcome canvas shown when the chat is empty: hero copy + featured starters. */
export function WelcomeCanvas({ t, zh, featuredTpls, curTplName, pickTemplate, openBuilderEdit }) {
  return (
    <div className="welcome-wrap">
      <div className="welcome-head">
        <div className="welcome-mark"><PrismMark size={34} /></div>
        <h2>{t('heroTitle')}</h2>
        <p className="welcome-sub">
          {zh
            ? '把 agent 框架两次 await 之间的状态合并、条件路由与检查点全部摊开。'
            : 'See every state merge, conditional route, and checkpoint between awaits.'}
        </p>
      </div>

      <div className="welcome-flow">
        {t('heroSteps').map((st, i) => (
          <div className="wf-step" key={i}>
            <span className="wf-num">{i + 1}</span>
            <span className="wf-text" dangerouslySetInnerHTML={{ __html: esc(st).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>') }} />
          </div>
        ))}
      </div>

      {featuredTpls.length > 0 && (
        <div className="starter-section">
          <div className="starter-head">
            <span>{zh ? '推荐起步模板' : 'Featured starter templates'}</span>
            <button className="starter-edit" onClick={openBuilderEdit}>
              <Ic name="pencil" size={12} /> {zh ? '从空白画布开始' : 'Start on blank canvas'}
            </button>
          </div>
          <div className="starter-grid">
            {featuredTpls.map((tp) => {
              const desc = zh ? tp.desc : (tp.desc_en || tp.desc)
              return (
                <button
                  key={tp.name}
                  className={'starter-card' + (curTplName === tp.name ? ' on' : '')}
                  onClick={() => pickTemplate(tp)}
                >
                  <div className="sc-top">
                    <span className="sc-ic"><Ic name={TPL_ICON[tp.name] || 'puzzle'} size={15} /></span>
                    <span className="sc-name">{tp.name}</span>
                    {tp.cat && <span className="sc-cat">{tp.cat}</span>}
                  </div>
                  <div className="sc-desc">{desc}</div>
                </button>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}

/* One chat transcript row: assistant/user bubble, stock widgets, eval rows, diff link. */
export function Msg({ m, zh, api, analyzeStockInDesk, maybeLoadLens, setLastTrace }) {
  const cls = 'msg ' + m.role + (m.error ? ' error' : '') + (m.quiet ? ' quiet' : '') + (m.hero ? ' hero' : '')
  const st = m.run && m.run.state
  const isStockDesk = Boolean(st && st.operation_plan && st.analyst_signals)
  const isStockScreener = Boolean(st && Array.isArray(st.ranked_stocks) && st.ranked_stocks.length > 0)
  const parts = (isStockDesk || isStockScreener) && !m.decision ? [] : renderMsgText(m.text)
  if (m.quiet) {
    return (
      <div className={cls} data-i18n-msg="quiet">
        <span className="quiet-dot" />
        <span>{m.text}</span>
      </div>
    )
  }
  return (
    <div className={cls}>
      {m.role === 'assistant' && (
        <div className="msg-av">
          {m.error ? <Ic name="triangle-alert" size={14} /> : <PrismMark size={18} />}
        </div>
      )}
      <div className="msg-content">
        {isStockDesk && <StockDeskCard state={st} zh={zh} api={api} />}
        {isStockScreener && <StockScreenerCard state={st} zh={zh} onAnalyze={analyzeStockInDesk} api={api} />}
        {parts.map((p, i) => p.pre
          ? <pre key={i}>{p.pre}</pre>
          : <span key={i} dangerouslySetInnerHTML={{ __html: p.html }} />)}
        {m.eval && Array.isArray(m.eval.results) && (
          <div className="eval-inline">
            {m.eval.results.map((r, idx) => (
              <div key={idx} className={'eval-row ' + (r.passed ? 'ok' : 'fail')}>
                <span className={'eval-tag ' + (r.passed ? 'ok' : 'fail')}>{r.passed ? 'PASS' : 'FAIL'}</span>
                <span className="eval-nm">{r.name}</span>
                <span className="eval-meta">{r.status} · ss {r.supersteps} · {r.duration_ms}ms</span>
                <button
                  type="button"
                  className="eval-act"
                  onClick={() => { setLastTrace(null); maybeLoadLens({ trace: 'x', run_id: r.run_id }) }}
                >
                  {zh ? '看 Trace' : 'Trace'}
                </button>
                {r.baseline_trace && (
                  <a
                    className="eval-act"
                    href={'/compare?a=' + encodeURIComponent(r.baseline_trace) + '&b=' + encodeURIComponent(r.run_id)}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Diff
                  </a>
                )}
              </div>
            ))}
          </div>
        )}
        {m.run && m.parent_run_id && m.run.run_id && m.parent_run_id !== m.run.run_id && (
          <div className="msg-actions">
            <a
              className="msg-diff-link"
              href={'/compare?a=' + encodeURIComponent(m.parent_run_id) + '&b=' + encodeURIComponent(m.run.run_id)}
              target="_blank"
              rel="noreferrer"
            >
              <Ic name="git-compare" size={12} />
              <span>{zh ? '与原 Run 对比差异' : 'Compare with parent run'}</span>
            </a>
          </div>
        )}
      </div>
    </div>
  )
}
