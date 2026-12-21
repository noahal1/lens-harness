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
        self.reg = PluginRegistry(
            state_path=os.path.join(self.tmp, "state.json"),
            config_path=os.path.join(self.tmp, "config.json"),
        )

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

    def test_entry_setup_context_and_lifo_effect_reversal(self):
        log_path = os.path.join(self.tmp, "dispose_log.txt")
        _write_plugin(self.tmp, {
            "name": "imperative", "kind": "capability", "version": "1.0.0",
            "entry": "python:main.py:setup",
            "config_schema": {"greeting": {"type": "str", "default": "hi"}},
        }, {
            "main.py": (
                f"LOG = {log_path!r}\n"
                "def _rec(tag):\n"
                "    with open(LOG, 'a', encoding='utf-8') as f: f.write(tag + '\\n')\n"
                "def setup(ctx):\n"
                "    prefix = ctx.config.get('greeting', 'hi')\n"
                "    ctx.register_tool('dyn_echo', lambda s: f'{prefix}:{s}')\n"
                "    ctx.register_command('dyn_ping', lambda p, s: {'ok': True, 'pong': prefix})\n"
                "    ctx.on_dispose(lambda: _rec('first'), label='d1')\n"
                "    return lambda: _rec('second')\n"
            ),
        })
        self.reg.scan(extra_dirs=[self.tmp])
        self.assertEqual(self.reg.tools()["dyn_echo"]("dsh"), "hi:dsh")
        self.assertIn("dyn_ping", self.reg.commands())
        self.assertGreaterEqual(len(self.reg.effects_of("imperative")), 4)

        # Updating config re-activates with new value
        self.reg.set_config("imperative", {"greeting": "hello"})
        self.assertEqual(self.reg.tools()["dyn_echo"]("dsh"), "hello:dsh")

        # Disabling unwinds all registrations and calls disposers in LIFO order
        self.reg.set_enabled("imperative", False)
        self.assertNotIn("dyn_echo", self.reg.tools())
        self.assertNotIn("dyn_ping", self.reg.commands())
        with open(log_path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        # Last two disposals from disable must be LIFO: second before first
        self.assertEqual(lines[-2:], ["second", "first"])

    def test_transactional_rollback_on_half_failed_activation(self):
        _write_plugin(self.tmp, {
            "name": "half_broken", "kind": "capability", "version": "1.0.0",
            "entry": "python:boom.py:setup",
        }, {
            "boom.py": (
                "def setup(ctx):\n"
                "    ctx.register_tool('leaked_tool', lambda s: s)\n"
                "    raise RuntimeError('activation failed halfway')\n"
            ),
        })
        self.reg.scan(extra_dirs=[self.tmp])
        self.assertNotIn("half_broken", self.reg.plugins)
        self.assertNotIn("leaked_tool", self.reg.tools())
        self.assertTrue(any("half_broken" in e for e in self.reg.load_errors()))

    def test_reverse_dependency_protection_and_cascade_disable(self):
        _write_plugin(self.tmp, {
            "name": "core_cap", "kind": "capability", "version": "1.0.0",
            "tools": {"base_fn": "python:core.py:fn"},
        }, {"core.py": "def fn(x):\n    return x.upper()\n"})
        _write_plugin(self.tmp, {
            "name": "child_cap", "kind": "capability", "version": "1.0.0",
            "inject": ["base_fn"],
            "entry": "python:child.py:setup",
        }, {
            "child.py": (
                "def setup(ctx):\n"
                "    base = ctx.inject('base_fn')\n"
                "    ctx.register_tool('wrapped_fn', lambda s: '[' + base(s) + ']')\n"
            ),
        })
        self.reg.scan(extra_dirs=[self.tmp])
        self.assertEqual(self.reg.tools()["wrapped_fn"]("ok"), "[OK]")
        self.assertEqual(self.reg.dependents("core_cap"), ["child_cap"])

        # Blocking disable without cascade
        with self.assertRaises(PluginError) as cm:
            self.reg.set_enabled("core_cap", False)
        self.assertIn("child_cap", str(cm.exception))
        self.assertTrue(self.reg.plugins["core_cap"].enabled)

        # Cascade disables child_cap first then core_cap
        changed = self.reg.set_enabled("core_cap", False, cascade=True)
        self.assertEqual(changed, ["child_cap", "core_cap"])
        self.assertNotIn("wrapped_fn", self.reg.tools())
        self.assertNotIn("base_fn", self.reg.tools())

    def test_pack_install_zipslip_and_uninstall_roundtrip(self):
        import zipfile
        from lens_harness.plugins import pack_plugin

        src_root = os.path.join(self.tmp, "src_pkg")
        _write_plugin(src_root, {
            "name": "hello-pack", "kind": "capability", "version": "2.1.0",
            "desc": "packed demo plugin",
            "tools": {"hello_pack": "python:mod.py:hello"},
        }, {"mod.py": "def hello(x):\n    return f'pack:{x}'\n"})

        out_bundle = os.path.join(self.tmp, "hello-pack-2.1.0.lenspkg")
        packed = pack_plugin(os.path.join(src_root, "hello-pack"), out_path=out_bundle)
        self.assertTrue(os.path.isfile(packed["path"]))
        self.assertGreaterEqual(packed["files"], 2)

        install_dir = os.path.join(self.tmp, "installed")
        self.reg.scan()
        info = self.reg.install(out_bundle, target_dir=install_dir)
        self.assertEqual(info["name"], "hello-pack")
        self.assertEqual(info["source"], "user")
        self.assertTrue(info["removable"])
        self.assertEqual(self.reg.tools()["hello_pack"]("world"), "pack:world")

        # Zip-Slip archive must be blocked loudly
        evil_zip = os.path.join(self.tmp, "evil.lenspkg")
        with zipfile.ZipFile(evil_zip, "w") as zf:
            zf.writestr("../escape.txt", "nope")
        with self.assertRaises(PluginError):
            self.reg.install(evil_zip, target_dir=install_dir)

        # Built-in plugins cannot be uninstalled
        with self.assertRaises(PluginError):
            self.reg.uninstall("local-kb")

        # User plugin uninstalls cleanly and reverses effects
        res = self.reg.uninstall("hello-pack")
        self.assertEqual(res["uninstalled"], "hello-pack")
        self.assertNotIn("hello_pack", self.reg.tools())
        self.assertFalse(os.path.exists(os.path.join(install_dir, "hello-pack")))

    def test_decoupled_plugin_commands_and_cli_doctor(self):
        from lens_harness import cli
        from lens_harness.plugins import registry
        from lens_harness.studio import StudioSession

        reg = registry()
        reg.scan()
        old_off = os.environ.get("LENS_STOCK_OFFLINE")
        old_port = os.environ.get("LENS_STOCK_PORTFOLIO_PATH")
        os.environ["LENS_STOCK_OFFLINE"] = "1"
        os.environ["LENS_STOCK_PORTFOLIO_PATH"] = os.path.join(self.tmp, "port.json")
        try:
            s = StudioSession(os.path.join(self.tmp, "st"))
            # Commands come dynamically from plugins
            self.assertTrue(s.handle({"cmd": "portfolio_status"})["ok"])
            self.assertTrue(s.handle({"cmd": "kb_docs"})["ok"])
            self.assertTrue(s.handle({"cmd": "kg_triples"})["ok"])

            # Disabling stock-investor immediately removes its Studio RPC commands
            reg.set_enabled("stock-investor", False)
            res_off = s.handle({"cmd": "portfolio_status"})
            self.assertFalse(res_off["ok"])
            reg.set_enabled("stock-investor", True)
            self.assertTrue(s.handle({"cmd": "portfolio_status"})["ok"])

            # Doctor passes across all built-in plugins & templates
            doc = reg.doctor()
            self.assertTrue(doc["ok"], doc)
            self.assertGreaterEqual(doc["checked"], 6)
            self.assertEqual(cli.main(["plugin", "doctor"]), 0)
            self.assertEqual(cli.main(["plugin", "inspect", "stock-investor"]), 0)

            # Settings metadata exposed for sidebar navigation & plugin_config Studio RPC
            plugs = {p["name"]: p for p in s.handle({"cmd": "plugins"})["plugins"]}
            self.assertEqual(plugs["stock-investor"]["settings"]["title"], "股票投研")
            self.assertEqual(plugs["local-kb"]["settings"]["title"], "本地知识库")
            self.assertEqual(plugs["knowledge-graph"]["settings"]["title"], "知识图谱")
        finally:
            if old_off is None:
                os.environ.pop("LENS_STOCK_OFFLINE", None)
            else:
                os.environ["LENS_STOCK_OFFLINE"] = old_off
            if old_port is None:
                os.environ.pop("LENS_STOCK_PORTFOLIO_PATH", None)
            else:
                os.environ["LENS_STOCK_PORTFOLIO_PATH"] = old_port


if __name__ == "__main__":
    unittest.main()
