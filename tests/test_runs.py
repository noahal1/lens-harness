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
    """Offline stand-in for the vendor model: one reply per call, no network.

    ``by_system`` maps a substring of the system prompt to a callable that
    returns the reply for that call (e.g. a critic that says "通过" on its
    SECOND visit) — deterministic replies with a realistic model shape.
    """

    def __init__(self, script=None, empty_at=(), by_system=None):
        self.calls = 0
        self.script = list(script) if script is not None else None
        self._empty_at = set(empty_at)
        self._by_system = list(by_system or [])
        self.seen = []

    def complete(self, messages, *, on_token=None, tools=None):
        from lens_harness.llm import LLMResponse

        self.seen.append([(m.role, m.content) for m in messages])
        self.calls += 1
        if self.script is not None:
            text = self.script.pop(0) if self.script else "…"
            return LLMResponse(text=text, model="mock", mocked=True)
        if self.calls in self._empty_at:
            return LLMResponse(text="", model="mock", mocked=True)
        sys0 = next((getattr(m, "content", "") for m in messages
                     if getattr(m, "role", "") == "system"), "")
        for key, fn in self._by_system:
            if key in sys0:
                text = fn(self.calls, self.seen)
                return LLMResponse(text=str(text), model="mock", mocked=True)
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
            "state": {"rounds": "int"},
            "nodes": {"n": {"type": "python", "kind": "llm", "code": "pass"}},
            "real_llm": {"n": {"system": "s", "extra": {"a": 0},
                               "counters": ["rounds"]}},
        }
        node = runs.apply_llm_mode(spec, provider="openai", key="k",
                                   real_llm=True)["nodes"]["n"]
        self.assertEqual(node["extra"], {"a": 0})
        self.assertEqual(node["counters"], ["rounds"])


def _real_llm_spec(name):
    """A shipped Studio template prepared exactly as a Studio run prepares it."""
    import copy

    from lens_harness import studio_templates

    spec = copy.deepcopy(studio_templates.TEMPLATES[name])
    for k in ("desc", "desc_en", "input", "cat", "_plugin", "_layout"):
        spec.pop(k, None)
    spec = runs.apply_llm_mode(spec, provider="deepseek", key="k",
                               real_llm=True)
    return runs._ensure_llm_channels(spec)


def _run_template(name, inputs, llm=None, max_supersteps=30):
    """Run a template spec against *llm* (offline: no key, no network)."""
    from lens_harness import dsl
    from lens_harness.checkpoint import CheckpointStore
    from lens_harness.events import ListSink
    from lens_harness.runtime import RunConfig, Runtime

    spec = _real_llm_spec(name)
    llm = llm if llm is not None else CountingLLM()
    tmp = mkdtemp()
    graph = dsl.build_graph(spec, llm=llm, trace_dir=tmp).compile()
    runtime = Runtime(graph, CheckpointStore(tmp), ListSink())
    result = runtime.invoke(inputs, RunConfig(thread_id="t",
                                              max_supersteps=max_supersteps))
    return result, llm


