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
import os
import time
from typing import Any

from . import dsl
from .checkpoint import CheckpointStore
from .events import ListSink
from .runtime import RunConfig, Runtime, RunResult
from .plugins import registry as plugin_registry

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
    spec = dict(spec)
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
                if (isinstance(_n, dict) and _n.get("kind") == "llm"
                        and _n.get("type") != "llm" and _name in real):
                    _n = dict(_n)
                    _n["type"] = "llm"
                    _n["system"] = real[_name].get("system") or _n.get("desc", "")
                    if real[_name].get("answer_channel"):
                        _n["answer_channel"] = real[_name]["answer_channel"]
                    for _drop in ("code", "fn", "role", "op"):
                        _n.pop(_drop, None)
                    spec["nodes"][_name] = _n
    return spec


def _llm_spec(provider: str | None, model: str | None) -> str | None:
    return f"{provider}:{model}" if provider else None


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
    spec_dir_override: str | None = None,
) -> tuple[RunResult, str, dict[str, Any]]:
    """Resume an interrupted run from a checkpoint. Same returns as run_spec."""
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
    store = CheckpointStore(os.path.join(trace_dir, "checkpoints"))
    ckpt = store.load(checkpoint_id)
    if ckpt is None:
        raise FileNotFoundError(f"找不到检查点 {checkpoint_id}")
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
