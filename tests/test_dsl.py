"""DSL contract tests: a JSON spec compiles to the ordinary kernel path.

The rule under test (README "trace 对比" applies here too): a spec-built graph
and a hand-built graph are indistinguishable downstream — same events, same
trace, same checkpoints. And every authoring mistake must be a SpecError
naming the offending key path, never a silent degradation.
"""

from __future__ import annotations

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from tests._scratch import TemporaryDirectory, mkdtemp  # noqa: E402

from lens_harness.dsl import (  # noqa: E402
    BUILTIN_TOOLS,
    SpecError,
    build_graph,
    load_spec,
    run_spec,
)
from lens_harness.graph import END  # noqa: E402
from lens_harness.llm import MockLLM  # noqa: E402


def base_spec(**overrides):
    spec = {
        "name": "t",
        "state": {"x": "str"},
        "nodes": {"a": {"type": "python", "fn": "examples.approval_actions:echo_x"}},
        "entry": "a",
        "edges": {"a": "__end__"},
    }
    spec.update(overrides)
    return spec


class TestCompile(unittest.TestCase):
    def test_compiles_and_runs_a_python_node(self):
        graph = build_graph(base_spec()).compile()
        state = graph.new_state({"x": ""})
        # Run through the real kernel, not the compiled graph directly.
        from lens_harness.runtime import RunConfig, Runtime
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink

        rt = Runtime(graph, CheckpointStore(mkdtemp()), ListSink())
        res = rt.invoke({"x": "hi"}, RunConfig(thread_id="t"))
        self.assertEqual(res.status, "complete")
        self.assertEqual(res.state["x"], "echo:hi")

    def test_schema_reducers_are_resolved_from_the_spec(self):
        spec = base_spec(state={"items": ["list[str]", "add"],
                                "n": "int"})
        compiled = build_graph(spec).compile()
        self.assertEqual(compiled.channels["items"].reducer_name, "add")
        self.assertEqual(compiled.channels["n"].reducer_name, "overwrite")

    def test_llm_tool_loop_end_to_end(self):
        spec = {
            "name": "loop",
            "state": {"messages": ["list[dict[str, str]]", "add"],
                      "answer": "str", "steps": "int",
                      "tools_used": ["list[str]", "add_unique"]},
            "llm": {"replies": ["TOOL: calculator | 2+3",
                                "FINAL: five"]},
            "tools": {"calculator": "builtin:calculator"},
            "nodes": {"agent": {"type": "llm"},
                      "tools": {"type": "tool_loop"}},
            "entry": "agent",
            "edges": {"agent": {"condition": "tool_call",
                                "then": {"tools": "tools", "end": "__end__"}},
                      "tools": "agent"},
        }
        from lens_harness.runtime import RunConfig, Runtime
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink

        rt = Runtime(build_graph(spec).compile(),
                     CheckpointStore(mkdtemp()), ListSink())
        res = rt.invoke({"messages": [], "answer": "", "steps": 0,
                         "tools_used": []}, RunConfig(thread_id="t"))
        self.assertEqual(res.status, "complete")
        # The FINAL-only turn is the model's answer; the tool result ("5") is
        # intermediate state and no longer shadows it.
        self.assertEqual(res.state["answer"], "five")
        self.assertEqual(res.state["tools_used"], ["calculator"])
        # A FINAL: turn must not be mistaken for a tool call.
        self.assertEqual(res.supersteps, 3)  # agent, tools, agent(final)

    def test_interrupt_node_pauses_and_resume_completes(self):
        spec = {
            "name": "gate",
            "state": {"decision": "str", "log": ["list[str]", "add"]},
            "nodes": {
                "gate": {"type": "interrupt", "question": "ok?",
                         "resume_into": "apply"},
                "apply": {"type": "python",
                          "fn": "examples.approval_actions:do_apply"},
            },
            "entry": "gate",
            "edges": {"gate": "apply", "apply": "__end__"},
        }
        from lens_harness.runtime import RunConfig, Runtime
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink

        store = CheckpointStore(mkdtemp())
        rt = Runtime(build_graph(spec).compile(), store, ListSink())
        res = rt.invoke({"decision": "", "log": []}, RunConfig(thread_id="t"))
        self.assertEqual(res.status, "interrupted")
        res2 = rt.resume(res.checkpoints[-1].checkpoint_id,
                         payload={"decision": "yes"})
        self.assertEqual(res2.status, "complete")
        self.assertEqual(res2.state["log"], ["executed ? (decision=yes)"])


