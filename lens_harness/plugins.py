"""Plugin system for lens-harness — DSH-style capability packs.

A plugin is a directory (or single manifest file) declaring one of three kinds:

  capability  — extra tools the agent can call (registered into the builtin
                tool table so any spec's ``tools`` section can reference them)
  node        — custom node types (registered into the DSL type table)
  ui          — sidebar widget for the studio workbench (declarative JSON)

Manifest ``plugin.json``::

    {"name": "web-search", "kind": "capability", "version": "1.0.0",
     "desc": "联网搜索工具", "desc_en": "web search tool",
     "tools": {"web_search": "python:web_search_plugin:search"}}

``python:`` refs resolve inside the plugin directory. Plugins load from
``lens_harness/plugins/`` (shipped) and ``~/.lens-plugins/`` (user) plus any
dirs in ``$LENS_PLUGIN_PATH``. The studio lists them and toggles them at
runtime; a toggled-off capability's tools vanish from the table.
"""
from __future__ import annotations

import json
import os
from types import ModuleType
from typing import Any, Callable

KINDS = ("capability", "node", "ui")


class PluginError(ValueError):
    pass


class Plugin:
    def __init__(self, manifest: dict[str, Any], path: str):
        self.manifest = manifest
        self.path = path
        self.name = manifest["name"]
        self.kind = manifest.get("kind")
        self.version = manifest.get("version", "0.0.0")
        self.desc = manifest.get("desc", "")
        self.desc_en = manifest.get("desc_en", "")
        self.enabled = True

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "kind": self.kind, "version": self.version,
                "desc": self.desc, "desc_en": self.desc_en, "enabled": self.enabled}


def _load_python_module(path: str) -> ModuleType:
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "lens_plugin_" + os.path.basename(path).replace(".", "_"), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _resolve(ref: str, plugin_path: str) -> Callable:
    """Resolve 'python:file:attr' (relative to the plugin dir) or
    'python:module:attr' (importable on sys.path)."""
    if not ref.startswith("python:"):
        raise PluginError(f"plugin refs must be python refs, got {ref!r}")
    rest = ref[len("python:"):]
    if ":" in rest:
        fname, attr = rest.rsplit(":", 1)
        fpath = os.path.join(os.path.dirname(plugin_path), fname) \
            if not fname.endswith(".py") else fname
        if not os.path.isfile(fpath):
            fpath = os.path.join(os.path.dirname(plugin_path), fname)
        if not os.path.isfile(fpath):
            raise PluginError(f"plugin python file not found: {fpath}")
        mod = _load_python_module(fpath)
        fn = getattr(mod, attr, None)
    else:
        mod_name, attr = rest.rsplit(".", 1)
        mod = __import__(mod_name, fromlist=[attr])
        fn = getattr(mod, attr, None)
    if not callable(fn):
        raise PluginError(f"plugin ref {ref!r} is not callable")
    return fn


class PluginRegistry:
    def __init__(self) -> None:
        self.plugins: dict[str, Plugin] = {}
        self._tools: dict[str, Callable[[str], str]] = {}
        self._node_types: dict[str, Callable] = {}
        self._ui: list[dict[str, Any]] = []

    # -- loading ---------------------------------------------------------
    def scan(self, extra_dirs: list[str] | None = None) -> list[str]:
        """(Re)discover plugins. Returns loaded names."""
        dirs: list[str] = []
        here = os.path.dirname(os.path.abspath(__file__))
        dirs.append(os.path.join(here, "plugins"))
        home = os.path.expanduser("~")
        dirs.append(os.path.join(home, ".lens-plugins"))
        for d in (os.environ.get("LENS_PLUGIN_PATH") or "").split(os.pathsep):
            if d:
                dirs.append(d)
        dirs.extend(extra_dirs or [])
        loaded = []
        for d in dirs:
            if not os.path.isdir(d):
                continue
            for entry in sorted(os.listdir(d)):
                pdir = os.path.join(d, entry)
                mpath = os.path.join(pdir, "plugin.json") if os.path.isdir(pdir) \
                    else (os.path.join(d, entry) if entry.endswith(".json") else None)
                if not mpath or not os.path.isfile(mpath):
                    continue
                try:
                    with open(mpath, encoding="utf-8") as fh:
                        manifest = json.load(fh)
                    if manifest.get("kind") not in KINDS:
                        raise PluginError(f"bad kind {manifest.get('kind')!r}")
                    plug = Plugin(manifest, mpath)
                    self._activate(plug)
                    self.plugins[plug.name] = plug
                    loaded.append(plug.name)
                except Exception:  # noqa: BLE001 — one bad plugin must not kill boot
                    continue
        return loaded

    def _activate(self, plug: Plugin) -> None:
        m = plug.manifest
        for tname, ref in (m.get("tools") or {}).items():
            self._tools[tname] = _resolve(ref, plug.path)
        for nt in m.get("node_types") or []:
            self._node_types[nt["name"]] = _resolve(nt["ref"], plug.path)
        for w in m.get("ui") or []:
            w = dict(w)
            w["plugin"] = plug.name
            self._ui.append(w)

    # -- access ----------------------------------------------------------
    def tools(self) -> dict[str, Callable[[str], str]]:
        return dict(self._tools)

    def node_types(self) -> dict[str, Callable]:
        return dict(self._node_types)

    def widgets(self) -> list[dict[str, Any]]:
        return list(self._ui)

    def set_enabled(self, name: str, enabled: bool) -> None:
        plug = self.plugins.get(name)
        if plug is None:
            raise KeyError(name)
        plug.enabled = enabled
        for tname in (plug.manifest.get("tools") or {}):
            if enabled:
                self._activate(plug)
            else:
                self._tools.pop(tname, None)
        for w in (plug.manifest.get("ui") or []):
            if enabled and not any(x.get("plugin") == name and x == w for x in self._ui):
                pass  # ui re-add handled by rescan of manifest
        if not enabled:
            self._ui = [x for x in self._ui if x.get("plugin") != name]
        else:
            plug.enabled = True
            self._activate(plug)
            for w in (plug.manifest.get("ui") or []):
                w = dict(w); w["plugin"] = plug.name
                if w not in self._ui:
                    self._ui.append(w)

    def listing(self) -> list[dict[str, Any]]:
        return [p.to_json() for p in self.plugins.values()]


_REG: PluginRegistry | None = None


def registry() -> PluginRegistry:
    global _REG
    if _REG is None:
        _REG = PluginRegistry()
        _REG.scan()
    return _REG
