"""Debate budget diagnostics and event-only learning recap regressions."""
import copy
import json
import unittest
from unittest.mock import patch

from lens_harness import runs
from lens_harness.llm import LLMResponse, OpenAICompatibleLLM
from lens_harness.run_summary import execution_spec, summarize_run
from lens_harness.studio_templates import TEMPLATES
from tests._scratch import mkdtemp


class FakeProvider:
    name = "test-model"

    def __init__(self, replies):
        self.replies = iter(replies)
        self.requests = []

    def complete(self, messages, *, max_tokens=None, on_token=None, tools=None):
        self.requests.append((messages, max_tokens))
        return next(self.replies)


class DebateRecapTests(unittest.TestCase):
    def run_debate(self, provider):
        with patch("lens_harness.dsl.load_llm", return_value=provider):
            return runs.run_spec(copy.deepcopy(TEMPLATES["debate"]),
                                 {"question": "远程办公", "steps": 0, "messages": []},
                                 provider="openai", model="test-model", real_llm=True,
                                 trace_dir=mkdtemp())

    def test_length_empty_reply_reports_reasoning_budget_and_incomplete(self):
        provider = FakeProvider([LLMResponse("", "test-model", finish_reason="length")] * 2)
        result, _, record = self.run_debate(provider)
        self.assertEqual(result.status, "incomplete")
        self.assertEqual(result.state["stop_reason"], "empty_reply")
        for text in (result.error, result.state["error"]):
            self.assertIn("reasoning", text)
            self.assertIn("max_tokens", text)
            self.assertIn("非 reasoning", text)
        self.assertEqual(len(provider.requests), 2)
        self.assertIn("直接输出正文", provider.requests[1][0][-1].content)
        recap = record["summary"]["learning_recap"]
        self.assertEqual(recap["failure_point"]["node"], "speaker")
        self.assertNotIn("summary", recap["actual_route"])
        self.assertEqual(recap["model_calls"], 2)
        self.assertIn("max_tokens", recap["failure_point"]["error"])

    def test_budget_hint_survives_retry_without_finish_reason(self):
        provider = FakeProvider([LLMResponse("", "test-model", finish_reason="length"),
                                 LLMResponse("", "test-model")])
        result, _, _ = self.run_debate(provider)
        self.assertEqual(result.status, "incomplete")
        self.assertIn("max_tokens", result.error)

    def test_normal_debate_recap_contains_observed_route_metrics_and_changes(self):
        usage = {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}
        provider = FakeProvider([LLMResponse("简短的有效发言。", "test-model", usage=usage)] * 9)
        result, _, record = self.run_debate(provider)
        self.assertEqual(result.status, "complete", result.error)
        recap = record["summary"]["learning_recap"]
        self.assertEqual(recap["actual_route"], ["turn", "speaker"] * 8 + ["summary"])
        self.assertEqual(recap["expected_route"], recap["actual_route"])
        self.assertEqual(recap["model_calls"], 9)
        self.assertEqual(recap["tokens"]["total"], 45)
        self.assertIsNone(recap["failure_point"])
        self.assertGreaterEqual(recap["duration_ms"], 0)
        self.assertIn("messages", recap["key_state_changes"])
        self.assertNotIn("question", recap["key_state_changes"])
        self.assertEqual([cap for _, cap in provider.requests], [700] * 8 + [500])
        self.assertIn("120 字以内", provider.requests[0][0][0].content)
        self.assertIn("400 字以内", provider.requests[-1][0][0].content)

    def test_near_empty_retry_has_body_hint_and_no_third_attempt(self):
        provider = FakeProvider([LLMResponse("", "test-model"), LLMResponse("...", "test-model")])
        result, _, record = self.run_debate(provider)
        self.assertEqual(result.status, "incomplete")
        self.assertEqual(result.state["stop_reason"], "near_empty_reply")
        self.assertEqual(record["summary"]["learning_recap"]["failure_point"]["node"], "speaker")
        self.assertEqual(len(provider.requests), 2)
        self.assertIn("不要长篇思考", provider.requests[1][0][-1].content)

    def test_near_empty_retry_can_recover_with_valid_body(self):
        provider = FakeProvider([LLMResponse("...", "test-model")] +
                                [LLMResponse("有效的正文发言。", "test-model")] * 9)
        result, _, record = self.run_debate(provider)
        self.assertEqual(result.status, "complete", result.error)
        self.assertEqual(record["summary"]["model_calls"], 10)
        self.assertIn("直接输出正文", provider.requests[1][0][-1].content)

    def test_recap_uses_only_changed_event_fields_and_failure_location(self):
        def event(kind, data, seq):
            return {"kind": kind, "data": data, "seq": seq, "superstep": seq, "run_id": "r", "ts": seq}
        events = [event("node_start", {"node": "speaker"}, 0),
                  event("node_end", {"node": "speaker", "writes": {"question": "unchanged"}}, 1),
                  event("state_merge", {"diff": {"turn": {"before": "pro", "after": "con"}}}, 2),
                  event("node_error", {"node": "speaker", "error": "test failure"}, 3),
                  event("run_end", {"status": "failed", "error": "test failure"}, 4)]
        recap = summarize_run(events, execution_spec(TEMPLATES["debate"]))["learning_recap"]
        self.assertEqual(recap["key_state_changes"], ["turn"])
        self.assertEqual(recap["failure_point"]["seq"], 3)
        self.assertEqual(recap["failure_point"]["error"], "test failure")

    def test_other_templates_have_no_learning_recap(self):
        summary = summarize_run([], execution_spec(TEMPLATES["sequential"]))
        self.assertNotIn("learning_recap", summary)

    def test_openai_adapter_preserves_finish_reason_with_empty_content(self):
        # Intercept transport; use a synthetic key and never contact a provider.
        from lens_harness.llm import Message
        response = {"choices": [{"finish_reason": "length", "message": {"content": None}}]}
        with patch("urllib.request.urlopen") as transport:
            transport.return_value.__enter__.return_value.read.return_value = json.dumps(response).encode()
            actual = OpenAICompatibleLLM(model="test-model", api_key="synthetic-test-key").complete(
                [Message("user", "brief reply")], max_tokens=700)
        self.assertEqual(actual.text, "")
        self.assertEqual(actual.finish_reason, "length")


if __name__ == "__main__":
    unittest.main()
