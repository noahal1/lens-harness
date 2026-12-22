import React, { useCallback, useEffect, useRef, useState } from 'react'
import { I18N, curLang, esc, renderMsgText } from './studio-i18n.js'
import { Ic, PrismMark } from './icons.jsx'
import { toolLib, saveToolLib } from './tool-lib.js'
import SettingsDialog from './SettingsDialog.jsx'
import MonacoEditor from './MonacoEditor.jsx'
import { StockDeskCard, StockScreenerCard } from './StockWidgets.jsx'

/* Studio React port of web/studio.html. Same wire protocol (POST /api/studio),
   same feature surface: tonal sidebar (templates / runs / my orchestrations /
   settings), chat with welcome quick-starts, composer with orch+model chips,
   advanced builder/JSON panel, human-approval gate card, settings dialog
   (model + custom tools + plugins + KB/KG/vars managers + language), resizable
   lens iframe pane with zoom/hide, postMessage bridge to the lens builder. */

const TPL_ICON = {
  sequential: 'link',
  memory_vars: 'bookmark',
  graph_state: 'split',
  llm_tool_loop: 'bot',
  kb_rag: 'database',
  approval: 'shield',
  supervisor: 'compass',
  orchestrator_workers: 'layers',
  reflection: 'mirror',
  plan_execute: 'map',
  master_router: 'share-2',
  map_reduce: 'zap',
  retry_loop: 'refresh-cw',
  fallback: 'shield',
  debate: 'scale',
  oee_investigation: 'activity',
  stock_invest_desk: 'scale',
  stock_screener: 'compass',
}

const FEATURED_TPLS = ['oee_investigation', 'stock_invest_desk', 'llm_tool_loop', 'kb_rag']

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

