"""DSH-style plugin system for lens-harness (DeepSeek Harness capability packs).

Every plugin is a self-contained capability pack (directory, ``.lenspkg``/``.zip``
bundle, or installed Python package via ``importlib.metadata.entry_points``
group ``lens_harness.plugins``).

Core DSH semantics:
  1. Manifest + imperative entry: ``plugin.json`` declares metadata, ``inject``
     capability dependencies, ``config_schema``, and static registrations
     (``tools``, ``node_types``, ``templates``, ``commands``, ``hooks``, ``ui``)
     and/or an imperative ``entry`` (``python:mod.py:setup``) taking a
     :class:`PluginContext`.
  2. Explicit reversible ``Effect`` ledger: every registration appends an
     undoable :class:`Effect`. Disabling or unloading executes teardowns in LIFO
     order; a half-failed activation rolls back transactionally.
  3. Dependency safety: two-pass activation resolves ``inject`` dependencies in
     any order; disabling a plugin depended on by other active plugins fails
     loudly unless ``cascade=True``.
  4. Distribution & lifecycle: ``pack_plugin`` / ``install_plugin`` /
     ``uninstall_plugin`` / ``doctor`` (zero third-party deps; stdlib only).
"""
from __future__ import annotations

import copy
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import zipfile
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any, Callable

KINDS = ("capability", "node", "ui")
ENTRYPOINT_GROUP = "lens_harness.plugins"
_SAFE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


class PluginError(ValueError):
    """Raised on malformed manifests, unmet injects, or dependency violations."""


@dataclass(slots=True)
class Effect:
    """One reversible side-effect recorded during plugin activation."""

    kind: str
    name: str
    undo: Callable[[], None]


