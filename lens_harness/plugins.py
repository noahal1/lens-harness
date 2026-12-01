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
        # dsh-style inject: capabilities this plugin depends on (other
        # plugins' tool names). Checked at load; missing dep = loud error.
        self.inject = list(manifest.get("inject") or [])
        # lifecycle hooks: {pre_run: "python:hooks.py:pre_run", post_run: ...}
        # each resolves to fn(payload) -> dict | None (patch merged into payload)
        self.hooks = dict(manifest.get("hooks") or {})
        self.enabled = True

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "kind": self.kind, "version": self.version,
                "desc": self.desc, "desc_en": self.desc_en,
                "inject": self.inject,
                "hooks": sorted(self.hooks.keys()),
                "enabled": self.enabled}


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
    def __init__(self, state_path: str | None = None) -> None:
        self.plugins: dict[str, Plugin] = {}
        self._tools: dict[str, Callable[[str], str]] = {}
        self._node_types: dict[str, Callable] = {}
        self._ui: list[dict[str, Any]] = []
        self._hooks: dict[str, list[tuple[str, Callable]]] = {}
        self._state_path = state_path or os.path.join(
            os.path.expanduser("~"), ".lens-plugins-state.json")
        self._enabled_state: dict[str, bool] = {}
        self._errors: list[str] = []
        self._load_state()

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
        errors: list[str] = []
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
                    plug.enabled = self._enabled_state.get(plug.name, True)
                    self.plugins[plug.name] = plug  # name registered first
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{entry}: {exc}")
                    continue
        # second pass: activation (injects resolve against already-activated
        # registrations). Dependency order is unknown, so keep looping over
        # the remaining plugins until a full pass makes no progress — then
        # whatever is left has unmet deps and fails loudly.
        pending = [p for p in self.plugins.values() if p.enabled]
        progressed = True
        while pending and progressed:
            progressed = False
            still = []
            for plug in pending:
                try:
                    self._check_injects(plug)
                    self._activate(plug)
                    loaded.append(plug.name)
                    progressed = True
                except PluginError:
                    still.append(plug)   # dep not yet active — retry next round
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{plug.name}: {exc}")
                    self.plugins.pop(plug.name, None)
                    progressed = True
            pending = still
        for plug in pending:
            errors.append(f"{plug.name}: injects {plug.inject} — "
                          f"not provided by any installed plugin")
            self.plugins.pop(plug.name, None)
        self._errors = errors
        return loaded

    def _check_injects(self, plug: Plugin) -> None:
        """dsh inject semantics: a plugin's declared capability deps must
        already be registered (scan loads in two passes so order is free)."""
        missing = [d for d in plug.inject
                   if d not in self._tools and d not in self._node_types
                   and d not in self.plugins]
        if missing:
            raise PluginError(
                f"plugin {plug.name!r} injects {missing} — "
                f"not provided by any installed plugin")

    def _activate(self, plug: Plugin) -> None:
        m = plug.manifest
        for tname, ref in (m.get("tools") or {}).items():
            self._tools[tname] = _resolve(ref, plug.path)
        for nt in m.get("node_types") or []:
            self._node_types[nt["name"]] = _resolve(nt["ref"], plug.path)
        for w in m.get("ui") or []:
            w = dict(w)
            w["plugin"] = plug.name
            if w not in self._ui:
                self._ui.append(w)
        for ev, ref in plug.hooks.items():
            self._hooks.setdefault(ev, []).append((plug.name, _resolve(ref, plug.path)))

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
        if enabled:
            self._check_injects(plug)   # deps may have gone away meanwhile
            plug.enabled = True
            self._activate(plug)
        else:
            plug.enabled = False
            self.unload(name)           # registrations unwind as effects
        self._save_state()

    def listing(self) -> list[dict[str, Any]]:
        return [p.to_json() for p in self.plugins.values()]

    def load_errors(self) -> list[str]:
        return list(getattr(self, "_errors", []))

    # -- persistence (dsh: enabled state survives restarts) ---------------
    def _load_state(self) -> None:
        try:
            with open(self._state_path, encoding="utf-8") as fh:
                self._enabled_state = json.load(fh)
        except Exception:  # noqa: BLE001 — first boot or corrupt file
            self._enabled_state = {}

    def _save_state(self) -> None:
        try:
            self._enabled_state = {n: p.enabled for n, p in self.plugins.items()}
            fd = os.open(self._state_path,
                         os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._enabled_state, fh)
        except Exception:  # noqa: BLE001 — persistence is best-effort
            pass

    # -- dsh lifecycle hooks: reversible registrations --------------------
    def dispatch_hook(self, event: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Run all plugins' handlers for `event` in registration order.
        A handler returns a dict patch merged into the payload (or None)."""
        for pname, fn in self._hooks.get(event, []):
            plug = self.plugins.get(pname)
            if plug is None or not plug.enabled:
                continue
            out = fn(payload)
            if isinstance(out, dict):
                payload.update(out)
        return payload

    def unload(self, name: str) -> None:
        """dsh effect-reversal: remove every registration the plugin made."""
        plug = self.plugins.get(name)
        if plug is None:
            raise KeyError(name)
        for tname in (plug.manifest.get("tools") or {}):
            self._tools.pop(tname, None)
        for nt in (plug.manifest.get("node_types") or []):
            self._node_types.pop(nt["name"], None)
        self._ui = [w for w in self._ui if w.get("plugin") != name]
        for ev in self._hooks:
            self._hooks[ev] = [(p, f) for p, f in self._hooks[ev] if p != name]


_REG: PluginRegistry | None = None


def registry() -> PluginRegistry:
    global _REG
    if _REG is None:
        _REG = PluginRegistry()
        _REG.scan()
    return _REG
