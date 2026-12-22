"""Studio: a conversational orchestration workbench on top of the ordinary kernel.

One session lives in process memory (single user, by design — see DESIGN §10,
"Studio 的写路径边界"). The chat stream carries *structured commands*, not free
text: every command mutates the JSON spec, the spec compiles through the same
:dfunc:`lens_harness.dsl.build_graph` the CLI uses, and every run writes the
same trace/checkpoint artifacts as `lens run --graph`. Studio has no executor
of its own — that is the whole point: the panel and the CLI cannot diverge.

Command envelope (POST /api/studio)::

    {"cmd": "init" | "add_node" | "set_node" | "remove_node" | "set_entry"
           | "set_edge" | "remove_edge" | "run" | "get_spec" | "reset",
     ...}

Every response is appended to the chat as an assistant message; failures carry
the real error text (SpecError, GraphError) verbatim — a mistake must be
visible where the user is typing, not swallowed.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from typing import Any

from . import dsl
from . import runs

#: Where studio runs write their traces. One dir per session, cleaned up with
#: the process (it is memory state anyway).
TRACE_DIR = "traces/studio"

#: Commands that may reference builtin node templates.
NODE_TYPES = ("llm", "tool_loop", "interrupt", "python",
              "transform", "map", "subgraph")

#: Subgraph spec files referenced by templates live here (shipped with the repo).

_TEMPLATES: dict[str, dict[str, Any]] = {
    "sequential": {
        "cat": "基础流程",
        "desc": "流水线：数据从入口节点一路改写到最后，最简单的入门模板",
        "desc_en": "Pipeline: data flows from the entry node through template rewrites to the end. The simplest starter.",
        "input": {"x": "hello"},
        "name": "studio-flow",
        "state": {"x": "str", "out": "str"},
        "nodes": {"a": {"type": "transform", "desc": "把 x 改写成 out，一条直通的流水线",
                        "kind": "transform", "set": {"out": "got: {x}"}}},
        "entry": "a",
        "edges": {"a": "__end__"},
    },
    "memory_vars": {
        "cat": "基础流程",
        "desc": "跨次运行的记忆：这次运行把结果写进会话变量，下次运行开头读回来。运行两次，第二次能看到上一次留下的值",
        "desc_en": "Memory across runs: this run writes a conversation variable, the next run reads it back at the start. Run twice and the second run shows what the first one left behind.",
        "input": {"x": "苹果"},
        "name": "studio-memory",
        "state": {"x": "str", "memo": "str", "out": "str"},
        "nodes": {
            "recall": {"type": "memory", "desc": "把上次记住的值读进 memo 通道（第一次运行是空的）",
                        "kind": "memory", "read": {"memo": "last_item"}},
            "save": {"type": "memory", "desc": "把这次的 x 存进 last_item 变量，服务重启前一直在",
                      "kind": "memory", "write": {"last_item": "x"}},
            "show": {"type": "transform", "desc": "拼出结果：上次的值 + 这次的值",
                      "kind": "transform", "set": {"out": "上次记的：{memo}；这次输入：{x}"}},
        },
        "entry": "recall",
        "edges": {"recall": "save", "save": "show", "show": "__end__"},
    },
    "llm_tool_loop": {
        "cat": "模型与工具",
        "desc": "会算数的 agent：模型想用计算器就调工具，拿到结果继续想，直到给出最终答案",
        "desc_en": "A computing agent: the model calls the calculator tool when it wants, keeps reasoning, then gives a final answer.",
        "input": {"question": "17*23"},
        "llm": {"replies": ["我来算一下。TOOL: calculator | 17*23",
                            "FINAL: 计算完成。"]},
        "tools": {"calculator": "builtin:calculator"},
        "name": "studio-agent",
        "state": {"question": "str",
                  "messages": ["list[dict[str, str]]", "add"],
                  "answer": "str", "steps": "int",
                  "tools_used": ["list[str]", "add_unique"]},
        "nodes": {"agent": {"type": "llm", "desc": "思考：决定调用工具还是直接回答", "kind": "llm", "system": "你是一个计算助手。"},
                  "tools": {"type": "tool_loop", "desc": "执行请求的工具并返回输出", "kind": "side-effect"}},
        "entry": "agent",
        "edges": {"agent": {"condition": "tool_call",
                            "then": {"tools": "tools", "end": "__end__"}},
                  "tools": "agent"},
    },
    "approval": {
        "cat": "人工介入",
        "desc": "人工审批：跑到关键步骤会暂停等你在界面上确认，批准后才继续执行",
        "desc_en": "Human approval: the run pauses at the gate until you approve in the UI, then continues.",
        "input": {"action": "delete prod db"},
        "name": "studio-approval",
        "state": {"action": "str", "decision": "str", "log": ["list[str]", "add"]},
        "nodes": {"gate": {"type": "interrupt", "desc": "在此暂停，等待人工审批", "kind": "human",
                           "question": "是否批准？", "resume_into": "apply"},
                  "apply": {"type": "transform", "desc": "执行已批准的操作", "kind": "side-effect",
                            "set": {"log": "did {action} ({decision})"}}},
        "entry": "gate",
        "edges": {"gate": "apply", "apply": "__end__"},
    },
    "supervisor": {
        "cat": "多智能体",
        "desc": "主管模式（LangGraph 经典）：主管把任务队列逐个分派给工人节点执行，全部做完才收工",
        "desc_en": "Supervisor (LangGraph classic): a supervisor hands tasks from a queue to a worker node one by one, and ends when the queue is empty.",
        "input": {"tasks": ["collect data", "clean data", "write report"]},
        "name": "studio-supervisor",
        "state": {"tasks": ["list[str]", "overwrite"], "current": "str",
                  "result": "str", "rounds": "int",
                  "log": ["list[str]", "add"]},
        "nodes": {
            "dispatch": {"type": "python", "desc": "从队列取出下一个任务", "kind": "router",
                         "code": "tasks = list(state.get('tasks') or [])\n"
                      "cur = tasks.pop(0) if tasks else ''\n"
                      "return {'tasks': tasks, 'current': cur, 'rounds': state.get('rounds', 0) + 1}"},
            "work": {"type": "python", "desc": "处理当前任务并记录", "kind": "side-effect",
                     "code": "return {'result': f\"done: {state.get('current', '')}\",\n"
                     "        'log': [f\"已处理 {state.get('current', '')}\"]}"},
        },
        "real_llm": {"work": {"system": "你是工人节点。current 是当前任务，模拟完成它并汇报：输出 JSON {\"result\": \"done: <任务>\", \"log\": [\"已处理 <任务>\"]}"}},
        "entry": "dispatch",
        "edges": {
            "dispatch": {"condition": {"code": "return 'end' if not state.get('tasks') or state.get('rounds', 0) >= 6 else 'work'"},
                         "then": {"work": "work", "end": "__end__"}},
            "work": "dispatch",
        },
    },
    "retry_loop": {
        "cat": "容错与兜底",
        "desc": "重试循环：同一个节点失败就重试，最多 3 次；3 次都失败走放弃分支",
        "desc_en": "Retry loop: retry the same node on failure up to 3 times, then take the give-up branch.",
        "input": {},
        "name": "studio-retry-loop",
        "state": {"attempts": "int", "status": "str", "result": "str"},
        "nodes": {
            "call": {"type": "python", "desc": "易失败的外部调用（模拟：前 2 次失败，第 3 次成功）", "kind": "tool",
                     "code": "n = state.get('attempts', 0) + 1\n"
                  "if n < 3:\n"
                  "    return {'attempts': n, 'status': 'fail'}\n"
                  "return {'attempts': n, 'status': 'ok', 'result': f'第 {n} 次调用成功'}"},
            "give_up": {"type": "transform", "desc": "3 次都失败：记录放弃", "kind": "side-effect",
                        "set": {"result": "3 次重试均失败，放弃"}},
        },
        "entry": "call",
        "edges": {
            "call": {"condition": {"code": "return 'end' if state.get('status') == 'ok' else ('give_up' if state.get('attempts', 0) >= 3 else 'retry')"},
                     "then": {"end": "__end__", "give_up": "give_up", "retry": "call"}},
            "give_up": "__end__",
        },
    },
    "fallback": {
        "cat": "容错与兜底",
        "desc": "降级兜底：主链路失败时自动切换到备用链路，保证总有输出",
        "desc_en": "Fallback: when the primary path fails, switch to a backup path so there is always an answer.",
        "input": {},
        "name": "studio-fallback",
        "state": {"primary_ok": "bool", "answer": "str", "via": "str"},
        "nodes": {
            "primary": {"type": "python", "desc": "主链路（模拟：本次不可用）", "kind": "llm",
                        "code": "return {'primary_ok': False}"},
            "backup": {"type": "python", "desc": "备用链路：更简单但可用的做法", "kind": "llm",
                       "code": "return {'answer': '备用链路的回答', 'via': 'backup'}"},
            "done": {"type": "transform", "desc": "汇总最终回答", "kind": "side-effect",
                     "set": {"via": "{answer}"}},
        },
        "entry": "primary",
        "edges": {
            "primary": {"condition": {"code": "return 'backup' if not state.get('primary_ok') else 'done'"},
                        "then": {"backup": "backup", "done": "done"}},
            "backup": "done",
            "done": "__end__",
        },
    },
    "reflection": {
        "cat": "自我改进",
        "desc": "反思循环（LangGraph 经典）：先写初稿，评审员打回就修改重写，通过（或到上限）才结束",
        "desc_en": "Reflection (LangGraph classic): draft first; if the critic rejects, revise and try again until it passes or hits the cap.",
        "input": {},
        "name": "studio-reflection",
        "state": {"draft": "str", "verdict": "str", "notes": "str",
                  "rounds": "int"},
        "nodes": {
            "write": {"type": "python", "desc": "写初稿", "kind": "llm",
                      "code": "return {'draft': 'v0: 初稿', 'rounds': 0, 'verdict': 'reject'}"},
            "critic": {"type": "python", "desc": "评审初稿：通过还是打回？", "kind": "policy",
                       "code": "r = state.get('rounds', 0)\n"
                      "ok = r >= 2\n"
                      "return {'verdict': 'pass' if ok else 'reject',\n"
                      "        'notes': f\"第 {r} 轮评审: \" + ('通过' if ok else '需要再改')}"},
            "rewrite": {"type": "python", "desc": "按评审意见修改重写", "kind": "llm",
                        "code": "return {'draft': f\"v{state.get('rounds', 0) + 1}: 修改后的稿子\",\n"
                      "        'rounds': state.get('rounds', 0) + 1}"},
        },
        "real_llm": {"write": {"system": "你是写作助手。根据评审意见写一份简短初稿（第一次没有意见就写第一版）。只输出初稿正文，50字以内。"}, "rewrite": {"system": "你是写作助手。按照评审意见（notes 通道）修改重写初稿，只输出修改后的正文，50字以内。"}},
        "entry": "write",
        "edges": {
            "write": "critic",
            "critic": {"condition": {"code": "return 'done' if state.get('verdict') == 'pass' else 'retry'"},
                       "then": {"retry": "rewrite", "done": "__end__"}},
            "rewrite": "critic",
        },
    },
    "plan_execute": {
        "cat": "自我改进",
        "desc": "先规划再执行（LangGraph 经典）：把目标拆成步骤清单，然后逐步执行到清单清空",
        "desc_en": "Plan-and-execute (LangGraph classic): split the goal into a step list, then execute steps until the plan is empty.",
        "input": {"goal": "查找资料 然后 提取要点 然后 写总结"},
        "name": "studio-plan",
        "state": {"goal": "str", "plan": ["list[str]", "overwrite"],
                  "results": ["list[str]", "add"], "rounds": "int"},
        "nodes": {
            "planner": {"type": "python", "desc": "把目标拆成步骤清单", "kind": "llm",
                        "code": "plan = [x.strip() for x in str(state.get('goal', '')).split('然后') if x.strip()]\n"
                      "return {'plan': plan, 'rounds': 0}"},
            "step": {"type": "python", "desc": "执行一步；重复直到清单清空", "kind": "side-effect",
                     "code": "plan = list(state.get('plan') or [])\n"
                     "step = plan.pop(0) if plan else ''\n"
                     "return {'plan': plan, 'results': [f\"已执行 {step}\"],\n"
                     "        'rounds': state.get('rounds', 0) + 1}"},
        },
        "real_llm": {"planner": {"system": "你是规划助手。把 goal 里的目标拆成 3-5 个清晰步骤，输出 JSON：{\"plan\": [\"步骤1\", \"步骤2\", ...]}。"}},

        "entry": "planner",
        "edges": {
            "planner": "step",
            "step": {"condition": {"code": "return 'finish' if not state.get('plan') or state.get('rounds', 0) >= 8 else 'execute'"},
                     "then": {"execute": "step", "finish": "__end__"}},
        },
    },
    "kb_rag": {
        "cat": "模型与工具",
        "desc": "本地知识库问答：agent 先查知识库（kb_search），拿到资料再回答，RAG 的最小可跑版",
        "desc_en": "Local KB Q&A: the agent searches the knowledge base first, then answers from what it found. A minimal runnable RAG.",
        "input": {"question": "什么是知识图谱？"},
        "llm": {"replies": ["我先查一下知识库。TOOL: kb_search | 知识图谱",
                            "FINAL: 根据知识库的检索结果作答（见上方 kb_search 的输出）。"]},
        "tools": {"kb_search": "builtin:kb_search",
                  "kb_read": "builtin:kb_read",
                  "kb_write": "builtin:kb_write",
                  "kb_list": "builtin:kb_list",
                  "kb_graph": "builtin:kb_graph"},
        "name": "studio-kb-rag",
        "state": {"question": "str",
                  "messages": ["list[dict[str, str]]", "add"],
                  "answer": "str", "steps": "int",
                  "tools_used": ["list[str]", "add_unique"]},
        "nodes": {"agent": {"type": "llm", "desc": "思考：先查知识库还是直接回答", "kind": "llm",
                            "system": "你是知识库问答助手：不确定的先调 kb_search 查资料，需要原文再调 kb_read，最后根据资料回答。"},
                  "kb": {"type": "tool_loop", "desc": "执行 kb_search / kb_read / kb_write / kb_list / kb_graph", "kind": "side-effect"}},
        "entry": "agent",
        "edges": {"agent": {"condition": "tool_call",
                            "then": {"tools": "kb", "end": "__end__"}},
                  "kb": "agent"},
    },
    "map_reduce": {
        "cat": "基础流程",
        "desc": "map-reduce：把目标拆成清单逐项并行处理（map 节点 fan-out），结果经 add reducer 收集后汇总（fan-in）——LangGraph 用 send/reducer 实现，无需 Hadoop 式 shuffle",
        "desc_en": "Map-reduce: split the goal into a list, process each item through a map node (fan-out), collect via the add reducer, then summarize (fan-in) — LangGraph does this with send/reducer, no Hadoop-style shuffle.",
        "input": {"goal": "查找资料 然后 提取要点 然后 写总结"},
        "name": "studio-map-reduce",
        "state": {"goal": "str", "items": ["list[str]", "overwrite"],
                  "results": ["list[str]", "add"], "final": "str"},
        "nodes": {
            "split": {"type": "python", "desc": "把目标拆成待办清单", "kind": "router",
                      "code": "goal = state.get('goal', '')\n"
                     "parts = [p.strip() for p in goal.replace('，', ' ').replace('然后', ' ').split() if p.strip()]\n"
                     "return {'items': parts or [goal]}"},
            "work": {"type": "map", "desc": "逐项处理清单（fan-out）", "kind": "side-effect",
                     "code": "return item.upper()",
                     "over": "items", "into": "results"},
            "sum": {"type": "python", "desc": "汇总全部结果（fan-in）", "kind": "llm",
                    "code": "results = state.get('results') or []\n"
                  "return {'final': f\"共处理 {len(results)} 项：\" + '；'.join(results)}"},
        },
        "real_llm": {"work": {"system": "你是逐项处理器。items 是清单，对每一项做简要处理（如概括/扩展一句），输出 JSON {\"results\": [处理后的每项]}。实际执行由 map 节点逐项调用你。"}},
        "entry": "split",
        "edges": {"split": "work", "work": "sum", "sum": "__end__"},
    },
    "orchestrator_workers": {
        "cat": "多智能体",
        "desc": "编排套编排（orchestrator-worker）：协调节点把任务交给嵌套子编排执行并回收结果，编排本身也可以是一个节点",
        "desc_en": "Orchestrator-workers: the coordinator hands each task to a nested sub-orchestration and collects its result. An orchestration can itself be a node.",
        "input": {"tasks": ["整理资料", "写初稿"]},
        "name": "studio-orchestrator",
        "state": {"tasks": ["list[str]", "overwrite"], "q": "str",
                  "marker": "str", "sub_run": "str",
                  "rounds": "int", "log": ["list[str]", "add"]},
        "nodes": {
            "orch": {"type": "python", "desc": "从队列取下一个任务交给子编排", "kind": "router",
                     "code": "tasks = list(state.get('tasks') or [])\n"
                      "cur = tasks.pop(0) if tasks else ''\n"
                      "return {'tasks': tasks, 'q': cur, 'rounds': state.get('rounds', 0) + 1}"},
            "sub": {"type": "subgraph", "desc": "嵌套子编排：独立运行、独立 trace", "kind": "side-effect",
                    "spec": "worker_child.json",
                    "inputs": {"q": "q"}, "outputs": {"marker": "marker"},
                    "run_into": "sub_run"},
            "collect": {"type": "python", "desc": "回收子编排结果", "kind": "side-effect",
                        "code": "sub = state.get('sub_run') or ''\n"
                       "return {'log': [f\"子编排 {sub} 完成：{state.get('marker', '')}\"]}"},
        },
        "entry": "orch",
        "edges": {
            "orch": "sub",
            "sub": "collect",
            "collect": {"condition": {"code": "return 'dispatch' if state.get('tasks') else 'end'"},
                        "then": {"dispatch": "orch", "end": "__end__"}},
        },
    },
    "master_router": {
        "cat": "多智能体",
        "desc": "总管路由（完整 agent 形态）：根据你的输入自动选出最合适的子编排（工具循环 agent / 知识库问答 / 计划执行），再以子编排的管道处理；对话框里只需要说话",
        "desc_en": "Master router (full-agent shape): classifies your input and dispatches to the best sub-orchestration: tool agent, KB Q&A, or plan-execute.",
        "input": {"question": "帮我计算 17*23"},
        "name": "studio-master-router",
        "state": {"question": "str", "route": "str", "log": ["list[str]", "add"]},
        "nodes": {
            "classify": {"type": "python", "desc": "根据输入内容选择子编排", "kind": "router",
                         "code": "q = str(state.get('question', '')).lower()\n"
                     "if any(k in q for k in ('计算', '算', 'math', 'calc')) or any(c.isdigit() for c in q):\n"
                     "    route = 'llm_tool_loop'\n"
                     "elif any(k in q for k in ('知识', '是什么', '搜索', '资料', '查')):\n"
                     "    route = 'kb_rag'\n"
                     "elif any(k in q for k in ('计划', '步骤', '规划', '然后')):\n"
                     "    route = 'plan_execute'\n"
                     "else:\n"
                     "    route = 'llm_tool_loop'\n"
                     "return {'route': route, 'log': [f\"router → {route}\"]}"},
            # each branch really runs its sub-orchestration (inline subgraph);
            # the child's answer comes back into our "answer" channel
            "llm_tool_loop": {"type": "subgraph", "desc": "工具循环 agent：模型边想边调工具",
                              "spec": None,  # filled by _wire_master_router()
                              "inputs": {"question": "question"},
                              "outputs": {"answer": "answer"}},
            "kb_rag": {"type": "subgraph", "desc": "知识库问答：检索资料再回答",
                       "spec": None,  # filled by _wire_master_router()
                       "inputs": {"question": "question"},
                       "outputs": {"answer": "answer"}},
            "plan_execute": {"type": "subgraph", "desc": "计划执行：先列计划再逐步做",
                             "spec": None,  # filled by _wire_master_router()
                             "inputs": {"question": "goal"},
                             "outputs": {"sub_results": "results"}},
        },
        "state": {"question": "str", "route": "str", "log": ["list[str]", "add"],
                  "answer": "str", "sub_results": ["list[str]", "overwrite"]},
        "entry": "classify",
        "edges": {
            "classify": {"condition": {"code": "return state.get('route') or 'end'"},
                         "then": {"llm_tool_loop": "llm_tool_loop", "kb_rag": "kb_rag",
                                  "plan_execute": "plan_execute", "end": "__end__"}},
            "llm_tool_loop": "__end__",
            "kb_rag": "__end__",
            "plan_execute": "__end__",
        },
    },
    "debate": {
        "cat": "多智能体",
        "desc": "两个 agent 辩论（多 agent 交互）：A 发言、B 反驳，交替几轮后结束",
        "desc_en": "Two-agent debate: A argues, B rebuts, alternating for a few rounds before ending.",
        "input": {},
        "name": "studio-debate",
        "input": {"question": "要不要推广远程办公？"},
        "state": {"question": "str", "rounds": "int", "steps": "int", "answer": "str",
                  "messages": ["list[dict[str, str]]", "add"],
                  "log": ["list[str]", "add"]},
        "nodes": {
            "a": {"type": "llm", "desc": "正方：先复述问题再亮出立场", "kind": "llm",
                  "system": "你是一场辩论的正方。先看对话历史里的辩题和对方观点，然后给出你的论证（三点以内，简短有力）。"},
            "b": {"type": "llm", "desc": "反方：针对正方反驳", "kind": "llm",
                  "system": "你是一场辩论的反方。先看对话历史里对方刚说完的观点，然后逐点反驳（简短有力）。"},
        },
        "entry": "a",
        "edges": {
            "a": "b",
            "b": {"condition": {"code": "turns = sum(1 for m in (state.get('messages') or []) if m.get('role') == 'assistant')\n"
                       "return 'end' if turns >= 8 else 'reply'"},
                  "then": {"reply": "a", "end": "__end__"}},
        },
    },
}

def _wire_master_router() -> None:
    """Fill master_router's inline subgraph specs now that _TEMPLATES is complete."""
    mr = _TEMPLATES["master_router"]
    for key, node in (("llm_tool_loop", "llm_tool_loop"), ("kb_rag", "kb_rag"),
                      ("plan_execute", "plan_execute")):
        mr["nodes"][node]["spec"] = dict(_TEMPLATES[key])