class TestNewTemplates(unittest.TestCase):
    """transform / map / subgraph — the declarative building blocks."""

    def _run(self, spec, inputs):
        from lens_harness.runtime import RunConfig, Runtime
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink

        rt = Runtime(build_graph(spec).compile(),
                     CheckpointStore(mkdtemp()), ListSink())
        return rt.invoke(inputs, RunConfig(thread_id="t"))

    def _run_expect_failure(self, spec, inputs):
        """Run and yield the error text; node-level SpecErrors surface as
        failed runs (kernel records node_error) — that IS the loud failure."""
        from lens_harness.runtime import RunConfig, Runtime
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink

        class _Expect:
            def __enter__(self):
                res = Runtime(build_graph(spec).compile(),
                              CheckpointStore(mkdtemp()),
                              ListSink()).invoke(inputs, RunConfig(thread_id="t"))
                assert res.status == "failed", f"expected failed, got {res.status}"
                return str(res.error)

            def __exit__(self, *a):
                return False

        return _Expect()

    def test_transform_substitutes_channels(self):
        spec = base_spec(
            state={"x": "str", "report": "str"},
            nodes={"a": {"type": "python", "fn": "examples.approval_actions:echo_x"},
                   "rep": {"type": "transform", "set": {"report": "got: {x}!"}}},
            edges={"a": "rep", "rep": "__end__"},
        )
        res = self._run(spec, {"x": "hi", "report": ""})
        self.assertEqual(res.state["report"], "got: echo:hi!")

    def test_transform_unknown_channel_ref_fails_the_node(self):
        # A bad {ref} inside a node cannot be a compile-time error (it depends
        # on runtime state), so the kernel records it as a node_error — the
        # message must still name the offending placeholder.
        spec = base_spec(
            state={"x": "str"},
            nodes={"a": {"type": "transform", "set": {"x": "{ghost}"}}},
        )
        rt = build_graph(spec).compile()
        from lens_harness.runtime import RunConfig, Runtime
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink
        res = Runtime(rt, CheckpointStore(mkdtemp()), ListSink()).invoke(
            {"x": ""}, RunConfig(thread_id="t"))
        self.assertEqual(res.status, "failed")
        self.assertIn("ghost", str(res.error))

    def test_map_applies_fn_to_every_item(self):
        spec = base_spec(
            state={"x": "str", "items": ["list[str]", "overwrite"],
                   "results": ["list[str]", "overwrite"]},
            nodes={"a": {"type": "map", "fn": "examples.approval_actions:upper_item",
                         "over": "items", "into": "results"}},
        )
        res = self._run(spec, {"x": "", "items": ["a", "b"],
                               "results": []})
        self.assertEqual(res.state["results"], ["A", "B"])

    def test_map_rejects_non_list_channel(self):
        spec = base_spec(
            state={"x": "str", "items": "str", "results": "list[str]"},
            nodes={"a": {"type": "map", "fn": "examples.approval_actions:upper_item",
                         "over": "items", "into": "results"}},
        )
        with self._run_expect_failure(spec, {"x": "", "items": 42, "results": []}) as err:
            self.assertIn("must be a list", err)

    def test_inline_code_python_node(self):
        """§10 update: python nodes accept inline ``code`` — a snippet over state."""
        spec = {
            "name": "inline", "state": {"x": "str", "out": "str", "n": "int"},
            "nodes": {"a": {"type": "python",
                            "code": "return {\"out\": state[\"x\"].upper(), \"n\": len(state[\"x\"])}"},
                      "b": {"type": "transform", "set": {"out": "{out}!"}}},
            "entry": "a",
            "edges": {"a": {"condition": {"code": "return 'b' if state.get('n', 0) > 3 else 'end'"},
                            "then": {"b": "b", "end": "__end__"}},
                      "b": "__end__"},
        }
        from lens_harness.runtime import Runtime, RunConfig
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink
        g = build_graph(spec).compile()
        rt = Runtime(g, CheckpointStore(mkdtemp()), ListSink())
        res = rt.invoke({"x": "hello"}, RunConfig(thread_id="t"))
        self.assertEqual(res.status, "complete")
        self.assertEqual(res.state["out"], "HELLO!")
        self.assertEqual(res.state["n"], 5)

    def test_inline_code_expression_form(self):
        """single-expression code: the value is the patch."""
        spec = {"name": "e", "state": {"x": "str"},
                "nodes": {"a": {"type": "python", "code": "{\"x\": state[\"x\"] + \"!\"}"}},
                "entry": "a", "edges": {"a": "__end__"}}
        from lens_harness.runtime import Runtime, RunConfig
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink
        rt = Runtime(build_graph(spec).compile(), CheckpointStore(mkdtemp()), ListSink())
        res = rt.invoke({"x": "hi"}, RunConfig(thread_id="t"))
        self.assertEqual(res.state["x"], "hi!")

    def test_inline_code_syntax_error_is_spec_error(self):
        with self.assertRaises(SpecError):
            build_graph({"name": "s", "state": {"x": "str"},
                         "nodes": {"a": {"type": "python", "code": "returhn {"}},
                         "entry": "a", "edges": {"a": "__end__"}})
        with self.assertRaises(SpecError):
            build_graph({"name": "s2", "state": {"x": "str"},
                         "nodes": {"a": {"type": "python", "fn": "examples.approval_actions:echo_x",
                                         "code": "1"}},
                         "entry": "a", "edges": {"a": "__end__"}})

    def test_plugin_node_type(self):
        """§10 update: plugin ``node`` kinds register custom types usable in specs."""
        from lens_harness.runtime import Runtime, RunConfig
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink
        spec = {"name": "plug", "state": {"x": "str", "out": "str"},
                "nodes": {"a": {"type": "shout", "src": "x", "dst": "out", "bang": 2}},
                "entry": "a", "edges": {"a": "__end__"}}
        rt = Runtime(build_graph(spec).compile(), CheckpointStore(mkdtemp()), ListSink())
        res = rt.invoke({"x": "hello"}, RunConfig(thread_id="t"))
        self.assertEqual(res.state["out"], "HELLO!!")

    def test_unknown_node_type_lists_plugin_registry(self):
        with self.assertRaises(SpecError) as cm:
            build_graph({"name": "u", "state": {"x": "str"},
                         "nodes": {"a": {"type": "nope"}},
                         "entry": "a", "edges": {"a": "__end__"}})
        self.assertIn("plugin types", str(cm.exception))

    def test_subgraph_runs_child_and_maps_outputs(self):
        with TemporaryDirectory() as tmp:
            child = os.path.join(tmp, "child.json")
            with open(child, "w") as fh:
                json.dump({
                    "name": "child",
                    "state": {"q": "str", "marker": "str"},
                    "nodes": {"c": {"type": "python",
                                    "fn": "examples.approval_actions:child_state"}},
                    "entry": "c", "edges": {"c": "__end__"},
                }, fh)
            parent = {
                "name": "parent",
                "state": {"x": "str", "marker": "str", "sub_run": "str"},
                "nodes": {"sub": {"type": "subgraph", "spec": "child.json",
                                  "inputs": {"x": "q"},
                                  "outputs": {"marker": "marker"},
                                  "run_into": "sub_run"}},
                "entry": "sub",
                "edges": {"sub": "__end__"},
            }
            graph = build_graph(parent, spec_dir=tmp).compile()
            from lens_harness.runtime import RunConfig, Runtime
            from lens_harness.checkpoint import CheckpointStore
            from lens_harness.events import ListSink

            rt = Runtime(graph, CheckpointStore(mkdtemp()), ListSink())
            res = rt.invoke({"x": "hello", "marker": "", "sub_run": ""},
                            RunConfig(thread_id="t"))
            self.assertEqual(res.status, "complete")
            self.assertEqual(res.state["marker"], "child saw hello")
            self.assertTrue(res.state["sub_run"].startswith("r_"))

    def test_subgraph_mapping_channels_must_be_declared(self):
        with TemporaryDirectory() as tmp:
            child = os.path.join(tmp, "child.json")
            with open(child, "w") as fh:
                json.dump(base_spec(), fh)
            spec = base_spec(
                nodes={"a": {"type": "subgraph", "spec": "child.json",
                             "inputs": {"nope": "x"}}},
            )
            with self.assertRaises(SpecError) as cm:
                build_graph(spec, spec_dir=tmp)
            self.assertIn("inputs.nope", str(cm.exception))

    def test_native_tool_mode_roundtrip_and_recording_cache(self):
        """P1-6: tool_mode='native' passes OpenAI tool schemas, emits structured
        tool_calls in assistant messages & llm_meta, executes via tool_loop, and
        caches tool_calls cleanly in RecordingLLM."""
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink
        from lens_harness.llm import Message, MockLLM, RecordingLLM
        from lens_harness.runtime import RunConfig, Runtime

        spec = {
            "name": "native-calc",
            "state": {
                "question": "str",
                "messages": ["list[dict]", "add"],
                "tools_used": ["list[str]", "add_unique"],
                "steps": ["int", "overwrite"],
                "answer": "str",
            },
            "tools": {"calculator": "builtin:calculator"},
            "llm": {"replies": ["TOOL: calculator | 17*23", "FINAL: 391"]},
            "nodes": {
                "agent": {"type": "llm", "tool_mode": "native", "max_steps": 4},
                "tools": {"type": "tool_loop"},
            },
            "entry": "agent",
            "edges": {
                "agent": {"condition": "tool_call", "then": {"tools": "tools", "end": "__end__"}},
                "tools": "agent",
            },
        }
        sink = ListSink()
        with TemporaryDirectory() as tmp:
            rt = Runtime(build_graph(spec).compile(), CheckpointStore(tmp), sink)
            res = rt.invoke({"question": "17*23?"}, RunConfig(thread_id="t"))
            self.assertEqual(res.status, "complete")
            self.assertEqual(res.state["answer"], "391")
            self.assertEqual(res.state["tools_used"], ["calculator"])
            asst_msgs = [m for m in res.state["messages"] if m.get("role") == "assistant"]
            self.assertTrue(asst_msgs[0].get("tool_calls"), "structured tool_calls recorded")
            tool_msgs = [m for m in res.state["messages"] if m.get("role") == "tool"]
            self.assertEqual(tool_msgs[0].get("name"), "calculator")
            self.assertEqual(tool_msgs[0].get("result"), "391")
            llm_ends = [e.data["llm_meta"] for e in sink.events if e.kind == "node_end" and "llm_meta" in e.data]
            self.assertEqual(llm_ends[0]["tool_mode"], "native")
            self.assertTrue(llm_ends[0].get("tool_calls"))

            # RecordingLLM preserves tool_calls on cache hit
            rec = RecordingLLM(MockLLM(replies=["TOOL: calculator | 6*7"]), cache_dir=os.path.join(tmp, "cache"))
            schemas = [{"type": "function", "function": {"name": "calculator"}}]
            r_live = rec.complete([Message("user", "6*7")], tools=schemas)
            r_hit = rec.complete([Message("user", "6*7")], tools=schemas)
            self.assertEqual(len(r_live.tool_calls), 1)
            self.assertEqual(r_hit.tool_calls, r_live.tool_calls)
            self.assertEqual(r_hit.usage.get("cached"), 1)

    def test_unknown_tool_mode_raises_spec_error(self):
        spec = {
            "name": "bad-tm",
            "state": {"question": "str", "messages": ["list[dict]", "add"], "steps": ["int", "overwrite"]},
            "nodes": {"agent": {"type": "llm", "tool_mode": "xml"}},
            "entry": "agent",
            "edges": {"agent": "__end__"},
        }
        with self.assertRaises(SpecError) as cm:
            build_graph(spec)
        self.assertIn("tool_mode", str(cm.exception))

    def test_spec_layout_persists_into_graph_snapshot_and_validates(self):
        spec = base_spec(_layout={"a": [120, 240], "deleted_node": [999, 999], "__end__": [480, 240]})
        snap = build_graph(spec).compile().graph.snapshot()
        self.assertEqual(snap.get("layout"), {"a": [120.0, 240.0], "__end__": [480.0, 240.0]})

        # Specs without _layout omit the layout key to preserve exact snapshot stability
        plain_snap = build_graph(base_spec()).compile().graph.snapshot()
        self.assertNotIn("layout", plain_snap)

        # Malformed _layout fails loudly
        with self.assertRaises(SpecError) as cm:
            build_graph(base_spec(_layout=["not", "a", "dict"]))
        self.assertIn("_layout", str(cm.exception))


