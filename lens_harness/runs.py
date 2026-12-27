"""run_spec — the deep module for "run (or resume) a spec from end to end".

One interface hides the whole assembly: graph build, checkpoint store, event
sink, trace persistence, plugin hooks, and the real-LLM spec rewrite. Callers
(studio session, CLI, tests) pass a spec plus options and get back
``(RunResult, trace_path, record)`` — no HTTP, no StudioSession, no imports of
five subsystems at the call site.

The interface is the test surface: a test calls ``run_spec`` directly.
"""

from __future__ import annotations

import json
import copy
import os
import time
from typing import Any

from . import dsl
from .checkpoint import CheckpointStore
from .events import ListSink
from .runtime import RunConfig, Runtime, RunResult
from .plugins import registry as plugin_registry
from .run_summary import execution_spec, summarize_run

#: Directory that holds spec-referenced tool modules (module:func refs).
SPEC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")


def apply_llm_mode(
    spec: dict[str, Any],
    *,
    provider: str | None,
    key: str | None,
    real_llm: bool,
) -> dict[str, Any]:
    """Rewrite *spec* for the configured LLM mode and export the API key.

    - provider set: strip inline ``llm`` mocks (top level and nested subgraphs)
      so llm nodes talk to the configured vendor endpoint.
    - real_llm on: template nodes that only PRETEND to be the model
      (type python, kind llm) become real llm nodes using the template's
      ``real_llm`` system prompts; missing entry = leave mock.
    """
    spec = copy.deepcopy(spec)
    for node in (spec.get("nodes") or {}).values():
        if isinstance(node, dict) and isinstance(node.get("spec"), dict):
            node["spec"] = apply_llm_mode(node["spec"], provider=provider,
                                          key=None, real_llm=real_llm)
    if provider:
        spec.pop("llm", None)
        for _n in (spec.get("nodes") or {}).values():
            if isinstance(_n, dict) and isinstance(_n.get("spec"), dict):
                _n["spec"].pop("llm", None)  # nested subgraph mocks too
        if key is not None:
            os.environ[f"{provider.upper()}_API_KEY"] = key
        if real_llm:
            real = spec.get("real_llm") or {}
            spec["nodes"] = dict(spec.get("nodes") or {})
            for _name, _n in list(spec["nodes"].items()):
                if not isinstance(_n, dict) or _name not in real:
                    continue
                _is_llm = _n.get("kind") == "llm" or (
                    # the supervisor template's worker is a plain
                    # side-effect node in mock mode; its real_llm entry is
                    # what turns it into a model call.
                    _n.get("real_llm_llm") is True)
                # A node that is ALREADY a real llm node in the template
                # (the shared debate speaker: type=llm, kind=llm) still
                # needs its real_llm entry applied — speaker_labels /
                # role_prompt / min_reply_chars / retry_empty are the
                # per-turn voice and empty-reply handling of that node.
                _needs_apply = bool(
                    real[_name].get("speaker_labels")
                    or real[_name].get("role_prompt")
                    or real[_name].get("min_reply_chars") is not None
                    or real[_name].get("max_tokens") is not None)
                if _is_llm and (_n.get("type") != "llm"
                                or real[_name].get("llm_map") or _needs_apply):
                    _n = dict(_n)
                    if _n.get("type") == "map" or real[_name].get("llm_map"):
                        # The map-shaped node (fan-out over items) never
                        # becomes a plain llm node: keep its map config and
                        # only swap the per-item body to a model call.
                        _n.update({
                            "type": "map",
                            "llm": True,
                            "system": real[_name].get("system") or _n.get("desc", ""),
                            "over": real[_name].get("llm_map_over") or _n.get("over"),
                            "into": real[_name].get("llm_map_into") or _n.get("into"),
                        })
                        for _drop in ("code", "fn", "role", "op"):
                            _n.pop(_drop, None)
                        spec["nodes"][_name] = _n
                        continue
                    _n["type"] = "llm"
                    _n["system"] = real[_name].get("system") or _n.get("desc", "")
                    _n["kind"] = "llm"
                    if real[_name].get("answer_channel"):
                        _n["answer_channel"] = real[_name]["answer_channel"]
                    if real[_name].get("context"):
                        _n["context"] = real[_name]["context"]
                    # Fixed values the python mock used to write alongside the
                    # model reply (e.g. reflection resets its counters here) and
                    # counters the mock bumped on every call.
                    if real[_name].get("extra"):
                        _n["extra"] = dict(real[_name]["extra"])
                    if real[_name].get("counters"):
                        _n["counters"] = list(real[_name]["counters"])
                    # Empty-reply handling: the model's empty reply is an
                    # abnormal turn, retried once and then flagged on
                    # record_empty so a router can stop instead of folding an
                    # empty message into the next step.
                    _n["retry_empty"] = int(real[_name].get("retry_empty", 1))
                    _n["record_empty"] = real[_name].get("record_empty", "empty_reply")
                    # An isolated single-turn node (writer / critic / summarizer
                    # / turn-based debate speaker) reads only its own context,
                    # never the shared public transcript.
                    if _n.get("single_turn", False) or real[_name].get("isolate") or real[_name].get("single_turn"):
                        _n["isolate"] = True
                    if real[_name].get("stop_on_unchanged"):
                        _n["stop_on_unchanged"] = real[_name]["stop_on_unchanged"]
                    if real[_name].get("speaker_channel"):
                        _n["speaker_channel"] = real[_name]["speaker_channel"]
                    # Speaker role: map a raw turn value (pro/con) to the
                    # human label the model understands, and prepend the
                    # role line to the system prompt so the model knows
                    # which side it argues for.
                    if real[_name].get("speaker_labels"):
                        _n["speaker_labels"] = dict(real[_name]["speaker_labels"])
                    if real[_name].get("role_prompt"):
                        _n["role_prompt"] = real[_name]["role_prompt"]
                    # Near-empty replies ("#辩论#", "...") count as invalid.
                    if real[_name].get("min_reply_chars") is not None:
                        _n["min_reply_chars"] = int(real[_name]["min_reply_chars"])
                    if real[_name].get("max_tokens") is not None:
                        _n["max_tokens"] = int(real[_name]["max_tokens"])
                    for _drop in ("code", "fn", "role", "op"):
                        _n.pop(_drop, None)
                    spec["nodes"][_name] = _n
            spec = _postprocess_json(spec)
    return spec