@dataclass
class Plugin:
    manifest: dict[str, Any]
    path: str
    source: str = "builtin"  # builtin | user | env | entrypoint
    name: str = field(init=False)
    kind: str = field(init=False)
    version: str = field(init=False)
    desc: str = field(init=False)
    desc_en: str = field(init=False)
    inject: list[str] = field(init=False)
    hooks: dict[str, str] = field(init=False)
    entry: str | None = field(init=False)
    config_schema: dict[str, Any] = field(init=False)
    settings: dict[str, Any] | None = field(init=False)
    enabled: bool = True

    def __post_init__(self) -> None:
        self.name = str(self.manifest["name"]).strip()
        if not _SAFE_NAME_RE.match(self.name):
            raise PluginError(f"invalid plugin name {self.name!r}")
        self.kind = str(self.manifest.get("kind") or "")
        if self.kind not in KINDS:
            raise PluginError(f"bad kind {self.kind!r}; expected one of {KINDS}")
        self.version = str(self.manifest.get("version", "0.0.0"))
        self.desc = str(self.manifest.get("desc", ""))
        self.desc_en = str(self.manifest.get("desc_en", ""))
        self.inject = list(self.manifest.get("inject") or [])
        self.hooks = dict(self.manifest.get("hooks") or {})
        self.entry = self.manifest.get("entry") or None
        self.config_schema = dict(self.manifest.get("config_schema") or {})
        raw_settings = self.manifest.get("settings")
        self.settings = dict(raw_settings) if isinstance(raw_settings, dict) else None

    @property
    def plugin_dir(self) -> str:
        if os.path.isdir(self.path):
            return self.path
        return os.path.dirname(os.path.abspath(self.path))

    @property
    def removable(self) -> bool:
        return self.source == "user"

    def default_config(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, spec in self.config_schema.items():
            if isinstance(spec, dict) and "default" in spec:
                out[k] = copy.deepcopy(spec["default"])
            else:
                out[k] = None
        return out

    def to_json(
        self,
        *,
        effects: list[Effect] | None = None,
        dependents: list[str] | None = None,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        m = self.manifest
        effs = effects or []
        provides = {
            "tools": sorted(
                set(m.get("tools") or {})
                | {e.name for e in effs if e.kind == "tool"}
            ),
            "node_types": sorted(
                {nt["name"] for nt in (m.get("node_types") or []) if isinstance(nt, dict) and nt.get("name")}
                | {e.name for e in effs if e.kind == "node_type"}
            ),
            "templates": sorted(
                set(m.get("templates") or {})
                | {e.name for e in effs if e.kind == "template"}
            ),
            "commands": sorted(
                set(m.get("commands") or {})
                | {e.name for e in effs if e.kind == "command"}
            ),
            "hooks": sorted(
                set(self.hooks.keys())
                | {e.name for e in effs if e.kind == "hook"}
            ),
            "ui": len(m.get("ui") or []) + sum(1 for e in effs if e.kind == "ui" and e.name.startswith("ctx:")),
        }
        return {
            "name": self.name,
            "kind": self.kind,
            "version": self.version,
            "desc": self.desc,
            "desc_en": self.desc_en,
            "source": self.source,
            "removable": self.removable,
            "inject": self.inject,
            "dependents": sorted(dependents or []),
            "hooks": provides["hooks"],
            "provides": provides,
            "effects": len(effs),
            "entry": bool(self.entry),
            "config_schema": self.config_schema,
            "config": config if config is not None else self.default_config(),
            "settings": copy.deepcopy(self.settings) if self.settings else None,
            "enabled": self.enabled,
        }


# ---------------------------------------------------------------------------
# Module loading & reference resolution (cached per path + mtime)
# ---------------------------------------------------------------------------
_MOD_LOCK = threading.RLock()
_MOD_CACHE: dict[str, tuple[int, ModuleType]] = {}


def _load_python_module(path: str, *, force_reload: bool = False) -> ModuleType:
    abs_path = os.path.abspath(path)
    try:
        mtime = os.stat(abs_path).st_mtime_ns
    except OSError as exc:
        raise PluginError(f"plugin python file not found: {abs_path}") from exc
    with _MOD_LOCK:
        hit = _MOD_CACHE.get(abs_path)
        if not force_reload and hit and hit[0] == mtime:
            return hit[1]
        digest = hashlib.sha1(abs_path.encode("utf-8")).hexdigest()[:10]
        base = re.sub(r"[^a-zA-Z0-9_]", "_", os.path.basename(abs_path))
        mod_name = f"lens_plugin_{base}_{digest}"
        spec = importlib.util.spec_from_file_location(mod_name, abs_path)
        if spec is None or spec.loader is None:
            raise PluginError(f"cannot load python module from {abs_path}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)
        _MOD_CACHE[abs_path] = (mtime, mod)
        return mod


def _resolve(ref: str, plugin_path: str) -> Callable:
    """Resolve ``python:file.py:attr`` (relative to plugin dir) or ``python:pkg.mod:attr``."""
    if not isinstance(ref, str) or not ref.startswith("python:"):
        raise PluginError(f"plugin refs must be python refs, got {ref!r}")
    rest = ref[len("python:"):]
    pdir = plugin_path if os.path.isdir(plugin_path) else os.path.dirname(os.path.abspath(plugin_path))
    if ":" in rest:
        fname, attr = rest.rsplit(":", 1)
        fpath = fname if os.path.isabs(fname) else os.path.join(pdir, fname)
        if not os.path.isfile(fpath) and not fname.endswith(".py"):
            cand = os.path.join(pdir, fname + ".py")
            if os.path.isfile(cand):
                fpath = cand
        if os.path.isfile(fpath):
            mod = _load_python_module(fpath)
            fn = getattr(mod, attr, None)
        else:
            # Allow ``python:package.module:attr`` importable on sys.path
            try:
                mod = importlib.import_module(fname)
                fn = getattr(mod, attr, None)
            except ImportError as exc:
                raise PluginError(f"plugin python file not found: {fpath}") from exc
    else:
        if "." not in rest:
            raise PluginError(f"invalid python ref {ref!r}")
        mod_name, attr = rest.rsplit(".", 1)
        mod = importlib.import_module(mod_name)
        fn = getattr(mod, attr, None)
    if not callable(fn):
        raise PluginError(f"plugin ref {ref!r} is not callable")
    return fn


# ---------------------------------------------------------------------------
# DSH PluginContext — capability registration with automatic Effect ledger
# ---------------------------------------------------------------------------
class PluginContext:
    """Activation context passed to a plugin's ``entry`` (``setup(ctx)``) and
    used internally for manifest activation so every registration is reversible."""

    def __init__(self, registry: "PluginRegistry", plug: Plugin) -> None:
        self._reg = registry
        self.plugin = plug
        self.name = plug.name
        self.plugin_dir = plug.plugin_dir
        self.config = registry.get_config(plug.name)
        self.effects: list[Effect] = []

    def _record(self, kind: str, name: str, undo: Callable[[], None]) -> None:
        self.effects.append(Effect(kind=kind, name=name, undo=undo))

    def inject(self, capability: str) -> Any:
        """Resolve a declared capability dependency (tool, node_type, command, or plugin)."""
        if capability not in self.plugin.inject:
            raise PluginError(
                f"plugin {self.name!r} tried to inject undeclared capability {capability!r}; "
                f"add it to manifest.inject"
            )
        if capability in self._reg._tools:
            return self._reg._tools[capability]
        if capability in self._reg._node_types:
            return self._reg._node_types[capability]
        if capability in self._reg._commands:
            return self._reg._commands[capability]
        if capability in self._reg.plugins and self._reg.plugins[capability].enabled:
            return self._reg.plugins[capability]
        raise PluginError(f"capability {capability!r} is not active")

    def register_tool(self, name: str, fn: Callable[[str], str]) -> None:
        prev = self._reg._tools.get(name)
        prev_owner = self._reg._owners["tool"].get(name)
        self._reg._tools[name] = fn
        self._reg._owners["tool"][name] = self.name

        def undo() -> None:
            if self._reg._owners["tool"].get(name) == self.name:
                if prev is not None and prev_owner is not None:
                    self._reg._tools[name] = prev
                    self._reg._owners["tool"][name] = prev_owner
                else:
                    self._reg._tools.pop(name, None)
                    self._reg._owners["tool"].pop(name, None)

        self._record("tool", name, undo)

    def register_node_type(self, name: str, factory: Callable) -> None:
        prev = self._reg._node_types.get(name)
        prev_owner = self._reg._owners["node_type"].get(name)
        self._reg._node_types[name] = factory
        self._reg._owners["node_type"][name] = self.name

        def undo() -> None:
            if self._reg._owners["node_type"].get(name) == self.name:
                if prev is not None and prev_owner is not None:
                    self._reg._node_types[name] = prev
                    self._reg._owners["node_type"][name] = prev_owner
                else:
                    self._reg._node_types.pop(name, None)
                    self._reg._owners["node_type"].pop(name, None)

        self._record("node_type", name, undo)

    def register_template(self, name: str, spec: dict[str, Any]) -> None:
        tpl = copy.deepcopy(spec)
        tpl["_plugin"] = self.name
        prev = self._reg._templates.get(name)
        prev_owner = self._reg._owners["template"].get(name)
        self._reg._templates[name] = tpl
        self._reg._owners["template"][name] = self.name

        def undo() -> None:
            if self._reg._owners["template"].get(name) == self.name:
                if prev is not None and prev_owner is not None:
                    self._reg._templates[name] = prev
                    self._reg._owners["template"][name] = prev_owner
                else:
                    self._reg._templates.pop(name, None)
                    self._reg._owners["template"].pop(name, None)

        self._record("template", name, undo)

    def register_command(self, name: str, fn: Callable) -> None:
        prev = self._reg._commands.get(name)
        prev_owner = self._reg._owners["command"].get(name)
        self._reg._commands[name] = fn
        self._reg._owners["command"][name] = self.name

        def undo() -> None:
            if self._reg._owners["command"].get(name) == self.name:
                if prev is not None and prev_owner is not None:
                    self._reg._commands[name] = prev
                    self._reg._owners["command"][name] = prev_owner
                else:
                    self._reg._commands.pop(name, None)
                    self._reg._owners["command"].pop(name, None)

        self._record("command", name, undo)

    def register_hook(self, event: str, fn: Callable) -> None:
        entry = (self.name, fn)
        self._reg._hooks.setdefault(event, []).append(entry)

        def undo() -> None:
            lst = self._reg._hooks.get(event)
            if lst and entry in lst:
                lst.remove(entry)

        self._record("hook", event, undo)

    def register_ui(self, widget: dict[str, Any], *, from_ctx: bool = True) -> None:
        w = copy.deepcopy(widget)
        w["plugin"] = self.name
        if w not in self._reg._ui:
            self._reg._ui.append(w)

        def undo() -> None:
            if w in self._reg._ui:
                self._reg._ui.remove(w)

        tag = ("ctx:" if from_ctx else "manifest:") + str(w.get("slot") or "widget")
        self._record("ui", tag, undo)

    def register_settings(self, meta: dict[str, Any]) -> None:
        """Declare a dedicated sidebar entry in Studio Settings (reversible Effect)."""
        prev = copy.deepcopy(self.plugin.settings)
        self.plugin.settings = dict(meta)

        def undo() -> None:
            self.plugin.settings = prev

        self._record("settings", str(meta.get("title") or self.name), undo)

    def on_dispose(self, fn: Callable[[], None], label: str = "disposer") -> None:
        self._record("disposer", label, fn)


# ---------------------------------------------------------------------------
# PluginRegistry — Discovery, Effect Ledger, Dependency Graph & Distribution
# ---------------------------------------------------------------------------
def user_plugins_dir() -> str:
    return os.environ.get("LENS_USER_PLUGINS_DIR") or os.path.join(
        os.path.expanduser("~"), ".lens-plugins"
    )


class PluginRegistry:
    def __init__(
        self,
        state_path: str | None = None,
        config_path: str | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.plugins: dict[str, Plugin] = {}
        self._tools: dict[str, Callable[[str], str]] = {}
        self._node_types: dict[str, Callable] = {}
        self._templates: dict[str, dict[str, Any]] = {}
        self._commands: dict[str, Callable] = {}
        self._ui: list[dict[str, Any]] = []
        self._hooks: dict[str, list[tuple[str, Callable]]] = {}
        self._owners: dict[str, dict[str, str]] = {
            "tool": {}, "node_type": {}, "template": {}, "command": {},
        }
        self._effects: dict[str, list[Effect]] = {}
        self._state_path = state_path or os.environ.get("LENS_PLUGIN_STATE_PATH") or os.path.join(
            os.path.expanduser("~"), ".lens-plugins-state.json"
        )
        if config_path is not None:
            self._config_path = config_path
        elif state_path is not None:
            self._config_path = os.path.join(os.path.dirname(os.path.abspath(state_path)), "plugin-config.json")
        else:
            self._config_path = os.environ.get("LENS_PLUGIN_CONFIG_PATH") or os.path.join(
                os.path.expanduser("~"), ".lens-plugins-config.json"
            )
        self._enabled_state: dict[str, bool] = {}
        self._configs: dict[str, dict[str, Any]] = {}
        self._errors: list[str] = []
        self._last_extra_dirs: list[str] = []
        self._load_state()
        self._load_configs()

    # -- discovery & activation ------------------------------------------
    def _discover_entrypoints(self, errors: list[str]) -> list[Plugin]:
        found: list[Plugin] = []
        try:
            eps = importlib.metadata.entry_points(group=ENTRYPOINT_GROUP)
        except Exception:  # noqa: BLE001
            return found
        for ep in eps:
            try:
                obj = ep.load()
                if callable(obj):
                    res = obj()
                else:
                    res = obj
                if isinstance(res, (str, os.PathLike)):
                    p = os.fspath(res)
                    mpath = os.path.join(p, "plugin.json") if os.path.isdir(p) else p
                    with open(mpath, encoding="utf-8") as fh:
                        manifest = json.load(fh)
                    found.append(Plugin(manifest, mpath, source="entrypoint"))
                elif isinstance(res, dict):
                    p = str(res.get("_path") or ep.value)
                    found.append(Plugin(res, p, source="entrypoint"))
                elif isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], dict):
                    found.append(Plugin(res[0], str(res[1]), source="entrypoint"))
                else:
                    raise PluginError(f"unsupported entrypoint return type: {type(res).__name__}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"entrypoint:{ep.name}: {exc}")
        return found

    def _clear_all_effects(self) -> None:
        for pname in list(reversed(list(self._effects.keys()))):
            self._rollback_effects(self._effects.pop(pname, []))
        self._tools.clear()
        self._node_types.clear()
        self._templates.clear()
        self._commands.clear()
        self._ui.clear()
        self._hooks.clear()
        for bucket in self._owners.values():
            bucket.clear()

    def scan(
        self,
        extra_dirs: list[str] | None = None,
        *,
        include_entrypoints: bool = True,
    ) -> list[str]:
        """(Re)discover and activate plugins across builtin, user, env & entry_points."""
        with self._lock:
            self._last_extra_dirs = list(extra_dirs or [])
            self._clear_all_effects()
            self.plugins.clear()

            here = os.path.dirname(os.path.abspath(__file__))
            dir_specs: list[tuple[str, str]] = [
                (os.path.join(here, "plugins"), "builtin"),
                (user_plugins_dir(), "user"),
            ]
            for d in (os.environ.get("LENS_PLUGIN_PATH") or "").split(os.pathsep):
                if d:
                    dir_specs.append((d, "env"))
            for d in (extra_dirs or []):
                dir_specs.append((d, "user"))

            loaded: list[str] = []
            errors: list[str] = []

            for d, source in dir_specs:
                if not os.path.isdir(d):
                    continue
                for entry in sorted(os.listdir(d)):
                    pdir = os.path.join(d, entry)
                    mpath = (
                        os.path.join(pdir, "plugin.json")
                        if os.path.isdir(pdir)
                        else (os.path.join(d, entry) if entry.endswith(".json") else None)
                    )
                    if not mpath or not os.path.isfile(mpath):
                        continue
                    try:
                        with open(mpath, encoding="utf-8") as fh:
                            manifest = json.load(fh)
                        plug = Plugin(manifest, mpath, source=source)
                        plug.enabled = self._enabled_state.get(plug.name, True)
                        self.plugins[plug.name] = plug
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"{entry}: {exc}")

            if include_entrypoints:
                for plug in self._discover_entrypoints(errors):
                    if plug.name not in self.plugins:
                        plug.enabled = self._enabled_state.get(plug.name, True)
                        self.plugins[plug.name] = plug

            # Multi-pass topological activation respecting manifest.inject
            pending = [p for p in self.plugins.values() if p.enabled]
            progressed = True
            while pending and progressed:
                progressed = False
                still: list[Plugin] = []
                for plug in pending:
                    try:
                        self._check_injects(plug)
                        self._activate(plug)
                        loaded.append(plug.name)
                        progressed = True
                    except PluginError as exc:
                        # Only defer if it looks like an unmet inject; malformed
                        # manifest/refs should report immediately.
                        if "injects " in str(exc):
                            still.append(plug)
                        else:
                            errors.append(f"{plug.name}: {exc}")
                            self.plugins.pop(plug.name, None)
                            progressed = True
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"{plug.name}: {exc}")
                        self.plugins.pop(plug.name, None)
                        progressed = True
                pending = still

            for plug in pending:
                errors.append(
                    f"{plug.name}: injects {plug.inject} — not provided by any installed plugin"
                )
                self.plugins.pop(plug.name, None)
            self._errors = errors
            return loaded

    def reload(self) -> list[str]:
        """Clear module cache and rescan all plugin directories cleanly."""
        with _MOD_LOCK:
            _MOD_CACHE.clear()
        return self.scan(extra_dirs=self._last_extra_dirs)

    def _provides_set(self, plug: Plugin) -> set[str]:
        m = plug.manifest
        effs = self._effects.get(plug.name, [])
        caps = {plug.name}
        caps.update((m.get("tools") or {}).keys())
        caps.update((m.get("commands") or {}).keys())
        caps.update((m.get("templates") or {}).keys())
        for nt in (m.get("node_types") or []):
            if isinstance(nt, dict) and nt.get("name"):
                caps.add(nt["name"])
        for e in effs:
            if e.kind in ("tool", "node_type", "command", "template"):
                caps.add(e.name)
        return caps

    def dependents(self, name: str, *, active_only: bool = True) -> list[str]:
        """Return plugin names that ``inject`` *name* or any capability provided by *name*."""
        plug = self.plugins.get(name)
        if plug is None:
            return []
        caps = self._provides_set(plug)
        deps: list[str] = []
        for other in self.plugins.values():
            if other.name == name:
                continue
            if active_only and not other.enabled:
                continue
            if any(req in caps for req in other.inject):
                deps.append(other.name)
        return sorted(deps)

    def _check_injects(self, plug: Plugin) -> None:
        missing = [
            d
            for d in plug.inject
            if d not in self._tools
            and d not in self._node_types
            and d not in self._commands
            and not (d in self.plugins and self.plugins[d].enabled and d in self._effects)
        ]
        if missing:
            raise PluginError(
                f"plugin {plug.name!r} injects {missing} — not provided by any installed plugin"
            )

    @staticmethod
    def _rollback_effects(effects: list[Effect]) -> None:
        for eff in reversed(effects):
            try:
                eff.undo()
            except Exception:  # noqa: BLE001 - best-effort reversal
                pass

    def _activate(self, plug: Plugin) -> None:
        if plug.name in self._effects:
            self.unload(plug.name)
        ctx = PluginContext(self, plug)
        m = plug.manifest
        try:
            for tname, ref in (m.get("tools") or {}).items():
                ctx.register_tool(tname, _resolve(ref, plug.path))
            for nt in m.get("node_types") or []:
                ctx.register_node_type(nt["name"], _resolve(nt["ref"], plug.path))
            for tpl_name, tpl_val in (m.get("templates") or {}).items():
                if isinstance(tpl_val, str):
                    tpath = os.path.join(plug.plugin_dir, tpl_val)
                    if not os.path.isfile(tpath):
                        raise PluginError(f"plugin template file not found: {tpath}")
                    with open(tpath, encoding="utf-8") as fh:
                        tpl_spec = json.load(fh)
                elif isinstance(tpl_val, dict):
                    tpl_spec = dict(tpl_val)
                else:
                    raise PluginError(
                        f"plugin template {tpl_name!r} must be a JSON path or object"
                    )
                ctx.register_template(tpl_name, tpl_spec)
            for cname, ref in (m.get("commands") or {}).items():
                ctx.register_command(cname, _resolve(ref, plug.path))
            for w in m.get("ui") or []:
                ctx.register_ui(w, from_ctx=False)
            for ev, ref in plug.hooks.items():
                ctx.register_hook(ev, _resolve(ref, plug.path))
            if plug.entry:
                setup_fn = _resolve(plug.entry, plug.path)
                disposer = setup_fn(ctx)
                if callable(disposer):
                    ctx.on_dispose(disposer, label="entry_disposer")
        except Exception:
            self._rollback_effects(ctx.effects)
            raise
        self._effects[plug.name] = ctx.effects

    # -- accessors -------------------------------------------------------
    def tools(self) -> dict[str, Callable[[str], str]]:
        return dict(self._tools)

    def node_types(self) -> dict[str, Callable]:
        return dict(self._node_types)

    def templates(self) -> dict[str, dict[str, Any]]:
        return {k: copy.deepcopy(v) for k, v in self._templates.items()}

    def commands(self) -> dict[str, Callable]:
        return dict(self._commands)

    def widgets(self) -> list[dict[str, Any]]:
        return list(self._ui)

    def effects_of(self, name: str) -> list[dict[str, str]]:
        return [{"kind": e.kind, "name": e.name} for e in self._effects.get(name, [])]

    def set_enabled(self, name: str, enabled: bool, *, cascade: bool = False) -> list[str]:
        """Toggle a plugin on/off. Returns list of plugins whose state changed."""
        with self._lock:
            plug = self.plugins.get(name)
            if plug is None:
                raise KeyError(name)
            changed: list[str] = []
            if enabled:
                if plug.enabled and name in self._effects:
                    return []
                self._check_injects(plug)
                plug.enabled = True
                try:
                    self._activate(plug)
                except Exception:
                    plug.enabled = False
                    raise
                changed.append(name)
            else:
                if not plug.enabled and name not in self._effects:
                    return []
                deps = self.dependents(name, active_only=True)
                if deps:
                    if not cascade:
                        raise PluginError(
                            f"cannot disable {name!r}: required by active plugin(s) {deps} "
                            "(pass cascade=True to disable dependents too)"
                        )
                    for dep in deps:
                        changed.extend(self.set_enabled(dep, False, cascade=True))
                plug.enabled = False
                self.unload(name)
                changed.append(name)
            self._save_state()
            return changed

    def unload(self, name: str) -> None:
        """DSH LIFO effect-reversal: unwind every registration the plugin made."""
        with self._lock:
            if name not in self.plugins and name not in self._effects:
                raise KeyError(name)
            effects = self._effects.pop(name, [])
            self._rollback_effects(effects)

    def listing(self) -> list[dict[str, Any]]:
        return [
            p.to_json(
                effects=self._effects.get(p.name, []),
                dependents=self.dependents(p.name, active_only=True),
                config=self.get_config(p.name),
            )
            for p in self.plugins.values()
        ]

    def inspect_plugin(self, name: str) -> dict[str, Any]:
        plug = self.plugins.get(name)
        if plug is None:
            raise KeyError(name)
        info = plug.to_json(
            effects=self._effects.get(name, []),
            dependents=self.dependents(name, active_only=False),
            config=self.get_config(name),
        )
        info["path"] = plug.path
        info["plugin_dir"] = plug.plugin_dir
        info["manifest"] = copy.deepcopy(plug.manifest)
        info["effect_ledger"] = self.effects_of(name)
        return info

    def load_errors(self) -> list[str]:
        return list(getattr(self, "_errors", []))

    # -- persistence (enabled state + per-plugin config) -----------------
    def _load_state(self) -> None:
        try:
            with open(self._state_path, encoding="utf-8") as fh:
                self._enabled_state = json.load(fh)
        except Exception:  # noqa: BLE001
            self._enabled_state = {}

    def _save_state(self) -> None:
        try:
            self._enabled_state = {n: p.enabled for n, p in self.plugins.items()}
            p = os.path.abspath(self._state_path)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._enabled_state, fh, ensure_ascii=False, indent=2)
        except Exception:  # noqa: BLE001
            pass

    def _load_configs(self) -> None:
        try:
            with open(self._config_path, encoding="utf-8") as fh:
                data = json.load(fh)
            self._configs = data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            self._configs = {}

    def _save_configs(self) -> None:
        try:
            p = os.path.abspath(self._config_path)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._configs, fh, ensure_ascii=False, indent=2)
        except Exception:  # noqa: BLE001
            pass

    def get_config(self, name: str) -> dict[str, Any]:
        plug = self.plugins.get(name)
        base = plug.default_config() if plug else {}
        stored = self._configs.get(name) or {}
        if isinstance(stored, dict):
            base.update(stored)
        return base

    def set_config(self, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            plug = self.plugins.get(name)
            if plug is None:
                raise KeyError(name)
            if not isinstance(patch, dict):
                raise PluginError("config patch must be a JSON object")
            cur = self.get_config(name)
            cur.update(patch)
            self._configs[name] = cur
            self._save_configs()
            if plug.enabled:
                self._activate(plug)
            return cur

    # -- lifecycle hooks -------------------------------------------------
    def dispatch_hook(self, event: str, payload: dict[str, Any]) -> dict[str, Any]:
        for pname, fn in list(self._hooks.get(event, [])):
            plug = self.plugins.get(pname)
            if plug is None or not plug.enabled:
                continue
            out = fn(payload)
            if isinstance(out, dict):
                payload.update(out)
        return payload

    # -- pack / install / uninstall / doctor (DSH distribution) ----------
    def install(
        self,
        source: str | bytes,
        *,
        target_dir: str | None = None,
        overwrite: bool = True,
        filename: str = "bundle.lenspkg",
    ) -> dict[str, Any]:
        """Install a plugin from a directory, ``.lenspkg``/``.zip`` path, or zip bytes."""
        dest_root = os.path.abspath(target_dir or user_plugins_dir())
        os.makedirs(dest_root, exist_ok=True)

        stage = tempfile.mkdtemp(prefix="lens_plug_install_")
        try:
            if isinstance(source, (bytes, bytearray)):
                _extract_zip_safely(io.BytesIO(source), stage)
            elif isinstance(source, str) and os.path.isdir(source):
                _copy_plugin_tree(source, stage)
            elif isinstance(source, str) and os.path.isfile(source):
                if zipfile.is_zipfile(source):
                    with open(source, "rb") as fh:
                        _extract_zip_safely(fh, stage)
                else:
                    raise PluginError(f"unsupported plugin archive {source!r}; expected directory or .lenspkg/.zip")
            else:
                raise PluginError(f"plugin source not found: {source!r}")

            # Locate plugin.json at stage root or inside a single top-level folder
            src_root = _find_manifest_root(stage)
            mpath = os.path.join(src_root, "plugin.json")
            with open(mpath, encoding="utf-8") as fh:
                manifest = json.load(fh)
            probe = Plugin(manifest, mpath, source="user")

            final_dir = os.path.join(dest_root, probe.name)
            if os.path.exists(final_dir):
                if not overwrite:
                    raise PluginError(f"plugin {probe.name!r} already exists at {final_dir}")
                if probe.name in self.plugins and self.plugins[probe.name].enabled:
                    self.unload(probe.name)
                shutil.rmtree(final_dir)
            shutil.copytree(src_root, final_dir)

            final_mpath = os.path.join(final_dir, "plugin.json")
            with self._lock:
                plug = Plugin(manifest, final_mpath, source="user")
                plug.enabled = True
                self.plugins[plug.name] = plug
                try:
                    self._check_injects(plug)
                    self._activate(plug)
                except Exception:
                    self.plugins.pop(plug.name, None)
                    shutil.rmtree(final_dir, ignore_errors=True)
                    raise
                self._save_state()
                return self.inspect_plugin(plug.name)
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def uninstall(self, name: str, *, cascade: bool = False) -> dict[str, Any]:
        """Remove a user-installed plugin cleanly after reversing its effects."""
        with self._lock:
            plug = self.plugins.get(name)
            if plug is None:
                raise KeyError(name)
            if not plug.removable:
                raise PluginError(
                    f"plugin {name!r} (source={plug.source}) cannot be uninstalled; disable it instead"
                )
            deps = self.dependents(name, active_only=True)
            disabled_deps: list[str] = []
            if deps:
                if not cascade:
                    raise PluginError(
                        f"cannot uninstall {name!r}: required by active plugin(s) {deps}"
                    )
                for dep in deps:
                    disabled_deps.extend(self.set_enabled(dep, False, cascade=True))
            self.unload(name)
            pdir = plug.plugin_dir
            self.plugins.pop(name, None)
            self._enabled_state.pop(name, None)
            self._save_state()
            if os.path.isdir(pdir):
                shutil.rmtree(pdir, ignore_errors=True)
            return {"uninstalled": name, "disabled_dependents": disabled_deps, "removed_dir": pdir}

    def doctor(self) -> dict[str, Any]:
        """Audit all discovered plugins: refs, injects, templates, and load errors."""
        from . import dsl

        issues: list[dict[str, str]] = [
            {"plugin": "registry", "severity": "error", "message": e} for e in self._errors
        ]
        checked = 0
        for name, plug in sorted(self.plugins.items()):
            checked += 1
            m = plug.manifest
            for label, ref in (m.get("tools") or {}).items():
                try:
                    _resolve(ref, plug.path)
                except Exception as exc:  # noqa: BLE001
                    issues.append({"plugin": name, "severity": "error", "message": f"tool {label}: {exc}"})
            for nt in (m.get("node_types") or []):
                try:
                    _resolve(nt["ref"], plug.path)
                except Exception as exc:  # noqa: BLE001
                    issues.append({"plugin": name, "severity": "error", "message": f"node_type {nt.get('name')}: {exc}"})
            for cname, ref in (m.get("commands") or {}).items():
                try:
                    _resolve(ref, plug.path)
                except Exception as exc:  # noqa: BLE001
                    issues.append({"plugin": name, "severity": "error", "message": f"command {cname}: {exc}"})
            if plug.entry:
                try:
                    _resolve(plug.entry, plug.path)
                except Exception as exc:  # noqa: BLE001
                    issues.append({"plugin": name, "severity": "error", "message": f"entry: {exc}"})
            if plug.enabled:
                for tpl_name in (m.get("templates") or {}):
                    tpl = self._templates.get(tpl_name)
                    if tpl:
                        spec = copy.deepcopy(tpl)
                        for meta_k in ("desc", "desc_en", "input", "cat", "_plugin"):
                            spec.pop(meta_k, None)
                        try:
                            dsl.build_graph(spec).compile()
                        except Exception as exc:  # noqa: BLE001
                            issues.append({
                                "plugin": name,
                                "severity": "error",
                                "message": f"template {tpl_name} failed compile: {exc}",
                            })
        return {"ok": len(issues) == 0, "checked": checked, "issues": issues}


# ---------------------------------------------------------------------------
# Bundle packing & Zip-Slip safe extraction helpers
# ---------------------------------------------------------------------------
_SKIP_NAMES = {"__pycache__", ".DS_Store", ".git", ".pytest_cache"}


def _copy_plugin_tree(src: str, dst: str) -> None:
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in _SKIP_NAMES]
        rel = os.path.relpath(root, src)
        out_dir = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(out_dir, exist_ok=True)
        for fn in files:
            if fn.endswith((".pyc", ".pyo")) or fn in _SKIP_NAMES:
                continue
            shutil.copy2(os.path.join(root, fn), os.path.join(out_dir, fn))


