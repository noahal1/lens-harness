import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Badge, Box, Flex, Heading, Section, Table, Text } from '@radix-ui/themes'
import { Ic, PrismMark } from './icons.jsx'

// Docs page, React + Radix Themes (the only docs page; the old single-file one is gone).
// zh copy lives here in the source (same rule as before: zh is the source of
// truth); the EN dict below maps key -> html string, rendered via dangerouslySetInnerHTML.

const NAV = [
  { id: 'start', zh: '快速上手', en: 'Quick start' },
  { id: 'studio', zh: 'Studio 编排', en: 'Studio' },
  { id: 'model', zh: '接入模型', en: 'Models' },
  { id: 'kb', zh: '知识库与图谱', en: 'Knowledge base' },
  { id: 'lens', zh: '读懂 lens', en: 'Reading the lens' },
  { id: 'cli', zh: '命令行', en: 'CLI' },
  { id: 'faq', zh: '常见问题', en: 'FAQ' },
]

function curLang() {
  try {
    const v = localStorage.getItem('lens-lang')
    if (v === 'en' || v === 'zh') return v
  } catch (e) {}
  try {
    return (navigator.language || 'zh').toLowerCase().startsWith('en') ? 'en' : 'zh'
  } catch (e) {
    return 'zh'
  }
}

