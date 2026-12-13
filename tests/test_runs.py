"""Tests for the run_spec deep module (lens_harness/runs.py).

The interface is the test surface: these run a spec end to end without
starting an HTTP server or touching StudioSession.
"""

import json
import os
import unittest

from lens_harness import runs
from tests._scratch import mkdtemp

SPEC = {
    "entry": "echo",
    "nodes": {"echo": {"type": "transform",
                       "code": "return {\"out\": \"echo:\" + str(state.get('question'))}",
                       "set": {"out": "echo:{question}"}}},
    "edges": {"echo": "__end__"},
    "state": {"out": "str", "question": "str"},
}


class RunSpecTests(unittest.TestCase):
    def setUp(self):
        self.dir = mkdtemp()

    def test_run_spec_end_to_end(self):
        result, trace_path, record = runs.run_spec(
            SPEC, {"question": "你好"}, trace_dir=self.dir)
        self.assertEqual(result.status, "complete")
        self.assertEqual(result.state["out"], "echo:你好")
        self.assertTrue(os.path.exists(trace_path))
        self.assertEqual(record["status"], "complete")
        events = [json.loads(l) for l in open(trace_path, encoding="utf-8")]
        self.assertTrue(any(e.get("kind") == "run_start" for e in events))

    def test_format_result_line(self):
        result, trace_path, _ = runs.run_spec(SPEC, {"question": "x"},
                                              trace_dir=self.dir)
        line = runs.format_result_line(result, trace_path)
        self.assertIn("status=complete", line)
        self.assertIn("echo:x", line)

    def test_resume_missing_checkpoint(self):
        with self.assertRaises(FileNotFoundError):
            runs.resume_spec(SPEC, "nope", None, trace_dir=self.dir)

    def test_apply_llm_mode_mock_passthrough(self):
        out = runs.apply_llm_mode(SPEC, provider=None, key=None, real_llm=False)
        self.assertEqual(out, SPEC)

    def test_apply_llm_mode_real_llm_promotes_kind_llm(self):
        spec = {
            "entry": "n",
            "nodes": {"n": {"type": "python", "kind": "llm", "code": "pass",
                            "desc": "假装模型"}},
            "real_llm": {"n": {"system": "你是真模型"}},
        }
        out = runs.apply_llm_mode(spec, provider="openai", key="k", real_llm=True)
        node = out["nodes"]["n"]
        self.assertEqual(node["type"], "llm")
        self.assertEqual(node["system"], "你是真模型")
        self.assertNotIn("code", node)


if __name__ == "__main__":
    unittest.main()
