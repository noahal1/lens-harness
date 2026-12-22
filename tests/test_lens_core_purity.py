"""Lens Core architectural purity & eval_assert contract tests.

Enforces the three-layer architecture dependency rule documented in DESIGN.md:
Lens Core modules (``events.py``, ``render.py``, ``compare.py``, ``eval_assert.py``)
MUST ONLY depend on Python stdlib and other Lens Core modules — never on
Harness Runtime (``state``, ``graph``, ``runtime``, ``checkpoint``, ``dsl``,
``llm``, ``runs``, ``plugins``) or Studio/Application code (``studio``, ``eval``).
"""

from __future__ import annotations

import ast
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lens_harness.eval_assert import evaluate_trace, extract_expect, summarize_trace_outcome
from lens_harness.events import (
    INTERRUPT,
    NODE_END,
    NODE_START,
    ROUTE_DECISION,
    RUN_END,
    RUN_START,
    STATE_MERGE,
    SUPERSTEP_START,
    Event,
    JsonlSink,
)
from tests._scratch import mkdtemp

PKG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lens_harness")

LENS_CORE_MODULES = ("events", "render", "compare", "eval_assert")
FORBIDDEN_FOR_LENS_CORE = frozenset({
    "state",
    "graph",
    "runtime",
    "checkpoint",
    "dsl",
    "llm",
    "runs",
    "plugins",
    "studio",
    "eval",
    "serve",
    "cli",
})


def _internal_imports(py_path: str) -> set[str]:
    """Return every ``lens_harness.<mod>`` name imported anywhere in *py_path* (including lazy imports)."""
    with open(py_path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=py_path)
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level > 0:
                if node.module:
                    found.add(node.module.split(".")[0])
                else:
                    for alias in node.names:
                        found.add(alias.name.split(".")[0])
            elif node.module and node.module.startswith("lens_harness"):
                parts = node.module.split(".")
                if len(parts) > 1:
                    found.add(parts[1])
                else:
                    for alias in node.names:
                        found.add(alias.name.split(".")[0])
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("lens_harness."):
                    found.add(alias.name.split(".")[1])
    return found


class LensCorePurityTests(unittest.TestCase):
    def test_lens_core_modules_never_import_runtime_or_studio(self):
        for mod in LENS_CORE_MODULES:
            path = os.path.join(PKG_DIR, f"{mod}.py")
            self.assertTrue(os.path.isfile(path), f"missing Lens Core module {path}")
            deps = _internal_imports(path)
            illegal = sorted(deps & FORBIDDEN_FOR_LENS_CORE)
            self.assertEqual(
                illegal,
                [],
                f"Lens Core module {mod}.py violates architecture boundary by importing {illegal}",
            )

    def test_eval_assert_is_pure_event_consumer_without_runtime(self):
        """Construct synthetic Event objects (zero Runtime/Graph involved) and run all assertions."""
        events = [
            Event(seq=0, ts=1.0, run_id="r_ext01", thread_id="ext", superstep=-1, kind=RUN_START,
                  data={"graph": {"name": "external-flow", "entry": "a", "nodes": [], "edges": []}, "inputs": {"x": 1}}),
            Event(seq=1, ts=1.1, run_id="r_ext01", thread_id="ext", superstep=0, kind=SUPERSTEP_START,
                  data={"index": 0, "nodes": ["diag_a", "diag_b"]}),
            Event(seq=2, ts=1.2, run_id="r_ext01", thread_id="ext", superstep=0, kind=NODE_START,
                  data={"node": "diag_a", "input": {}}),
            Event(seq=3, ts=1.3, run_id="r_ext01", thread_id="ext", superstep=0, kind=NODE_END,
                  data={"node": "diag_a", "writes": {"root_cause": "spindle_overheat"}, "duration_ms": 4.2}),
            Event(seq=4, ts=1.4, run_id="r_ext01", thread_id="ext", superstep=0, kind=ROUTE_DECISION,
                  data={"source": "gate", "condition": "route", "candidates": ["dispatch", "escalate"],
                        "returned": "dispatch", "selected": ["dispatch_workorder"]}),
            Event(seq=5, ts=1.5, run_id="r_ext01", thread_id="ext", superstep=1, kind=SUPERSTEP_START,
                  data={"index": 1, "nodes": ["dispatch_workorder"]}),
            Event(seq=6, ts=1.6, run_id="r_ext01", thread_id="ext", superstep=1, kind=NODE_END,
                  data={"node": "dispatch_workorder", "writes": {"ticket": "WO-1001"}, "duration_ms": 2.1}),
            Event(seq=7, ts=1.7, run_id="r_ext01", thread_id="ext", superstep=1, kind=STATE_MERGE,
                  data={"patches": {"ticket": "WO-1001"}, "changed_channels": ["ticket"],
                        "state": {"root_cause": "spindle_overheat", "ticket": "WO-1001"}}),
            Event(seq=8, ts=1.8, run_id="r_ext01", thread_id="ext", superstep=2, kind=RUN_END,
                  data={"status": "complete", "supersteps": 2,
                        "final_state": {"root_cause": "spindle_overheat", "ticket": "WO-1001"}}),
        ]

        tmp = mkdtemp(prefix="lens-eval-assert-")
        base_path = os.path.join(tmp, "baseline.jsonl")
        with open(base_path, "w", encoding="utf-8") as fh:
            for ev in events:
                fh.write(ev.to_json() + "\n")

        res = evaluate_trace(
            events,
            extract_expect({
                "status": "complete",
                "max_supersteps": 3,
                "route_includes": ["diag_a", "dispatch_workorder"],
                "route_excludes": ["escalate_engineer"],
                "final_contains": ["spindle_overheat", "WO-1001"],
                "baseline_trace": base_path,
            }),
        )
        self.assertTrue(res.passed, [c.to_dict() for c in res.checks])
        self.assertEqual(res.status, "complete")
        self.assertEqual(res.supersteps, 2)
        self.assertEqual(len(res.checks), 6)

        # Negative assertions catch failures cleanly
        bad = evaluate_trace(
            events,
            {
                "status": "interrupted",
                "route_excludes": ["diag_a"],
                "final_contains": ["NOT_PRESENT"],
            },
        )
        self.assertFalse(bad.passed)
        by_name = {c.name: c for c in bad.checks}
        self.assertFalse(by_name["status"].ok)
        self.assertFalse(by_name["route_excludes"].ok)
        self.assertFalse(by_name["final_contains"].ok)

    def test_summarize_trace_outcome_handles_interrupted_without_run_end(self):
        events = [
            Event(seq=0, ts=1.0, run_id="r_p", thread_id="t", superstep=0, kind=SUPERSTEP_START,
                  data={"index": 0, "nodes": ["gate"]}),
            Event(seq=1, ts=1.1, run_id="r_p", thread_id="t", superstep=0, kind=INTERRUPT,
                  data={"checkpoint_id": "t_0000_aaaaaa", "node": "gate", "payload": {"q": "?"}, "resume_schema": None}),
        ]
        out = summarize_trace_outcome(events)
        self.assertEqual(out["status"], "interrupted")
        self.assertEqual(out["supersteps"], 1)


if __name__ == "__main__":
    unittest.main()
