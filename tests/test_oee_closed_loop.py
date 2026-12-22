"""End-to-end closed-loop acceptance test for the Manufacturing OEE flagship app.

Verifies the full Lens value proposition on a single real-world industrial
decision chain without adding any new plugin:
  1. Replay:  3-way BSP parallel diagnostics (A / P / Q) -> merge_dict ->
              root-cause synthesis -> conditional routing -> interrupt/resume,
              rendered purely from events via ``render.render_events``.
  2. Fork:    Time-travel fork from the post-synthesis checkpoint with a
              counterfactual state patch (``risk_level="low"``), producing an
              independent branch trace while leaving the parent trace untouched.
  3. Diff:    Normalized trace diff between parent and forked counterfactual
              traces pinpointing exact ``first_divergence()`` and route shift.
  4. Eval:    Batch regression across all 5 shop-floor cases (CLI ``eval`` +
              pure Lens Core ``eval_assert.evaluate_trace`` on saved traces).
"""

from __future__ import annotations

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lens_harness import cli, dsl, runs
from lens_harness.compare import diff_traces
from lens_harness.eval import load_cases, run_eval
from lens_harness.eval_assert import evaluate_trace
from lens_harness.events import read_trace
from lens_harness.render import render_checkpoint_dag, render_events
from tests._scratch import mkdtemp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OEE_SPEC_PATH = os.path.join(ROOT, "examples", "oee_investigation", "oee_flow.json")
OEE_CASES_PATH = os.path.join(ROOT, "examples", "oee_investigation", "eval_cases.json")


class OEEClosedLoopAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = mkdtemp(prefix="oee-closed-loop-")
        self.spec = dsl.load_spec(OEE_SPEC_PATH)

    def test_1_replay_parallel_diagnostics_and_human_approval(self) -> None:
        res_p, trace_p, _ = runs.run_spec(
            self.spec,
            {"question": "调查 LINE-3 产线 OEE 突然下跌原因"},
            trace_dir=self.tmp,
            thread_id="oee-line3",
        )
        self.assertEqual(res_p.status, "interrupted")
        self.assertEqual(res_p.state["line_id"], "LINE-3")
        self.assertEqual(res_p.state["primary_pillar"], "availability")
        self.assertEqual(res_p.state["risk_level"], "high")
        self.assertEqual(set(res_p.state["diagnostics"].keys()), {"availability", "performance", "quality"})

        # Verify BSP superstep 1 executed all 3 diagnostics in parallel
        events_p = read_trace(trace_p)
        ss_nodes = {
            e.data["index"]: set(e.data["nodes"])
            for e in events_p
            if e.kind == "superstep_start"
        }
        self.assertEqual(ss_nodes[0], {"ingest_telemetry"})
        self.assertEqual(ss_nodes[1], {"check_availability", "check_performance", "check_quality"})
        self.assertEqual(ss_nodes[2], {"synthesize_root_cause"})
        self.assertEqual(ss_nodes[3], {"shift_approval"})

        # Pure Lens Core terminal renderer replays trace without Runtime
        rendered = render_events(events_p)
        self.assertIn("check_availability", rendered)
        self.assertIn("shift_approval", rendered)
        dag = render_checkpoint_dag(events_p)
        self.assertIn("oee-line3", dag)

        # Resume with supervisor approval -> dispatches workorder
        ckpt_id = res_p.checkpoints[-1].checkpoint_id
        res_ok, trace_ok, _ = runs.resume_spec(
            self.spec,
            ckpt_id,
            {"decision": "approved"},
            trace_dir=self.tmp,
            thread_id="oee-line3",
        )
        self.assertEqual(res_ok.status, "complete")
        self.assertEqual(res_ok.state["workorder_id"], "WO-LINE3-ALM407")
        self.assertEqual(res_ok.state["outcome"], "workorder_dispatched")

        # Pure Lens Core eval_assert validates the saved trace directly
        ev_res = evaluate_trace(
            read_trace(trace_ok),
            {
                "status": "complete",
                "route_includes": ["approval_gate", "dispatch_workorder"],
                "route_excludes": ["log_rejected", "apply_tuning"],
                "final_contains": ["WO-LINE3-ALM407"],
            },
        )
        self.assertTrue(ev_res.passed, [c.to_dict() for c in ev_res.checks])

    def test_2_time_travel_fork_and_normalized_diff_counterfactual(self) -> None:
        # Original run: LINE-3 severe overheat -> routes to shift_approval
        res_orig, trace_orig, _ = runs.run_spec(
            self.spec,
            {"question": "调查 LINE-3 产线 OEE 突然下跌原因"},
            trace_dir=self.tmp,
            thread_id="oee-fork",
        )
        with open(trace_orig, "rb") as fh:
            orig_bytes = fh.read()
        # Checkpoint right after ingest_telemetry (superstep 0) — before parallel diagnostics
        ckpt_ss0 = res_orig.checkpoints[0].checkpoint_id

        # Counterfactual fork: what if spindle had been lubricated (downtime 10m, temp 58C, slower cycle)?
        res_fork, trace_fork, rec_fork = runs.fork_spec(
            self.spec,
            ckpt_ss0,
            patch={
                "telemetry": {
                    **res_orig.state["telemetry"],
                    "downtime_min": 10.0,
                    "availability_pct": 97.92,
                    "spindle_temp_c": 58.0,
                    "vibration_rms": 1.6,
                    "actual_cycle_sec": 56.0,
                    "performance_pct": 75.0,
                    "oee_pct": 72.5,
                    "alarm_code": "WRN-112",
                }
            },
            trace_dir=self.tmp,
            thread_id="oee-fork",
        )
        # Original trace is byte-for-byte untouched
        with open(trace_orig, "rb") as fh:
            self.assertEqual(fh.read(), orig_bytes)
        self.assertEqual(rec_fork["forked_from"], ckpt_ss0)
        self.assertEqual(rec_fork["parent_run_id"], res_orig.run_id)

        # Forked counterfactual shifts root cause to performance and auto-tunes without stopping line!
        self.assertEqual(res_fork.status, "complete")
        self.assertEqual(res_fork.state["primary_pillar"], "performance")
        self.assertEqual(res_fork.state["risk_level"], "low")
        self.assertEqual(res_fork.state["outcome"], "auto_tuned")

        # Diff pinpoints exact divergence between original run and counterfactual branch
        diff = diff_traces(read_trace(trace_orig), read_trace(trace_fork))
        self.assertFalse(diff.identical)
        div = diff.first_divergence()
        self.assertIsNotNone(div)
        only_b_nodes = {
            e.key[-1] for e in diff.entries
            if e.status == "only_b" and e.kind in ("node_start", "node_end")
        }
        self.assertIn("apply_tuning", only_b_nodes)

    def test_3_batch_eval_and_cli_acceptance(self) -> None:
        cases = load_cases(OEE_CASES_PATH)
        report = run_eval(
            self.spec,
            cases,
            trace_dir=os.path.join(self.tmp, "eval_traces"),
            base_dir=os.path.dirname(OEE_CASES_PATH),
        )
        self.assertEqual(report.total, 5)
        self.assertTrue(
            report.all_passed,
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
        )
        # CLI `eval` exit code 0
        rc = cli.main([
            "eval",
            OEE_SPEC_PATH,
            OEE_CASES_PATH,
            "--trace-dir",
            os.path.join(self.tmp, "cli_eval"),
        ])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
