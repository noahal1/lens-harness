"""OEE demo recommendations must not claim real PLC or workorder effects."""
from __future__ import annotations

import unittest
from pathlib import Path

from examples.oee_investigation import oee_nodes
from lens_harness import dsl, runs
from lens_harness.events import read_trace
from tests._scratch import mkdtemp

SPEC = Path(__file__).resolve().parents[1] / "examples/oee_investigation/oee_flow.json"


class OEESimulationSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = dsl.load_spec(str(SPEC))
        self.tmp = mkdtemp(prefix="oee-safety-")

    def test_normal_telemetry_observes_without_tuning(self) -> None:
        result, trace, _ = runs.run_spec(
            self.spec,
            {"question": "LINE-1", "telemetry": {
                "downtime_min": 0, "actual_cycle_sec": 12.0,
                "ideal_cycle_sec": 12.0, "defect_units": 0,
                "spindle_temp_c": 45.0, "vibration_rms": 0.5,
                "alarm_code": "NONE",
            }},
            trace_dir=self.tmp, thread_id="oee-normal",
        )
        self.assertEqual(result.status, "complete")
        self.assertEqual(result.state["primary_pillar"], "normal")
        self.assertEqual(result.state["action_type"], "monitor_only")
        self.assertEqual(result.state["outcome"], "monitoring_only")
        self.assertEqual(result.state["workorder_id"], "NONE")
        self.assertIn("仅观察", result.state["answer"])
        self.assertIn("未调参", result.state["answer"])
        self.assertNotIn("PLC 参数已下发", "\n".join(result.state["log"]))
        self.assertFalse(any(
            e.kind == "node_start" and e.data.get("node") == "shift_approval"
            for e in read_trace(trace)
        ))

    def test_performance_path_only_simulates_no_fixed_plc_parameter(self) -> None:
        result, _, _ = runs.run_spec(
            self.spec, {"question": "LINE-1"},
            trace_dir=self.tmp, thread_id="oee-simulated",
        )
        self.assertEqual(result.status, "complete")
        self.assertEqual(result.state["action_type"], "simulate_tuning")
        # Historical Eval code is retained, but physical execution is not claimed.
        self.assertEqual(result.state["outcome"], "auto_tuned")
        self.assertEqual(result.state["workorder_id"], "NONE")
        self.assertIn("[模拟调参]", result.state["answer"])
        self.assertIn("未连接或下发 PLC", result.state["answer"])
        self.assertIn("授权人员审批", result.state["recommended_plan"])
        self.assertNotIn("+18%", result.state["recommended_plan"])
        self.assertNotIn("12.5s", result.state["recommended_plan"])
        self.assertNotIn("PLC 参数已下发", "\n".join(result.state["log"]))

    def test_high_risk_still_waits_for_approval_and_workorder_is_simulated(self) -> None:
        result, _, _ = runs.run_spec(
            self.spec, {"question": "LINE-3"},
            trace_dir=self.tmp, thread_id="oee-high-risk",
        )
        self.assertEqual(result.status, "interrupted")
        self.assertEqual(result.state["risk_level"], "high")
        approved, _, _ = runs.resume_spec(
            self.spec, result.checkpoints[-1].checkpoint_id,
            {"decision": "approved"}, trace_dir=self.tmp,
            thread_id="oee-high-risk",
        )
        self.assertEqual(approved.status, "complete")
        self.assertEqual(approved.state["outcome"], "workorder_dispatched")
        self.assertIn("[模拟]", approved.state["answer"])
        self.assertIn("未派发至外部系统", approved.state["answer"])
        self.assertNotIn("已派发高优先级工单", approved.state["answer"])

    def test_unknown_risk_is_not_silently_routed_low(self) -> None:
        for risk in (None, "", "medium", "HIGH"):
            with self.subTest(risk=risk), self.assertRaisesRegex(ValueError, "risk_level"):
                oee_nodes.route_by_risk({"risk_level": risk})
        self.assertEqual(oee_nodes.route_by_risk({"risk_level": "low"}), "low_risk")
        self.assertEqual(oee_nodes.route_by_risk({"risk_level": "high"}), "high_risk")

    def test_tuning_rejects_missing_or_high_risk(self) -> None:
        for state in ({}, {"risk_level": "high", "action_type": "simulate_tuning"}):
            with self.subTest(state=state), self.assertRaisesRegex(ValueError, "low risk"):
                oee_nodes.apply_tuning(state)

    def test_tuning_rejects_unsupported_action(self) -> None:
        for action in (None, "stop_and_repair", "unknown"):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "action_type"):
                oee_nodes.apply_tuning({"risk_level": "low", "action_type": action})

    def test_legacy_auto_tune_plc_checkpoint_is_simulation_only(self) -> None:
        result = oee_nodes.apply_tuning({
            "line_id": "LINE-1", "risk_level": "low",
            "action_type": "auto_tune_plc", "recommended_plan": "legacy plan",
        })
        self.assertEqual(result["outcome"], "auto_tuned")
        self.assertEqual(result["workorder_id"], "NONE")
        self.assertIn("[模拟调参]", result["answer"])
        self.assertIn("未连接或下发 PLC", result["answer"])
        self.assertNotIn("PLC 参数已下发", "\n".join(result["log"]))


if __name__ == "__main__":
    unittest.main()