const EN = {
  brand: 'lens-harness docs',
  tagline: 'a readable, LangGraph-style orchestration kernel',
  s1t: 'Quick start',
  s1l: 'Three steps: pick a template and run → watch the lens on the right → edit the graph and run again.',
  s1p1: 'In the Studio (the home page), click <b>＋ New orchestration</b> in the left sidebar and pick a template. Each teaches one thing: <code>sequential</code> is the simplest pipeline; <code>graph_state</code> shows reducers merging state across two nodes; <code>llm_tool_loop</code> is an agent calling tools; <code>approval</code> pauses for human sign-off.',
  s1p2: 'Edit the run input (leave empty for the template default) and hit <b>▶ Run</b>. After the first run the <b>lens panel</b> appears on the right — it draws the trace as a graph: nodes light up in order, walked edges highlight, and the STATE panel shows how state changed at each step.',
  s1tip: 'The playbar is real time travel: the view is not an undo, it is recomputed from a shorter event prefix — drag anywhere and it stays consistent. Keys: ← → step, space play, l jump to latest.',
  s1p3: 'To edit the graph, hit <b>Edit</b> in the lens panel head: drag node cards, click ports to wire edges, edit names and write-templates in the props panel, then apply and run again.',
  s2t: 'Studio: conversational orchestration',
  s2l: 'Chat on the left, graph on the right. The wire format is structured commands, not natural language — a deliberate boundary.',
  s2h1: 'Templates (15)',
  thTpl: 'Template', thWhat: 'Teaches',
  t1: 'Pipeline: transforms rewrite values end to end (simplest starter)',
  t15: 'Memory across runs: reads conversation variables at start and writes them back at end',
  t2: 'Results that pile up vs get replaced: two nodes, two reducers',
  t3: 'Tool-calling loop: agent ⇄ tools',
  t4: 'Human approval: interrupt → approve in UI → resume',
  t5: 'A supervisor hands tasks from a queue to a worker',
  t6: 'Draft → critic rejects → revise',
  t7: 'Split a goal into steps, execute them one by one',
  t8: 'Local KB Q&A: the agent searches first, then answers (minimal RAG)',
  t10: 'Map-reduce: fan-out over a list, collect via the add reducer, then summarize',
  t11: 'Orchestrator-workers: nested sub-orchestration runs and returns results',
  t9: 'Two agents debate for a few rounds',
  t12: 'Master router: classifies the input and dispatches to the best sub-orchestration (tool agent / KB / plan)',
  t13: 'Retry loop: retry a failed node (up to 3 times), then take the give-up branch',
  t14: 'Fallback: switch to a backup chain when the main one fails, output guaranteed',
  s2h2: 'Common commands',
  s2p1: 'Template buttons cover 90% of cases; the advanced panel on the composer assembles JSON commands or accepts raw ones:',
  s2p2: "Command errors are never swallowed — they echo verbatim into the chat. 「My orchestrations」 in the sidebar stores yours: click to load, Shift+click to delete. The runs list revisits any past run.",
  s2p3: "Code-edit surfaces (custom-tool Python code, the advanced JSON console, inline node code on the canvas) use a self-hosted Monaco editor: syntax highlighting, line numbers, dark theme, all local files, no CDN; it falls back to a plain textarea if the bundle fails to load.",
  s3t: 'Connecting a model',
  s3l: 'The built-in mock runs offline and reproducibly by default; a real model is two fields away in Settings.',
  s3p1: 'Open <b>Settings → Model</b>: pick a provider, type the model id, paste the API key, save. The model chip on the composer turns into <code>● provider:model</code>. The key is never echoed anywhere; it clears on restart.',
  s3h1: 'Free tiers',
  s3p2: 'Click a free-tier card in Settings to auto-fill provider + model, then paste a free key from the provider console:',
  thProv: 'Provider', thFree: "What's free", thWhere: 'Get the key',
  f1: 'models with the <code>:free</code> suffix (deepseek-chat-v3:free etc.)',
  f2: 'glm-4-flash is free, no quota',
  f3: 'free quota for new Bailian accounts',
  f4: 'Qwen2.5-7B-Instruct and other free models',
  f5: 'fully local, no key needed',
  s3tip: 'Deploying publicly: the Studio has no auth — expose it only on trusted networks. API keys clear on restart.',
  s4t: 'Local knowledge base & knowledge graph',
  s4l: 'A zero-dependency plugin: the KB is one JSON file; the graph derives itself from wiki-links.',
  s4p1: 'Enable <code>local-kb</code> in Settings → Plugins and agent graphs gain three tools:',
  thTool: 'Tool', thUse: 'Usage', thNote: 'Notes',
  k1: 'store a document fragment',
  k2: 'keyword search, top 5 hits by score',
  k3: 'dump the graph: every [[wiki-link]] becomes a directed A → B edge',
  k4: 'list all documents (title, size, links)',
  k5: 'delete one document',
  s4p2: 'The knowledge graph needs no separate maintenance — every <code>[[target]]</code> link in a document IS an edge, so writing documents grows the graph. <code>kb_graph</code> lists unresolved targets to write next. Data lives in <code>~/.lens-kb/kb.json</code> (override with <code>LENS_KB_PATH</code>).',
  s4p3: 'The <code>kb_rag</code> template is the minimal example: the agent searches first, then answers from the hits. To feed it, let an agent call <code>kb_write</code>, or call the tools directly in Python:',
  s5t: 'Reading the lens: how to read a trace',
  s5l: 'The lens is a pure function of the trace — it only reads the event stream, never imports the kernel.',
  s5p1: 'Everything on the graph comes from events: node highlights = <code>node_start/node_end</code>; edge highlights = routing decisions (<code>route_decision</code> records ALL candidates, what the router returned, and what was finally selected); the STATE panel = the per-step state merge diff (who wrote which channel, how the reducer merged it, before → after). While a node runs, LLM output streams onto the graph.',
  s5h1: 'Core concepts in one minute',
  thConc: 'Concept', thMean: 'In one sentence',
  c1: 'A BSP execution step: all nodes in this step run in parallel, merge into one patch set, then routing decides what is next',
  c2: 'A state channel; its reducer decides how repeated writes merge (overwrite / add / add_unique)',
  c3: 'A node writes the __interrupt__ channel and the run pauses; a human approves and the run resumes',
  c4: 'Persisted once per superstep — time travel and resume are built on it',
  s6t: 'Command line',
  s6l: 'Everything above also works without a browser; zero dependencies, pure stdlib.',
  s6p1: 'export DEEPSEEK_API_KEY=… then add <code>--llm deepseek:deepseek-chat</code> for a real model. Without <code>--llm</code>, examples run their scripted mock — offline and reproducible.',
  s7t: 'FAQ',
  q1t: 'The lens panel does not appear?',
  q1: 'It appears after the first run (chat-first: run something, then there is something to see). The sidebar auto-tucks away to give the graph room.',
  q2t: 'Why do writes and state-changed differ?',
  q2: 'writes is the patch a node hands in; state-changed lists channels that truly changed after the reducer merged. A write with no effect (e.g. add_unique hitting a duplicate) does not appear there.',
  q3t: 'Orchestrations/config vanished after restart?',
  q3: 'Sessions (including model keys) live in process memory by design and clear on restart. Use 「Save orchestration」 to persist a spec to disk.',
  q4t: 'Should I create a venv?',
  q4: 'No need: the project is zero-dependency, pure stdlib, and runs on any Python 3.13+.',
}

