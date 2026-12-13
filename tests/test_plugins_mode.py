"""DSH-style plugin mode: injects, hooks, persistence, unload reversibility."""
import json
import os
import unittest

from lens_harness.plugins import PluginError, PluginRegistry
from tests._scratch import mkdtemp


def _write_plugin(d: str, manifest: dict, files: dict | None = None) -> None:
    pdir = os.path.join(d, manifest["name"])
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, "plugin.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh)
    for fname, body in (files or {}).items():
        with open(os.path.join(pdir, fname), "w", encoding="utf-8") as fh:
            fh.write(body)


class PluginModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = mkdtemp()
        self.reg = PluginRegistry(state_path=os.path.join(self.tmp, "state.json"))

    def test_inject_missing_dep_fails_loudly(self):
        _write_plugin(self.tmp, {
            "name": "needy", "kind": "capability", "version": "1.0.0",
            "inject": ["nonexistent_tool"],
        })
        loaded = self.reg.scan(extra_dirs=[self.tmp])
        self.assertNotIn("needy", loaded)
        self.assertTrue(any("needy" in e for e in self.reg.load_errors()))

    def test_inject_resolves_when_dep_loaded(self):
        _write_plugin(self.tmp, {
            "name": "provider", "kind": "capability", "version": "1.0.0",
            "tools": {"dep_tool": "python:impl.py:tool_fn"},
        }, {"impl.py": "def tool_fn(q):\n    return 'dep'\n"})
        _write_plugin(self.tmp, {
            "name": "consumer", "kind": "capability", "version": "1.0.0",
            "inject": ["dep_tool"],
        })
        loaded = self.reg.scan(extra_dirs=[self.tmp])
        self.assertIn("provider", loaded)
        self.assertIn("consumer", loaded)
        self.assertEqual(self.reg.load_errors(), [])

    def test_hooks_dispatch_in_order_and_patch(self):
        _write_plugin(self.tmp, {
            "name": "h1", "kind": "capability", "version": "1.0.0",
            "hooks": {"pre_run": "python:h.py:pre"},
        }, {"h.py": "def pre(payload):\n    payload['seen'] = payload.get('seen', 0) + 1\n    return payload\n"})
        _write_plugin(self.tmp, {
            "name": "h2", "kind": "capability", "version": "1.0.0",
            "hooks": {"pre_run": "python:h.py:pre"},
        }, {"h.py": "def pre(payload):\n    payload['seen'] = payload.get('seen', 0) + 1\n    return payload\n"})
        self.reg.scan(extra_dirs=[self.tmp])
        out = self.reg.dispatch_hook("pre_run", {})
        self.assertEqual(out["seen"], 2)

    def test_toggle_off_unloads_registrations_and_persists(self):
        _write_plugin(self.tmp, {
            "name": "toggler", "kind": "capability", "version": "1.0.0",
            "tools": {"t_tool": "python:impl.py:tool_fn"},
        }, {"impl.py": "def tool_fn(q):\n    return 'x'\n"})
        self.reg.scan(extra_dirs=[self.tmp])
        self.assertIn("t_tool", self.reg.tools())
        self.reg.set_enabled("toggler", False)
        self.assertNotIn("t_tool", self.reg.tools())
        self.assertFalse(self.reg.plugins["toggler"].enabled)
        # state file written and re-read by a fresh registry
        with open(self.reg._state_path, encoding="utf-8") as fh:
            self.assertFalse(json.load(fh)["toggler"])
        reg2 = PluginRegistry(state_path=self.reg._state_path)
        reg2.scan(extra_dirs=[self.tmp])
        self.assertFalse(reg2.plugins["toggler"].enabled)
        self.assertNotIn("t_tool", reg2.tools())

    def test_toggle_back_on_reactivates(self):
        _write_plugin(self.tmp, {
            "name": "re_on", "kind": "capability", "version": "1.0.0",
            "tools": {"re_tool": "python:impl.py:tool_fn"},
        }, {"impl.py": "def tool_fn(q):\n    return 'y'\n"})
        self.reg.scan(extra_dirs=[self.tmp])
        self.reg.set_enabled("re_on", False)
        self.reg.set_enabled("re_on", True)
        self.assertIn("re_tool", self.reg.tools())


if __name__ == "__main__":
    unittest.main()
