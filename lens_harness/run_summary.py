"""Studio projections of execution configuration and immutable runtime events.

Nothing here executes a model or changes the Lens Core event/state contract.
Missing usage remains unknown; summaries cover only the new run segment.
"""
from __future__ import annotations

import math
import os
from typing import Any, Iterable


def _mode(modes: Iterable[str]) -> str:
    values = set(modes) - {"deterministic"}
    if not values:
        return "deterministic"
    if len(values) == 1:
        return next(iter(values))
    return "mixed" if values <= {"real", "mock"} else "unknown"


def execution_spec(spec: dict[str, Any] | None, *, provider: str | None = None,
                   model: str | None = None, spec_dir: str = ".") -> dict[str, Any]:
    """Describe an already mode-rewritten spec without loading model credentials."""
    from .dsl import load_spec

    nodes: list[dict[str, Any]] = []

    def visit(current: dict[str, Any], prefix: str, directory: str,
              seen: frozenset[str] = frozenset()) -> None:
        cfg = current.get("llm") or {}
        inline = bool(cfg.get("replies") or cfg.get("script") or "default" in cfg)
        selected = f"{provider}:{model}" if provider else str(cfg.get("spec") or "mock")
        model_mode = "real" if provider or (not inline and ":" in selected) else ("unknown" if selected == "auto" else "mock")
        for name, node in (current.get("nodes") or {}).items():
            if not isinstance(node, dict):
                continue
            path = prefix + str(name)
            kind = node.get("type", "python")
            mode = "deterministic"
            identity = None
            if kind == "llm" or (kind == "map" and node.get("llm")):
                mode, identity = model_mode, selected if model_mode == "real" else "mock"
            elif node.get("kind") == "llm" or node.get("real_llm_llm") is True:
                mode = "mock"
            row = {"node": path, "type": kind, "mode": mode, "provider_model": identity}
            nodes.append(row)
            if kind == "subgraph":
                child = node.get("spec")
                child_dir = directory
                if isinstance(child, str):
                    filename = os.path.abspath(os.path.join(directory, child))
                    if filename in seen:
                        row["mode"] = "unknown"
                        continue
                    try:
                        child = load_spec(filename)
                    except (OSError, ValueError):
                        row["mode"] = "unknown"
                        continue
                    child_dir = os.path.dirname(filename)
                    child_seen = seen | {filename}
                else:
                    child_seen = seen
                if isinstance(child, dict):
                    visit(child, path + "/", child_dir, child_seen)
                else:
                    row["mode"] = "unknown"

    if spec:
        visit(spec, "", spec_dir)
    mode = _mode(n["mode"] for n in nodes) if spec else "unknown"
    identities = {n["provider_model"] for n in nodes if n["provider_model"] and n["mode"] == "real"}
    identity = next(iter(identities)) if len(identities) == 1 else None
    actual_provider, actual_model = (identity.split(":", 1) if identity and ":" in identity else (None, identity))
    result = {"mode": mode, "provider": actual_provider, "model": actual_model,
              "provider_model": identity, "nodes": nodes}
    learning = (spec or {}).get("learning")
    if isinstance(learning, dict) and learning.get("template") == "debate":
        result["learning"] = {k: learning.get(k) for k in
                              ("template", "learning_goal", "expected_route", "takeaway")}
    return result


def _number(value: Any) -> int | float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0 else None


