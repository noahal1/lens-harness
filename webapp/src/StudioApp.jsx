import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Button, Switch, TextArea, TextField, Select } from '@radix-ui/themes'
import { I18N, curLang, esc, renderMsgText } from './studio-i18n.js'
import { Ic } from './icons.jsx'
import { toolLib, saveToolLib } from './tool-lib.js'
import SettingsDialog from './SettingsDialog.jsx'
import MonacoEditor from './MonacoEditor.jsx'

/* Studio React port of web/studio.html. Same wire protocol (POST /api/studio),
   same feature surface: DSH sidebar (templates / runs / my orchestrations /
   settings), chat with hero welcome, composer with orch+model chips, advanced
   builder/JSON panel, human-approval decision row, settings dialog (model +
   custom tools + plugins + KB manager + language), lens iframe pane with
   zoom/close, postMessage bridge to the lens builder. */

const TPL_ICON = {
  sequential: 'link', graph_state: 'split', llm_tool_loop: 'bot', approval: 'shield',
  supervisor: 'compass', reflection: 'mirror', plan_execute: 'map', debate: 'scale',
}
const TPL_LIST = [
  'sequential', 'graph_state', 'llm_tool_loop', 'approval', 'supervisor', 'reflection',
  'plan_execute', 'kb_rag', 'master_router', 'map_reduce', 'orchestrator_workers', 'debate',
]


