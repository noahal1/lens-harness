"""Pure Lens Core trace assertion engine (event-only consumer).

This module belongs strictly to **Lens Core**: its only internal dependencies
are ``events`` and ``compare``. It NEVER imports ``state``, ``graph``,
``runtime``, ``checkpoint``, ``dsl``, ``llm``, ``runs``, ``plugins``, or
``studio``.

Any ``Sequence[Event]`` — whether produced by ``lens-harness`` today or by a
future external trace adapter — can be evaluated directly via
:func:`evaluate_trace` without executing any graph.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Sequence

from .compare import diff_traces
from .events import (
    INTERRUPT,
    NODE_END,
    NODE_ERROR,
    ROUTE_DECISION,
    RUN_END,
    STATE_MERGE,
    SUPERSTEP_START,
    Event,
    read_trace,
)

EXPECT_KEYS = (
    "status",
    "route_includes",
    "route_excludes",
    "final_contains",
    "max_supersteps",
    "baseline_trace",
)


@dataclass(slots=True)
class EvalCheck:
    name: str
    ok: bool
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail}


@dataclass(slots=True)
class TraceEvalResult:
    """Outcome of asserting expectations against a single event trace."""

    passed: bool
    run_id: str
    status: str
    supersteps: int
    checks: list[EvalCheck] = field(default_factory=list)
    error: str | None = None
    baseline_trace: str | None = None
    first_divergence: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "run_id": self.run_id,
            "status": self.status,
            "supersteps": self.supersteps,
            "checks": [c.to_dict() for c in self.checks],
            "error": self.error,
            "baseline_trace": self.baseline_trace,
            "first_divergence": self.first_divergence,
        }


def extract_expect(case: dict[str, Any]) -> dict[str, Any]:
    """Normalize a case dict's expectations (supports nested ``expect`` or top-level keys)."""
    exp = dict(case.get("expect") or {})
    for key in EXPECT_KEYS:
        if key in case and key not in exp:
            exp[key] = case[key]
    if not exp:
        exp["status"] = "complete"
    return exp


def summarize_trace_outcome(events: Sequence[Event]) -> dict[str, Any]:
    """Derive status, supersteps, run_id, visited nodes, and final state purely from events."""
    run_id = events[0].run_id if events else ""
    status = "unknown"
    supersteps = 0
    saw_run_end = False
    ss_indices: set[int] = set()
    final_state: dict[str, Any] = {}
    error: str | None = None
    observed_routes: set[str] = set()

    for ev in events:
        if ev.run_id:
            run_id = ev.run_id
        d = ev.data or {}
        if ev.kind == SUPERSTEP_START:
            idx = d.get("index", ev.superstep)
            if isinstance(idx, int) and idx >= 0:
                ss_indices.add(idx)
        elif ev.kind == NODE_END:
            if d.get("node"):
                observed_routes.add(str(d["node"]))
        elif ev.kind == ROUTE_DECISION:
            for tgt in d.get("selected") or []:
                observed_routes.add(str(tgt))
        elif ev.kind == STATE_MERGE:
            st = d.get("state")
            if isinstance(st, dict):
                final_state = dict(st)
        elif ev.kind == INTERRUPT:
            if not saw_run_end:
                status = "interrupted"
        elif ev.kind == NODE_ERROR:
            error = str(d.get("error") or error or "")
            if not saw_run_end:
                status = "failed"
        elif ev.kind == RUN_END:
            saw_run_end = True
            status = str(d.get("status") or status)
            if d.get("supersteps") is not None:
                supersteps = int(d["supersteps"])
            if isinstance(d.get("final_state"), dict):
                final_state = dict(d["final_state"])
            if d.get("error") is not None:
                error = str(d["error"])

    if not saw_run_end:
        supersteps = len(ss_indices)

    return {
        "run_id": run_id,
        "status": status,
        "supersteps": supersteps,
        "final_state": final_state,
        "observed_routes": observed_routes,
        "error": error,
    }


def _resolve_baseline_path(raw_base: str, search_dirs: Sequence[str | None]) -> str:
    cand = raw_base
    if os.path.isabs(cand):
        return cand
    for root in (*search_dirs, os.getcwd()):
        if not root:
            continue
        probe = os.path.join(root, cand)
        if os.path.isfile(probe):
            return probe
        if not cand.endswith(".jsonl") and os.path.isfile(probe + ".jsonl"):
            return probe + ".jsonl"
    return cand


