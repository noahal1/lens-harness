import React from 'react'
import { Ic } from './icons.jsx'
import { TPL_ICON } from './studio-protocol.js'

/* Tonal sidebar: templates (filtered by query) + my orchestrations + recent runs. */
export default function StudioSidebar({
  t, zh, tplQuery, setTplQuery, filteredBuiltin, savedOrchs, curTplName, curRuns, runId, hasTrace,
  pickTemplate, openBuilderEdit, openSettings, sendRaw, buildTemplateButtons,
  setTplEdit, setLastTrace, maybeLoadLens,
}) {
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
            placeholder={zh ? '筛选 15 个模板…' : 'Filter templates…'}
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
        <span className="sb-sec-title"><Ic name="layers" size={12} />{t('sbTemplates')}</span>
        <button
          className="sb-edit-link"
          title={zh ? '跳过模板，直接在画布上编辑编排' : 'Skip templates — edit on the canvas directly'}
          onClick={openBuilderEdit}
        >
          <Ic name="pencil" size={11} /> {zh ? '直接编辑' : 'Edit'}
        </button>
      </div>

      <div className="sb-scroll">
        <div className="sb-tpl">
          {(() => {
            const groups = []
            const seen = {}
            for (const tp of filteredBuiltin) {
              const c = tp.cat || ''
              if (!seen[c]) { seen[c] = []; groups.push([c, seen[c]]) }
              seen[c].push(tp)
            }
            if (!groups.length) {
              return <div className="sb-empty">{zh ? '没有匹配的模板' : 'No matching templates'}</div>
            }
            return groups.map(([cat, list]) => (
              <div key={cat || '_'} className="sb-cat">
                {cat && <div className="sb-cat-label">{cat}</div>}
                {list.map((tp) => (
                  <button
                    key={tp.name}
                    className={curTplName === tp.name ? 'on' : ''}
                    title={(zh ? tp.desc : (tp.desc_en || tp.desc)) + '\n' + (zh ? '默认输入: ' : 'default input: ') + JSON.stringify(tp.input || {})}
                    onClick={() => pickTemplate(tp)}
                  >
                    <span className="tpl-name">
                      <span className="tpl-ic"><Ic name={TPL_ICON[tp.name] || 'puzzle'} size={13} /></span>
                      <span className="tpl-id">{tp.name}</span>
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
                    <span className="tpl-desc">{zh ? tp.desc : (tp.desc_en || tp.desc) || ''}</span>
                  </button>
                ))}
              </div>
            ))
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
                      setLastTrace(null)
                      maybeLoadLens({ trace: 'x', run_id: id })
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
