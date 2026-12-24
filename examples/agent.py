"""A first graph: the classic tool-calling loop, made completely visible.

The shape every agent framework hides::

    agent ──(tool_calls?)──▶ tools ──▶ agent ──(done?)──▶ END

This example is the M1 demo. It uses a deterministic mock LLM by default so the
trace is byte-for-byte reproducible; pass ``llm_spec='auto'`` to hit a real API.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, TypedDict

from lens_harness.checkpoint import CheckpointStore
from lens_harness.events import ListSink
from lens_harness.graph import END, START, StateGraph
from lens_harness.llm import LLM, Message, MockLLM, load_llm
from lens_harness.runtime import RunConfig, Runtime
from lens_harness.state import add, add_unique
from lens_harness.tool_protocol import parse_final, parse_tool_calls


# --------------------------------------------------------------------------
# State schema — the annotations *are* the merge semantics.
# --------------------------------------------------------------------------
class AgentState(TypedDict):
    question: str
    #: Full conversation. ``add`` means every node appends; nobody overwrites.
    messages: Annotated[list[dict[str, str]], add]
    #: Which tools have run. ``add_unique`` keeps it a set with order.
    tools_used: Annotated[list[str], add_unique]
    answer: str
    #: Step budget — makes the loop terminate visibly instead of by luck.
    steps: int


# --------------------------------------------------------------------------
# A tiny tool registry — no plugin system, just a dict you can read.
# --------------------------------------------------------------------------
def _calculator(expr: str) -> str:
    """Evaluate a trivial arithmetic expression. Deliberately not ``eval``."""
    if not re.fullmatch(r"[-+*/().\d\s]+", expr or ""):
        return "error: only arithmetic is supported"
    try:
        return str(eval(expr, {"__builtins__": {}}, {}))  # noqa: S307 - input is regex-guarded
    except Exception as exc:  # noqa: BLE001
        return f"error: {exc}"


def _word_count(text: str) -> str:
    return str(len((text or "").split()))


TOOLS = {
    "calculator": ("Evaluate an arithmetic expression.", _calculator),
    "word_count": ("Count words in a text.", _word_count),
}


def parse_tool_call(text: str) -> tuple[str, str] | None:
    """Recognise the first known ``TOOL: name | arg`` line (kept for callers)."""
    for name, arg in parse_tool_calls(text):
        if name in TOOLS:
            return (name, arg)
    return None


def _known_tool_calls(text: str) -> list[tuple[str, str]]:
    return [(name, arg) for name, arg in parse_tool_calls(text) if name in TOOLS]


# --------------------------------------------------------------------------
# Nodes
# --------------------------------------------------------------------------
def make_agent_node(llm: LLM):
    def agent_node(state: dict[str, Any], ctx: Any) -> dict[str, Any]:
        steps = state.get("steps", 0)
        if steps >= 3:
            return {
                "messages": [{"role": "assistant", "content": f"FINAL: {state.get('answer') or 'done'}"}],
                "answer": state.get("answer") or "done",
                "steps": steps + 1,
            }
        history = [Message(m["role"], m["content"]) for m in state.get("messages", [])]
        response = llm.complete(history, on_token=ctx.emit_token)
        return {
            "messages": [{"role": "assistant", "content": response.text}],
            "steps": steps + 1,
        }

    return agent_node


def tools_node(state: dict[str, Any], ctx: Any) -> dict[str, Any]:
    """Execute every tool call in the last assistant message, in order."""
    last = next(
        (m for m in reversed(state.get("messages", [])) if m["role"] == "assistant"),
        None,
    )
    calls = _known_tool_calls(last["content"]) if last else []
    if not calls:
        return {}
    out_msgs: list[dict[str, str]] = []
    used: list[str] = []
    last_result = ""
    failed = False
    for name, arg in calls:
        _desc, fn = TOOLS[name]
        result = fn(arg)
        if str(result).lstrip().lower().startswith("error"):
            failed = True
        used.append(name)
        last_result = result
        out_msgs.append({"role": "tool", "name": name, "content": f"{name}({arg}) = {result}"})
    answer = last_result
    # A FINAL: line in the same reply is adopted only after every tool ran and
    # succeeded — never before the tools had a chance to produce a real result.
    final_text = parse_final(last["content"]) if last else None
    if not failed and final_text is not None:
        answer = final_text
    return {
        "messages": out_msgs,
        "tools_used": used,
        "answer": answer,
    }


def route_after_agent(state: dict[str, Any]) -> str:
    """The conditional edge — the function whose decision we now always show."""
    last = next(
        (m for m in reversed(state.get("messages", [])) if m["role"] == "assistant"),
        None,
    )
    if last and _known_tool_calls(last["content"]):
        return "tools"
    return END


def build_graph(llm: LLM) -> Any:
    graph = StateGraph(AgentState, name="tool-loop-agent")
    graph.add_node(
        "agent",
        make_agent_node(llm),
        description="Ask the LLM what to do next (may request a tool).",
        tags=("llm",),
    )
    graph.add_node(
        "tools",
        tools_node,
        description="Run the tool the agent asked for and append the result.",
        tags=("side-effect",),
    )
    graph.add_edge(START, "agent")
    graph.add_conditional_edges(
        "agent",
        route_after_agent,
        {
            "tools": "tools",
            END: END,
        },
        name="route_after_agent",
        descriptions={
            "tools": "the agent requested a tool call",
            END: "the agent produced a final answer",
        },
    )
    graph.add_edge("tools", "agent")
    return graph.compile()


# --------------------------------------------------------------------------
# Entry point used by the CLI: ``lens run examples.agent:build``
# --------------------------------------------------------------------------
DEMO_QUESTION = "What is 17*23? Then tell me how many words are in this sentence."


def build(
    *,
    inputs: dict[str, Any] | None = None,
    trace_dir: str = "traces",
    llm_spec: str | None = None,
) -> list:
    """Run the example and return the emitted events (also written to disk)."""
    import os

    question = (inputs or {}).get("question", DEMO_QUESTION)
    llm = (
        load_llm(llm_spec)
        if llm_spec
        else MockLLM(
            replies=[
                # One reply can carry several TOOL lines and a FINAL line. The
                # tools run first; the FINAL text is adopted only after every
                # tool succeeded.
                "Let me compute both.\n"
                "TOOL: calculator | 17*23\n"
                "TOOL: word_count | the quick brown fox jumps\n"
                "FINAL: 17*23 is 391, and the sentence has 5 words.",
            ],
        )
    )
    compiled = build_graph(llm)
    sink = ListSink()
    store = CheckpointStore(os.path.join(trace_dir, "checkpoints"))
    runtime = Runtime(compiled, store, sink)
    runtime.invoke(
        {
            "question": question,
            "messages": [{"role": "user", "content": question}],
            "steps": 0,
            "answer": "",
            "tools_used": [],
        },
        RunConfig(thread_id="demo"),
    )

    os.makedirs(trace_dir, exist_ok=True)
    path = os.path.join(trace_dir, f"{runtime.emitter.run_id}.jsonl")
    with open(path, "w", encoding="utf-8") as fh:
        for event in sink.events:
            fh.write(event.to_json() + "\n")
    print(f"\n[trace written to {path}]")
    return sink.events
