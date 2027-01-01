import React from 'react'
import { Ic } from './icons.jsx'
import { TPL_ICON, diffBadge, llmBadge } from './studio-protocol.js'

/* Tonal sidebar: 5-stage learning path rail + rich template cards + my orchestrations + recent runs. */
export default function StudioSidebar({
  t, zh, tplQuery, setTplQuery,
  learningPath = [], activeStage = 0, setActiveStage, totalBuiltinCount = 0,
  filteredBuiltin, savedOrchs, curTplName, curRuns, runId, hasTrace,
  pickTemplate, openBuilderEdit, openSettings, sendRaw, buildTemplateButtons,
  setTplEdit, setLastTrace, maybeLoadLens, showRun,
}) {
  const stageMeta = {}
  for (const s of learningPath || []) stageMeta[s.stage] = s

  return (
    <aside className="studio-sidebar">
      <div className="sb-top">
        <button
          className="sb-new"
          onClick={() => sendRaw([JSON.stringify({ cmd: 'init', template: 'sequential' })])}
        >
          <Ic name="plus" size={14} />
          <span>{t('sbNew')}</span>
        </button>
        <div className="sb-search">
          <Ic name="search" size={13} />
          <input
            type="text"
            value={tplQuery}
            onChange={(e) => setTplQuery(e.target.value)}
            placeholder={zh ? `筛选 ${totalBuiltinCount || 17} 个模板 / 目标 / 路由…` : `Filter ${totalBuiltinCount || 17} templates…`}
            aria-label={zh ? '筛选模板' : 'Filter templates'}
          />
          {tplQuery && (
            <button className="sb-search-clear" onClick={() => setTplQuery('')} aria-label="clear">
              <Ic name="x" size={12} />
            </button>
          )}
        </div>
      </div>

      <div className="sb-sec sb-sec-row">
        <span className="sb-sec-title">
          <Ic name="compass" size={12} />
          {zh ? '学习路线' : 'Learning Path'}
        </span>
        <button
          className="sb-edit-link"
          title={zh ? '跳过模板，直接在画布上编辑编排' : 'Skip templates — edit on the canvas directly'}
          onClick={openBuilderEdit}
        >
          <Ic name="pencil" size={11} /> {zh ? '直接编辑' : 'Edit'}
        </button>
      </div>

      {learningPath.length > 0 && (
        <div className="sb-path-rail" role="group" aria-label={zh ? '按学习阶段筛选' : 'Filter by learning stage'}>
          <button
            type="button"
            className={'sb-stage-pill' + (activeStage === 0 ? ' on' : '')}
            aria-pressed={activeStage === 0}
            onClick={() => setActiveStage && setActiveStage(0)}
          >
            {zh ? '全部' : 'All'}
          </button>
          {learningPath.map((st, idx) => (
            <React.Fragment key={st.stage}>
              {idx > 0 && <span className="sb-stage-arr" aria-hidden="true">›</span>}
              <button
                type="button"
                className={'sb-stage-pill' + (activeStage === st.stage ? ' on' : '')}
                aria-pressed={activeStage === st.stage}
                title={zh ? `${st.stage}. ${st.label}：${st.summary}` : `${st.stage}. ${st.label_en}: ${st.summary_en}`}
                onClick={() => setActiveStage && setActiveStage(activeStage === st.stage ? 0 : st.stage)}
              >
                <span className="sb-stage-n">{st.stage}</span>
                <span>{zh ? st.label : st.label_en}</span>
              </button>
            </React.Fragment>
          ))}
        </div>
      )}

      <p className="sb-model-hint">{zh ? '模板标签说明能力；实际模型调用以顶部状态和运行结论为准。' : 'Template labels describe capabilities. Actual model calls appear in the header and run conclusion.'}</p>

      <div className="sb-scroll">
        <div className="sb-tpl">
          {(() => {
            const groups = []
            const seen = {}
            for (const tp of filteredBuiltin) {
              const stNum = Number(tp.stage || 99)
              if (!seen[stNum]) {
                seen[stNum] = []
                groups.push([stNum, seen[stNum]])
              }
              seen[stNum].push(tp)
            }
            if (!groups.length) {
              return <div className="sb-empty">{zh ? '没有匹配的模板' : 'No matching templates'}</div>
            }
            return groups.map(([stNum, list]) => {
              const info = stageMeta[stNum]
              const heading = info
                ? `0${info.stage} · ${zh ? info.label : info.label_en}`
                : (list[0].cat || (zh ? '其他' : 'Other'))
              const sub = info ? (zh ? info.summary : info.summary_en) : ''
              return (
                <details key={`${stNum}:${activeStage}:${tplQuery}`} className="sb-cat" open={Boolean(tplQuery.trim() || activeStage > 0)}>
                  <summary className="sb-cat-head">
                    <Ic name="chevron-right" size={14} />
                    <span className="sb-cat-label">{heading}</span>
                    <span className="sb-cat-cnt">{list.length}</span>
                  </summary>
                  {sub && <div className="sb-cat-sub">{sub}</div>}
                  {list.map((tp) => {
                    const diff = diffBadge(tp.difficulty, zh)
                    const llm = llmBadge(tp.uses_real_llm, zh)
                    const goal = (zh ? tp.goal : (tp.goal_en || tp.goal)) || (zh ? tp.desc : (tp.desc_en || tp.desc)) || ''
                    const nodes = tp.node_count || 0
                    const route = tp.expected_route || ''
                    return (
                      <button
                        key={tp.name}
                        className={'tpl-card' + (curTplName === tp.name ? ' on' : '')}
                        title={
                          (zh ? tp.desc : (tp.desc_en || tp.desc))
                          + '\n' + (zh ? '学习目标: ' : 'Goal: ') + goal
                          + (route ? '\n' + (zh ? '预期路由: ' : 'Route: ') + route : '')
                          + '\n' + (zh ? '默认输入: ' : 'Default input: ') + JSON.stringify(tp.input || {})
                        }
                        onClick={() => pickTemplate(tp)}
                      >
                        <span className="tpl-name">
                          <span className="tpl-ic"><Ic name={TPL_ICON[tp.name] || 'puzzle'} size={13} /></span>
                          <span className="tpl-id">{tp.name}</span>
                          <span className={'tpl-diff ' + diff.cls}>{diff.label}</span>
                          <span
                            className="tpl-edit"
                            title={zh ? '编辑名称/分类/描述' : 'edit name/category/description'}
                            onClick={(e) => {
                              e.stopPropagation()
                              setTplEdit({ orig: tp.name, name: tp.name, cat: tp.cat || '', desc: tp.desc || '', desc_en: tp.desc_en || '' })
                            }}
                          >
                            <Ic name="pencil" size={11} />
                          </span>
                        </span>
                        <span className="tpl-goal">{goal}</span>
                        <span className="tpl-meta">
                          {nodes > 0 && <span className="tpl-chip">{nodes} {zh ? '节点' : 'nodes'}</span>}
                          <span className={'tpl-chip llm-' + llm.cls}>{llm.label}</span>
                        </span>
                        {route && (
                          <span className="tpl-route" title={route}>
                            <span className="tpl-route-k">{zh ? '路由' : 'Route'}</span>
                            <span className="tpl-route-v">{route}</span>
                          </span>
                        )}
                      </button>
                    )
                  })}
                </details>
              )
            })
          })()}
        </div>

        {savedOrchs.length > 0 && (
          <div className="sb-block">
            <div className="sb-sec"><Ic name="dna" size={12} /> {t('sbMy')}</div>
            <div className="sb-tpl">
              {savedOrchs.map((tp) => (
                <button
                  key={tp.name}
                  className={'sb-item' + (curTplName === tp.name ? ' on' : '')}
                  title={(tp.desc || '') + '\n' + (zh ? '点击载入；Shift+点击删除' : 'click to load; Shift+click to delete')}
                  onClick={(ev) => {
                    if (ev.shiftKey) {
                      sendRaw([JSON.stringify({ cmd: 'delete_orchestration', name: tp.name })], { quiet: true })
                      setTimeout(buildTemplateButtons, 400)
                      return
                    }
                    pickTemplate(tp)
                  }}
                >
                  <span className="tpl-name">
                    <span className="tpl-ic"><Ic name="dna" size={13} /></span>
                    <span className="tpl-id">{tp.name}</span>
                    {tp.node_count > 0 && <span className="tpl-chip" style={{ marginLeft: 'auto' }}>{tp.node_count}</span>}
                  </span>
                </button>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="sb-runs-box">
        <div className="sb-sec sb-sec-row">
          <span className="sb-sec-title"><Ic name="activity" size={12} /> {t('sbRuns')}</span>
          <span className="sb-sec-right">
            {(curRuns || []).length >= 2 && (() => {
              const a = curRuns[curRuns.length - 2].run_id || curRuns[curRuns.length - 2].id
              const b = curRuns[curRuns.length - 1].run_id || curRuns[curRuns.length - 1].id
              return (
                <a
                  className="sb-diff-link"
                  href={'/compare?a=' + encodeURIComponent(a) + '&b=' + encodeURIComponent(b)}
                  target="_blank"
                  rel="noreferrer"
                  title={zh ? '对比最近两次运行' : 'Compare latest two runs'}
                >
                  <Ic name="git-compare" size={11} /> {zh ? '对比' : 'Diff'}
                </a>
              )
            })()}
            <span className="sb-count">{(curRuns || []).length}</span>
          </span>
        </div>
        <div className="sb-runs">
          {!(curRuns || []).length ? (
            <div className="sb-empty-sm">{zh ? '运行后记录会出现在这里' : 'Recent runs appear here'}</div>
          ) : (
            (curRuns || []).slice().reverse().map((r) => {
              const id = r.run_id || r.id || ''
              const isActive = runId && id === runId && hasTrace
              const otherTarget = r.parent_run_id && r.parent_run_id !== id
                ? r.parent_run_id
                : (runId && runId !== id ? runId : '')
              return (
                <div key={id} className={'sb-run-row' + (isActive ? ' on' : '')}>
                  <button
                    className={'sb-run-btn' + (isActive ? ' on' : '')}
                    onClick={() => {
                      if (showRun) { showRun(r); return }
                      setLastTrace(null)
                      maybeLoadLens({ trace: id, run_id: id, reveal: true })
                    }}
                  >
                    <span className={'run-dot ' + (r.status || 'complete')} />
                    <span className="run-id">{id.slice(0, 12)}</span>
                    {r.forked_from ? <span className="run-fork">fork</span> : null}
                    {r.status ? <span className={'st ' + r.status}>{r.status}</span> : null}
                  </button>
                  {otherTarget && (
                    <a
                      className="sb-run-cmp"
                      href={'/compare?a=' + encodeURIComponent(otherTarget) + '&b=' + encodeURIComponent(id)}
                      target="_blank"
                      rel="noreferrer"
                      title={(zh ? '与 ' : 'Compare with ') + otherTarget}
                    >
                      <Ic name="git-compare" size={11} />
                    </a>
                  )}
                </div>
              )
            })
          )}
        </div>
      </div>

      <div className="sb-foot">
        <button onClick={openSettings}>
          <Ic name="settings" size={14} /> <span>{t('sbSettings')}</span>
        </button>
      </div>
    </aside>
  )
}