def execution_configuration(spec: dict[str, Any] | None, *, provider: str | None = None,
                            model: str | None = None, real_llm: bool = False,
                            spec_dir: str | None = None) -> dict[str, Any]:
    """Current effective orchestration mode, independent of saved credentials."""
    prepared = apply_llm_mode(spec, provider=provider, key=None, real_llm=real_llm) if spec else None
    return execution_spec(prepared, provider=provider, model=model,
                          spec_dir=spec_dir or SPEC_DIR)


def _llm_spec(provider: str | None, model: str | None) -> str | None:
    return f"{provider}:{model}" if provider else None


def _postprocess_json(spec: dict[str, Any]) -> dict[str, Any]:
    """Attach a JSON-reply extraction to every promoted template node.

    Several templates ask the model for a JSON reply (plan_execute's
    ``{"plan": [...]}``, supervisor's worker ``{"result": ..., "log": [...]}``)
    while the mock node reads channels directly.  The llm node writes only
    string text to its answer_channel; this postprocess turns that JSON (also
    inside a ```json fence) into a channel patch before the state is merged,
    so the template keeps its loop semantics and a real model can drive it.
    A reply that is not JSON leaves the node's normal answer_channel write
    untouched (visible in the trace, not a crash).
    """
    out = dict(spec)
    nodes = {}
    for name, cfg in (out.get("nodes") or {}).items():
        if not isinstance(cfg, dict) or cfg.get("type") != "llm":
            nodes[name] = cfg
            continue
        if cfg.get("postprocess") is None:
            cfg = dict(cfg)
            answer = str(cfg.get("answer_channel", "answer"))
            state = out.get("state") or {}
            coerce: list[str] = []
            for _k, _v in state.items():
                if isinstance(_v, list) and _v and isinstance(_v[0], str) \
                        and str(_v[0]).startswith("list["):
                    coerce.append(_k)
            cfg["postprocess"] = {
                "json": True,
                "fallback": {answer: "text"},
                "max_chars": 4000,
                "only_declared": True,
                # list channels accept a single value: wrap it as a list for
                # the list-valued answer_channel (e.g. a plan reply given as a
                # plain string), so the loop can still consume it.
                "coerce_list": coerce,
            }
        nodes[name] = cfg
    out["nodes"] = nodes
    return out


def _fast_forward_inline_mock(spec: dict[str, Any], steps: int) -> dict[str, Any]:
    """Advance an inline mock's FIFO ``replies`` cursor by *steps* llm visits.

    A fork resumes the graph from a checkpoint's state, but ``build_graph``
    builds a brand-new ``MockLLM`` whose ``replies`` list starts at index 0.
    Replaying the already-consumed replies would re-ask the same question
    (e.g. the same TOOL call) and trip the repeated-tool-round guard. Since
    ``steps`` counts the llm visits already made, dropping the first *steps*
    replies lets the branch continue exactly where the checkpoint left off.
    """
    if steps <= 0:
        return spec
    llm_cfg = spec.get("llm")
    if not isinstance(llm_cfg, dict) or not llm_cfg.get("replies"):
        return spec
    replies = list(llm_cfg.get("replies") or [])
    out = dict(spec)
    out["llm"] = {**llm_cfg, "replies": replies[steps:]}
    return out