export default function StudioApp() {
  const [langState, setLangState] = useState(curLang())
  const t = useCallback((k, ...a) => {
    const v = (I18N[langState] || I18N.zh)[k]
    return typeof v === 'function' ? v(...a) : (v ?? k)
  }, [langState])
  const zh = langState === 'zh'

  const toggleLang = useCallback(() => {
    const next = langState === 'zh' ? 'en' : 'zh'
    try { localStorage.setItem('lens-lang', next) } catch (e) {}
    setLangState(next)
  }, [langState])

  // chat + protocol state
  const [messages, setMessages] = useState([])
  const [decision, setDecision] = useState(null)
  const [tpls, setTpls] = useState([])
  const [tplQuery, setTplQuery] = useState('')
  const [curTplName, setCurTplName] = useState(null)
  const [curSpec, setCurSpec] = useState(null)
  const [curRuns, setCurRuns] = useState([])
  const [provider, setProvider] = useState('mock')
  const [model, setModel] = useState('')
  const [lastTrace, setLastTrace] = useState(null)
  const [lensHidden, setLensHidden] = useState(false)
  const [lensLoading, setLensLoading] = useState(false)
  const [runId, setRunId] = useState('')
  const [busy, setBusy] = useState(false)
  const lensFrame = useRef(null)
  const chatRef = useRef(null)
  const mainRef = useRef(null)

  // resizable split between chat and right lens pane
  const [leftPct, setLeftPct] = useState(44)
  const [resizing, setResizing] = useState(false)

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
  const [evalOpen, setEvalOpen] = useState(false)
  const [evalText, setEvalText] = useState('')
  const [evalBusy, setEvalBusy] = useState(false)
  const [evalErr, setEvalErr] = useState('')
  const [evalReport, setEvalReport] = useState(null)

  // zoom state must land on <body> for the CSS collapse rules to apply
  useEffect(() => {
    document.body.classList.toggle('zoomed', zoomed)
  }, [zoomed])

  const hasTrace = !!lastTrace && !lensHidden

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
      setLensHidden(false)
      setLensLoading(true)
      setBuilderMode(false)
      setRunId(res.run_id || '')
      if (lensFrame.current) {
        lensFrame.current.src = '/lens?studio=' + encodeURIComponent(res.run_id) + '&nocache=' + Date.now()
      }
    }
  }, [lastTrace])

  const friendlyCmd = useCallback((p) => {
    if (!p || typeof p !== 'object' || !p.cmd) return null
    switch (p.cmd) {
      case 'init': return (zh ? '新建编排：' : 'New orchestration: ') + (p.template || '')
      case 'run': return zh ? '运行编排' : 'Run orchestration'
      case 'get_spec': return 'get_spec'
      case 'set_llm': return p.clear ? 'mock' : (p.provider || '') + ':' + (p.model || '')
      case 'merge_template': return (zh ? '合并编排 ' : 'merge ') + (p.template || '') + (p.prefix ? ' (' + p.prefix + '_)' : '')
      default: return null
    }
  }, [zh])

  const sendRaw = useCallback(async (lines, opts = {}) => {
    setBusy(true)
    try {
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
    } finally {
      setBusy(false)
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
    ;(async () => {
      try {
        const res = await api({ cmd: 'get_spec' })
        refreshChips(res)
      } catch (e) {}
      buildTemplateButtons()
      try {
        const st = await api({ cmd: 'llm_status' })
        if (st.llm) { setProvider(st.llm.provider); setModel(st.llm.model) }
        if (typeof st.real_llm === 'boolean') setRealLlm(st.real_llm)
      } catch (e) {}
    })()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // postMessage bridge with the lens iframe (live-spec seeding + apply)
  useEffect(() => {
    const handler = (ev) => {
      const d = ev.data || {}
      if (d.type === 'lens:ready') {
        setLensLoading(false)
        return
      }
      if (d.type === 'lens:needSpec') {
        api({ cmd: 'get_spec' }).then((res) => {
          const fr = lensFrame.current
          if (fr && fr.contentWindow && res.spec && Object.keys(res.spec.nodes || {}).length) {
            fr.contentWindow.postMessage({
              type: 'lens:specData',
              spec: {
                name: res.spec.name, nodes: res.spec.nodes, edges: res.spec.edges || {},
                entry: res.spec.entry, input: res.input || {},
                state: res.spec.state, real_llm: res.spec.real_llm,
                _layout: res.spec._layout,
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
              fr.contentWindow.postMessage({ type: 'lens:applied', summary: nodes + (zh ? ' 个节点' : ' nodes') }, '*')
            }
          })
        return
      }
      if (d.type === 'lens:fork' && d.checkpoint_id) {
        const cmd = { cmd: 'fork', checkpoint_id: d.checkpoint_id }
        if (d.patch && typeof d.patch === 'object') cmd.patch = d.patch
        if (d.from_run_id) cmd.from_run_id = d.from_run_id
        sendRaw([JSON.stringify(cmd)], { quiet: true })
        return
      }
      if (d.type === 'lens:validate' && d.spec) {
        api({ cmd: 'validate_spec', spec: d.spec }).then((res) => {
          const fr = lensFrame.current
          if (fr && fr.contentWindow) {
            fr.contentWindow.postMessage({
              type: 'lens:validated',
              valid: !!res.valid,
              nodes: res.nodes || 0,
              channels: res.channels || 0,
              error: res.error || '',
              node: res.node || null,
            }, '*')
          }
        })
      }
    }
    window.addEventListener('message', handler)
    return () => window.removeEventListener('message', handler)
  }, [sendRaw, zh])

  // ESC + click-outside dismissal for orchMenu
  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== 'Escape') return
      if (orchMenuOpen) { setOrchMenuOpen(false); return }
      if (tplEdit) { setTplEdit(null); return }
      if (settingsOpen) { setSettingsOpen(false); return }
      if (zoomed) setZoomed(false)
    }
    const onDocClick = () => {
      if (orchMenuOpen) setOrchMenuOpen(false)
    }
    document.addEventListener('keydown', onKey)
    document.addEventListener('click', onDocClick)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('click', onDocClick)
    }
  }, [orchMenuOpen, settingsOpen, zoomed, tplEdit])

  // draggable split resize handler
  useEffect(() => {
    if (!resizing) return
    const onMove = (e) => {
      const box = mainRef.current && mainRef.current.getBoundingClientRect()
      if (!box || box.width <= 0) return
      const pct = ((e.clientX - box.left) / box.width) * 100
      setLeftPct(Math.max(26, Math.min(68, pct)))
    }
    const onUp = () => setResizing(false)
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
    return () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
  }, [resizing])

  // composer run
  const onRun = useCallback(() => {
    if (busy) return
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
  }, [busy, input, add, sendRaw])

  const pickTemplate = useCallback((tp) => {
    const inp = tp.input || {}
    const keys = Object.keys(inp)
    if (keys.length === 1 && keys[0] === 'question' && typeof inp.question === 'string') {
      setInput(inp.question)
    } else {
      setInput(keys.length ? JSON.stringify(inp) : '')
    }
    setCurTplName(tp.name)
    sendRaw([JSON.stringify({ cmd: 'init', template: tp.name })])
  }, [sendRaw])

  // open the lens pane in builder mode without running anything first
  const openBuilderEdit = useCallback(() => {
    setLensHidden(false)
    const fr = lensFrame.current
    if (fr) {
      if (fr.src) {
        try { fr.contentWindow.postMessage({ type: 'lens:openBuilder' }, '*') } catch (e) {}
      } else {
        fr.src = '/lens?studio=builder'
      }
    }
    setZoomed(false)
    setBuilderMode(true)
    setLastTrace((tr) => tr || 'builder')
  }, [])

  const nodeCount = curSpec ? Object.keys(curSpec.nodes || {}).length : 0
  const chipSpecLabel = curSpec
    ? curSpec.name + ' · ' + nodeCount + t('nodes')
    : t('noSpec')

  const modelChipLabel = provider === 'mock' ? t('mockNow') : provider + ':' + model

  const openOrchMenu = (e) => {
    e.stopPropagation()
    if (orchMenuOpen) { setOrchMenuOpen(false); return }
    const r = e.currentTarget.getBoundingClientRect()
    const maxLeft = Math.max(8, window.innerWidth - 340)
    setOrchMenuPos({ left: Math.min(Math.max(8, r.left), maxLeft), bottom: window.innerHeight - r.top + 8 })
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
  const qLower = tplQuery.trim().toLowerCase()
  const filteredBuiltin = tpls.filter((tp) => {
    if (tp.saved) return false
    if (!qLower) return true
    const hay = [tp.name, tp.cat, tp.desc, tp.desc_en].filter(Boolean).join(' ').toLowerCase()
    return hay.includes(qLower)
  })
  const featuredTpls = FEATURED_TPLS
    .map((nm) => tpls.find((tp) => tp.name === nm))
    .filter(Boolean)

  /* ---------------- message rendering ---------------- */
  const WelcomeCanvas = () => (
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

  const analyzeStockInDesk = useCallback((ticker, name) => {
    setCurTplName('stock_invest_desk')
    const query = `${name || ticker} (${ticker}) 稳健`
    sendRaw([
      JSON.stringify({ cmd: 'init', template: 'stock_invest_desk' }),
      JSON.stringify({ cmd: 'run', input: query }),
    ], { quiet: true })
  }, [sendRaw])

  const Msg = ({ m }) => {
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

  const openEval = () => {
    setEvalErr('')
    if (!evalText.trim()) {
      const curTp = tpls.find((tp) => tp.name === curTplName)
      const baseIn = (curTp && curTp.input && Object.keys(curTp.input).length)
        ? curTp.input
        : { question: 'What is 17*23?' }
      const nodes = Object.keys((curSpec && curSpec.nodes) || {})
      const starter = [
        {
          name: (curTplName || 'spec') + ' basic',
          input: baseIn,
          expect: {
            status: 'complete',
            max_supersteps: 8,
            ...(nodes.length ? { route_includes: [nodes[0]] } : {}),
          },
        },
      ]
      setEvalText(JSON.stringify(starter, null, 2))
    }
    setEvalOpen(true)
  }

  const runEvalBatch = async () => {
    setEvalErr('')
    let cases
    try {
      cases = JSON.parse(evalText)
      if (cases && !Array.isArray(cases) && Array.isArray(cases.cases)) cases = cases.cases
      if (!Array.isArray(cases) || !cases.length) throw new Error(zh ? '需要非空的用例 JSON 数组' : 'Cases must be a non-empty JSON array')
    } catch (e) {
      setEvalErr((zh ? 'JSON 解析失败：' : 'Invalid JSON: ') + e.message)
      return
    }
    setEvalBusy(true)
    try {
      const res = await api({ cmd: 'eval', cases })
      if (!res.ok) {
        setEvalErr((res.messages && res.messages[0] && res.messages[0].text) || (zh ? '回归运行失败' : 'Eval failed'))
        return
      }
      setEvalReport(res.eval || null)
      for (const m of res.messages || []) add(m.role === 'user' ? 'user' : 'assistant', m.text, m)
      refreshChips(res)
      maybeLoadLens(res)
    } catch (e) {
      setEvalErr(e.message || String(e))
    } finally {
      setEvalBusy(false)
    }
  }

  const openSettings = () => {
    setSettingsOpen(true)
    setLlmStatus({ text: '', ok: false })
    initModelRow()
    openPlugins()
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

  /* plugins + KB / KG / Vars / Paper Portfolio pane */
  const [plugins, setPlugins] = useState({ plugins: [], errors: [], widgets: [] })
  const [kb, setKb] = useState(null)
  const [kbForm, setKbForm] = useState(null)
  const [kg, setKg] = useState(null)
  const [kgForm, setKgForm] = useState(null)
  const [cv, setCv] = useState(null)
  const [cvForm, setCvForm] = useState(null)
  const [portfolio, setPortfolio] = useState(null)
  const [portForm, setPortForm] = useState(null)

  const openPlugins = useCallback(async () => {
    try {
      const res = await api({ cmd: 'plugins' })
      setPlugins(res)
      const cmds = new Set(res.commands || [])
      if (cmds.has('kb_docs')) {
        const kbRes = await api({ cmd: 'kb_docs' })
        setKb(kbRes && kbRes.ok !== false ? kbRes : null)
      } else {
        setKb(null)
      }
      if (cmds.has('kg_triples')) {
        const kgRes = await api({ cmd: 'kg_triples' })
        setKg(kgRes && kgRes.ok !== false ? kgRes : null)
      } else {
        setKg(null)
      }
      const cvRes = await api({ cmd: 'vars' })
      setCv(cvRes)
      if (cmds.has('portfolio_status')) {
        const portRes = await api({ cmd: 'portfolio_status' })
        setPortfolio(portRes && portRes.portfolio ? portRes.portfolio : null)
      } else {
        setPortfolio(null)
      }
    } catch (e) {}
  }, [])

  useEffect(() => {
    if (settingsPane === 'panePlugins' || settingsPane === 'paneGeneral' || String(settingsPane).startsWith('plugin:')) openPlugins()
    if (settingsPane === 'paneTools') refreshTools()
  }, [settingsPane, openPlugins, refreshTools])

  /* ---------------- render ---------------- */
  return (
    <div className="studio-page">
      <header className="studio-header">
        <div className="hdr-brand">
          <PrismMark size={22} />
          <h1>lens-harness</h1>
          <span className="hdr-badge">Studio</span>
        </div>

        <span className="hdr-sep" />

        <div className="hdr-meta">
          <button
            className={'chip chip-spec' + (curSpec ? ' has-spec' : '')}
            title={curSpec ? t('specBtn') : ''}
            onClick={() => curSpec && sendRaw(['{"cmd":"get_spec"}'])}
          >
            <span className="chip-dot" />
            <span>{chipSpecLabel}</span>
          </button>
          <span className="chip chip-runs">{(curRuns || []).length + t('runs')}</span>
        </div>

        <div className="hdr-actions">
          {lastTrace && lensHidden && (
            <button className="hdr-btn hdr-btn--accent" onClick={() => setLensHidden(false)}>
              <Ic name="panel-right" size={14} /> {t('showLens')}
            </button>
          )}
          <a className="hdr-link" href="/overview/" title={zh ? '项目概览页' : 'Product overview'}>
            <Ic name="compass" size={14} /> <span>{zh ? '概览' : 'Overview'}</span>
          </a>
          <button className="hdr-btn" onClick={openEval} title={zh ? '对当前编排跑批量回归用例' : 'Run batch regression eval cases'}>
            <Ic name="check" size={14} /> <span>{zh ? '回归' : 'Eval'}</span>
          </button>
          {(() => {
            const latestRun = runId || (curRuns && curRuns.length ? (curRuns[curRuns.length - 1].run_id || curRuns[curRuns.length - 1].id) : '')
            const lensHref = latestRun
              ? '/lens?studio=' + encodeURIComponent(latestRun)
              : '/lens?studio=latest'
            return (
              <a className="hdr-link" href={lensHref} title={zh ? '在 Lens 中打开当前对话的流程图' : 'Open current conversation graph in Lens'}>
                <Ic name="eye" size={14} /> <span>Lens</span>
              </a>
            )
          })()}
          {(curRuns || []).length >= 2 && (() => {
            const a = curRuns[curRuns.length - 2].run_id || curRuns[curRuns.length - 2].id
            const b = curRuns[curRuns.length - 1].run_id || curRuns[curRuns.length - 1].id
            return (
              <a
                className="hdr-link"
                href={'/compare?a=' + encodeURIComponent(a) + '&b=' + encodeURIComponent(b)}
                target="_blank"
                rel="noreferrer"
                title={zh ? '对比最近两次运行' : 'Compare latest two runs'}
              >
                <Ic name="git-compare" size={14} /> <span>{zh ? '对比' : 'Diff'}</span>
              </a>
            )
          })()}
          <a className="hdr-link" href="/docs">
            <Ic name="book" size={14} /> <span>{t('docs')}</span>
          </a>
          <span className="hdr-sep" />
          <button className="hdr-btn" onClick={toggleLang} title={zh ? 'Switch to English' : '切换到中文'}>
            <Ic name="globe" size={13} /> {zh ? 'EN' : '中文'}
          </button>
          <button className="hdr-btn hdr-btn--icon" onClick={openSettings} title={t('sbSettings')} aria-label={t('sbSettings')}>
            <Ic name="settings" size={15} />
          </button>
        </div>
      </header>

      <div id="frame">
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

        <main ref={mainRef} className={resizing ? 'is-resizing' : ''}>
          <div
            className="studio-left"
            style={hasTrace && !zoomed ? { flex: '0 0 ' + leftPct + '%' } : undefined}
          >
            <div id="chat" ref={chatRef} className={messages.length === 0 ? 'is-empty' : ''}>
              {messages.length === 0 ? <WelcomeCanvas /> : messages.map((m) => <Msg key={m.id} m={m} />)}

              {decision && (
                <div className="decisionCard">
                  <div className="dec-head">
                    <span className="dec-ic"><Ic name="shield" size={15} /></span>
                    <div>
                      <div className="dec-title">{zh ? '等待人工审批' : 'Human approval required'}</div>
                      <div className="dec-sub">
                        {zh ? '检查点 ' : 'Checkpoint '}
                        <code>{decision.checkpoint_id}</code>
                      </div>
                    </div>
                  </div>
                  <div className="decisionRow">
                    <button
                      className="decBtn ok"
                      onClick={() => {
                        setDecision(null)
                        sendRaw([JSON.stringify({ cmd: 'resume', checkpoint_id: decision.checkpoint_id, decision: 'approve' })], { quiet: true })
                      }}
                    >
                      <Ic name="check" size={13} /> {zh ? '批准并继续' : 'Approve & resume'}
                    </button>
                    <button
                      className="decBtn no"
                      onClick={() => {
                        setDecision(null)
                        sendRaw([JSON.stringify({ cmd: 'resume', checkpoint_id: decision.checkpoint_id, decision: 'reject' })], { quiet: true })
                      }}
                    >
                      <Ic name="x" size={13} /> {zh ? '拒绝' : 'Reject'}
                    </button>
                  </div>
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
                    <button
                      className="model-chip orch-chip"
                      id="orchChip"
                      title={zh ? '切换当前编排模板 / 导入导出' : 'Switch orchestration / import & export'}
                      onClick={openOrchMenu}
                    >
                      <Ic name={TPL_ICON[curTplName] || 'layers'} size={12} />
                      <span className="orch-label">{curTplName || t('defaultOrch')}</span>
                      <Ic name="chevron-down" size={12} />
                    </button>
                    <button className="slim" onClick={openBuilderEdit} title={zh ? '在画布中拖拽编辑编排' : 'Open drag-and-drop graph editor'}>
                      <Ic name="pencil" size={13} />
                    </button>
                    <button className="slim" onClick={saveOrchestration} title={zh ? '保存当前编排' : 'Save orchestration'}>
                      <Ic name="save" size={13} />
                    </button>
                    <button className="slim" onClick={() => sendRaw(['{"cmd":"get_spec"}'])} title={t('specBtn')}>
                      <Ic name="brace" size={13} />
                    </button>
                  </div>
                  <div className="composer-right">
                    <button
                      className={'model-chip' + (provider !== 'mock' ? ' is-real' : '')}
                      id="modelChip"
                      title={zh ? '配置模型厂商与 API Key' : 'Configure model provider & API key'}
                      onClick={openSettings}
                    >
                      <span className="dot" />
                      <span>{modelChipLabel}</span>
                    </button>
                    <button
                      id="quickRun"
                      className={busy ? 'is-busy' : ''}
                      disabled={busy}
                      onClick={onRun}
                      title={t('runBtn')}
                      aria-label={t('runBtn')}
                    >
                      <Ic name="play" size={14} />
                    </button>
                  </div>
                </div>
              </div>

              {orchMenuOpen && (
                <div
                  id="orchMenu"
                  style={{ left: orchMenuPos.left, bottom: orchMenuPos.bottom }}
                  onClick={(e) => e.stopPropagation()}
                >
                  <div className="om-h">{t('chooseOrch')}</div>
                  <div className="om-list">
                    {tpls.filter((tp) => !tp.saved).map((tp) => (
                      <button
                        key={tp.name}
                        className={tp.name === curTplName ? 'on' : ''}
                        onClick={() => {
                          setOrchMenuOpen(false)
                          pickTemplate(tp)
                        }}
                      >
                        <span className="om-n">
                          <Ic name={TPL_ICON[tp.name] || 'puzzle'} size={12} /> {tp.name}
                        </span>
                        <span className="om-d">{(zh ? tp.desc : (tp.desc_en || tp.desc)) || ''}</span>
                      </button>
                    ))}
                  </div>
                  <div className="om-foot">
                    <button onClick={exportOrch}>{t('exportOrch')}</button>
                    <button onClick={importOrch}>{t('importOrch')}</button>
                  </div>
                </div>
              )}

              <details className="raw" id="advPanel" open={advOpen} onToggle={(e) => setAdvOpen(e.target.open)}>
                <summary>
                  <Ic name="sliders" size={12} />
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
                        <input className="rt-input" placeholder={zh ? '节点名' : 'Node name'} spellCheck={false} value={nodeName} onChange={(e) => setNodeName(e.target.value)} />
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
                            <option value="memory">memory · 跨次记忆</option>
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
                      <div className="adv-row" style={{ justifyContent: 'space-between' }}>
                        <div className="adv-cheats" id="advCheats">
                          {cheats.map(([label, json]) => (
                            <button key={label} onClick={() => setCmdText(json)}>{label}</button>
                          ))}
                        </div>
                        <button
                          className="act primary"
                          id="send"
                          onClick={() => {
                            const lines = cmdText.split('\n').map((l) => l.trim()).filter(Boolean)
                            setCmdText('')
                            sendRaw(lines)
                          }}
                        >
                          {t('send')}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </details>
            </div>
          </div>

          {hasTrace && !zoomed && (
            <div
              className="split-handle"
              role="separator"
              aria-orientation="vertical"
              title={zh ? '拖动调整左右宽度（双击重置）' : 'Drag to resize (double-click to reset)'}
              onMouseDown={(e) => { e.preventDefault(); setResizing(true) }}
              onDoubleClick={() => setLeftPct(44)}
            />
          )}

          <div id="right" className={hasTrace ? 'hasTrace' : ''}>
            <div className="lens-frame">
              <div className="bar">
                <span className="bar-dot" />
                <span id="lensLabel">{builderMode ? (zh ? 'lens — 画布编辑器' : 'lens — graph editor') : t('lensBar')}</span>
                {runId && <span id="lensTrace" className="bar-trace">{runId}</span>}
                <div className="bar-actions">
                  <button
                    id="zoomBtn"
                    title={zoomed ? t('zoomOut') : t('zoomIn')}
                    onClick={() => setZoomed(!zoomed)}
                  >
                    <Ic name={zoomed ? 'minimize' : 'maximize'} size={12} />
                    <span>{zoomed ? t('zoomOut') : t('zoomIn')}</span>
                  </button>
                  <button
                    className="bar-close"
                    title={t('hideLensTitle')}
                    onClick={() => { setZoomed(false); setLensHidden(true) }}
                  >
                    <Ic name="x" size={13} />
                  </button>
                </div>
              </div>
              <div className="iframe-wrap">
                {resizing && <div className="drag-shield" />}
                {lensLoading && !builderMode && (
                  <div className="lens-pane-loader" role="status">
                    <div className="lp-prism-stage" aria-hidden="true">
                      <div className="lp-beam" />
                      <svg className="lp-prism" viewBox="0 0 64 58">
                        <defs>
                          <linearGradient id="lpPrismG" x1="0" y1="0" x2="1" y2="1">
                            <stop offset="0%" stopColor="rgba(233,237,243,0.25)" />
                            <stop offset="100%" stopColor="rgba(90,185,252,0.38)" />
                          </linearGradient>
                        </defs>
                        <polygon points="32,4 58,52 6,52" fill="url(#lpPrismG)" stroke="#5ab9fc" strokeWidth="2.2" />
                        <polygon points="32,10 51,48 13,48" fill="none" stroke="rgba(255,255,255,0.78)" strokeWidth="1" />
                      </svg>
                      <div className="lp-spectrum" />
                    </div>
                    <span>{zh ? '正在折射当前对话流程图…' : 'Refracting conversation graph…'}</span>
                  </div>
                )}
                <iframe
                  id="lens"
                  ref={lensFrame}
                  title="lens trace view"
                  onLoad={() => {
                    if (builderMode && lensFrame.current) {
                      setLensLoading(false)
                      try { lensFrame.current.contentWindow.postMessage({ type: 'lens:openBuilder' }, '*') } catch (e) {}
                    } else {
                      setTimeout(() => setLensLoading(false), 1200)
                    }
                  }}
                />
              </div>
            </div>
          </div>
        </main>
      </div>

      {evalOpen && (
        <div className="tpl-edit-dia" onClick={() => setEvalOpen(false)}>
          <div className="settings-dialog eval-dialog" onClick={(e) => e.stopPropagation()}>
            <div className="settings-head">
              <div>
                <h2>{zh ? '批量回归测试（Eval）' : 'Batch Regression Eval'}</h2>
                <p className="settings-sub">
                  {zh
                    ? '批量运行多条用例并校验 status / route_includes / final_contains / max_supersteps / baseline_trace'
                    : 'Run cases against the active spec and assert status, routes, final state, supersteps, or normalized baseline diff.'}
                </p>
              </div>
              <button className="close" onClick={() => setEvalOpen(false)} aria-label="close">
                <Ic name="x" size={16} />
              </button>
            </div>
            <div className="eval-body">
              <textarea
                className="rt-input eval-ta"
                spellCheck={false}
                value={evalText}
                onChange={(e) => setEvalText(e.target.value)}
              />
              {evalErr && <div className="plugerr"><Ic name="triangle-alert" size={14} /><span>{evalErr}</span></div>}
              <div className="eval-bar">
                <button className="act primary" disabled={evalBusy} onClick={runEvalBatch}>
                  <Ic name="play" size={12} /> {evalBusy ? (zh ? '运行中…' : 'Running…') : (zh ? '运行全部用例' : 'Run Eval Cases')}
                </button>
                <button className="act" onClick={() => { setEvalText(''); setEvalReport(null); setEvalErr('') }}>
                  {zh ? '重置示例' : 'Reset'}
                </button>
                {evalReport && (
                  <span className={'eval-summary ' + (evalReport.all_passed ? 'ok' : 'fail')}>
                    {evalReport.passed}/{evalReport.total} {zh ? '通过' : 'passed'}
                  </span>
                )}
              </div>
              {evalReport && Array.isArray(evalReport.results) && (
                <div className="eval-results">
                  {evalReport.results.map((r, idx) => (
                    <div key={idx} className={'eval-card ' + (r.passed ? 'ok' : 'fail')}>
                      <div className="eval-card-h">
                        <span className={'eval-tag ' + (r.passed ? 'ok' : 'fail')}>{r.passed ? 'PASS' : 'FAIL'}</span>
                        <b>{r.name}</b>
                        <span className="eval-meta">{r.run_id} · {r.status} · ss {r.supersteps} · {r.duration_ms}ms</span>
                        <button
                          type="button"
                          className="eval-act"
                          onClick={() => { setEvalOpen(false); setLastTrace(null); maybeLoadLens({ trace: 'x', run_id: r.run_id }) }}
                        >
                          {zh ? '打开 Trace' : 'Inspect Trace'}
                        </button>
                        {r.baseline_trace && (
                          <a
                            className="eval-act"
                            href={'/compare?a=' + encodeURIComponent(r.baseline_trace) + '&b=' + encodeURIComponent(r.run_id)}
                            target="_blank"
                            rel="noreferrer"
                          >
                            {zh ? '对比基线' : 'Compare'}
                          </a>
                        )}
                      </div>
                      <div className="eval-checks">
                        {(r.checks || []).map((ck, ci) => (
                          <span key={ci} className={'eval-ck ' + (ck.ok ? 'ok' : 'fail')}>
                            {ck.ok ? '✓' : '✗'} {ck.name}: {ck.detail}
                          </span>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {tplEdit && (
        <div className="tpl-edit-dia" onClick={() => setTplEdit(null)}>
          <div className="settings-dialog tpl-edit-card" onClick={(e) => e.stopPropagation()}>
            <div className="settings-head">
              <div>
                <h2>{zh ? '编辑模板元信息' : 'Edit template metadata'}</h2>
              </div>
              <button className="close" onClick={() => setTplEdit(null)} aria-label="close">
                <Ic name="x" size={16} />
              </button>
            </div>
            <div className="tpl-edit-body">
              {[
                [zh ? '名称' : 'Name', 'name'],
                [zh ? '分类' : 'Category', 'cat'],
                [zh ? '描述' : 'Description', 'desc'],
                [zh ? '描述（英文）' : 'Description (EN)', 'desc_en'],
              ].map(([label, k]) => (
                <label key={k} className="tpl-edit-row">
                  <span>{label}</span>
                  <input
                    className="rt-input"
                    value={tplEdit[k]}
                    onChange={(e) => setTplEdit({ ...tplEdit, [k]: e.target.value })}
                  />
                </label>
              ))}
              <div className="tpl-edit-actions">
                <button className="act" onClick={() => setTplEdit(null)}>{zh ? '取消' : 'Cancel'}</button>
                <button className="act primary" onClick={saveTplEdit}>{zh ? '保存' : 'Save'}</button>
              </div>
            </div>
          </div>
        </div>
      )}

      {settingsOpen && (
        <SettingsDialog
          {...{
            t, zh, esc, langState, settingsPane, mp, mpOpen, plugins, kb, kbForm, kg, kgForm, cv, cvForm, portfolio, portForm,
            provider, model, llmProviders, llmProvider, llmModel, llmKey, llmBaseUrl, llmStatus, realLlm,
            toolName, toolDesc, toolCode, toolStatus, toolLibState, specTools,
            setLangState, setSettingsPane, setMp, setMpOpen, setPlugins, setKb, setKbForm, setKg, setKgForm, setCv, setCvForm, setPortfolio, setPortForm,
            setProvider, setModel, setLlmProvider, setLlmModel, setLlmKey, setLlmBaseUrl, setLlmStatus, setRealLlm,
            setToolName, setToolDesc, setToolCode, setToolStatus, setToolLibState, setSpecTools,
            api, sendRaw, add, openPlugins, refreshTools, refreshTemplates: buildTemplateButtons, setSettingsOpen,
          }}
        />
      )}
    </div>
  )
}