class StudioTemplateRealLLMTests(unittest.TestCase):
    """The shipped Studio templates run to completion in real-model mode.

    ``apply_llm_mode`` swaps the python "pretend model" nodes for real llm
    nodes; the graph is then driven with a CountingLLM (no API key, no
    network) — the same path a Studio run takes against a live provider.
    """

    def _run(self, name, inputs, max_supersteps=30, llm=None):
        return _run_template(name, inputs, llm=llm,
                             max_supersteps=max_supersteps)

    def test_reflection_converges_to_pass(self):
        # write -> critic(打回) -> rewrite -> critic(通过): the real critic's
        # Chinese "通过" verdict ends the loop; 3 model calls total.
        visits = {"critic": 0}

        def critic_reply(call, seen):
            visits["critic"] += 1
            if visits["critic"] == 1:
                return "评审意见：1. 论点不够具体\n打回"
            return "通过"

        llm = CountingLLM(by_system=[("评审员", critic_reply)])
        result, llm = self._run("reflection", {"draft": "题目", "messages": [],
                                               "steps": 0}, llm=llm)
        self.assertEqual(result.status, "complete", result.error)
        self.assertEqual(result.state["verdict"], "通过")
        self.assertEqual(result.state["rounds"], 1)
        self.assertEqual(result.state["revisions"], 1)
        self.assertEqual(llm.calls, 4)
        self.assertEqual(result.state["draft"], "reply3")

    def test_debate_speakers_then_summary(self):
        llm = CountingLLM()
        result, llm = self._run("debate", {"question": "远程办公", "messages": [],
                                           "steps": 0}, llm=llm)
        self.assertEqual(result.status, "complete", result.error)
        self.assertEqual(llm.calls, 9)
        self.assertEqual(result.state["answer"], "reply9")
        asst = [m for m in result.state["messages"] if m["role"] == "assistant"]
        # The speaker field carries the readable role label (label -> the
        # model knows which side to argue); speaker_raw keeps the raw turn key.
        self.assertEqual([m["speaker"] for m in asst[:8]],
                         ["正方", "反方"] * 4)
        self.assertEqual([m["speaker_raw"] for m in asst[:8]],
                         ["pro", "con"] * 4)
        # Each speaker turn asks only for ONE speech: system + shared
        # transcript (no tool syntax, no other model's system prompt).
        for seen in llm.seen:
            roles = [r for r, _ in seen]
            self.assertEqual(roles.count("system"), 1)
            self.assertNotIn("TOOL:", [c for _, c in seen if c.startswith("TOOL:")])
        # The last speaker (con) sees the pro turns before it.
        last_speaker = llm.seen[-2]
        self.assertTrue(any("reply" in c for _, c in last_speaker))
        self.assertEqual(last_speaker[0][0], "system")

    def test_map_reduce_llm_map_then_summary(self):
        result, llm = self._run("map_reduce",
                                {"goal": "查找资料 然后 提取要点 然后 写总结",
                                 "messages": [], "steps": 0})
        self.assertEqual(result.status, "complete", result.error)
        self.assertEqual(result.state["items"], ["查找资料", "提取要点", "写总结"])
        self.assertEqual(result.state["results"], ["reply1", "reply2", "reply3"])
        self.assertEqual(result.state["final"], "reply4")
        self.assertEqual(llm.calls, 4)

    def test_reflection_rewrite_sees_critic_notes(self):
        # An isolated rewrite receives ONLY its own context (previous draft +
        # critic notes), never the public transcript: the prompt carries no
        # "初稿：" headers and no other node's prompt.
        llm = CountingLLM(by_system=[("评审员", lambda call, seen: "评审意见：请补一个例子\n打回")])
        result, llm = self._run("reflection", {"draft": "题目", "messages": [],
                                               "steps": 0}, llm=llm,
                                max_supersteps=8)
        rewrite_seen = llm.seen[2]          # write, critic, rewrite
        self.assertEqual(rewrite_seen[0][0], "system")
        self.assertEqual([r for r, _ in rewrite_seen].count("system"), 1)
        self.assertEqual([r for r, _ in rewrite_seen], ["system", "user"])
        self.assertTrue(rewrite_seen[1][1].startswith("当前初稿（上一版）"))
        self.assertIn("评审意见", rewrite_seen[1][1])
        self.assertIn("请补一个例子", rewrite_seen[1][1])
        # write/critic/rewrite are isolated single-purpose nodes: no other
        # node's system prompt leaks into their request.
        self.assertNotIn("评审这份初稿", llm.seen[0][0][1])
        self.assertEqual(llm.seen[1][0][0], "system")
        self.assertEqual(llm.seen[1][1][0], "user")

    def test_reflection_unchanged_rewrite_stops(self):
        # A rewrite that returns the draft unchanged is "no progress": the
        # loop ends instead of re-running the critic on an identical draft.
        llm = CountingLLM(script=[
            "初稿A",
            "评审意见：1. 论点不够具体\n打回",
            "初稿A",          # rewrite returns the same text
            "通过",           # would be the critic, never reached
        ])
        result, _ = self._run("reflection", {"draft": "题目", "messages": [],
                                             "steps": 0}, llm=llm)
        self.assertEqual(result.status, "complete", result.error)
        self.assertEqual(result.state["stop_reason"], "no_progress")
        self.assertEqual(llm.calls, 3)
        self.assertEqual(result.state["draft"], "初稿A")

    def test_reflection_real_critic_reads_draft(self):
        # The real critic judges the DRAFT text (its context), not the
        # rounds/revisions counters, and its "通过" verdict ends the loop.
        llm = CountingLLM(script=[
            "初稿A", "评审意见：1. 缺少例子 2. 结论空洞\n打回", "修改稿A",
            "通过",
        ])
        result, _ = self._run("reflection", {"draft": "题目", "messages": [],
                                             "steps": 0}, llm=llm)
        self.assertEqual(result.status, "complete", result.error)
        self.assertEqual(result.state["verdict"], "通过")
        self.assertEqual(result.state["draft"], "修改稿A")
        # critic payload (2nd call) contains the draft it is reviewing
        critic_payload = llm.seen[1][-1][1]
        self.assertIn("初稿A", critic_payload)
        # rewrite payload (3rd call) contains the critic's concrete notes
        rewrite_payload = llm.seen[2][-1][1]
        self.assertIn("缺少例子", rewrite_payload)

    def test_debate_empty_reply_is_retried(self):
        # An empty reply (2nd model call) is a model failure: retried ONCE,
        # then the debate continues with the full 8 speeches + summary.
        llm = CountingLLM(empty_at=(2,))
        result, _ = self._run("debate", {"question": "远程办公", "messages": [],
                                         "steps": 0}, llm=llm)
        self.assertEqual(result.status, "complete", result.error)
        self.assertEqual(llm.calls, 10)           # 8 + 1 empty + 1 retry
        asst = [m for m in result.state["messages"] if m["role"] == "assistant"]
        # The speaker field carries the readable role label (label -> the
        # model knows which side to argue); speaker_raw keeps the raw turn key.
        self.assertEqual([m["speaker"] for m in asst[:8]],
                         ["正方", "反方"] * 4)
        self.assertEqual([m["speaker_raw"] for m in asst[:8]],
                         ["pro", "con"] * 4)
        self.assertTrue(all(m["content"] for m in asst[:8]))
        self.assertEqual(result.state["answer"], "reply10")

    def test_debate_empty_twice_fails_loudly(self):
        # Empty twice = model failure: the error channel is set and the
        # debate stops before any speech is folded into the summary.
        llm = CountingLLM(empty_at=tuple(range(1, 10)))
        result, _ = self._run("debate", {"question": "远程办公", "messages": [],
                                         "steps": 0}, llm=llm)
        # Empty twice is NOT a success: the run is reported incomplete so the
        # result card / Lens never shows a failed model turn as "complete".
        self.assertEqual(result.status, "incomplete", result.error)
        self.assertIn("incomplete", (result.error or "").lower())
        self.assertEqual(result.state.get("error"), "empty_reply")
        self.assertEqual(llm.calls, 2)
        # The failed turn is recorded (speaker tagged, empty content) so the
        # Lens shows WHERE the model produced nothing; the debate never
        # reached the summary.
        asst = [m for m in result.state["messages"] if m["role"] == "assistant"]
        self.assertEqual(len(asst), 1)
        self.assertEqual(asst[0]["speaker"], "正方")
        self.assertEqual(asst[0]["speaker_raw"], "pro")
        self.assertEqual(asst[0]["content"], "")
        self.assertEqual(result.state.get("answer", ""), "")

    def test_reflection_empty_write_fails_loudly(self):
        llm = CountingLLM(empty_at=(1, 2))
        result, _ = self._run("reflection", {"draft": "题目", "messages": [],
                                             "steps": 0}, llm=llm)
        self.assertEqual(result.status, "incomplete", result.error)
        self.assertIn("incomplete", (result.error or "").lower())
        self.assertEqual(result.state.get("error"), "empty_reply")
        # write: empty + 1 retry = 2 calls; the router stops before the critic
        # is ever called (the second attempt may be non-empty, but the channel
        # is closed by the write node's record_empty).
        self.assertEqual(llm.calls, 2)
        self.assertEqual(result.state.get("stop_reason"), "empty_reply")
        self.assertIsNone(result.state.get("verdict"))


