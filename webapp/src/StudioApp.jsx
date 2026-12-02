import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Button, Switch, TextArea, TextField, Select } from '@radix-ui/themes'
import { I18N, curLang, esc, renderMsgText } from './studio-i18n.js'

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

/* inline lucide icons (subset the studio chrome needs) */
const ICONS = {
  pencil: '<path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>',
  plus: '<path d="M5 12h14"/><path d="M12 5v14"/>',
  settings: '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>',
  save: '<path d="M15.2 3a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/><path d="M17 21v-7a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v7"/><path d="M7 3v4a1 1 0 0 0 1 1h7"/>',
  puzzle: '<path d="M19.439 7.85c-.049.193-.093.335-.135.434a2.4 2.4 0 0 1-.46.685l-6.09 6.09a1 1 0 0 1-1.414 0l-6.09-6.09a2.4 2.4 0 0 1-.46-.685c-.042-.099-.086-.24-.135-.434a2.4 2.4 0 0 1 .608-2.327L7.733 3.06a1 1 0 0 1 1.414 0l1.414 1.414a1 1 0 0 0 1.414 0l1.414-1.414a1 1 0 0 1 1.414 0l1.414 1.414a1 1 0 0 0 1.414 0l1.414-1.414a1 1 0 0 1 1.414 0l2.46 2.46a2.4 2.4 0 0 1 .608 2.326z"/>',
  play: '<polygon points="6 3 20 12 6 21 6 3"/>',
  trash: '<path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
  database: '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5V19A9 3 0 0 0 21 19V5"/><path d="M3 12A9 3 0 0 0 21 12"/>',
  menu: '<line x1="4" x2="20" y1="12" y2="12"/><line x1="4" x2="20" y1="6" y2="6"/><line x1="4" x2="20" y1="18" y2="18"/>',
  brace: '<path d="M8 3H7a2 2 0 0 0-2 2v5a2 2 0 0 1-2 2 2 2 0 0 1 2 2v5c0 1.1.9 2 2 2h1"/><path d="M16 21h1a2 2 0 0 0 2-2v-5c0-1.1.9-2 2-2a2 2 0 0 1-2-2V5a2 2 0 0 0-2-2h-1"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>',
  bot: '<path d="M12 8V4H8"/><rect width="16" height="12" x="4" y="8" rx="2"/><path d="M2 14h2"/><path d="M20 14h2"/><path d="M15 13v2"/><path d="M9 13v2"/>',
  shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>',
  compass: '<circle cx="12" cy="12" r="10"/><polygon points="16.24 7.76 14.12 14.12 7.76 16.24 9.88 9.88 16.24 7.76"/>',
  zap: '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
  mirror: '<path d="M12 3v18"/><path d="M5 7l7-4 7 4v10l-7 4-7-4z"/>',
  map: '<path d="M14.106 5.553a2 2 0 0 0 1.788 0l3.659-1.83A1 1 0 0 1 21 4.619v12.764a1 1 0 0 1-.553.894l-4.553 2.277a2 2 0 0 1-1.788 0l-4.559-2.28a2 2 0 0 0-1.788 0l-3.659 1.83A1 1 0 0 1 3 19.381V6.618a1 1 0 0 1 .553-.894l4.553-2.277a2 2 0 0 1 1.788 0z"/><path d="M15 5.764v15"/><path d="M9 3.236v15"/>',
  scale: '<path d="m16 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1Z"/><path d="m2 16 3-8 3 8c-.87.65-1.92 1-3 1s-2.13-.35-3-1Z"/><path d="M7 21h10"/><path d="M12 3v18"/><path d="M3 7h2c2 0 5-1 7-2 2 1 5 2 7 2h2"/>',
  dna: '<path d="m10 16 1.5 1.5"/><path d="m14 8-1.5-1.5"/><path d="M15 2c-1.798 1.998-2.518 3.995-2.807 5.993"/><path d="m14.5 12.5 1 1"/><path d="M17 6h-5"/><path d="m16.192 4.808 1.5 1.5"/><path d="M19 10h-7"/><path d="m21.176 8.824 1.5 1.5"/><path d="M22 14c-1.798 1.998-2.518 3.995-2.807 5.993"/><path d="m8 22c1.798-1.998 2.518-3.995 2.807-5.993"/><path d="m9 18h5"/><path d="M9.5 11.5 8.5 10.5"/><path d="m11.5 15.5 1 1"/>',
  plug: '<path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/><path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z"/>',
  wrench: '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z"/>',
  x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  'triangle-alert': '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
}
function icon(name, size = 14) {
  return '<svg class="ic" width="' + size + '" height="' + size + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + (ICONS[name] || '') + '</svg>'
}
const Ic = ({ name, size }) => <span style={{ display: 'inline-flex' }} dangerouslySetInnerHTML={{ __html: icon(name, size) }} />

