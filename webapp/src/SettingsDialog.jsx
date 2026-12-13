import React, { useState } from 'react'
import { Button, Switch, TextArea, TextField, Select } from '@radix-ui/themes'
import { esc } from './studio-i18n.js'
import { Ic } from './icons.jsx'
import { toolLib, saveToolLib } from './tool-lib.js'
import MonacoEditor from './MonacoEditor.jsx'

const FREE_PRESETS = [
  { prov: 'openrouter', model: 'deepseek/deepseek-chat-v3:free', key: 'freeOr' },
  { prov: 'zhipu', model: 'glm-4-flash', key: 'freeZhipu' },
  { prov: 'qwen', model: 'qwen-turbo', key: 'freeQwen' },
  { prov: 'ollama', model: 'llama3.2', key: 'freeOllama' },
  { prov: '__custom', model: 'Qwen/Qwen2.5-7B-Instruct', key: 'freeSilicon', base: 'https://api.siliconflow.cn/v1' },
]

function mpIsFree(id) {
  const s = String(id).toLowerCase()
  return s.includes(':free') || s.includes('-free') || s.includes('_free')
    || s.includes('flash') || s.includes('mini') || s.includes('nano')
    || s.includes('glm-4-flash') || s.startsWith('ollama/') || s.includes('small')
}

/* Settings dialog — the deep module for everything behind the gear button:
   model (provider/key/picker), custom tools, plugins, KB manager, language.
   Owns the closures that only serve the dialog; StudioApp passes state and
   the io seam (api / sendRaw / add / openPlugins / refreshTools). */

