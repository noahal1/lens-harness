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
                     "real_llm_llm": True,
                     "code": "return {'result': f\"done: {state.get('current', '')}\",\n"
                     "        'log': [f\"已处理 {state.get('current', '')}\"]}"},
        },
        "real_llm": {"work": {"system": "你是工人节点。current 是当前任务，请完成它并汇报：只输出 JSON {\"result\": \"done: <任务>\", \"log\": [\"已处理 <任务>\"]}。",
                               "answer_channel": "result", "isolate": True,
                               "context": "当前任务：{current}\n\n请完成它并按要求只输出 JSON。"}},
        "entry": "dispatch",
        "edges": {
            "dispatch": {"condition": {"code": "return 'end' if not state.get('current') or state.get('rounds', 0) >= 6 else 'work'"},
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
        "desc": "反思循环（LangGraph 经典）：写初稿 → 评审员逐条挑毛病 → 按意见重写，通过（或到 2 轮上限 / 重写无变化）才结束；重写稿会与上一版并列展示 diff，改了什么一眼可见",
        "desc_en": "Reflection (LangGraph classic): draft -> critic finds concrete flaws -> rewrite addresses them, until it passes (or hits the 2-round cap / the rewrite makes no change). Each rewrite is shown next to the previous draft with a diff.",
        "name": "studio-reflection",
        "input": {"draft": "远程办公提升团队效率"},
        "state": {"draft": "str", "verdict": "str", "notes": "str",
                  "rounds": "int", "revisions": "int", "error": "str"},
        "nodes": {
            "write": {"type": "python", "desc": "写初稿", "kind": "llm",
                      "code": "return {'draft': 'v0: 初稿', 'rounds': 0, 'revisions': 0, 'verdict': 'reject'}"},
            "critic": {"type": "python", "desc": "评审初稿：通过还是打回？", "kind": "llm",
                       "code": "r = state.get('rounds', 0)\n"
                      "ok = r >= 2 or state.get('revisions', 0) >= 2\n"
                      "return {'verdict': 'pass' if ok else 'reject',\n"
                      "        'notes': f\"第 {r} 轮评审: \" + ('通过' if ok else '需要再改')}"},
            "rewrite": {"type": "python", "desc": "按评审意见修改重写", "kind": "llm",
                        "code": "return {'draft': f\"v{state.get('rounds', 0) + 1}: 修改后的稿子\",\n"
                      "        'rounds': state.get('rounds', 0) + 1,\n"
                      "        'revisions': state.get('revisions', 0) + 1}"},
        },
        "real_llm": {
            "write": {
                "answer_channel": "draft",
                "context": "题目：{draft}\n\n请写一份简短初稿（第一版），50字以内。",
                "system": "你是写作助手。请针对给定题目写一份简短初稿，只输出正文本身，50字以内。",
                "isolate": True,
                "retry_empty": 1,
                "record_empty": "error",
                "extra": {"rounds": 0, "revisions": 0, "verdict": "reject"},
            },
            "critic": {
                "answer_channel": "verdict",
                "context": "当前初稿：\n{draft}\n\n请评审这份初稿：如果已经合格，评分就输出 pass；否则评分输出 reject，并以「评审意见：」开头，列出不超过 3 条具体、可执行的修改点（每条一句话，指出哪里要改、怎么改）。第一行只写 pass 或 reject（小写英文，不要其他字），后面几行写评审意见本身。",
                "system": "你是严格的写作评审员。只根据给出的初稿评审，不替作者重写。",
                "isolate": True,
                "retry_empty": 1,
                "record_empty": "error",
            },
            "rewrite": {
                "system": "你是写作助手。按评审意见逐条修改初稿，只输出修改后的正文本身（不要任何前缀标签），50字以内；如果评审没有给出可执行的修改点，就原样返回初稿。",
                "answer_channel": "draft",
                "context": "当前初稿（上一版）：\n{draft}\n\n评审意见：\n{verdict}\n\n请按评审意见逐条修改，给出修改后的正文（不要输出“初稿：”等标签）。",
                "isolate": True,
                "counters": ["rounds", "revisions"],
                "extra": {"verdict": "reject"},
                "stop_on_unchanged": "draft",
                "retry_empty": 1,
                "record_empty": "error",
            },
        },
        "entry": "write",
        "edges": {
            "write": {"condition": {"code": "if state.get('error') or state.get('stop_reason'):\n"
                      "    return 'done'\n"
                      "return 'to_critic'"},
                      "then": {"to_critic": "critic", "done": "__end__"}},
            "critic": {"condition": {"code": "if state.get('error') or state.get('stop_reason'):\n"
                       "    return 'done'\n"
                       "v = str(state.get('verdict') or '').strip()\n"
                       "if v[:8].strip().lower().startswith('pass') or '通过' in v[:8]:\n"
                       "    return 'done'\n"
                       "return 'retry'"},
                       "then": {"retry": "rewrite", "done": "__end__"}},
            "rewrite": {"condition": {"code": "if state.get('error') or state.get('stop_reason'):\n"
                        "    return 'done'\n"
                        "return 'retry'"},
                        "then": {"retry": "critic", "done": "__end__"}},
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
                     "steps = [step] if step else []\n"
                     "if not step:\n"
                     "    steps = [x.strip() for x in str(state.get('goal', '')).split('然后') if x.strip()]\n"
                     "return {'plan': plan, 'results': [f\"已执行 {s}\" for s in steps],\n"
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
                  "results": ["list[str]", "add"], "final": "str", "error": "str"},
        "nodes": {
            "split": {"type": "python", "desc": "把目标拆成待办清单", "kind": "router",
                      "code": "goal = state.get('goal', '')\n"
                     "import re as _re\n"
                     "parts = [p.strip() for p in _re.split(r'然后|并且|以及|[；;\\n]', goal) if p.strip()]\n"
                     "return {'items': parts or [goal]}"},
            "work": {"type": "map", "desc": "逐项处理清单（fan-out）", "kind": "llm",
                     "code": "return item.upper()",
                     "over": "items", "into": "results"},
            "sum": {"type": "python", "desc": "汇总全部结果（fan-in）", "kind": "llm",
                    "code": "results = state.get('results') or []\n"
                  "return {'final': f\"共处理 {len(results)} 项：\" + '；'.join(results)}"},
        },
        "real_llm": {
            "work": {
                "llm_map": True,
                "llm_map_over": "items",
                "llm_map_into": "results",
                "system": "你是分析助手。只根据下面这一条要点做一句简短分析（不超过 60 字），不要重复原文；不要给出没有依据的数据、成效或结论，也不要编造输入里没有的事实。无指标输入时，明确说明无法判断成效，不得写‘效果显著’或‘指标符合预期’一类结论。",
            },
            "sum": {
                "answer_channel": "final",
                "context": "原始目标：{goal}\n\n逐项分析结果：\n{results}\n\n请把这些逐项分析归纳成一段汇总结论（先给结论，再列 2-3 个要点），不要只是罗列；结论必须来自上面的分析结果，不要补充输入里没有的事实、数据（如百分比）或扬言“成效显著”。",
                "system": "你是汇总分析助手。只根据给出的逐项结果归纳成简短结论，不编造输入里没有的信息。无指标输入时，明确说明无法判断成效，不得写‘效果显著’或‘指标符合预期’一类结论。逐项分析中的成效主张不是原始指标证据，不得据此判定成效。",
                "retry_empty": 1,
                "record_empty": "error",
            },
        },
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
        "desc": "两个 agent 辩论（多智能体交互）：一轮内正方 A 先发言、反方 B 立即反驳；由路由器控制 4 轮交替，即 4 轮 = 8 次发言（按发言序号 1~8 记，第 1 次正方、第 2 次反方，依次交替）后交给总结节点收束为正方观点 / 反方观点 / 结论与分歧。发言为空会被标记失败并停下，不会把空消息带进总结",
        "desc_en": "Two-agent debate: each round Pro (A) speaks, then Con (B) rebuts; a router drives 4 alternating rounds = 8 speeches (numbered 1..8, odd = Pro, even = Con), then a summarizer condenses pro, con, and the verdict/disagreement. An empty speech is flagged as a failure and stops the debate instead of reaching the summary.",
        "name": "studio-debate",
        "learning": {
            "template": "debate",
            "learning_goal": "理解角色交替、状态驱动路由与主持人收束，并区分输出预算和正文长度。",
            "expected_route": ["turn", "speaker"] * 8 + ["summary"],
            "takeaway": "状态驱动双方交替发言，8 次发言后收束；token 预算包含 reasoning，空回复必须停下而非当作成功。",
        },
        "input": {"question": "要不要推广远程办公？"},
        "state": {"question": "str", "steps": "int", "answer": "str",
                  "turn": "str", "error": "str",
                  "messages": ["list[dict[str, str]]", "add"],
                  "log": ["list[str]", "add"]},
        "real_llm": {
            "speaker": {
                "speaker_channel": "turn",
                "speaker_labels": {"pro": "正方", "con": "反方"},
                "system": "你是这场辩论的一位发言人。每轮 120 字以内，只输出一段正文，不要标题和编号，不要复述辩题；对方刚说完时请回应，第一轮直接亮出立场和论点。",
                "role_prompt": "你现在扮演{speaker}。必须从{speaker}的立场展开论证并反驳对方；不要再说自己持相反立场。",
                "min_reply_chars": 4,
                "max_tokens": 700,
                "retry_empty": 1,
                "record_empty": "error",
            },
            "summary": {"retry_empty": 1, "record_empty": "error",
                        "max_tokens": 500,
                        "system": "你是辩论主持人，只负责总结，不站队。按正方核心观点、反方核心观点、结论与分歧点三部分输出，每部分各不超过 3 条，总字数 400 字以内。",
                        "isolate": False},
        },
        "nodes": {
            "turn": {"type": "python", "desc": "路由：决定本轮由谁发言，4 轮打完就交给总结", "kind": "router",
                     "code": "if state.get('error') or state.get('stop_reason'):\n"
                    "    return {'turn': 'stop'}\n"
                    "msgs = state.get('messages') or []\n"
                    "asst = [m for m in msgs if m.get('role') == 'assistant']\n"
                    "n = len(asst)\n"
                    "if n >= 8:\n"
                    "    return {'turn': 'judge'}\n"
                    "return {'turn': 'pro' if n % 2 == 0 else 'con'}"},
            "speaker": {"type": "llm", "desc": "当前发言人（正反方共用）：发言为空会被标记 error 并停下", "kind": "llm",
                        "speaker_channel": "turn", "answer_channel": "answer",
                        "retry_empty": 1, "record_empty": "error",
                        "max_tokens": 700,
                        "system": "你是这场辩论的一位发言人。每轮 120 字以内，只输出一段正文，不要标题和编号，不要复述辩题；对方刚说完时请回应，第一轮直接亮出立场和论点。"},
            "summary": {"type": "llm", "desc": "辩论总结：汇总双方核心观点与结论/分歧点", "kind": "llm",
                        "speaker": "judge", "answer_channel": "answer",
                        "single_turn": True,
                        "max_tokens": 500,
                        "retry_empty": 1, "record_empty": "error",
                        "context": "请总结下面这场辩论。\n辩题：{question}\n\n辩论记录：\n{messages}\n\n请按「正方核心观点 / 反方核心观点 / 结论与分歧点」三部分输出简短总结。",
                        "system": "你是辩论主持人，只负责总结，不站队。按正方核心观点、反方核心观点、结论与分歧点三部分输出，每部分各不超过 3 条，总字数 400 字以内。",
                        "isolate": False},
        },
        "entry": "turn",
        "edges": {
            "turn": {"condition": {"code": "t = state.get('turn') or 'pro'\n"
                    "return 'summary' if t == 'judge' else ('pro' if t == 'pro' else 'con')"},
                     "then": {"pro": "speaker", "con": "speaker", "summary": "summary", "stop": "__end__"}},
            "speaker": {"condition": {"code": "if state.get('error') or state.get('stop_reason'):\n"
                     "    return 'end'\n"
                     "msgs = state.get('messages') or []\n"
                     "asst = [m for m in msgs if m.get('role') == 'assistant']\n"
                     "return 'next' if len(asst) < 8 else 'summary'"},
                     "then": {"next": "turn", "summary": "summary", "end": "__end__"}},
            "summary": "__end__",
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


# --------------------------------------------------------------------------
# Structured 5-Stage Learning Path & Template Card Metadata
# Kept separate from TEMPLATES specs so compiled/exported specs stay pure.
# --------------------------------------------------------------------------
LEARNING_PATH: list[dict[str, Any]] = [
    {
        "stage": 1,
        "key": "basics",
        "label": "基础流程",
        "label_en": "Basics",
        "summary": "认识通道、Reducer、跨运行记忆与 fan-out/fan-in",
        "summary_en": "Channels, reducers, cross-run memory, and fan-out/fan-in",
        "recommended": "sequential",
    },
    {
        "stage": 2,
        "key": "tools",
        "label": "工具循环",
        "label_en": "Tool Loops",
        "summary": "观察条件边如何驱动工具调用、RAG 检索、重试与反思",
        "summary_en": "Conditional edges driving tool calls, RAG, retries, and reflection",
        "recommended": "llm_tool_loop",
    },
    {
        "stage": 3,
        "key": "approval",
        "label": "人工审批",
        "label_en": "Human Approval",
        "summary": "观察 interrupt 暂停、检查点落盘与 resume 断点续跑",
        "summary_en": "Interrupt pauses, checkpoints, and human-in-the-loop resume",
        "recommended": "approval",
    },
    {
        "stage": 4,
        "key": "multi_agent",
        "label": "多 Agent",
        "label_en": "Multi-Agent",
        "summary": "观察角色协作、并行辩论、嵌套子图与多席位投研",
        "summary_en": "Multi-role coordination, parallel debate, subgraphs, and desks",
        "recommended": "supervisor",
    },
    {
        "stage": 5,
        "key": "flagship",
        "label": "OEE 旗舰",
        "label_en": "OEE Flagship",
        "summary": "工业场景全闭环：3 路并行诊断 → 风险路由 → 审批 → Fork/Diff/Eval",
        "summary_en": "Industrial closed loop: parallel diagnostics, triage, approval, Fork/Diff/Eval",
        "recommended": "oee_investigation",
    },
]

_STAGE_BY_NUM: dict[int, dict[str, Any]] = {s["stage"]: s for s in LEARNING_PATH}

TEMPLATE_LEARNING_META: dict[str, dict[str, Any]] = {
    # Stage 1: 基础流程
    "sequential": {
        "stage": 1, "order": 1, "difficulty": "beginner", "uses_real_llm": "no",
        "goal": "看懂最小图：1 个节点如何改写通道并生成完整 trace",
        "goal_en": "See the smallest graph: 1 node rewriting a channel into a full trace",
        "expected_route": "a → END",
    },
    "memory_vars": {
        "stage": 1, "order": 2, "difficulty": "beginner", "uses_real_llm": "no",
        "goal": "连跑两次，观察 memory 节点跨运行读写会话变量",
        "goal_en": "Run twice to observe memory nodes persisting vars across runs",
        "expected_route": "recall → save → show → END",
    },
    "map_reduce": {
        "stage": 1, "order": 3, "difficulty": "intermediate", "uses_real_llm": "optional",
        "goal": "观察 map fan-out 逐项处理与 add reducer 归并汇总",
        "goal_en": "Observe map fan-out processing and add-reducer fan-in aggregation",
        "expected_route": "split → work(map) → sum → END",
    },
    # Stage 2: 工具循环
    "llm_tool_loop": {
        "stage": 2, "order": 1, "difficulty": "beginner", "uses_real_llm": "optional",
        "goal": "观察 tool_call 条件边如何驱动 agent 反复调工具再收口",
        "goal_en": "Observe tool_call conditional routing looping agent and tools",
        "expected_route": "agent ⇄ tools → END",
    },
    "kb_rag": {
        "stage": 2, "order": 2, "difficulty": "beginner", "uses_real_llm": "optional",
        "goal": "观察最小 RAG：先调 kb_search 检出文档，再回传给 agent 作答",
        "goal_en": "Minimal RAG: call kb_search first, then answer from retrieved chunks",
        "expected_route": "agent ⇄ kb → END",
    },
    "retry_loop": {
        "stage": 2, "order": 3, "difficulty": "intermediate", "uses_real_llm": "no",
        "goal": "观察节点自环重试（前 2 次失败第 3 次成功）与上限退出",
        "goal_en": "Observe self-loop retries (fail twice, succeed 3rd) and cap exit",
        "expected_route": "call ↺ call → END / give_up",
    },
    "fallback": {
        "stage": 2, "order": 4, "difficulty": "intermediate", "uses_real_llm": "no",
        "goal": "观察主链路失败时条件路由如何平滑降级到备用节点",
        "goal_en": "Observe conditional fallback when the primary node reports failure",
        "expected_route": "primary → backup → done → END",
    },
    "reflection": {
        "stage": 2, "order": 5, "difficulty": "intermediate", "uses_real_llm": "optional",
        "goal": "观察写稿 → 评审打回 → 重写循环如何在 2 轮后收敛通过",
        "goal_en": "Observe draft -> critic reject -> rewrite loop converging to pass",
        "expected_route": "write → critic ⇄ rewrite → END",
    },
    "plan_execute": {
        "stage": 2, "order": 6, "difficulty": "intermediate", "uses_real_llm": "optional",
        "goal": "观察目标拆解为步骤清单后，逐步弹出执行直到清空",
        "goal_en": "Observe goal decomposition and step-by-step queue consumption",
        "expected_route": "planner → step ↺ step → END",
    },
    # Stage 3: 人工审批
    "approval": {
        "stage": 3, "order": 1, "difficulty": "beginner", "uses_real_llm": "no",
        "goal": "观察 interrupt 暂停落盘检查点，人工批准/拒绝后从断点续跑",
        "goal_en": "Observe interrupt checkpointing and human approve/reject resume",
        "expected_route": "gate (⏸审批) → apply → END",
    },
    # Stage 4: 多 Agent
    "supervisor": {
        "stage": 4, "order": 1, "difficulty": "intermediate", "uses_real_llm": "optional",
        "goal": "观察主管节点按队列逐个分派任务给工人并汇总 log",
        "goal_en": "Observe supervisor dispatching queued tasks to a worker loop",
        "expected_route": "dispatch ⇄ work → END",
    },
    "debate": {
        "stage": 4, "order": 2, "difficulty": "intermediate", "uses_real_llm": "yes",
        "goal": "观察正反方双 LLM 节点围绕共享 messages 多轮交替辩论",
        "goal_en": "Observe two LLM nodes alternating arguments over shared messages",
        "expected_route": "a ⇄ b (4轮) → END",
    },
    "orchestrator_workers": {
        "stage": 4, "order": 3, "difficulty": "intermediate", "uses_real_llm": "no",
        "goal": "观察 subgraph 嵌套子编排独立落盘 trace 并回传结果给父图",
        "goal_en": "Observe nested subgraph runs writing child traces and returning results",
        "expected_route": "orch → sub(子图) → collect ↺ orch → END",
    },
    "master_router": {
        "stage": 4, "order": 4, "difficulty": "advanced", "uses_real_llm": "optional",
        "goal": "观察顶层分类路由器按输入动态派发到不同子编排",
        "goal_en": "Observe top-level classifier routing inputs into specialized subgraphs",
        "expected_route": "classify → {tool_loop | kb_rag | plan_execute} → END",
    },
    "stock_screener": {
        "stage": 4, "order": 5, "difficulty": "intermediate", "uses_real_llm": "optional",
        "goal": "观察五维因子选股流水线、Top3 多空复核与知识库联动入库",
        "goal_en": "Observe 5-factor stock screening, Top 3 debate, and KB archiving",
        "expected_route": "universe → factor → debate → pick_report → END",
    },
    "stock_invest_desk": {
        "stage": 4, "order": 6, "difficulty": "advanced", "uses_real_llm": "optional",
        "goal": "观察 4 席位分析师并行 + 多空并行辩论 + 风控测算 + 人工交易闸门",
        "goal_en": "Observe 4-way parallel analysts, Bull/Bear debate, risk sizing, and approval gate",
        "expected_route": "data → 4并行分析 → 多空辩论 → risk → pm → ⏸审批 → execute/skip",
    },
    # Stage 5: OEE 旗舰
    "oee_investigation": {
        "stage": 5, "order": 1, "difficulty": "advanced", "uses_real_llm": "no",
        "goal": "体验完整闭环：3 路并行诊断 → 风险路由 → 停线审批 → Fork 反事实与 Diff/Eval",
        "goal_en": "Full closed loop: 3-way parallel A/P/Q diagnostics -> triage -> approval -> Fork/Diff/Eval",
        "expected_route": "ingest → 3并行(A/P/Q) → synthesize → {微调 | ⏸审批→派单/拒单} → END",
    },
}


def _infer_uses_real_llm(spec: dict[str, Any]) -> str:
    nodes = spec.get("nodes") or {}
    has_llm_node = any(isinstance(n, dict) and n.get("type") == "llm" for n in nodes.values())
    has_inline_mock = isinstance(spec.get("llm"), dict) and bool(
        spec["llm"].get("replies") or spec["llm"].get("script")
    )
    if has_llm_node and not has_inline_mock:
        return "yes"
    if has_llm_node or bool(spec.get("real_llm")):
        return "optional"
    return "no"


def _infer_expected_route(spec: dict[str, Any]) -> str:
    entry = str(spec.get("entry") or "")
    edges = spec.get("edges") or {}
    if not entry:
        return "—"
    chain = [entry]
    cur = entry
    seen = {entry}
    for _ in range(5):
        nxt = edges.get(cur)
        if isinstance(nxt, str):
            chain.append("END" if nxt == "__end__" else nxt)
            if nxt == "__end__" or nxt in seen:
                break
            seen.add(nxt)
            cur = nxt
        elif isinstance(nxt, list) and nxt:
            chain.append(f"{len(nxt)}路并行")
            cur = nxt[0]
            if cur in seen:
                break
            seen.add(cur)
        elif isinstance(nxt, dict) and isinstance(nxt.get("then"), dict):
            targets = ["END" if v == "__end__" else str(v) for v in nxt["then"].values()]
            chain.append("{" + " | ".join(dict.fromkeys(targets)) + "}")
            break
        else:
            break
    return " → ".join(chain)


def template_card_meta(name: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Compute enriched learning-path & card metadata for any built-in/plugin/saved template."""
    preset = TEMPLATE_LEARNING_META.get(name) or {}
    stage_num = int(preset.get("stage") or (4 if spec.get("_plugin") else 1))
    stage_info = _STAGE_BY_NUM.get(stage_num, LEARNING_PATH[0])
    nodes = spec.get("nodes") or {}
    goal = preset.get("goal") or spec.get("goal") or spec.get("desc") or ""
    goal_en = preset.get("goal_en") or spec.get("goal_en") or spec.get("desc_en") or goal
    route = preset.get("expected_route") or spec.get("expected_route") or _infer_expected_route(spec)
    return {
        "stage": stage_info["stage"],
        "stage_key": stage_info["key"],
        "stage_label": stage_info["label"],
        "stage_label_en": stage_info["label_en"],
        "stage_order": int(preset.get("order", 99)),
        "goal": goal,
        "goal_en": goal_en,
        "difficulty": preset.get("difficulty") or ("advanced" if len(nodes) >= 6 else ("intermediate" if len(nodes) >= 3 else "beginner")),
        "node_count": len(nodes),
        "uses_real_llm": preset.get("uses_real_llm") or _infer_uses_real_llm(spec),
        "expected_route": route,
    }