def _ensure_llm_channels(spec: dict[str, Any]) -> dict[str, Any]:
    """Declare the standard LLM channels when the spec's llm nodes write them.

    A template written before llm nodes existed (stock_screener, stock_invest_desk,
    oee_flow) can still contain llm-labelled python mocks; when ``real_llm``
    promotes one to a real llm node, or when a user adds a real llm node on the
    canvas, the node writes ``messages`` / ``steps`` / ``answer`` / ``stop_reason``.
    ``stop_reason`` is reserved in the kernel, the other three must be declared —
    declare exactly the ones the spec's llm nodes will write so the run does
    not fail with "node wrote unknown channel". Idempotent: a spec that already
    declares them is returned unchanged.
    """
    spec = copy.deepcopy(spec)
    for node in (spec.get("nodes") or {}).values():
        if isinstance(node, dict) and isinstance(node.get("spec"), dict):
            node["spec"] = _ensure_llm_channels(node["spec"])
    declared = spec.get("state")
    if not isinstance(declared, dict):
        return spec
    llm_nodes = [c for c in (spec.get("nodes") or {}).values()
                 if isinstance(c, dict) and c.get("type") == "llm"]
    if not llm_nodes:
        return spec
    out = dict(declared)
    # Any llm node reads the conversation (llm_meta.messages_sent) and writes
    # its assistant turn into `messages`.
    out.setdefault("messages", ["list[dict]", "add"])
    # `steps` is written unconditionally by make_llm_node (tool budget).
    out.setdefault("steps", "int")
    # `answer` only matters when a node uses the default answer_channel.
    if any(not c.get("answer_channel") for c in llm_nodes):
        out.setdefault("answer", "str")
    # Template nodes also write their own channels in real-model mode:
    # `extra` (e.g. reflection's verdict: "reject"), `counters` (rounds /
    # revisions), `record_empty` (the failure flag a router checks) and
    # ``stop_on_unchanged`` (the draft the rewrite is compared to).
    for c in llm_nodes:
        for _k in (c.get("extra") or {}):
            out.setdefault(_k, "str")
        for _c in (c.get("counters") or ()):
            out.setdefault(_c, "int")
        if c.get("record_empty"):
            out.setdefault(c["record_empty"], "str")
        if c.get("stop_on_unchanged"):
            out.setdefault(c["stop_on_unchanged"], "str")
        if c.get("speaker_channel"):
            out.setdefault(c["speaker_channel"], "str")
        # Every {channel} a context template injects must be declared too.
        for _ref in dsl._TEMPLATE_RE.findall(str(c.get("context", ""))):
            out.setdefault(_ref, "str")
    if out != declared:
        spec = dict(spec)
        spec["state"] = out
    return spec


def run_spec(
    spec: dict[str, Any],
    inputs: dict[str, Any],
    *,
    trace_dir: str,
    thread_id: str = "studio",
    provider: str | None = None,
    model: str | None = None,
    key: str | None = None,
    real_llm: bool = False,
    spec_dir_override: str | None = None,
) -> tuple[RunResult, str, dict[str, Any]]:
    """Build, run, and persist *spec*. Returns ``(result, trace_path, record)``.

    Plugin hooks fire around the run (``pre_run`` mutates inputs,
    ``post_run`` annotates the record). The trace lands at
    ``<trace_dir>/<run_id>.jsonl``; sub-graph traces share the directory.
    """
    spec = apply_llm_mode(spec, provider=provider, key=key, real_llm=real_llm)
    spec = _ensure_llm_channels(spec)
    inputs = plugin_registry().dispatch_hook("pre_run", dict(inputs))
    graph = dsl.build_graph(spec, llm_spec=_llm_spec(provider, model),
                            spec_dir=spec_dir_override or SPEC_DIR,
                            trace_dir=trace_dir)
    sink = ListSink()
    store = CheckpointStore(os.path.join(trace_dir, "checkpoints"))
    runtime = Runtime(graph.compile(), store, sink)
    result = runtime.invoke(inputs, RunConfig(thread_id=thread_id))
    trace_path = os.path.join(trace_dir, f"{result.run_id}.jsonl")
    with open(trace_path, "w", encoding="utf-8") as fh:
        for event in sink.events:
            fh.write(event.to_json() + "\n")
    record = {
        "run_id": result.run_id, "trace": trace_path, "status": result.status,
        "supersteps": result.supersteps, "error": result.error,
        "state": result.state, "ts": time.time(),
        "summary": summarize_run(sink.events, execution_spec(spec, provider=provider,
                                   model=model, spec_dir=spec_dir_override or SPEC_DIR)),
    }
    plugin_registry().dispatch_hook("post_run", record)
    return result, trace_path, record