const ZH = {
  brand: 'lens-harness 文档',
  tagline: '一个可读的、LangGraph 风格的编排内核',
  s1t: '快速上手',
  s1l: '三步：选一个模板跑起来 → 右侧看执行过程 → 改编排再跑。',
  s1p1: '打开 Studio（本站首页）后，左侧栏点 <b>＋ 新编排</b>，选一个模板。每个模板教一件事：\n    <code>sequential</code> 是最简流水线；<code>graph_state</code> 用两个节点演示 reducer 怎么合并状态；\n    <code>llm_tool_loop</code> 是 agent 调工具；<code>approval</code> 演示人工审批暂停。',
  s1p2: '输入框里可以改运行输入（留空用模板默认值），点 <b>▶ Run</b>。第一次运行后右侧出现\n    <b>lens 面板</b>，它把这次执行的 trace 画成图：节点按顺序点亮、边上高亮走过的路径、STATE 面板显示每一步状态怎么变。',
  s1tip: '播放条可以拖动时间旅行：视图不是「撤销」，而是用更短的事件前缀重新计算，拖到哪都自洽。键盘 ← → 单步，空格播放，l 跳到最新。',
  s1p3: '想改图？点 lens 面板头部的 <b>编排</b> 打开拖拽 builder：拖节点卡、点端口连线、\n    属性面板改名称和写入模板，「应用到编排」后回 Studio 再跑一次即可看到新图。',
  s2t: 'Studio：对话式编排',
  s2l: '左聊天右图。发给后端的是结构化命令，不是自然语言。这是刻意划定的边界。',
  s2h1: '模板（15 个）',
  thTpl: '模板', thWhat: '教什么',
  t1: '流水线：transform 一路改写（最简入门）',
  t15: '跨次运行记忆：开头读会话变量，结尾写回（memory 节点）',
  t2: '结果怎么攒：out 覆盖式（顶掉旧值），log 追加式（越攒越多）',
  t3: 'tool-calling loop：agent ⇄ tools',
  t4: '人工审批：interrupt → 界面批准 → resume',
  t5: '主管把任务队列逐个分派给工人',
  t6: '写初稿 → 评审打回 → 修改重写',
  t7: '先拆步骤清单，再逐步执行',
  t8: '本地知识库问答：agent 先 kb_search 查资料再回答（最小可跑 RAG）',
  t12: '总管路由：按输入自动选子编排（工具 agent / 知识库 / 计划执行）',
  t13: '重试循环：失败就重试（最多 3 次），3 次都失败走放弃分支',
  t14: '降级兜底：主链路失败自动切备用链路，保证总有输出',
  t10: 'map-reduce：map 节点逐项处理清单（fan-out），add reducer 收集后汇总（fan-in）',
  t11: '编排套编排：协调节点把任务交给嵌套子编排执行并回收结果（subgraph）',
  t9: '两个 agent 交替辩论几轮',
  s2h2: '常用命令',
  s2p1: '模板按钮覆盖了 90% 的场景；高级面板（composer 上的标签页）可以拼 JSON 命令或直接写原始命令：',
  s2p2: '命令出错不会吞掉，错误原样回显在聊天流里。左侧栏的「我的编排」保存你自己的编排：\n    点按载入，Shift+点按删除。右侧的运行记录列表可以回到任何一次历史运行。',
  s2p3: '代码编辑位（自定义工具的 Python 代码、高级面板的 JSON 控制台、编排画布的内联代码）用自托管的 Monaco 编辑器：语法高亮、行号、深色主题，全部本地文件，无 CDN；加载失败自动退回普通输入框。',
  s3t: '接入模型',
  s3l: '默认用内置 mock（离线可复现）；接真模型在设置里两步完成。',
  s3p1: '打开 <b>设置 → 模型</b>：选厂商、填模型名、粘贴 API key，保存。composer 上的模型圆片会变成\n    <code>● provider:model</code>。key 只保存在服务进程内存里，<b>绝不回显</b>到聊天或状态里，刷新即失。',
  s3h1: '免费渠道',
  s3p2: '设置页里点一张免费渠道卡片，自动填好厂商和模型名，去对应平台领个免费 key 粘进去即可：',
  thProv: '厂商', thFree: '免费内容', thWhere: 'key 在哪领',
  f1: '带 <code>:free</code> 后缀的模型（deepseek-chat-v3:free 等）',
  f2: 'glm-4-flash 免费、不限量',
  f3: '百炼新账号免费额度',
  f4: 'Qwen2.5-7B-Instruct 等免费模型',
  f5: '完全本地，无需 key',
  s3tip: '公开部署时注意：Studio 无认证，只应在可信网络暴露；API key 只在服务进程内存中，服务重启即清空。',
  s4t: '本地知识库与知识图谱',
  s4l: '零依赖插件：知识库是一个 JSON 文件，图谱从文档双链自动派生。',
  s4p1: '设置 → 插件里启用 <code>local-kb</code> 后，agent 编排多出五个工具：',
  thTool: '工具', thUse: '用法', thNote: '说明',
  k1: '存一个文档片段',
  k2: '关键词检索，按命中数排序返回前 5 条',
  k3: '输出知识图谱：所有 [[目标]] 双链派生的 A → B 边',
  k4: '列出全部文档（标题、大小、双链）',
  k5: '删一篇文档',
  s4p2: '知识图谱不需要单独维护：写文档时用 <code>[[目标]]</code> 双链标记，图谱自动生长。\n    <code>kb_graph</code> 会列出未落笔的悬空节点，引导你补全。数据存在\n    <code>~/.lens-kb/kb.json</code>（<code>LENS_KB_PATH</code> 可改路径）。',
  s4p3: '跑 <code>kb_rag</code> 模板就是最小范例：agent 先查库、拿资料再回答。\n    想喂给它内容，让 agent 调 <code>kb_write</code>，或在 Python 里直接调：',
  s5t: '读懂 lens：一份 trace 怎么读',
  s5l: 'lens 是 trace 的纯函数：只读事件流，从不 import 内核。',
  s5p1: '图上每样东西都来自事件：节点点亮 = <code>node_start/node_end</code>；\n    边高亮 = 路由决策（<code>route_decision</code> 会记录全部候选、路由器返回值、最终选择三个值）；\n    STATE 面板 = 每步的状态合并 diff（谁写了哪个通道、reducer 怎么合并、之前和之后的值）。\n    节点执行中还会在图上流式显示 LLM 输出。',
  s5h1: '核心概念一分钟',
  thConc: '概念', thMean: '一句话',
  c1: 'BSP 式执行步：本步所有节点并行跑完、一起合并状态，再决定去向',
  c2: '状态通道；reducer 决定多次写入怎么合并（overwrite 覆盖 / add 追加 / add_unique 去重）',
  c3: '节点写入 __interrupt__ 通道时运行暂停，等人类审批后 resume 继续',
  c4: '每个 superstep 落盘一次，时间旅行和恢复都靠它',
  s6t: '命令行',
  s6l: '不开浏览器也能做同样的事；零依赖，纯标准库。',
  s6p1: 'export DEEPSEEK_API_KEY=… 后加 <code>--llm deepseek:deepseek-chat</code> 即可接真模型；\n    不传 <code>--llm</code> 时示例用自己的脚本化 mock，离线可复现。',
  s7t: '常见问题',
  q1t: 'lens 面板没出现？',
  q1: '第一次 run 之后才会出现（chat-first：先跑起来，才有东西可看）。折叠的侧边栏会自动收起给图腾地方。',
  q2t: '为什么 writes 和 state changed 不一样？',
  q2: 'writes 是节点交上来的 patch；state changed 是 reducer 合并后真正发生变化的通道。写入但没变化（如 add_unique 遇到重复）不会出现在后者。',
  q3t: '服务重启后编排/配置没了？',
  q3: '会话（含模型 key）只存在进程内存里，重启即清空，这是刻意的安全设计。用「保存编排」把 spec 落盘就不会丢。',
  q4t: '能建 venv 装依赖吗？',
  q4: '不需要：项目零依赖，纯标准库，任何 Python 3.13+ 直接跑。',
}