def _load_flagship_packs() -> None:
    """Register shipped Application Packs from examples/ into Studio templates (Layer 3)."""
    oee_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "examples", "oee_investigation", "oee_flow.json",
    )
    if os.path.isfile(oee_path):
        try:
            with open(oee_path, encoding="utf-8") as fh:
                spec = json.load(fh)
            _TEMPLATES["oee_investigation"] = {
                "cat": "制造业应用",
                "desc": "制造业 OEE 异常调查（旗舰闭环应用）：三路并行诊断稼动率/性能率/良率 → 根因与风险分级 → 低风险自动微调或高风险停线审批（支持 Replay / Fork 反事实 / Diff / Eval 完整闭环）",
                "desc_en": "Manufacturing OEE Anomaly Investigation (flagship pack): 3-way parallel A/P/Q diagnostics -> root cause & risk triage -> auto-tune or supervisor approval (full Replay/Fork/Diff/Eval loop).",
                "input": {"question": "调查 LINE-3 产线 OEE 突然下跌原因"},
                **spec,
            }
        except Exception:  # noqa: BLE001
            pass


_wire_master_router()
_load_flagship_packs()



class StudioSession:
    """One user's orchestration state. Not thread-safe beyond a coarse lock."""

    def __init__(self, trace_dir: str = TRACE_DIR):
        self.lock = threading.Lock()
        self.trace_dir = trace_dir
        self.spec: dict[str, Any] | None = None
        self.messages: list[dict[str, str]] = []
        self.runs: list[dict[str, Any]] = []
        self.default_input: dict[str, Any] = {}
        # Front-end supplied model config (DESIGN §10: memory session, single
        # user, no auth). The key never leaves this process except into the
        # provider request; it is never echoed back into the chat stream.
        self.llm_provider: str | None = None
        self.llm_model: str | None = None
        self.llm_key: str | None = None
        self.real_llm: bool = False  # 「接入真实模型」开关：mock 节点(kind-llm)切真 LLM
        self._load_llm_config()  # survives page refresh AND service restarts

    # -- llm config persistence ------------------------------------------
    # The key lives on the server disk (0600), NOT in the browser — the page
    # refreshes must not cost a re-setup, and deploys restart the process.
    # It is never echoed into the chat stream or any API response.
    def _llm_config_path(self) -> str:
        os.makedirs(self.trace_dir, exist_ok=True)
        return os.path.join(self.trace_dir, ".llm-config.json")

    def _load_llm_config(self) -> None:
        path = self._llm_config_path()
        try:
            with open(path, encoding="utf-8") as fh:
                rec = json.load(fh)
            self.llm_provider = rec.get("provider") or None
            self.llm_model = rec.get("model") or None
            self.llm_key = rec.get("key") or None
            self.real_llm = bool(rec.get("real_llm"))
            # custom providers are registered in-process at set_llm time; the
            # config file outlives the process, so re-register at boot or the
            # persisted provider name resolves to nothing after a restart.
            base = rec.get("base_url")
            self._llm_orphan = bool(
                self.llm_provider and not base
                and self.llm_provider not in (
                    "openai", "anthropic", "deepseek", "moonshot", "qwen",
                    "zhipu", "mistral", "xai", "openrouter", "ollama"))
            if self.llm_provider and base:
                from .llm import all_providers, register_provider
                if self.llm_provider not in all_providers():
                    register_provider(self.llm_provider, base)
        except (OSError, ValueError):
            pass  # no config yet / unreadable → mock

    def _save_llm_config(self) -> None:
        path = self._llm_config_path()
        rec = {"provider": self.llm_provider, "model": self.llm_model,
               "key": self.llm_key, "real_llm": self.real_llm,
               "ts": time.time()}
        if self.llm_provider:
            from .llm import all_providers
            p = all_providers().get(self.llm_provider)
            if p and self.llm_provider not in (
                    "openai", "anthropic", "deepseek", "moonshot", "qwen",
                    "zhipu", "mistral", "xai", "openrouter", "ollama"):
                rec["base_url"] = p.get("base_url")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False)
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _clear_llm_config(self) -> None:
        try:
            os.remove(self._llm_config_path())
        except OSError:
            pass

    # -- chat ------------------------------------------------------------
    def say(self, role: str, text: str, extra: dict | None = None) -> dict:
        msg = {"role": role, "text": text, "ts": time.time()}
        if extra:
            msg.update(extra)
        self.messages.append(msg)
        return msg

    def _ok(self, text: str, **extra) -> dict:
        self.say("assistant", text, extra)
        return {"ok": True, "messages": self.messages[-1:], "spec": self.spec,
                "runs": self.runs, "cur": getattr(self, "cur_template", None)}

    def _fail(self, err: Exception, context: str) -> dict:
        self.say("assistant", f"{context}失败：{err}",
                 {"error": True, "context": context})
        return {"ok": False, "messages": self.messages[-1:], "spec": self.spec}

    # -- commands ----------------------------------------------------------
    def handle(self, payload: dict[str, Any]) -> dict:
        cmd = payload.get("cmd")
        with self.lock:
            try:
                handler = getattr(self, "_cmd_" + str(cmd), None)
                if handler is not None:
                    return handler(payload)
                from .plugins import registry
                plug_cmd = registry().commands().get(str(cmd))
                if plug_cmd is not None:
                    return plug_cmd(payload, self)
                return self._fail(ValueError(
                    f"不认识这个指令 {cmd!r}。可在左侧选模板开始、"
                    "直接打字运行、或展开「高级」面板查看可用命令。"), cmd or "?")
            except Exception as exc:  # noqa: BLE001 - errors go to the chat
                return self._fail(exc, cmd or "?")

    def _require_spec(self) -> dict[str, Any]:
        if self.spec is None:
            raise ValueError(
                "还没有创建编排。先在左侧「模板」里选一个开始"
                "（或点输入框上方的编排芯片）。")
        return self.spec

    @staticmethod
    def _all_templates() -> dict[str, dict[str, Any]]:
        """Built-in templates merged with templates contributed by enabled plugins."""
        from .plugins import registry
        out = dict(_TEMPLATES)
        for name, spec in registry().templates().items():
            if name not in out:
                out[name] = spec
        return out

    def _cmd_init(self, payload: dict) -> dict:
        name = payload.get("template", "sequential")
        saved_path = os.path.join(self._saved_dir(), f"{self._safe_name(name)}.json") \
            if name else ""
        if name and os.path.isfile(saved_path):
            import copy
            with open(saved_path, encoding="utf-8") as fh:
                rec = json.load(fh)
            spec = copy.deepcopy(rec["spec"])
            spec.pop("desc", None); spec.pop("input", {}); spec.pop("desc_en", None); spec.pop("cat", None); spec.pop("_plugin", None)
            self.default_input = rec.get("input") or {}
            self.spec = spec
            self.cur_template = name
            self.runs = []
            self.say("user", f"init template={name}")
            return self._ok(f"已载入保存的编排：**{name}**\n{rec.get('desc', '')}"
                            f"\n（{len(spec.get('nodes') or {})} 个节点，入口 {spec.get('entry')}）")
        all_tpls = self._all_templates()
        if name not in all_tpls:
            raise ValueError(f"没有叫 {name!r} 的模板。看看左侧模板列表，"
                             f"可用：{', '.join(sorted(all_tpls))}")
        import copy
        self.cur_template = name
        spec = copy.deepcopy(all_tpls[name])
        # desc / input / cat / _plugin are studio metadata, not spec fields — keep
        # them out of the JSON the user exports, or build_graph would reject them.
        desc, default_input = spec.pop("desc", ""), spec.pop("input", {})
        spec.pop("desc_en", None)
        spec.pop("cat", None)
        spec.pop("_plugin", None)
        self.default_input = default_input
        self.spec = spec
        self.runs = []
        self.say("user", f"init template={name}")
        note = f"已创建编排：**{name}**\n{desc}\n（{len(spec['nodes'])} 个节点，入口 {spec['entry']}）"
        return self._ok(note)

    def _cmd_templates(self, payload: dict) -> dict:
        """List built-in + active plugin + saved templates for the UI sidebar."""
        ov = self._load_overrides()
        all_tpls = self._all_templates()
        listing = {name: {"desc": t.get("desc", ""), "desc_en": t.get("desc_en", ""),
                          "cat": t.get("cat", ""), "input": t.get("input", {}),
                          "plugin": t.get("_plugin"), "saved": False}
                   for name, t in all_tpls.items()}
        renamed_from = {o.get("name"): k for k, o in ov.items() if o.get("name")}
        for name, o in ov.items():
            if name in listing:
                disp = {k: v for k, v in o.items() if v}
                target = disp.get("name") or name
                entry = listing.pop(name)
                entry.update(disp)
                listing[target] = entry
        d = self._saved_dir()
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".json"):
                try:
                    with open(os.path.join(d, fn), encoding="utf-8") as fh:
                        r = json.load(fh)
                    listing[r["name"]] = {"desc": r.get("desc", ""),
                                          "desc_en": r.get("desc", ""),
                                          "input": r.get("input", {}), "saved": True}
                except Exception:  # noqa: BLE001
                    continue
        return {"ok": True, "templates": listing, "spec": self.spec,
                "runs": self.runs, "cur": getattr(self, "cur_template", None)}

    def _cmd_edit_template(self, payload: dict) -> dict:
        """Rename/relabel a BUILT-IN template's display fields: {name, set_name?,
        desc?, desc_en?, cat?}. Renames point `name` at a new key; the original
        stays runnable and the override lives in template_overrides.json."""
        name = payload.get("name")
        if name not in _TEMPLATES:
            raise ValueError(f"没有叫 {name!r} 的内置模板")
        ov = self._load_overrides()
        o = ov.get(name) or {}
        new_name = str(payload.get("set_name") or "").strip()
        if new_name and new_name != name:
            if new_name in _TEMPLATES or any(
                    (ov.get(k) or {}).get("name") == new_name for k in ov):
                raise ValueError(f"模板名 {new_name!r} 已被占用")
            o["name"] = new_name  # overrides stay keyed by the ORIGINAL id
        for k in ("desc", "desc_en", "cat"):
            v = payload.get(k)
            if isinstance(v, str) and v.strip():
                o[k] = v.strip()
        if o:
            ov[name] = o
        self._save_overrides(ov)
        self.say("user", f"已更新模板「{name}」的展示信息")
        return {"ok": True, "overrides": ov}

    def _cmd_reset(self, payload: dict) -> dict:
        self.spec = None
        self.runs = []
        self.say("user", "reset")
        return self._ok("会话已清空。")

    def _cmd_set_llm(self, payload: dict) -> dict:
        """Point the session at a real provider: {"cmd":"set_llm",
        "provider":"deepseek", "model":"deepseek-chat", "key":"sk-..."}.

        Also accepts {"cmd":"set_llm", "clear": true} to go back to the
        template's built-in mock. The key is held in memory only and never
        echoed back.
        """
        if payload.get("clear"):
            self.llm_provider = self.llm_model = self.llm_key = None
            self._clear_llm_config()
            self.say("user", "set_llm clear")
            return self._ok("已切回模板内置 mock 模型。")
        provider = str(payload.get("provider") or "").strip()
        model = str(payload.get("model") or "").strip()
        key = str(payload.get("key") or "").strip()
        from .llm import all_providers, register_provider
        custom_base = str(payload.get("base_url") or "").strip()
        if provider not in all_providers() and custom_base:
            register_provider(provider, custom_base)  # user-defined provider
            self._custom_base_url = custom_base
        if provider not in all_providers():
            raise ValueError(
                f"厂商 {provider!r} 不认识。在下拉里选一个，"
                "或选「自定义厂商」并填 base_url。")
        if not model:
            raise ValueError("缺 model，如 deepseek-chat / gpt-4o-mini / kimi-k2")
        if provider != "ollama" and not key:
            raise ValueError("缺 key。粘贴该厂商的 API key（ollama 本地无需）")
        self.llm_provider, self.llm_model, self.llm_key = provider, model, key
        self._save_llm_config()
        self.say("user", f"set_llm provider={provider} model={model} key=***")
        return self._ok(
            f"模型已切换：**{provider}:{model}**（key 已保存在服务器本地，"
            "不会回显；刷新页面、重启服务后仍然生效）")

    def _cmd_real_llm(self, payload: dict) -> dict:
        """Toggle the「接入真实模型」switch: {"cmd":"real_llm","on":true}.

        When on AND a provider is configured, template nodes that merely wear
        the llm label (type python, kind llm) run as real LLM calls using the
        template's real_llm system prompts. Off (or no provider) = mock.
        """
        on = bool(payload.get("on"))
        if on and not self.llm_provider:
            return {"ok": False, "messages": [{"role": "assistant", "text": "先在设置里配置模型（provider + key），再打开「接入真实模型」。", "error": True}]}
        self.real_llm = on
        self._save_llm_config()
        self.say("user", f"real_llm {'on' if on else 'off'}")
        if on:
            return self._ok("已接入真实模型：模板里标为 LLM 的节点现在会真的调用模型（其余确定性节点保持不变）。")
        return self._ok("已切回内置 mock：所有节点确定性运行，方便看结构。")

    def _cmd_providers(self, payload: dict) -> dict:
        """List built-in + user-defined providers (base URLs only, no keys)."""
        from .llm import all_providers, CUSTOM_PROVIDERS
        provs = [{"name": n, "base_url": v["base_url"],
                  "custom": n in CUSTOM_PROVIDERS}
                 for n, v in sorted(all_providers().items())]
        return {"ok": True, "providers": provs, "spec": self.spec, "runs": self.runs}

    def _cmd_llm_models(self, payload: dict) -> dict:
        """Fetch the provider's live model list via GET <base>/models.

        Uses the key already saved in this session (set_llm first). Optional
        payload overrides: {"provider": "...", "key": "..."} — a key passed
        here is used for this request only and never stored or echoed.
        """
        import json as _json
        import urllib.request

        from .llm import all_providers, register_provider

        provider = str(payload.get("provider") or self.llm_provider or "").strip()
        base_url = str(payload.get("base_url") or "").strip()
        if provider not in all_providers() and base_url:
            register_provider(provider or "custom", base_url)
        if provider not in all_providers():
            raise ValueError(
                f"厂商 {provider!r} 不认识。在下拉里选一个，"
                "或选「自定义厂商」并填 base_url。")
        key = str(payload.get("key") or "").strip() or self.llm_key
        if provider != "ollama" and not key:
            raise ValueError(
                "先在设置里保存该厂商的 API key，才能拉取模型列表")
        base = all_providers()[provider]["base_url"].rstrip("/")
        req = urllib.request.Request(
            base + "/models",
            headers={"Authorization": "Bearer " + (key or "ollama")})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = _json.load(resp)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(
                f"拉取 {provider} 模型列表失败：{exc}（检查 key/网络；"
                "也可以手动填模型名）") from exc
        data = body.get("data") if isinstance(body, dict) else body
        ids = []
        for m in data or []:
            mid = m.get("id") if isinstance(m, dict) else str(m)
            if mid:
                ids.append(str(mid))
        return {"ok": True, "messages": [], "provider": provider,
                "models": ids}

    def _cmd_llm_status(self, payload: dict) -> dict:
        """What model will the next run use? Key never returned."""
        from .llm import all_providers
        if self.llm_provider:
            return {"ok": True,
                    "real_llm": self.real_llm,
                    "llm": {"provider": self.llm_provider,
                            "model": self.llm_model, "key_set": True,
                            "persisted": True,
                            **({"stale": True,
                                "hint": "这个自定义厂商是在旧进程里注册的，重启后找不到它的接口地址了。请在设置里重新填一次接口地址（base_url），key 还在不用重填。"}
                               if getattr(self, "_llm_orphan", False) else {})},
                    "providers": sorted(all_providers())}
        return {"ok": True, "llm": None, "providers": sorted(all_providers())}

    def _cmd_get_spec(self, payload: dict) -> dict:
        spec = self._require_spec()
        self.say("user", "get_spec")
        result = self._ok("当前 spec：\n```json\n"
                        + json.dumps(spec, ensure_ascii=False, indent=2)
                        + "\n```")
        result["input"] = self.default_input or {}
        return result

    def _cmd_add_node(self, payload: dict) -> dict:
        spec = self._require_spec()
        name, cfg = payload.get("name"), payload.get("node")
        if not name or not isinstance(cfg, dict) or "type" not in cfg:
            raise ValueError('需要 {"name": "...", "node": {"type": "llm"|...}}；'
                             f"节点类型：{NODE_TYPES}")
        if str(cfg["type"]) not in NODE_TYPES:
            raise ValueError(f"节点类型 {cfg['type']!r} 不认识；可用：{NODE_TYPES}")
        if name in spec["nodes"]:
            raise ValueError(f"节点 {name!r} 已存在，用 set_node 覆盖")
        self.say("user", f"add_node {name} type={cfg['type']}")
        before = json.loads(json.dumps(spec, ensure_ascii=False))
        spec["nodes"][str(name)] = cfg
        d = self._spec_diff(before, spec)
        return self._compile_ok(f"已添加节点 {name!r}（{cfg['type']}）" + ("\n" + d if d else ""))

    def _cmd_set_node(self, payload: dict) -> dict:
        spec = self._require_spec()
        name, cfg = payload.get("name"), payload.get("node")
        if not name or not isinstance(cfg, dict):
            raise ValueError('需要 {"name": "...", "node": {...完整节点配置...}}')
        if name not in spec["nodes"]:
            raise ValueError(f"节点 {name!r} 不存在，用 add_node 添加")
        self.say("user", f"set_node {name}")
        before = json.loads(json.dumps(spec, ensure_ascii=False))
        spec["nodes"][str(name)] = cfg
        d = self._spec_diff(before, spec)
        return self._compile_ok(f"已更新节点 {name!r}" + ("\n" + d if d else ""))

    def _cmd_remove_node(self, payload: dict) -> dict:
        spec = self._require_spec()
        name = payload.get("name")
        if name not in spec.get("nodes", {}):
            raise ValueError(f"节点 {name!r} 不存在")
        self.say("user", f"remove_node {name}")
        before = json.loads(json.dumps(spec, ensure_ascii=False))
        del spec["nodes"][name]
        spec["edges"].pop(name, None)
        for src, tgt in list(spec["edges"].items()):
            if tgt == name:
                del spec["edges"][src]
            elif isinstance(tgt, dict):
                then = tgt.get("then", {})
                for k, v in list(then.items()):
                    if v == name:
                        del then[k]
        d = self._spec_diff(before, spec)
        return self._compile_ok(f"已删除节点 {name!r} 及其关联边" + ("\n" + d if d else ""))

    def _cmd_set_entry(self, payload: dict) -> dict:
        spec = self._require_spec()
        entry = payload.get("entry")
        if entry not in spec.get("nodes", {}):
            raise ValueError(f"{entry!r} 不是已声明的节点")
        self.say("user", f"set_entry {entry}")
        before = json.loads(json.dumps(spec, ensure_ascii=False))
        spec["entry"] = entry
        d = self._spec_diff(before, spec)
        return self._compile_ok(f"入口改为 {entry!r}" + ("\n" + d if d else ""))

    def _cmd_set_edge(self, payload: dict) -> dict:
        spec = self._require_spec()
        src, tgt = payload.get("from"), payload.get("to")
        if not src:
            raise ValueError('需要 {"from": "节点", "to": "节点" | "__end__"'
                             ' | {"condition": ..., "then": {...}}}')
        self.say("user", f"set_edge {src} → {json.dumps(tgt, ensure_ascii=False)}")
        before = json.loads(json.dumps(spec, ensure_ascii=False))
        if tgt is None:
            spec["edges"].pop(src, None)
        else:
            spec["edges"][str(src)] = tgt
        d = self._spec_diff(before, spec)
        tgt_txt = "?" if tgt is None else (tgt if isinstance(tgt, str) else "条件分支")
        return self._compile_ok(f"已设置边 {src!r} → {tgt_txt}" + ("\n" + d if d else ""))

    def _cmd_remove_edge(self, payload: dict) -> dict:
        spec = self._require_spec()
        src = payload.get("from")
        if src not in spec.get("edges", {}):
            raise ValueError(f"{src!r} 没有出边")
        self.say("user", f"remove_edge {src}")
        before = json.loads(json.dumps(spec, ensure_ascii=False))
        del spec["edges"][src]
        d = self._spec_diff(before, spec)
        return self._compile_ok(f"已删除 {src!r} 的出边" + ("\n" + d if d else ""))

    @staticmethod
    def _spec_diff(old: dict | None, new: dict) -> str:
        """Plain-language summary of what a spec-editing command changed."""
        if not old:
            return ""
        lines = []
        o_n, n_n = old.get("nodes") or {}, new.get("nodes") or {}
        for nm in sorted(set(n_n) - set(o_n)):
            lines.append(f"+ 节点 {nm}（{n_n[nm].get('type')}）")
        for nm in sorted(set(o_n) - set(n_n)):
            lines.append(f"- 节点 {nm}")
        for nm in sorted(set(o_n) & set(n_n)):
            if o_n[nm] != n_n[nm]:
                lines.append(f"~ 节点 {nm} 已更新")
        o_e, n_e = old.get("edges") or {}, new.get("edges") or {}
        for e in sorted(set(n_e) - set(o_e)):
            t = n_e[e]
            tgt = t if isinstance(t, str) else "条件分支"
            lines.append(f"+ 边 {e} → {tgt}")
        for e in sorted(set(o_e) - set(n_e)):
            lines.append(f"- 边 {e}")
        for e in sorted(set(o_e) & set(n_e)):
            if o_e[e] != n_e[e]:
                lines.append(f"~ 边 {e} 已改")
        if old.get("entry") != new.get("entry"):
            lines.append(f"~ 入口 → {new.get('entry')}")
        o_c, n_c = old.get("state") or {}, new.get("state") or {}
        for c in sorted(set(n_c) - set(o_c)):
            lines.append(f"+ 通道 {c}")
        if not lines:
            return ""
        return "\n".join(lines)

    def _compile_ok(self, note: str) -> dict:
        """Compile to fail loudly on a broken graph, then confirm."""
        dsl.build_graph(self.spec or {})  # raises SpecError → _fail shows it
        return self._ok(note)

    @staticmethod
    def _natural_input(spec: dict, inputs: dict) -> dict:
        """Map a bare user message onto the orchestration's input channel.

        The composer is plain chat — the user types text, not JSON. If the
        frontend sent {"question": ...} (or we fall back to the default input)
        and `question` is not a declared channel, rename it to the FIRST
        declared state channel so any template runs from the user's words.
        Explicit multi-field JSON input passes through untouched.
        """
        if not inputs:
            return inputs
        declared = spec.get("state") or {}
        if not declared:
            return inputs
        if set(inputs) == {"question"} and "question" not in declared:
            # an INPUT channel is one no node writes via a transform `set`
            written = set()
            for cfg in (spec.get("nodes") or {}).values():
                written |= set(cfg.get("set") or {})
            def is_text_channel(c: str) -> bool:
                # a str channel accepts chat text; list/add reducers would try
                # to concatenate a string onto a list and crash the run
                decl = declared[c]
                base = decl[0] if isinstance(decl, list) else decl
                return base == "str"
            candidates = [c for c in sorted(declared)
                          if c not in written and is_text_channel(c)]
            if not candidates:
                candidates = [c for c in sorted(declared) if is_text_channel(c)]
            first = candidates[0] if candidates else sorted(declared)[0]
            return {first: inputs["question"]}
        return inputs

    def _cmd_run(self, payload: dict) -> dict:
        spec = self._require_spec()
        raw_input = payload.get("input")
        if isinstance(raw_input, str):
            raw_input = {"question": raw_input}
        inputs = self._natural_input(spec, raw_input or {})
        inputs = {**(self.default_input or {}), **inputs}
        self.say("user", f"run input={json.dumps(inputs, ensure_ascii=False)}")
        os.makedirs(self.trace_dir, exist_ok=True)
        result, trace_path, record = runs.run_spec(
            spec, inputs, trace_dir=self.trace_dir,
            provider=self.llm_provider, model=self.llm_model,
            key=self.llm_key, real_llm=self.real_llm)
        self.runs.append(record)
        line = runs.format_result_line(result, trace_path)
        self.say("assistant", line, {"run": record})
        reply = {"ok": result.status == "complete", "messages": self.messages[-1:],
                 "spec": self.spec, "runs": self.runs, "trace": trace_path,
                 "run_id": result.run_id}
        if result.status == "interrupted":
            # Human approval gate: surface the pending question as a dedicated
            # message so the UI can render approve/reject buttons.
            ckpt_id = result.checkpoints[-1].checkpoint_id if result.checkpoints else None
            intr = (result.state or {}).get("__interrupt__") or {}
            question = None
            if isinstance(intr, dict):
                pl = intr.get("payload") or intr.get("data") or {}
                question = pl.get("question") if isinstance(pl, dict) else None
            if not question:
                question = "该编排在此暂停，等待人工审批。"
            self.say("assistant", "⏸ **等待人工审批**\n" + str(question),
                     {"decision": True, "checkpoint_id": ckpt_id, "run": record})
            reply["messages"] = self.messages[-1:]
            reply["decision"] = True
            reply["checkpoint_id"] = ckpt_id
        return reply



    def _cmd_resume(self, payload: dict) -> dict:
        """Approve/reject a paused run: {"cmd":"resume","checkpoint_id":...,
        "decision":"approve"|"reject"}. Approve resumes with an empty payload;
        reject resumes with decision=rejected written into the run."""
        checkpoint_id = payload.get("checkpoint_id")
        decision = str(payload.get("decision") or "approve").strip().lower()
        if decision not in ("approve", "reject"):
            raise ValueError('decision 必须是 "approve" 或 "reject"')
        if not checkpoint_id:
            raise ValueError("缺 checkpoint_id ， 它在 interrupt 提示里给出")
        from .checkpoint import CheckpointStore
        store_probe = CheckpointStore(os.path.join(self.trace_dir, "checkpoints"))
        if store_probe.load(checkpoint_id) is None:
            raise FileNotFoundError(f"找不到检查点 {checkpoint_id}")
        spec = self.spec or {}
        state = spec.get("state") or {}
        pay: dict[str, Any] = {}
        for chan in state:
            if chan.endswith("decision"):  # approval template, possibly merged with a prefix
                pay[chan] = "approved" if decision == "approve" else "rejected"
        result, trace_path, record = runs.resume_spec(
            spec, checkpoint_id, pay or None, trace_dir=self.trace_dir)
        self.runs.append(record)
        prefix = f"已{'批准' if decision == 'approve' else '拒绝'}并继续运行"
        line = runs.format_result_line(result, trace_path, prefix=prefix)
        self.say("assistant", line, {"run": record})
        reply = {"ok": result.status == "complete", "messages": self.messages[-1:],
                 "spec": self.spec, "runs": self.runs, "trace": trace_path,
                 "run_id": result.run_id}
        if result.status == "interrupted":
            reply["decision"] = True
        return reply

    def _cmd_fork(self, payload: dict) -> dict:
        """Time-travel fork from any historical checkpoint:
        {"cmd":"fork","checkpoint_id":...,"patch":{...},"next_nodes":[...],"provider":...,"model":...}.
        Creates a new branch trace without mutating the original run."""
        checkpoint_id = str(payload.get("checkpoint_id") or "").strip()
        if not checkpoint_id:
            raise ValueError("缺 checkpoint_id（可在 Lens 的检查点面板选择某一步分叉）")
        patch = payload.get("patch")
        if patch is not None and not isinstance(patch, dict):
            raise ValueError("patch 必须是 JSON 对象（{通道名: 新值}）")
        next_nodes = payload.get("next_nodes")
        if next_nodes is not None:
            if not isinstance(next_nodes, list) or not all(isinstance(n, str) for n in next_nodes):
                raise ValueError("next_nodes 必须是节点名字符串列表")
        spec = self._require_spec()
        provider = payload.get("provider") if "provider" in payload else self.llm_provider
        model = payload.get("model") if "model" in payload else self.llm_model
        key = payload.get("key") if "key" in payload else self.llm_key
        result, trace_path, record = runs.fork_spec(
            spec,
            checkpoint_id,
            patch,
            next_nodes=next_nodes,
            trace_dir=self.trace_dir,
            provider=provider,
            model=model,
            key=key,
            real_llm=self.real_llm,
        )
        parent_run = str(payload.get("from_run_id") or record.get("parent_run_id") or "")
        if parent_run:
            record["parent_run_id"] = parent_run
        self.runs.append(record)
        patch_note = f"（注入 {len(patch)} 个通道）" if patch else ""
        line = runs.format_result_line(
            result, trace_path, prefix=f"已从检查点 {checkpoint_id} 分叉运行{patch_note}"
        )
        self.say("assistant", line, {
            "run": record,
            "forked_from": checkpoint_id,
            "parent_run_id": parent_run,
        })
        reply = {
            "ok": result.status in ("complete", "interrupted"),
            "messages": self.messages[-1:],
            "spec": self.spec,
            "runs": self.runs,
            "trace": trace_path,
            "run_id": result.run_id,
            "forked_from": checkpoint_id,
            "parent_run_id": parent_run,
        }
        if result.status == "interrupted":
            reply["decision"] = True
            reply["checkpoint_id"] = (
                result.checkpoints[-1].checkpoint_id if result.checkpoints else None
            )
        return reply

    def _cmd_validate_spec(self, payload: dict) -> dict:
        """Read-only compile-time check of a spec without running it.

        Used by the visual canvas builder to surface SpecError paths and
        highlight the offending node/edge before applying.
        """
        import copy
        import re as _re

        raw = payload.get("spec")
        spec = copy.deepcopy(raw) if isinstance(raw, dict) else copy.deepcopy(self.spec or {})
        for k in ("desc", "desc_en", "input"):
            spec.pop(k, None)
        try:
            g = dsl.build_graph(
                spec,
                llm_spec=f"{self.llm_provider}:{self.llm_model}" if self.llm_provider else None,
                spec_dir=runs.SPEC_DIR,
                trace_dir=self.trace_dir,
            )
            g.compile()
        except Exception as exc:  # noqa: BLE001
            err = str(exc)
            m = _re.search(r"\b(?:nodes|edges)\.([A-Za-z0-9_-]+)", err)
            return {
                "ok": False,
                "valid": False,
                "error": err,
                "node": m.group(1) if m else None,
            }
        return {
            "ok": True,
            "valid": True,
            "nodes": len(spec.get("nodes") or {}),
            "channels": len(spec.get("state") or {}),
        }

    def _cmd_eval(self, payload: dict) -> dict:
        """Run a batch of regression test cases against the current spec:
        {"cmd":"eval","cases":[{"name":...,"input":{...},"expect":{...}}]}."""
        from .eval import run_eval

        spec = self._require_spec()
        cases = payload.get("cases")
        if not isinstance(cases, list) or not cases:
            raise ValueError("eval 需要非空的 cases 数组")
        report = run_eval(
            spec,
            cases,
            trace_dir=self.trace_dir,
            provider=self.llm_provider,
            model=self.llm_model,
            key=self.llm_key,
            real_llm=self.real_llm,
            base_dir=self.trace_dir,
        )
        for item in report.results:
            if item.record:
                self.runs.append(item.record)
        summary = f"批量回归完成：{report.passed}/{report.total} 通过" + (
            f"（{report.failed} 失败）" if report.failed else ""
        )
        self.say("assistant", summary, {"eval": report.to_dict()})
        return {
            "ok": True,
            "messages": self.messages[-1:],
            "spec": self.spec,
            "runs": self.runs,
            "eval": report.to_dict(),
            "trace": report.results[-1].trace if report.results else None,
            "run_id": report.results[-1].run_id if report.results else None,
        }



    # -- saved orchestrations -------------------------------------------
    def _saved_dir(self) -> str:
        d = os.path.join(self.trace_dir, "saved")
        os.makedirs(d, exist_ok=True)
        return d

    def _overrides_path(self) -> str:
        return os.path.join(self.trace_dir, "template_overrides.json")

    def _load_overrides(self) -> dict:
        try:
            with open(self._overrides_path(), encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return {}

    def _save_overrides(self, ov: dict) -> None:
        with open(self._overrides_path(), "w", encoding="utf-8") as fh:
            json.dump(ov, fh, ensure_ascii=False, indent=2)

    def _safe_name(self, name: str) -> str:
        import re as _re
        n = _re.sub(r"[^\w\u4e00-\u9fff-]+", "-", str(name).strip()).strip("-")
        if not n:
            raise ValueError("编排名只能用中文/字母/数字/连字符")
        return n[:40]

    def _cmd_load_spec(self, payload: dict) -> dict:
        """Replace the whole current spec (used by the lens drag-drop builder)."""
        import copy
        spec = copy.deepcopy(payload.get("spec") or {})
        for k in ("desc", "desc_en", "input"):
            spec.pop(k, None)  # studio metadata, not spec fields
        if not spec.get("nodes"):
            raise ValueError("spec 里没有 nodes")
        if not spec.get("entry"):
            spec["entry"] = sorted(spec["nodes"])[0]
        if not spec.get("state"):
            # derive channels from node writes + default input (all str)
            chans: dict[str, str] = {}
            for node in spec["nodes"].values():
                for k in (node.get("set") or {}):
                    if k.isidentifier():
                        chans[k] = "str"
            for k in (payload.get("input") or {}):
                if isinstance(k, str) and k.isidentifier():
                    chans[k] = "str"
            if chans:
                spec["state"] = chans
        self.default_input = payload.get("input") or {}
        self.spec = spec
        self.runs = []
        self.say("user", "load_spec builder")
        n, e = len(spec["nodes"]), len(spec.get("edges") or {})
        return self._ok(f"已从拖拽画布载入编排：{n} 个节点、{e} 条边，入口 {spec['entry']}。\n可直接 运行，或点「保存」存为模板。")

    def _cmd_merge_template(self, payload: dict) -> dict:
        """Merge a template (or saved orchestration) into the CURRENT spec as a
        reusable sub-block: every node/channel gets a `<prefix>_` namespace so
        names cannot collide, then an optional `wire` connects the two halves.
        The merged graph stays one ordinary spec — no new kernel concept."""
        import copy
        spec = self._require_spec()
        name = payload.get("template")
        prefix = self._safe_name(payload.get("prefix") or name or "part")
        all_tpls = self._all_templates()
        if name not in all_tpls:
            raise ValueError(f"没有叫 {name!r} 的模板，无法合并，"
                             f"可用：{', '.join(sorted(all_tpls))}")
        src = copy.deepcopy(all_tpls[name])
        src.pop("desc", None); src.pop("desc_en", None); src.pop("cat", None); src.pop("_plugin", None); src.pop("_layout", None)
        spec.pop("_layout", None)
        src_input = src.pop("input", {}) or {}
        if not spec.get("nodes"):
            raise ValueError("当前还没有编排，先 init 一个模板再合并")
        # state channels: copy source channels under prefixed names
        chan_map: dict[str, str] = {}
        for ch in (src.get("state") or {}):
            chan_map[ch] = f"{prefix}_{ch}"
        for ch, typ in (src.get("state") or {}).items():
            new = f"{prefix}_{ch}"
            if new in (spec.get("state") or {}) and spec["state"][new] != typ:
                raise ValueError(f"合并冲突：通道 {new!r} 已存在且类型不同")
            spec.setdefault("state", {})[new] = typ
        # nodes: rename node ids AND their internal channel references
        node_map: dict[str, str] = {}
        for nm, cfg in (src.get("nodes") or {}).items():
            node_map[nm] = f"{prefix}_{nm}"
        for old_nm, cfg in (src.get("nodes") or {}).items():
            cfg = json.loads(json.dumps(cfg, ensure_ascii=False))  # deep copy
            # rename channel references inside the node config
            blob = json.dumps(cfg, ensure_ascii=False)
            for old, new in sorted(chan_map.items(), key=lambda kv: -len(kv[0])):
                blob = blob.replace(json.dumps(old, ensure_ascii=False),
                                    json.dumps(new, ensure_ascii=False))
                # declarative templates: {chan} references inside set strings
                blob = blob.replace("{" + old + "}", "{" + new + "}")
            cfg = json.loads(blob)
            spec["nodes"][node_map[old_nm]] = cfg
        # edges: rename sources/targets, keep conditional maps
        def _map_target(t):
            if isinstance(t, dict):
                then = {k: _map_target(v) for k, v in (t.get("then") or {}).items()}
                out = dict(t)
                out["then"] = then
                return out
            if t in node_map:
                return node_map[t]
            return t  # __end__ or a host-side node
        for src_nm, tgt in (src.get("edges") or {}).items():
            tgt2 = _map_target(tgt)
            # remap map/subgraph internal channel keys via chan_map on dicts
            if isinstance(tgt2, str) and tgt2 in chan_map:
                tgt2 = chan_map[tgt2]
            spec.setdefault("edges", {})[node_map[src_nm]] = tgt2
        # entry: host keeps its own; store the merged half's entry for wiring
        src_entry = node_map.get(src.get("entry") or "", "")
        # wire: optional {from: hostNode, to: "<prefix>_firstNode"} etc.
        wire = payload.get("wire") or {}
        if wire:
            frm, to = wire.get("from"), wire.get("to")
            if frm not in spec["nodes"]:
                raise ValueError(f"wire.from {frm!r} 不是当前编排的节点")
            to = node_map.get(to, to)
            if to != "__end__" and to not in spec["nodes"]:
                raise ValueError(f"wire.to {to!r} 不是任何已合并/现有节点")
            spec.setdefault("edges", {})[frm] = to
        # merged template's default inputs come along under prefixed names
        for ch, val in src_input.items():
            spec.setdefault("input", {})[chan_map.get(ch, ch)] = val
            if isinstance(self.default_input, dict):
                self.default_input.setdefault(chan_map.get(ch, ch), val)
        self.say("user", f"merge_template {name} prefix={prefix}")
        before = json.loads(json.dumps(spec, ensure_ascii=False))
        n_added = len(node_map)
        note = (f"已合并模板 **{name}**（前缀 `{prefix}_`）：+{n_added} 节点、"
                f"+{len(chan_map)} 通道。子编排入口 `{src_entry}`。")
        if wire:
            note += f"\n接线：{wire.get('from')} → {wire.get('to')}。"
        d = self._spec_diff(before, spec)
        if d:
            note += "\n" + d
        note += "\n编译通过，可直接 运行。"
        return self._compile_ok(note)

    def _cmd_save_orchestration(self, payload: dict) -> dict:
        """Save the current spec (plus its default input) as a named,
        user-created orchestration. Shows up in the sidebar as a runnable
        template alongside the built-ins."""
        spec = self._require_spec()
        name = self._safe_name(payload.get("name") or "")
        desc = str(payload.get("desc") or "自定义编排").strip() or "自定义编排"
        record = {"name": name, "desc": desc, "desc_en": desc,
                  "template": "saved", "spec": spec,
                  "input": self.default_input or {}, "ts": time.time()}
        path = os.path.join(self._saved_dir(), f"{name}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(record, fh, ensure_ascii=False, indent=2)
        self.say("user", f"save_orchestration {name}")
        n_nodes = len(spec.get("nodes") or {})
        return self._ok(f"已保存编排 **{name}**（{n_nodes} 个节点）\n"
                        "侧栏「我的编排」里可以随时再次运行。")

    def _cmd_list_orchestrations(self, payload: dict) -> dict:
        d = self._saved_dir()
        out = []
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".json"):
                try:
                    with open(os.path.join(d, fn), encoding="utf-8") as fh:
                        r = json.load(fh)
                    out.append({"name": r.get("name"), "desc": r.get("desc", ""),
                                "input": r.get("input", {}), "ts": r.get("ts")})
                except Exception:  # noqa: BLE001
                    continue
        return {"ok": True, "orchestrations": out, "spec": self.spec,
                "runs": self.runs}

    def _cmd_delete_orchestration(self, payload: dict) -> dict:
        name = self._safe_name(payload.get("name") or "")
        path = os.path.join(self._saved_dir(), f"{name}.json")
        if not os.path.isfile(path):
            raise FileNotFoundError(f"没有名为 {name} 的已保存编排")
        os.remove(path)
        self.say("user", f"delete_orchestration {name}")
        return self._ok(f"已删除编排 **{name}**。")

    def _cmd_add_tool(self, payload: dict) -> dict:
        """Register a custom tool into the current spec.

        {"name":"rev","desc":"把字符串倒过来","code":"return arg[::-1]"}
        without "code": the configured LLM writes the code from "desc"
        (needs a real provider; mock answers are not code).
        """
        spec = self._require_spec()
        name = str(payload.get("name") or "").strip()
        desc = str(payload.get("desc") or "").strip()
        code = str(payload.get("code") or "").strip()
        if not name:
            raise ValueError("需要工具名：{\"name\": \"rev\", \"code\": \"return arg[::-1]\"}")
        if not code:
            if not desc:
                raise ValueError("给这个工具一句描述（desc）或直接贴代码（code）")
            code = self._generate_tool_code(name, desc)
        if not code.startswith("return ") and not code.startswith("raise "):
            code = "return " + code if "\n" not in code else code
        self.say("user", f"add_tool {name}")
        before = json.loads(json.dumps(spec, ensure_ascii=False))
        spec.setdefault("tools", {})[name] = {"code": code}
        # every tool_loop node can now call it; make sure one exists so the
        # tool is reachable, wiring it after the entry llm node when possible
        if not any((n or {}).get("type") == "tool_loop"
                   for n in (spec.get("nodes") or {}).values()):
            raise ValueError("当前编排没有 tool_loop 节点，自定义工具要靠它被调用；"
                             "可以先 init llm_tool_loop 或合并一个工具循环进来")
        d = self._spec_diff(before, spec)
        return self._compile_ok(
            f"已添加工具 {name!r}（模型可以 TOOL: {name} | 参数 来调用）"
            + (f"\n代码：\n```python\n{code}\n```" if code else "")
            + (f"\n{desc}" if desc else "") + ("\n" + d if d else ""))

    def _generate_tool_code(self, name: str, desc: str) -> str:
        """Ask the configured provider to write the tool body from a description."""
        if not self.llm_provider:
            raise ValueError(
                "自动生成代码需要真实模型，请先在设置里保存厂商和 API key；"
                "或者直接把代码贴给我（{\"code\": \"...python...\"}）")
        import os as _os
        _os.environ[f"{self.llm_provider.upper()}_API_KEY"] = self.llm_key or ""
        from .llm import Message, load_llm
        llm = load_llm(f"{self.llm_provider}:{self.llm_model}")
        prompt = (f"写一个 Python 函数体（只有一个参数 arg，字符串，返回字符串）。"
                  f"工具名 {name}，功能：{desc}。"
                  f"只输出函数体代码本身，不要解释、不要 def、不要 markdown。")
        resp = llm.complete([Message(role="user", content=prompt)])
        text = (resp.text or "").strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("python"): text = text[6:]
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("def ")]
        return "\n".join(lines).strip()

    def _cmd_remove_tool(self, payload: dict) -> dict:
        spec = self._require_spec()
        name = str(payload.get("name") or "")
        if name not in (spec.get("tools") or {}):
            raise ValueError(f"工具 {name!r} 不存在；现有：{sorted(spec.get('tools') or {})}")
        self.say("user", f"remove_tool {name}")
        before = json.loads(json.dumps(spec, ensure_ascii=False))
        del spec["tools"][name]
        d = self._spec_diff(before, spec)
        return self._compile_ok(f"已删除工具 {name!r}" + ("\n" + d if d else ""))

    def _cmd_list_tools(self, payload: dict) -> dict:
        spec = self._require_spec()
        tools = spec.get("tools") or {}
        rows = []
        for name, ref in tools.items():
            code = ref.get("code") if isinstance(ref, dict) else None
            rows.append({"name": name,
                         "kind": "code" if code else str(ref),
                         "code": code or ""})
        self.say("assistant", f"当前编排的工具：{', '.join(sorted(tools)) if tools else '（还没有工具）'}",
                 {"tools": rows})
        return {"ok": True, "messages": self.messages[-1:], "tools": rows,
                "spec": self.spec, "runs": self.runs,
                "cur": getattr(self, "cur_template", None)}

    def _cmd_generate_tool_code(self, payload: dict) -> dict:
        """Write a tool body from a description; returns the code for the editor."""
        name = str(payload.get("name") or "").strip()
        desc = str(payload.get("desc") or "").strip()
        if not name or not desc:
            raise ValueError("需要 name 和 desc")
        code = self._generate_tool_code(name, desc)
        self.say("assistant", f"已为 {name!r} 生成代码：\n```python\n{code}\n```")
        return {"ok": True, "code": code, "messages": self.messages[-1:],
                "spec": self.spec, "runs": self.runs,
                "cur": getattr(self, "cur_template", None)}

    # -- backwards-compat module loaders (commands now live in each plugin) --
    @staticmethod
    def _kb_db() -> tuple[dict, Any]:
        import importlib.util as _iu
        here = os.path.dirname(os.path.abspath(__file__))
        spec = _iu.spec_from_file_location(
            "lens_kb_mod", os.path.join(here, "plugins", "kb", "kb.py"))
        mod = _iu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod._load(), mod

    @staticmethod
    def _stock_mods():
        import importlib.util as _iu
        import sys as _sys
        here = os.path.dirname(os.path.abspath(__file__))
        base = os.path.join(here, "plugins", "stock_investor")
        mods = []
        for name in ("data", "portfolio"):
            key = f"_lens_stock_investor_{name}"
            mod = _sys.modules.get(key)
            if mod is None:
                spec = _iu.spec_from_file_location(key, os.path.join(base, f"{name}.py"))
                mod = _iu.module_from_spec(spec)
                _sys.modules[key] = mod
                spec.loader.exec_module(mod)
            mods.append(mod)
        return mods[0], mods[1]

    # -- conversation variables (UI: settings → plugins → 会话变量) ------------
    def _cmd_vars(self, payload: dict) -> dict:
        """List persisted conversation variables for the manager panel."""
        from .dsl import load_vars, vars_path
        vars_now = load_vars()
        return {"ok": True, "vars": vars_now, "path": vars_path(),
                "spec": self.spec, "runs": self.runs}

    def _cmd_var_set(self, payload: dict) -> dict:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("var_set 需要 name 字段")
        from .dsl import load_vars, save_vars
        vars_now = load_vars()
        vars_now[name] = payload.get("value", "")
        save_vars(vars_now)
        self.say("user", f"var_set {name}")
        return self._ok(f"会话变量 **{name}** 已更新。")

    def _cmd_var_delete(self, payload: dict) -> dict:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("var_delete 需要 name 字段")
        from .dsl import load_vars, save_vars
        vars_now = load_vars()
        if name in vars_now:
            del vars_now[name]
            save_vars(vars_now)
        self.say("user", f"var_delete {name}")
        return self._ok(f"会话变量 **{name}** 已删除。")

    # -- DSH plugin lifecycle (list / inspect / toggle / install / uninstall / reload / doctor / config) --
    def _cmd_plugins(self, payload: dict) -> dict:
        """List installed plugins (DSH-style capability packs)."""
        from .plugins import registry
        reg = registry()
        return {
            "ok": True,
            "plugins": reg.listing(),
            "widgets": reg.widgets(),
            "commands": sorted(reg.commands().keys()),
            "errors": reg.load_errors(),
            "spec": self.spec,
            "runs": self.runs,
        }

    def _cmd_plugin_info(self, payload: dict) -> dict:
        """One plugin's full manifest + effect ledger (dsh plugin inspect)."""
        from .plugins import registry
        name = str(payload.get("name") or "")
        reg = registry()
        try:
            info = reg.inspect_plugin(name)
        except KeyError:
            raise ValueError(
                f"未知插件 {name!r}；可用：{[p['name'] for p in reg.listing()]}"
            ) from None
        out = self._ok(info["manifest"])
        out["plugin"] = info
        return out

    def _cmd_plugin_toggle(self, payload: dict) -> dict:
        name = str(payload.get("name") or "")
        enabled = bool(payload.get("enabled"))
        cascade = bool(payload.get("cascade"))
        from .plugins import registry
        reg = registry()
        try:
            changed = reg.set_enabled(name, enabled, cascade=cascade)
        except KeyError:
            raise ValueError(
                f"未知插件 {name!r}；可用：{[p['name'] for p in reg.listing()]}"
            ) from None
        self.say("user", f"plugin_toggle {name}={enabled}")
        plug = reg.plugins[name]
        extra_note = f"（级联变更：{', '.join(changed)}）" if len(changed) > 1 else ""
        note = (
            f"插件已启用：**{name}**{extra_note}\n{plug.desc}"
            if enabled
            else f"插件已停用：**{name}**{extra_note}（其工具、模板与命令已通过 Effect 回滚卸载）"
        )
        out = self._ok(note)
        out["changed"] = changed
        out["plugins"] = reg.listing()
        return out

    def _cmd_plugin_install(self, payload: dict) -> dict:
        """Install a ``.lenspkg``/``.zip`` (base64 upload or local path) or directory."""
        import base64
        from .plugins import registry
        reg = registry()
        b64 = payload.get("archive_b64")
        local_path = str(payload.get("path") or "").strip()
        filename = str(payload.get("filename") or "bundle.lenspkg")
        if b64:
            raw = base64.b64decode(str(b64))
            info = reg.install(raw, filename=filename)
        elif local_path:
            info = reg.install(local_path)
        else:
            raise ValueError("plugin_install 需要 archive_b64（.lenspkg/.zip）或本地 path")
        self.say("user", f"plugin_install {info['name']}@{info['version']}")
        prov = info.get("provides") or {}
        summary = (
            f"已安装并激活插件：**{info['name']}** v{info['version']}（{info['effects']} 个可逆 Effect："
            f"工具 {len(prov.get('tools', []))} / 节点 {len(prov.get('node_types', []))} / "
            f"模板 {len(prov.get('templates', []))} / 命令 {len(prov.get('commands', []))}）。"
        )
        out = self._ok(summary)
        out["plugin"] = info
        out["plugins"] = reg.listing()
        return out

    def _cmd_plugin_uninstall(self, payload: dict) -> dict:
        """Uninstall a user-installed plugin after reversing its Effect ledger."""
        from .plugins import registry
        name = str(payload.get("name") or "").strip()
        cascade = bool(payload.get("cascade"))
        if not name:
            raise ValueError("plugin_uninstall 需要 name 字段")
        reg = registry()
        try:
            res = reg.uninstall(name, cascade=cascade)
        except KeyError:
            raise ValueError(f"未知插件 {name!r}") from None
        self.say("user", f"plugin_uninstall {name}")
        out = self._ok(f"已卸载用户插件：**{name}**（所有注册项已逆序回滚）。")
        out["result"] = res
        out["plugins"] = reg.listing()
        return out

    def _cmd_plugin_reload(self, payload: dict) -> dict:
        """Rescan all plugin directories and reload active packs."""
        from .plugins import registry
        reg = registry()
        loaded = reg.reload()
        self.say("user", "plugin_reload")
        out = self._ok(f"已重新扫描并激活 {len(loaded)} 个插件：{', '.join(loaded) or '无'}。")
        out["plugins"] = reg.listing()
        out["errors"] = reg.load_errors()
        return out

    def _cmd_plugin_doctor(self, payload: dict) -> dict:
        """Audit installed plugins (manifest refs, injects, template compilation)."""
        from .plugins import registry
        report = registry().doctor()
        msg = (
            f"插件体检通过：共检查 {report['checked']} 个插件，0 项异常。"
            if report["ok"]
            else f"插件体检发现 {len(report['issues'])} 项问题："
            + "；".join(f"{x['plugin']}: {x['message']}" for x in report["issues"][:5])
        )
        out = self._ok(msg)
        out["doctor"] = report
        return out

    def _cmd_plugin_config(self, payload: dict) -> dict:
        """Update persisted per-plugin configuration."""
        from .plugins import registry
        name = str(payload.get("name") or "").strip()
        patch = payload.get("config")
        if not name or not isinstance(patch, dict):
            raise ValueError("plugin_config 需要 name 和 config 对象")
        cfg = registry().set_config(name, patch)
        self.say("user", f"plugin_config {name}")
        out = self._ok(f"已更新插件 **{name}** 的配置并热重激活。")
        out["config"] = cfg
        out["plugins"] = registry().listing()
        return out

def create_session(trace_dir: str | None = None) -> StudioSession:
    return StudioSession(trace_dir or os.environ.get("LENS_TRACE_DIR") or TRACE_DIR)


#: The process-wide session (single user by design — DESIGN §10).
_SESSION: StudioSession | None = None


def get_session() -> StudioSession:
    global _SESSION
    if _SESSION is None:
        _SESSION = create_session()
    return _SESSION
