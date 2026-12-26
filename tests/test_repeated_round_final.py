"""Regression: a repeated tool round carrying FINAL must not lose the answer.

Real-model replay (lens-harness 98972da/e0a0392): round 1 asked for two tools
(``calculator | 17*23`` and ``word_count | the quick brown fox jumps``) and both
ran successfully; round 2 repeated the very same two calls and added
``FINAL: 17*23 = 391, and "the quick brown fox jumps" has 5 words.``. The loop
used to end on ``repeated_tool_call`` and leave ``answer == "5"`` (the last tool
result), throwing the FINAL away.

The contract under test:
1. an identical round whose calls already succeeded and that carries a FINAL
   is adopted as the answer, with ``stop_reason == "final_answer"`` and no tool
   re-execution;
2. the same round without a FINAL still ends on ``repeated_tool_call``;
3. a round with NEW calls plus a FINAL still executes the tools first;
4. an identical round repeating a call that FAILED never adopts the FINAL;
5. tool results never collapse a multi-tool round into its last result alone.
"""

from __future__ import annotations

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tests._scratch import TemporaryDirectory  # noqa: E402

from lens_harness.checkpoint import CheckpointStore  # noqa: E402
from lens_harness.dsl import build_graph, load_spec  # noqa: E402
from lens_harness.events import ListSink  # noqa: E402
from lens_harness.runtime import RunConfig, Runtime  # noqa: E402

BOTH_TOOLS = "TOOL: calculator | 17*23\nTOOL: word_count | the quick brown fox jumps"
FULL_FINAL = 'FINAL: 17*23 = 391, and "the quick brown fox jumps" has 5 words.'
TOOLS = {"calculator": "builtin:calculator", "word_count": "builtin:word_count"}


class _CountingTools(dict):
    """Tool registry that records how many times each (name, arg) really ran."""

    def __init__(self):
        super().__init__({"calculator": "builtin:calculator",
                          "word_count": "builtin:word_count"})
        self.calls = []


def _run(replies, *, tools=None, max_steps=4, question="q"):
    """Run the ordinary agent loop; return ``(result, sink, executions)``."""
    spec = {
        "name": "regress",
        "state": {
            "question": "str",
            "messages": ["list[dict]", "add"],
            "tools_used": ["list[str]", "add_unique"],
            "answer": "str",
            "steps": ["int", "overwrite"],
        },
        "llm": {"replies": list(replies)},
        "tools": tools or TOOLS,
        "nodes": {
            "agent": {"type": "llm", "tool_mode": "text", "max_steps": max_steps},
            "tools": {"type": "tool_loop"},
        },
        "entry": "agent",
        "edges": {
            "agent": {"condition": "tool_call",
                      "then": {"tools": "tools", "end": "__end__"}},
            "tools": "agent",
        },
    }
    sink = ListSink()
    with TemporaryDirectory() as tmp:
        rt = Runtime(build_graph(spec).compile(), CheckpointStore(tmp), sink)
        res = rt.invoke({"question": question, "messages": [], "answer": "",
                         "steps": 0, "tools_used": []}, RunConfig(thread_id="t"))
    return res, sink


def _tool_messages(res):
    return [m for m in res.state["messages"] if m.get("role") == "tool"]


