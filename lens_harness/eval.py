"""Lightweight batch regression evaluation (Eval / Batch Replay).

Runs a list of test cases against a JSON spec via the single deep runner
(:func:`lens_harness.runs.run_spec`), evaluates trace-backed assertions, and
produces both a structured JSON report (for Studio) and a terminal table (for
``python3 -m lens_harness eval``).

Zero third-party dependencies — reuses ``runs.run_spec``, ``events.read_trace``,
and ``compare.diff_traces``.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Sequence

from . import runs
from .compare import diff_traces
from .events import NODE_END, ROUTE_DECISION, read_trace


@dataclass(slots=True)
class EvalCheck:
    name: str
    ok: bool
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "ok": self.ok, "detail": self.detail}


@dataclass(slots=True)
class EvalCaseResult:
    name: str
    passed: bool
    run_id: str
    trace: str
    status: str
    supersteps: int
    duration_ms: float
    checks: list[EvalCheck] = field(default_factory=list)
    error: str | None = None
    baseline_trace: str | None = None
    first_divergence: dict[str, Any] | None = None
    record: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "run_id": self.run_id,
            "trace": self.trace,
            "status": self.status,
            "supersteps": self.supersteps,
            "duration_ms": round(self.duration_ms, 2),
            "checks": [c.to_dict() for c in self.checks],
            "error": self.error,
            "baseline_trace": self.baseline_trace,
            "first_divergence": self.first_divergence,
        }


@dataclass(slots=True)
class EvalReport:
    results: list[EvalCaseResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def failed(self) -> int:
        return self.total - self.passed

    @property
    def all_passed(self) -> bool:
        return self.failed == 0 and self.total > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "passed": self.passed,
            "failed": self.failed,
            "all_passed": self.all_passed,
            "results": [r.to_dict() for r in self.results],
        }


def load_cases(path: str) -> list[dict[str, Any]]:
    """Load cases from a JSON file (either a list or ``{"cases": [...]}``)."""
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    if isinstance(raw, dict) and isinstance(raw.get("cases"), list):
        cases = raw["cases"]
    elif isinstance(raw, list):
        cases = raw
    else:
        raise ValueError("eval cases file must be a JSON array or {\"cases\": [...]}")
    if not cases:
        raise ValueError("eval cases list must not be empty")
    return cases


def _extract_expect(case: dict[str, Any]) -> dict[str, Any]:
    exp = dict(case.get("expect") or {})
    for key in ("status", "route_includes", "final_contains", "max_supersteps", "baseline_trace"):
        if key in case and key not in exp:
            exp[key] = case[key]
    if not exp:
        exp["status"] = "complete"
    return exp


def run_eval(
    spec: dict[str, Any],
    cases: Sequence[dict[str, Any]],
    *,
    trace_dir: str,
    thread_id: str = "studio",
    provider: str | None = None,
    model: str | None = None,
    key: str | None = None,
    real_llm: bool = False,
    spec_dir_override: str | None = None,
    base_dir: str | None = None,
) -> EvalReport:
    """Execute every case in *cases* against *spec* and check all assertions."""
    os.makedirs(trace_dir, exist_ok=True)
    report = EvalReport()

    for idx, raw_case in enumerate(cases):
        if not isinstance(raw_case, dict):
            raise ValueError(f"case #{idx + 1} must be a JSON object")
        name = str(raw_case.get("name") or f"case-{idx + 1}")
        raw_input = raw_case.get("input")
        if raw_input is None:
            inputs: dict[str, Any] = {}
        elif isinstance(raw_input, dict):
            inputs = dict(raw_input)
        else:
            raise ValueError(f"case {name!r}: 'input' must be a JSON object")
        expect = _extract_expect(raw_case)

        t0 = time.perf_counter()
        result, trace_path, record = runs.run_spec(
            spec,
            inputs,
            trace_dir=trace_dir,
            thread_id=str(raw_case.get("thread_id") or thread_id),
            provider=provider,
            model=model,
            key=key,
            real_llm=real_llm,
            spec_dir_override=spec_dir_override,
        )
        duration_ms = (time.perf_counter() - t0) * 1000.0
        events = read_trace(trace_path)

        checks: list[EvalCheck] = []
        first_div: dict[str, Any] | None = None
        baseline_ref: str | None = None

        # 1. status assertion
        if "status" in expect and expect["status"] is not None:
            want_st = str(expect["status"])
            ok = result.status == want_st
            checks.append(EvalCheck(
                name="status",
                ok=ok,
                detail=f"{result.status}" if ok else f"expected {want_st!r}, got {result.status!r}",
            ))

        # 2. max_supersteps assertion
        if "max_supersteps" in expect and expect["max_supersteps"] is not None:
            limit = int(expect["max_supersteps"])
            ok = result.supersteps <= limit
            checks.append(EvalCheck(
                name="max_supersteps",
                ok=ok,
                detail=f"{result.supersteps} <= {limit}" if ok else f"{result.supersteps} > {limit}",
            ))

        # 3. route_includes assertion (visited nodes or selected conditional targets)
        if "route_includes" in expect and expect["route_includes"]:
            want_routes = expect["route_includes"]
            if isinstance(want_routes, str):
                want_routes = [want_routes]
            observed: set[str] = set()
            for ev in events:
                if ev.kind == NODE_END and ev.data.get("node"):
                    observed.add(str(ev.data["node"]))
                elif ev.kind == ROUTE_DECISION:
                    for tgt in ev.data.get("selected") or []:
                        observed.add(str(tgt))
            missing = [r for r in want_routes if str(r) not in observed]
            ok = not missing
            checks.append(EvalCheck(
                name="route_includes",
                ok=ok,
                detail="matched " + ", ".join(map(str, want_routes))
                if ok else f"missing {missing} (visited: {sorted(observed)})",
            ))

        # 4. final_contains assertion
        if "final_contains" in expect and expect["final_contains"] is not None:
            needles = expect["final_contains"]
            if isinstance(needles, str):
                needles = [needles]
            clean_state = {k: v for k, v in (result.state or {}).items() if not k.startswith("__")}
            haystack = json.dumps(clean_state, ensure_ascii=False)
            missing_sub = [s for s in needles if str(s) not in haystack]
            ok = not missing_sub
            checks.append(EvalCheck(
                name="final_contains",
                ok=ok,
                detail="found " + ", ".join(map(str, needles))
                if ok else f"missing {missing_sub}",
            ))

        # 5. baseline_trace normalized diff assertion
        if "baseline_trace" in expect and expect["baseline_trace"]:
            raw_base = str(expect["baseline_trace"])
            cand = raw_base
            if not os.path.isabs(cand):
                for root in (base_dir, trace_dir, os.getcwd()):
                    if not root:
                        continue
                    probe = os.path.join(root, cand)
                    if os.path.isfile(probe):
                        cand = probe
                        break
                    if not cand.endswith(".jsonl") and os.path.isfile(probe + ".jsonl"):
                        cand = probe + ".jsonl"
                        break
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

        case_passed = all(c.ok for c in checks)
        report.results.append(EvalCaseResult(
            name=name,
            passed=case_passed,
            run_id=result.run_id,
            trace=trace_path,
            status=result.status,
            supersteps=result.supersteps,
            duration_ms=duration_ms,
            checks=checks,
            error=result.error,
            baseline_trace=baseline_ref,
            first_divergence=first_div,
            record=record,
        ))

    return report


def render_eval(report: EvalReport, *, palette: Any = None) -> str:
    """Format an EvalReport for terminal output."""
    bold = green = red = dim = (lambda t: t)
    if palette is not None:
        bold, green, red, dim = palette.bold, palette.green, palette.red, palette.dim
    lines = [
        bold(f"eval: {report.passed}/{report.total} passed")
        + (dim(f"  ({report.failed} failed)") if report.failed else "")
    ]
    for r in report.results:
        tag = green("PASS") if r.passed else red("FAIL")
        lines.append(
            f"  {tag}  {bold(r.name)}  "
            + dim(f"run={r.run_id} status={r.status} ss={r.supersteps} {r.duration_ms:.1f}ms")
        )
        for ck in r.checks:
            mark = green("✓") if ck.ok else red("✗")
            lines.append(f"        {mark} {ck.name}: {ck.detail}")
    return "\n".join(lines)
