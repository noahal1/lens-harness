"""Check actual outgoing requests, not the factuality of a stand-in reply."""
import unittest
from unittest.mock import patch
from lens_harness.llm import LLMResponse
from lens_harness.runs import run_spec
from lens_harness.studio_templates import TEMPLATES
from tests._scratch import TemporaryDirectory


class MapEvidencePromptTests(unittest.TestCase):
    def test_map_and_summary_requests_require_no_metrics_uncertainty(self):
        requests = []
        class RequestSpy:
            name = "request-spy"
            def complete(self, messages, *, on_token=None, tools=None, max_tokens=None):
                requests.append(list(messages))
                return LLMResponse(text="Request captured.", model="request-spy")
        with TemporaryDirectory() as directory, patch("lens_harness.dsl.load_llm", return_value=RequestSpy()):
            result, _, _ = run_spec(TEMPLATES["map_reduce"], {"goal": "整理资料 然后 提取要点"},
                                    trace_dir=directory, provider="openai", model="request-spy", real_llm=True)
        self.assertEqual(result.status, "complete", result.error)
        self.assertEqual(len(requests), 3)  # two actual per-item calls and summary
        for request in requests:
            system = "\n".join(message.content for message in request if message.role == "system")
            for requirement in ("无指标输入", "明确说明无法判断成效", "效果显著", "指标符合预期", "不得"):
                self.assertIn(requirement, system)
            self.assertIn("不", system)
        summary = "\n".join(message.content for message in requests[-1])
        self.assertIn("逐项分析中的成效主张不是原始指标证据", summary)
        self.assertIn("结论必须来自上面的分析结果", summary)
        self.assertIn("整理资料", summary)


if __name__ == "__main__":
    unittest.main()
