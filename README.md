# lens-harness

<div align="center">

<img src="lens_harness/web/favicon.svg" width="96" alt="lens-harness">

**可读的 LangGraph 风格 agent 编排内核，配一个网页工作台和一份能回放、分叉、diff、批量回归的 trace。**

[![Python](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org)
[![License](https://img.shields.io/badge/license-MIT-green)](#license)
[![Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen)](#它能做什么)
[![Tests](https://img.shields.io/badge/tests-170%20passing-brightgreen)](#测试)
[![Docker](https://img.shields.io/badge/docker-compose%20ready-2496ED)](#docker-编排部署)
[![Design](https://img.shields.io/badge/design-DESIGN.md-blue)](DESIGN.md)

</div>

---

## 目录

- [它能做什么](#它能做什么)
- [快速开始](#快速开始)
- [三种用法，同一个内核](#三种用法同一个内核)
- [模板（14 个）](#模板14-个)
- [lens：回放、时间旅行分叉与 LLM 透视](#lens回放时间旅行分叉与-llm-透视)
- [trace 对比与批量回归（Eval）](#trace-对比与批量回归eval)
- [LLM 支持与原生 Tool Calling](#llm-支持与原生-tool-calling)
- [插件与自定义](#插件与自定义)
- [架构与目录](#架构与目录)
- [Docker 编排部署](#docker-编排部署)
- [部署与安全](#部署与安全)
- [测试](#测试)
- [设计文档](#设计文档)

---

它想回答的问题不是「怎么把 agent 跑起来」，而是：

> 一个 agent 框架在两次 `await` 之间，到底替你做了什么决定？

`agent → tools → agent → END` 这条链路每个框架都有，但调度过程通常藏在日志、回调里。lens-harness 把这层摊开：**每一步调度都写成一个 `Event`，落进一份 JSONL trace**；浏览器端的 lens 渲染器只读这份 trace（不 import 内核），把整次运行画成人能看懂的图。

```
┌─ kernel: lens_harness/ ──────────────────────┐      ┌─ lens: 只读渲染 ──────┐
│ events  state  graph  runtime  checkpoint    │      │ web/index.html        │
│ llm  dsl  runs  studio  compare  eval        │ ───▶ │ （图 + 状态 + 时间轴） │
│           └── Emitter → EventSink ───────────┘trace │                       │
└──────────────────────────────────────────────┘      └───────────────────────┘
```

三条设计原则（详见 [DESIGN.md](DESIGN.md)）：

1. **Trace 是唯一事实来源**：状态在哪、谁写了什么、路由为什么这样选、模型发了什么 Prompt、checkpoint 何时落盘，全部只通过事件表达，没有旁路。
2. **UI 是 trace 的纯函数**：渲染器只吃 `list[Event]`，从不 import `graph` / `runtime`。这是验收标准，不是洁癖。
3. **回放不需要重跑 LLM**：第 k 步的界面状态只是「前 k 条事件」的函数。拖进度条、单步、跳转全部零成本，只有真正点「运行」或「分叉」才调模型。

---

## 它能做什么

- **编排**：用 Python `StateGraph`、JSON spec、Studio 对话命令，或带实时校验与自动排版的拖拽画布编辑器声明图、通道、reducer、条件边与记忆节点。
- **观察与透视**：终端 `show` / 浏览器 `/lens` 实时或回放渲染同一份 trace；展示每个 LLM 节点的来源徽章（`real` / `cached` / `mock`）、完整发送 Prompt、token 用量、结构化工具调用与耗时瀑布。
- **时间旅行分叉（Fork）**：从任意非终态历史 checkpoint 注入通道补丁长出新分支 trace，不覆写原运行，跑完一键与原 Run 归一化对比。
- **动态对比与批量回归（Eval）**：`/compare` 支持下拉选择任意两份 Studio 运行做归一化行为 diff 并定位**首次分叉点**；CLI `eval` 与 Studio 回归抽屉支持批量跑用例并断言状态、路径、输出与基线一致性。
- **接模型**：内置确定性 `MockLLM`、`RecordingLLM` 缓存与任何 OpenAI 兼容端点；支持 `tool_mode: "text" | "native"`（文本协议与原生 OpenAI `tools` / `tool_calls` 双模）。
- **扩展**：插件提供工具 / UI 小部件 / 自定义节点类型（内置 `kb`、`kg`、`web_search`、`clock`、`shout`）；工具与节点既可让模型自动生成代码，也可手写内联 `code`。
- **学习**：15 个可运行模板，每个对应一种经典 agent 编排模式，无 key 时零配置可跑。

**Python 内核零第三方依赖**：纯 Python 3.12+ 标准库 + 预构建的 Studio / Docs 前端（`webapp/dist/`）、独立概览页（`site/`）与零外链单文件 Lens / Compare 页面。

---

## 快速开始

### 本地直接运行（Python 3.12+，无需 pip / venv）

```bash
# 跑核心与回归测试（纯标准库断言，不需要 pytest）
python3 -m tests.test_kernel
python3 -m unittest tests.test_dsl tests.test_studio

# 跑一遍示例，自动渲染 trace 到终端
python3 -m lens_harness run examples.agent:build --input '{"question":"What is 17*23?"}'
#   [trace written to traces/r_c22281d6.jsonl]

# 启动浏览器工作台
python3 -m lens_harness serve traces/r_c22281d6.jsonl --port 8000
```

> Windows 上将 `python3` 换成 `py -3.13`。

### Windows 桌面应用（Electron，免安装 Python/Node）

`desktop/` 把内核、Studio / Docs 页面、概览页、演示 trace 和一个嵌入式
Python 一起打成可双击运行的桌面应用（一个普通文件夹，非安装器）：

```bash
cd desktop
npm install --ignore-scripts
npm run setup      # 下载 Electron 38 与嵌入式 Python 到 desktop/.cache/
npm run dist       # 生成 desktop/dist/lens-harness-win32-x64/
```

产物 `desktop/dist/lens-harness-win32-x64/lens-harness.exe` 启动后会自动拉起本地
内核（随机回环端口）、打开 Studio 窗口，数据与日志放在
`%APPDATA%/lens-harness-desktop/`（`data/` 与 `logs/`），不写安装目录。
沙箱/无界面环境可用 `--self-test --self-test-out <file>` 做无窗口自检。
细节见 [desktop/README.md](desktop/README.md)。

### Docker Compose 一键启动

```bash
cp .env.example .env
docker compose up -d --build
```

启动后即可访问全部 5 个统一深色界面的页面：

| 路由 | 用途 |
| --- | --- |
| `http://127.0.0.1:8000/`（`/studio`） | Studio 对话编排工作台（模板库、运行记录、批量回归 Eval、内嵌 Lens） |
| `http://127.0.0.1:8000/overview/` | 产品概览与架构展示页（`site/index.html`） |
| `http://127.0.0.1:8000/lens` | Lens 独立追踪器与拖拽画布编辑器（`/lens?studio=builder`） |
| `http://127.0.0.1:8000/compare` | 动态 Trace 归一化对比页（支持 `?a=<run_id>&b=<run_id>` 与首次分叉定位） |
| `http://127.0.0.1:8000/docs` | Studio 命令与节点参考文档 |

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

一个 JSON 文件就是整个程序，`lens_harness/dsl.py` 把它编译成普通的 `StateGraph`，trace、checkpoint、fork、diff、eval 全部照旧：

```jsonc
{
  "state": {"question": "str", "answer": "str", "messages": ["list[dict]", "add"], "steps": ["int", "overwrite"]},
  "nodes": {
    "agent": {"type": "llm", "tool_mode": "native", "system": "你是助手", "max_steps": 4},
    "tools": {"type": "tool_loop"}
  },
  "tools": {"calculator": "builtin:calculator"},
  "entry": "agent",
  "edges": {
    "agent": {"condition": "tool_call", "then": {"tools": "tools", "end": "__end__"}},
    "tools": "agent"
  }
}
```

| 字段 | 说明 |
| --- | --- |
| `state` | 通道声明：`"名字": "类型"` 或 `["类型", "reducer"]`，reducer ∈ `add / add_unique / merge_dict / overwrite` |
| `nodes` | 八种内置节点 + 插件节点：`llm`（支持 `tool_mode: "text" \| "native"`）、`tool_loop`（工具循环）、`interrupt`（人工审批点，`resume_into` 指定恢复去向）、`python`（`fn:` 或内联 `code`）、`transform`（声明式模板改写）、`map`（对 `over` 列表逐项调用 `fn`/`code`，结果进 `into`）、`memory`（跨次运行会话变量：`read` 开头读、`write` 结尾写，存 `LENS_VARS_PATH` 默认 `~/.lens-vars/vars.json`）、`subgraph`（嵌套另一份 spec，`inputs`/`outputs` 通道映射），以及插件节点如 `kg` |
| `tools` | 工具注册表：`builtin:calculator`、`builtin:word_count`、`python:module:func`，或 `{"code": "..."}` 内联函数体 |
| `edges` | `"节点": "目标"`（或目标列表）静态边，或 `{"condition": "tool_call" / "python:mod:fn" / {"code":...}, "then": {key: 目标}}` 条件边；`"__end__"` 结束 |
| `entry` | 入口节点 |
| `llm` | `"spec": "mock"` 或内联脚本 `"replies": [...]` / `"script": [{...}]`，离线可复现 |

spec 问题（未知类型、非法 `tool_mode`、边指向幽灵节点、无法导入的 `module:func`）编译期抛 `SpecError`，消息带出错 JSON 路径（如 `edges.a.then.tools: target node 'ghost' is not declared`），绝不静默降级。完整示例见 `examples/calc-agent.json`、`examples/approval-flow.json`。

### 3. Studio 聊天命令与画布编辑器

`/studio` 的对话流里发结构化命令（或直接说人话），落到同一个 spec 上。完整命令文档在 `/docs`，常用的：

| 命令 | 干什么 |
| --- | --- |
| `init {template}` | 从模板建编排（15 个模板见下节） |
| `run {input}` | 编译 + 运行，右侧 Lens 立即显示 trace |
| `resume {checkpoint_id, decision}` | 审批续跑（`approve` / `reject`） |
| `fork {checkpoint_id, patch?, next_nodes?}` | 从任意历史 checkpoint 注入补丁分叉出新分支 trace，不覆写原运行 |
| `eval {cases}` | 批量运行回归用例并校验 5 类 trace 断言 |
| `validate_spec {spec}` | 只读编译校验当前编排，定位 `SpecError` 对应的出错节点 |
| `add_node / set_node / remove_node / set_edge / set_entry` | 改图 |
| `merge_template {template, prefix, wire}` | 把一个模板按前缀合并进当前编排并接线 |
| `save_orchestration {name, desc}` | 保存到 `<trace_dir>/saved/`；支持导出/导入整份 spec |
| `load_spec {spec}` | 整替换当前编排（画布「应用到编排」走的就是它） |
| `add_tool / remove_tool / list_tools / generate_tool_code` | 注册、管理或让模型生成自定义工具代码 |
| `kb_docs / kb_write / kb_search / kb_import / kb_delete` | 管理本地知识库文档、BM25 检索与 Markdown 导入 |
| `kg_triples / kg_add / kg_delete` | 管理本地知识图谱三元组 |
| `portfolio_status / portfolio_trade / portfolio_reset` | 查看与管理 `stock-investor` 本地模拟投资组合 |
| `vars / var_set / var_delete` | 管理跨次运行的 `memory` 会话变量 |
| `set_llm {provider, model, key, base_url}` | 配置模型厂商（支持自定义 OpenAI 兼容端点） |

**自然输入**：输入框直接打「帮我算 17*23」，纯文本自动落到第一个未被写入的字符串通道，不用手写 JSON。

**拖拽画布编辑器（Builder）**：点击 Lens 面板的「编排」或侧栏「直接编辑」打开画布，与 Lens 流程图共用同一套对称 DAG 布局引擎（打开自动适配全图，支持滚轮缩放与空白处拖拽平移），手工拖拽的节点位置随 `spec._layout` 持久化并与 Lens 流程图 1:1 同步；支持 9 种内置与插件节点卡片、端口拖拽连线、**`自动排版`**（一键重置对称布局）、**`校验`**（联动 `validate_spec` 标红出错节点）、**`导入` / `导出`** `.json` 文件，以及 `llm` 节点的 `tool_mode`（`text` / `native`）切换。

### 模型配置与 key 持久化

设置弹窗选厂商、填 model / key，或自定义端点（`base_url`）；「拉取模型列表」可在线查询可用模型并筛选。key 落盘在 `<trace_dir>/.llm-config.json`（权限 `0600`，**不回显**到聊天或任何 trace 状态里），重启自动恢复。

---

## 模板（14 个）

每个模板是一份可运行的编排，各自演示一个经典模式。无 key 时走 `MockLLM` 完整跑通；配了真实厂商即走真模型：

| 模板 | 一句话 | 拆开看 |
| --- | --- | --- |
| `sequential` | 一条直通流水线 | 单个 transform 节点把输入改写进输出通道，最小的图 |
| `memory_vars` | 跨次运行的记忆 | `memory` 节点把本次输入写进会话变量、下次运行开头读回；连跑两次可观察跨运行持久化 |
| `llm_tool_loop` | 工具循环 | agent 发起工具调用 → tools 执行后回到 agent → 给出最终答案；`condition: tool_call` 驱动 |
| `approval` | 人工审批 | `interrupt` 节点暂停运行等待「批准 / 拒绝」，`resume_into` 决定恢复后的分支 |
| `supervisor` | 主管分派 | 路由节点从任务队列取下一项交给工人节点执行，队列清空结束 |
| `reflection` | 反思循环 | 写初稿 → 评审员打分 → 不合格带着意见重写，通过或达上限为止 |
| `plan_execute` | 先规划后执行 | planner 拆解步骤清单，executor 每轮执行一步并划掉一项 |
| `map_reduce` | fan-out / fan-in | `map` 节点对清单逐项处理，结果经 `add` reducer 收集后汇总 |
| `orchestrator_workers` | 编排套编排 | `subgraph` 节点内嵌另一份 spec 作为子编排执行，`inputs`/`outputs` 负责交接 |
| `kb_rag` | 最小 RAG | agent 先 `kb_search` 查本地知识库（零依赖 JSON + 关键词检索），再基于资料回答 |
| `master_router` | 完整 agent 形态 | 分类节点按输入自动路由到子编排（工具循环 / 知识库 / 计划执行），结果回流父编排 |
| `debate` | 多 agent 辩论 | 正反方真 LLM 节点交替立论与反驳，条件边控制轮数 |
| `retry_loop` | 重试循环 | 节点失败自动重试（最多 3 次），耗尽走放弃分支 |
| `fallback` | 降级兜底 | 主链路失败自动切到备用链路，保证有输出 |
| `stock_invest_desk` *(插件)* | AI 投资决策台 | 融合 AI Hedge Fund × TradingAgents：4 席位分析师并行研判 → 多空研究员并行辩论 → 风控官 ATR 仓位/止损测算 → 组合经理签发操作指南 → 人工审批模拟下单 |
| `stock_screener` *(插件)* | 多因子智能选股 | 支持 A 股 / 美股高股息、低估值、成长、动量、质量与均衡筛选，Top 3 多空复核并输出配置指南 |

---

## lens：回放、时间旅行分叉与 LLM 透视

访问 `/lens?studio=<run_id>`（或 Studio 右侧面板），由事件前缀纯函数 `derive(events, upto)` 驱动：

| 区域 | 内容 |
| --- | --- |
| 状态条（图上方） | 光标所在步的全部通道值，本步变更的通道高亮，随进度条实时更新 |
| GRAPH 画布 | 从 trace 现算的 DAG 图：访问次数角标、运行中脉冲环、活跃边流动虚线、节点卡片直出 **`real / cached / mock · 耗时`** 标记 |
| INSPECTOR（右侧） | `state`（含结构化 `tool_calls → result` 气泡）/ `diff`（含 `resume_payload` 与 `fork_patch`）/ `writes`（含路由决策、**LLM 完整发送 Prompt 折叠区**、token 用量与**执行耗时瀑布**）/ `events`（支持搜索与隐藏 token）/ `checkpoints`（**DAG 分支树** + 内联 JSON 补丁 **「分叉 ↗」**） |

- **时间旅行回放**：拖动或 `←`/`→` 单步、空格播放、`l` 追尾；前缀重算零 LLM 成本。
- **时间旅行分叉（Fork）**：在 `checkpoints` 面板点击任意非终态检查点的「分叉 ↗」，可填入可选通道补丁 JSON（如 `{"answer": "..."}`），Studio 立即长出一条独立分支 trace 并在对话流给出「与原 Run 对比差异」快捷按钮。
- **实时跟随**：`--follow` 边写边看，刷新通过 `seq` + `Last-Event-ID` 无重无漏续传。

---

## trace 对比与批量回归（Eval）

### 1. 归一化 Trace 对比（CLI + 动态网页 `/compare`）

两份 trace 的 `ts` / `run_id` / `checkpoint_id` / `duration_ms` 每次运行必然不同，`lens_harness/compare.py` 将这层噪音归一化掉，只保留**行为差异**，并计算 **`first_divergence()`** 定位最早分叉点：

```bash
# CLI 对比（无差异退出码 0，有差异退出码 1）
python3 -m lens_harness diff traces/run-a.jsonl traces/run-b.jsonl

# 浏览器对比页：支持启动时指定两份 trace，或直接在网页选择任意两条 Studio 运行
python3 -m lens_harness serve traces/run-a.jsonl traces/run-b.jsonl
# 动态 URL：http://127.0.0.1:8000/compare?a=<run_id_a>&b=<run_id_b>
```

| 字段 | 归一化处理 | 理由 |
| --- | --- | --- |
| `ts` / `run_id` / `duration_ms` | 丢弃 | 身份与时序不是行为 |
| `checkpoint_id` / `parent_id` | 替换为 `ss<N>` 占位符 | 剥离随机 uuid 后缀，保留结构位置 |
| `node_token` 事件 | 按 `(superstep, node)` 聚合成整段文本 | 避免 diff 出流式切块粒度 |

### 2. 批量回归测试集（Eval）

编写一个用例 JSON 文件（数组或 `{"cases": [...]}`），通过 CLI 或 Studio 顶栏「回归 / Eval」抽屉一键批量回归：

```json
[
  {
    "name": "calc 17*23",
    "input": {"question": "What is 17*23?"},
    "expect": {
      "status": "complete",
      "route_includes": ["agent", "tools"],
      "final_contains": "391",
      "max_supersteps": 6,
      "baseline_trace": "traces/r_70b323a6.jsonl"
    }
  }
]
```

```bash
python3 -m lens_harness eval examples/calc-agent.json cases.json --trace-dir traces
# 全部通过退出码 0，任一断言失败退出码 1（可直接接入 CI）
```

---

## LLM 支持与原生 Tool Calling

| 实现 | 用途 |
| --- | --- |
| `MockLLM` | 确定性离线假模型：`script` 规则 → `replies` FIFO → `default`，支持流式模拟与原生 `tool_calls` 解析 |
| `OpenAICompatibleLLM` | 任何 OpenAI 兼容 `/chat/completions` 端点，支持标准 `tools` / `tool_calls` 与 `usage` 统计 |
| `RecordingLLM` | 按 `(model, messages, tools)` hash 缓存到 `llm_cache/`（保留 `tool_calls`），零成本复盘真实模型输出 |

spec 优先级：**函数参数 > `LENS_LLM` 环境变量 > `mock`**。内置前缀：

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

key 从 `<PROVIDER>_API_KEY` 读取，回落 `LENS_LLM_API_KEY` / `OPENAI_API_KEY`；自建端点用 `LENS_LLM_BASE_URL` + `LENS_LLM_MODEL`。

**双模工具调用（`tool_mode`）**：
- `"tool_mode": "text"`（默认）：在 system prompt 注入工具列表，解析回复中的 `TOOL: 工具名 | 参数`。
- `"tool_mode": "native"`：将注册工具自动编译为 OpenAI 标准 `function` schema 传入 `tools`，解析结构化 `tool_calls` 并回写带 `tool_call_id` 的 `tool` 消息，同时在 Lens 里结构化展示调用与结果。

---

## 插件与自定义（DSH 能力包架构）

`lens_harness/plugins.py` 参考 **DeepSeek Harness（DSH）** 插件模型实现零依赖能力包体系：

- **4 路插件发现**：随库内置 `lens_harness/plugins/`、用户目录 `~/.lens-plugins/`、`$LENS_PLUGIN_PATH`，以及标准 Python 包的 `importlib.metadata.entry_points(group="lens_harness.plugins")`；支持目录、`pip` 包和 `.lenspkg`（含 SHA-256 清单与 Zip-Slip 校验的 zip 包）三种分发形态。
- **统一可逆 Effect 账本 + `PluginContext`**：既支持 `plugin.json` 声明式注册（`tools` / `node_types` / `templates` / `commands` / `hooks` / `ui` / `config_schema`），也支持命令式入口 `entry: "python:mod.py:setup"` 接收 `PluginContext`；每条注册都记入可逆 `Effect`，停用/卸载按 LIFO 逆序回滚，半途激活失败自动事务回滚。
- **依赖图保护**：`inject` 两阶段拓扑激活；停用或卸载被其他活跃插件依赖的能力时默认拒绝并提示依赖方（传 `cascade=True` / `--cascade` 才级联停用）。
- **完全解耦的插件命令**：`local-kb`（`kb_*`）、`knowledge-graph`（`kg_*`）、`stock-investor`（`portfolio_*`）均通过 `commands` 自行注册 Studio RPC 命令，停用即卸载。
- **DSH CLI 与 Studio 管理**：命令行 `python3 -m lens_harness plugin list | inspect | enable | disable | pack | install | uninstall | doctor`，或在 Studio「设置 → 插件」直接上传 `.lenspkg`/`.zip` 安装、重扫、体检、查看 Effect 账本与卸载用户插件。

| kind | 提供什么 | 内置示例 |
| --- | --- | --- |
| `capability` | 能力工具、自定义节点与工作流模板（`templates`） | `stock-investor`（AI 选股与投研决策台）、`kb`（本地知识库 + 双链图谱）、`kg`（三元组知识图谱）、`web_search`、`clock` |
| `ui` | UI 侧栏小部件 | `clock` |
| `node` | 自定义节点类型 | `shout`、`kg`（`op: "add" \| "query"`）、`stock_agent` |

- **AI 股票投研插件（`stock-investor`）**：零外部依赖，参考 AI Hedge Fund 与 TradingAgents 架构，提供 `stock_quote` / `stock_technicals` / `stock_fundamentals` / `stock_screen` / `stock_plan` / `portfolio_show` / `portfolio_trade` 7 个工具、`stock_agent` 节点以及 `stock_invest_desk` / `stock_screener` 两大模板。联网时自动抓取 A 股（腾讯/东方财富）与美股（Yahoo Finance）行情，离线或设置 `LENS_STOCK_OFFLINE=1` 时平滑降级至内置离线研究快照并显式标注数据源；模拟持仓存 `LENS_STOCK_PORTFOLIO_PATH`（默认 `~/.lens-stock/portfolio.json`，Docker 中挂载至 `/data/stock/portfolio.json`），可在 Studio 设置 → 插件面板实时查看持仓与浮盈亏（仅供量化研究与模拟演练，非投资建议）。
- **自定义工具与内联代码**：Studio 设置里可填写描述让模型自动生成工具函数体，或直接在 Monaco 编辑器（自托管于 `lens_harness/web/vendor/monaco/`，无 CDN，缺失时自动降级 textarea）手写 Python / JSON。
- **本地知识库 & 图谱**：`kb` 存 `LENS_KB_PATH`（默认 `~/.lens-kb/kb.json`，原子写盘 + 线程锁），支持中英文 BM25 分块检索、`kb_read` 全文与反链读取、`#tag` 标签过滤、`.md/.txt` 批量导入（可选按 `##` 拆篇）以及 `[[Target]]` 派生双链图谱与悬空链接一键补写；`kg` 存 `LENS_KG_PATH`（默认 `~/.lens-kg/kg.json`）；均在 Studio 设置里提供可视化管理界面。

---

## 架构与目录

```
lens-harness/
├── Dockerfile                 # python:3.13-slim 零依赖运行时镜像（非 root + /api/health 探针）
├── docker-compose.yml         # 一键编排（主服务 lens + 可选 ollama / webapp-build profile）
├── docker/entrypoint.sh       # 支持默认 serve 与 run/eval/diff/show 等全部 CLI 子命令
├── .env.example               # 端口、绑定地址、默认 trace 与模型 key 配置模板
├── lens_harness/
│   ├── events.py              # 事件契约：Event、EVENT_SCHEMA（12 种）、Emitter、TraceRotation
│   ├── state.py               # channel、4 个内置 reducer、patch 与确定性 diff
│   ├── graph.py               # StateGraph、NodeContext（含 meta）、compile() 校验
│   ├── runtime.py             # BSP superstep 循环：invoke / resume / fork + llm_meta 上报
│   ├── checkpoint.py          # 扁平 JSON CheckpointStore + DAG 查询
│   ├── dsl.py                 # JSON spec 编译、tool_mode 双模、memory 节点、SpecError
│   ├── runs.py                # run_spec / resume_spec / fork_spec 唯一执行入口
│   ├── eval.py                # 批量回归引擎与 5 类 trace 断言
│   ├── compare.py             # trace 归一化、对齐、diff 与 first_divergence()
│   ├── studio.py              # Studio 会话命令（含 fork / eval / validate_spec）与 15 模板
│   ├── serve.py               # SSE /events、/studio、/overview/、/lens、/compare、/api/diff
│   ├── render.py              # 终端纯函数渲染器
│   ├── llm.py                 # MockLLM / RecordingLLM / OpenAICompatibleLLM（含 native tool_calls）
│   ├── plugins.py             # 插件注册表（支持工具/节点/模板/Hook）+ plugins/（stock_investor、kb、kg、web_search、clock、shout）
│   ├── cli.py                 # run / show / dag / summary / checkpoints / state / watch / diff / eval / serve
│   └── web/                   # index.html（Lens + Builder）、compare.html、monaco.js、vendor/monaco/
├── webapp/                    # React + Radix Themes 前端源码（Studio / Docs）与预构建 dist/
├── desktop/                   # Electron 桌面封装（main.js、launcher.py、setup/build 脚本）
├── site/                      # 独立产品概览页（挂载于 /overview/，可单独静态托管）
├── examples/                  # Python 与 JSON spec 示例
├── traces/                    # 3 份固定演示 trace（供开箱即用与测试复现）
├── tests/                     # 10 套纯标准库契约测试（182 项）
└── DESIGN.md                  # 架构与契约设计文档
```

### CLI 命令速查

| 命令 | 干什么 |
| --- | --- |
| `run <mod:attr> --input JSON` | 跑 Python 示例（或 `--graph spec.json` 跑 JSON 编排），写 trace 并渲染 |
| `eval <spec.json> <cases.json>` | 批量跑回归用例集并校验断言（全过 0 / 失败 1） |
| `plugin <list\|inspect\|enable\|disable\|pack\|install\|uninstall\|doctor>` | DSH 风格插件包打包、安装、启停、Effect 账本检查与体检 |
| `show <trace>` | 渲染整份 trace（`--no-tokens/--no-state/--no-diff` 裁剪视图） |
| `dag <trace>` | 打印 checkpoint DAG |
| `summary / checkpoints / state` | 按事件类型计数 / 列 checkpoint / 查看某一步完整状态 |
| `watch <trace>` | 跟随正在写入的 trace |
| `diff <a> <b>` | 归一化对比两份 trace（无差异 0 / 有差异 1） |
| `serve <trace> [trace_b] [--follow]` | 启动浏览器工作台与追踪服务 |

---

## Docker 编排部署

仓库内置完整的容器化编排文件（[Dockerfile](Dockerfile)、[docker-compose.yml](docker-compose.yml)、[docker/entrypoint.sh](docker/entrypoint.sh)、[.dockerignore](.dockerignore)、[.env.example](.env.example)），基于 `python:3.13-slim` 构建，**零 pip 依赖、非 root 用户（`lens:1000`）运行、自带 `/api/health` 健康检查**。

### 1. 一键启动主服务

```bash
cp .env.example .env           # 按需填写模型 API Key 或自定义端口
docker compose up -d --build   # 构建并后台启动（默认仅绑定宿主机 127.0.0.1:8000）
docker compose ps              # 查看 healthy 健康状态
```

访问：
- 工作台：`http://127.0.0.1:8000/`
- 产品概览：`http://127.0.0.1:8000/overview/`
- 动态对比：`http://127.0.0.1:8000/compare`

### 2. 数据持久化与环境变量

主服务将命名卷 `lens_data` 挂载到容器 `/data`，所有运行产物与状态在容器重启后完整保留：

| 容器路径 | 环境变量 | 持久化内容 |
| --- | --- | --- |
| `/data/traces/studio` | `LENS_TRACE_DIR` | Studio 运行 trace、checkpoints、已保存编排（`saved/`）、`.llm-config.json`（0600） |
| `/data/kb/kb.json` | `LENS_KB_PATH` | 本地知识库文档与双链图谱 |
| `/data/kg/kg.json` | `LENS_KG_PATH` | 知识图谱三元组 |
| `/data/vars/vars.json` | `LENS_VARS_PATH` | `memory` 节点跨次运行会话变量 |
| `/data/plugins` | `LENS_PLUGIN_PATH` | 用户自定义插件目录 |

常用启动环境变量（均可在 `.env` 中配置）：
- `LENS_BIND_HOST`（默认 `127.0.0.1`）与 `LENS_PORT`（默认 `8000`）
- `LENS_TRACE`（默认 `traces/r_70b323a6.jsonl`）、`LENS_COMPARE`（可选第二份对比 trace）、`LENS_FOLLOW`（设为 `1` 开启实时跟随）
- `LENS_LLM` 及各厂商 `*_API_KEY`（留空则默认 `MockLLM` 离线运行）

### 3. 进阶用法：CLI 批量回归 / 本地 Ollama / 容器内构建前端

```bash
# 容器内直接跑单次示例或批量回归（entrypoint 自动透传全部 CLI 子命令）
docker compose run --rm lens run examples.agent:build --input '{"question":"What is 17*23?"}'
docker compose run --rm lens diff traces/r_70b323a6.jsonl traces/r_a0567c7f.jsonl
docker compose run --rm lens eval examples/calc-agent.json /data/cases.json

# 启动全本地栈（lens-harness + Ollama 侧车，容器内自定义端点填 http://ollama:11434/v1）
docker compose --profile ollama up -d
docker compose exec ollama ollama pull qwen2.5:7b

# 修改 webapp/src/ 后，在 Node 22 容器内一键重建 webapp/dist/（无需本机安装 Node）
docker compose --profile build run --rm webapp-build
```

> 容器已配置 `host.docker.internal:host-gateway`，若 Ollama 运行在宿主机上，可在 Studio 设置里将端点指向 `http://host.docker.internal:11434/v1`。

---

## 部署与安全

- **默认回环绑定**：无论本机运行还是 `docker compose up`，默认仅监听 `127.0.0.1:8000`。**Studio 没有认证**，会写文件并执行编排引用的函数/内联代码，仅应在回环地址或可信内网通过 `LENS_BIND_HOST=0.0.0.0` / `--host 0.0.0.0` 暴露。
- **凭据安全**：模型配置落盘在 `<trace_dir>/.llm-config.json`（权限 `0600`），绝不写入 trace JSONL 或回显到对话流。

---

## 测试

全仓 10 套纯标准库测试（共 **170 项**，无需 pytest）：

```bash
python3 -m tests.test_kernel        # 30 项：内核 BSP / reducer / checkpoint / follow_trace
python3 -m tests.test_flows         #  9 项：interrupt / resume / MockLLM / 厂商前缀
python3 -m tests.test_serve         # 31 项：SSE 传输 / 轮转恢复 / 页面纯度与零外链
python3 -m tests.test_compare       #  9 项：trace 归一化 diff 与 first_divergence
python3 -m tests.test_dsl           # 29 项：JSON DSL / 内联代码 / native tool_calls / SpecError
python3 -m tests.test_studio        # 39 项：Studio 命令 / fork / eval / validate_spec / 动态 /api/diff
python3 -m tests.test_runs          #  5 项：runs.py 唯一执行入口契约
python3 -m tests.test_single_runner #  3 项：单一 runner 回归
python3 -m tests.test_plugins       # 10 项：插件注册 / 知识图谱 / 知识库中英文 BM25 分块检索与导入
python3 -m tests.test_plugins_mode  #  5 项：插件开关与隔离
```

---

## 设计文档

完整的设计推导（事件契约、状态模型、页面纯度、与 LangGraph 的对照、明确不做的清单、已知落差自查）见 [DESIGN.md](DESIGN.md)。

## License

MIT