def evaluate_trace(
    events: Sequence[Event],
    expect: dict[str, Any],
    *,
    search_dirs: Sequence[str | None] = (),
    final_state_override: dict[str, Any] | None = None,
) -> TraceEvalResult:
    """Assert expectations purely against an ``Event`` sequence.

    No runtime, graph, or studio state is required. When *final_state_override*
    is omitted (the pure trace path), ``final_contains`` inspects the trace's
    own ``run_end.final_state`` (or last ``state_merge.state``).
    """
    outcome = summarize_trace_outcome(events)
    status = outcome["status"]
    supersteps = outcome["supersteps"]
    observed: set[str] = outcome["observed_routes"]

    checks: list[EvalCheck] = []
    first_div: dict[str, Any] | None = None
    baseline_ref: str | None = None

    # 1. status assertion
    if "status" in expect and expect["status"] is not None:
        want_st = str(expect["status"])
        ok = status == want_st
        checks.append(EvalCheck(
            name="status",
            ok=ok,
            detail=f"{status}" if ok else f"expected {want_st!r}, got {status!r}",
        ))

    # 2. max_supersteps assertion
    if "max_supersteps" in expect and expect["max_supersteps"] is not None:
        limit = int(expect["max_supersteps"])
        ok = supersteps <= limit
        checks.append(EvalCheck(
            name="max_supersteps",
            ok=ok,
            detail=f"{supersteps} <= {limit}" if ok else f"{supersteps} > {limit}",
        ))

    # 3. route_includes assertion (visited nodes or selected conditional targets)
    if "route_includes" in expect and expect["route_includes"]:
        want_routes = expect["route_includes"]
        if isinstance(want_routes, str):
            want_routes = [want_routes]
        missing = [r for r in want_routes if str(r) not in observed]
        ok = not missing
        checks.append(EvalCheck(
            name="route_includes",
            ok=ok,
            detail="matched " + ", ".join(map(str, want_routes))
            if ok else f"missing {missing} (visited: {sorted(observed)})",
        ))

    # 4. route_excludes assertion (verify forbidden/unselected branches did not execute)
    if "route_excludes" in expect and expect["route_excludes"]:
        ban_routes = expect["route_excludes"]
        if isinstance(ban_routes, str):
            ban_routes = [ban_routes]
        hit_ban = [r for r in ban_routes if str(r) in observed]
        ok = not hit_ban
        checks.append(EvalCheck(
            name="route_excludes",
            ok=ok,
            detail="excluded " + ", ".join(map(str, ban_routes))
            if ok else f"unexpectedly visited {hit_ban}",
        ))

    # 5. final_contains assertion
    if "final_contains" in expect and expect["final_contains"] is not None:
        needles = expect["final_contains"]
        if isinstance(needles, str):
            needles = [needles]
        src_state = final_state_override if final_state_override is not None else outcome["final_state"]
        clean_state = {k: v for k, v in (src_state or {}).items() if not k.startswith("__")}
        haystack = json.dumps(clean_state, ensure_ascii=False)
        missing_sub = [s for s in needles if str(s) not in haystack]
        ok = not missing_sub
        checks.append(EvalCheck(
            name="final_contains",
            ok=ok,
            detail="found " + ", ".join(map(str, needles))
            if ok else f"missing {missing_sub}",
        ))

    # 6. baseline_trace normalized diff assertion
    if "baseline_trace" in expect and expect["baseline_trace"]:
        raw_base = str(expect["baseline_trace"])
        cand = _resolve_baseline_path(raw_base, search_dirs)
        baseline_ref = os.path.basename(cand)
        if not os.path.isfile(cand):
            checks.append(EvalCheck(
                name="baseline_trace",
                ok=False,
                detail=f"baseline trace not found: {raw_base}",
            ))
        else:
            base_events = read_trace(cand)
            diff = diff_traces(base_events, events)
            ok = diff.identical
            first_div = diff.first_divergence()
            c = diff.counts()
            checks.append(EvalCheck(
                name="baseline_trace",
                ok=ok,
                detail="identical"
                if ok else f"changed={c['changed']} only_a={c['only_a']} only_b={c['only_b']}",
            ))

    return TraceEvalResult(
        passed=all(c.ok for c in checks),
        run_id=outcome["run_id"],
        status=status,
        supersteps=supersteps,
        checks=checks,
        error=outcome["error"],
        baseline_trace=baseline_ref,
        first_divergence=first_div,
    )
