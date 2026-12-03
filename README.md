# lens-harness

<div align="center">

<img src="lens_harness/web/favicon.svg" width="96" alt="lens-harness">

**可读的 LangGraph 风格 agent 编排内核，配一个网页工作台和一份能回放、diff、时间旅行的 trace。**

[![Python](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org)
[![License](https://img.shields.io/badge/license-MIT-green)](#license)
[![Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen)](#它能做什么)
[![Tests](https://img.shields.io/badge/tests-150%20passing-brightgreen)](#测试)
[![Design](https://img.shields.io/badge/design-DESIGN.md-blue)](DESIGN.md)

</div>

---

## 目录

- [它能做什么](#它能做什么)
- [快速开始](#快速开始)
- [三种用法，同一个内核](#三种用法同一个内核)
- [模板（14 个）](#模板14-个)
- [lens：回放与观察](#lens回放与观察)
- [LLM 支持](#llm-支持)
- [插件与自定义](#插件与自定义)
- [trace 对比](#trace-对比)
- [架构与目录](#架构与目录)
- [部署与安全](#部署与安全)
- [测试](#测试)
- [设计文档](#设计文档)

---

它想回答的问题不是「怎么把 agent 跑起来」，而是：

> 一个 agent 框架在两次 `await` 之间，到底替你做了什么决定？

`agent → tools → agent → END` 这条链路每个框架都有，但调度过程通常藏在日志、回调里。lens-harness 把这层摊开：**每一步调度都写成一个 `Event`，落进一份 JSONL trace**；浏览器端的 lens 渲染器只读这份 trace（不 import 内核），把整次运行画成人能看懂的图。

```
┌─ kernel: lens_harness/ ──────────────┐      ┌─ lens: 只读渲染 ──────┐
│ events  state  graph  runtime        │      │ web/index.html        │
│ checkpoint  llm  dsl  studio  runs   │ ───▶ │ （图 + 状态 + 时间轴） │
│        └── Emitter → EventSink ──────┘trace │                       │
└──────────────────────────────────────┘      └───────────────────────┘
```

三条设计原则（详见 [DESIGN.md](DESIGN.md)）：

1. **Trace 是唯一事实来源**：状态在哪、谁写了什么、路由为什么这样选、checkpoint 何时落盘，全部只通过事件表达，没有旁路。
2. **UI 是 trace 的纯函数**：渲染器只吃 `list[Event]`，从不 import `graph` / `runtime`。这是验收标准，不是洁癖。
3. **回放不需要重跑 LLM**：第 k 步的界面状态只是「前 k 条事件」的函数。拖进度条、单步、跳转全部零成本，只有真正点「运行」才调模型。

---

## 它能做什么

- **编排**：用 JSON spec（或 Studio 聊天命令、或拖拽 builder）声明图、通道、reducer、条件边，编译成 `StateGraph` 运行。
- **观察**：终端 `show` / 浏览器 lens 实时或回放渲染同一份 trace；两份 trace 可归一化 diff。
- **接模型**：内置 MockLLM（离线可复现）与任何 OpenAI 兼容端点；无 key 时自动回落 mock，所有模板零配置可跑。
- **扩展**：插件提供工具 / UI 小部件 / 自定义节点类型；工具与节点既可让模型自动生成代码，也可手写内联 `code`。
- **学习**：15 个模板每个对应一个 LangGraph 经典模式，从流水线到辩论到总管路由。

**零依赖**：纯 Python 标准库 + 四个单文件 HTML 页面（无构建、无 CDN、无 npm）。

---

## 快速开始

```bash
# 跑测试（内核 / 流程 / 传输 / 对比 / DSL / Studio 六套，纯标准库断言，不需要 pytest）
python3 -m tests.test_kernel
python3 -m unittest tests.test_dsl tests.test_studio

# 跑一遍示例，自动渲染 trace 到终端
python3 -m lens_harness run examples.agent:build --input '{"question":"What is 17*23?"}'
#   [trace written to traces/r_c22281d6.jsonl]

# 浏览器看这份 trace（/ = /studio 工作台，/lens = 回放页，/docs = Studio 命令文档）
python3 -m lens_harness serve traces/r_c22281d6.jsonl --port 8000
```

打开 `http://127.0.0.1:8000/`：左侧模板列表点一个 → 底部输入框直接说话（自然语言，自动落到输入通道）→ 右侧 lens 实时画出每一步。

> 命令一律用 `python3 -m lens_harness …`（Windows 上换成 `py -3.13 -m …`）。零依赖，不需要 venv。

---

## 三种用法，同一个内核

### 1. Python：`StateGraph`

```python
from lens_harness.graph import StateGraph
g = StateGraph()
g.add_channel("question", "str")
g.add_node("agent", ...)
g.set_entry("agent")
```

### 2. JSON spec（DSL）

一个 JSON 文件就是整个程序，`lens_harness/dsl.py` 把它编译成普通的 `StateGraph`，trace、checkpoint、diff 全部照旧，编排只是一个新入口，不是新内核：

```jsonc
{
  "state": {"question": "str", "answer": "str"},
  "nodes": {"agent": {"type": "llm", "system": "你是助手", "max_steps": 4}},
  "tools": {"calculator": "builtin:calculator"},
  "entry": "agent",
  "edges": {"agent": {"condition": "tool_call", "then": {"tools": "tools", "end": "__end__"}}}
}
```

| 字段 | 说明 |
|---|---|
| `state` | 通道声明：`"名字": "类型"` 或 `["类型", "reducer"]`，reducer ∈ `add / add_unique / merge_dict / overwrite` |
| `nodes` | 八种节点：`llm`（模型调用）、`tool_loop`（工具循环）、`interrupt`（人工审批点，`resume_into` 指定恢复后去向）、`python`（`fn:` 或内联 `code`）、`transform`（声明式改写）、`map`（对 `over` 列表逐项调用 `fn`，结果进 `into`）、`memory`（会话变量：`read: {通道: 变量}` 开头读、`write: {变量: 通道或模板}` 结尾写，跨次运行持久，存 `~/.lens-vars/vars.json`）、`subgraph`（嵌套另一份 spec：独立文件或内联 dict，`inputs`/`outputs` 通道映射） |
| `tools` | 工具注册表：`builtin:calculator`、`builtin:word_count`、`python:module:func`，或 `{"code": "..."}` 内联函数体 |
| `edges` | `"节点": "目标"` 静态边，或 `{"condition": "tool_call" / "python:mod:fn" / {"code":...}, "then": {key: 目标}}` 条件边；`"__end__"` 结束 |
| `entry` | 入口节点 |
| `llm` | `"spec": "mock"` 或内联脚本 `"replies": [...]` / `"script": [{...}]`，离线可复现 |

spec 问题（未知类型、边指向幽灵节点、无法导入的 `module:func`）编译期抛 `SpecError`，消息带出错 JSON 路径（如 `edges.a.then.tools: target node 'ghost' is not declared`），绝不静默降级。完整示例见 `examples/calc-agent.json`、`examples/approval-flow.json`。

### 3. Studio 聊天命令

`/studio` 的对话流里发结构化命令（或直接说人话），落到同一个 spec 上。完整命令文档在 `/docs`，常用的：

| 命令 | 干什么 |
| --- | --- |
| `init {template}` | 从模板建编排（15 个模板见下节） |
| `run {input}` | 编译 + 运行，右侧 lens 立即显示 trace |
| `add_node / remove_node / set_edge / set_entry` | 改图 |
| `merge_template {template, prefix, wire}` | 把一个模板按前缀合并进当前编排并接线 |
| `save_orchestration {name, desc}` | 保存到 `<trace_dir>/saved/`；编排可导出/导入整份 spec |
| `load_spec {spec}` | 整替换当前编排（builder「应用到编排」走的就是它） |
| `add_tool / remove_tool / list_tools` | 注册/删除自定义工具（`code:` 内联函数体） |
| `kb_docs / kb_write / kb_delete` | 管理本地知识库文档（设置 → 插件里的管理界面也走这三条） |
| `generate_tool_code {name, desc}` | 让模型写工具函数体，确认后加入 |
| `set_llm {provider, model, key, base_url}` | 配置模型厂商（支持自定义 OpenAI 兼容端点） |
| `resume {checkpoint_id, decision}` | 审批续跑（approve / reject） |

**自然输入**：输入框直接打「帮我算 17*23」，纯文本会自动落到编排里第一个未被写入的字符串通道，新手完全不用写 JSON。

**拖拽 builder**：lens 面板的「编排」按钮打开画布：节点卡拖放、点端口连线、属性面板改名称/描述/通道/set，「应用到编排」整替换 spec；空画布会在画布内直接提示。

### 模型配置与 key 持久化

设置弹窗选厂商、填 model / key，或自定义端点（base_url）；「拉取模型列表」可在线查询该厂商的可用模型并筛选。key 落盘在 `<trace_dir>/.llm-config.json`（权限 0600，**不回显**到聊天或任何状态里），服务重启自动恢复；自定义厂商的 base_url 与 key 一并保存重注册，不会出现「重启后不认识厂商」。

---

## 模板（14 个）

每个模板是一份可运行的编排，各自演示一个模式。无 key 时走 MockLLM 照样完整跑通；配了真实厂商即走真模型：

| 模板 | 一句话 | 拆开看 |
| --- | --- | --- |
| `sequential` | 一条直通流水线 | 单个 transform 节点把输入改写进输出通道，最小的图 |
| `memory_vars` | 跨次运行的记忆 | `memory` 节点把这次的输入写进会话变量、下次运行开头读回来；运行两次，第二次能看到上一次留下的值 |
| `graph_state` | 认识通道与 reducer | 结果怎么攒：`split` 写 `out`（**overwrite**：新值顶掉旧值，只留最后一次），`logit` 写 `log`（**add**：越攒越多）。运行两次就能看出区别 |
| `llm_tool_loop` | 工具循环 | agent 想算数就发 `TOOL: calculator \| 17*23`，tools 节点执行后回到 agent，直到 `FINAL:` 给出答案；`condition: tool_call` 条件边驱动 |
| `approval` | 人工审批 | `interrupt` 节点暂停整次运行等你在界面上点「批准/拒绝」，`resume_into` 决定恢复后走哪条路 |
| `supervisor` | 主管分派 | 路由节点从任务队列取下一项交给工人节点执行，队列清空才结束；一个路由函数 + 轮数上限 |
| `reflection` | 反思循环 | 写初稿 → 评审员打分 → 不合格就带着意见重写，通过或到轮数上限为止 |
| `plan_execute` | 先规划后执行 | planner 把目标拆成步骤清单，executor 每轮做一步、划掉一项 |
| `map_reduce` | fan-out / fan-in | `map` 节点对清单逐项调用处理函数，结果经 add reducer 收集，最后汇总 |
| `orchestrator_workers` | 编排套编排 | `subgraph` 节点内嵌另一份 spec 作为子编排执行，inputs/outputs 通道映射负责交接 |
| `kb_rag` | 最小 RAG | agent 先 `kb_search` 查本地知识库（JSON 文件 + 关键词检索，零依赖），拿着资料再回答 |
| `master_router` | 完整 agent 形态 | 分类节点按你的输入自动选子编排（工具循环 / 知识库 / 计划执行），以 inline subgraph 真跑分支，答案回流父编排；对话框里只需要说话 |
| `debate` | 多 agent 辩论 | 正反方都是真 LLM 节点：A 立论、B 逐点反驳，条件边交替，轮数由对话中的发言数决定 |
| `retry_loop` | 重试循环 | 同一个节点失败就重试（最多 3 次），3 次都失败走放弃分支 |
| `fallback` | 降级兜底 | 主链路失败时自动切到备用链路，保证总有输出 |

---

## lens：回放与观察

`serve` 之后访问 `/lens?studio=<run_id>`（或 Studio 右侧面板），从上到下三块内容：

| 区域 | 内容 |
| --- | --- |
| 状态条（图上方） | 光标所在步的全部通道值，紧凑芯片排列，本步变更的通道青色高亮，横向滚动、随进度条实时更新 |
| GRAPH | 从 trace 现算的图画布：访问次数角标、运行中节点的脉冲光环、活跃边流动虚线、节点上方冒出 token 气泡 |
| INSPECTOR（右侧） | `state` / `diff` / `writes` / `events` / `checkpoints` 五个标签页，退居细节查看 |

时间轴是真的时间旅行：

- **拖回去**：视图立刻变成「只重放前 N 条事件」的样子。不是撤销，是用更短的前缀重算，拖到哪都自洽。
- **播放**：教学化节拍（550ms/步，生成中的 token 流合并为一步，因为 agent 的一次生成本质上是一个事件）；手动拖动仍可逐事件细看。
- **图自由移动**：画布可拖拽平移（grab 光标）、缩放（缩放的是布局盒本身，滚动区随缩放增长，永远有余量）。
- **键盘**：`←`/`→` 单步，空格播放，`End` 跳最新。

**回放零成本**：lens 纯读 trace JSONL，不重调任何模型，看十遍和看一遍的成本一样。`--follow` 可看一段正在写入的 trace（live 模式）；刷新页面不重复事件（`seq` 稠密 + `Last-Event-ID` 续传）。

---

## LLM 支持

| 实现 | 用途 |
| --- | --- |
| `MockLLM` | 确定性假模型：script 规则 → `replies` FIFO → `default`，`chunk_size` 模拟流式。无 key 时的默认 |
| `OpenAICompatibleLLM` | 任何 OpenAI 兼容端点（OpenAI / 本地 vLLM / Ollama / DeepSeek …） |
| `RecordingLLM` | 按 prompt hash 缓存到 `llm_cache/`，便于复盘 |

spec 优先级：**函数参数 > `LENS_LLM` 环境变量 > `mock`**。写法：`mock` / `auto`（有 key 走真模型，没 key 回落 mock）/ `openai:<model>` / `<provider>:<model>`。厂商前缀与端点：

| 前缀 | 端点 |
| --- | --- |
| `openai:` | `https://api.openai.com/v1` |
| `deepseek:` | `https://api.deepseek.com/v1` |
| `moonshot:` | `https://api.moonshot.cn/v1` |
| `qwen:` | `https://dashscope.aliyuncs.com/compatible-mode/v1` |
| `zhipu:` | `https://open.bigmodel.cn/api/paas/v4` |
| `mistral:` | `https://api.mistral.ai/v1` |
| `xai:` | `https://api.x.ai/v1` |
| `openrouter:` | `https://openrouter.ai/api/v1` |
| `ollama:` | `http://127.0.0.1:11434/v1`（本地，无需 key） |

key 从 `<PROVIDER>_API_KEY` 读取，回落 `LENS_LLM_API_KEY`；自建端点用 `LENS_LLM_BASE_URL`，默认模型 `LENS_LLM_MODEL`。未知 spec 直接报错并列出全部合法前缀。

```bash
export DEEPSEEK_API_KEY=sk-...
python3 -m lens_harness run examples.agent:build --llm deepseek:deepseek-chat
```

> 注意：`examples/agent.py` 的 `build()` 不传 `--llm` 时用的是自带的 3 条 scripted replies（跑满 5 步的完整故事）；传了 `--llm` 就走 `load_llm()`。两种都对，只是跑的脚本不同。

---

## 插件与自定义

`lens_harness/plugins.py` 的注册表支持三种插件（每个目录带 `plugin.json` 清单；来源：内置 `lens_harness/plugins/`、`~/.lens-plugins/`、`$LENS_PLUGIN_PATH`，单个坏插件不拖垮启动）：

| kind | 提供什么 | 内置示例 |
| --- | --- | --- |
| `tool` | 能力工具并入工具表 | `kb`（知识库 + 派生知识图谱）、`web_search`、`clock`、`kg`（知识图谱三元组） |
| `widget` | UI 侧栏小部件 | clock |
| `node` | 自定义节点类型 | `shout`（manifest 里 `"node_types": [{"name":"shout","ref":"python:node.py:make_shout"}]`，spec 里 `"type": "shout"` 即用）、`kg`（`"type": "kg", "op": "add|query"` 读写三元组，字段可引用 `{channel}`） |

**自定义工具全链路**（Studio → 设置 → 自定义工具）：填名称 + 功能描述，点「让模型生成代码」自动写函数体，或直接手写（单参数 `arg`，返回字符串）；保存后立即可用，llm 节点的 system prompt 自动带上工具清单与调用格式。也可以在聊天里直接说「加一个工具 XX 用来 YY」。工具同样支持 spec 内联：`{"tools": {"rev": {"code": "return arg[::-1]"}}}`，语法错误编译期报 `SpecError`。

**内联代码**：`python` 节点接受 `code` 字段（以 `state`/`ctx` 为作用域，`return` patch dict，与 `fn` 互斥）；条件边接受 `"condition": {"code": "return 'b' if state.get('n') else 'end'"}`。编辑体验：所有代码编辑位（builder 的内联代码、map 代码、工具代码框、JSON 控制台）用自托管 Monaco 编辑器（`web/vendor/monaco/`，Python/JSON 语法高亮，lens-dark 主题，无 CDN；vendor 目录缺失时自动降级为普通输入框）。

**本地知识库**：一个 JSON 文件（默认 `~/.lens-kb/kb.json`，`LENS_KB_PATH` 可改）。工具五件套：`kb_write` 存文档、`kb_search` 关键词检索、`kb_graph` 输出知识图谱、`kb_list` 列出全部文档、`kb_delete <标题>` 删一篇。图谱是**派生的、不存储的**：正文里每个 `[[Target]]` 双链就是一条有向边，写文档图谱自动生长。设置 → 插件里有可视化管理界面（文档卡、写一篇、图谱预览），背后走的就是 Studio 的 `kb_docs / kb_write / kb_delete` 命令。

---

## trace 对比

两份 trace 的 `ts` / `run_id` / `checkpoint_id` / `duration_ms` 每次运行必然不同，裸 diff 永远非空、永远没信息量。`lens diff` 把这层噪音归一化掉，剩下的就是**行为差异**：

```bash
python3 -m lens_harness diff traces/run-a.jsonl traces/run-b.jsonl
# ■ identical: 36 aligned records, every behavioral field matches
# 有差异时退出码 1（GNU diff 语义，是信号不是报错）
python3 -m lens_harness serve traces/run-a.jsonl traces/run-b.jsonl   # 浏览器对比页 /compare
```

归一化规则（`lens_harness/compare.py`）：

| 字段 | 处理 | 理由 |
| --- | --- | --- |
| `ts` / `run_id` / `duration_ms` | 丢弃 | 身份与时序不是行为 |
| `checkpoint_id` / `parent_id` | 替换成 `ss<N>` 占位符 | uuid 后缀每次都变，「第 N 步的 checkpoint」是稳定位置 |
| `node_token` 事件 | 按 (superstep, node) 聚合成整段文本 | 逐 chunk 对齐只会 diff 出「切块方式」 |

验收标准是 `test_identical_runs_diff_clean`：**同一个图跑两次，diff 必须为空**。

---

## 架构与目录

```
lens_harness/
├── events.py      # 事件契约：Event、EVENT_SCHEMA、12 种事件、sink、read/follow
├── state.py       # channel、reducer（overwrite/add/add_unique/merge_dict）、patch
├── graph.py       # StateGraph 声明与编译、NodeContext、START/END
├── runtime.py     # superstep 循环（整套东西的心脏）
├── checkpoint.py  # Checkpoint / CheckpointStore，时间旅行靠它
├── dsl.py         # JSON spec → StateGraph，SpecError 带 JSON 路径
├── runs.py        # run_spec：跑一份 spec 的唯一深模块（build → Runtime → trace 落盘）
├── studio.py      # Studio 会话：33 条命令 → 改 spec → run_spec；14 模板；工具管理
├── serve.py       # SSE 推 trace；/studio、/lens、/compare、/vendor/*（Monaco）路由
├── render.py      # 终端渲染器：纯函数，只吃 list[Event]
├── compare.py     # trace 归一化 + 对齐 + diff
├── llm.py         # Mock / OpenAI 兼容 / Recording
├── plugins.py     # 插件注册表 + plugins/（kb、web_search、clock、shout）
├── cli.py         # run / show / dag / summary / checkpoints / state / watch / diff / serve
└── web/           # index.html（lens）、studio.html、compare.html、docs.html，全部单文件零依赖
                    # web/monaco.js + web/vendor/monaco/：自托管 Monaco 编辑器（python/json 语法，
                    #  内联代码与 JSON 控制台的编辑位；vendor 缺失时自动降级 textarea）
examples/          # agent.py、approval.py、studio_routers.py、JSON spec 示例
tests/             # 六套契约测试，纯标准库断言
DESIGN.md          # 设计文档（12 章 + 已知落差自查）
```

源码阅读顺序：`events.py` → `state.py` → `graph.py` → `runtime.py` → `checkpoint.py` → `render.py` → `serve.py` → `web/index.html`。前六个看机制怎么跑，后两个看同一份事件怎么变成眼睛能看到的东西。

**页面纯度**：`web/` 里的页面不 import 内核，只通过 HTTP/SSE 拿 trace。`test_serve.py` 用「在 HTML 文本里 grep 内核符号」这种最笨的办法钉住这条线。

### CLI 命令速查

| 命令 | 干什么 |
| --- | --- |
| `run <mod:attr> --input JSON` | 跑 Python 示例（或 `--graph spec.json` 跑 JSON 编排），写 trace 并渲染 |
| `show <trace>` | 渲染整份 trace（`--no-tokens/--no-state/--no-diff` 裁剪视图） |
| `dag <trace>` | 打印 checkpoint DAG |
| `summary / checkpoints / state` | 按事件类型计数 / 列 checkpoint / 某一步的完整状态 |
| `watch <trace>` | 跟随一段正在写入的 trace |
| `diff <a> <b>` | 归一化对比两份 trace |
| `serve <trace> [--follow]` | 浏览器看 trace；双 trace 启动对比页 |

---

## 部署与安全

- 默认只绑 `127.0.0.1`；绑 `0.0.0.0` 会打一行警告：**Studio 没有认证**，会写文件、执行编排引用的函数，只应在回环地址或可信网络暴露。
- 会话在进程内存里（单用户设计）；模型配置（`.llm-config.json`，0600）与已保存编排落盘，重启不丢。
- 生产部署参考：固定目录 + systemd 托管 `serve`，重启即加载落盘的模型配置。

## 测试

```bash
python3 -m tests.test_kernel                              # 30 项内核契约
python3 -m tests.test_flows                               # 9 项 interrupt/resume + LLM
python3 -m tests.test_serve                               # 31 项 SSE 传输 + 页面纯度
python3 -m tests.test_compare                             # 8 项对比契约
python3 -m unittest tests.test_dsl tests.test_studio      # 26 + 33 项 DSL / Studio 契约
python3 -m unittest tests.test_runs tests.test_plugins_mode tests.test_single_runner
                                                          # runs.py 契约 + 插件开关 + 单一 runner 回归
```

不用 pytest，全是标准库断言。测试即契约。特别推荐 `test_parallel_writes_accumulate_not_overwrite`（并行写经 reducer 累加）、`test_every_event_validates_and_seq_is_dense`（`seq` 稠密）、`test_replay_state_at_rebuilds_state_from_trace_alone`（回放不重跑）。

---

## 设计文档

完整的设计推导（事件契约、状态模型、页面纯度、与 LangGraph 的对照、明确不做的清单、已知落差自查）见 [DESIGN.md](DESIGN.md)。

## License

MIT
