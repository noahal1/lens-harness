"""Batch regression runner (Harness Runtime orchestration over Lens Core eval_assert).

Architectural split (see DESIGN.md §2):
* ``lens_harness.eval_assert`` (Lens Core) — pure event-only assertions:
  evaluates any ``Sequence[Event]`` without touching Runtime or Graph.
* ``lens_harness.eval`` (this module) — batch runner: executes each case
  against a JSON spec via :func:`lens_harness.runs.run_spec` (and optional
  ``resume`` payload for human-in-the-loop cases), reads the resulting JSONL
  trace, and delegates every assertion to :func:`eval_assert.evaluate_trace`.

Zero third-party dependencies.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Sequence

from . import runs
from .eval_assert import EvalCheck, TraceEvalResult, evaluate_trace, extract_expect
from .events import read_trace

__all__ = [
    "EvalCheck",
    "EvalCaseResult",
    "EvalReport",
    "TraceEvalResult",
    "evaluate_trace",
    "load_cases",
    "run_eval",
    "render_eval",
]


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
        raise ValueError('eval cases file must be a JSON array or {"cases": [...]}')
    if not cases:
        raise ValueError("eval cases list must not be empty")
    return cases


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
    """Execute every case in *cases* against *spec* and delegate assertions to Lens Core."""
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
        expect = extract_expect(raw_case)
        resume_payload = raw_case.get("resume")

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
        events = read_trace(trace_path)

        # Optional human-in-the-loop resume step for cases that test approval branches
        if result.status == "interrupted" and isinstance(resume_payload, dict) and result.checkpoints:
            ckpt_id = result.checkpoints[-1].checkpoint_id
            result, trace_path, record = runs.resume_spec(
                spec,
                ckpt_id,
                dict(resume_payload),
                trace_dir=trace_dir,
                thread_id=str(raw_case.get("thread_id") or thread_id),
                provider=provider,
                model=model,
                spec_dir_override=spec_dir_override,
            )
            events = read_trace(trace_path)

        duration_ms = (time.perf_counter() - t0) * 1000.0
        ev_res = evaluate_trace(
            events,
            expect,
            search_dirs=(base_dir, trace_dir),
            final_state_override=result.state,
        )

        report.results.append(EvalCaseResult(
            name=name,
            passed=ev_res.passed,
            run_id=result.run_id,
            trace=trace_path,
            status=ev_res.status,
            supersteps=ev_res.supersteps,
            duration_ms=duration_ms,
            checks=ev_res.checks,
            error=result.error or ev_res.error,
            baseline_trace=ev_res.baseline_trace,
            first_divergence=ev_res.first_divergence,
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