class TestSpecErrors(unittest.TestCase):
    def assertSpecError(self, spec, fragment):
        with self.assertRaises(SpecError) as cm:
            build_graph(spec)
        self.assertIn(fragment, str(cm.exception))

    def test_bad_json_path_is_reported(self):
        with TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.json")
            with open(path, "w") as fh:
                fh.write("{not json")
            with self.assertRaises(SpecError) as cm:
                load_spec(path)
            self.assertIn("line 1", str(cm.exception))

    def test_unknown_node_type(self):
        self.assertSpecError(base_spec(nodes={"a": {"type": "magic"}}),
                             "nodes.a.type")

    def test_unknown_reducer(self):
        self.assertSpecError(
            base_spec(state={"x": ["str", "shout"]}), "reducer")

    def test_unknown_type(self):
        self.assertSpecError(base_spec(state={"x": "tensor"}), "state.x")

    def test_conditional_edge_target_must_be_declared(self):
        self.assertSpecError(
            base_spec(edges={"a": {"condition": "always",
                                   "then": {"tools": "ghost"}}}),
            "edges.a.then.tools")

    def test_router_returning_undeclared_key_fails_loudly(self):
        # A condition (python) returning a key outside the declared mapping
        # must fail at routing time with a message naming both sides.

        from lens_harness.runtime import RunConfig, Runtime
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink

        mod = os.path.join(mkdtemp(), "badcond.py")
        with open(mod, "w") as fh:
            fh.write("def route(state):\n    return 'nowhere'\n")
        sys.path.insert(0, os.path.dirname(mod))
        try:
            spec = base_spec(
                edges={"a": {"condition": "python:badcond:route",
                             "then": {"end": "__end__"}}},
            )
            rt = Runtime(build_graph(spec).compile(),
                         CheckpointStore(mkdtemp()), ListSink())
            with self.assertRaises(SpecError) as cm:
                rt.invoke({"x": ""}, RunConfig(thread_id="t"))
            self.assertIn("'nowhere'", str(cm.exception))
        finally:
            sys.path.pop(0)
            sys.modules.pop("badcond", None)

    def test_unknown_builtin_tool(self):
        self.assertSpecError(
            base_spec(tools={"c": "builtin:nope"}), "tools.c")

    def test_python_ref_must_resolve(self):
        self.assertSpecError(
            base_spec(nodes={"a": {"type": "python", "fn": "nope:missing"}}),
            "nodes.a.fn")

    def test_interrupt_requires_resume_into(self):
        self.assertSpecError(
            base_spec(nodes={"a": {"type": "interrupt"}}), "resume_into")