async function api(payload) {
  const r = await fetch('/api/studio', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return r.json()
}

function parseToolIntent(raw) {
  const zhAdd = raw.match(/^加(?:一?个)?工具\s*([\w\u4e00-\u9fff-]+)\s*(?:用来|做|，|,|:|：)\s*(.+)$/)
  const enAdd = raw.match(/^add (?:a )?tool\s+([\w-]+)\s*(?:that|to|:)?\s*(.+)$/i)
  const zhDel = raw.match(/^(?:删除|移除)工具\s*([\w\u4e00-\u9fff-]+)$/)
  if (zhAdd || enAdd) {
    const m = zhAdd || enAdd
    return { cmd: 'add_tool', name: m[1], desc: m[2].trim() }
  }
  if (zhDel) return { cmd: 'remove_tool', name: zhDel[1] }
  return null
}

function mpIsFree(id) {
  const s = String(id).toLowerCase()
  return s.includes(':free') || s.includes('-free') || s.includes('_free')
    || s.includes('flash') || s.includes('mini') || s.includes('nano')
    || s.includes('glm-4-flash') || s.startsWith('ollama/') || s.includes('small')
}


export default function StudioApp() {
  const [langState, setLangState] = useState(curLang())
  const t = useCallback((k, ...a) => {
    const v = (I18N[langState] || I18N.zh)[k]
    return typeof v === 'function' ? v(...a) : (v ?? k)
  }, [langState])
  const zh = langState === 'zh'

  // chat + protocol state
  const [messages, setMessages] = useState([])
  const [decision, setDecision] = useState(null)
  const [tpls, setTpls] = useState([])
  const [curTplName, setCurTplName] = useState(null)
  const [curSpec, setCurSpec] = useState(null)
  const [curRuns, setCurRuns] = useState([])
  const [provider, setProvider] = useState('mock')
  const [model, setModel] = useState('')
  const [lastTrace, setLastTrace] = useState(null)
  const [runId, setRunId] = useState('')
  const lensFrame = useRef(null)
  const chatRef = useRef(null)

  // ui state
  const [input, setInput] = useState('')
  const [advOpen, setAdvOpen] = useState(false)
  const [advTab, setAdvTab] = useState('build')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsPane, setSettingsPane] = useState('paneModel')
  const [orchMenuOpen, setOrchMenuOpen] = useState(false)
  const [orchMenuPos, setOrchMenuPos] = useState({ left: 12, bottom: 90 })
  const [zoomed, setZoomed] = useState(false)
  const [realLlm, setRealLlm] = useState(false)
  const [tplEdit, setTplEdit] = useState(null)
  const [builderMode, setBuilderMode] = useState(false)
  // zoom state must land on <body> for the CSS collapse rules to apply
  useEffect(() => {
    document.body.classList.toggle('zoomed', zoomed)
  }, [zoomed])
  const hasTrace = !!lastTrace

  const add = useCallback((role, text, extra = {}) => {
    setMessages((ms) => [...ms, { id: Math.random().toString(36).slice(2), role, text, ...extra }])
    requestAnimationFrame(() => {
      if (chatRef.current) chatRef.current.scrollTop = chatRef.current.scrollHeight
    })
  }, [])

  const refreshChips = useCallback((res) => {
    if (res) {
      setCurSpec(res.spec || null)
      setCurRuns(res.runs || [])
      if (res.cur !== undefined) setCurTplName(res.cur)
    }
  }, [])

  const maybeLoadLens = useCallback((res) => {
    if (res.trace && res.trace !== lastTrace) {
      setLastTrace(res.trace)
      setRunId(res.run_id || '')
      if (lensFrame.current) {
        lensFrame.current.src = '/lens?studio=' + encodeURIComponent(res.run_id) + '&nocache=' + Date.now()
      }
    }
  }, [lastTrace])

  const friendlyCmd = useCallback((p) => {
    if (!p || typeof p !== 'object' || !p.cmd) return null
    switch (p.cmd) {
      case 'init': return t('runBtn') === '▶ 运行' ? '新建编排：' + (p.template || '') : 'New orchestration: ' + (p.template || '')
      case 'run': return t('runBtn')
      case 'get_spec': return 'get_spec'
      case 'set_llm': return p.clear ? 'mock' : (p.provider || '') + ':' + (p.model || '')
      case 'merge_template': return (zh ? '合并编排 ' : 'merge ') + (p.template || '') + (p.prefix ? ' (' + p.prefix + '_)' : '')
      default: return null
    }
  }, [t, zh])

  const sendRaw = useCallback(async (lines, opts = {}) => {
    for (const line of lines) {
      let payload
      try { payload = JSON.parse(line) } catch (e) {
        add('assistant', t('invalid') + e.message + '\n' + t('help'), { error: true })
        continue
      }
      const label = friendlyCmd(payload)
      if (label) add('user', label, { quiet: true })
      else if (!opts.quiet) add('user', line)
      try {
        const res = await api(payload)
        for (const m of res.messages || []) add(m.role === 'user' ? 'user' : 'assistant', m.text, m)
        const dec = (res.messages || []).find((m) => m.decision)
        if (dec) setDecision(dec)
        refreshChips(res)
        maybeLoadLens(res)
      } catch (e) {
        add('assistant', t('requestFailed') + e.message, { error: true })
      }
    }
  }, [add, friendlyCmd, refreshChips, maybeLoadLens, t])

  const buildTemplateButtons = useCallback(async () => {
    try {
      const res = await api({ cmd: 'templates' })
      setTpls(Object.entries(res.templates || {}).map(([name, tp]) => ({ name, ...tp })))
    } catch (e) { /* templates listing failed: sidebar stays empty */ }
  }, [])

  // boot
  useEffect(() => {
    document.title = zh ? 'lens-harness — 可视化编排工作台' : 'lens-harness — visual orchestration workbench'
  }, [zh])

  useEffect(() => {
    (async () => {
      try {
        const res = await api({ cmd: 'get_spec' })
        refreshChips(res)
      } catch (e) {}
      buildTemplateButtons()
      try {
        const st = await api({ cmd: 'llm_status' })
        if (st.llm) { setProvider(st.llm.provider); setModel(st.llm.model) }
      } catch (e) {}
    })()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // postMessage bridge with the lens iframe (live-spec seeding + apply)
  useEffect(() => {
    const handler = (ev) => {
      const d = ev.data || {}
      if (d.type === 'lens:needSpec') {
        api({ cmd: 'get_spec' }).then((res) => {
          const fr = lensFrame.current
          if (fr && fr.contentWindow && res.spec && Object.keys(res.spec.nodes || {}).length) {
            fr.contentWindow.postMessage({
              type: 'lens:specData',
              spec: {
                name: res.spec.name, nodes: res.spec.nodes, edges: res.spec.edges || {},
                entry: res.spec.entry, input: res.input || {},
                tools: res.spec.tools, llm: res.spec.llm,
              },
            }, '*')
          }
        })
        return
      }
      if (d.type === 'lens:spec' && d.spec) {
        sendRaw([JSON.stringify({ cmd: 'load_spec', spec: d.spec, input: d.input || {} })], { quiet: true })
          .then(() => {
            const fr = lensFrame.current
            if (fr && fr.contentWindow) {
              const nodes = Object.keys((d.spec || {}).nodes || {}).length
              fr.contentWindow.postMessage({ type: 'lens:applied', summary: nodes + ' 个节点' }, '*')
            }
          })
      }
    }
    window.addEventListener('message', handler)
    return () => window.removeEventListener('message', handler)
  }, [sendRaw])

  // ESC: zoom out / close settings / close orch menu
  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== 'Escape') return
      if (orchMenuOpen) { setOrchMenuOpen(false); return }
      if (settingsOpen) { setSettingsOpen(false); return }
      if (zoomed) setZoomed(false)
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [orchMenuOpen, settingsOpen, zoomed])

  // composer run
  const onRun = useCallback(() => {
    const raw = input.trim()
    const intent = raw && !/^[{[]/.test(raw) ? parseToolIntent(raw) : null
    if (intent) {
      setInput('')
      add('user', raw)
      sendRaw([JSON.stringify(intent)], { quiet: true })
      return
    }
    const payload = { cmd: 'run' }
    if (raw) {
      if (/^[{[]/.test(raw)) {
        try { payload.input = JSON.parse(raw) } catch (e) { payload.input = raw }
      } else payload.input = raw
    }
    sendRaw([JSON.stringify(payload)], { quiet: true })
    if (raw && !/^{[\s\S]*}$/.test(raw)) add('user', raw)
    setInput('')
  }, [input, add, sendRaw])

  const pickTemplate = useCallback((tp) => {
    setInput(tp.input ? JSON.stringify(tp.input) : '')
    setCurTplName(tp.name)
    sendRaw([JSON.stringify({ cmd: 'init', template: tp.name })])
  }, [sendRaw])

  // open the lens pane in builder mode without running anything first
  const openBuilderEdit = useCallback(() => {
    const fr = lensFrame.current
    if (fr) {
      if (fr.src) {
        // already-loaded lens page: just tell it to open the builder — no
        // reload, no grey flash
        try { fr.contentWindow.postMessage({ type: 'lens:openBuilder' }, '*') } catch (e) {}
      } else {
        // first open: load once; onLoad posts lens:openBuilder
        fr.src = '/lens?studio=builder'
      }
    }
    setZoomed(false)
    setBuilderMode(true)
    setLastTrace((tr) => tr || 'builder')  // reveal the right pane
  }, [])

  const chipSpecLabel = curSpec
    ? curSpec.name + ' · ' + Object.keys(curSpec.nodes || {}).length + t('nodes')
    : t('noSpec')

  const modelChipLabel = provider === 'mock' ? t('mockNow') : provider + ':' + model

  const openOrchMenu = (e) => {
    e.stopPropagation()
    if (orchMenuOpen) { setOrchMenuOpen(false); return }
    const r = e.currentTarget.getBoundingClientRect()
    setOrchMenuPos({ left: Math.max(8, r.left), bottom: window.innerHeight - r.top + 8 })
    setOrchMenuOpen(true)
  }

  const exportOrch = () => {
    setOrchMenuOpen(false)
    if (!curSpec) { alert(t('noOrchYet')); return }
    const blob = new Blob([JSON.stringify(curSpec, null, 2)], { type: 'application/json' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = (curSpec.name || 'orchestration') + '.json'
    a.click()
    URL.revokeObjectURL(a.href)
  }
  const importOrch = () => {
    setOrchMenuOpen(false)
    const inp = document.createElement('input')
    inp.type = 'file'; inp.accept = '.json,application/json'
    inp.onchange = () => {
      const f = inp.files[0]; if (!f) return
      f.text().then((txt) => {
        try { JSON.parse(txt) } catch (e) { alert(t('invalidJson')); return }
        sendRaw([JSON.stringify({ cmd: 'load_spec', spec: JSON.parse(txt) })], { quiet: true })
      })
    }
    inp.click()
  }

  const saveOrchestration = () => {
    const name = (window.prompt(t('promptName')) || '').trim()
    if (!name) return
    const desc = (window.prompt(t('promptDesc')) || '').trim()
    sendRaw([JSON.stringify({ cmd: 'save_orchestration', name, desc })], { quiet: true })
    setTimeout(buildTemplateButtons, 400)
  }

  const savedOrchs = tpls.filter((tp) => tp.saved)

  /* ---------------- message rendering ---------------- */
  const Hero = () => (
    <div className="msg assistant hero">
      <div className="hero-title">{t('heroTitle')}</div>
      {t('heroSteps').map((st, i) => (
        <div className="hero-step" key={i}>
          <span className="hero-num">{i + 1}</span>
          <span className="hero-body" dangerouslySetInnerHTML={{ __html: esc(st).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>') }} />
        </div>
      ))}
      <div className="hero-note" dangerouslySetInnerHTML={{ __html: esc(t('heroNote')).replace(/\n/g, '<br>') }} />
    </div>
  )

  const Msg = ({ m }) => {
    const cls = 'msg ' + m.role + (m.error ? ' error' : '') + (m.quiet ? ' quiet' : '') + (m.hero ? ' hero' : '')
    const parts = renderMsgText(m.text)
    return (
      <div className={cls} data-i18n-msg={m.quiet ? 'quiet' : undefined}>
        {parts.map((p, i) => p.pre
          ? <pre key={i}>{p.pre}</pre>
          : <span key={i} dangerouslySetInnerHTML={{ __html: p.html }} />)}
      </div>
    )
  }

  /* ---------------- advanced builder ---------------- */
  const [nodeOp, setNodeOp] = useState('add_node')
  const [nodeName, setNodeName] = useState('')
  const [nodeType, setNodeType] = useState('transform')
  const [nodeSet, setNodeSet] = useState('')
  const [edgeOp, setEdgeOp] = useState('set_edge')
  const [edgeFrom, setEdgeFrom] = useState('')
  const [edgeTo, setEdgeTo] = useState('')
  const [cmdText, setCmdText] = useState('')
  const [advNote, setAdvNote] = useState(t('advNote'))

  const applyBuilder = () => {
    const lines = []
    if (nodeName.trim()) {
      const name = nodeName.trim()
      if (nodeOp === 'add_node') {
        let set = {}
        try { set = JSON.parse(nodeSet || '{}') } catch (e) {}
        lines.push(JSON.stringify({ cmd: 'add_node', name, node: { type: nodeType, set } }))
      } else if (nodeOp === 'set_node') {
        let set = {}
        try { set = JSON.parse(nodeSet || '{}') } catch (e) {}
        lines.push(JSON.stringify({ cmd: 'set_node', name, set }))
      } else if (nodeOp === 'remove_node') {
        lines.push(JSON.stringify({ cmd: 'remove_node', name }))
      }
    }
    const from = edgeFrom.trim(), to = edgeTo.trim()
    if (edgeOp === 'set_entry' && from) lines.push(JSON.stringify({ cmd: 'set_entry', entry: from }))
    if (edgeOp === 'set_edge' && from && to) lines.push(JSON.stringify({ cmd: 'set_edge', from, to: to === 'END' ? '__end__' : to }))
    if (edgeOp === 'remove_edge' && from && to) lines.push(JSON.stringify({ cmd: 'remove_edge', from, to }))
    if (lines.length) sendRaw(lines)
    else setAdvNote(t('advFill'))
  }

  const cheats = [
    ['add_node', '{"cmd":"add_node","name":"n1","node":{"type":"transform","set":{"out":"hi {x}"}}}'],
    ['set_edge', '{"cmd":"set_edge","from":"a","to":"n1"}'],
    ['set_entry', '{"cmd":"set_entry","entry":"n1"}'],
    ['remove_node', '{"cmd":"remove_node","name":"n1"}'],
  ]

  /* ---------------- settings panes ---------------- */
  const [llmProviders, setLlmProviders] = useState([])
  const [llmProvider, setLlmProvider] = useState('mock')
  const [llmModel, setLlmModel] = useState('')
  const [llmKey, setLlmKey] = useState('')
  const [llmBaseUrl, setLlmBaseUrl] = useState('')
  const [llmStatus, setLlmStatus] = useState({ text: '', ok: false })
  const [mp, setMp] = useState({ models: [], filter: 'all', query: '', sel: '' })
  const [mpOpen, setMpOpen] = useState(false)

  const initModelRow = useCallback(async () => {
    try {
      const st = await api({ cmd: 'llm_status' })
      const provs = ['mock', ...(st.providers || []), '__custom']
      setLlmProviders(provs)
      if (st.llm) {
        setLlmProvider(st.llm.provider)
        setLlmModel(st.llm.model)
        setLlmStatus({ text: '✓ ' + st.llm.provider + ':' + st.llm.model, ok: true })
      }
      if (typeof st.real_llm === 'boolean') setRealLlm(st.real_llm)
    } catch (e) {}
  }, [])

  const openSettings = () => {
    setSettingsOpen(true)
    setLlmStatus({ text: '', ok: false })
    initModelRow()
    setSettingsPane('paneModel')
  }

      const saveTplEdit = async () => {
    if (!tplEdit) return
    const p = { cmd: 'edit_template', name: tplEdit.orig }
    if (tplEdit.name && tplEdit.name !== tplEdit.orig) p.set_name = tplEdit.name
    if (tplEdit.cat != null) p.cat = tplEdit.cat
    if (tplEdit.desc != null) p.desc = tplEdit.desc
    if (tplEdit.desc_en != null) p.desc_en = tplEdit.desc_en
    const res = await api(p)
    if (res.ok !== false) {
      setTplEdit(null)
      const t2 = await api({ cmd: 'templates' })
      if (t2.templates) setTpls(Object.entries(t2.templates).map(([name, v]) => ({ name, ...v })))
    }
  }

      const mpShown = mp.models.filter((m) => {
    if (mp.filter === 'free' && !mpIsFree(m)) return false
    if (mp.filter === 'paid' && mpIsFree(m)) return false
    if (mp.query.trim() && !m.toLowerCase().includes(mp.query.trim().toLowerCase())) return false
    return true
  })

  /* custom tools pane */
  const [toolName, setToolName] = useState('')
  const [toolDesc, setToolDesc] = useState('')
  const [toolCode, setToolCode] = useState('')
  const [toolStatus, setToolStatus] = useState('')
  const [specTools, setSpecTools] = useState([])
  const [toolLibState, setToolLibState] = useState(toolLib())

  const refreshTools = useCallback(async () => {
    try {
      const r = await api({ cmd: 'list_tools' })
      setSpecTools(r.tools || [])
      setToolLibState(toolLib())
    } catch (e) {}
  }, [])

      /* plugins + KB pane */
  const [plugins, setPlugins] = useState({ plugins: [], errors: [], widgets: [] })
  const [kb, setKb] = useState(null)
  const [kbForm, setKbForm] = useState(null)
  const [kg, setKg] = useState(null)
  const [kgForm, setKgForm] = useState(null)
  const [cv, setCv] = useState(null)
  const [cvForm, setCvForm] = useState(null)

  const openPlugins = useCallback(async () => {
    try {
      const res = await api({ cmd: 'plugins' })
      setPlugins(res)
      const kbRes = await api({ cmd: 'kb_docs' })
      setKb(kbRes)
      const kgRes = await api({ cmd: 'kg_triples' })
      setKg(kgRes)
      const cvRes = await api({ cmd: 'vars' })
      setCv(cvRes)
    } catch (e) {}
  }, [])

  useEffect(() => {
    if (settingsPane === 'panePlugins') openPlugins()
    if (settingsPane === 'paneTools') refreshTools()
  }, [settingsPane, openPlugins, refreshTools])

          /* ---------------- render ---------------- */

  return (
    <div className="studio-page">
      <header className="studio-header">
        <div className="dot" />
        <h1>lens-harness</h1>
        <span className="chip">{chipSpecLabel}</span>
        <span className="chip">{(curRuns || []).length + t('runs')}</span>
        <a href="/docs">{t('docs')}</a>
      </header>

      <div id="frame">
        <aside className="studio-sidebar">
          <button className="sb-new" onClick={() => sendRaw([JSON.stringify({ cmd: 'init', template: 'sequential' })])}>
            <Ic name="plus" /> {t('sbNew')}
          </button>
          <div className="sb-sec" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}><Ic name="layers" />{t('sbTemplates')}</span>
            <button className="sb-edit-link" title={zh ? '跳过模板，直接在画布上编辑编排' : 'Skip templates — edit the orchestration on the canvas directly'} onClick={openBuilderEdit}>
              <Ic name="pencil" /> {zh ? '直接编辑' : 'Edit'}
            </button>
          </div>
          <div className="sb-tpl">
            {(() => {
              // group builtin templates by their learning category (cat)
              const builtin = tpls.filter((tp) => !tp.saved);
              const groups = [];
              const seen = {};
              for (const tp of builtin) {
                const c = tp.cat || '';
                if (!seen[c]) { seen[c] = []; groups.push([c, seen[c]]); }
                seen[c].push(tp);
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
                        <Ic name={TPL_ICON[tp.name] || 'puzzle'} /> {tp.name}
                        <span
                          className="tpl-edit"
                          title={zh ? '编辑名称/分类/描述' : 'edit name/category/description'}
                          onClick={(e) => {
                            e.stopPropagation()
                            setTplEdit({ orig: tp.name, name: tp.name, cat: tp.cat || '', desc: tp.desc || '', desc_en: tp.desc_en || '' })
                          }}
                        ><Ic name="pencil" /></span>
                      </span>
                      <span className="tpl-desc">{(zh ? tp.desc : (tp.desc_en || tp.desc) || '').slice(0, 30)}</span>
                    </button>
                  ))}
                </div>
              ));
            })()}
          </div>
          <div className="sb-sec"><Ic name="activity" /> {t('sbRuns')}</div>
          {savedOrchs.length > 0 && (
            <>
              <div className="sb-sec"><Ic name="dna" /> {t('sbMy')}</div>
              <div className="sb-tpl">
                {savedOrchs.map((tp) => (
                  <button
                    key={tp.name}
                    className={'sb-item' + (curTplName === tp.name ? ' on' : '')}
                    title={tp.desc + '\n' + (zh ? '点击载入；Shift+点击删除' : 'click to load; Shift+click to delete')}
                    onClick={(ev) => {
                      if (ev.shiftKey) {
                        sendRaw([JSON.stringify({ cmd: 'delete_orchestration', name: tp.name })], { quiet: true })
                        setTimeout(buildTemplateButtons, 400)
                        return
                      }
                      pickTemplate(tp)
                    }}
                  >
                    <Ic name="dna" /> {tp.name}
                  </button>
                ))}
              </div>
            </>
          )}
          <div className="sb-runs">
            {(curRuns || []).slice().reverse().map((r) => (
              <button
                key={r.run_id || r.id}
                onClick={() => {
                  setLastTrace(null)
                  maybeLoadLens({ trace: 'x', run_id: r.run_id || r.id })
                }}
              >
                <span>{(r.run_id || r.id || '').slice(0, 12)}</span>
                {r.status ? <span className="st">{r.status}</span> : null}
              </button>
            ))}
          </div>
          <div className="sb-foot">
            <button onClick={openSettings}>
              <Ic name="settings" /> <span>{t('sbSettings')}</span>
            </button>
          </div>
        </aside>

        <main>
          <div className="studio-left">
            <div id="chat" ref={chatRef}>
              <Hero />
              {messages.map((m) => <Msg key={m.id} m={m} />)}
              {decision && (
                <div className="decisionRow">
                  <button className="decBtn ok" onClick={() => { setDecision(null); sendRaw([JSON.stringify({ cmd: 'resume', checkpoint_id: decision.checkpoint_id, decision: 'approve' })], { quiet: true }) }}>批准</button>
                  <button className="decBtn no" onClick={() => { setDecision(null); sendRaw([JSON.stringify({ cmd: 'resume', checkpoint_id: decision.checkpoint_id, decision: 'reject' })], { quiet: true }) }}>拒绝</button>
                </div>
              )}
            </div>

            <div className="studio-composer" id="toolbar">
              <div className="composer-box">
                <textarea
                  id="quickInput"
                  rows={1}
                  placeholder={t('inputPh')}
                  spellCheck={false}
                  value={input}
                  onChange={(e) => {
                    setInput(e.target.value)
                    e.target.style.height = 'auto'
                    e.target.style.height = Math.min(e.target.scrollHeight, 160) + 'px'
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); onRun() }
                  }}
                />
                <div className="composer-bar">
                  <div className="composer-left">
                    <button className="slim" onClick={saveOrchestration}><Ic name="save" /></button>
                    <button className="slim" onClick={() => sendRaw(['{"cmd":"get_spec"}'])}><Ic name="brace" /></button>
                    <button className="model-chip orch-chip" id="orchChip" title={zh ? '当前 agent 编排' : 'current agent orchestration'} onClick={openOrchMenu}>
                      {curTplName || t('defaultOrch')}
                    </button>
                  </div>
                  <div className="composer-right">
                    <button className="model-chip" id="modelChip" title={zh ? '当前模型' : 'current model'} onClick={openSettings}>
                      <span className="dot" />
                      {modelChipLabel}
                    </button>
                    <button id="quickRun" onClick={onRun} title={t('runBtn')}><Ic name="play" /></button>
                  </div>
                </div>
              </div>

              {orchMenuOpen && (
                <div id="orchMenu" style={{ left: orchMenuPos.left, top: orchMenuPos.bottom }} onClick={(e) => e.stopPropagation()}>
                  <div className="om-h">{t('chooseOrch')}</div>
                  {tpls.filter((tp) => !tp.saved).map((tp) => (
                    <button
                      key={tp.name}
                      className={tp.name === curTplName ? 'on' : ''}
                      onClick={() => { setOrchMenuOpen(false); setCurTplName(tp.name); sendRaw([JSON.stringify({ cmd: 'init', template: tp.name })], { quiet: true }) }}
                    >
                      <span className="om-n">{esc(tp.name)}</span>
                      <span className="om-d">{esc((zh ? tp.desc : (tp.desc_en || tp.desc)) || '')}</span>
                    </button>
                  ))}
                  <div className="om-foot">
                    <button onClick={exportOrch}>{t('exportOrch')}</button>
                    <button onClick={importOrch}>{t('importOrch')}</button>
                  </div>
                </div>
              )}

              <details className="raw" id="advPanel" open={advOpen} onToggle={(e) => setAdvOpen(e.target.open)}>
                <summary>
                  <span>{t('advTitle')}</span>
                  <span className="adv-hint">{t('advHint')}</span>
                </summary>
                <div className="adv-body">
                  <div className="adv-tabs">
                    <button className={'adv-tab' + (advTab === 'build' ? ' on' : '')} onClick={() => setAdvTab('build')}>{t('advTabBuild')}</button>
                    <button className={'adv-tab' + (advTab === 'json' ? ' on' : '')} onClick={() => setAdvTab('json')}>{t('advTabJson')}</button>
                  </div>

                  {advTab === 'build' && (
                    <div className="adv-pane" id="advPaneBuild">
                      <div className="adv-row">
                        <label>{t('advNodeOp')}</label>
                        <select className="rt-input" value={nodeOp} onChange={(e) => setNodeOp(e.target.value)}>
                          <option value="add_node">+ 添加节点</option>
                          <option value="set_node">改节点</option>
                          <option value="remove_node">删节点</option>
                        </select>
                        <input className="rt-input" placeholder="节点名" spellCheck={false} value={nodeName} onChange={(e) => setNodeName(e.target.value)} />
                      </div>
                      {nodeOp !== 'remove_node' && (
                        <div className="adv-row">
                          <label>{t('advNodeType')}</label>
                          <select className="rt-input" value={nodeType} onChange={(e) => setNodeType(e.target.value)}>
                            <option value="transform">transform · 数据变换</option>
                            <option value="llm">llm · 模型调用</option>
                            <option value="tool_loop">tool_loop · 工具调用</option>
                            <option value="interrupt">interrupt · 人工审批</option>
                            <option value="python">python · 内联代码</option>
                            <option value="map">map · 逐项处理</option>
                            <option value="subgraph">subgraph · 子编排</option>
                          </select>
                          <input className="rt-input" placeholder='{"out": "hi {x}"}' spellCheck={false} style={{ flex: 1 }} value={nodeSet} onChange={(e) => setNodeSet(e.target.value)} />
                        </div>
                      )}
                      <div className="adv-row">
                        <label>{t('advEdgeOp')}</label>
                        <select className="rt-input" value={edgeOp} onChange={(e) => setEdgeOp(e.target.value)}>
                          <option value="set_edge">+ 连边</option>
                          <option value="remove_edge">删边</option>
                          <option value="set_entry">设入口</option>
                        </select>
                        <input className="rt-input" placeholder="from / 入口节点" spellCheck={false} value={edgeFrom} onChange={(e) => setEdgeFrom(e.target.value)} />
                        <span className="adv-arrow">→</span>
                        <input className="rt-input" placeholder="to（END=结束，设入口留空）" spellCheck={false} value={edgeTo} onChange={(e) => setEdgeTo(e.target.value)} />
                      </div>
                      <div className="adv-row adv-actions">
                        <button className="act primary" onClick={applyBuilder}>{t('advApply')}</button>
                        <span className="adv-note">{advNote}</span>
                      </div>
                    </div>
                  )}

                  {advTab === 'json' && (
                    <div className="adv-pane" id="advPaneJson">
                      <MonacoEditor id="cmd" language="json" value={cmdText} onChange={setCmdText} height={170} />
                      <button className="run" id="send" onClick={() => {
                        const lines = cmdText.split('\n').map((l) => l.trim()).filter(Boolean)
                        setCmdText('')
                        sendRaw(lines)
                      }}>{t('send')}</button>
                      <div className="adv-cheats" id="advCheats">
                        {cheats.map(([label, json]) => (
                          <button key={label} onClick={() => setCmdText(json)}>{label}</button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              </details>
            </div>
          </div>

          <div id="right" className={hasTrace ? 'hasTrace' : ''} >
            <div className="lens-frame">
            <div className="bar">
              <span id="lensLabel">{t('lensBar')}</span>
              <span id="lensTrace">{runId ? 'trace ' + runId : ''}</span>
              <button id="zoomBtn" title={zoomed ? t('zoomOut') : t('zoomIn')} onClick={() => setZoomed(!zoomed)}>{zoomed ? t('zoomOut') : t('zoomIn')}</button>
            </div>
            <iframe id="lens" ref={lensFrame} title="lens trace view"
              onLoad={() => { if (builderMode && lensFrame.current) { try { lensFrame.current.contentWindow.postMessage({ type: 'lens:openBuilder' }, '*') } catch (e) {} } }} />
            </div>
          </div>
        </main>
      </div>

      {tplEdit && (
        <div className="tpl-edit-dia">
          <div className="settings-dialog tpl-edit-card">
            <div className="settings-head">
              <b>{zh ? '编辑模板' : 'Edit template'}</b>
              <button className="x" onClick={() => setTplEdit(null)}>×</button>
            </div>
            {[
              [zh ? '名称' : 'Name', 'name'],
              [zh ? '分类' : 'Category', 'cat'],
              [zh ? '描述' : 'Description', 'desc'],
              [zh ? '描述（英文）' : 'Description (EN)', 'desc_en'],
            ].map(([label, k]) => (
              <label key={k} className="tpl-edit-row">
                <span>{label}</span>
                <input
                  value={tplEdit[k]}
                  onChange={(e) => setTplEdit({ ...tplEdit, [k]: e.target.value })}
                />
              </label>
            ))}
            <div className="tpl-edit-actions">
              <button className="act primary" onClick={saveTplEdit}>{zh ? '保存' : 'Save'}</button>
              <button className="act" onClick={() => setTplEdit(null)}>{zh ? '取消' : 'Cancel'}</button>
            </div>
          </div>
        </div>
      )}

      {settingsOpen && (
        <SettingsDialog
          {...{
            t, zh, esc, langState, settingsPane, mp, mpOpen, plugins, kb, kbForm, kg, kgForm, cv, cvForm,
            provider, model, llmProviders, llmProvider, llmModel, llmKey, llmBaseUrl, llmStatus, realLlm,
            toolName, toolDesc, toolCode, toolStatus, toolLibState, specTools,
            setLangState, setSettingsPane, setMp, setMpOpen, setPlugins, setKb, setKbForm, setKg, setKgForm, setCv, setCvForm,
            setProvider, setModel, setLlmProvider, setLlmModel, setLlmKey, setLlmBaseUrl, setLlmStatus, setRealLlm,
            setToolName, setToolDesc, setToolCode, setToolStatus, setToolLibState, setSpecTools,
            api, sendRaw, add, openPlugins, refreshTools, setSettingsOpen,
          }}
        />
      )}
    </div>
  )
}