class ModelOutputCleaningTests(unittest.TestCase):
    """Special tokens from the vendor endpoint never reach the trace or Lens."""

    def test_clean_model_text_strips_special_tokens(self):
        from lens_harness.llm import clean_model_text

        self.assertEqual(clean_model_text("<｜begin▁of▁sentence｜>你好"),
                         "你好")
        self.assertEqual(clean_model_text("x<|end|>y"), "xy")
        self.assertEqual(clean_model_text("a < b"), "a < b")
        self.assertEqual(clean_model_text("<｜begin▁of▁sentence｜>"),
                         "")
        self.assertEqual(clean_model_text(""), "")

    def test_llm_node_and_tokens_are_cleaned(self):
        # Even a hand-written LLMResponse with a leaked special token must not
        # reach the messages channel or the streamed tokens.
        from lens_harness import dsl
        from lens_harness.llm import LLMResponse

        class LeakyLLM:
            def complete(self, messages, *, on_token=None, tools=None):
                text = "<｜begin▁of▁sentence｜>好的"
                if on_token:
                    for i in range(len(text)):
                        on_token(text[i:i + 1])
                return LLMResponse(text=text, model="mock", mocked=True)

        spec = {
            "entry": "n",
            "state": {"answer": "str", "messages": ["list[dict[str, str]]", "add"],
                      "steps": "int"},
            "nodes": {"n": {"type": "llm", "system": "s", "single_turn": True,
                            "answer_channel": "answer", "retry_empty": 0}},
            "edges": {"n": "__end__"},
        }
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import NODE_TOKEN, ListSink
        from lens_harness.runtime import RunConfig, Runtime

        sink = ListSink()
        g = dsl.build_graph(spec, llm=LeakyLLM(), trace_dir=mkdtemp()).compile()
        runtime = Runtime(g, CheckpointStore(mkdtemp()), sink)
        result = runtime.invoke({}, RunConfig(thread_id="t", max_supersteps=3))
        self.assertEqual(result.state["answer"], "好的")
        tokens = "".join(e.data.get("token", "") for e in sink.of_kind(NODE_TOKEN))
        self.assertEqual(tokens, "好的")
        self.assertNotIn("<", tokens)
        self.assertEqual(result.state["messages"][-1]["content"], "好的")