class TestCliEntry(unittest.TestCase):
    def test_run_spec_writes_a_trace(self):
        with TemporaryDirectory() as tmp:
            spec_path = os.path.join(tmp, "spec.json")
            with open(spec_path, "w") as fh:
                json.dump(base_spec(), fh)
            trace_dir = os.path.join(tmp, "traces")
            events = run_spec(spec_path, {"x": "cli"}, trace_dir=trace_dir)
            kinds = [e.kind for e in events]
            self.assertIn("run_start", kinds)
            self.assertIn("run_end", kinds)
            traces = os.listdir(trace_dir)
            self.assertTrue(any(t.endswith(".jsonl") for t in traces))


    def test_memory_node_persists_across_runs(self):
        """memory node: run 1 writes a var, run 2 reads it back — the value
        survives the run boundary (Dify conversation variables). Errors for
        undeclared channels and missing read/write raise SpecError."""
        with TemporaryDirectory() as tmp:
            os.environ["LENS_VARS_PATH"] = os.path.join(tmp, "vars.json")
            spec = {
                "name": "memo", "state": {"x": "str", "memo": "str"},
                "nodes": {
                    "recall": {"type": "memory", "read": {"memo": "last_x"}},
                    "stamp": {"type": "transform", "set": {"x": "run"}},
                    "save": {"type": "memory", "write": {"last_x": "x",
                             "greeting": "hello {x}"}},
                },
                "entry": "recall",
                "edges": {"recall": "stamp", "stamp": "save", "save": "__end__"},
            }
            rt = build_graph(spec).compile()
            from lens_harness.checkpoint import CheckpointStore
            from lens_harness.events import ListSink
            from lens_harness.runtime import Runtime, RunConfig
            store = CheckpointStore(tmp)
            rt1 = Runtime(rt, store, ListSink())
            res1 = rt1.invoke({"x": "first"}, RunConfig(thread_id="t1"))
            self.assertEqual(res1.state["memo"], "")
            # second run: the read node pulls last_x + greeting written by run 1
            rt2 = Runtime(rt, store, ListSink())
            res2 = rt2.invoke({"x": "second"}, RunConfig(thread_id="t2"))
            self.assertEqual(res2.state["memo"], "run")
            # authoring mistakes fail loudly
            with self.assertRaises(SpecError):
                build_graph({"name": "b", "state": {"x": "str"},
                             "nodes": {"m": {"type": "memory", "read": {"nope": "v"}}},
                             "entry": "m", "edges": {"m": "__end__"}})
            with self.assertRaises(SpecError):
                build_graph({"name": "c", "state": {"x": "str"},
                             "nodes": {"m": {"type": "memory"}},
                             "entry": "m", "edges": {"m": "__end__"}})
        os.environ.pop("LENS_VARS_PATH", None)

    def test_multi_out_edges(self):
        spec = {
            "name": "fan-out", "state": {"x": "str"},
            "nodes": {
                "a": {"type": "transform", "set": {"x": "a"}},
                "b": {"type": "transform", "set": {"x": "b {x}"}},
                "c": {"type": "transform", "set": {"x": "c {x}"}},
            },
            "entry": "a",
            "edges": {"a": ["b", "c"], "b": "__end__", "c": "__end__"},
        }
        graph = build_graph(spec)  # must not raise
        self.assertTrue(graph.nodes)


