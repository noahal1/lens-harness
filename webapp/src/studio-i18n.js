/* Shared bilingual strings for the studio React port. zh/en, persisted in
   localStorage `lens-lang` — same key as the other pages. */
export const I18N = {
  en: {
    noSpec: 'no spec', runs: ' runs', nodes: ' nodes',
    lensBar: 'lens — latest run', zoomIn: 'expand', zoomOut: 'back to chat',
    inputPh: 'Say your input and press Enter (advanced: paste JSON)', runBtn: '▶ Run',
    specBtn: 'view current spec JSON',
    advTitle: 'Advanced', advHint: 'edit the graph without JSON',
    advTabBuild: 'Builder', advTabJson: 'JSON console',
    advNodeOp: 'Node', advNodeType: 'Type', advEdgeOp: 'Edge',
    advApply: 'Apply to graph', advNote: 'then hit ▶ Run to see the new graph on the right',
    advFill: 'Fill in a node name or both edge endpoints',
    send: 'Send', invalid: 'not valid JSON: ',
    setTitle: 'Settings',
    tabModel: 'Model', tabTools: 'Custom tools', tabPlugins: 'Plugins', tabGeneral: 'General',
    tabModelSub: 'provider · key', tabToolsSub: 'TOOL: calls', tabPluginsSub: 'capability packs', tabGeneralSub: 'language · about',
    fcModelHead: 'Connection', fcToolsHead: 'Define a tool',
    plugHint: 'A plugin is a folder with plugin.json — capability tools, custom node types, or UI widgets. Drop it into ~/.lens-plugins/ on the server; toggling unloads its registrations.',
    kbTitle: 'Knowledge base',
    kbHint: 'Manage the local KB data here: docs live in ~/.lens-kb/kb.json. Use [[target]] wiki-links while writing — the knowledge graph grows itself.',
    kbEmpty: 'KB is empty — write the first document.',
    kgTitle: 'Knowledge graph',
    kgHint: "Manage the KG plugin's data here: triples live in ~/.lens-kg/kg.json. A fact is subject | relation | object, e.g. sun | is | star. The kg_add / kg_query nodes in an orchestration read and write the same graph.",
    kgEmpty: 'The graph is empty. Add the first fact.',
    kgAdd: 'Add fact', kgSubjPh: 'Subject', kgRelPh: 'Relation', kgObjPh: 'Object',
    cvTitle: 'Conversation variables',
    cvHint: 'Values that survive across runs: the memory node reads them at run start and writes them back at run end (Dify calls these conversation variables). Stored in ~/.lens-vars/vars.json.',
    cvEmpty: 'No variables yet — run the memory_vars template or add one manually.',
    cvAdd: 'Add variable', cvNamePh: 'Name', cvValuePh: 'Value',
    cvSaved: 'Variable saved: ', cvDeleted: 'Variable deleted: ',
    kgCount: 'facts', kgEntCount: 'entities', kgSaved: 'Written: ', kgDeleted: 'Removed: ',
    kbAdd: 'New doc', kbTitlePh: 'Title', kbTextPh: 'Text (may contain [[links]] to other docs)',
    kbSave: 'Save', kbCancel: 'Cancel', kbDel: 'Delete',
    kbDocsCount: 'docs', kbEdgesCount: 'relations', kbSaved: 'Stored: ', kbDeleted: 'Deleted: ',
    toolsTitle: 'Custom tools in this orchestration',
    toolsHint: 'The model calls a custom tool with TOOL: name | argument. Describe it and let the model write the code, or paste code yourself (one argument `arg`, return a string). Saved in this browser.',
    toolNameLbl: 'Tool name', toolDescLbl: 'What it does (desc)', toolCodeLbl: 'Python code (optional — leave empty to auto-generate)',
    toolSave: 'Save tool', toolGen: 'Generate code with model', toolListTitle: 'Saved in this orchestration',
    toolApply: 'Use', toolDel: 'Delete', toolEmpty: 'No custom tools yet.',
    toolSaved: 'Tool saved and added to the orchestration.', toolDelDone: 'Tool deleted.',
    genLangTitle: 'Language', genLangHint: 'Interface language; the choice follows you across the studio and the lens pages.',
    genAboutTitle: 'About', genAboutDesc: 'a readable, LangGraph-style orchestration kernel with a replayable trace.',
    genSession: 'Session: settings live in this server process\u2019 memory and reset on restart.',
    langBtnZh: '中文', langBtnEn: 'English',
    freeTitle: 'Free tiers — start without spending anything',
    freeHint: 'Click a card to fill in provider + model. Grab a free API key at the provider console, paste it above, save.',
    freeWhere: 'Get keys at: openrouter.ai/keys · bigmodel.cn (zhipu console) · bailian.console.aliyun.com · siliconflow.cn — ollama runs locally, no key.',
    freeOr: 'models with :free suffix, e.g. deepseek/deepseek-chat-v3:free',
    freeZhipu: 'glm-4-flash is free, no quota',
    freeQwen: 'free quota for new Bailian accounts (qwen-turbo / qwen-plus)',
    freeOllama: 'fully local and free, no key needed',
    freeSilicon: 'siliconflow.cn has free models (Qwen/Qwen2.5-7B-Instruct etc.)',
    setModelHint: 'Pick a provider, give the model id, paste the API key. Held in this server process only, never echoed back.',
    modelProv: 'Provider', setKeyLbl: 'API key', setModelLbl: 'model',
    fetchModels: '↻ Fetch list', fetchFail: 'fetch failed', fetchNone: 'no models returned',
    mpSearch: 'Search models…', mpAll: 'All', mpFree: 'Free', mpPaid: 'Paid',
    mpCount: (n, shown) => n + ' models · showing ' + shown,
    mpEmpty: 'No model matches',
    modelPh: 'model id, e.g. deepseek-chat',
    keyPh: 'API key (empty for local ollama)', saveModel: 'Save model',
    useMock: 'back to mock', savedModel: 'model saved: ',
    clearedModel: 'back to the template\u2019s built-in mock',
    clearModel: 'Use built-in mock', mockNow: 'mock (template built-in)',
    requestFailed: 'request failed: ',
    heroTitle: 'Start with a template',
    heroSteps: [
      'Click any **template** on the left — it becomes your orchestration',
      'Fill the input (empty = template default) and press ▶ Run',
      'The lens on the right replays the run live — lit nodes = executing',
    ],
    heroNote: 'Build your own afterwards: drag in Edit · just say "add a node n2 that doubles the result" · JSON commands in the Advanced panel.\n7 node types: llm · tool_loop · interrupt · python · transform · map · subgraph.',
    help: `Three ways to build your own:
Drag — after a run, open "Edit" in the lens: drag cards, wire ports, apply back
Chat — just say "add a node n2 that doubles the result"
Advanced — expand the panel under the input for JSON commands

7 node types: llm (model call) · tool_loop (tool loop) · interrupt (human approval)
· python (custom function) · transform (template rewrite) · map (per-item list) · subgraph (nested spec)`,
    sbTemplates: 'Templates', sbRuns: 'Runs', sbMy: 'My orchestrations', sbNew: 'New graph',
    sbSettings: 'Settings', docs: 'Docs',
    defaultOrch: 'default orchestration',
    promptName: 'Name this orchestration:', promptDesc: 'Short description (optional):',
    noOrchYet: 'No orchestration yet', invalidJson: 'Invalid JSON',
    chooseOrch: 'Choose agent orchestration',
    exportOrch: 'Export current orchestration', importOrch: 'Import orchestration JSON…',
    customProv: 'Custom provider…', baseUrlPh: 'OpenAI-compatible base_url, e.g. https://api.siliconflow.cn/v1',
    baseUrlRequired: 'base_url required',
    filled: (p, m) => '✓ filled ' + p + ' + ' + m + ': paste your key and save',
    fetchFirst: 'Fetch the list first',
    hideLens: 'hide', showLens: 'show lens', hideLensTitle: 'Hide the lens pane',
    lensClose: 'hide',
  },
  zh: {
    noSpec: '未创建', runs: ' 次运行', nodes: ' 节点',
    lensBar: 'lens — 最近一次运行', zoomIn: '放大到全屏', zoomOut: '回到对话',
    inputPh: '说出你的输入，直接运行（高级：也可粘贴 JSON）', runBtn: '▶ 运行',
    specBtn: '看当前编排 JSON',
    advTitle: '高级模式', advHint: '不用写 JSON 也能改编排',
    advTabBuild: '构建', advTabJson: 'JSON 控制台',
    advNodeOp: '节点', advNodeType: '类型', advEdgeOp: '边',
    advApply: '应用到编排', advNote: '改完点「▶ 运行」重跑即可在右侧看到新图',
    advFill: '先填节点名或边的两端',
    send: '发送', invalid: '不是合法 JSON：',
    setTitle: '设置',
    tabModel: '模型', tabTools: '自定义工具', tabPlugins: '插件', tabGeneral: '通用',
    tabModelSub: '厂商 · 密钥', tabToolsSub: 'TOOL: 调用', tabPluginsSub: '能力包', tabGeneralSub: '语言 · 关于',
    fcModelHead: '连接配置', fcToolsHead: '定义一个工具',
    plugHint: '插件是一个带 plugin.json 的文件夹，里面可以放工具、自定义节点类型或侧栏挂件。放到服务器的 ~/.lens-plugins/ 即生效；停用会卸载它的全部注册。',
    kbTitle: '知识库',
    kbHint: '本地知识库的数据就在这里管：文档存 ~/.lens-kb/kb.json，写文档时用 [[目标]] 双链，知识图谱自动生长。agent 编排里也能让模型调 kb_search / kb_write。',
    kbEmpty: '知识库还是空的。写下第一篇文档吧。',
    kgTitle: '知识图谱',
    kgHint: '知识图谱插件的数据在这里管：三元组存 ~/.lens-kg/kg.json。一条事实 = 主体 | 关系 | 客体，例如 太阳 | 是 | 恒星。编排里的 kg_add / kg_query 节点读写的是同一份图谱。',
    kgEmpty: '图谱还是空的，写入第一条事实吧。',
    kgAdd: '写一条', kgSubjPh: '主体', kgRelPh: '关系', kgObjPh: '客体',
    cvTitle: '会话变量',
    cvHint: '跨次运行一直存在的值：memory 节点在运行开头读、运行结尾写（Dify 里叫会话变量）。存在 ~/.lens-vars/vars.json。',
    cvEmpty: '还没有变量——跑一次 memory_vars 模板，或手动加一条。',
    cvAdd: '加一个变量', cvNamePh: '变量名', cvValuePh: '值',
    cvSaved: '变量已保存：', cvDeleted: '变量已删除：',
    kgCount: '条事实', kgEntCount: '个实体', kgSaved: '已写入图谱：', kgDeleted: '已删除：',
    kbAdd: '写一篇', kbTitlePh: '标题', kbTextPh: '正文（可含 [[链接]] 连到别的文档）',
    kbSave: '存入', kbCancel: '取消', kbDel: '删除',
    kbDocsCount: '篇文档', kbEdgesCount: '条关系', kbSaved: '已存入知识库：', kbDeleted: '已删除：',
    toolsHint: '模型用 TOOL: 工具名 | 参数 来调用自定义工具。写一句描述让模型帮你生成代码，或自己贴 Python（参数 arg，返回字符串）。保存在这台浏览器里，刷新不丢。',
    toolNameLbl: '工具名', toolDescLbl: '这个工具做什么（描述）', toolCodeLbl: 'Python 代码（可留空，让模型自动生成）',
    toolSave: '保存工具', toolGen: '让模型生成代码', toolListTitle: '当前编排里的工具',
    toolApply: '使用', toolDel: '删除', toolEmpty: '还没有自定义工具。',
    toolSaved: '工具已保存并加入编排。', toolDelDone: '已删除。',
    genLangTitle: '界面语言', genLangHint: '界面语言选择会同步到 lens 页（共用同一个偏好）。',
    genAboutTitle: '关于', genAboutDesc: '一个可读的、LangGraph 风格的编排内核，配一份能被回放的 trace。',
    genSession: '会话说明：配置只保存在服务进程内存中，服务重启即清空。',
    langBtnZh: '中文', langBtnEn: 'English',
    freeTitle: '免费渠道：不花钱也能把模型跑起来',
    freeHint: '点一张卡片自动填好厂商和模型名；去对应平台注册个免费 API key，粘到上面保存即可。',
    freeWhere: 'key 在这里领：openrouter.ai/keys · bigmodel.cn（智谱开放平台）· bailian.console.aliyun.com（百炼）· siliconflow.cn。ollama 本地跑，无需 key。',
    freeOr: '带 :free 后缀的模型，如 deepseek/deepseek-chat-v3:free',
    freeZhipu: 'glm-4-flash 免费、不限量',
    freeQwen: '百炼新账号有免费额度（qwen-turbo / qwen-plus）',
    freeOllama: '完全本地免费，无需 key',
    freeSilicon: 'siliconflow.cn 有免费模型（Qwen/Qwen2.5-7B-Instruct 等）',
    setModelHint: '选择厂商、填模型名、粘贴 API key。只保存在服务进程内存中，不会回显。',
    modelProv: '厂商', setKeyLbl: 'API key', setModelLbl: '模型',
    fetchModels: '↻ 拉取列表', fetchFail: '拉取失败', fetchNone: '厂商没有返回模型',
    mpSearch: '搜索模型名…', mpAll: '全部', mpFree: '免费', mpPaid: '付费',
    mpCount: (n, shown) => '共 ' + n + ' 个模型 · 显示 ' + shown + ' 个',
    mpEmpty: '没有匹配的模型',
    modelPh: '模型名，如 deepseek-chat',
    keyPh: 'API key（本地 ollama 留空）', saveModel: '保存模型',
    useMock: '用回 mock', savedModel: '模型已切换：',
    clearedModel: '已切回模板内置 mock 模型',
    clearModel: '用回内置 mock', mockNow: 'mock（模板内置）',
    requestFailed: '请求失败：',
    heroTitle: '从一个模板开始',
    heroSteps: [
      '点左侧任一**模板**，它就是你的编排',
      '填输入（留空用模板默认值），按「▶ 运行」',
      '右侧 lens 实时播放这次执行。节点亮起 = 正在执行',
    ],
    heroNote: '之后想自己搭：拖拽「编排」· 直接说「加一个节点 n2，把结果翻倍」· 高级面板写 JSON 命令。\n节点类型 7 种：llm · tool_loop · interrupt · python · transform · map · subgraph.',
    help: `自己搭编排有三种方式：
拖拽 — 运行后在右侧 lens 点「编排」，拖卡片、连线，点「应用到编排」
对话 — 直接说「加一个节点 n2，把结果翻倍」
高级 — 展开输入框下的「高级」面板写 JSON 命令

节点类型 7 种：llm（模型调用）· tool_loop（工具循环）· interrupt（人工审批）
· python（自定义函数）· transform（模板改写）· map（逐项处理列表）· subgraph（嵌套子编排）`,
    sbTemplates: '模板', sbRuns: '运行记录', sbMy: '我的编排', sbNew: '新编排',
    sbSettings: '设置', docs: '文档',
    defaultOrch: '默认编排',
    promptName: '给这个编排起个名字（中文/字母/数字）：', promptDesc: '一句话描述（可选）：',
    noOrchYet: '还没有编排', invalidJson: '不是合法 JSON',
    chooseOrch: '选择 agent 编排',
    exportOrch: '导出当前编排 JSON', importOrch: '导入编排 JSON…',
    customProv: '自定义厂商…', baseUrlPh: '自定义 OpenAI 兼容 base_url，如 https://api.siliconflow.cn/v1',
    baseUrlRequired: '请填写自定义厂商的 base_url',
    filled: (p, m) => '✓ 已填 ' + p + ' + ' + m + '：粘贴 key 后点保存',
    fetchFirst: '先拉取模型列表',
    hideLens: '收起', showLens: '显示图', hideLensTitle: '收起图面板，专注对话',
    lensClose: '收起',
  },
}

export function curLang() {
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

export function esc(x) {
  const d = document.createElement('div')
  d.textContent = x == null ? '' : String(x)
  return d.innerHTML
}

/* message text renderer: **bold** + fenced ``` blocks become <pre> */
export function renderMsgText(text) {
  const escaped = String(text)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
  return escaped.split(/```[a-z]*\n?/).map((p, i) =>
    p ? (i % 2 === 1 ? { pre: p.replace(/\n$/, '') } : { html: p }) : null,
  ).filter(Boolean)
}