const CMDS = `{"cmd":"init","template":"kb_rag"}      // 从模板建编排
{"cmd":"run","input":{"question":"..."}}  // 编译 + 运行
{"cmd":"add_node","name":"n1","node":{"type":"transform","set":{"out":"hi {x}"}}}
{"cmd":"set_edge","from":"a","to":"b"}    {"cmd":"set_entry","entry":"a"}
{"cmd":"get_spec"}                      // 导出当前编排
{"cmd":"save_orchestration","name":"我的编排"}  // 保存到磁盘`

const CLI = `python3 -m lens_harness run examples.agent:build --input '{"question":"What is 17*23?"}'
python3 -m lens_harness show traces/<run_id>.jsonl     # 终端渲染整份 trace
python3 -m lens_harness state traces/<run_id>.jsonl --at 2   # 某一步的状态
python3 -m lens_harness dag traces/<run_id>.jsonl      # checkpoint DAG
python3 -m lens_harness diff traces/a.jsonl traces/b.jsonl   # 行为级对比
python3 -m lens_harness run --graph spec.json --input '{}'   # JSON 编排
python3 -m lens_harness serve traces/<run_id>.jsonl    # 起服务（本站）`

const KBPY = `from lens_harness.plugins import registry
t = registry().tools()
t["kb_write"]("知识图谱 | 知识图谱用图结构表示实体与[[关系]]…")
t["kb_search"]("知识图谱")
t["kb_graph"]("")`