async function api(payload) {
  const r = await fetch('/api/studio', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return r.json()
}

function toolLib() {
  try { return JSON.parse(localStorage.getItem('lens-tools') || '[]') } catch (e) { return [] }
}
function saveToolLib(lib) { localStorage.setItem('lens-tools', JSON.stringify(lib)) }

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

const FREE_PRESETS = [
  { prov: 'openrouter', model: 'deepseek/deepseek-chat-v3:free', key: 'freeOr' },
  { prov: 'zhipu', model: 'glm-4-flash', key: 'freeZhipu' },
  { prov: 'qwen', model: 'qwen-turbo', key: 'freeQwen' },
  { prov: 'ollama', model: 'llama3.2', key: 'freeOllama' },
  { prov: '__custom', model: 'Qwen/Qwen2.5-7B-Instruct', key: 'freeSilicon', base: 'https://api.siliconflow.cn/v1' },
]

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
  const [lensClosed, setLensClosed] = useState(false)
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
    if (lensFrame.current) {
      lensFrame.current.src = '/lens?studio=builder&nocache=' + Date.now()
      // once the lens page loads it asks for the spec; the existing
      // lens:needSpec handler feeds it get_spec, then it opens the builder
    }
    setLensClosed(false)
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

  /* plugins + KB pane */
  const [plugins, setPlugins] = useState({ plugins: [], errors: [], widgets: [] })
  const [kb, setKb] = useState(null)
  const [kbForm, setKbForm] = useState(null)

  const openPlugins = useCallback(async () => {
    try {
      const res = await api({ cmd: 'plugins' })
      setPlugins(res)
      const kbRes = await api({ cmd: 'kb_docs' })
      setKb(kbRes)
    } catch (e) {}
  }, [])

  useEffect(() => {
    if (settingsPane === 'panePlugins') openPlugins()
    if (settingsPane === 'paneTools') refreshTools()
  }, [settingsPane, openPlugins, refreshTools])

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

  const setLangChoice = (lg) => {
    try { localStorage.setItem('lens-lang', lg) } catch (e) {}
    setLangState(lg)
  }

  /* ---------------- render ---------------- */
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
            <span>{t('sbTemplates')}</span>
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
          <div className="sb-sec">{t('sbRuns')}</div>
          {savedOrchs.length > 0 && (
            <>
              <div className="sb-sec">{t('sbMy')}</div>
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
                    <button className="model-chip orch-chip" id="orchChip" title={zh ? '当前 agent 编排' : 'current agent orchestration'} onClick={openOrchMenu}>
                      {curTplName || t('defaultOrch')}
                    </button>
                    <button className="model-chip" id="modelChip" title={zh ? '当前模型' : 'current model'} onClick={openSettings}>
                      <span className="dot" />
                      {modelChipLabel}
                    </button>
                    <button className="slim" onClick={saveOrchestration}><Ic name="save" /></button>
                    <button className="slim" onClick={() => sendRaw(['{"cmd":"get_spec"}'])}><Ic name="brace" /></button>
                  </div>
                  <button id="quickRun" onClick={onRun}><Ic name="play" /> {t('runBtn').replace('▶ ', '')}</button>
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
                      <textarea
                        id="cmd"
                        placeholder='{"cmd":"add_node","name":"n1","node":{"type":"transform","set":{"out":"hi {x}"}}}'
                        spellCheck={false}
                        value={cmdText}
                        onChange={(e) => setCmdText(e.target.value)}
                      />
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

          <div id="right" className={hasTrace ? 'hasTrace' : ''} style={lensClosed ? { display: 'none' } : undefined}>
            <div className="lens-frame">
            <div className="bar">
              <span id="lensLabel">{t('lensBar')}</span>
              <span id="lensTrace">{runId ? 'trace ' + runId : ''}</span>
              <button id="zoomBtn" title={zoomed ? t('zoomOut') : t('zoomIn')} onClick={() => setZoomed(!zoomed)}>{zoomed ? t('zoomOut') : t('zoomIn')}</button>
              <button id="lensClose" title={t('hideLensTitle')} onClick={() => setLensClosed(true)}>{t('lensClose')}</button>
            </div>
            <iframe id="lens" ref={lensFrame} title="lens trace view"
              onLoad={() => { if (builderMode && lensFrame.current) { try { lensFrame.current.contentWindow.postMessage({ type: 'lens:openBuilder' }, '*') } catch (e) {} } }} />
            </div>
          </div>
        </main>
      </div>

      {lensClosed && hasTrace && (
        <button id="reopenLens" onClick={() => setLensClosed(false)}>{t('showLens')}</button>
      )}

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
        <>
          <div className="settings-veil" onClick={() => setSettingsOpen(false)} />
          <div className="settings-dialog" role="dialog" aria-label="settings">
            <button className="close" aria-label="close" onClick={() => setSettingsOpen(false)}><Ic name="x" size={16} /></button>
            <h2>{t('setTitle')}</h2>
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
                      <TextField.Root id="llmBaseUrl" placeholder={t('baseUrlPh')} spellCheck={false} value={llmBaseUrl} onChange={(e) => setLlmBaseUrl(e.target.value)} />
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
                    <TextArea id="toolCode" rows={4} placeholder="return arg[::-1]" spellCheck={false} style={{ fontFamily: 'var(--code-font-family)', fontSize: 11 }} value={toolCode} onChange={(e) => setToolCode(e.target.value)} />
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
      )}
    </div>
  )
}
