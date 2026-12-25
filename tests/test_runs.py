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


class CountingLLM:
    """Offline stand-in for the vendor model: one reply per call, no network."""

    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, on_token=None, tools=None):
        from lens_harness.llm import LLMResponse

        self.calls += 1
        return LLMResponse(text=f"reply{self.calls}", model="mock", mocked=True)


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

    def test_apply_llm_mode_carries_extra_and_counters(self):
        spec = {
            "entry": "n",
            "nodes": {"n": {"type": "python", "kind": "llm", "code": "pass"}},
            "real_llm": {"n": {"system": "s", "extra": {"a": 0},
                               "counters": ["rounds"]}},
        }
        node = runs.apply_llm_mode(spec, provider="openai", key="k",
                                   real_llm=True)["nodes"]["n"]
        self.assertEqual(node["extra"], {"a": 0})
        self.assertEqual(node["counters"], ["rounds"])


class StudioTemplateRealLLMTests(unittest.TestCase):
    """The shipped Studio templates run to completion in real-model mode.

    ``apply_llm_mode`` swaps the python "pretend model" nodes for real llm
    nodes; the graph is then driven with a CountingLLM (no API key, no
    network) — the same path a Studio run takes against a live provider.
    """

    def _run(self, name, inputs, max_supersteps=30):
        import copy

        from lens_harness import dsl, studio_templates
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink
        from lens_harness.runtime import RunConfig, Runtime

        spec = copy.deepcopy(studio_templates.TEMPLATES[name])
        for k in ("desc", "desc_en", "input", "cat", "_plugin", "_layout"):
            spec.pop(k, None)
        spec = runs.apply_llm_mode(spec, provider="deepseek", key="k",
                                   real_llm=True)
        spec = runs._ensure_llm_channels(spec)
        llm = CountingLLM()
        tmp = mkdtemp()
        graph = dsl.build_graph(spec, llm=llm, trace_dir=tmp).compile()
        runtime = Runtime(graph, CheckpointStore(tmp), ListSink())
        result = runtime.invoke(inputs, RunConfig(thread_id="t",
                                                  max_supersteps=max_supersteps))
        return result, llm

    def test_reflection_converges_to_pass(self):
        result, llm = self._run("reflection", {"draft": "题目", "messages": [],
                                               "steps": 0})
        self.assertEqual(result.status, "complete", result.error)
        self.assertEqual(result.state["verdict"], "pass")
        self.assertEqual(result.state["rounds"], 2)
        self.assertEqual(result.state["revisions"], 2)
        self.assertEqual(llm.calls, 3)
        self.assertEqual(result.state["draft"], "reply3")

    def test_debate_speakers_then_summary(self):
        result, llm = self._run("debate", {"question": "远程办公", "messages": [],
                                           "steps": 0})
        self.assertEqual(result.status, "complete", result.error)
        self.assertEqual(llm.calls, 9)
        self.assertEqual(result.state["answer"], "reply9")
        asst = [m for m in result.state["messages"] if m["role"] == "assistant"]
        self.assertEqual([m["speaker"] for m in asst[:8]],
                         ["pro", "con"] * 4)

    def test_map_reduce_llm_map_then_summary(self):
        result, llm = self._run("map_reduce",
                                {"goal": "查找资料 然后 提取要点 然后 写总结",
                                 "messages": [], "steps": 0})
        self.assertEqual(result.status, "complete", result.error)
        self.assertEqual(result.state["items"], ["查找资料", "提取要点", "写总结"])
        self.assertEqual(result.state["results"], ["reply1", "reply2", "reply3"])
        self.assertEqual(result.state["final"], "reply4")
        self.assertEqual(llm.calls, 4)


if __name__ == "__main__":
    unittest.main()
