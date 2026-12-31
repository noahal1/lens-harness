"""Declarative graph DSL — let users *author* an agent without writing Python.

A graph spec is a JSON file. This module is the only place that knows the
format; it compiles a spec into the ordinary :class:`StateGraph`, so everything
downstream (runtime, trace, lens, diff) works unchanged. Authoring is a new
*entry point*, not a new kernel.

Zero dependencies: plain ``json``. A spec that fails to compile raises
:class:`SpecError` with a message naming the offending path in the file.

Spec format
-----------
.. code-block:: json

    {
      "name": "my-agent",
      "state": {
        "question": "str",
        "messages": ["list[dict]", "add"],
        "answer": "str",
        "steps": ["int", "overwrite"]
      },
      "llm": {"spec": "mock"},                        // optional, default mock
      "tools": {"calculator": "builtins:calculator"}, // optional registry
      "nodes": {
        "agent": {
          "type": "llm",
          "system": "You are a helpful calculator agent.",
          "max_steps": 3
        },
        "tools": {
          "type": "tool_loop",
          "pattern": "TOOL: <name> | <arg>",          // fixed wire format for now
          "final_prefix": "FINAL:"
        },
        "gate": {"type": "interrupt",
                 "question": "Approve?",
                 "resume_into": "apply"},
        "apply": {"type": "python", "fn": "my_module:do_apply"},
        "summarize": {"type": "transform",
                      "set": {"report": "Q: {question} A: {answer}"}},
        "double": {"type": "map", "fn": "my_module:double",
                   "over": "items", "into": "results"},
        "inner": {"type": "subgraph", "spec": "child.json",
                  "inputs": {"question": "q"},
                  "outputs": {"answer": "a"}}
      },
      "entry": "agent",
      "edges": {
        "agent": {"condition": "tool_call",
                  "then": {"tools": "tools", "end": "__end__"}},
        "tools": "agent",
        "gate": "apply",
        "apply": "__end__"
      }
    }

Node types:

* ``llm`` — one OpenAI-compatible/mock call: renders ``system`` + the
  conversation from the ``messages`` channel, appends the reply. Tracks a
  ``steps`` counter and stops when the loop makes no progress; the reason is
  written to the reserved ``stop_reason`` channel (``final_answer``,
  ``max_steps``, ``repeated_tool_call``, ``tool_failure_budget``,
  ``tool_call_cycle``). ``failure_budget`` caps consecutive failed tool calls
  (default ``max(2, max_steps // 2)``); a successful tool call resets the
  count.
* ``tool_loop`` — executes the last assistant message's ``TOOL: name | arg``
  call against the spec's ``tools`` registry; appends a ``tool`` message.
* ``interrupt`` — writes the ``__interrupt__`` channel (human-in-the-loop);
  ``resume_into`` names the node to re-enter on resume.
* ``python`` — calls ``module:func``; the function must have the ordinary
  node signature ``(state, ctx) -> patch``.
* ``transform`` — pure-declarative state rewrite: ``"set": {channel:
  "template with {channel} refs"}``; every ``{name}`` must be a declared
  channel with a value.
* ``map`` — fan-out: ``fn: "module:func"`` with signature ``(item) -> item``
  applied to each element of channel ``over``, results collected into
  ``into`` (via that channel's reducer).
* ``memory`` — conversation variables (cross-run store, one JSON file):
  ``read: {channel: var}`` copies persisted variables into channels at node
  time; ``write: {var: channel-or-template}`` persists channels back, so the
  next run sees them. ``LENS_VARS_PATH`` overrides the store location.
* ``subgraph`` — a nested spec file runs as one node: ``spec`` (path, relative
  to the parent), ``inputs``/``outputs`` channel mappings. The child gets its
  own run/trace/checkpoints; the parent writes the child's run_id into
  ``_subgraph_run`` so the traces stay joinable.

Edge forms:

* ``"node": "target"`` — static edge (target may be ``"__end__"``).
* ``"node": {"condition": "...", "then": {key: target}}`` — conditional edge.
  Conditions are the built-in set (``tool_call``, ``always``) or
  ``python:module.func`` returning a key from ``then``.

State schema values are ``"type"`` or ``["type", "reducer"]`` where reducer is
one of ``add`` / ``add_unique`` / ``merge_dict`` / ``overwrite``.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import textwrap
from typing import Any, Callable

from .graph import END, StateGraph
from .llm import Message, _CleanStream, clean_model_text, load_llm
from .plugins import registry
from .state import add, add_unique, merge_dict, overwrite
from .tool_protocol import is_error_result, parse_final, parse_tool_calls, strip_tool_lines

#: Reducers a spec may name. Nothing else is exposed — a typo must fail here,
#: not silently degrade to overwrite (see resolve_annotations' docstring).
REDUCERS = {"add": add, "add_unique": add_unique, "merge_dict": merge_dict,
            "overwrite": overwrite}

#: Channel type annotations the DSL accepts. All are plain typing forms the
#: state module can read; nothing beyond these is needed to author an agent.
_TYPES: dict[str, Any] = {
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "list": list,
    "dict": dict,
    "list[str]": list,
    "list[dict]": list,
    "list[dict[str, str]]": list,
    "dict[str, str]": dict,
    "dict[str, Any]": dict,
}

MAX_STEPS_DEFAULT = 3

#: Stop reasons written to the reserved ``stop_reason`` channel by the DSL
#: ``llm`` node. ``final_answer`` is informational: the model answered, so a
#: plain LLM node (no tools) simply did its turn and may be re-entered by a
#: loop such as the debate template. The forced reasons are terminal: they end
#: the tool loop immediately and make ``cond_tool_call`` route to ``end`` even
#: when the last assistant message still contains tool calls (the repeated
#: round).
STOP_FINAL_ANSWER = "final_answer"
STOP_MAX_STEPS = "max_steps"
STOP_REPEATED_TOOL_CALL = "repeated_tool_call"
STOP_TOOL_FAILURE_BUDGET = "tool_failure_budget"
STOP_TOOL_CALL_CYCLE = "tool_call_cycle"
#: A single-turn rewriter (reflection's rewrite) returned its input unchanged:
#: the loop is not converging, so the router must end it (``no_progress``)
#: instead of re-running the critic on an identical draft.
STOP_NO_PROGRESS = "no_progress"
#: Set when a node produced a reply that is effectively nothing (empty, or a
#: bare tag like ``#辩论#``). A run that ends with this flag did not complete
#: its work even though the graph reached END — the runtime reports it as
#: ``incomplete`` instead of ``complete`` so the UI cannot present it as a
#: success.
INDETERMINATE_FLAG = "__indeterminate__"

#: Below this many meaningful characters a "reply" is not a real turn: a bare
#: tag, a punctuation run, an ellipsis. The threshold is deliberately tiny —
#: short but real answers ("是。", "同意") must pass.
MIN_MEANINGFUL_CHARS = 2

_NEAR_EMPTY_RE = re.compile(
    r"""(?:[#＃@*\-_~=.。…·•\s<>\[\]()（）【】{}《》"'“”‘’|/\\,，、:：;；!！?？])+"""
)


def is_meaningful_text(text: Any) -> bool:
    """True when *text* carries at least ``MIN_MEANINGFUL_CHARS`` real chars.

    Strips whitespace, punctuation runs, markdown/HTML decoration and bare
    tag markers like ``#辩论#``; what remains must be at least a few
    characters. Used for single-turn reply quality (a debate turn that says
    only ``#辩论#`` is not an argument and must not count as one).
    """
    if not isinstance(text, str):
        return False
    out = _NEAR_EMPTY_RE.sub("", text)
    return len(out) >= MIN_MEANINGFUL_CHARS


TERMINAL_STOP_REASONS = (
    STOP_MAX_STEPS,
    STOP_REPEATED_TOOL_CALL,
    STOP_TOOL_FAILURE_BUDGET,
    STOP_TOOL_CALL_CYCLE,
)

_STOP_DEFAULTS = {
    STOP_MAX_STEPS: "max steps reached",
    STOP_TOOL_FAILURE_BUDGET: "tool failure budget reached",
    STOP_TOOL_CALL_CYCLE: "tool call cycle detected",
    STOP_NO_PROGRESS: "no progress: the rewrite returned the draft unchanged",
}


def default_failure_budget(max_steps: int) -> int:
    """Default consecutive-failure budget derived from ``max_steps``.

    At least 2 (after a first failed call the model always gets one retry) and
    at most half of ``max_steps`` (persistent failures stop well before the
    step cap). With the default ``max_steps=3`` this is 2; with
    ``max_steps=10`` it is 5.
    """
    return max(2, int(max_steps) // 2)


# --------------------------------------------------------------------------
# Conversation variables — a tiny cross-run store (Dify's "conversation
# variables"). One JSON file holds named values that outlive a single run;
# the ``memory`` node type reads them into channels or writes channels back.
# --------------------------------------------------------------------------

def vars_path() -> str:
    return os.environ.get("LENS_VARS_PATH") or os.path.join(
        os.path.expanduser("~"), ".lens-vars", "vars.json")


def load_vars() -> dict[str, Any]:
    try:
        with open(vars_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_vars(data: dict[str, Any]) -> None:
    p = vars_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def make_memory_node(path: str, *, read: dict[str, str] | None,
                     write: dict[str, str] | None) -> Callable:
    """Read conversation variables into channels / write channels into them.

    ``read`` maps ``channel -> var``: before the node body, each named variable
    (defaulting to "") is copied into the channel. ``write`` maps ``var ->
    channel``: the channel's value is persisted to the store, surviving this
    run — the next run's ``read`` picks it up. Templates in ``write`` values
    are allowed too: ``"var": "text with {channel} refs"`` writes the rendered
    string instead of a raw channel value.
    """

    def memory_node(state: dict[str, Any], ctx: Any) -> dict[str, Any]:
        patch: dict[str, Any] = {}
        if read:
            vars_now = load_vars()
            for channel, var in read.items():
                patch[channel] = vars_now.get(var, "")
        if write:
            vars_now = load_vars()
            for var, src in write.items():
                if isinstance(src, str) and _TEMPLATE_RE.search(src):
                    def sub(m: "re.Match[str]") -> str:
                        name = m.group(1)
                        if name not in state:
                            raise SpecError(
                                f"{path}: write template for {var!r} references "
                                f"{{{name}}}, which is not a declared channel")
                        return str(state[name])
                    vars_now[var] = _TEMPLATE_RE.sub(sub, src)
                else:
                    if src not in state:
                        raise SpecError(
                            f"{path}: write source {src!r} is not a declared channel")
                    vars_now[var] = state[src]
            save_vars(vars_now)
        return patch

    memory_node.__name__ = "memory_node"
    return memory_node


class SpecError(ValueError):
    """A graph spec is malformed. The message names the offending key path."""


def _err(path: str, message: str) -> SpecError:
    return SpecError(f"{path}: {message}")


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------
def load_spec(path: str) -> dict[str, Any]:
    """Read a graph spec file. ``ValueError`` carries a JSON pointer hint."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            spec = json.load(fh)
    except json.JSONDecodeError as exc:
        raise SpecError(f"{path}: invalid JSON at line {exc.lineno}: {exc.msg}") from exc
    if not isinstance(spec, dict):
        raise SpecError(f"{path}: spec must be a JSON object")
    return spec


def _resolve_ref(ref: str, kind: str) -> Callable:
    """``module:func`` → the callable. Import errors are spec errors."""
    if ":" not in ref:
        raise SpecError(f"{kind} {ref!r} must look like 'module:func'")
    module_name, _, attr = ref.partition(":")
    try:
        module = importlib.import_module(module_name)
        return getattr(module, attr)
    except (ImportError, AttributeError) as exc:
        raise SpecError(f"{kind} {ref!r}: {exc}") from exc


# --------------------------------------------------------------------------
# Built-in tools
# --------------------------------------------------------------------------
def _calculator(expr: str) -> str:
    import re as _re

    if not _re.fullmatch(r"[-+*/().\d\s]+", expr or ""):
        return "error: only arithmetic is supported"
    try:
        return str(eval(expr, {"__builtins__": {}}, {}))  # noqa: S307 - regex-guarded
    except Exception as exc:  # noqa: BLE001
        return f"error: {exc}"


def _word_count(text: str) -> str:
    return str(len((text or "").split()))


#: Tools a spec can name without importing anything.
BUILTIN_TOOLS = {
    "calculator": _calculator,
    "word_count": _word_count,
}


def _tool_table(spec: dict[str, Any]) -> dict[str, Callable[[str], str]]:
    """Resolve the spec's ``tools`` section into a name → callable table."""
    table: dict[str, Callable[[str], str]] = {}
    for name, ref in (spec.get("tools") or {}).items():
        if isinstance(ref, dict):
            # {"code": "..."} shorthand — inline python tool
            ref = "code:" + str(ref.get("code") or "")
        if ref.startswith("builtin:"):
            from .plugins import registry
            fn = dict(BUILTIN_TOOLS, **registry().tools()).get(ref[len("builtin:"):])
            if fn is None:
                raise _err(f"tools.{name}", f"unknown builtin tool {ref!r}; "
                           f"have {sorted(dict(BUILTIN_TOOLS, **registry().tools()))}")
        elif ref.startswith("code:"):
            # inline python tool: source takes `arg`, returns a string.
            # compile-time checked so a syntax error is a spec error, not a run crash
            src = ref[len("code:"):]
            try:
                fn_code = compile("def _studio_tool(arg):\n" +
                                  "\n".join("    " + ln for ln in src.splitlines() or ["pass"]),
                                  f"tools.{name}", "exec")
            except SyntaxError as exc:
                raise _err(f"tools.{name}", f"inline code 语法错误（第 {exc.lineno} 行）：{exc.msg}") from None
            ns: dict[str, Any] = {}
            exec(fn_code, ns)
            fn = ns["_studio_tool"]
        elif ref.startswith("python:"):
            fn = _resolve_ref(ref[len("python:"):], f"tools.{name}")
        else:
            raise _err(f"tools.{name}",
                       "tool ref must start with 'builtin:' or 'python:'")
        table[name] = fn
    return table


# --------------------------------------------------------------------------
# Schema
# --------------------------------------------------------------------------
def _build_schema(spec: dict[str, Any]) -> type:
    """A TypedDict built at runtime from the spec's ``state`` section.

    ``channels_from_annotations`` reads ``__annotations__``, so a dynamically
    created TypedDict behaves exactly like a hand-written one — reducer
    resolution, reserved channels, all of it is the ordinary code path.
    """
    from typing import Annotated, TypedDict

    state = spec.get("state")
    if not isinstance(state, dict) or not state:
        raise _err("state", "declare at least one channel")

    hints: dict[str, Any] = {}
    for name, decl in state.items():
        if not isinstance(name, str) or not name.isidentifier():
            raise _err(f"state.{name}", "channel name must be a Python identifier")
        if isinstance(decl, list):
            if len(decl) != 2 or decl[1] not in REDUCERS:
                raise _err(f"state.{name}",
                           f'format is ["<type>", "<reducer>"]; reducer is one of '
                           f"{sorted(REDUCERS)}")
            base, reducer_name = decl
        else:
            base, reducer_name = decl, "overwrite"
        if base not in _TYPES:
            raise _err(f"state.{name}", f"unknown type {base!r}; have {sorted(_TYPES)}")
        hints[name] = (_TYPES[base] if reducer_name == "overwrite"
                       else Annotated[_TYPES[base], REDUCERS[reducer_name]])

    return TypedDict("SpecState", hints)  # type: ignore[misc]


# --------------------------------------------------------------------------
# Node builders
# --------------------------------------------------------------------------
TOOL_CALL_RE = re.compile(r"TOOL:\s*(\w+)\s*\|\s*(.+)", re.DOTALL)
# Kept as a compatibility alias for callers importing the old constant; new
# code uses the line-oriented parsers in tool_protocol.


def _calls_in_message(message: dict[str, Any] | None) -> list[tuple[str, str]]:
    """All tool calls in one assistant message — native first, then text."""
    if not message:
        return []
    native = message.get("tool_calls") or []
    if native:
        return [
            (str(tc.get("name", "")).strip(), _extract_tool_arg(tc.get("arguments")).strip())
            for tc in native
        ]
    return parse_tool_calls(str(message.get("content") or ""))


def _repeats_previous_tool_round(messages: list[dict[str, Any]]) -> bool:
    """True when the last assistant message repeats the previous call exactly.

    Without this guard a model that keeps asking for the same failing (or
    unknown) tool burns every remaining ``max_steps`` iteration. One retry is
    still allowed; the second identical round ends the loop instead.
    """
    asst = [m for m in messages if m.get("role") == "assistant"]
    if len(asst) < 2:
        return False
    last, prev = asst[-1], asst[-2]
    calls_last = _calls_in_message(last)
    if not calls_last or calls_last != _calls_in_message(prev):
        return False
    # A tool message must sit between the two assistant turns, i.e. the first
    # round actually executed before the model repeated itself.
    prev_idx = max(i for i, m in enumerate(messages) if m is prev)
    last_idx = max(i for i, m in enumerate(messages) if m is last)
    return any(m.get("role") == "tool" for m in messages[prev_idx + 1:last_idx])


def _repeated_round(messages: list[dict[str, Any]],
                    calls: list[tuple[str, str]]) -> bool:
    """True when *calls* exactly repeat the previous executed assistant round.

    ``messages`` is the state *before* the new reply is merged, so the last
    assistant message is the previous round; a tool message after it proves
    that round actually ran.
    """
    prev = _last_assistant(messages)
    if not prev or not calls or calls != _calls_in_message(prev):
        return False
    prev_idx = max(i for i, m in enumerate(messages) if m is prev)
    return any(m.get("role") == "tool" for m in messages[prev_idx + 1:])


def _round_already_answered(messages: list[dict[str, Any]],
                            calls: list[tuple[str, str]]) -> bool:
    """True when repeating *calls* would re-run work already done successfully.

    ``messages`` is the state *before* the new reply is merged, so the last
    assistant message is the previous round and the tool messages after it are
    that round's results. Every requested call must have a successful (non
    ``error``) result of exactly that ``(name, arg)``; one failed call means
    the answer is not in hand and the caller must keep its failure semantics.
    """
    prev = _last_assistant(messages)
    if not prev or not calls:
        return False
    prev_idx = max(i for i, m in enumerate(messages) if m is prev)
    done = {
        (str(m.get("name") or ""), str(m.get("arg") or "").strip())
        for m in messages[prev_idx + 1:]
        if m.get("role") == "tool" and not _tool_failed(m)
    }
    return all((name, arg.strip()) in done for name, arg in calls)


def _reused_result(messages: list[dict[str, Any]], name: str,
                   arg: str) -> str | None:
    """The earlier successful result of ``(name, arg)``, or ``None``."""
    prev = _last_assistant(messages)
    if not prev:
        return None
    prev_idx = max(i for i, m in enumerate(messages) if m is prev)
    for m in messages[prev_idx + 1:]:
        if (m.get("role") == "tool" and str(m.get("name") or "") == name
                and str(m.get("arg") or "").strip() == arg and not _tool_failed(m)):
            return str(m.get("result") if "result" in m else m.get("content") or "")
    return None


def _tool_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m for m in (messages or []) if m.get("role") == "tool"]


def _tool_failed(message: dict[str, Any]) -> bool:
    """A tool message reports failure when its result starts with ``error``."""
    if "result" in message:
        return is_error_result(message.get("result"))
    return is_error_result(message.get("content"))


def _consecutive_tool_failures(messages: list[dict[str, Any]]) -> int:
    """Failed tool calls at the tail, counting back until the last success.

    A successful call resets the count: a multi-step task that fails once,
    succeeds, then fails once more must not be killed for the earlier failure.
    """
    count = 0
    for message in reversed(_tool_messages(messages)):
        if _tool_failed(message):
            count += 1
        else:
            break
    return count


def _tool_call_names(messages: list[dict[str, Any]]) -> list[str]:
    return [str(m.get("name") or "") for m in _tool_messages(messages)
            if m.get("name")]


def _tool_call_cycle(messages: list[dict[str, Any]], *,
                     max_period: int = 8) -> int | None:
    """Period of a repeated tool block without observable progress, else ``None``.

    Repeating the same ``(name, arg)`` block is always a cycle. A tool-name
    pattern alone is not: fresh arguments plus a changed successful result
    are evidence of progress. Fresh arguments with unchanged results (or only
    changing errors) still stop. Period 1 is handled by the identical-round
    guard and failure budget, so normal single-tool work stays unchanged.
    """
    history = [m for m in _tool_messages(messages) if m.get("name")]
    names = _tool_call_names(messages)
    signatures = [(str(m["name"]), str(m.get("arg") or "").strip())
                  for m in history]
    for period in range(2, min(max_period, len(names) // 2) + 1):
        tail = names[-period:]
        if len(set(tail)) <= 1 or tail != names[-2 * period:-period]:
            continue
        if signatures[-period:] == signatures[-2 * period:-period]:
            return period
        previous, current = history[-2 * period:-period], history[-period:]
        progressed = False
        for before, after in zip(previous, current):
            old_result = str(before.get("result") if "result" in before
                             else before.get("content") or "").strip()
            new_result = str(after.get("result") if "result" in after
                             else after.get("content") or "").strip()
            if not _tool_failed(after) and new_result and new_result != old_result:
                progressed = True
                break
        if not progressed:
            return period
    return None


def _no_progress_stop(messages: list[dict[str, Any]], *,
                      failure_budget: int) -> str | None:
    """Why the tool loop should stop before another model call, or ``None``.

    Priority: a detected call cycle (a specific pattern) wins over the
    consecutive-failure budget; ``max_steps`` is checked by the caller after
    this, so the generic step cap only fires when nothing more specific does.
    """
    if _tool_call_cycle(messages) is not None:
        return STOP_TOOL_CALL_CYCLE
    if _consecutive_tool_failures(messages) >= failure_budget:
        return STOP_TOOL_FAILURE_BUDGET
    return None


def _stop_patch(reason: str, state: dict[str, Any], steps: int,
                answer_channel: str, *, node: str = "",
                speaker: str | None = None) -> dict[str, Any]:
    """Patch for a forced stop: a FINAL message, the reason, and the step count."""
    current = state.get(answer_channel) or ""
    if reason == STOP_REPEATED_TOOL_CALL and current:
        # The repeated round is not executed, so its TOOL: lines must never
        # stand in as the answer; keep the results that did run, drop the rest.
        current = strip_tool_lines(current)
    final = current or _STOP_DEFAULTS.get(reason, reason)
    final_msg: dict[str, Any] = {"role": "assistant", "content": f"FINAL: {final}"}
    if node:
        final_msg["node"] = node
    if speaker:
        final_msg["speaker"] = speaker
    patch: dict[str, Any] = {
        "messages": [final_msg],
        "steps": steps + 1,
        "stop_reason": reason,
    }
    # A forced stop (max_steps / repeated_tool_call / tool_failure_budget /
    # tool_call_cycle / no_progress) means the loop gave up without an answer:
    # the graph reaches END, but the run must not be shown as ``complete``.
    # Sets the same flag the empty-reply path sets, so Runtime reports
    # ``incomplete`` (with the stop_reason explained) instead of a fake success.
    patch[INDETERMINATE_FLAG] = True
    if not state.get(answer_channel):
        patch[answer_channel] = final
    return patch


def _last_assistant(messages: list[dict[str, str]]) -> dict[str, str] | None:
    return next((m for m in reversed(messages or []) if m.get("role") == "assistant"), None)


def _openai_tool_schemas(tools: dict[str, Callable[[str], str]]) -> list[dict[str, Any]]:
    """Build OpenAI-standard function tool schemas for ``tool_mode='native'``."""
    schemas: list[dict[str, Any]] = []
    for name in sorted(tools):
        fn = tools[name]
        doc = (getattr(fn, "__doc__", "") or f"Invoke tool {name}").strip().splitlines()[0]
        schemas.append({
            "type": "function",
            "function": {
                "name": name,
                "description": doc,
                "parameters": {
                    "type": "object",
                    "properties": {
                        "arg": {"type": "string", "description": "Argument passed to the tool."},
                    },
                    "required": ["arg"],
                },
            },
        })
    return schemas


def _invoke_model(llm: Any, ctx: Any, messages: Any, **kwargs: Any) -> Any:
    """Capture every attempted completion, including retries and exceptions."""
    import time
    from .llm import MockLLM

    inner = getattr(llm, "inner", llm)
    mocked = isinstance(inner, MockLLM)
    call = {"source": "mock" if mocked else "real",
            "provider": getattr(inner, "provider", None),
            "model": getattr(inner, "model", None) or getattr(inner, "name", None),
            "usage": {}}
    meta = ctx.meta.setdefault("llm", {"calls": []})
    meta.setdefault("calls", []).append(call)
    started = time.perf_counter()
    try:
        response = llm.complete(messages, **kwargs)
        usage = dict(getattr(response, "usage", None) or {})
        call.update(model=getattr(response, "model", None) or call["model"], usage=usage,
                    source="mock" if getattr(response, "mocked", False) else
                    ("cached" if usage.get("cached") else "real"))
        return response
    except Exception as exc:
        call["error"] = str(exc)
        raise
    finally:
        call["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)


def make_llm_node(llm: Any, *, system: str, max_steps: int,
                  answer_channel: str = "answer",
                  tool_mode: str = "text",
                  tool_schemas: list[dict[str, Any]] | None = None,
                  failure_budget: int | None = None,
                  single_turn: bool = False,
                  speaker: str | None = None,
                  context: str = "",
                  extra: dict[str, Any] | None = None,
                  counters: list[str] | None = None,
                  isolate: bool = False,
                  retry_empty: int = 0,
                  record_empty: str = "empty_reply",
                  stop_on_unchanged: str = "",
                  speaker_channel: str | None = None,
                  postprocess: dict[str, Any] | None = None,
                  stop_reason: str | None = None,
                  speaker_labels: dict[str, str] | None = None,
                  min_reply_chars: int = 0,
                  role_prompt: str = "",
                  max_tokens: int | None = None) -> Callable:
    """One LLM turn: render system + history, complete, append the reply.

    Supports ``tool_mode='text'`` (default ``TOOL: name | arg`` protocol) and
    ``tool_mode='native'`` (OpenAI ``tools`` / ``tool_calls`` wire format).
    Before calling the model it checks the tool history for no progress
    (repeated call cycle, consecutive failures over ``failure_budget``) and
    the ``max_steps`` cap, writing the reason to ``stop_reason``.

    ``single_turn=True`` is a plain conversational LLM node (no tool loop):
    ``max_steps`` and the no-progress checks belong to tool loops only, so
    this node always makes exactly one model call per visit, always writes
    its reply to ``answer_channel`` (a later turn must replace an earlier
    one), and never writes a terminal ``stop_reason``.

    ``speaker`` tags the assistant message (``speaker`` field, also sent as
    the OpenAI ``name``) so a multi-agent conversation can tell who said what.
    ``context`` is a ``{channel}`` template rendered from the current state
    and appended as a user turn before the call — how a node that is not the
    first turn (a rewrite, a summarizer) gets the channels it must read.

    ``max_tokens`` is the hard output cap sent to the model (``None`` = the
    provider's own default). A prompt saying "80 字以内" is advice, not a
    guarantee: a chatty model ignores it, so a short-turn node (debate
    speaker, critic verdict, summary) needs this real limit too.
    """
    import inspect as _inspect

    try:
        _accepts_tools = "tools" in _inspect.signature(llm.complete).parameters
    except (TypeError, ValueError):
        _accepts_tools = False
    try:
        _accepts_max_tokens = "max_tokens" in _inspect.signature(llm.complete).parameters
    except (TypeError, ValueError):
        _accepts_max_tokens = False

    def _complete(request, stream, ctx, *, tools=None):
        """Call llm.complete, passing only the kwargs the llm accepts.

        A test stand-in (CountingLLM / SpyLLM) has ``complete(messages, *,
        on_token=None, tools=None)``; sending it ``max_tokens`` would raise
        TypeError, so the kwarg is gated on the signature like ``tools``.
        """
        _kw: dict[str, Any] = {"on_token": stream.feed}
        if tools:
            _kw["tools"] = tools
        if max_tokens is not None and _accepts_max_tokens:
            _kw["max_tokens"] = max_tokens
        return _invoke_model(llm, ctx, request, **_kw)

    def llm_node(state: dict[str, Any], ctx: Any) -> dict[str, Any]:
        steps = state.get("steps", 0)
        messages_state = state.get("messages", [])
        node_name = str(getattr(ctx, "node", "") or "llm_node")
        # A shared node can change its voice per visit (a debate turn router
        # sets ``turn`` before dispatching to the SAME node): the speaker is
        # then read from that channel, falling back to the static ``speaker``.
        # ``speaker_labels`` maps a raw channel value to the role the model
        # should play ({"pro": "正方", "con": "反方"}): without it the model
        # sees ``pro`` as a word, not as a side, and argues the wrong stance.
        if speaker_channel:
            _raw_speaker = str(state.get(speaker_channel) or speaker or "") or None
        else:
            _raw_speaker = speaker
        if _raw_speaker and speaker_labels:
            effective_speaker = str(speaker_labels.get(_raw_speaker, _raw_speaker)) or None
            _raw_for_tag = _raw_speaker
        else:
            effective_speaker = _raw_speaker
            _raw_for_tag = None
        # Tool-loop budget is per NODE: count only the assistant turns this
        # node produced, so two plain agents sharing `messages` (a debate)
        # never exhaust each other's max_steps. Messages written before this
        # tagging existed carry no "node" key and fall back to the old global
        # count so an old checkpoint keeps its semantics.
        asst = [m for m in messages_state if m.get("role") == "assistant"]
        if any("node" in m for m in asst):
            local_steps = sum(1 for m in asst if m.get("node") == node_name)
        else:
            local_steps = len(asst)
        if not single_turn:
            if state.get("stop_reason") in TERMINAL_STOP_REASONS:
                # The loop already recorded why it ended. Do not call the model
                # again, but keep emitting the FINAL message: a graph with a
                # custom edge must still make progress on every visit or it
                # would spin until max_supersteps.
                return _stop_patch(state["stop_reason"], state, steps,
                                   answer_channel, node=node_name, speaker=effective_speaker)
            budget = (failure_budget if failure_budget is not None
                      else default_failure_budget(max_steps))
            stop = _no_progress_stop(messages_state, failure_budget=budget)
            if stop is not None:
                return _stop_patch(stop, state, steps, answer_channel,
                                   node=node_name, speaker=effective_speaker)
            if local_steps >= max_steps:
                return _stop_patch(STOP_MAX_STEPS, state, steps, answer_channel,
                                   node=node_name, speaker=effective_speaker)
        def _label_speaker(raw: str | None) -> str | None:
            if not raw:
                return None
            if speaker_labels:
                return str(speaker_labels.get(raw, raw))
            return str(raw)

        history = [
            Message(
                m.get("role", "user"),
                m.get("content", ""),
                tool_calls=m.get("tool_calls"),
                tool_call_id=m.get("tool_call_id"),
                name=_label_speaker(m.get("speaker") or m.get("name")),
            )
            for m in messages_state
        ]
        private: list[Message] = []
        q = (state.get("question") or state.get("input")
             or state.get("goal") or state.get("x"))
        if not any(m.role == "user" for m in history):
            # The user's question lives in its own channel; surface it as the
            # first user turn, or the model sees an empty conversation and
            # answers "please provide a question".
            if q:
                history.insert(0, Message("user", str(q)))
        if context:
            def _sub_ctx(m: "re.Match[str]") -> str:
                name = m.group(1)
                if name not in state:
                    raise SpecError(
                        f"llm node {node_name!r}: context template references "
                        f"{{{name}}}, which is not a declared channel")
                if state.get(name) in (None, ""):
                    raise SpecError(
                        f"llm node {node_name!r}: context template needs "
                        f"{{{name}}}, but this run has no value for "
                        f"{name!r} (empty input). Give {name!r} a value "
                        f"(e.g. pass --input {name}=...) or add a default "
                        f"input in the template.")
                return str(state[name])
            rendered_ctx = _TEMPLATE_RE.sub(_sub_ctx, context).strip()
            if rendered_ctx:
                private = [Message("user", rendered_ctx)]
        # Role injection: a debate speaker gets "你现在扮演：正方" — the model
        # cannot infer a stance from a bare ``pro``/``con`` turn value. The
        # role is part of the system prompt (first, so it frames everything)
        # and the rendered request below carries it to the model and to
        # llm_meta.messages_sent (what the Lens shows as "what was sent").
        system_for_call = system
        if role_prompt and "{speaker}" in role_prompt and effective_speaker:
            _role_line = role_prompt.replace("{speaker}", str(effective_speaker))
            system_for_call = (system + "\n\n" + _role_line) if system else _role_line
        if system_for_call:
            history.insert(0, Message("system", system_for_call))
        # An isolated node (a single-turn writer, a critic, a summarizer) sends
        # ONLY its system prompt + rendered context: the public `messages`
        # channel is for multi-agent conversation, and feeding it to a
        # single-shot node leaks other nodes' prompts, tool syntax and earlier
        # copies of its own output into the model — visible in the Lens.
        request = list(private) if isolate else list(history)
        if isolate and system_for_call:
            request.insert(0, Message("system", system_for_call))
        if not isolate and private:
            # A non-isolated node keeps the public transcript AND its own
            # rendered context: the context is the node's private instruction
            # (e.g. "当前初稿：… 请评审"), which the model must see or it
            # answers an empty conversation.
            request.extend(private)
        if isolate and not private:
            # An isolated node carries its own context; a DEBATE speaker has
            # none, so it gets the shared transcript (system + its own turns
            # as user turns) — it must hear the problem and the opponent, just
            # not the other speakers' system prompts. A context-less isolated
            # node with no transcript falls back to the bare question.
            # ``speaker_labels`` gives the other side a readable label in the
            # transcript (``正方`` / ``反方``) instead of a raw turn key.
            shared = [m for m in history if m.role != "system"]
            if any(m.role == "user" for m in shared):
                request = ([Message("system", system_for_call)] if system_for_call else []) + shared
            elif q:
                request = [Message("user", str(q))]
                if system_for_call:
                    request.insert(0, Message("system", system_for_call))
        # Stream through the cleaner even for a provider that emits raw chunks:
        # a chat-template control token leaked by a custom LLM must never
        # reach the trace/Lens token events.
        stream = _CleanStream(ctx.emit_token)
        if (not single_turn and tool_mode == "native" and tool_schemas
                and _accepts_tools):
            response = _complete(request, stream, ctx, tools=tool_schemas)
        else:
            response = _complete(request, stream, ctx)
        stream.flush()
        reply = clean_model_text(str(getattr(response, "text", "") or "")).strip()
        budget_exhausted = not reply and getattr(response, "finish_reason", None) == "length"
        tcalls = list(getattr(response, "tool_calls", None) or [])
        # A near-empty reply ("#辩论#", "...", a bare tag) is not a real turn:
        # with min_reply_chars set (and retry_empty on) it is retried once and
        # then flagged by the shared empty-handling block below, so a debate
        # cannot carry a meaningless turn into the next round.
        near_empty = bool(min_reply_chars and reply and not tcalls
                          and not is_meaningful_text(reply))
        if retry_empty and (not reply or near_empty) and not tcalls:
            # One retry for either invalid form, with an explicit body/budget
            # hint; never retry twice if an empty reply becomes near-empty.
            request = request + [Message("user", "请直接输出正文，不要长篇思考；在输出预算内完成简短回答。")]
            stream = _CleanStream(ctx.emit_token)
            response = _complete(request, stream, ctx)
            stream.flush()
            reply = clean_model_text(str(getattr(response, "text", "") or "")).strip()
            budget_exhausted = budget_exhausted or (
                not reply and getattr(response, "finish_reason", None) == "length")
            tcalls = list(getattr(response, "tool_calls", None) or [])
            near_empty = bool(min_reply_chars and reply and not tcalls
                              and not is_meaningful_text(reply))
        if hasattr(ctx, "meta") and isinstance(ctx.meta, dict):
            usage = dict(getattr(response, "usage", None) or {})
            mocked = bool(getattr(response, "mocked", False))
            source = "mock" if mocked else ("cached" if usage.get("cached") else "real")
            llm_info: dict[str, Any] = {
                "model": str(getattr(response, "model", "") or ("mock" if mocked else "unknown")),
                "source": source,
                "tool_mode": tool_mode,
                "usage": usage,
                "finish_reason": getattr(response, "finish_reason", None),
                "attempt": len(ctx.meta.get("llm", {}).get("calls", [])),
                "calls": ctx.meta.get("llm", {}).get("calls", []),
                "provider": getattr(llm, "provider", None),
                "messages_sent": [
                    {"role": m.role, "content": m.content[:800] + ("…" if len(m.content) > 800 else "")}
                    for m in request[-20:]
                ],
            }
            if max_tokens is not None:
                # The output cap actually sent to the model — the Lens shows
                # it so "why did this reply stop at 200 tokens" is visible.
                llm_info["max_tokens"] = int(max_tokens)
            if tcalls:
                llm_info["tool_calls"] = tcalls
            ctx.meta["llm"] = llm_info
        asst_msg: dict[str, Any] = {"role": "assistant", "content": reply,
                                    "node": node_name}
        if effective_speaker:
            # Keep the raw turn key in state (routers and tests read it) and
            # carry the readable role label separately for display.
            asst_msg["speaker"] = effective_speaker
            if _raw_for_tag is not None and _raw_for_tag != effective_speaker:
                asst_msg["speaker_raw"] = _raw_for_tag
        if tcalls:
            asst_msg["tool_calls"] = tcalls
        patch: dict[str, Any] = {
            "messages": [asst_msg],
            "steps": steps + 1,
        }
        if retry_empty and (not reply or near_empty) and not tcalls:
            # Still empty after the retry: record it on the node's channel so
            # the router can stop instead of carrying an empty turn into a
            # summary. The message itself is kept (empty content) so the
            # Lens shows that the node produced nothing.
            reason = "near_empty_reply" if near_empty else "empty_reply"
            problem = reason
            if not reply and budget_exhausted:
                problem = ("empty_reply: 输出预算被 reasoning 耗尽（finish_reason=length，正文为空）；"
                           "建议提高 max_tokens 或换非 reasoning 模型。")
                # Use the existing reported-error event path, not a new Core
                # event or an inferred successful answer.
                patch["__error__"] = problem
            patch[record_empty or answer_channel] = problem
            # A terminal reason also tells a single-turn router "done" without
            # it having to know the template's private error channel; without
            # it a graph like reflection (write -> critic -> ...) routes the
            # empty first draft into the critic and loses the failure.
            patch["stop_reason"] = reason
            # The graph may still route to END on its own; this flag lets the
            # runtime report the run as incomplete instead of complete, so the
            # UI never presents a failed model turn as a success.
            patch[INDETERMINATE_FLAG] = True
            return patch
        if single_turn:
            # A plain LLM node is ONE turn per visit: no tool loop, so no
            # max_steps/no-progress stop_reason. Its reply is the node's
            # answer and always overwrites its answer_channel — a debate
            # speaker must keep its latest argument, not the first one.
            final_text = parse_final(reply)
            patch[answer_channel] = (final_text if final_text is not None
                                     else reply)
            if extra:
                # Fixed values a template node wrote alongside its mock reply
                # (reflection's first draft resets its counters here).
                for _k, _v in extra.items():
                    patch[_k] = dict(_v) if isinstance(_v, (dict, list)) else _v
            for _c in counters or ():
                patch[_c] = (state.get(_c, 0) if isinstance(state.get(_c, 0), int) else 0) + 1
            # A rewriter that returns its input unchanged made no progress:
            # flag it so the router can end the loop instead of letting the
            # critic reject an identical draft forever.
            if stop_on_unchanged and reply.strip() == str(state.get(stop_on_unchanged, "")).strip():
                patch["stop_reason"] = STOP_NO_PROGRESS
            if stop_reason and not patch.get("stop_reason"):
                # A single-turn node can end the run on a business condition
                # (e.g. a debate speaker giving a near-empty turn) without the
                # template having to name it.
                patch["stop_reason"] = stop_reason
            if postprocess:
                patch = _apply_llm_postprocess(reply, patch, postprocess)
            return patch
        has_tool_call = bool(tcalls) or bool(parse_tool_calls(reply))
        if not has_tool_call:
            # The model answered directly. A FINAL: line is the explicit answer
            # and always wins (it may follow a tool result in the same loop);
            # plain text only fills an answer that does not exist yet, so a
            # chatty "ok" never clobbers a tool result.
            final_text = parse_final(reply)
            if final_text is not None:
                patch[answer_channel] = final_text
            elif answer_channel not in state or not state.get(answer_channel):
                patch[answer_channel] = reply
            patch["stop_reason"] = STOP_FINAL_ANSWER
        elif _repeated_round(messages_state, _calls_in_message(asst_msg)):
            # The model asked for the exact same round again after it ran.
            # When that round already succeeded the results are in hand, so
            # nothing is re-executed: a FINAL in this reply is the answer, and
            # the loop ends on it. Without a FINAL (or when the earlier round
            # failed) the repeat ends the loop instead of burning max_steps.
            final_text = parse_final(reply)
            if final_text is not None and _round_already_answered(
                    messages_state, _calls_in_message(asst_msg)):
                patch[answer_channel] = final_text
                patch["stop_reason"] = STOP_FINAL_ANSWER
            else:
                patch["stop_reason"] = STOP_REPEATED_TOOL_CALL
                # A repeat round without a usable FINAL is a forced stop: the
                # loop gave up without an answer, so report incomplete (same
                # rule as the other forced stops in _stop_patch).
                patch[INDETERMINATE_FLAG] = True
        elif state.get("stop_reason") is not None:
            # A tool round means the loop continues: clear a stale reason (e.g.
            # an earlier ``final_answer``) so the run does not report it if a
            # custom edge later ends the graph without a fresh answer.
            patch["stop_reason"] = None
        return patch

    llm_node.__name__ = "llm_node"
    return llm_node


def _apply_llm_postprocess(reply: str, patch: dict[str, Any],
                           spec: dict[str, Any]) -> dict[str, Any]:
    """Turn a JSON-ish reply into a channel patch (opt-in, ``postprocess``).

    A template whose next node reads structured channels (a plan list, a
    result string) asks the model for JSON. The reply is parsed leniently:
    bare JSON, a ```json fence, or a JSON object embedded in prose. When no
    JSON object can be read the answer_channel write is kept as before (the
    trace still shows the raw reply) — a malformed reply must not crash the
    graph; with ``on_error`` set it is recorded on that channel instead.
    """
    if not isinstance(spec, dict):
        return patch
    raw = str(reply or "").strip()
    data: dict[str, Any] | None = None
    candidates = [raw]
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.S)
    if m:
        candidates.append(m.group(1))
    if "{" in raw and "}" in raw:
        candidates.append(raw[raw.find("{"): raw.rfind("}") + 1])
    for cand in candidates:
        try:
            obj = json.loads(cand)
        except Exception:
            continue
        if isinstance(obj, dict):
            data = obj
            break
    if data is None:
        on_error = str(spec.get("on_error") or "")
        if on_error:
            patch[on_error] = "invalid_json"
        return patch
    max_chars = int(spec.get("max_chars", 4000))
    keys = spec.get("keys")
    fallback = spec.get("fallback") or {}
    produced: dict[str, Any] = {}
    for k, v in data.items():
        if keys is not None and k not in keys:
            continue
        if isinstance(v, str) and len(v) > max_chars:
            v = v[:max_chars]
        produced[str(k)] = v
    for _ch in spec.get("coerce_list") or ():
        if _ch in produced:
            v = produced[_ch]
            if isinstance(v, str):
                produced[_ch] = [v] if v.strip() else []
            elif not isinstance(v, list):
                produced[_ch] = [v]
    if produced:
        patch.update(produced)
    for ch in fallback:
        if ch not in produced and ch not in patch:
            patch[ch] = raw
    return patch


def _extract_tool_arg(arguments: Any) -> str:
    if isinstance(arguments, dict):
        if "arg" in arguments:
            return str(arguments["arg"])
        if len(arguments) == 1:
            return str(next(iter(arguments.values())))
        return json.dumps(arguments, ensure_ascii=False)
    return str(arguments or "")


def make_tool_node(tools: dict[str, Callable[[str], str]],
                   *, answer_channel: str = "answer") -> Callable:
    """Execute ALL tool calls from the last assistant message.

    Native ``tool_calls`` and text ``TOOL: name | arg`` lines take the same
    path: every call runs in order, a failing tool becomes an ``error: ...``
    result instead of crashing the node, and each result is appended as a
    ``role: tool`` message. The answer channel receives the round's result —
    bare for a one-call round, every result joined for a multi-call round;
    when the same reply also carried a ``FINAL:`` line and every tool succeeded,
    that FINAL text is adopted instead — never before the tools have run. A
    round whose identical calls already ran successfully is not re-executed:
    its earlier results are reused.
    """

    def tool_node(state: dict[str, Any], ctx: Any) -> dict[str, Any]:
        last = _last_assistant(state.get("messages", []))
        if not last:
            return {}
        native_calls = last.get("tool_calls") or []
        if native_calls:
            calls = [
                (str(tc.get("name", "")).strip(), tc.get("arguments"))
                for tc in native_calls
            ]
        else:
            calls = parse_tool_calls(str(last.get("content") or ""))
        if not calls:
            return {}
        # A round that already ran successfully is never re-executed (e.g. the
        # same calls proposed again in a reply that also carries a FINAL). The
        # prior results are reused verbatim so the tool count cannot drift and
        # the answer keeps every result.
        calls_norm = _calls_in_message(last)
        already = _round_already_answered(state.get("messages", []), calls_norm)
        out_msgs: list[dict[str, Any]] = []
        used: list[str] = []
        results: list[str] = []
        errors: list[dict[str, str]] = []
        for idx, (name, raw_arg) in enumerate(calls):
            arg = (_extract_tool_arg(raw_arg) if native_calls else str(raw_arg)).strip()
            result = _reused_result(state.get("messages", []), name, arg) if already else None
            if result is None:
                fn = tools.get(name)
                if fn is None:
                    result = f"error: unknown tool {name!r}"
                else:
                    try:
                        result = fn(arg)
                    except Exception as exc:  # noqa: BLE001 - reported, not fatal
                        result = f"error: {type(exc).__name__}: {exc}"
                result = str(result)
                if is_error_result(result):
                    errors.append({"tool": name, "arg": arg, "error": result})
                used.append(name)
            results.append(result)
            msg: dict[str, Any] = {
                "role": "tool",
                "name": name,
                "arg": arg,
                "result": result,
                "content": f"{name}({arg}) = {result}",
            }
            if native_calls:
                msg["tool_call_id"] = str(native_calls[idx].get("id") or f"call_{idx}")
            out_msgs.append(msg)
        # A one-call round writes its bare result (the historical contract the
        # forced-stop path relies on). A multi-call round must keep every
        # result, never just the last one: a two-tool round must not collapse
        # to ``answer == "<second result>"``.
        answer_value = (results[0] if len(calls) == 1
                        else "; ".join(f"{name}({arg}) = {result}"
                                       for (name, arg), result in zip(calls_norm, results)))
        patch: dict[str, Any] = {
            "messages": out_msgs,
            "tools_used": used,
            answer_channel: answer_value,
        }
        if not errors:
            final_text = parse_final(str(last.get("content") or ""))
            if final_text is not None:
                patch[answer_channel] = final_text
        else:
            patch["__error__"] = {"code": "tool_error", "errors": errors}
        return patch

    tool_node.__name__ = "tool_node"
    return tool_node


def make_interrupt_node(*, question: str, payload: dict[str, Any] | None = None,
                        resume_into: str) -> Callable:
    """Write ``__interrupt__``: the run pauses and waits for a human payload."""

    def interrupt_node(state: dict[str, Any], ctx: Any) -> dict[str, Any]:
        body = dict(payload or {})
        rendered_q = _TEMPLATE_RE.sub(
            lambda m: str(state[m.group(1)]) if m.group(1) in state else m.group(0),
            question,
        )
        body.setdefault("question", rendered_q)
        return {
            "__interrupt__": {
                "node": ctx.node,
                "payload": body,
                "resume_schema": None,
                "resume_into": resume_into,
            }
        }

    interrupt_node.__name__ = "interrupt_node"
    return interrupt_node


def _compile_map_item_code(path: str, src: str) -> Callable:
    """Compile inline map ``code`` into a one-argument (item) function.

    The snippet receives ``item`` (plus ``state`` for context) and returns the
    transformed item — either via ``return`` or as a bare expression.
    """
    src = src.strip()
    if not src:
        raise _err(path, "inline code must not be empty")
    if "\n" not in src and not src.lstrip().startswith("return"):
        src = f"return {src}"
    body = textwrap.indent(textwrap.dedent(src), "    ")
    try:
        ns: dict[str, Any] = {}
        exec(f"def _map_item(item, state=None):\n{body}", ns)
        return ns["_map_item"]
    except SyntaxError as exc:
        raise _err(path, f"inline code syntax error: {exc}") from exc


def make_python_node(fn: Callable) -> Callable:
    return fn


def _compile_inline_code(path: str, code: str) -> Callable:
    """Compile an inline ``code`` string into a node function.

    §10 update (user decision): specs may embed small snippets. The snippet
    runs under ``exec`` with ``state`` (and ``ctx``) in scope; ``return`` a
    patch dict (or a single expression whose value is the patch). Errors
    surface as SpecError with the JSON path — same loudness as every other
    spec mistake. Deliberately tiny: the sandbox stance (DESIGN §10
    「不做权限/沙箱」) is unchanged — this is a learning tool on trusted specs.
    """
    src = code.strip()
    if not src:
        raise _err(path, "inline code must not be empty")
    if "\n" not in src and not src.lstrip().startswith("return"):
        # single expression: its value is the patch
        src = f"return {src}"
    if src.lstrip().startswith("return") or "\n    return" in src or "\nreturn" in src:
        # wrap in a function so `return` works naturally
        body = "\n".join(("    " + line) if line.strip() else line
                          for line in src.split("\n"))
        src = "def _snippet(state, ctx=None):\n" + body
        mode = "exec"
    else:
        mode = "exec"
    try:
        compiled = compile(src, f"<spec:{path}>", mode)
    except SyntaxError as exc:
        raise _err(path, f"inline code has a syntax error: {exc}") from exc

    def inline_node(state: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
        env: dict[str, Any] = {"state": state, "ctx": ctx}
        try:
            if src.lstrip().startswith("def _snippet"):
                env["_fn"] = None
                exec(compiled, env)  # noqa: S102 - documented §10 feature
                out = env["_snippet"](state, ctx)
            else:
                exec(compiled, env)  # noqa: S102
                out = env.get("__returned__")
        except SpecError:
            raise
        except Exception as exc:  # runtime error inside the snippet
            raise SpecError(f"{path}: inline code raised "
                            f"{type(exc).__name__}: {exc}") from exc
        return out or {}

    inline_node.__name__ = "inline_node"
    return inline_node


# --------------------------------------------------------------------------
# Declarative templates: transform / map / subgraph
# --------------------------------------------------------------------------
_TEMPLATE_RE = re.compile(r"\{([a-zA-Z_]\w*)\}")


def make_transform_node(path: str, writes: dict[str, str]) -> Callable:
    """Declarative state rewrite: ``"set": {"out": "Q: {question}"}``.

    Each value is a template whose ``{channel}`` placeholders are substituted
    from the current state. The written channel must be declared (the kernel
    rejects unknown channels anyway) — this node is for the common "combine a
    few channels into a string/dict" step that would otherwise be a trivial
    python function.
    """

    def transform_node(state: dict[str, Any], ctx: Any) -> dict[str, Any]:
        patch: dict[str, Any] = {}
        for channel, template in writes.items():
            def sub(m: "re.Match[str]") -> str:
                name = m.group(1)
                if name not in state:
                    raise SpecError(
                        f"{path}: template for {channel!r} references "
                        f"{{{name}}}, which is not a declared channel")
                return str(state[name])
            patch[channel] = _TEMPLATE_RE.sub(sub, str(template))
        return patch

    transform_node.__name__ = "transform_node"
    return transform_node


def make_map_node(path: str, fn: Callable, *, over: str, into: str) -> Callable:
    """Fan-out: call ``fn`` on each item of channel ``over``, collect into ``into``.

    ``fn`` must have the signature ``(item: Any) -> Any``. The results append
    via the target channel's reducer — declare it ``add`` to accumulate across
    supersteps, or a plain type to overwrite with this node's whole result.
    """

    def map_node(state: dict[str, Any], ctx: Any) -> dict[str, Any]:
        items = state.get(over)
        if items is None:
            raise SpecError(f"{path}: channel {over!r} has no value yet")
        if not isinstance(items, list):
            raise SpecError(f"{path}: channel {over!r} must be a list, "
                            f"got {type(items).__name__}")
        return {into: [fn(item) for item in items]}

    map_node.__name__ = "map_node"
    return map_node


def make_llm_map_node(path: str, llm: Any, *, system: str,
                      over: str, into: str) -> Callable:
    """Fan-out that calls the model once per item (``map`` + LLM).

    The deterministic ``map`` node applies a pure Python function to each item;
    this is the same fan-out shape where the per-item work is a model call —
    a real-model map-reduce template must not pretend ``item.upper()`` is
    analysis. Each item gets its own fresh conversation (system + the item),
    so items cannot leak context into each other; the collected replies land
    in ``into`` exactly like the plain map node.
    """

    def llm_map_node(state: dict[str, Any], ctx: Any) -> dict[str, Any]:
        items = state.get(over)
        if items is None:
            raise SpecError(f"{path}: channel {over!r} has no value yet")
        if not isinstance(items, list):
            raise SpecError(f"{path}: channel {over!r} must be a list, "
                            f"got {type(items).__name__}")
        replies: list[str] = []
        calls: list[dict[str, Any]] = []
        for item in items:
            history = [Message("system", system),
                       Message("user", str(item))]
            response = _invoke_model(llm, ctx, history, on_token=ctx.emit_token)
            text = str(getattr(response, "text", "") or "").strip()
            replies.append(text)
            calls.append({
                "item": str(item),
                "reply": text[:300],
                "model": str(getattr(response, "model", "") or ""),
                **ctx.meta["llm"]["calls"][-1],
            })
        if hasattr(ctx, "meta") and isinstance(ctx.meta, dict):
            last = calls[-1] if calls else {}
            ctx.meta["llm"] = {
                "model": last.get("model") or "unknown",
                "source": last.get("source", "unknown"),
                "tool_mode": "map",
                "usage": {},
                "item_count": len(items),
                "calls": calls,
            }
        return {into: replies}

    llm_map_node.__name__ = "llm_map_node"
    return llm_map_node


def make_subgraph_node(path: str, sub_graph: Any, *, inputs: dict[str, str],
                       outputs: dict[str, str],
                       record_run_channel: str | None = None,
                       trace_dir: str = "traces") -> Callable:
    """Run a nested spec's compiled graph as one node.

    ``inputs`` maps *this graph's* channels to the child's input channels;
    ``outputs`` maps child final-state channels back into ours. The child runs
    its own full Runtime with its own trace/checkpoints — the parent trace
    records the child's run_id, so the two traces stay joinable. LLM spec and
    thread inheritance: the child gets a ``<parent-thread>/<node>`` thread id.
    ``trace_dir`` is where the child's trace and checkpoints land; build_graph
    threads it down so callers never touch module state.
    """

    def subgraph_node(state: dict[str, Any], ctx: Any) -> dict[str, Any]:
        from .checkpoint import CheckpointStore
        from .events import ListSink
        from .runtime import RunConfig, Runtime

        child_in = {child: state[mine] for mine, child in inputs.items()}
        sink = ListSink()
        store = CheckpointStore(trace_dir)
        child_rt = Runtime(sub_graph, store, sink)
        child_cfg = RunConfig(thread_id=f"{ctx.thread_id}/{ctx.node}")
        result = child_rt.invoke(child_in, child_cfg)
        # Child traces remain events, not Studio state or inferred counters.
        ctx.meta["subgraph_events"] = [json.loads(e.to_json()) for e in sink.events]
        os.makedirs(trace_dir, exist_ok=True)
        with open(os.path.join(trace_dir, f"{result.run_id}.jsonl"), "w", encoding="utf-8") as fh:
            for event in sink.events:
                fh.write(event.to_json() + "\n")
        if result.status != "complete":
            raise SpecError(
                f"{path}: subgraph run {result.run_id} ended '{result.status}'"
                + (f" ({result.error})" if result.error else ""))
        patch = {mine: result.state[child]
                 for mine, child in outputs.items() if child in result.state}
        if record_run_channel:
            patch[record_run_channel] = result.run_id
        return patch

    subgraph_node.__name__ = "subgraph_node"
    return subgraph_node


# --------------------------------------------------------------------------
# Router conditions
# --------------------------------------------------------------------------
def cond_tool_call(state: dict[str, Any]) -> str:
    """Route key: ``tools`` when the last assistant message calls a tool (native or text).

    A terminal ``stop_reason`` (repeated call, failure budget, cycle, max_steps)
    ends the loop at once; otherwise a second identical tool round ends the
    loop instead of repeating the same failing call until ``max_steps`` — the
    first repeat is still allowed so a transient failure can be retried once.
    """
    if state.get("stop_reason") in TERMINAL_STOP_REASONS or state.get("stop_reason") == STOP_NO_PROGRESS:
        return "end"
    messages = state.get("messages", [])
    last = _last_assistant(messages)
    if last and _calls_in_message(last):
        if _repeats_previous_tool_round(messages):
            return "end"
        return "tools"
    return "end"


def cond_always(state: dict[str, Any]) -> str:
    return "tools"


CONDITIONS: dict[str, Callable[[dict[str, Any]], str]] = {
    "tool_call": cond_tool_call,
    "always": cond_always,
}


def _build_condition(source: str, cond: str,
                     mapping: dict[str, str]) -> Callable:
    if isinstance(cond, dict) and "code" in cond:
        fn = _compile_inline_code(f"edges.{source}.condition", str(cond["code"]))
    elif cond.startswith("python:"):
        fn = _resolve_ref(cond[len("python:"):], f"edges.{source}.condition")
    elif cond in CONDITIONS:
        fn = CONDITIONS[cond]
    else:
        raise _err(f"edges.{source}.condition",
                   f"unknown condition {cond!r}; have {sorted(CONDITIONS)} or 'python:...'")
    def router(state: dict[str, Any]) -> str:
        key = fn(state)
        if key not in mapping:
            raise SpecError(
                f"router {cond!r} returned {key!r}, which is not a key of the "
                f"mapping {sorted(mapping)} declared for {source!r}"
            )
        return key
    return router


# --------------------------------------------------------------------------
# Compile
# --------------------------------------------------------------------------
def _parse_layout(raw: Any, nodes: dict[str, Any]) -> dict[str, list[float]]:
    """Parse optional visual node coordinates ``spec._layout = {node: [x, y]}``.

    Purely visual metadata forwarded into ``graph.snapshot()`` so Lens renders
    the exact layout arranged in Builder. Unknown node keys are ignored gently
    so chat-level node deletions never break a saved spec.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise _err("_layout", "must be an object mapping node name -> [x, y]")
    import math as _math

    out: dict[str, list[float]] = {}
    for k, val in raw.items():
        if k not in nodes and k != "__end__":
            continue
        if (
            isinstance(val, (list, tuple))
            and len(val) >= 2
            and isinstance(val[0], (int, float))
            and isinstance(val[1], (int, float))
            and _math.isfinite(val[0])
            and _math.isfinite(val[1])
        ):
            out[str(k)] = [round(float(val[0]), 1), round(float(val[1]), 1)]
    return out


def build_graph(spec: dict[str, Any], *, llm_spec: str | None = None,
                spec_dir: str | None = None,
                trace_dir: str = "traces",
                llm: Any = None) -> StateGraph:
    """Compile a spec dict into a ``StateGraph`` — ordinary kernel path after.

    ``spec_dir`` resolves subgraph spec paths (relative to the parent spec's
    directory); ``run_spec`` sets it automatically. ``trace_dir`` is where
    sub-graph traces and checkpoints land; runners pass their trace directory
    so sub-graph traces sit beside the parent's without touching module state.
    ``llm`` injects a ready LLM instance (tests pass a counting fake here);
    when omitted the spec's ``llm`` section / ``llm_spec`` builds one as usual.
    """
    if not isinstance(spec, dict):
        raise SpecError("spec must be a JSON object")
    spec_dir = spec_dir or "."
    name = spec.get("name") or "spec-graph"

    schema = _build_schema(spec)
    graph = StateGraph(schema, name=name)

    tools = _tool_table(spec)
    llm_cfg = spec.get("llm") or {}
    needs_llm = any(isinstance(n, dict) and (n.get("type") == "llm" or
                    (n.get("type") == "map" and n.get("llm")))
                    for n in (spec.get("nodes") or {}).values())
    if llm is not None:
        pass
    elif not needs_llm:
        # Control-only graphs do not even construct a provider client. Children
        # independently resolve the inherited llm_spec when they need it.
        from .llm import MockLLM
        llm = MockLLM()
    elif llm_spec:
        llm = load_llm(llm_spec)
    elif llm_cfg.get("replies") or llm_cfg.get("script") or "default" in llm_cfg:
        # An inline mock script: deterministic, offline, trace-reproducible —
        # the same MockLLM the hand-written examples drive their loops with.
        from .llm import MockLLM, ScriptedRule

        rules = [ScriptedRule(contains=r["contains"], reply=r["reply"])
                 for r in llm_cfg.get("script") or []]
        llm = MockLLM(
            script=rules,
            replies=list(llm_cfg.get("replies") or []),
            default=str(llm_cfg.get("default", "ok")),
        )
    else:
        llm = load_llm(str(llm_cfg.get("spec") or "mock"))

    selected_llm = llm_spec or str(llm_cfg.get("spec") or "mock")
    if ":" in selected_llm:
        # Safe identity metadata only; no credential or endpoint serialization.
        try:
            setattr(llm, "provider", selected_llm.split(":", 1)[0])
        except AttributeError:
            pass  # A supplied slots-only LLM still satisfies the LLM protocol.

    nodes: dict[str, dict[str, Any]] = spec.get("nodes") or {}
    if not isinstance(nodes, dict) or not nodes:
        raise _err("nodes", "declare at least one node")
    graph.layout = _parse_layout(spec.get("_layout"), nodes)

    for node_name, cfg in nodes.items():
        path = f"nodes.{node_name}"
        if not isinstance(cfg, dict) or "type" not in cfg:
            raise _err(path, 'each node needs a "type"')
        ntype = cfg["type"]
        _desc = str(cfg.get("desc", cfg.get("description", "")))
        _kw: dict[str, Any] = {}
        if _desc:
            _kw["description"] = _desc
        _kind = cfg.get("kind") or cfg.get("tags")
        if _kind:
            _kw["tags"] = tuple(_kind) if isinstance(_kind, (list, tuple)) else (_kind,)
        if ntype == "llm":
            tool_mode = str(cfg.get("tool_mode", "text")).strip().lower()
            if tool_mode not in ("text", "native"):
                raise _err(f"{path}.tool_mode",
                           f"unknown tool_mode {tool_mode!r}; have 'text' or 'native'")
            system = str(cfg.get("system", ""))
            context = str(cfg.get("context", ""))
            if context:
                # Compile-time check: every {channel} a node injects must be
                # declared, so a typo fails at validate_spec instead of as a
                # node_error after the model was already called. ``{speaker}``
                # is special: a role prompt is not a state channel.
                declared = spec.get("state") or {}
                for _ref in _TEMPLATE_RE.findall(context):
                    if _ref == "speaker":
                        continue
                    if _ref not in declared:
                        raise _err(f"{path}.context",
                                   f"context template references {{{_ref}}}, "
                                   f"which is not a declared channel")
            # A node that declares NO tool_loop consumer is a plain
            # conversational turn (debate speaker, rewrite, summarizer): it
            # never runs a tool loop, so max_steps / no-progress semantics do
            # not apply and it must not accumulate a tool-loop budget.
            tool_loop_nodes = [
                n for n, c in nodes.items()
                if isinstance(c, dict) and c.get("type") == "tool_loop"
            ]
            single_turn = bool(cfg.get("single_turn", not tool_loop_nodes))
            speaker = cfg.get("speaker")
            if speaker is not None:
                speaker = str(speaker)
            if tools and tool_mode == "text" and not single_turn:
                # tell the model which tools exist and how to call them, or it
                # guesses "tools are not available in this environment"
                listing = "; ".join(sorted(tools))
                system += (f"\n\n可用工具：{listing}。"
                           f"需要调用时，每个工具单独写一行 `TOOL: 工具名 | 参数`；"
                           f"一次可以写多行，执行完再根据结果回答。")
            max_steps = int(cfg.get("max_steps", MAX_STEPS_DEFAULT))
            failure_budget = cfg.get("failure_budget")
            if failure_budget is not None:
                if (isinstance(failure_budget, bool)
                        or not isinstance(failure_budget, int)
                        or failure_budget < 1):
                    raise _err(f"{path}.failure_budget",
                               "failure_budget must be a positive integer")
            answer_channel = str(cfg.get("answer_channel", "answer"))
            schemas = _openai_tool_schemas(tools) if (tools and tool_mode == "native") else None
            extra = cfg.get("extra")
            if extra is not None and not isinstance(extra, dict):
                raise _err(f"{path}.extra", "extra must be a mapping of channel -> value")
            counters = cfg.get("counters")
            if counters is not None:
                if not isinstance(counters, list) or not all(
                        isinstance(c, str) and c for c in counters):
                    raise _err(f"{path}.counters", "counters must be a list of channel names")
            retry_empty = cfg.get("retry_empty", 0)
            if isinstance(retry_empty, bool) or retry_empty not in (0, 1):
                raise _err(f"{path}.retry_empty", "retry_empty must be 0 or 1")
            # The empty-reply failure flag only exists when the node opted
            # into retry_empty handling; a plain llm node (retry_empty=0) and
            # specs written before that channel existed must keep compiling.
            record_empty = str(cfg.get("record_empty", ""))
            declared = spec.get("state") or {}
            if record_empty and record_empty not in declared:
                raise _err(f"{path}.record_empty",
                           f"record_empty channel {record_empty!r} is not declared in state")
            # isolate defaults to single_turn: a single-purpose LLM node
            # (critic / rewrite / summarize) must see only its own system +
            # context, never the shared public transcript (which would leak
            # other nodes' prompts into the model and the Lens). A shared
            # conversational node opts out with isolate: false.
            isolate = bool(cfg.get("isolate", single_turn))
            postprocess = cfg.get("postprocess")
            if postprocess is not None and not isinstance(postprocess, dict):
                raise _err(f"{path}.postprocess", "postprocess must be a mapping")
            speaker_labels = cfg.get("speaker_labels")
            if speaker_labels is not None:
                if not isinstance(speaker_labels, dict) or not all(
                        isinstance(k, str) and isinstance(v, str)
                        for k, v in speaker_labels.items()):
                    raise _err(f"{path}.speaker_labels",
                               "speaker_labels must be a mapping of speaker -> role label")
            role_prompt = str(cfg.get("role_prompt", ""))
            min_reply_chars = cfg.get("min_reply_chars", 0)
            if isinstance(min_reply_chars, bool) or not isinstance(min_reply_chars, int) \
                    or min_reply_chars < 0:
                raise _err(f"{path}.min_reply_chars",
                           "min_reply_chars must be a non-negative integer")
            max_tokens = cfg.get("max_tokens")
            if max_tokens is not None:
                if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) \
                        or max_tokens < 1:
                    raise _err(f"{path}.max_tokens",
                               "max_tokens must be a positive integer")
            stop_on_unchanged = str(cfg.get("stop_on_unchanged", ""))
            if stop_on_unchanged and stop_on_unchanged not in declared:
                raise _err(f"{path}.stop_on_unchanged",
                           f"stop_on_unchanged channel {stop_on_unchanged!r} is not declared in state")
            speaker_override = None
            _speaker_channel = cfg.get("speaker_channel")
            if _speaker_channel:
                if _speaker_channel not in declared:
                    raise _err(f"{path}.speaker_channel",
                               f"speaker_channel {_speaker_channel!r} is not declared in state")
            graph.add_node(node_name, make_llm_node(
                llm, system=system, max_steps=max_steps,
                answer_channel=answer_channel,
                tool_mode=tool_mode, tool_schemas=schemas,
                failure_budget=failure_budget,
                single_turn=single_turn, speaker=speaker, context=context,
                extra=extra, counters=counters,
                isolate=isolate, retry_empty=int(retry_empty),
                record_empty=record_empty, stop_on_unchanged=stop_on_unchanged,
                speaker_channel=_speaker_channel,
                postprocess=postprocess,
                speaker_labels=speaker_labels,
                role_prompt=role_prompt,
                min_reply_chars=int(min_reply_chars),
                max_tokens=int(max_tokens) if max_tokens is not None else None,
                stop_reason=str(cfg.get("stop_reason") or "") or None,
            ), **_kw)
        elif ntype == "tool_loop":
            graph.add_node(
                node_name,
                make_tool_node(tools, answer_channel=str(cfg.get("answer_channel", "answer"))),
                **_kw,
            )
        elif ntype == "interrupt":
            resume_into = cfg.get("resume_into")
            if not resume_into:
                raise _err(f"{path}.resume_into", "interrupt needs a resume_into node")
            graph.add_node(node_name, make_interrupt_node(
                question=str(cfg.get("question", "Approve?")),
                payload=cfg.get("payload"),
                resume_into=str(resume_into),
            ), **_kw)
        elif ntype == "python":
            ref, code = cfg.get("fn"), cfg.get("code")
            if code is not None:
                if ref:
                    raise _err(path, "python node takes fn OR code, not both")
                graph.add_node(node_name, make_python_node(
                    _compile_inline_code(path, str(code))), **_kw)
            elif ref:
                graph.add_node(node_name, make_python_node(
                    _resolve_ref(str(ref), f"{path}.fn")), **_kw)
            else:
                raise _err(f"{path}.fn", "python node needs fn: 'module:func' or code: '...'")
        elif ntype == "transform":
            writes = cfg.get("set")
            if not isinstance(writes, dict) or not writes:
                raise _err(f"{path}.set",
                           'transform needs {"set": {"channel": "template with {refs}"}}')
            for ch in writes:
                if ch not in spec.get("state", {}):
                    raise _err(f"{path}.set.{ch}",
                               f"channel {ch!r} is not declared in state")
            graph.add_node(node_name, make_transform_node(path, dict(writes)), **_kw)
        elif ntype == "map":
            ref, map_code = cfg.get("fn"), cfg.get("code")
            over, into = cfg.get("over"), cfg.get("into")
            llm_map = bool(cfg.get("llm"))
            if not ref and map_code is None and not llm_map:
                raise _err(f"{path}.fn",
                           "map needs fn: 'module:func(item) -> item', code: 'return ...', "
                           "or llm: true with system")
            if ref and map_code is not None:
                raise _err(f"{path}.fn", "map node takes fn OR code, not both")
            if not over or not into:
                raise _err(f"{path}.over/.into", "map needs over (list channel) and into (result channel)")
            if over not in spec.get("state", {}) or into not in spec.get("state", {}):
                raise _err(path, "over and into must be declared channels")
            if llm_map:
                if not str(cfg.get("system", "")).strip():
                    raise _err(f"{path}.system",
                               "an llm map node needs a system prompt")
                graph.add_node(node_name, make_llm_map_node(
                    path, llm, system=str(cfg["system"]),
                    over=str(over), into=str(into)), **_kw)
            elif map_code is not None:
                # inline map code runs per item: compile a one-arg function
                src = str(map_code).strip()
                fn = _compile_map_item_code(f"{path}.code", src)
                graph.add_node(node_name, make_map_node(
                    path, fn, over=str(over), into=str(into)), **_kw)
            else:
                fn = _resolve_ref(str(ref), f"{path}.fn")
                graph.add_node(node_name, make_map_node(
                    path, fn, over=str(over), into=str(into)), **_kw)
        elif ntype == "memory":
            read = cfg.get("read") or None
            write = cfg.get("write") or None
            if not read and not write:
                raise _err(f"{path}.read/.write",
                           'memory needs {"read": {"channel": "var"}} and/or '
                           '{"write": {"var": "channel"}}')
            state_decl = spec.get("state", {})
            for channel in (read or {}):
                if channel not in state_decl:
                    raise _err(f"{path}.read.{channel}",
                               f"channel {channel!r} is not declared in state")
            for src in (write or {}).values():
                if isinstance(src, str) and not _TEMPLATE_RE.search(src) and src not in state_decl:
                    raise _err(f"{path}.write.{src}",
                               f"channel {src!r} is not declared in state")
            graph.add_node(node_name, make_memory_node(
                path, read=dict(read) if read else None,
                write=dict(write) if write else None), **_kw)
        elif ntype == "subgraph":
            ref = cfg.get("spec")
            if isinstance(ref, dict):
                sub_spec = ref  # inline sub-spec (used by templates like master_router)
                sub_spec_path = None
            else:
                if not ref:
                    raise _err(f"{path}.spec", "subgraph needs spec: path to a JSON spec")
                sub_spec_path = os.path.join(spec_dir, str(ref)) if not os.path.isabs(str(ref)) else str(ref)
                sub_spec = load_spec(sub_spec_path)
            inputs, outputs = cfg.get("inputs") or {}, cfg.get("outputs") or {}
            for mine, child in inputs.items():
                if mine not in spec.get("state", {}) or child not in sub_spec.get("state", {}):
                    raise _err(f"{path}.inputs.{mine}",
                               "both sides of an input mapping must be declared channels")
            for mine, child in outputs.items():
                if mine not in spec.get("state", {}) or child not in sub_spec.get("state", {}):
                    raise _err(f"{path}.outputs.{mine}",
                               "both sides of an output mapping must be declared channels")
            if cfg.get("run_into") and cfg["run_into"] not in spec.get("state", {}):
                raise _err(f"{path}.run_into",
                           f"channel {cfg['run_into']!r} is not declared in state")
            sub_graph = build_graph(sub_spec, llm_spec=llm_spec,
                                    spec_dir=(os.path.dirname(sub_spec_path)
                                              if sub_spec_path else spec_dir),
                                    trace_dir=trace_dir)
            node_child = sub_graph.compile().graph.snapshot()
            graph.add_node(node_name, make_subgraph_node(
                path, sub_graph.compile(), inputs=dict(inputs), outputs=dict(outputs),
                record_run_channel=str(cfg["run_into"]) if cfg.get("run_into") else None,
                trace_dir=trace_dir),
                child=node_child, **_kw)
        else:
            # §10 update: plugin-registered node types — a plugin manifest's
            # ``node_types`` entry names a factory callable; the spec node's
            # remaining keys are passed to it as keyword arguments (minus the
            # shared desc/kind keys the kernel already consumed). A factory
            # returns a node fn(state[, ctx]) -> patch, same contract as
            # python nodes; unknown plugin types fail loudly with the full
            # registry in the message.
            factory = registry().node_types().get(ntype)
            if factory is None:
                raise _err(f"{path}.type",
                           "unknown node type "
                           f"{ntype!r}; have llm | tool_loop | interrupt | python | "
                           "transform | map | memory | subgraph + plugin types "
                           f"{sorted(registry().node_types())}")
            extra = {k: v for k, v in cfg.items()
                     if k not in ("type", "desc", "description", "kind", "tags")}
            node_fn = factory(**extra) if extra else factory()
            graph.add_node(node_name, node_fn, **_kw)

    # -- edges ---------------------------------------------------------------
    edges = spec.get("edges")
    if not isinstance(edges, dict):
        raise _err("edges", 'declare edges: {"node": "target", ["t1","t2"] or {"condition": ...}}')

    for source, target_spec in edges.items():
        path = f"edges.{source}"
        if isinstance(target_spec, list):
            # multiple plain outgoing edges from one node: ["a", "b", ...]
            targets = [t if isinstance(t, str) else None for t in target_spec]
            if any(t is None for t in targets):
                raise _err(path, "edge list items must be node names or \"__end__\"")
            for t in targets:
                real = END if t == "__end__" else t
                if real != END and real not in nodes:
                    raise _err(path, f"target node {t!r} is not declared")
                graph.add_edge(source, real)
            continue
        if isinstance(target_spec, str):
            if source == "entry":
                continue  # handled below
            target = "__end__" if target_spec == "__end__" else target_spec
            graph.add_edge(source, END if target == "__end__" else target)
        elif isinstance(target_spec, dict):
            cond = target_spec.get("condition")
            then = target_spec.get("then")
            if not cond or not isinstance(then, dict):
                raise _err(path, 'conditional edge needs {"condition": ..., "then": {...}}')
            mapping: dict[str, str] = {}
            descriptions: dict[str, str] = {}
            for key, tgt in then.items():
                real = END if tgt == "__end__" else tgt
                if real != END:
                    if real not in nodes:
                        raise _err(f"{path}.then.{key}",
                                   f"target node {real!r} is not declared")
                mapping[key] = real
                descriptions[key] = target_spec.get("descriptions", {}).get(key, key)
            router = _build_condition(source, cond, mapping)
            graph.add_conditional_edges(
                source, router, mapping,
                name=f"route_after_{source}",
                descriptions=descriptions,
            )
        else:
            raise _err(path, "edge must be a target string or a conditional object")

    entry = spec.get("entry") or edges.get("entry")
    if not entry:
        raise _err("entry", 'set "entry": "<node>" (or edges.entry)')
    graph.set_entry(str(entry))

    return graph


def run_spec(path: str, inputs: dict[str, Any], *, trace_dir: str = "traces",
             llm_spec: str | None = None) -> list:
    """Load a spec, run it once, write the trace — the CLI entry point.

    Thin adapter over :func:`runs.run_spec` (the single deep runner): the CLI
    needs a different return shape (the event list, rendered to the terminal)
    but must not fork the build/run/persist sequence into a second
    implementation. The trace is read back to hand the CLI its event list —
    runs.run_spec owns the single write path.
    """
    import os

    from . import runs as _runs
    from .events import Event

    spec = load_spec(path)
    path = os.path.abspath(path)
    provider, _, model = (llm_spec.partition(":") if llm_spec else (None, "", ""))
    result, _, _record = _runs.run_spec(
        spec, inputs, trace_dir=trace_dir,
        thread_id=os.path.splitext(os.path.basename(path))[0],
        provider=provider or None, model=model or None,
        spec_dir_override=os.path.dirname(path))
    events = []
    with open(os.path.join(trace_dir, f"{result.run_id}.jsonl"),
              encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                events.append(Event(**json.loads(line)))
    print(f"\n[trace written to {os.path.join(trace_dir, result.run_id + '.jsonl')}]")
    return events
