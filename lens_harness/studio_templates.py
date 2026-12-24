"""Built-in Studio templates and their post-load wiring.

Split out of :mod:`lens_harness.studio` so the session/command logic is not
buried under a 340-line literal. The dict is the single source of truth for
the shipped templates; ``studio.py`` re-exports it as ``_TEMPLATES`` and the
plugin registry layers user templates on top via ``StudioSession._all_templates``.
"""

from __future__ import annotations

import json
import os
from typing import Any

TEMPLATES: dict[str, dict[str, Any]] = {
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

def wire_master_router() -> None:
    """Fill master_router's inline subgraph specs now that TEMPLATES is complete."""
    mr = TEMPLATES["master_router"]
    for key, node in (("llm_tool_loop", "llm_tool_loop"), ("kb_rag", "kb_rag"),
                      ("plan_execute", "plan_execute")):
        mr["nodes"][node]["spec"] = dict(TEMPLATES[key])


def load_flagship_packs() -> None:
    """Register shipped Application Packs from examples/ into Studio templates (Layer 3)."""
    oee_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "examples", "oee_investigation", "oee_flow.json",
    )
    if os.path.isfile(oee_path):
        try:
            with open(oee_path, encoding="utf-8") as fh:
                spec = json.load(fh)
            TEMPLATES["oee_investigation"] = {
                "cat": "制造业应用",
                "desc": "制造业 OEE 异常调查（旗舰闭环应用）：三路并行诊断稼动率/性能率/良率 → 根因与风险分级 → 低风险自动微调或高风险停线审批（支持 Replay / Fork 反事实 / Diff / Eval 完整闭环）",
                "desc_en": "Manufacturing OEE Anomaly Investigation (flagship pack): 3-way parallel A/P/Q diagnostics -> root cause & risk triage -> auto-tune or supervisor approval (full Replay/Fork/Diff/Eval loop).",
                "input": {"question": "调查 LINE-3 产线 OEE 突然下跌原因"},
                **spec,
            }
        except Exception:  # noqa: BLE001
            pass


wire_master_router()
load_flagship_packs()
