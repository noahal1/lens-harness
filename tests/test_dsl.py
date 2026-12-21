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
        self.assertEqual(res.state["answer"], "5")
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
