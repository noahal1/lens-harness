"""Router functions for the studio's LangGraph-style templates.

Studio specs reference these as ``python:examples.studio_routers:func`` in a
conditional edge's ``condition``. Each receives the run state and returns a
key that must appear in that edge's ``then`` mapping — the same contract the
DSL pins for any python router (unknown keys fail loudly at runtime).
"""


def supervisor_route(state: dict) -> str:
    """Supervisor pattern: does the worker still have tasks, or are we done?

    Reads ``tasks`` (list remaining) and ``rounds`` (safety counter): a run
    that never converges ends after 6 supervisor rounds instead of looping
    forever.
    """
    if not state.get("tasks") or state.get("rounds", 0) >= 6:
        return "end"
    return "work"


def reflection_route(state: dict) -> str:
    """Reflection pattern: retry while the critic rejects, up to 3 rounds."""
    if state.get("verdict") == "reject" and state.get("rounds", 0) < 3:
        return "retry"
    return "done"


def plan_route(state: dict) -> str:
    """Plan-and-execute: dispatch the next step or finish the plan."""
    if not state.get("plan") or state.get("rounds", 0) >= 8:
        return "finish"
    return "execute"


def pop_task(state, ctx):
    """supervisor: pop the first task into the current slot, bump rounds."""
    tasks = list(state.get("tasks") or [])
    cur = tasks.pop(0) if tasks else ""
    return {"tasks": tasks, "current": cur,
            "rounds": state.get("rounds", 0) + 1}

def do_work(state, ctx):
    """worker: pretend to execute the current task (deterministic mock)."""
    return {"result": f"done: {state.get('current', '')}",
            "log": [f"已处理 {state.get('current', '')}"]}

def critique(state, ctx):
    """reflection critic: pass on round>=2, reject earlier (demo script)."""
    r = state.get("rounds", 0)
    return {"verdict": "pass" if r >= 2 else "reject",
            "notes": f"第 {r} 轮评审: " + ("通过" if r >= 2 else "需要再改")}

def revise(state, ctx):
    return {"draft": f"v{state.get('rounds', 0) + 1}: 修改后的稿子",
            "rounds": state.get("rounds", 0) + 1}

def draft_v1(state, ctx):
    return {"draft": "v0: 初稿", "rounds": 0, "verdict": "reject"}

def next_step(state, ctx):
    """plan-and-execute: shift one step off the plan into results."""
    plan = list(state.get("plan") or [])
    step = plan.pop(0) if plan else ""
    return {"plan": plan, "results": [f"已执行 {step}"],
            "rounds": state.get("rounds", 0) + 1}

def make_plan(state, ctx):
    plan = [s.strip() for s in str(state.get("goal", "")).split("然后") if s.strip()]
    return {"plan": plan, "rounds": 0}

def debate_a(state, ctx):
    """正方发言：把辩题作为第一条用户消息注入对话（种子轮）。"""
    msgs = list(state.get("messages") or [])
    q = state.get("question") or ""
    if not any(m.get("role") == "user" for m in msgs):
        msgs.insert(0, {"role": "user", "content": f"辩题：{q}"})
    return {"messages": msgs}

def handback_route(state: dict) -> str:
    """Debate pattern: alternate between the two agents for N rounds.

    One round = one 正方(a) + one 反方(b) exchange = two assistant messages.
    """
    turns = sum(1 for m in (state.get("messages") or [])
                if m.get("role") == "assistant")
    if turns >= 8:  # 4 rounds × 2 speakers
        return "end"
    return "reply"


def make_items(state: dict, ctx) -> dict:
    """map-reduce: split the goal sentence into a work list (deterministic mock)."""
    goal = state.get("goal", "")
    parts = [p.strip() for p in goal.replace("，", " ").replace("然后", " ").split() if p.strip()]
    return {"items": parts or [goal]}


def fan_in(state: dict, ctx) -> dict:
    """map-reduce: reduce the collected per-item results into one summary."""
    results = state.get("results") or []
    return {"final": f"共处理 {len(results)} 项：" + "；".join(results)}


def brief_task(state: dict, ctx) -> dict:
    """orchestrator: pick the next task from the queue for the sub-worker."""
    tasks = list(state.get("tasks") or [])
    cur = tasks.pop(0) if tasks else ""
    return {"tasks": tasks, "q": cur, "rounds": state.get("rounds", 0) + 1}


def collect_sub(state: dict, ctx) -> dict:
    """orchestrator: fold the child run's marker into the parent log."""
    sub = state.get("sub_run") or ""
    return {"log": [f"子编排 {sub} 完成：{state.get('marker', '')}"]}


def orch_route(state: dict) -> str:
    """orchestrator: keep dispatching while the task queue is non-empty."""
    return "dispatch" if state.get("tasks") else "end"


def classify(state: dict, ctx) -> dict:
    """master-router: keyword classifier that picks the best sub-orchestration."""
    q = str(state.get("question", ""))
    ql = q.lower()
    if any(k in ql for k in ("计算", "算", "math", "calc", "*")) or any(c.isdigit() for c in q):
        route = "llm_tool_loop"
    elif any(k in ql for k in ("知识", "是什么", "搜索", "资料", "查")):
        route = "kb_rag"
    elif any(k in ql for k in ("计划", "步骤", "规划", "然后")):
        route = "plan_execute"
    else:
        route = "llm_tool_loop"
    return {"route": route, "log": [f"router → {route}"]}


def master_route(state: dict) -> str:
    """master-router: dispatch on the classify node's route channel."""
    return state.get("route") or "end"