def resume_spec(
    spec: dict[str, Any],
    checkpoint_id: str,
    payload: dict[str, Any] | None,
    *,
    trace_dir: str,
    thread_id: str = "studio",
    provider: str | None = None,
    model: str | None = None,
    key: str | None = None,
    real_llm: bool = False,
    spec_dir_override: str | None = None,
) -> tuple[RunResult, str, dict[str, Any]]:
    """Resume an interrupted run from a checkpoint. Same returns as run_spec."""
    spec = apply_llm_mode(spec, provider=provider, key=key, real_llm=real_llm)
    spec = _ensure_llm_channels(spec)
    store = CheckpointStore(os.path.join(trace_dir, "checkpoints"))
    ckpt = store.load(checkpoint_id)
    if ckpt is None:
        raise FileNotFoundError(f"找不到检查点 {checkpoint_id}")
    graph = dsl.build_graph(spec, llm_spec=_llm_spec(provider, model),
                            spec_dir=spec_dir_override or SPEC_DIR,
                            trace_dir=trace_dir)
    sink = ListSink()
    runtime = Runtime(graph.compile(), store, sink)
    result = runtime.resume(checkpoint_id, payload=payload,
                            config=RunConfig(thread_id=thread_id))
    trace_path = os.path.join(trace_dir, f"{result.run_id}.jsonl")
    with open(trace_path, "w", encoding="utf-8") as fh:
        for event in sink.events:
            fh.write(event.to_json() + "\n")
    record = {
        "run_id": result.run_id, "trace": trace_path, "status": result.status,
        "supersteps": result.supersteps, "error": result.error,
        "state": result.state, "ts": time.time(), "resumed_from": checkpoint_id,
        "summary": summarize_run(sink.events, execution_spec(spec, provider=provider,
                                   model=model, spec_dir=spec_dir_override or SPEC_DIR)),
    }
    return result, trace_path, record


def fork_spec(
    spec: dict[str, Any],
    checkpoint_id: str,
    patch: dict[str, Any] | None = None,
    *,
    next_nodes: list[str] | None = None,
    trace_dir: str,
    thread_id: str = "studio",
    provider: str | None = None,
    model: str | None = None,
    key: str | None = None,
    real_llm: bool = False,
    spec_dir_override: str | None = None,
) -> tuple[RunResult, str, dict[str, Any]]:
    """Time-travel fork from any historical checkpoint into a new branch trace."""
    spec = apply_llm_mode(spec, provider=provider, key=key, real_llm=real_llm)
    spec = _ensure_llm_channels(spec)
    store = CheckpointStore(os.path.join(trace_dir, "checkpoints"))
    ckpt = store.load(checkpoint_id)
    if ckpt is None:
        raise FileNotFoundError(f"找不到检查点 {checkpoint_id}")
    _steps = ckpt.state.get("steps") if isinstance(ckpt.state, dict) else None
    if isinstance(_steps, int) and not isinstance(_steps, bool):
        spec = _fast_forward_inline_mock(spec, _steps)
    graph = dsl.build_graph(spec, llm_spec=_llm_spec(provider, model),
                            spec_dir=spec_dir_override or SPEC_DIR,
                            trace_dir=trace_dir)
    sink = ListSink()
    runtime = Runtime(graph.compile(), store, sink)
    result = runtime.fork(
        checkpoint_id,
        patch=patch,
        next_nodes=next_nodes,
        config=RunConfig(thread_id=thread_id),
    )
    trace_path = os.path.join(trace_dir, f"{result.run_id}.jsonl")
    with open(trace_path, "w", encoding="utf-8") as fh:
        for event in sink.events:
            fh.write(event.to_json() + "\n")
    record = {
        "run_id": result.run_id, "trace": trace_path, "status": result.status,
        "supersteps": result.supersteps, "error": result.error,
        "state": result.state, "ts": time.time(),
        "forked_from": checkpoint_id,
        "parent_run_id": ckpt.run_id,
        "summary": summarize_run(sink.events, execution_spec(spec, provider=provider,
                                   model=model, spec_dir=spec_dir_override or SPEC_DIR)),
    }
    plugin_registry().dispatch_hook("post_run", record)
    return result, trace_path, record


def format_result_line(result: RunResult, trace_path: str, *, prefix: str = "运行完成") -> str:
    """The chat line studio shows after a run: status, trace, final state."""
    line = (f"{prefix}：status={result.status} supersteps={result.supersteps}"
            + (f" stop_reason={result.stop_reason}" if result.stop_reason else "")
            + f"\ntrace: {trace_path}")
    if result.error:
        line += f"\nerror: {result.error}"
    final = {k: v for k, v in (result.state or {}).items()
             if not k.startswith("__")}
    if final:
        line += "\nfinal state: " + json.dumps(final, ensure_ascii=False)[:600]
    return line