def _extract_zip_safely(fp: Any, dest: str) -> None:
    dest_real = os.path.realpath(dest)
    with zipfile.ZipFile(fp, "r") as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/"):
                raise PluginError(f"unsafe archive path: {info.filename!r}")
            target = os.path.realpath(os.path.join(dest_real, name))
            if not (target == dest_real or target.startswith(dest_real + os.sep)):
                raise PluginError(f"archive path escapes destination: {info.filename!r}")
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
            else:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with zf.open(info, "r") as src_f, open(target, "wb") as out_f:
                    shutil.copyfileobj(src_f, out_f)


def _find_manifest_root(stage: str) -> str:
    if os.path.isfile(os.path.join(stage, "plugin.json")):
        return stage
    entries = [e for e in os.listdir(stage) if not e.startswith(".")]
    if len(entries) == 1:
        sub = os.path.join(stage, entries[0])
        if os.path.isdir(sub) and os.path.isfile(os.path.join(sub, "plugin.json")):
            return sub
    raise PluginError("plugin archive must contain plugin.json at root (or inside a single top-level folder)")


def pack_plugin(src_dir: str, out_path: str | None = None) -> dict[str, Any]:
    """Validate and bundle a plugin directory into a distributable ``.lenspkg`` zip."""
    src_abs = os.path.abspath(src_dir)
    mpath = os.path.join(src_abs, "plugin.json")
    if not os.path.isfile(mpath):
        raise PluginError(f"no plugin.json found in {src_abs}")
    with open(mpath, encoding="utf-8") as fh:
        manifest = json.load(fh)
    plug = Plugin(manifest, mpath, source="user")

    # Verify declared local python refs and template paths before bundling
    for ref in list((manifest.get("tools") or {}).values()) + list((manifest.get("commands") or {}).values()) + list(plug.hooks.values()):
        _resolve(ref, mpath)
    for nt in (manifest.get("node_types") or []):
        _resolve(nt["ref"], mpath)
    if plug.entry:
        _resolve(plug.entry, mpath)
    for tname, tval in (manifest.get("templates") or {}).items():
        if isinstance(tval, str) and not os.path.isfile(os.path.join(src_abs, tval)):
            raise PluginError(f"template {tname!r} file missing: {tval}")

    if not out_path:
        out_path = os.path.join(os.getcwd(), f"{plug.name}-{plug.version}.lenspkg")
    out_abs = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)

    files_sha: dict[str, str] = {}
    with zipfile.ZipFile(out_abs, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(src_abs):
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_NAMES)
            for fn in sorted(files):
                if fn.endswith((".pyc", ".pyo")) or fn in _SKIP_NAMES:
                    continue
                full = os.path.join(root, fn)
                arc = os.path.relpath(full, src_abs).replace("\\", "/")
                with open(full, "rb") as rf:
                    raw = rf.read()
                files_sha[arc] = hashlib.sha256(raw).hexdigest()
                zf.writestr(arc, raw)
        zf.writestr(
            "_bundle.json",
            json.dumps(
                {"name": plug.name, "version": plug.version, "kind": plug.kind, "sha256": files_sha},
                ensure_ascii=False,
                indent=2,
            ),
        )
    return {
        "name": plug.name,
        "version": plug.version,
        "path": out_abs,
        "files": len(files_sha),
        "bytes": os.path.getsize(out_abs),
    }


_REG: PluginRegistry | None = None


def registry() -> PluginRegistry:
    global _REG
    if _REG is None:
        _REG = PluginRegistry()
        _REG.scan()
    return _REG