function useT() {
  const [lang, setLang] = useState(curLang())
  const toggle = () => {
    const next = lang === 'zh' ? 'en' : 'zh'
    try { localStorage.setItem('lens-lang', next) } catch (e) {}
    setLang(next)
  }
  const t = (k) => (lang === 'en' ? EN[k] : ZH[k]) ?? k
  return { lang, toggle, t }
}

// Inline html string from the dicts; code spans inside get mono styling via CSS.
const H = ({ k, t }) => <span dangerouslySetInnerHTML={{ __html: t(k) }} />

const Pre = ({ children, lang }) => {
  const [copied, setCopied] = useState(false)
  const copy = () => {
    try {
      navigator.clipboard.writeText(String(children))
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    } catch (e) {}
  }
  return (
    <div className="docs-pre-wrap">
      <button className="docs-copy" onClick={copy} title={lang === 'en' ? 'Copy' : '复制'}>
        <Ic name={copied ? 'check' : 'copy'} size={12} />
        <span>{copied ? (lang === 'en' ? 'Copied' : '已复制') : (lang === 'en' ? 'Copy' : '复制')}</span>
      </button>
      <pre className="docs-pre"><code>{children}</code></pre>
    </div>
  )
}

const Tip = ({ t, k, warn }) => (
  <Box className={warn ? 'docs-tip warn' : 'docs-tip'}>
    <span className="docs-tip-ic"><Ic name={warn ? 'triangle-alert' : 'sparkles'} size={14} /></span>
    <div className="docs-tip-body"><H k={k} t={t} /></div>
  </Box>
)

const BadgeTinted = ({ tone, children }) => (
  <Badge color={tone} variant="soft">{children}</Badge>
)