class TestRepeatedRoundWithFinal(unittest.TestCase):
    """Scenario 1: the exact real-model replay must answer, not collapse."""

    def test_repeated_tools_with_final_adopts_final_and_skips_rerun(self):
        res, _ = _run([BOTH_TOOLS, BOTH_TOOLS + "\n" + FULL_FINAL])
        self.assertEqual(res.status, "complete")
        self.assertEqual(res.state["stop_reason"], "final_answer")
        answer = res.state["answer"]
        self.assertIn("391", answer)
        self.assertIn("5 words", answer)
        # neither tool ran a second time: exactly the first round's two results
        self.assertEqual([(m["name"], m["result"]) for m in _tool_messages(res)],
                         [("calculator", "391"), ("word_count", "5")])
        self.assertEqual(res.state["tools_used"], ["calculator", "word_count"])
        self.assertEqual(res.supersteps, 3)  # agent, tools, agent(repeat+FINAL)

    def test_repeated_round_without_final_still_ends_repeated_tool_call(self):
        res, sink = _run([BOTH_TOOLS, BOTH_TOOLS])
        self.assertEqual(res.status, "incomplete")
        self.assertEqual(res.state["stop_reason"], "repeated_tool_call")
        ends = [e for e in sink.events if e.kind == "run_end"]
        self.assertEqual(ends[0].data["stop_reason"], "repeated_tool_call")
        # tools ran once; the repeat was not executed
        self.assertEqual([m["name"] for m in _tool_messages(res)],
                         ["calculator", "word_count"])
        # the answer keeps the results that did run, never raw TOOL: lines
        self.assertNotIn("TOOL:", res.state["answer"])
        self.assertIn("391", res.state["answer"])

    def test_new_tools_with_final_execute_before_adopting(self):
        # The FINAL accompanies calls that have NOT run: the tools must run
        # first, and only their success may admit the FINAL.
        res, _ = _run([
            "TOOL: calculator | 17*23",
            "TOOL: word_count | the quick brown fox jumps\nFINAL: 391 and 5",
        ])
        self.assertEqual(res.state["stop_reason"], "final_answer")
        self.assertEqual(res.state["answer"], "391 and 5")
        self.assertEqual([(m["name"], m["result"]) for m in _tool_messages(res)],
                         [("calculator", "391"), ("word_count", "5")])

    def test_new_tool_plus_final_is_not_adopted_before_tool_runs(self):
        # Same as above but the FINAL is wrong until the tool proves otherwise:
        # the tool fails, so the FINAL from that same reply must not stand.
        # The model then gets another turn (whose FINAL is adopted normally).
        res, _ = _run(["TOOL: calculator | not-a-number\nFINAL: definitely 42",
                       "FINAL: I cannot compute that."])
        self.assertEqual(res.state["answer"], "I cannot compute that.")
        self.assertNotEqual(res.state["answer"], "definitely 42")
        # the tool really ran, and its error is what the answer held meanwhile
        self.assertEqual([m["result"] for m in _tool_messages(res)],
                         ["error: only arithmetic is supported"])

    def test_repeated_failed_tool_with_final_is_not_final_answer(self):
        # The call failed the first time, so the FINAL cannot be trusted: the
        # failure semantics (repeated_tool_call) are kept.
        res, sink = _run(
            ["TOOL: calculator | not-a-number\nFINAL: definitely 42"] * 2,
            max_steps=10,
        )
        self.assertNotEqual(res.state["stop_reason"], "final_answer")
        self.assertEqual(res.state["stop_reason"], "repeated_tool_call")
        self.assertNotEqual(res.state["answer"], "definitely 42")
        self.assertTrue(any(e.kind == "error_reported" for e in sink.events))


class TestToolResultsDoNotClobberAnswer(unittest.TestCase):
    """Scenario 5: a multi-tool round must not collapse to its last result."""

    def test_multi_tool_round_keeps_every_result_in_answer(self):
        # No FINAL anywhere: the answer is the tool results themselves, so a
        # last-wins write would leave exactly "5" and lose the 391.
        res, _ = _run([BOTH_TOOLS, BOTH_TOOLS])
        self.assertEqual(res.state["answer"],
                         "calculator(17*23) = 391; "
                         "word_count(the quick brown fox jumps) = 5")
        self.assertNotEqual(res.state["answer"], "5")

    def test_multi_tool_round_final_contains_both_values(self):
        res, _ = _run([BOTH_TOOLS, FULL_FINAL])
        answer = res.state["answer"]
        self.assertIn("391", answer)
        self.assertIn("5", answer)
        self.assertNotEqual(answer, "5")

    def test_single_tool_round_still_writes_bare_result(self):
        # The historical one-call contract is deliberately preserved: a forced
        # stop keeps the bare last result.
        res, _ = _run(["TOOL: calculator | 2+3", "FINAL: five"])
        self.assertEqual(res.state["answer"], "five")

    def test_mock_calc_agent_still_answers_completely(self):
        root = os.path.join(os.path.dirname(__file__), "..", "examples", "calc-agent.json")
        with open(root, encoding="utf-8") as fh:
            spec = json.load(fh)
        spec["llm"]["replies"] = [BOTH_TOOLS, BOTH_TOOLS + "\n" + FULL_FINAL]
        with TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "calc.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(spec, fh)
            sink = ListSink()
            rt = Runtime(build_graph(load_spec(path)).compile(),
                         CheckpointStore(tmp), sink)
            res = rt.invoke({"question": "17*23 and word count", "messages": [],
                             "answer": "", "steps": 0, "tools_used": []},
                            RunConfig(thread_id="t"))
        self.assertEqual(res.status, "complete")
        self.assertEqual(res.state["stop_reason"], "final_answer")
        self.assertEqual(res.state["answer"], FULL_FINAL[len("FINAL: "):])
        self.assertEqual([(m["name"], m["result"]) for m in _tool_messages(res)],
                         [("calculator", "391"), ("word_count", "5")])


if __name__ == "__main__":
    unittest.main()
