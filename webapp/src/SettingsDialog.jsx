import React, { useEffect, useMemo, useState } from 'react'
import { Button, Switch, TextArea, TextField, Select } from '@radix-ui/themes'
import { esc } from './studio-i18n.js'
import { Ic } from './icons.jsx'
import { toolLib, saveToolLib } from './tool-lib.js'
import MonacoEditor from './MonacoEditor.jsx'
import { StockPortfolioTerminal } from './StockWidgets.jsx'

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
  t, zh, langState, settingsPane, mp, mpOpen, plugins, kb, kbForm, kg, kgForm, cv, cvForm, portfolio, portForm,
  provider, model, llmProviders, llmProvider, llmModel, llmKey, llmBaseUrl, llmStatus, realLlm,
  toolName, toolDesc, toolCode, toolStatus, toolLibState, specTools,
  setLangState, setSettingsPane, setMp, setMpOpen, setPlugins, setKb, setKbForm, setKg, setKgForm, setCv, setCvForm, setPortfolio, setPortForm,
  setProvider, setModel, setLlmProvider, setLlmModel, setLlmKey, setLlmBaseUrl, setLlmStatus, setRealLlm,
  setToolName, setToolDesc, setToolCode, setToolStatus, setToolLibState, setSpecTools,
  api, sendRaw, add, openPlugins, refreshTools, refreshTemplates, refreshChips, setSettingsOpen,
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
    refreshChips(res)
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

  const [plugNotice, setPlugNotice] = useState(null)
  const [plugInspect, setPlugInspect] = useState(null)
  const [plugSubTab, setPlugSubTab] = useState('main')
  const [cfgDraft, setCfgDraft] = useState({})
  const [cfgStatus, setCfgStatus] = useState('')

  const pluginList = plugins.plugins || []
  const sidebarPlugins = useMemo(() => {
    return pluginList
      .filter((pl) => {
        if (!pl.enabled) return false
        const prov = pl.provides || {}
        const hasSchema = Object.keys(pl.config_schema || {}).length > 0
        const hasCmds = (prov.commands || []).length > 0
        const hasUi = (prov.ui || 0) > 0
        return Boolean(pl.settings || hasSchema || hasCmds || hasUi)
      })
      .sort((a, b) => {
        const oa = (a.settings && a.settings.order != null) ? Number(a.settings.order) : 999
        const ob = (b.settings && b.settings.order != null) ? Number(b.settings.order) : 999
        if (oa !== ob) return oa - ob
        return String(a.name).localeCompare(String(b.name))
      })
  }, [pluginList])

  const activePluginName = String(settingsPane || '').startsWith('plugin:')
    ? String(settingsPane).slice('plugin:'.length)
    : null
  const activePlugin = activePluginName
    ? pluginList.find((p) => p.name === activePluginName) || null
    : null

  useEffect(() => {
    setCfgStatus('')
    setPlugSubTab('main')
  }, [activePluginName])

  useEffect(() => {
    if (!activePlugin) {
      setCfgDraft({})
      return
    }
    const schema = activePlugin.config_schema || {}
    const cur = activePlugin.config || {}
    const next = {}
    for (const [k, def] of Object.entries(schema)) {
      if (cur[k] !== undefined && cur[k] !== null) next[k] = cur[k]
      else if (def && def.default !== undefined) next[k] = def.default
      else next[k] = ''
    }
    setCfgDraft(next)
  }, [activePluginName, activePlugin])

  const savePluginConfig = async (pl) => {
    if (!pl) return
    const schema = pl.config_schema || {}
    const coerced = {}
    for (const [k, def] of Object.entries(schema)) {
      const typ = (def && def.type) || 'str'
      const raw = cfgDraft[k]
      if (typ === 'bool') coerced[k] = Boolean(raw)
      else if (typ === 'int') coerced[k] = raw === '' ? Number((def && def.default) || 0) : parseInt(raw, 10)
      else if (typ === 'float') coerced[k] = raw === '' ? Number((def && def.default) || 0) : parseFloat(raw)
      else coerced[k] = raw == null ? '' : String(raw)
    }
    setCfgStatus('...')
    const res = await api({ cmd: 'plugin_config', name: pl.name, config: coerced })
    for (const m of res.messages || []) add(m.role === 'user' ? 'user' : 'assistant', m.text, m)
    if (res.ok === false) {
      setCfgStatus((res.messages && res.messages[0] && res.messages[0].text) || (zh ? '保存失败' : 'Save failed'))
      return
    }
    setCfgStatus(zh ? '✓ 配置已保存并热生效' : '✓ Saved & reloaded')
    openPlugins()
  }

  const pluginTabMeta = (pl) => {
    const s = pl.settings || {}
    const title = zh ? (s.title || pl.name) : (s.title_en || s.title || pl.name)
    const sub = zh
      ? (s.sub || (pl.kind + ' · v' + pl.version))
      : (s.sub_en || s.sub || (pl.kind + ' · v' + pl.version))
    const iconName = s.icon || 'puzzle'
    return { title, sub, iconName }
  }

  const togglePlugin = async (pl, cascade = false) => {
    setPlugNotice(null)
    try {
      const res2 = await api({ cmd: 'plugin_toggle', name: pl.name, enabled: !pl.enabled, cascade })
      for (const m of res2.messages || []) add(m.role === 'user' ? 'user' : 'assistant', m.text, m)
      if (res2.ok === false) {
        const errTxt = (res2.messages && res2.messages[0] && res2.messages[0].text) || 'Toggle failed'
        setPlugNotice({ ok: false, text: errTxt, cascadePlugin: pl.enabled ? pl : null })
        return
      }
      openPlugins()
      if (refreshTemplates) refreshTemplates()
    } catch (e) { add('assistant', t('requestFailed') + e.message, { error: true }) }
  }

  const installPluginFile = async (ev) => {
    const f = (ev.target.files || [])[0]
    ev.target.value = ''
    if (!f) return
    setPlugNotice(null)
    const buf = await f.arrayBuffer()
    const bytes = new Uint8Array(buf)
    let bin = ''
    for (let i = 0; i < bytes.length; i += 0x8000) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000))
    }
    const res = await api({ cmd: 'plugin_install', filename: f.name, archive_b64: btoa(bin) })
    for (const m of res.messages || []) add(m.role === 'user' ? 'user' : 'assistant', m.text, m)
    const msg = (res.messages && res.messages[0] && res.messages[0].text) || ''
    setPlugNotice({ ok: res.ok !== false, text: msg })
    openPlugins()
    if (refreshTemplates) refreshTemplates()
  }

  const uninstallPlugin = async (pl) => {
    if (!window.confirm(zh ? `卸载用户插件「${pl.name}」并删除目录？` : `Uninstall plugin "${pl.name}"?`)) return
    setPlugNotice(null)
    const res = await api({ cmd: 'plugin_uninstall', name: pl.name })
    for (const m of res.messages || []) add(m.role === 'user' ? 'user' : 'assistant', m.text, m)
    const msg = (res.messages && res.messages[0] && res.messages[0].text) || ''
    setPlugNotice({ ok: res.ok !== false, text: msg })
    if (plugInspect && plugInspect.name === pl.name) setPlugInspect(null)
    openPlugins()
    if (refreshTemplates) refreshTemplates()
  }

  const reloadPlugins = async () => {
    setPlugNotice(null)
    const res = await api({ cmd: 'plugin_reload' })
    const msg = (res.messages && res.messages[0] && res.messages[0].text) || ''
    setPlugNotice({ ok: res.ok !== false, text: msg })
    openPlugins()
    if (refreshTemplates) refreshTemplates()
  }

  const runDoctor = async () => {
    setPlugNotice(null)
    const res = await api({ cmd: 'plugin_doctor' })
    const msg = (res.messages && res.messages[0] && res.messages[0].text) || ''
    setPlugNotice({ ok: !!(res.doctor && res.doctor.ok), text: msg })
  }

  const inspectPlugin = async (pl) => {
    if (plugInspect && plugInspect.name === pl.name) { setPlugInspect(null); return }
    const res = await api({ cmd: 'plugin_info', name: pl.name })
    if (res && res.plugin) setPlugInspect(res.plugin)
  }

  const [portErr, setPortErr] = useState('')

  const portSubmitTrade = async () => {
    if (!portForm || !portForm.ticker.trim()) return
    setPortErr('')
    const res = await api({
      cmd: 'portfolio_trade',
      action: portForm.action || 'BUY',
      ticker: portForm.ticker.trim(),
      shares: Number(portForm.shares) || 100,
      price: portForm.price ? Number(portForm.price) : undefined,
      stop_loss: portForm.stop_loss ? Number(portForm.stop_loss) : undefined,
      target_price: portForm.target_price ? Number(portForm.target_price) : undefined,
      record_existing: Boolean(portForm.record_existing),
      note: (portForm.note || '').trim(),
    })
    if (res.ok === false) {
      setPortErr((res.messages && res.messages[0] && res.messages[0].text) || (zh ? '下单失败' : 'Trade failed'))
      return
    }
    for (const m of res.messages || []) add(m.role === 'user' ? 'user' : 'assistant', m.text, m)
    if (res.portfolio) setPortfolio(res.portfolio)
    setPortForm(null)
    openPlugins()
  }

  const portSetCapital = async (cashAmount) => {
    setPortErr('')
    const res = await api({ cmd: 'portfolio_set_capital', cash: Number(cashAmount) })
    if (res.ok === false) {
      setPortErr((res.messages && res.messages[0] && res.messages[0].text) || (zh ? '调整资金失败' : 'Update failed'))
      return
    }
    for (const m of res.messages || []) add(m.role === 'user' ? 'user' : 'assistant', m.text, m)
    if (res.portfolio) setPortfolio(res.portfolio)
    openPlugins()
  }

  const portReset = async (customCash) => {
    const stockPlug = pluginList.find((p) => p.name === 'stock-investor')
    const targetCash = (customCash !== undefined && customCash !== null && typeof customCash !== 'object')
      ? Number(customCash)
      : Number((stockPlug && stockPlug.config && stockPlug.config.initial_cash) ?? 0)
    if (!window.confirm(zh ? `清空全部模拟持仓并将初始现金重置为 ¥${targetCash.toLocaleString()}？` : `Clear all positions and reset cash to ¥${targetCash.toLocaleString()}?`)) return
    const res = await api({ cmd: 'portfolio_reset', cash: targetCash })
    for (const m of res.messages || []) add(m.role === 'user' ? 'user' : 'assistant', m.text, m)
    if (res.portfolio) setPortfolio(res.portfolio)
    openPlugins()
  }

  const [kbQuery, setKbQuery] = useState('')
  const [kbHits, setKbHits] = useState(null)
  const [kbSplitH2, setKbSplitH2] = useState(false)

  const kbDelete = async (d) => {
    if (!window.confirm(zh ? '删除「' + d.title + '」？' : 'Delete "' + d.title + '"?')) return
    await api({ cmd: 'kb_delete', title: d.title })
    add('assistant', t('kbDeleted') + d.title)
    setKbHits(null)
    openPlugins()
  }

  const kbSave = async () => {
    if (!kbForm.title.trim() || !kbForm.text.trim()) return
    const payload = {
      cmd: 'kb_write',
      title: kbForm.title.trim(),
      text: kbForm.text.trim(),
      tags: kbForm.tags || '',
    }
    if (kbForm.origTitle && kbForm.origTitle !== kbForm.title.trim()) {
      payload.old_title = kbForm.origTitle
    }
    await api(payload)
    add('assistant', t('kbSaved') + kbForm.title.trim())
    setKbForm(null)
    setKbHits(null)
    openPlugins()
  }

  const kbSearch = async () => {
    const q = kbQuery.trim()
    if (!q) { setKbHits(null); return }
    const res = await api({ cmd: 'kb_search', query: q, top_k: 6 })
    setKbHits(res.hits || [])
  }

  const kbImportFiles = async (ev) => {
    const fileList = Array.from(ev.target.files || [])
    ev.target.value = ''
    if (!fileList.length) return
    const files = await Promise.all(fileList.map((f) => new Promise((resolve) => {
      const rdr = new FileReader()
      rdr.onload = () => resolve({ name: f.name, content: String(rdr.result || '') })
      rdr.onerror = () => resolve({ name: f.name, content: '' })
      rdr.readAsText(f)
    })))
    const res = await api({ cmd: 'kb_import', files, split_h2: kbSplitH2 })
    for (const m of res.messages || []) add(m.role === 'user' ? 'user' : 'assistant', m.text, m)
    setKbHits(null)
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
              <div className="settings-tabs-sep first">
                <span>{zh ? '工作台' : 'WORKSPACE'}</span>
              </div>
              {paneBtn('paneModel', 'settings', t('tabModel'), t('tabModelSub'))}
              {paneBtn('paneTools', 'wrench', t('tabTools'), t('tabToolsSub'))}
              {paneBtn('panePlugins', 'plug', t('tabPlugins'), t('tabPluginsSub'))}
              {paneBtn('paneGeneral', 'compass', t('tabGeneral'), t('tabGeneralSub'))}
              {sidebarPlugins.length > 0 && (
                <>
                  <div className="settings-tabs-sep">
                    <span>{zh ? '已启用插件' : 'PLUGINS'}</span>
                    <span className="settings-tabs-cnt">{sidebarPlugins.length}</span>
                  </div>
                  {sidebarPlugins.map((pl) => {
                    const m = pluginTabMeta(pl)
                    return paneBtn('plugin:' + pl.name, m.iconName, m.title, m.sub)
                  })}
                </>
              )}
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
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
                <h3 className="panehead" style={{ margin: 0 }}><Ic name="plug" size={13} /> {t('tabPlugins')}</h3>
                <span style={{ flex: 1 }} />
                <label className="act" style={{ cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 11.5, padding: '3px 9px' }}>
                  <Ic name="plus" size={12} /> {zh ? '安装插件包 (.lenspkg/.zip)' : 'Install .lenspkg/.zip'}
                  <input type="file" accept=".lenspkg,.zip" style={{ display: 'none' }} onChange={installPluginFile} />
                </label>
                <button type="button" className="act" style={{ fontSize: 11.5, padding: '3px 9px' }} onClick={reloadPlugins}>
                  <Ic name="refresh-cw" size={12} /> {zh ? '重扫' : 'Reload'}
                </button>
                <button type="button" className="act" style={{ fontSize: 11.5, padding: '3px 9px' }} onClick={runDoctor}>
                  <Ic name="check" size={12} /> {zh ? '体检' : 'Doctor'}
                </button>
              </div>
              <p className="hint">{t('plugHint')}</p>
              {plugNotice && (
                <div className={plugNotice.ok ? 'kb-hit' : 'plugerr'} style={{ marginBottom: 10, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span style={{ flex: 1, fontSize: 12 }}>{plugNotice.text}</span>
                  {plugNotice.cascadePlugin && (
                    <button type="button" className="act" style={{ fontSize: 11 }} onClick={() => togglePlugin(plugNotice.cascadePlugin, true)}>
                      {zh ? '级联停用依赖方' : 'Disable with dependents'}
                    </button>
                  )}
                </div>
              )}
              <div id="plugList">
                {(plugins.errors || []).map((err, i) => (
                  <div className="plugerr" key={i}><Ic name="triangle-alert" /> {err}</div>
                ))}
                {!(plugins.plugins || []).length && !(plugins.errors || []).length && (
                  <div style={{ fontSize: 12, color: 'var(--gray-9)' }}>
                    {zh ? '还没有安装插件。上传 .lenspkg/.zip 或把带 plugin.json 的文件夹放进 ~/.lens-plugins/ 即可。' : 'No plugins installed. Upload a .lenspkg/.zip or drop a folder with plugin.json into ~/.lens-plugins/.'}
                  </div>
                )}
                {(plugins.plugins || []).map((pl) => {
                  const prov = pl.provides || {}
                  const capTags = [
                    (prov.tools || []).length ? `tools:${prov.tools.length}` : '',
                    (prov.node_types || []).length ? `nodes:${prov.node_types.length}` : '',
                    (prov.templates || []).length ? `tpl:${prov.templates.length}` : '',
                    (prov.commands || []).length ? `cmd:${prov.commands.length}` : '',
                    pl.effects ? `eff:${pl.effects}` : '',
                  ].filter(Boolean)
                  return (
                    <div className="plugrow" key={pl.name}>
                      <div className="pi">
                        <div className="pname">
                          {pl.name}{' '}
                          <span className="pkind">{pl.kind}</span>{' '}
                          <span className="pkind">{pl.source || 'builtin'}</span>{' '}
                          <span className="pver">v{pl.version}</span>
                          {!pl.enabled && <span className="pkind" style={{ color: 'var(--gray-9)' }}>off</span>}
                        </div>
                        <div className="pdesc">{zh ? (pl.desc || '') : (pl.desc_en || pl.desc || '')}</div>
                        {capTags.length > 0 && (
                          <div className="pdeps"><Ic name="layers" size={11} /> {capTags.join(' · ')}</div>
                        )}
                        {(pl.inject || []).length > 0 && <div className="pdeps"><Ic name="link" size={11} /> inject: {pl.inject.join(' · ')}</div>}
                        {(pl.dependents || []).length > 0 && <div className="pdeps"><Ic name="shield" size={11} /> required by: {pl.dependents.join(' · ')}</div>}
                        {(pl.hooks || []).length > 0 && <div className="pdeps"><Ic name="zap" size={11} /> hooks: {pl.hooks.join(' · ')}</div>}
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        <button
                          type="button"
                          className="act"
                          style={{ fontSize: 11, padding: '2px 8px' }}
                          onClick={() => setSettingsPane('plugin:' + pl.name)}
                          title={zh ? '打开该插件的独立配置页' : 'Open plugin settings page'}
                        >
                          {zh ? '配置' : 'Configure'}
                        </button>
                        <button type="button" className="act" style={{ fontSize: 11, padding: '2px 7px' }} onClick={() => inspectPlugin(pl)} title={zh ? '查看 Manifest 与 Effect 账本' : 'Inspect manifest & effect ledger'}>
                          {plugInspect && plugInspect.name === pl.name ? (zh ? '收起' : 'Hide') : (zh ? '详情' : 'Inspect')}
                        </button>
                        {pl.removable && (
                          <button type="button" className="kbdel" title={zh ? '卸载插件' : 'Uninstall'} onClick={() => uninstallPlugin(pl)}>
                            <Ic name="trash" />
                          </button>
                        )}
                        <Switch
                          checked={!!pl.enabled}
                          title={zh ? (pl.enabled ? '停用' : '启用') : (pl.enabled ? 'disable' : 'enable')}
                          onCheckedChange={() => togglePlugin(pl)}
                        />
                      </div>
                    </div>
                  )
                })}
                {plugInspect && (
                  <div className="kbwrap" style={{ marginTop: 10 }}>
                    <div className="kbhead">
                      <Ic name="brace" /> <span>{plugInspect.name} · Effect Ledger ({(plugInspect.effect_ledger || []).length})</span>
                      <span className="kbstat">{plugInspect.source} · v{plugInspect.version}</span>
                    </div>
                    <div style={{ fontSize: 11, color: 'var(--gray-10)', marginBottom: 6, fontFamily: 'var(--mono)' }}>
                      {plugInspect.plugin_dir}
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5, marginBottom: 8 }}>
                      {(plugInspect.effect_ledger || []).map((ef, idx) => (
                        <span key={idx} className="pkind">{ef.kind}:{ef.name}</span>
                      ))}
                    </div>
                  </div>
                )}
              </div>
              <p className="hint" style={{ marginTop: 14 }}>
                {zh
                  ? '提示：已启用插件的详细参数与管理面板（如股票投研、本地知识库、知识图谱）已独立挂载在左侧「插件配置」导航栏中，点击即可切换。'
                  : 'Tip: Detailed settings and management panels for enabled plugins are mounted individually under PLUGINS in the left sidebar.'}
              </p>
            </div>

            {activePlugin && (() => {
              const meta = pluginTabMeta(activePlugin)
              const schemaEntries = Object.entries(activePlugin.config_schema || {})
              const prov = activePlugin.provides || {}
              const myWidgets = (plugins.widgets || []).filter((w) => w.plugin === activePlugin.name)
              const hasWorkspace =
                (activePlugin.name === 'stock-investor' && Boolean(portfolio)) ||
                (activePlugin.name === 'local-kb' && Boolean(kb)) ||
                (activePlugin.name === 'knowledge-graph' && Boolean(kg)) ||
                myWidgets.length > 0
              const workspaceLabel =
                activePlugin.name === 'stock-investor' ? (zh ? '模拟组合' : 'Portfolio')
                : activePlugin.name === 'local-kb' ? (zh ? '文档与检索' : 'Documents')
                : activePlugin.name === 'knowledge-graph' ? (zh ? '三元组图谱' : 'Triples')
                : (zh ? '小部件' : 'Widgets')
              const effectiveTab =
                plugSubTab === 'main' && !hasWorkspace
                  ? (schemaEntries.length > 0 ? 'config' : 'dev')
                  : plugSubTab
              const sourceLabel =
                activePlugin.source === 'user' ? (zh ? '用户安装' : 'user')
                : activePlugin.source === 'entrypoint' ? (zh ? 'Python 包' : 'package')
                : (zh ? '内置插件' : 'builtin')
              return (
                <div className="settings-pane active" id={'panePlugin_' + activePlugin.name}>
                  <div className="plug-hero">
                    <div className="plug-hero-l">
                      <div className="plug-hero-ic"><Ic name={meta.iconName} size={18} /></div>
                      <div style={{ minWidth: 0 }}>
                        <div className="plug-hero-title">
                          <h3>{meta.title}</h3>
                          <span className="plug-hero-meta">{activePlugin.name} · v{activePlugin.version} · {sourceLabel}</span>
                        </div>
                        <p className="plug-hero-desc">
                          {zh ? (activePlugin.desc || '') : (activePlugin.desc_en || activePlugin.desc || '')}
                        </p>
                      </div>
                    </div>
                    <div className="plug-hero-r">
                      <button type="button" className="act" style={{ fontSize: 11.5, padding: '4px 10px' }} onClick={() => setSettingsPane('panePlugins')}>
                        ← {zh ? '插件总览' : 'All Plugins'}
                      </button>
                      <Switch
                        checked={!!activePlugin.enabled}
                        title={zh ? (activePlugin.enabled ? '停用插件' : '启用插件') : (activePlugin.enabled ? 'Disable' : 'Enable')}
                        onCheckedChange={() => togglePlugin(activePlugin)}
                      />
                    </div>
                  </div>

                  {/* Clean Segmented Sub-Navigation: Primary Workspace | Parameters | Developer Info */}
                  <div className="plug-subtabs">
                    {hasWorkspace && (
                      <button
                        type="button"
                        className={effectiveTab === 'main' ? 'on' : ''}
                        onClick={() => setPlugSubTab('main')}
                      >
                        <Ic name={meta.iconName} size={12} /> {workspaceLabel}
                      </button>
                    )}
                    {schemaEntries.length > 0 && (
                      <button
                        type="button"
                        className={effectiveTab === 'config' ? 'on' : ''}
                        onClick={() => setPlugSubTab('config')}
                      >
                        <Ic name="sliders" size={12} /> {zh ? '参数配置' : 'Parameters'}
                        <span className="plug-sub-cnt">{schemaEntries.length}</span>
                      </button>
                    )}
                    <button
                      type="button"
                      className={effectiveTab === 'dev' ? 'on' : ''}
                      onClick={() => setPlugSubTab('dev')}
                    >
                      <Ic name="brace" size={12} /> {zh ? '开发者信息' : 'Developer'}
                      <span className="plug-sub-cnt">{activePlugin.effects || 0}</span>
                    </button>
                  </div>

                  {!activePlugin.enabled && (
                    <div className="plugerr" style={{ marginBottom: 14 }}>
                      <Ic name="triangle-alert" size={14} />
                      <span>{zh ? '该插件当前已停用；开启右上角开关即可重新激活并加载其管理面板。' : 'This plugin is disabled. Toggle the switch above to reactivate it.'}</span>
                    </div>
                  )}

                  {effectiveTab === 'main' && activePlugin.enabled && activePlugin.name === 'stock-investor' && portfolio && (
                    <StockPortfolioTerminal
                      portfolio={portfolio}
                      portForm={portForm}
                      setPortForm={setPortForm}
                      portErr={portErr}
                      setPortErr={setPortErr}
                      portSubmitTrade={portSubmitTrade}
                      portSetCapital={portSetCapital}
                      portReset={portReset}
                      api={api}
                      zh={zh}
                    />
                  )}

                  {effectiveTab === 'main' && activePlugin.enabled && activePlugin.name === 'local-kb' && kb && (
                    <div id="kbManager" className="kbwrap" style={{ marginTop: 0 }}>
                      <div className="kbhead">
                        <Ic name="database" /> <span>{t('kbTitle')}</span>
                        <span className="kbstat">{(kb.docs || []).length + ' ' + t('kbDocsCount') + ' · ' + (kb.edges || []).length + ' ' + t('kbEdgesCount')}</span>
                      </div>
                      <div className="kb-search-bar">
                        <input
                          className="rt-input"
                          style={{ flex: 1 }}
                          placeholder={zh ? '测试检索（支持中文问句与 tag:标签名）…' : 'Test retrieval (supports CJK queries & tag:name)…'}
                          value={kbQuery}
                          onChange={(e) => { setKbQuery(e.target.value); if (!e.target.value.trim()) setKbHits(null) }}
                          onKeyDown={(e) => { if (e.key === 'Enter') kbSearch() }}
                        />
                        <button type="button" className="act" onClick={kbSearch}>
                          <Ic name="search" size={12} /> {zh ? '检索' : 'Search'}
                        </button>
                        {kbHits !== null && (
                          <button type="button" className="act" onClick={() => { setKbQuery(''); setKbHits(null) }}>
                            {zh ? '清除' : 'Clear'}
                          </button>
                        )}
                      </div>
                      {kbHits !== null && (
                        <div className="kb-hits">
                          <div className="kbgraph-h">
                            {zh ? `命中结果（${kbHits.length} 条，按 BM25 分块相关度排序）` : `Search hits (${kbHits.length}, BM25 chunk-ranked)`}
                          </div>
                          {!kbHits.length && <div className="kb-empty-hit">{zh ? '未命中相关片段' : 'No matching chunks'}</div>}
                          {kbHits.map((h, i) => (
                            <div className="kb-hit" key={i}>
                              <div className="kb-hit-h">
                                <b>{h.title}{h.section ? ' §' + h.section : ''}</b>
                                <span className="kb-score">{h.score}</span>
                              </div>
                              <div className="kb-hit-snip">{h.snippet}</div>
                            </div>
                          ))}
                        </div>
                      )}
                      <div className="kbdocs">
                        {!(kb.docs || []).length && <div style={{ fontSize: 12, color: 'var(--gray-9)' }}>{t('kbEmpty')}</div>}
                        {(kb.docs || []).map((d) => (
                          <div className="kbdoc" key={d.title}>
                            <div className="kbdoc-main">
                              <div className="kbdoc-top">
                                <span className="kbdoc-t">{d.title}</span>
                                {d.chunks > 0 && <span className="kb-meta-pill">{d.chunks} {zh ? '块' : 'chunks'}</span>}
                                {(d.tags || []).map((tg) => (
                                  <span key={tg} className="kb-tag-pill">#{tg}</span>
                                ))}
                              </div>
                              <div className="kbdoc-x">{d.text}</div>
                              {((d.links || []).length > 0 || (d.backlinks || []).length > 0) && (
                                <div className="kbdoc-links">
                                  {(d.links || []).length > 0 && <span>→ {d.links.map((l) => '[[' + l + ']]').join(' ')}</span>}
                                  {(d.backlinks || []).length > 0 && <span style={{ marginLeft: 8, opacity: 0.8 }}>← {d.backlinks.join(', ')}</span>}
                                </div>
                              )}
                            </div>
                            <button
                              className="kbdel"
                              title={zh ? '编辑文档' : 'Edit doc'}
                              onClick={() => setKbForm({
                                origTitle: d.title,
                                title: d.title,
                                text: d.text,
                                tags: (d.tags || []).join(', '),
                              })}
                            >
                              <Ic name="pencil" size={13} />
                            </button>
                            <button className="kbdel" title={t('kbDel')} onClick={() => kbDelete(d)}><Ic name="trash" /></button>
                          </div>
                        ))}
                      </div>
                      <div className="kbadd">
                        {!kbForm && (
                          <div className="kbadd-row">
                            <Button variant="soft" onClick={() => setKbForm({ title: '', text: '', tags: '' })}><Ic name="plus" /> {t('kbAdd')}</Button>
                            <label className="act kb-import-btn">
                              <Ic name="layers" size={12} /> {zh ? '导入 .md / .txt' : 'Import .md / .txt'}
                              <input type="file" accept=".md,.markdown,.txt,text/markdown,text/plain" multiple style={{ display: 'none' }} onChange={kbImportFiles} />
                            </label>
                            <label className="kb-split-opt">
                              <input type="checkbox" checked={kbSplitH2} onChange={(e) => setKbSplitH2(e.target.checked)} />
                              <span>{zh ? '按 ## 标题拆篇' : 'Split by ##'}</span>
                            </label>
                          </div>
                        )}
                        {kbForm && (
                          <div className="kbform">
                            <TextField.Root placeholder={t('kbTitlePh')} value={kbForm.title} onChange={(e) => setKbForm({ ...kbForm, title: e.target.value })} />
                            <TextField.Root placeholder={zh ? '标签（可选，逗号分隔，如 rag, 架构）' : 'Tags (optional, comma-separated)'} value={kbForm.tags || ''} onChange={(e) => setKbForm({ ...kbForm, tags: e.target.value })} />
                            <TextArea placeholder={t('kbTextPh')} value={kbForm.text} onChange={(e) => setKbForm({ ...kbForm, text: e.target.value })} />
                            <div className="kbformbtns">
                              <Button variant="soft" color="gray" onClick={() => setKbForm(null)}>{t('kbCancel')}</Button>
                              <Button onClick={kbSave}>{t('kbSave')}</Button>
                            </div>
                          </div>
                        )}
                      </div>
                      {((kb.edges || []).length > 0 || (kb.dangling || []).length > 0) && (
                        <div className="kbgraph">
                          <div className="kbgraph-h">{zh ? '知识图谱（[[双链]] 自动派生）' : 'Knowledge graph (derived from [[links]])'}</div>
                          {(kb.edges || []).map((e2, i) => <div className="kbedge" key={i}>{e2[0]} → {e2[1]}</div>)}
                          {(kb.dangling || []).length > 0 && (
                            <div className="kb-dangling">
                              <span className="kb-dangling-lbl">{zh ? '待补全悬空链接（点击创建）：' : 'Unresolved links (click to write):'}</span>
                              {kb.dangling.map((tgt) => (
                                <button
                                  key={tgt}
                                  type="button"
                                  className="kb-dangling-chip"
                                  onClick={() => setKbForm({ title: tgt, text: '', tags: '' })}
                                >
                                  + [[{tgt}]]
                                </button>
                              ))}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  )}

                  {effectiveTab === 'main' && activePlugin.enabled && activePlugin.name === 'knowledge-graph' && kg && (
                    <div id="kgManager" className="kbwrap" style={{ marginTop: 0 }}>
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
                              <div className="kbdoc-t">{tr.s} <span className="kgrel">--[</span>{tr.r}<span className="kgrel">]→</span> {tr.o}</div>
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

                  {effectiveTab === 'main' && myWidgets.length > 0 && (
                    <div className="kbwrap" style={{ marginTop: 0 }}>
                      <div className="kbhead">
                        <Ic name="layers" /> <span>{zh ? '插件小部件预览' : 'Plugin Widgets'}</span>
                        <span className="kbstat">{myWidgets.length}</span>
                      </div>
                      <div className="ui-widget-host">
                        {myWidgets.map((w, i) => (
                          <div key={i} dangerouslySetInnerHTML={{ __html: w.html || '' }} />
                        ))}
                      </div>
                    </div>
                  )}

                  {effectiveTab === 'config' && schemaEntries.length > 0 && (
                    <div className="fcard" style={{ marginTop: 0 }}>
                      <div className="fchead">
                        <Ic name="sliders" size={13} /> {zh ? '插件参数配置' : 'Plugin Parameters'}
                      </div>
                      <div>
                        {schemaEntries.map(([key, def]) => {
                          const typ = (def && def.type) || 'str'
                          const val = cfgDraft[key]
                          return (
                            <div className="plug-cfg-row" key={key}>
                              <div className="plug-cfg-meta">
                                <div className="plug-cfg-key">{key} <span className="pkind">{typ}</span></div>
                                {def && def.desc && <div className="plug-cfg-desc">{def.desc}</div>}
                              </div>
                              <div className="plug-cfg-ctrl">
                                {typ === 'bool' ? (
                                  <Switch
                                    checked={Boolean(val)}
                                    onCheckedChange={(checked) => setCfgDraft({ ...cfgDraft, [key]: checked })}
                                  />
                                ) : typ === 'select' && Array.isArray(def && def.options) ? (
                                  <select
                                    className="rt-input"
                                    style={{ width: '100%' }}
                                    value={val == null ? '' : String(val)}
                                    onChange={(e) => setCfgDraft({ ...cfgDraft, [key]: e.target.value })}
                                  >
                                    {def.options.map((opt) => (
                                      <option key={String(opt)} value={String(opt)}>{String(opt)}</option>
                                    ))}
                                  </select>
                                ) : (
                                  <TextField.Root
                                    style={{ width: '100%' }}
                                    type={typ === 'int' || typ === 'float' ? 'number' : 'text'}
                                    placeholder={def && def.default !== undefined && def.default !== '' ? String(def.default) : ''}
                                    value={val == null ? '' : String(val)}
                                    onChange={(e) => setCfgDraft({ ...cfgDraft, [key]: e.target.value })}
                                  />
                                )}
                              </div>
                            </div>
                          )
                        })}
                      </div>
                      <div className="row" style={{ alignItems: 'center', marginTop: 14 }}>
                        <Button onClick={() => savePluginConfig(activePlugin)}>
                          <Ic name="save" size={13} /> {zh ? '保存配置' : 'Save Config'}
                        </Button>
                        {cfgStatus && <span className={'status' + (cfgStatus.startsWith('✓') ? ' ok' : '')} style={{ marginTop: 0 }}>{cfgStatus}</span>}
                      </div>
                    </div>
                  )}

                  {effectiveTab === 'dev' && (
                    <div className="kbwrap" style={{ marginTop: 0 }}>
                      <div className="kbhead">
                        <Ic name="brace" /> <span>{zh ? '已注册能力与卸载回滚账本（DSH Effect Ledger）' : 'Registered Capabilities & DSH Effect Ledger'}</span>
                        <span className="kbstat">{activePlugin.effects || 0} {zh ? '条可逆项' : 'effects'}</span>
                      </div>
                      <p className="hint" style={{ marginBottom: 10 }}>
                        {zh
                          ? '该插件向系统注册的全部扩展点都会记入可逆 Effect 账本；当你停用或卸载插件时，系统按此账本逆序自动清理，保证无残留。'
                          : 'Every extension registered by this plugin is tracked as a reversible Effect and unwound in LIFO order on disable/uninstall.'}
                      </p>
                      <div className="plug-cap-grid">
                        {(prov.tools || []).map((x) => <span key={'t:' + x} className="pkind">tool:{x}</span>)}
                        {(prov.node_types || []).map((x) => <span key={'n:' + x} className="pkind">node:{x}</span>)}
                        {(prov.templates || []).map((x) => <span key={'tpl:' + x} className="pkind">template:{x}</span>)}
                        {(prov.commands || []).map((x) => <span key={'cmd:' + x} className="pkind">cmd:{x}</span>)}
                        {(prov.hooks || []).map((x) => <span key={'h:' + x} className="pkind">hook:{x}</span>)}
                      </div>
                      {(activePlugin.inject || []).length > 0 && (
                        <div className="pdeps" style={{ marginTop: 10 }}><Ic name="link" size={11} /> {zh ? '依赖能力：' : 'inject: '}{activePlugin.inject.join(' · ')}</div>
                      )}
                      {(activePlugin.dependents || []).length > 0 && (
                        <div className="pdeps" style={{ marginTop: 6 }}><Ic name="shield" size={11} /> {zh ? '被以下插件依赖：' : 'required by: '}{activePlugin.dependents.join(' · ')}</div>
                      )}
                    </div>
                  )}
                </div>
              )
            })()}

            <div className={'settings-pane' + (settingsPane === 'paneGeneral' ? ' active' : '')} id="paneGeneral">
              <h3 className="panehead">{t('genLangTitle')}</h3>
              <p className="hint">{t('genLangHint')}</p>
              <div className="langrow">
                <Button variant={langState === 'zh' ? 'solid' : 'soft'} color="gray" onClick={() => setLangChoice('zh')}>{t('langBtnZh')}</Button>
                <Button variant={langState !== 'zh' ? 'solid' : 'soft'} color="gray" onClick={() => setLangChoice('en')}>{t('langBtnEn')}</Button>
              </div>
              {cv && (
                <div id="cvManager" className="kbwrap" style={{ marginTop: 20 }}>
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
                          <div className="kbdoc-t">{name}</div>
                          <div className="kbdoc-x">{String(value)}</div>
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
              <h3 className="panehead" style={{ marginTop: 22 }}>{t('genAboutTitle')}</h3>
              <div className="aboutline">lens-harness — {t('genAboutDesc')}</div>
              <div className="aboutline">{t('genSession')}</div>
            </div>
          </div>
        </div>

     
    </>
  )
}
