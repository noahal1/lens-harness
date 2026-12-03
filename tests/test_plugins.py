import json, os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lens_harness.plugins import PluginRegistry


class TestPlugins(unittest.TestCase):
    def _registry_with(self, tmp, manifest, py=None):
        os.makedirs(tmp, exist_ok=True)
        pdir = os.path.join(tmp, "demo")
        os.makedirs(pdir, exist_ok=True)
        with open(os.path.join(pdir, "plugin.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh)
        if py:
            with open(os.path.join(pdir, "code.py"), "w", encoding="utf-8") as fh:
                fh.write(py)
        reg = PluginRegistry()
        reg.scan(extra_dirs=[tmp])
        return reg

    def test_capability_tool_registered_and_toggleable(self):
        import uuid; tmp = os.path.join(os.environ.get("TMPDIR", "/tmp"), "plug-t1-" + uuid.uuid4().hex[:8])
        reg = self._registry_with(tmp, {
            "name": "demo", "kind": "capability",
            "tools": {"echo": "python:code.py:echo"},
        }, py="def echo(x):\n    return x\n")
        self.assertIn("echo", reg.tools())
        reg.set_enabled("demo", False)
        self.assertNotIn("echo", reg.tools())
        reg.set_enabled("demo", True)
        self.assertIn("echo", reg.tools())

    def test_ui_widget_registered(self):
        import uuid; tmp = os.path.join(os.environ.get("TMPDIR", "/tmp"), "plug-t2-" + uuid.uuid4().hex[:8])
        reg = self._registry_with(tmp, {
            "name": "w", "kind": "ui",
            "ui": [{"slot": "sidebar", "html": "<b>x</b>"}],
        })
        mine = [w for w in reg.widgets() if w.get("plugin") == "w"]
        self.assertEqual(len(mine), 1)

    def test_builtin_tool_reachable_in_build(self):
        from lens_harness.dsl import build_graph
        import uuid; tmp = os.path.join(os.environ.get("TMPDIR", "/tmp"), "plug-t3-" + uuid.uuid4().hex[:8])
        self._registry_with(tmp, {
            "name": "demo2", "kind": "capability",
            "tools": {"shout": "python:code.py:shout"},
        }, py="def shout(x):\n    return x.upper()\n")
        spec = {"name": "g", "state": {"x": "str", "out": "str"},
                "nodes": {"t": {"type": "tool_loop", "tools": {"t1": "builtin:shout"}}},
                "entry": "t", "edges": {"t": "__end__"}}
        graph = build_graph(spec)  # must not raise unknown-builtin
        self.assertTrue(graph)



# ---------------------------------------------------------------- kg plugin --
import uuid


class KnowledgeGraphPluginTests(unittest.TestCase):
    """knowledge-graph plugin: tools + kg node type round-trip (§10 plugin types)."""

    def _kg_reg(self):
        import lens_harness.plugins as P
        os.environ["LENS_KG_PATH"] = os.path.join(
            os.environ.get("TMPDIR", "/tmp"), "kg-test-" + uuid.uuid4().hex[:8] + ".json")
        reg = P.registry()
        reg.scan()
        return reg

    def test_kg_tools_round_trip(self):
        reg = self._kg_reg()
        t = reg.tools()
        self.assertIn("kg_add", t)
        self.assertIn("learned", t["kg_add"]("北京 | 是 | 中国首都"))
        self.assertIn("北京 --[是]--> 中国首都", t["kg_query"]("北京"))
        # duplicate add is idempotent
        self.assertIn("already known", t["kg_add"]("北京 | 是 | 中国首都"))
        self.assertIn("forgot 1", t["kg_forget"]("北京 | 是 | 中国首都"))
        self.assertIn("nothing known", t["kg_query"]("北京"))

    def test_kg_node_type_compiles_and_queries(self):
        from lens_harness.dsl import run_spec
        self._kg_reg()
        reg = self._kg_reg()
        reg.tools()["kg_add"]("北京 | 是 | 中国首都")
        spec = {
            "name": "kg-node-test",
            "state": {"entity": "str", "facts": ["str", "overwrite"]},
            "nodes": {"recall": {"type": "kg", "op": "query",
                                 "entity": "{entity}", "into": "facts"}},
            "entry": "recall", "edges": {"recall": "__end__"},
        }
        import tempfile as tf
        p = tf.mktemp(suffix=".json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(spec, fh, ensure_ascii=False)
        ev = run_spec(p, {"entity": "北京"}, trace_dir=tf.mkdtemp())
        writes = [e.data["writes"] for e in ev if e.kind == "node_end"]
        self.assertTrue(any("北京 --[是]--> 中国首都" in w.get("facts", "")
                            for w in writes))

    def test_kg_node_add_writes_kg_last(self):
        from lens_harness.dsl import run_spec
        self._kg_reg()
        spec = {
            "name": "kg-add-test",
            "state": {"topic": "str", "kg_last": "str"},
            "nodes": {"learn": {"type": "kg", "op": "add",
                                "subj": "{topic}", "rel": "属于", "obj": "知识图谱"}},
            "entry": "learn", "edges": {"learn": "__end__"},
        }
        import tempfile as tf
        p = tf.mktemp(suffix=".json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(spec, fh, ensure_ascii=False)
        ev = run_spec(p, {"topic": "三元组"}, trace_dir=tf.mkdtemp())
        writes = [e.data["writes"] for e in ev if e.kind == "node_end"]
        self.assertIn("learned: 三元组 --[属于]--> 知识图谱", writes[-1]["kg_last"])

    def test_kg_node_bad_op_fails_loudly(self):
        from lens_harness.dsl import build_graph
        self._kg_reg()
        spec = {
            "name": "kg-bad", "state": {"x": "str"},
            "nodes": {"n": {"type": "kg", "op": "merge"}},
            "entry": "n", "edges": {"n": "__end__"},
        }
        import tempfile as tf
        p = tf.mktemp(suffix=".json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(spec, fh, ensure_ascii=False)
        with self.assertRaises(ValueError):
            build_graph(p)


if __name__ == "__main__":
    unittest.main()