def summarize_run(events: Iterable[Any], execution: dict[str, Any]) -> dict[str, Any]:
    """Project evidence only: no state counters or node-name model inference."""
    rows = [e if isinstance(e, dict) else {"run_id": e.run_id, "seq": e.seq,
            "superstep": e.superstep, "ts": e.ts, "kind": e.kind, "data": e.data} for e in events]
    root = list(rows)
    # Child events are optional node metadata. They retain their original run IDs.
    for event in rows:
        prefix = event.get("_prefix", "") + str(event["data"].get("node", "")) + "/"
        rows.extend({**child, "_prefix": prefix} for child in event["data"].get("subgraph_events") or [])
    calls, routes, issues = [], [], []
    observed_modes = []
    configured = {n["node"]: n for n in execution["nodes"]}
    for event in rows:
        data, kind = event["data"], event["kind"]
        loc = {k: event[k] for k in ("run_id", "seq", "superstep")}
        meta = data.get("llm_meta")
        if isinstance(meta, dict):
            evidence = meta.get("calls")
            if evidence is None:
                evidence = [meta] * int(meta.get("attempt") or 1)
            for call in evidence:
                source = call.get("source", meta.get("source", "unknown"))
                observed_modes.append("real" if source == "cached" else source)
                identity = call.get("provider_model") or meta.get("provider_model")
                call_model = call.get("model") or meta.get("model")
                call_provider = call.get("provider") or meta.get("provider")
                if not identity:
                    identity = configured.get(event.get("_prefix", "") + str(data.get("node", "")), {}).get("provider_model")
                if not call_provider and identity and ":" in identity:
                    call_provider = identity.split(":", 1)[0]
                calls.append({"run_id": event["run_id"], "seq": event["seq"], "node": data.get("node"),
                              "provider": call_provider, "model": call_model, "source": source,
                              "duration_ms": _number(call.get("duration_ms")), "usage": call.get("usage") or {}})
        if kind == "node_start":
            node = configured.get(event.get("_prefix", "") + str(data.get("node", "")), {})
            if node.get("mode") == "mock" and node.get("type") not in ("llm", "map"):
                observed_modes.append("mock")
        if kind == "route_decision":
            routes.append({**loc, **{k: data.get(k) for k in ("source", "condition", "returned", "selected")}})
        elif kind in ("node_error", "error_reported", "interrupt"):
            issues.append({**loc, "kind": kind, "node": data.get("node"),
                           **{k: data[k] for k in ("error", "problem", "checkpoint_id", "payload") if k in data}})
        elif kind == "run_end" and data.get("error") and not any(i["run_id"] == event["run_id"] for i in issues):
            issues.append({**loc, "kind": kind, "node": None, "error": data["error"]})
    starts = [e for e in root if e["kind"] == "run_start"]
    ends = [e for e in root if e["kind"] == "run_end"]
    end = ends[-1]["data"] if ends else {}
    state = end.get("final_state") or {}
    duration = None
    if starts and ends and _number(starts[0].get("ts")) is not None and _number(ends[-1].get("ts")) is not None:
        elapsed = ends[-1]["ts"] - starts[0]["ts"]
        duration = round(elapsed * 1000, 2) if elapsed >= 0 else None
    tokens: dict[str, Any] = {}
    for label, keys in (("prompt", ("prompt_tokens", "input_tokens")),
                        ("completion", ("completion_tokens", "output_tokens")),
                        ("total", ("total_tokens",))):
        values = [next((_number(c["usage"][k]) for k in keys if k in c["usage"]), None) for c in calls]
        tokens[label] = sum(values) if values and all(v is not None for v in values) else None
    tokens["complete"] = bool(calls) and all(tokens[k] is not None for k in ("prompt", "completion", "total"))
    identities = {f"{c['provider']}:{c['model']}" if c["provider"] else c["model"] for c in calls if c["model"]}
    answer = end.get("final_answer", state.get("answer"))
    answer_source = end.get("final_answer_source") or ("answer" if answer is not None else None)
    if answer is None:
        for message in reversed(state.get("messages") or []):
            if isinstance(message, dict) and message.get("role") == "assistant" and not message.get("tool_calls"):
                answer = message.get("content")
                answer_source = "messages:last_assistant"
                break
    if answer is None and "final_answer" not in end and end.get("status") == "complete":
        terminal = {r["source"] for r in routes if r["run_id"] == (ends[-1]["run_id"] if ends else None)
                    and (r["selected"] == "__end__" or r["selected"] == ["__end__"])}
        writes = [(e["data"].get("node"), k) for e in root if e["kind"] == "node_end"
                  and e["data"].get("node") in terminal for k in e["data"].get("writes", {})
                  if not k.startswith("__") and k not in ("steps", "messages", "stop_reason")]
        unique = set(writes)
        if len(unique) == 1:
            node, channel = next(iter(unique))
            answer = state.get(channel)
            answer_source = f"terminal_write:{node}.{channel}" if answer is not None else None
    result = {"mode": _mode(observed_modes) if rows else "unknown", "provider_model": next(iter(identities)) if len(identities) == 1 else None,
            "model_calls": len(calls), "duration_ms": duration, "tokens": tokens,
            "stop_reason": end.get("stop_reason") or state.get("stop_reason"), "final_answer": answer,
            "final_answer_source": answer_source,
            "routes": routes, "issues": issues, "calls": calls, "scope": "run_segment", "execution": execution}
    learning = execution.get("learning")
    if isinstance(learning, dict) and learning.get("template") == "debate":
        actual = [e["data"].get("node") for e in root if e["kind"] == "node_start"]
        changed = sorted({k for e in root if e["kind"] == "state_merge"
                          for k in e["data"].get("diff", {}) if not k.startswith("__")})
        failure = dict(issues[0]) if issues else None
        if failure is not None:
            failure["error"] = failure.get("error") or failure.get("problem") or failure.get("payload")
            if failure.get("node") is None and actual:
                failure["node"] = actual[-1]
        if failure is None and end.get("status") in ("failed", "incomplete", "interrupted"):
            failure = {"node": actual[-1] if actual else None,
                       "kind": end.get("status"), "error": end.get("error") or result["stop_reason"]}
        result["learning_recap"] = {
            "learning_goal": learning.get("learning_goal"),
            "expected_route": learning.get("expected_route") or [],
            "actual_route": actual, "model_calls": result["model_calls"],
            "tokens": tokens, "duration_ms": duration,
            "stop_reason": result["stop_reason"], "error": end.get("error"),
            "key_state_changes": changed, "failure_point": failure,
            "takeaway": learning.get("takeaway"), "scope": "run_segment",
        }
    return result
