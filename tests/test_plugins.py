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


if __name__ == "__main__":
    unittest.main()