export default function DocsApp() {
  const { lang, toggle, t } = useT()
  const [active, setActive] = useState('start')
  const mainRef = useRef(null)

  // scroll-spy over section ids
  useEffect(() => {
    const onScroll = () => {
      let best = NAV[0].id
      for (const n of NAV) {
        const el = document.getElementById(n.id)
        if (el && el.getBoundingClientRect().top < 120) best = n.id
      }
      setActive(best)
    }
    window.addEventListener('scroll', onScroll, { passive: true })
    onScroll()
    return () => window.removeEventListener('scroll', onScroll)
  }, [])

  const templates = useMemo(() => [
    ['sequential', 't1'], ['memory_vars', 't15'], ['graph_state', 't2'], ['llm_tool_loop', 't3'],
    ['approval', 't4'], ['supervisor', 't5'], ['reflection', 't6'],
    ['plan_execute', 't7'], ['kb_rag', 't8'], ['master_router', 't12'],
    ['map_reduce', 't10'], ['orchestrator_workers', 't11'], ['debate', 't9'],
    ['retry_loop', 't13'], ['fallback', 't14'],
  ], [])
  const freeTiers = useMemo(() => [
    ['openrouter', 'f1', 'openrouter.ai/keys'],
    ['zhipu', 'f2', 'bigmodel.cn'],
    ['qwen', 'f3', 'bailian.console.aliyun.com'],
    ['siliconflow', 'f4', 'siliconflow.cn'],
    ['ollama', 'f5', '127.0.0.1:11434'],
  ], [])
  const kbTools = useMemo(() => [
    ['kb_write', 'TOOL: kb_write | 标题 | 正文', 'k1'],
    ['kb_search', 'TOOL: kb_search | 关键词', 'k2'],
    ['kb_graph', 'TOOL: kb_graph | [标题]', 'k3'],
    ['kb_list', 'TOOL: kb_list', 'k4'],
    ['kb_delete', 'TOOL: kb_delete | 标题', 'k5'],
  ], [])
  const concepts = useMemo(() => [
    [<BadgeTinted tone="teal" key="c">superstep</BadgeTinted>, 'c1'],
    [<BadgeTinted tone="blue" key="c">channel / reducer</BadgeTinted>, 'c2'],
    [<BadgeTinted tone="amber" key="c">interrupt</BadgeTinted>, 'c3'],
    [<BadgeTinted tone="gray" key="c">checkpoint</BadgeTinted>, 'c4'],
  ], [])

  return (
    <Box className="docs-page">
      <header className="docs-header">
        <a className="docs-brand-link" href="/">
          <PrismMark size={22} />
          <span className="docs-brand-name">lens-harness</span>
          <span className="docs-brand-badge">{lang === 'en' ? 'Docs' : '文档'}</span>
        </a>
        <span className="docs-hdr-sep" />
        <Text size="1" color="gray" className="docs-tagline">{t('tagline')}</Text>
        <div className="docs-hdr-actions">
          <a className="docs-nav-link" href="/overview/"><Ic name="compass" size={14} /> {lang === 'zh' ? '概览' : 'Overview'}</a>
          <a className="docs-nav-link" href="/"><Ic name="layers" size={14} /> Studio</a>
          <a className="docs-nav-link" href="/lens"><Ic name="eye" size={14} /> Lens</a>
          <span className="docs-hdr-sep" />
          <button className="docs-lang-btn" onClick={toggle}>
            <Ic name="globe" size={13} /> {lang === 'zh' ? 'EN' : '中文'}
          </button>
        </div>
      </header>

      <Flex className="docs-frame" display={{ initial: 'flex', md: 'flex' }}>
        <nav className="docs-nav">
          {NAV.map((n) => (
            <a key={n.id} href={`#${n.id}`} className={active === n.id ? 'on' : ''}>
              {lang === 'en' ? n.en : n.zh}
            </a>
          ))}
        </nav>

        <main className="docs-main" ref={mainRef}>
          <Section id="start" className="docs-section">
            <Heading size="4">{t('s1t')}</Heading>
            <Text as="p" size="1" color="gray" className="lead"><H k="s1l" t={t} /></Text>
            <Text as="p"><H k="s1p1" t={t} /></Text>
            <Text as="p"><H k="s1p2" t={t} /></Text>
            <Tip t={t} k="s1tip" />
            <Text as="p"><H k="s1p3" t={t} /></Text>
          </Section>

          <Section id="studio" className="docs-section">
            <Heading size="4">{t('s2t')}</Heading>
            <Text as="p" size="1" color="gray" className="lead"><H k="s2l" t={t} /></Text>
            <Heading size="3" mt="4">{t('s2h1')}</Heading>
            <Table.Root size="1" variant="surface">
              <Table.Header>
                <Table.Row>
                  <Table.ColumnHeaderCell>{t('thTpl')}</Table.ColumnHeaderCell>
                  <Table.ColumnHeaderCell>{t('thWhat')}</Table.ColumnHeaderCell>
                </Table.Row>
              </Table.Header>
              <Table.Body>
                {templates.map(([name, k]) => (
                  <Table.Row key={name}>
                    <Table.Cell><code>{name}</code></Table.Cell>
                    <Table.Cell><H k={k} t={t} /></Table.Cell>
                  </Table.Row>
                ))}
              </Table.Body>
            </Table.Root>
            <Heading size="3" mt="4">{t('s2h2')}</Heading>
            <Text as="p"><H k="s2p1" t={t} /></Text>
            <Pre lang={lang}>{CMDS}</Pre>
            <Text as="p"><H k="s2p2" t={t} /></Text>
          </Section>

          <Section id="model" className="docs-section">
            <Heading size="4">{t('s3t')}</Heading>
            <Text as="p" size="1" color="gray" className="lead"><H k="s3l" t={t} /></Text>
            <Text as="p"><H k="s3p1" t={t} /></Text>
            <Heading size="3" mt="4">{t('s3h1')}</Heading>
            <Text as="p"><H k="s3p2" t={t} /></Text>
            <Table.Root size="1" variant="surface">
              <Table.Header>
                <Table.Row>
                  <Table.ColumnHeaderCell>{t('thProv')}</Table.ColumnHeaderCell>
                  <Table.ColumnHeaderCell>{t('thFree')}</Table.ColumnHeaderCell>
                  <Table.ColumnHeaderCell>{t('thWhere')}</Table.ColumnHeaderCell>
                </Table.Row>
              </Table.Header>
              <Table.Body>
                {freeTiers.map(([p, k, where]) => (
                  <Table.Row key={p}>
                    <Table.Cell><code>{p}</code></Table.Cell>
                    <Table.Cell><H k={k} t={t} /></Table.Cell>
                    <Table.Cell>{where}</Table.Cell>
                  </Table.Row>
                ))}
              </Table.Body>
            </Table.Root>
            <Tip t={t} k="s3tip" warn />
          </Section>

          <Section id="kb" className="docs-section">
            <Heading size="4">{t('s4t')}</Heading>
            <Text as="p" size="1" color="gray" className="lead"><H k="s4l" t={t} /></Text>
            <Text as="p"><H k="s4p1" t={t} /></Text>
            <Table.Root size="1" variant="surface">
              <Table.Header>
                <Table.Row>
                  <Table.ColumnHeaderCell>{t('thTool')}</Table.ColumnHeaderCell>
                  <Table.ColumnHeaderCell>{t('thUse')}</Table.ColumnHeaderCell>
                  <Table.ColumnHeaderCell>{t('thNote')}</Table.ColumnHeaderCell>
                </Table.Row>
              </Table.Header>
              <Table.Body>
                {kbTools.map(([name, use, k]) => (
                  <Table.Row key={name}>
                    <Table.Cell><code>{name}</code></Table.Cell>
                    <Table.Cell><code>{use}</code></Table.Cell>
                    <Table.Cell><H k={k} t={t} /></Table.Cell>
                  </Table.Row>
                ))}
              </Table.Body>
            </Table.Root>
            <Text as="p"><H k="s4p2" t={t} /></Text>
            <Text as="p"><H k="s4p3" t={t} /></Text>
            <Pre lang={lang}>{KBPY}</Pre>
          </Section>

          <Section id="lens" className="docs-section">
            <Heading size="4">{t('s5t')}</Heading>
            <Text as="p" size="1" color="gray" className="lead"><H k="s5l" t={t} /></Text>
            <Text as="p"><H k="s5p1" t={t} /></Text>
            <Heading size="3" mt="4">{t('s5h1')}</Heading>
            <Table.Root size="1" variant="surface">
              <Table.Header>
                <Table.Row>
                  <Table.ColumnHeaderCell>{t('thConc')}</Table.ColumnHeaderCell>
                  <Table.ColumnHeaderCell>{t('thMean')}</Table.ColumnHeaderCell>
                </Table.Row>
              </Table.Header>
              <Table.Body>
                {concepts.map(([badge, k]) => (
                  <Table.Row key={k}>
                    <Table.Cell>{badge}</Table.Cell>
                    <Table.Cell><H k={k} t={t} /></Table.Cell>
                  </Table.Row>
                ))}
              </Table.Body>
            </Table.Root>
          </Section>

          <Section id="cli" className="docs-section">
            <Heading size="4">{t('s6t')}</Heading>
            <Text as="p" size="1" color="gray" className="lead"><H k="s6l" t={t} /></Text>
            <Pre lang={lang}>{CLI}</Pre>
            <Text as="p"><H k="s6p1" t={t} /></Text>
          </Section>

          <Section id="faq" className="docs-section">
            <Heading size="4">{t('s7t')}</Heading>
            {['q1', 'q2', 'q3', 'q4'].map((q) => (
              <Box key={q}>
                <Heading size="3" mt="4"><H k={`${q}t`} t={t} /></Heading>
                <Text as="p"><H k={q} t={t} /></Text>
              </Box>
            ))}
          </Section>
        </main>
      </Flex>
    </Box>
  )
}