class TestTemplateRealLlmFlows(unittest.TestCase):
    """R8: template loops driven by real-llm replies (JSON plan/worker, shared
    debate transcript) — the mock-shaped templates must still work."""

    def _run(self, template: str, reply, inputs):
        from lens_harness import studio_templates as st
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.dsl import build_graph
        from lens_harness.events import ListSink
        from lens_harness.llm import LLMResponse
        from lens_harness.runs import _ensure_llm_channels, apply_llm_mode
        from lens_harness.runtime import RunConfig, Runtime
        from tests._scratch import mkdtemp

        seen = []

        class Spy:
            def complete(self, messages, *, on_token=None, tools=None):
                seen.append([(m.role, m.content) for m in messages])
                return LLMResponse(text=reply(len(seen) - 1), model="mock", mocked=True)

        spec = dict(st.TEMPLATES[template])
        spec = apply_llm_mode(spec, provider="mock", key=None, real_llm=True)
        spec = _ensure_llm_channels(spec)
        rt = Runtime(build_graph(spec, llm=Spy()).compile(),
                     CheckpointStore(mkdtemp()), ListSink())
        res = rt.invoke(inputs, RunConfig(thread_id="t"))
        return res, seen

    def test_plan_execute_steps_through_the_model_plan(self):
        res, seen = self._run(
            "plan_execute",
            lambda i: '```json\n{"plan": ["步骤一", "步骤二"]}\n```',
            {"goal": "整理资料", "plan": [], "results": [], "rounds": 0})
        self.assertEqual(res.status, "complete", res.error)
        self.assertEqual(res.state["results"], ["已执行 步骤一", "已执行 步骤二"])
        self.assertEqual(len(seen), 1)  # only the planner calls the model

    def test_supervisor_worker_runs_once_per_task(self):
        tasks = ["a", "b"]
        res, seen = self._run(
            "supervisor",
            lambda i: '{"result": "done: %s", "log": ["已处理 %s"]}' % (tasks[i], tasks[i]),
            {"tasks": list(tasks), "current": "", "result": "", "rounds": 0, "log": []})
        self.assertEqual(res.status, "complete", res.error)
        self.assertEqual(len(seen), 2)
        self.assertEqual(res.state["result"], "done: b")
        self.assertEqual(res.state["log"], ["已处理 a", "已处理 b"])
        # the worker sees only its own task context, not other nodes' state
        self.assertNotIn("b", " ".join(c for _, c in seen[0]))

    def test_debate_summary_reads_the_shared_transcript(self):
        res, seen = self._run(
            "debate",
            lambda i: ("正方发言" if i % 2 == 0 else "反方发言") if i < 8 else "总结内容",
            {"question": "远程办公好吗", "messages": [], "answer": "", "steps": 0,
             "turn": "", "log": []})
        self.assertEqual(res.status, "complete", res.error)
        self.assertEqual(len(seen), 9)
        self.assertEqual(res.state["answer"], "总结内容")
        summary = " ".join(c for _, c in seen[-1])
        self.assertIn("正方发言", summary)
        self.assertIn("反方发言", summary)


if __name__ == "__main__":
    unittest.main()