class TestToolProtocol(unittest.TestCase):
    """Text protocol: one TOOL per line, multiple per reply, FINAL deferred."""

    def _run(self, replies, tools, *, tool_mode="text", max_steps=4, question="q",
             failure_budget=None):
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink
        from lens_harness.runtime import RunConfig, Runtime

        agent_cfg = {"type": "llm", "tool_mode": tool_mode, "max_steps": max_steps}
        if failure_budget is not None:
            agent_cfg["failure_budget"] = failure_budget
        spec = {
            "name": "proto",
            "state": {
                "question": "str",
                "messages": ["list[dict]", "add"],
                "tools_used": ["list[str]", "add_unique"],
                "answer": "str",
                "steps": ["int", "overwrite"],
            },
            "llm": {"replies": list(replies)},
            "tools": tools,
            "nodes": {
                "agent": agent_cfg,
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

    def test_parse_tool_calls_is_line_oriented(self):
        from lens_harness.tool_protocol import parse_final, parse_tool_calls

        text = (
            "Let me compute both.\n"
            "TOOL: calculator | 17*23\n"
            "TOOL: word_count | the quick brown fox jumps\n"
            "FINAL: 17*23 is 391, and the sentence has 5 words."
        )
        self.assertEqual(
            parse_tool_calls(text),
            [("calculator", "17*23"), ("word_count", "the quick brown fox jumps")],
        )
        self.assertEqual(parse_final(text), "17*23 is 391, and the sentence has 5 words.")
        # A tool name with -/. and an optional argument
        self.assertEqual(parse_tool_calls("TOOL: web-search | a b c\nTOOL: ping"),
                         [("web-search", "a b c"), ("ping", "")])
        self.assertIsNone(parse_final("no final here"))
        self.assertEqual(parse_final("FINAL: one\nFINAL: two"), "two")

    def test_single_tool_still_works(self):
        res, _ = self._run(["TOOL: calculator | 2+3", "FINAL: five"],
                           {"calculator": "builtin:calculator"})
        self.assertEqual(res.state["answer"], "five")
        self.assertEqual(res.state["tools_used"], ["calculator"])

    def test_multiple_tools_in_one_reply_run_in_order(self):
        res, sink = self._run(
            ["TOOL: calculator | 17*23\nTOOL: word_count | the quick brown fox jumps\n"
             "FINAL: 17*23 is 391, and the sentence has 5 words."],
            {"calculator": "builtin:calculator", "word_count": "builtin:word_count"},
        )
        self.assertEqual(res.state["answer"], "17*23 is 391, and the sentence has 5 words.")
        self.assertEqual(res.state["tools_used"], ["calculator", "word_count"])
        tool_msgs = [m for m in res.state["messages"] if m.get("role") == "tool"]
        self.assertEqual([m["result"] for m in tool_msgs], ["391", "5"])
        # the argument of the first call is only its own line
        self.assertEqual(tool_msgs[0]["arg"], "17*23")
        self.assertEqual(tool_msgs[1]["arg"], "the quick brown fox jumps")

    def test_final_only_reply_sets_answer(self):
        res, _ = self._run(["FINAL: hello"], {"calculator": "builtin:calculator"})
        self.assertEqual(res.status, "complete")
        self.assertEqual(res.state["answer"], "hello")
        self.assertEqual(res.supersteps, 1)

    def test_tool_and_final_defers_final_until_tools_succeed(self):
        res, sink = self._run(
            ["TOOL: calculator | 17*23\nFINAL: 391",
             "FINAL: 17*23 is 391."],
            {"calculator": "builtin:calculator"},
        )
        # first reply had TOOL + FINAL; the FINAL must not be adopted before
        # the tool ran. The second reply is a FINAL-only turn.
        self.assertEqual(res.state["answer"], "17*23 is 391.")
        self.assertEqual(res.state["tools_used"], ["calculator"])
        self.assertEqual(res.supersteps, 3)  # agent, tools, agent(final)

    def test_tool_and_final_with_failing_tool_does_not_adopt_final(self):
        # A reply that calls an unknown tool: the tool errors, FINAL is ignored,
        # and the error is reported in the trace (not fatal).
        res2, sink2 = self._run(
            ["TOOL: nope | x\nFINAL: should not be adopted"],
            {"calculator": "builtin:calculator"},
        )
        self.assertNotEqual(res2.state["answer"], "should not be adopted")
        self.assertTrue(any(e.kind == "error_reported" for e in sink2.events))

    def test_failing_tool_does_not_loop_to_max_steps(self):
        res, sink = self._run(
            ["TOOL: nope | x"] * 5,
            {"calculator": "builtin:calculator"},
            max_steps=10,
        )
        # first round executes, second identical round ends the loop
        self.assertEqual(res.status, "incomplete")
        self.assertLess(res.state["steps"], 10)
        self.assertEqual(res.supersteps, 3)  # agent, tools, agent(end)
        self.assertEqual(res.state["stop_reason"], "repeated_tool_call")
        self.assertTrue(any(e.kind == "error_reported" for e in sink.events))

    def _stop_reason_in_trace(self, sink):
        ends = [e for e in sink.events if e.kind == "run_end"]
        self.assertEqual(len(ends), 1)
        self.assertIn("stop_reason", ends[0].data)
        self.assertIn("stop_reason", ends[0].data["final_state"])
        return ends[0].data["stop_reason"]

    def test_same_arg_repeated_failure_stops_early(self):
        res, sink = self._run(
            ["TOOL: calculator | not-a-number"] * 5,
            {"calculator": "builtin:calculator"},
            max_steps=10,
        )
        self.assertEqual(res.status, "incomplete")
        self.assertLess(res.supersteps, 10)
        self.assertEqual(res.state["stop_reason"], "repeated_tool_call")
        self.assertEqual(self._stop_reason_in_trace(sink), "repeated_tool_call")

    def test_consecutive_different_arg_failures_hit_failure_budget(self):
        # Same tool, different arguments: never an identical repeat and not a
        # call cycle, so only the consecutive-failure budget can stop it.
        res, sink = self._run(
            ["TOOL: calculator | bad1", "TOOL: calculator | bad2",
             "TOOL: calculator | bad3", "TOOL: calculator | bad4",
             "TOOL: calculator | bad5", "TOOL: calculator | bad6",
             "FINAL: never"],
            {"calculator": "builtin:calculator"},
            max_steps=10,
        )
        self.assertEqual(res.status, "incomplete")
        self.assertLess(res.state["steps"], 10)
        # default budget for max_steps=10 is max(2, 10 // 2) = 5: the first 5
        # failing rounds run, the next visit stops before calling the model.
        self.assertEqual(res.state["stop_reason"], "tool_failure_budget")
        self.assertEqual(res.state["steps"], 6)  # 5 tool rounds + 1 stop turn
        self.assertEqual(self._stop_reason_in_trace(sink), "tool_failure_budget")
        # the answer channel already held the last tool error; a forced stop
        # keeps it (same rule as max_steps) and appends the FINAL message.
        self.assertEqual(res.state["answer"], "error: only arithmetic is supported")
        self.assertEqual(res.state["messages"][-1]["content"],
                         "FINAL: error: only arithmetic is supported")

    def test_failure_budget_is_configurable(self):
        res, sink = self._run(
            ["TOOL: calculator | bad1", "TOOL: calculator | bad2",
             "TOOL: calculator | bad3", "FINAL: never"],
            {"calculator": "builtin:calculator"},
            max_steps=10, failure_budget=1,
        )
        self.assertEqual(res.state["stop_reason"], "tool_failure_budget")
        self.assertEqual(res.state["steps"], 2)  # 1 failed round + 1 stop turn
        self.assertLess(res.supersteps, 6)

    def test_success_resets_consecutive_failure_count(self):
        # fail, success, fail, fail with budget 2: the success resets the
        # counter, so two later failures (not three) trigger the stop.
        res, sink = self._run(
            ["TOOL: calculator | bad1", "TOOL: calculator | 1+1",
             "TOOL: calculator | bad2", "TOOL: calculator | bad3",
             "FINAL: never"],
            {"calculator": "builtin:calculator"},
            max_steps=10, failure_budget=2,
        )
        # A forced stop is not a success: the run reports incomplete.
        self.assertEqual(res.status, "incomplete")
        self.assertEqual(res.state["stop_reason"], "tool_failure_budget")
        self.assertEqual(res.state["steps"], 5)  # 4 tool rounds + stop turn
        results = [m["result"] for m in res.state["messages"] if m.get("role") == "tool"]
        self.assertEqual(len(results), 4)
        self.assertEqual(results[1], "2")

    def test_failure_then_success_then_final_completes_normally(self):
        # One failed call, one successful call, then a normal answer: the
        # budget must not kill the task for the earlier failure.
        res, sink = self._run(
            ["TOOL: calculator | bad1", "TOOL: calculator | 2+3",
             "FINAL: five"],
            {"calculator": "builtin:calculator"},
            max_steps=10, failure_budget=2,
        )
        self.assertEqual(res.status, "complete")
        self.assertEqual(res.state["answer"], "five")
        self.assertEqual(res.state["stop_reason"], "final_answer")
        self.assertEqual(res.supersteps, 5)  # agent, tools, agent, tools, agent
        self.assertEqual(self._stop_reason_in_trace(sink), "final_answer")

    def test_alternating_failing_tools_with_new_args_stop_early(self):
        # The calculator fails and word_count stays at 1 despite fresh args:
        # neither tool makes observable progress across the repeated block.
        res, sink = self._run(
            ["TOOL: calculator | bad1", "TOOL: word_count | x",
             "TOOL: calculator | bad2", "TOOL: word_count | y",
             "FINAL: never"],
            {"calculator": "builtin:calculator", "word_count": "builtin:word_count"},
            max_steps=10,
        )
        self.assertEqual(res.status, "incomplete")
        self.assertEqual(res.state["stop_reason"], "tool_call_cycle")
        self.assertLess(res.supersteps, 10)
        self.assertEqual(self._stop_reason_in_trace(sink), "tool_call_cycle")

    def test_alternating_tool_cycle_stops_early(self):
        # A -> B -> A -> B repeats the exact signatures, not just tool names.
        res, sink = self._run(
            ["TOOL: calculator | 1+1", "TOOL: word_count | a b",
             "TOOL: calculator | 1+1", "TOOL: word_count | a b",
             "FINAL: never"],
            {"calculator": "builtin:calculator", "word_count": "builtin:word_count"},
            max_steps=10,
        )
        self.assertEqual(res.status, "incomplete")
        self.assertEqual(res.state["stop_reason"], "tool_call_cycle")
        self.assertLess(res.supersteps, 10)
        self.assertEqual(self._stop_reason_in_trace(sink), "tool_call_cycle")
        # the last tool result is already in the answer channel, so the forced
        # stop keeps it (like max_steps does) instead of overwriting it.
        self.assertEqual(res.state["answer"], "2")
        self.assertEqual(res.state["messages"][-1]["content"], "FINAL: 2")

    def test_alternating_tools_with_new_args_and_progress_complete(self):
        for mode in ("text", "native"):
            with self.subTest(tool_mode=mode):
                res, sink = self._run(
                    ["TOOL: calculator | 1+1", "TOOL: word_count | a b",
                     "TOOL: calculator | 2+2", "TOOL: word_count | c d e",
                     "FINAL: four and three"],
                    {"calculator": "builtin:calculator", "word_count": "builtin:word_count"},
                    max_steps=10, tool_mode=mode,
                )
                self.assertEqual(res.status, "complete")
                self.assertEqual(res.state["stop_reason"], "final_answer")
                self.assertEqual(res.state["answer"], "four and three")
                self.assertEqual(self._stop_reason_in_trace(sink), "final_answer")
                results = [m["result"] for m in res.state["messages"] if m.get("role") == "tool"]
                self.assertEqual(results, ["2", "2", "4", "3"])
                if mode == "native":
                    self.assertTrue(res.state["messages"][0].get("tool_calls"))

    def test_alternating_new_args_without_result_progress_still_cycle(self):
        res, sink = self._run(
            ["TOOL: calculator | 1+1", "TOOL: word_count | a b",
             "TOOL: calculator | 3-1", "TOOL: word_count | c d",
             "FINAL: never"],
            {"calculator": "builtin:calculator", "word_count": "builtin:word_count"},
            max_steps=10,
        )
        self.assertEqual(res.status, "incomplete")
        self.assertEqual(res.state["stop_reason"], "tool_call_cycle")
        self.assertEqual(self._stop_reason_in_trace(sink), "tool_call_cycle")
        self.assertEqual(res.state["steps"], 5)

    def test_alternating_progress_is_still_bounded_by_max_steps(self):
        res, sink = self._run(
            ["TOOL: calculator | 1+1", "TOOL: word_count | a b",
             "TOOL: calculator | 2+2", "TOOL: word_count | c d e",
             "FINAL: never"],
            {"calculator": "builtin:calculator", "word_count": "builtin:word_count"},
            max_steps=4,
        )
        self.assertEqual(res.status, "incomplete")
        self.assertEqual(res.state["stop_reason"], "max_steps")
        self.assertEqual(self._stop_reason_in_trace(sink), "max_steps")
        self.assertEqual(res.state["steps"], 5)

    def test_cycle_same_signatures_cannot_use_changed_results_to_bypass(self):
        from lens_harness.dsl import _tool_call_cycle

        messages = [
            {"role": "tool", "name": name, "arg": "same", "result": result}
            for name, result in [("a", "1"), ("b", "2"), ("a", "3"), ("b", "4")]
        ]
        self.assertEqual(_tool_call_cycle(messages), 2)

    def test_cycle_changing_error_strings_are_not_progress(self):
        from lens_harness.dsl import _tool_call_cycle

        messages = [
            {"role": "tool", "name": name, "arg": str(i), "result": "error: " + str(i)}
            for i, name in enumerate(["a", "b", "a", "b"])
        ]
        self.assertEqual(_tool_call_cycle(messages), 2)

    def test_cycle_empty_successful_results_are_not_progress(self):
        from lens_harness.dsl import _tool_call_cycle

        messages = [
            {"role": "tool", "name": name, "arg": str(i), "result": result}
            for i, (name, result) in enumerate(
                [("a", "1"), ("b", "2"), ("a", " "), ("b", "")])
        ]
        self.assertEqual(_tool_call_cycle(messages), 2)

    def test_three_step_cycle_is_detected(self):
        # Repeated signature blocks of period 3 are also cycles.
        tools = {"calculator": "builtin:calculator",
                 "word_count": "builtin:word_count"}
        res, _ = self._run(
            ["TOOL: calculator | 1+1", "TOOL: word_count | a",
             "TOOL: calculator | 2+2", "TOOL: calculator | 1+1",
             "TOOL: word_count | a", "TOOL: calculator | 2+2",
             "FINAL: never"],
            tools, max_steps=12,
        )
        self.assertEqual(res.state["stop_reason"], "tool_call_cycle")

    def test_single_tool_with_new_args_is_not_a_cycle(self):
        # One tool used repeatedly with fresh arguments is normal work; only
        # max_steps may end it, never the cycle detector.
        res, _ = self._run(
            ["TOOL: calculator | 1+1", "TOOL: calculator | 2+2",
             "TOOL: calculator | 3+3", "FINAL: never"],
            {"calculator": "builtin:calculator"},
            max_steps=3,
        )
        self.assertEqual(res.status, "incomplete")
        self.assertEqual(res.state["stop_reason"], "max_steps")
        self.assertEqual(res.state["steps"], 4)

    def test_max_steps_is_distinguishable_from_no_progress(self):
        res, sink = self._run(
            ["TOOL: calculator | 1+1", "TOOL: calculator | 2+2",
             "TOOL: calculator | 3+3", "FINAL: never"],
            {"calculator": "builtin:calculator"},
            max_steps=3,
        )
        self.assertEqual(res.state["stop_reason"], "max_steps")
        self.assertEqual(self._stop_reason_in_trace(sink), "max_steps")
        self.assertLessEqual(res.state["steps"], 4)

    def test_final_only_sets_final_answer_reason(self):
        res, sink = self._run(["FINAL: done"], {"calculator": "builtin:calculator"})
        self.assertEqual(res.state["stop_reason"], "final_answer")
        self.assertEqual(self._stop_reason_in_trace(sink), "final_answer")

    def test_failure_budget_must_be_positive_integer(self):
        with self.assertRaises(SpecError):
            self._run(["FINAL: x"], {"calculator": "builtin:calculator"},
                      failure_budget=0)

    def test_calc_agent_spec_end_to_end(self):
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink
        from lens_harness.runtime import RunConfig, Runtime

        with TemporaryDirectory() as tmp:
            spec_path = os.path.join(tmp, "calc.json")
            with open(os.path.join(os.path.dirname(__file__), "..",
                                   "examples", "calc-agent.json"), encoding="utf-8") as src:
                calc = json.load(src)
            with open(spec_path, "w", encoding="utf-8") as fh:
                json.dump(calc, fh)
            spec = load_spec(spec_path)
            sink = ListSink()
            rt = Runtime(build_graph(spec).compile(), CheckpointStore(tmp), sink)
            res = rt.invoke({"question": "17*23 and word count", "messages": [],
                             "answer": "", "steps": 0, "tools_used": []},
                            RunConfig(thread_id="t"))
        self.assertEqual(res.status, "complete")
        self.assertEqual(res.state["answer"], "17*23 is 391, and the sentence has 5 words.")
        self.assertEqual(res.state["tools_used"], ["calculator", "word_count"])
        results = {m["name"]: m["result"] for m in res.state["messages"]
                   if m.get("role") == "tool"}
        self.assertEqual(results, {"calculator": "391", "word_count": "5"})

    def test_native_multiple_tool_calls_in_one_reply(self):
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink
        from lens_harness.runtime import RunConfig, Runtime

        spec = {
            "name": "native-multi",
            "state": {
                "question": "str",
                "messages": ["list[dict]", "add"],
                "tools_used": ["list[str]", "add_unique"],
                "answer": "str",
                "steps": ["int", "overwrite"],
            },
            "llm": {"replies": ["TOOL: calculator | 17*23\nTOOL: word_count | a b c",
                                "FINAL: 391 and 3"]},
            "tools": {"calculator": "builtin:calculator", "word_count": "builtin:word_count"},
            "nodes": {
                "agent": {"type": "llm", "tool_mode": "native", "max_steps": 4},
                "tools": {"type": "tool_loop"},
            },
            "entry": "agent",
            "edges": {
                "agent": {"condition": "tool_call",
                          "then": {"tools": "tools", "end": "__end__"}},
                "tools": "agent",
            },
        }
        with TemporaryDirectory() as tmp:
            rt = Runtime(build_graph(spec).compile(), CheckpointStore(tmp), ListSink())
            res = rt.invoke({"question": "q", "messages": [], "answer": "",
                             "steps": 0, "tools_used": []}, RunConfig(thread_id="t"))
        self.assertEqual(res.state["answer"], "391 and 3")
        self.assertEqual(res.state["tools_used"], ["calculator", "word_count"])
        asst = [m for m in res.state["messages"] if m.get("role") == "assistant"]
        self.assertEqual(len(asst[0].get("tool_calls") or []), 2)
        tool_msgs = [m for m in res.state["messages"] if m.get("role") == "tool"]
        self.assertEqual([m["result"] for m in tool_msgs], ["391", "3"])


class TestLlmNodeIsolation(unittest.TestCase):
    """single_turn / isolate nodes see their own prompt, not the public chat.

    A single-purpose model call (a critic, a rewriter, a summarizer) must not
    receive every earlier llm node's system prompt through the shared
    ``messages`` channel: the Lens shows what the model was sent, and those
    prompts would leak into the audit view (and confuse the model).
    """

    def _run(self, spec, inputs, llm):
        from lens_harness.runtime import RunConfig, Runtime
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink

        with TemporaryDirectory() as tmp:
            rt = Runtime(build_graph(spec, llm=llm).compile(),
                         CheckpointStore(tmp), ListSink())
            return rt.invoke(inputs, RunConfig(thread_id="t"))

    def test_single_turn_node_sends_only_its_context_and_system(self):
        from lens_harness.llm import LLMResponse

        seen: list[list[tuple[str, str]]] = []

        class SpyLLM:
            def complete(self, messages, *, on_token=None, tools=None):
                seen.append([(m.role, m.content) for m in messages])
                return LLMResponse(text="ok", model="mock", mocked=True)

        spec = {
            "name": "single",
            "state": {"draft": "str", "notes": "str", "messages": ["list[dict]", "add"],
                      "steps": "int", "answer": "str"},
            "nodes": {
                "critic": {
                    "type": "llm",
                    "system": "你是评审员。",
                    "context": "当前初稿：\n{draft}",
                    "answer_channel": "notes",
                    # no tool_loop consumer -> single_turn is implied
                },
            },
            "entry": "critic",
            "edges": {"critic": "__end__"},
        }
        res = self._run(spec, {"draft": "初稿", "messages": [
            {"role": "assistant", "content": "上一位写手的秘密提示词", "node": "writer"}],
            "steps": 0, "notes": "", "answer": ""}, SpyLLM())
        self.assertEqual(res.status, "complete", res.error)
        self.assertEqual([r for r, _ in seen[0]], ["system", "user"])
        self.assertIn("你是评审员", seen[0][0][1])
        self.assertIn("当前初稿", seen[0][1][1])
        self.assertNotIn("秘密提示词", " ".join(c for _, c in seen[0]))

    def test_shared_node_keeps_public_transcript_and_adds_context(self):
        from lens_harness.llm import LLMResponse

        seen: list[list[tuple[str, str]]] = []

        class SpyLLM:
            def complete(self, messages, *, on_token=None, tools=None):
                seen.append([(m.role, m.content) for m in messages])
                return LLMResponse(text="ok", model="mock", mocked=True)

        spec = {
            "name": "debate-one-speaker",
            "state": {"messages": ["list[dict]", "add"], "steps": "int",
                      "answer": "str"},
            "nodes": {
                "speaker": {
                    "type": "llm",
                    "system": "你是辩手。",
                    "context": "辩题：{answer}",
                    # a multi-agent speaker shares the public transcript
                    "isolate": False,
                },
            },
            "entry": "speaker",
            "edges": {"speaker": "__end__"},
        }
        res = self._run(spec, {"messages": [
            {"role": "user", "content": "上一轮发言"}], "steps": 0,
            "answer": "远程办公"}, SpyLLM())
        self.assertEqual(res.status, "complete", res.error)
        roles = [r for r, _ in seen[0]]
        self.assertEqual(roles[0], "system")
        self.assertIn("上一轮发言", " ".join(c for _, c in seen[0]))
        self.assertIn("远程办公", seen[0][-1][1])
class TestLlmNodeMaxTokens(unittest.TestCase):
    """max_tokens: a HARD output cap on an llm node.

    A prompt saying "80 字以内" is advice a chatty model ignores (a debate
    round really produced 1700-4500 completion tokens). The node config must
    carry a real cap that is passed to llm.complete and recorded in
    llm_meta — and it must not crash a test stand-in whose complete() has no
    max_tokens kwarg.
    """

    def _spec(self, **node_over):
        node = {"type": "llm", "single_turn": True}
        node.update(node_over)
        return {
            "name": "cap",
            "state": {"messages": ["list[dict]", "add"], "steps": "int",
                      "answer": "str"},
            "nodes": {"a": node},
            "entry": "a",
            "edges": {"a": "__end__"},
        }

    def _run(self, spec, llm):
        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink
        from lens_harness.runtime import RunConfig, Runtime

        with TemporaryDirectory() as tmp:
            sink = ListSink()
            rt = Runtime(build_graph(spec, llm=llm).compile(),
                         CheckpointStore(tmp), sink)
            res = rt.invoke({"messages": [], "steps": 0, "answer": ""},
                            RunConfig(thread_id="t"))
        return res, sink

    def test_max_tokens_is_passed_to_complete_and_recorded(self):
        from lens_harness.llm import LLMResponse

        got = {}

        class SpyLLM:
            def complete(self, messages, *, on_token=None, tools=None,
                         max_tokens=None):
                got["max_tokens"] = max_tokens
                return LLMResponse(text="ok", model="mock", mocked=True)

        res, sink = self._run(self._spec(max_tokens=200), SpyLLM())
        self.assertEqual(res.status, "complete", res.error)
        self.assertEqual(got.get("max_tokens"), 200)
        llm_ends = [e.data["llm_meta"] for e in sink.events
                    if e.kind == "node_end" and "llm_meta" in e.data]
        self.assertEqual(llm_ends[0].get("max_tokens"), 200)

    def test_no_max_tokens_means_no_kwarg(self):
        """None = the provider default: an uncapped node sends no cap."""
        from lens_harness.llm import LLMResponse

        got = {}

        class SpyLLM:
            def complete(self, messages, *, on_token=None, tools=None,
                         max_tokens=None):
                got["max_tokens"] = max_tokens
                return LLMResponse(text="ok", model="mock", mocked=True)

        res, sink = self._run(self._spec(), SpyLLM())
        self.assertEqual(res.status, "complete", res.error)
        self.assertIsNone(got.get("max_tokens"))
        llm_ends = [e.data["llm_meta"] for e in sink.events
                    if e.kind == "node_end" and "llm_meta" in e.data]
        self.assertNotIn("max_tokens", llm_ends[0])

    def test_a_stand_in_without_the_kwarg_still_works(self):
        """CountingLLM-shaped double: complete(...) without max_tokens must
        not TypeError when the node sets a cap (signature-gated like tools)."""
        from lens_harness.llm import LLMResponse

        class NoKwargLLM:
            def complete(self, messages, *, on_token=None, tools=None):
                return LLMResponse(text="ok", model="mock", mocked=True)

        res, _ = self._run(self._spec(max_tokens=50), NoKwargLLM())
        self.assertEqual(res.status, "complete", res.error)
        self.assertEqual(res.state["answer"], "ok")

    def test_invalid_max_tokens_is_a_spec_error(self):
        for bad in (0, -1, 1.5, "200", True):
            with self.assertRaises(SpecError) as cm:
                build_graph(self._spec(max_tokens=bad))
            self.assertIn("max_tokens", str(cm.exception))
            self.assertIn("positive integer", str(cm.exception))

    def test_debate_template_speaker_carries_a_hard_cap(self):
        from lens_harness.llm import LLMResponse
        from lens_harness.runs import apply_llm_mode
        from lens_harness.studio_templates import TEMPLATES

        spec = apply_llm_mode(dict(TEMPLATES["debate"]), provider="openai",
                              key=None, real_llm=True)
        self.assertEqual(spec["nodes"]["speaker"].get("max_tokens"), 700)
        self.assertEqual(spec["nodes"]["summary"].get("max_tokens"), 500)

        seen_caps = []

        class CapSpyLLM:
            def complete(self, messages, *, on_token=None, tools=None,
                         max_tokens=None):
                seen_caps.append(max_tokens)
                return LLMResponse(text="reply", model="mock", mocked=True)

        from lens_harness.checkpoint import CheckpointStore
        from lens_harness.events import ListSink
        from lens_harness.runtime import RunConfig, Runtime

        with TemporaryDirectory() as tmp:
            rt = Runtime(build_graph(spec, llm=CapSpyLLM()).compile(),
                         CheckpointStore(tmp), ListSink())
            res = rt.invoke({"question": "远程办公", "messages": [],
                             "steps": 0}, RunConfig(thread_id="t"))
        self.assertEqual(res.status, "complete", res.error)
        # 8 speeches + 1 summary; every speaker call is capped.
        self.assertEqual(seen_caps, [700] * 8 + [500])


if __name__ == "__main__":
    unittest.main(verbosity=2)
