# lens-harness

<div align="center">

<img src="lens_harness/web/favicon.svg" width="96" alt="lens-harness">

**可读的 LangGraph 风格 Agent 编排内核与纯事件驱动可观测追踪器（回放 · 分叉 · Diff · 回归）。**

[![Python](https://img.shields.io/badge/python-3.12%2B-blue)](https://www.python.org)
[![Dependencies](https://img.shields.io/badge/python%20deps-zero-brightgreen)](#能力状态)
[![Docker](https://img.shields.io/badge/docker-compose%20ready-2496ED)](#快速启动)
[![Design](https://img.shields.io/badge/architecture-DESIGN.md-blue)](DESIGN.md)

</div>

---

## 三层架构

```
┌─ 3. Studio & Application Layer ─────────────────────────────────────────┐
│  Studio 对话编排 & 画布编辑器 · 模板与运行管理 (studio.py / webapp/)     │
│  旗舰应用包 (examples/oee_investigation/ 制造业 OEE 异常调查闭环)        │
│  领域插件包 (local-kb · knowledge-graph · stock-investor)                │
└──────────────────┬───────────────────────────────────────┬──────────────┘
                   │ 编排执行 / 分叉 / 跑批                 │ 回放 / Diff / 断言
                   ▼                                       ▼
┌─ 1. Harness Runtime ─────────────────┐     ┌─ 2. Lens Core（纯事件消费）───────────┐
│  state.py · graph.py · runtime.py    │     │  events.py      (Trace Schema & 校验) │
│  checkpoint.py · dsl.py · llm.py     │ ──▶ │  render.py      (终端回放与状态视图)  │
│  runs.py · plugins.py · eval.py      │JSONL│  compare.py     (归一化 Diff / 分叉)  │
│  (BSP 执行 / 工具 / 模型 / 插件 / Fork)│trace│  eval_assert.py (纯事件断言引擎)      │
│                                      │     │  web/index.html (浏览器回放/检查器)   │
└──────────────────────────────────────┘     └──────────────────────────────────────┘
```

- **Harness Runtime**：产生可执行的 Agent 运行（BSP superstep、checkpoint DAG、JSON DSL、工具/模型接入、`interrupt / resume / fork`、DSH 插件生命周期）。
- **Lens Core**：纯事件消费者，**严禁 import 图定义、Runtime 或 Studio 状态**（由 `tests/test_lens_core_purity.py` 与 `tests/test_serve.py` 强制守卫）。完整边界与契约细节见 [DESIGN.md](DESIGN.md)。
- **Studio & Application Layer**：提供编排工作台、旗舰应用与领域能力包，不得把领域逻辑塞回内核。

---

## 能力状态

| 分层 | 能力项 | 状态 | 入口 / 验证 |
| --- | --- | --- | --- |
| **Harness Runtime** | 状态通道 / Reducer / BSP 并行 / Checkpoint DAG | 已实现 | `state.py` · `graph.py` · `runtime.py` · `checkpoint.py` |
| **Harness Runtime** | JSON DSL、双模工具调用（`text`/`native`）、Mock/Recording/OpenAI LLM | 已实现 | `dsl.py` · `llm.py` · `runs.py` |
| **Harness Runtime** | `interrupt / resume` 与时间旅行 `fork` 执行 | 已实现 | `runtime.py` · `runs.py` |
| **Harness Runtime** | DSH 插件注册表（`PluginContext`、可逆 `Effect`、`pack/install/doctor`） | 已实现 | `plugins.py` · `cli.py plugin` |
| **Lens Core** | Trace Schema（12 种事件）与稠密序列校验 | 已实现 | `events.py` |
| **Lens Core** | 终端 & 浏览器纯事件回放、状态/路由/耗时/Prompt 透视 | 已实现 | `render.py` · `web/index.html`（`/lens`） |
| **Lens Core** | 归一化行为 Diff 与 `first_divergence()` 首次分叉定位 | 已实现 | `compare.py` · `/compare?a=&b=` |
| **Lens Core** | 纯事件 Eval 断言（与批量运行器解耦） | 已实现 | `eval_assert.py` + `tests/test_lens_core_purity.py` |
| **Studio & Apps** | Studio 工作台、对称 DAG 画布编辑器（`_layout` 同步）、批量 Eval 抽屉 | 已实现 | `studio.py` · `webapp/` · `/docs` · `/overview/` |
| **Studio & Apps** | 旗舰闭环应用：制造业 OEE 异常调查（Replay → Fork → Diff → Eval） | 已实现 | `examples/oee_investigation/` · `tests/test_oee_closed_loop.py` |
| **Studio & Apps** | 内置领域插件包：`local-kb`、`knowledge-graph`、`stock-investor` | 已实现 | `lens_harness/plugins/` |
| **Lens Core（待规划）** | 通用外部 JSONL 导入契约与首个外部框架 Adapter | 待决策 / 下一阶段 | 在 OEE 旗舰闭环验收完成后再启动 |

---

## 快速启动

Python 3.12+ 零第三方运行时依赖（Windows 将 `python3` 替换为 `py -3.13`）：

```bash
# 1) 启动 Web 工作台与追踪服务（默认仅监听 127.0.0.1:8000）
python3 -m lens_harness serve traces/r_70b323a6.jsonl --port 8000

# 2) 运行制造业 OEE 旗舰应用与批量回归验收
python3 -m lens_harness run --graph examples/oee_investigation/oee_flow.json --input '{"question":"LINE-3 OEE 下跌排查"}'
python3 -m lens_harness eval examples/oee_investigation/oee_flow.json examples/oee_investigation/eval_cases.json

# 3) Docker Compose 一键编排（非 root 运行，/data 卷持久化）
cp .env.example .env && docker compose up -d --build
```

主要页面路由：`/`（Studio 工作台）、`/lens`（Lens 追踪与编排画布）、`/compare`（Trace 归一化对比）、`/overview/`（产品概览）、`/docs`（命令与节点参考）。桌面打包见 [desktop/README.md](desktop/README.md)。

---

## 安全边界与部署约束

- **默认回环绑定，无身份认证**：无论本机运行还是 `docker compose up`，默认仅绑定 `127.0.0.1:8000`。Studio 无账号体系且允许写入编排/数据文件，**请勿直接暴露至公网**（仅在受信任内网按需设置 `LENS_BIND_HOST=0.0.0.0` / `--host 0.0.0.0`）。
- **无代码执行沙箱（教学/可信环境定位）**：DSL 支持内联 `python` 代码与插件函数调用，节点可访问本地文件与网络；不用于隔离不可信代码输入（详见 [DESIGN.md §10](DESIGN.md)）。
- **凭据隔离**：模型 API Key 仅保存在服务端 `<trace_dir>/.llm-config.json`（权限 `0600`），不写入 JSONL trace，也不回显至对话流或前端存储。
- **领域插件免责声明**：`stock-investor` 等示例能力包仅用于多智能体编排研究与本地模拟演练，不构成任何投资建议。

---

## 验证测试

全仓 12 套纯标准库测试（无需 `pytest`）：

```bash
python3 -m tests.test_lens_core_purity  # Lens Core 依赖边界与纯事件 eval_assert
python3 -m tests.test_oee_closed_loop   # 制造业 OEE 旗舰闭环（Replay / Fork / Diff / Eval）
python3 -m tests.test_kernel            # Harness Runtime BSP / reducer / checkpoint
python3 -m tests.test_flows             # interrupt / resume / MockLLM
python3 -m tests.test_serve             # SSE 传输与 Lens HTML 零外链纯度（31 项）
python3 -m tests.test_compare           # Trace 归一化 Diff 与首次分叉
python3 -m tests.test_dsl               # JSON DSL / native tool_calls / _layout / SpecError
python3 -m tests.test_studio            # Studio 命令 / fork / eval / validate_spec
python3 -m tests.test_runs              # runs.py 唯一执行入口契约
python3 -m tests.test_single_runner     # 单一 runner 回归
python3 -m tests.test_plugins           # 插件工具 / KB / KG / Stock 回归
python3 -m tests.test_plugins_mode      # DSH Effect 账本 / 依赖保护 / pack & install
```

架构细则、事件 schema、取舍与已知落差请阅读 [DESIGN.md](DESIGN.md)。