export default function SettingsDialog({
  t, zh, langState, settingsPane, mp, mpOpen, plugins, kb, kbForm, kg, kgForm, cv, cvForm,
  provider, model, llmProviders, llmProvider, llmModel, llmKey, llmBaseUrl, llmStatus, realLlm,
  toolName, toolDesc, toolCode, toolStatus, toolLibState, specTools,
  setLangState, setSettingsPane, setMp, setMpOpen, setPlugins, setKb, setKbForm, setKg, setKgForm, setCv, setCvForm,
  setProvider, setModel, setLlmProvider, setLlmModel, setLlmKey, setLlmBaseUrl, setLlmStatus, setRealLlm,
  setToolName, setToolDesc, setToolCode, setToolStatus, setToolLibState, setSpecTools,
  api, sendRaw, add, openPlugins, refreshTools, setSettingsOpen,
}) {
  const mpShown = (mp.models || []).filter((m) => {
    if (mp.filter === 'free' && !mpIsFree(m)) return false
    if (mp.filter === 'paid' && mpIsFree(m)) return false
    if (mp.query.trim() && !m.toLowerCase().includes(mp.query.trim().toLowerCase())) return false
    return true
  })

  const saveLlm = async () => {
    let prov = llmProvider
    if (prov === 'mock') { setLlmStatus({ text: t('mockNow'), ok: false }); return }
    let name = prov
    if (prov === '__custom') {
      name = (llmBaseUrl.match(/:\/\/([^\.]+)/) || [])[1] || 'custom'
      name = name.replace(/[^a-z0-9-]/gi, '-').toLowerCase()
      if (!llmBaseUrl) { setLlmStatus({ text: t('baseUrlRequired'), ok: false }); return }
    }
    if (!llmModel.trim()) { setLlmStatus({ text: t('modelPh'), ok: false }); return }
    const payload = { cmd: 'set_llm', provider: name, model: llmModel.trim(), key: llmKey.trim() }
    if (prov === '__custom') payload.base_url = llmBaseUrl.trim()
    setLlmStatus({ text: '...', ok: false })
    await sendRaw([JSON.stringify(payload)])
    setLlmKey('')
    setLlmStatus({ text: '✓ ' + name + ':' + llmModel.trim(), ok: true })
    setProvider(name); setModel(llmModel.trim())
  }

  const clearLlm = async () => {
    await sendRaw([JSON.stringify({ cmd: 'set_llm', clear: true })])
    setProvider('mock'); setModel('')
    setLlmStatus({ text: t('clearedModel'), ok: false })
  }

  const toggleRealLlm = async () => {
    const on = !realLlm
    const res = await api({ cmd: 'real_llm', on })
    const msg = (res.messages || []).slice(-1)[0]
    if (res.ok !== false) setRealLlm(on)
    setLlmStatus({ text: (msg && msg.text) || (on ? 'real llm on' : 'mock'), ok: res.ok !== false })
  }

  const fetchModels = async () => {
    if (llmProvider === 'mock') { setLlmStatus({ text: t('mockNow'), ok: false }); return }
    const payload = { cmd: 'llm_models', provider: llmProvider === '__custom' ? 'custom' : llmProvider }
    if (llmKey.trim()) payload.key = llmKey.trim()
    if (llmProvider === '__custom') {
      payload.base_url = llmBaseUrl.trim()
      if (!payload.base_url) { setLlmStatus({ text: t('baseUrlRequired'), ok: false }); return }
    }
    setLlmStatus({ text: '...', ok: false })
    try {
      const res = await api(payload)
      if (!res.ok) {
        const msg = (res.messages || []).map((m) => m.text).join(' ') || t('fetchFail')
        setLlmStatus({ text: msg, ok: false })
        return
      }
      setMp({ models: res.models || [], filter: 'all', query: '', sel: llmModel.trim() })
      setMpOpen(true)
      setLlmStatus({ text: (res.models || []).length ? '✓ ' + (res.models || []).length : t('fetchNone'), ok: (res.models || []).length > 0 })
    } catch (e) {
      setLlmStatus({ text: t('fetchFail') + ': ' + e.message, ok: false })
    }
  }

  const saveTool = async () => {
    if (!toolName.trim()) { setToolStatus(t('toolNameLbl') + '?'); return }
    const rec = { name: toolName.trim(), desc: toolDesc.trim(), code: toolCode.trim() }
    const lib = toolLib().filter((x) => x.name !== rec.name)
    lib.push(rec); saveToolLib(lib); setToolLibState(lib)
    const r = await api({ cmd: 'add_tool', name: rec.name, desc: rec.desc, code: rec.code })
    for (const m of r.messages || []) add(m.role === 'user' ? 'user' : 'assistant', m.text, m)
    setToolStatus(t('toolSaved'))
    refreshTools()
  }

  const genTool = async () => {
    if (!toolName.trim() || !toolDesc.trim()) { setToolStatus(t('toolNameLbl') + ' / ' + t('toolDescLbl') + '?'); return }
    setToolStatus('...')
    const r = await api({ cmd: 'generate_tool_code', name: toolName.trim(), desc: toolDesc.trim() })
    if (r.ok && r.code) { setToolCode(r.code); setToolStatus('') }
    else { for (const m of r.messages || []) add('assistant', m.text, m); setToolStatus('') }
  }

  const togglePlugin = async (pl) => {
    try {
      const res2 = await api({ cmd: 'plugin_toggle', name: pl.name, enabled: !pl.enabled })
      for (const m of res2.messages || []) add(m.role === 'user' ? 'user' : 'assistant', m.text, m)
      openPlugins()
    } catch (e) { add('assistant', t('requestFailed') + e.message, { error: true }) }
  }

  const kbDelete = async (d) => {
    if (!window.confirm(zh ? '删除「' + d.title + '」？' : 'Delete "' + d.title + '"?')) return
    await api({ cmd: 'kb_delete', title: d.title })
    add('assistant', t('kbDeleted') + d.title)
    openPlugins()
  }

  const kbSave = async () => {
    if (!kbForm.title.trim() || !kbForm.text.trim()) return
    await api({ cmd: 'kb_write', title: kbForm.title.trim(), text: kbForm.text.trim() })
    add('assistant', t('kbSaved') + kbForm.title.trim())
    setKbForm(null)
    openPlugins()
  }

  const kgDelete = async (tr) => {
    const label = tr.s + ' --[' + tr.r + ']→ ' + tr.o
    if (!window.confirm(zh ? '删除这条事实：' + label + ' ？' : 'Remove: ' + label + '?')) return
    await api({ cmd: 'kg_delete', subj: tr.s, rel: tr.r, obj: tr.o })
    add('assistant', t('kgDeleted') + label)
    openPlugins()
  }

  const kgSave = async () => {
    const s = kgForm.s.trim(), r = kgForm.r.trim(), o = kgForm.o.trim()
    if (!s || !r || !o) return
    await api({ cmd: 'kg_add', subj: s, rel: r, obj: o })
    add('assistant', t('kgSaved') + s + ' --[' + r + ']→ ' + o)
    setKgForm(null)
    openPlugins()
  }

  const cvSave = async () => {
    const name = cvForm.name.trim()
    if (!name) return
    await api({ cmd: 'var_set', name, value: cvForm.value })
    add('assistant', t('cvSaved') + name)
    setCvForm(null)
    openPlugins()
  }

  const cvDelete = async (name) => {
    if (!window.confirm(zh ? '删除变量「' + name + '」？' : 'Delete variable "' + name + '"?')) return
    await api({ cmd: 'var_delete', name })
    add('assistant', t('cvDeleted') + name)
    openPlugins()
  }

  const setLangChoice = (lg) => {
    try { localStorage.setItem('lens-lang', lg) } catch (e) {}
    setLangState(lg)
  }

  const paneBtn = (id, iconName, label, sub) => (
    <button
      key={id}
      className={settingsPane === id ? 'active' : ''}
      onClick={() => setSettingsPane(id)}
    >
      <Ic name={iconName} />
      <span>
        {label}
        <span className="tsub">{sub}</span>
      </span>
    </button>
  )

  return (
    <>
        <div className="settings-veil" onClick={() => setSettingsOpen(false)} />
        <div className="settings-dialog" role="dialog" aria-modal="true" aria-label="settings">
          <div className="settings-head">
            <div>
              <h2>{t('setTitle')}</h2>
              <p className="settings-sub">{zh ? '模型连接、自定义工具、插件能力与偏好设置' : 'Model provider, custom tools, plugins, and workspace preferences'}</p>
            </div>
            <button className="close" aria-label="close" onClick={() => setSettingsOpen(false)}><Ic name="x" size={16} /></button>
          </div>
          <div className="settings-body">
            <nav className="settings-tabs">
              {paneBtn('paneModel', 'settings', t('tabModel'), t('tabModelSub'))}
              {paneBtn('paneTools', 'wrench', t('tabTools'), t('tabToolsSub'))}
              {paneBtn('panePlugins', 'plug', t('tabPlugins'), t('tabPluginsSub'))}
              {paneBtn('paneGeneral', 'compass', t('tabGeneral'), t('tabGeneralSub'))}
            </nav>

            <div className={'settings-pane' + (settingsPane === 'paneModel' ? ' active' : '')} id="paneModel">
              <h3 className="panehead"><Ic name="settings" size={13} /> {t('tabModel')}</h3>
              <p className="hint">{t('setModelHint')}</p>
              <div className="fcard">
                <div className="fchead"><Ic name="settings" size={13} /> {t('fcModelHead')}</div>
                <div className="settings-grid">
                  <label>{t('modelProv')}</label>
                  <Select.Root id="llmProvider" value={llmProvider} onValueChange={(v) => setLlmProvider(v)}>
                    <Select.Trigger style={{ width: '100%' }} />
                    <Select.Content>
                      {llmProviders.map((p) => (
                        <Select.Item key={p} value={p}>
                          {p === 'mock' ? t('mockNow') : p === '__custom' ? t('customProv') : p}
                        </Select.Item>
                      ))}
                    </Select.Content>
                  </Select.Root>
                  {llmProvider === '__custom' && (
                    <>
                      <label>Base URL</label>
                      <TextField.Root id="llmBaseUrl" placeholder={t('baseUrlPh')} spellCheck={false} value={llmBaseUrl} onChange={(e) => setLlmBaseUrl(e.target.value)} />
                    </>
                  )}
                  <label>{t('setModelLbl')}</label>
                  <div style={{ display: 'flex', gap: 6 }}>
                    <TextField.Root id="llmModel" placeholder={t('modelPh')} spellCheck={false} style={{ flex: 1 }} autoComplete="off" value={llmModel} onChange={(e) => setLlmModel(e.target.value)} />
                    <Button variant="soft" id="fetchModels" title={t('fetchModels')} onClick={fetchModels}>{t('fetchModels')}</Button>
                  </div>
                  {mpOpen && (
                    <div id="modelPicker">
                      <div className="mp-toolbar">
                        <TextField.Root id="mpSearch" placeholder={t('mpSearch')} spellCheck={false} autoComplete="off" value={mp.query} onChange={(e) => setMp({ ...mp, query: e.target.value })} />
                        {[['all', t('mpAll')], ['free', t('mpFree')], ['paid', t('mpPaid')]].map(([f, label]) => (
                          <button key={f} className={'mp-chip' + (mp.filter === f ? ' on' : '')} onClick={() => setMp({ ...mp, filter: f })}>{label}</button>
                        ))}
                      </div>
                      <div id="mpList" className="mp-list">
                        {mp.models.length === 0
                          ? <div className="mp-empty">{t('fetchFirst')}</div>
                          : mpShown.length === 0
                            ? <div className="mp-empty">{t('mpEmpty')}</div>
                            : mpShown.map((m) => (
                              <button key={m} className={'mp-row' + (m === mp.sel ? ' sel' : '')} onClick={() => { setLlmModel(m); setMpOpen(false); setLlmStatus({ text: '✓ ' + m, ok: true }) }}>
                                <span className="mp-id">{esc(m)}</span>
                                <span className={'mp-tag ' + (mpIsFree(m) ? 'free' : 'paid')}>{mpIsFree(m) ? t('mpFree') : t('mpPaid')}</span>
                              </button>
                            ))}
                      </div>
                      <div className="mp-foot">{t('mpCount', mp.models.length, mpShown.length)}</div>
                    </div>
                  )}
                  <label>{t('setKeyLbl')}</label>
                  <TextField.Root id="llmKey" type="password" placeholder={t('keyPh')} spellCheck={false} autoComplete="off" value={llmKey} onChange={(e) => setLlmKey(e.target.value)} />
                </div>
                <div className="row" style={{ marginTop: 14 }}>
                  <Button onClick={saveLlm}>{t('saveModel')}</Button>
                  <Button variant="soft" color="gray" onClick={clearLlm}>{t('clearModel')}</Button>
                </div>
                <label className="switchrow" title={zh ? '模板里标为 LLM 的节点（如反思循环的写稿/评审）切为真实模型调用；关闭则用内置 mock 看结构' : 'Template nodes labeled llm (e.g. draft/critic) run as real model calls; off = built-in mock to inspect structure'}>
                  <Switch checked={realLlm} onCheckedChange={toggleRealLlm} />
                  <span className="switchrow-t">
                    {zh ? '接入真实模型' : 'Use real model'}
                    <span className="switchrow-s">
                      {zh ? '未配置模型时不可用；关闭=确定性 mock，便于看结构' : 'Needs a configured model; off = deterministic mock'}
                    </span>
                  </span>
                </label>
                <div className={'status' + (llmStatus.ok ? ' ok' : '')} id="setStatus">{llmStatus.text}</div>
              </div>
              <div className="freewrap" id="freeGuide">
                <div className="ftitle">{t('freeTitle')}</div>
                <div className="fhint">{t('freeHint')}</div>
                <div id="freeChips">
                  {FREE_PRESETS.map((pr) => (
                    <button
                      key={pr.prov}
                      className="freechip"
                      type="button"
                      title={pr.model}
                      onClick={() => {
                        if (!llmProviders.includes(pr.prov)) setLlmProviders([...llmProviders, pr.prov])
                        setLlmProvider(pr.prov)
                        if (pr.base) setLlmBaseUrl(pr.base)
                        setLlmModel(pr.model)
                        setLlmStatus({ text: t('filled', pr.prov, pr.model), ok: true })
                      }}
                    >
                      <Ic name="zap" /> <b>{esc(pr.prov)}</b><span>{esc(t(pr.key))}</span>
                    </button>
                  ))}
                </div>
                <div className="freewhere">{t('freeWhere')}</div>
              </div>
            </div>

            <div className={'settings-pane' + (settingsPane === 'paneTools' ? ' active' : '')} id="paneTools">
              <h3 className="panehead"><Ic name="wrench" size={13} /> {t('toolsTitle')}</h3>
              <p className="hint">{t('toolsHint')}</p>
              <div className="fcard">
                <div className="fchead"><Ic name="wrench" size={13} /> {t('fcToolsHead')}</div>
                <div className="settings-grid">
                  <label>{t('toolNameLbl')}</label>
                  <TextField.Root id="toolName" placeholder="rev" spellCheck={false} autoComplete="off" value={toolName} onChange={(e) => setToolName(e.target.value)} />
                  <label>{t('toolDescLbl')}</label>
                  <TextField.Root id="toolDesc" spellCheck={false} autoComplete="off" value={toolDesc} onChange={(e) => setToolDesc(e.target.value)} />
                  <label>{t('toolCodeLbl')}</label>
                  <div style={{ gridColumn: '1/-1' }}>
                    <MonacoEditor id="toolCode" language="python" value={toolCode} onChange={setToolCode} height={150} />
                  </div>
                </div>
                <div className="row" style={{ marginTop: 14 }}>
                  <Button onClick={saveTool}>{t('toolSave')}</Button>
                  <Button variant="soft" onClick={genTool}>{t('toolGen')}</Button>
                </div>
                <div className="status" id="toolStatus">{toolStatus}</div>
              </div>
              <h3 className="panehead" style={{ marginTop: 16 }}>{t('toolListTitle')}</h3>
              <div id="toolList">
                {!toolLibState.length && !specTools.length && <div className="pdesc" style={{ color: 'var(--gray-9)', fontSize: 12 }}>{t('toolEmpty')}</div>}
                {toolLibState.map((tl, i) => (
                  <div className="tool-list-row" key={'lib' + i} style={{ gridColumn: '1/-1', alignItems: 'flex-start' }}>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <b>{esc(tl.name)}</b>
                      <div style={{ color: 'var(--gray-9)', fontSize: 10 }}>{esc(tl.desc || '')}</div>
                      {tl.code ? <pre style={{ margin: '4px 0 0', fontFamily: 'var(--code-font-family)', fontSize: 10, whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>{esc(tl.code)}</pre> : null}
                    </div>
                    <button className="act" onClick={() => sendRaw([JSON.stringify({ cmd: 'add_tool', name: tl.name, desc: tl.desc || '', code: tl.code || '' })], { quiet: true })}>{t('toolApply')}</button>
                    <button className="act" onClick={() => { const lib = toolLib(); lib.splice(i, 1); saveToolLib(lib); setToolLibState(lib) }}>{t('toolDel')}</button>
                  </div>
                ))}
                {specTools.filter((st) => st.name && !toolLibState.some((x) => x.name === st.name)).map((st) => (
                  <div className="tool-list-row" key={'spec' + st.name} style={{ gridColumn: '1/-1' }}>
                    <div style={{ flex: 1 }}><b>{esc(st.name)}</b> <span style={{ color: 'var(--gray-9)', fontSize: 10 }}>({esc(st.kind)})</span></div>
                    <button className="act" onClick={() => sendRaw([JSON.stringify({ cmd: 'remove_tool', name: st.name })], { quiet: true })}>{t('toolDel')}</button>
                  </div>
                ))}
              </div>
            </div>

            <div className={'settings-pane' + (settingsPane === 'panePlugins' ? ' active' : '')} id="panePlugins">
              <h3 className="panehead"><Ic name="plug" size={13} /> {t('tabPlugins')}</h3>
              <p className="hint">{t('plugHint')}</p>
              <div id="plugList">
                {(plugins.errors || []).map((err, i) => (
                  <div className="plugerr" key={i}><Ic name="triangle-alert" /> {esc(err)}</div>
                ))}
                {!(plugins.plugins || []).length && !(plugins.errors || []).length && (
                  <div style={{ fontSize: 12, color: 'var(--gray-9)' }}>
                    {zh ? '还没有安装插件。把带 plugin.json 的文件夹放进服务器 ~/.lens-plugins/ 即可。' : 'No plugins installed. Drop a folder with plugin.json into ~/.lens-plugins/ on the server.'}
                  </div>
                )}
                {(plugins.plugins || []).map((pl) => (
                  <div className="plugrow" key={pl.name}>
                    <div className="pi">
                      <div className="pname">
                        {esc(pl.name)} <span className="pkind">{esc(pl.kind)}</span> <span className="pver">v{esc(pl.version)}</span>
                        {!pl.enabled && <span className="pkind" style={{ color: 'var(--gray-9)' }}>off</span>}
                      </div>
                      <div className="pdesc">{esc(zh ? (pl.desc || '') : (pl.desc_en || pl.desc || ''))}</div>
                      {(pl.inject || []).length > 0 && <div className="pdeps"><Ic name="link" size={11} /> {esc(pl.inject.join(' · '))}</div>}
                      {(pl.hooks || []).length > 0 && <div className="pdeps"><Ic name="zap" size={11} /> {esc(pl.hooks.join(' · '))}</div>}
                    </div>
                    <Switch
                      checked={!!pl.enabled}
                      title={zh ? (pl.enabled ? '停用' : '启用') : (pl.enabled ? 'disable' : 'enable')}
                      onCheckedChange={() => togglePlugin(pl)}
                    />
                  </div>
                ))}
              </div>
              {kb && (
                <div id="kbManager" className="kbwrap">
                  <div className="kbhead">
                    <Ic name="database" /> <span>{t('kbTitle')}</span>
                    <span className="kbstat">{(kb.docs || []).length + ' ' + t('kbDocsCount') + ' · ' + (kb.edges || []).length + ' ' + t('kbEdgesCount')}</span>
                  </div>
                  <div className="kbdocs">
                    {!(kb.docs || []).length && <div style={{ fontSize: 12, color: 'var(--gray-9)' }}>{t('kbEmpty')}</div>}
                    {(kb.docs || []).map((d) => (
                      <div className="kbdoc" key={d.title}>
                        <div className="kbdoc-main">
                          <div className="kbdoc-t">{esc(d.title)}</div>
                          <div className="kbdoc-x">{esc(d.text)}</div>
                          {(d.links || []).length > 0 && <div className="kbdoc-links">{esc(d.links.map((l) => '[[' + l + ']]').join(' '))}</div>}
                        </div>
                        <button className="kbdel" title={t('kbDel')} onClick={() => kbDelete(d)}><Ic name="trash" /></button>
                      </div>
                    ))}
                  </div>
                  <div className="kbadd">
                    {!kbForm && (
                      <Button variant="soft" onClick={() => setKbForm({ title: '', text: '' })}><Ic name="plus" /> {t('kbAdd')}</Button>
                    )}
                    {kbForm && (
                      <div className="kbform">
                        <TextField.Root placeholder={t('kbTitlePh')} value={kbForm.title} onChange={(e) => setKbForm({ ...kbForm, title: e.target.value })} />
                        <TextArea placeholder={t('kbTextPh')} value={kbForm.text} onChange={(e) => setKbForm({ ...kbForm, text: e.target.value })} />
                        <div className="kbformbtns">
                          <Button variant="soft" color="gray" onClick={() => setKbForm(null)}>{t('kbCancel')}</Button>
                          <Button onClick={kbSave}>{t('kbSave')}</Button>
                        </div>
                      </div>
                    )}
                  </div>
                  {(kb.edges || []).length > 0 && (
                    <div className="kbgraph">
                      <div className="kbgraph-h">{zh ? '知识图谱（[[双链]] 自动派生）' : 'Knowledge graph (derived from [[links]])'}</div>
                      {(kb.edges || []).map((e2, i) => <div className="kbedge" key={i}>{esc(e2[0])} → {esc(e2[1])}</div>)}
                    </div>
                  )}
                </div>
              )}
              {kg && (
                <div id="kgManager" className="kbwrap">
                  <div className="kbhead">
                    <Ic name="share-2" /> <span>{t('kgTitle')}</span>
                    <span className="kbstat">{(kg.triples || []).length + ' ' + t('kgCount') + ' · ' + (kg.entities || []).length + ' ' + t('kgEntCount')}</span>
                  </div>
                  <p className="hint">{t('kgHint')}</p>
                  <div className="kbdocs">
                    {!(kg.triples || []).length && <div style={{ fontSize: 12, color: 'var(--gray-9)' }}>{t('kgEmpty')}</div>}
                    {(kg.triples || []).map((tr, i) => (
                      <div className="kbdoc" key={i}>
                        <div className="kbdoc-main">
                          <div className="kbdoc-t">{esc(tr.s)} <span className="kgrel">--[</span>{esc(tr.r)}<span className="kgrel">]→</span> {esc(tr.o)}</div>
                        </div>
                        <button className="kbdel" title={t('kbDel')} onClick={() => kgDelete(tr)}><Ic name="trash" /></button>
                      </div>
                    ))}
                  </div>
                  <div className="kbadd">
                    {!kgForm && (
                      <Button variant="soft" onClick={() => setKgForm({ s: '', r: '', o: '' })}><Ic name="plus" /> {t('kgAdd')}</Button>
                    )}
                    {kgForm && (
                      <div className="kbform">
                        <div className="kgrow">
                          <TextField.Root placeholder={t('kgSubjPh')} value={kgForm.s} onChange={(e) => setKgForm({ ...kgForm, s: e.target.value })} />
                          <TextField.Root placeholder={t('kgRelPh')} value={kgForm.r} onChange={(e) => setKgForm({ ...kgForm, r: e.target.value })} />
                          <TextField.Root placeholder={t('kgObjPh')} value={kgForm.o} onChange={(e) => setKgForm({ ...kgForm, o: e.target.value })} />
                        </div>
                        <div className="kbformbtns">
                          <Button variant="soft" color="gray" onClick={() => setKgForm(null)}>{t('kbCancel')}</Button>
                          <Button onClick={kgSave}>{t('kbSave')}</Button>
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              )}
              {cv && (
                <div id="cvManager" className="kbwrap">
                  <div className="kbhead">
                    <Ic name="save" /> <span>{t('cvTitle')}</span>
                    <span className="kbstat">{Object.keys(cv.vars || {}).length}</span>
                  </div>
                  <p className="hint">{t('cvHint')}</p>
                  <div className="kbdocs">
                    {!Object.keys(cv.vars || {}).length && <div style={{ fontSize: 12, color: 'var(--gray-9)' }}>{t('cvEmpty')}</div>}
                    {Object.entries(cv.vars || {}).map(([name, value]) => (
                      <div className="kbdoc" key={name}>
                        <div className="kbdoc-main">
                          <div className="kbdoc-t">{esc(name)}</div>
                          <div className="kbdoc-x">{esc(String(value))}</div>
                        </div>
                        <button className="kbdel" title={t('kbDel')} onClick={() => cvDelete(name)}><Ic name="trash" /></button>
                      </div>
                    ))}
                  </div>
                  <div className="kbadd">
                    {!cvForm && (
                      <Button variant="soft" onClick={() => setCvForm({ name: '', value: '' })}><Ic name="plus" /> {t('cvAdd')}</Button>
                    )}
                    {cvForm && (
                      <div className="kbform">
                        <TextField.Root placeholder={t('cvNamePh')} value={cvForm.name} onChange={(e) => setCvForm({ ...cvForm, name: e.target.value })} />
                        <TextField.Root placeholder={t('cvValuePh')} value={cvForm.value} onChange={(e) => setCvForm({ ...cvForm, value: e.target.value })} />
                        <div className="kbformbtns">
                          <Button variant="soft" color="gray" onClick={() => setCvForm(null)}>{t('kbCancel')}</Button>
                          <Button onClick={cvSave}>{t('kbSave')}</Button>
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              )}
              <div id="uiWidgets" className="ui-widget-host">
                {(plugins.widgets || []).map((w, i) => (
                  <div key={i} dangerouslySetInnerHTML={{ __html: w.html || '' }} />
                ))}
              </div>
            </div>

            <div className={'settings-pane' + (settingsPane === 'paneGeneral' ? ' active' : '')} id="paneGeneral">
              <h3 className="panehead">{t('genLangTitle')}</h3>
              <p className="hint">{t('genLangHint')}</p>
              <div className="langrow">
                <Button variant={langState === 'zh' ? 'solid' : 'soft'} color="gray" onClick={() => setLangChoice('zh')}>{t('langBtnZh')}</Button>
                <Button variant={langState !== 'zh' ? 'solid' : 'soft'} color="gray" onClick={() => setLangChoice('en')}>{t('langBtnEn')}</Button>
              </div>
              <h3 className="panehead" style={{ marginTop: 22 }}>{t('genAboutTitle')}</h3>
              <div className="aboutline">lens-harness — {t('genAboutDesc')}</div>
              <div className="aboutline">{t('genSession')}</div>
            </div>
          </div>
        </div>

     
    </>
  )
}
