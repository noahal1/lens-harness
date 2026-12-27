"""Run summaries are projections of actual calls/events, never node labels."""
import copy
import json
import unittest
from unittest.mock import patch

from lens_harness import runs
from lens_harness.llm import LLMResponse
from lens_harness.run_summary import execution_spec, summarize_run
from lens_harness.studio import StudioSession
from tests._scratch import mkdtemp


def llm_spec(**node):
    return {"entry": "ordinary", "state": {"question": "str", "answer": "str"},
            "nodes": {"ordinary": {"type": "llm", "single_turn": True, **node}},
            "edges": {"ordinary": "__end__"}}


class ResponseLLM:
    name = "vendor-model"
    model = "vendor-model"

    def __init__(self, replies, usage=None):
        self.replies = iter(replies)
        self.usage = usage or {}
        self.calls = 0

    def complete(self, messages, *, on_token=None):
        self.calls += 1
        reply = next(self.replies)
        if isinstance(reply, Exception):
            raise reply
        return LLMResponse(text=reply, model=self.model, usage=self.usage)


class RunSummaryTests(unittest.TestCase):
    def run_spec(self, spec, **kw):
        return runs.run_spec(spec, {"question": "question"}, trace_dir=mkdtemp(), **kw)

    def test_deterministic_uses_terminal_write_without_model_calls(self):
        text = "x" * 300
        spec = {"state": {"out": "str", "question": "str"}, "entry": "llm_named_but_not_model",
                "nodes": {"llm_named_but_not_model": {"type": "transform", "set": {"out": text}}},
                "edges": {"llm_named_but_not_model": "__end__"}}
        _, _, record = self.run_spec(spec, provider="openai", model="configured-but-unused")
        summary = record["summary"]
        self.assertEqual(summary["mode"], "deterministic")
        self.assertEqual(summary["model_calls"], 0)
        self.assertIsNone(summary["provider_model"])
        self.assertIsNone(summary["tokens"]["total"])
        self.assertEqual(summary["final_answer"], text)
        self.assertEqual(summary["final_answer_source"], "terminal_write:llm_named_but_not_model.out")
        self.assertGreaterEqual(summary["duration_ms"], 0)

    def test_python_mock_is_not_a_model_call(self):
        spec = llm_spec()
        spec["nodes"]["ordinary"] = {"type": "python", "kind": "llm", "code": "return {'answer': 'pretend'}"}
        _, _, record = self.run_spec(spec)
        self.assertEqual(record["summary"]["mode"], "mock")
        self.assertEqual(record["summary"]["model_calls"], 0)
        self.assertEqual(record["summary"]["final_answer"], "pretend")

    def test_inline_mock_records_call_and_no_fabricated_usage(self):
        spec = llm_spec()
        spec["llm"] = {"replies": ["mock reply"]}
        _, _, record = self.run_spec(spec)
        summary = record["summary"]
        self.assertEqual(summary["mode"], "mock")
        self.assertEqual(summary["model_calls"], 1)
        self.assertEqual(summary["calls"][0]["source"], "mock")
        self.assertEqual(summary["tokens"], {"prompt": None, "completion": None, "total": None, "complete": False})

    def test_real_retry_counts_every_attempt_and_keeps_full_answer(self):
        model = ResponseLLM(["", "y" * 400], {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7})
        with patch("lens_harness.dsl.load_llm", return_value=model):
            _, _, record = self.run_spec(llm_spec(retry_empty=1), provider="openai", model="vendor-model")
        summary = record["summary"]
        self.assertEqual(model.calls, 2)
        self.assertEqual(summary["model_calls"], 2)
        self.assertEqual(summary["provider_model"], "openai:vendor-model")
        self.assertEqual(summary["tokens"], {"prompt": 6, "completion": 8, "total": 14, "complete": True})
        self.assertEqual(summary["final_answer"], "y" * 400)

    def test_failed_call_is_counted_with_event_location(self):
        with patch("lens_harness.dsl.load_llm", return_value=ResponseLLM([RuntimeError("network failed")])):
            result, _, record = self.run_spec(llm_spec(), provider="openai", model="vendor-model")
        self.assertEqual(result.status, "failed")
        summary = record["summary"]
        self.assertEqual(summary["model_calls"], 1)
        self.assertIsNone(summary["tokens"]["total"])
        self.assertEqual(summary["issues"][0]["node"], "ordinary")
        self.assertEqual(summary["issues"][0]["error"], "network failed")
        self.assertIn("seq", summary["issues"][0])

    def test_map_mock_does_not_claim_real(self):
        spec = {"entry": "map", "state": {"items": ["list[str]", "overwrite"], "out": ["list[str]", "overwrite"]},
                "nodes": {"map": {"type": "map", "llm": True, "system": "process item", "over": "items", "into": "out"}},
                "edges": {"map": "__end__"}, "llm": {"replies": ["a", "b"]}}
        _, _, record = runs.run_spec(spec, {"items": ["one", "two"]}, trace_dir=mkdtemp())
        self.assertEqual(record["summary"]["mode"], "mock")
        self.assertEqual(record["summary"]["model_calls"], 2)

    def test_nested_calls_and_python_mock_modes(self):
        for child, count in ((llm_spec(), 1),
                             ({**llm_spec(), "nodes": {"ordinary": {"type": "python", "kind": "llm", "code": "return {'answer': 'fake'}"}}}, 0)):
            spec = {"entry": "child", "state": {"question": "str", "answer": "str"},
                    "nodes": {"child": {"type": "subgraph", "spec": child,
                               "inputs": {"question": "question"}, "outputs": {"answer": "answer"}}},
                    "edges": {"child": "__end__"}}
            _, trace, record = self.run_spec(spec)
            summary = record["summary"]
            self.assertEqual(summary["mode"], "mock")
            self.assertEqual(summary["model_calls"], count)
            with open(trace, encoding="utf-8") as fh:
                events = [json.loads(line) for line in fh]
            self.assertTrue(any(e["data"].get("subgraph_events") for e in events))

    def test_apply_mode_does_not_mutate_nested_template(self):
        spec = {"nodes": {"child": {"type": "subgraph", "spec": llm_spec()}}}
        spec["nodes"]["child"]["spec"]["llm"] = {"replies": ["mock"]}
        before = copy.deepcopy(spec)
        out = runs.apply_llm_mode(spec, provider="openai", key=None, real_llm=True)
        self.assertEqual(spec, before)
        self.assertNotIn("llm", out["nodes"]["child"]["spec"])

    def test_execution_describes_nested_promotions_not_names(self):
        child = llm_spec()
        child["nodes"]["ordinary"] = {"type": "python", "kind": "llm", "code": "pass"}
        child["real_llm"] = {"ordinary": {"system": "a real prompt"}}
        spec = {"nodes": {"child": {"type": "subgraph", "spec": child},
                          "llm": {"type": "transform", "set": {"x": "v"}}}}
        before = runs.execution_configuration(spec, provider="openai", model="gpt", real_llm=False)
        after = runs.execution_configuration(spec, provider="openai", model="gpt", real_llm=True)
        self.assertEqual(before["mode"], "mock")
        self.assertEqual(after["mode"], "real")
        self.assertEqual(after["provider_model"], "openai:gpt")
        self.assertEqual(after["nodes"][1]["node"], "child/ordinary")

    def test_missing_events_are_unknown_not_zero(self):
        summary = summarize_run([], execution_spec({"nodes": {"n": {"type": "llm"}}}))
        self.assertIsNone(summary["duration_ms"])
        self.assertIsNone(summary["tokens"]["total"])
        self.assertEqual(summary["mode"], "unknown")

    def test_partial_usage_does_not_underreport_total(self):
        spec = llm_spec()
        execution = execution_spec(spec)
        rows = [{"run_id": "r", "seq": 0, "superstep": 0, "kind": "node_end", "ts": 1,
                 "data": {"node": "ordinary", "llm_meta": {"calls": [
                     {"model": "m", "source": "real", "usage": {"prompt_tokens": 0, "completion_tokens": 2, "total_tokens": 2}},
                     {"model": "m", "source": "mock", "usage": {}}]}}}]
        summary = summarize_run(rows, execution)
        self.assertEqual(summary["mode"], "mixed")
        self.assertEqual(summary["model_calls"], 2)
        self.assertIsNone(summary["tokens"]["total"])
        rows[0]["data"]["llm_meta"]["calls"].pop()
        summary = summarize_run(rows, execution)
        self.assertEqual(summary["tokens"]["prompt"], 0)

    def test_call_durations_are_noise_but_call_count_is_behavior(self):
        from lens_harness.compare import diff_traces
        from lens_harness.events import Event, read_trace

        spec = llm_spec()
        _, path1, _ = self.run_spec(spec)
        _, path2, _ = self.run_spec(spec)
        first, second = read_trace(path1), read_trace(path2)
        self.assertTrue(diff_traces(first, second).identical)
        modified = []
        for event in second:
            data = copy.deepcopy(event.data)
            if data.get("llm_meta"):
                data["llm_meta"]["calls"].append(copy.deepcopy(data["llm_meta"]["calls"][0]))
            modified.append(Event(event.seq, event.ts, event.run_id, event.thread_id, event.superstep, event.kind, data))
        self.assertFalse(diff_traces(first, modified).identical)

    def test_studio_all_responses_supply_execution_and_run_summary(self):
        session = StudioSession(trace_dir=mkdtemp())
        init = session.handle({"cmd": "init", "template": "sequential"})
        self.assertEqual(init["execution"]["mode"], "deterministic")
        self.assertEqual(session.handle({"cmd": "llm_status"})["execution"]["mode"], "deterministic")
        self.assertIn("execution", session.handle({"cmd": "get_spec"}))
        response = session.handle({"cmd": "run", "input": {"x": "hello"}})
        self.assertIn("summary", response["messages"][0]["run"])
        self.assertIn("execution", session.handle({"cmd": "unknown-command"}))

    def test_interrupt_resume_fork_are_new_segments(self):
        spec = {"state": {"question": "str", "answer": "str"}, "entry": "gate",
                "nodes": {"gate": {"type": "interrupt", "question": "continue?", "resume_into": "ordinary"},
                          "ordinary": {"type": "llm", "single_turn": True}},
                "edges": {"gate": "ordinary", "ordinary": "__end__"}}
        directory = mkdtemp()
        first, _, record = runs.run_spec(spec, {"question": "q"}, trace_dir=directory)
        self.assertEqual(first.status, "interrupted")
        self.assertEqual(record["summary"]["model_calls"], 0)
        self.assertEqual(record["summary"]["issues"][0]["kind"], "interrupt")
        checkpoint = first.checkpoints[-1].checkpoint_id
        for operation in ("resume", "fork"):
            model = ResponseLLM([operation + " answer"])
            with patch("lens_harness.dsl.load_llm", return_value=model):
                if operation == "resume":
                    result, _, record = runs.resume_spec(spec, checkpoint, None, trace_dir=directory,
                                                         provider="openai", model="vendor-model")
                else:
                    result, _, record = runs.fork_spec(spec, checkpoint, next_nodes=["ordinary"], trace_dir=directory,
                                                       provider="openai", model="vendor-model")
            self.assertEqual(result.status, "complete", result.error)
            self.assertEqual(record["summary"]["model_calls"], 1)
            self.assertEqual(record["summary"]["mode"], "real")
            self.assertEqual(record["summary"]["final_answer"], operation + " answer")
            self.assertEqual(record["summary"]["issues"], [])


if __name__ == "__main__":
    unittest.main()
