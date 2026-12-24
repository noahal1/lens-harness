"""Studio session commands for plugins and conversation variables.

Split out of :mod:`lens_harness.studio` to keep the core session/run logic
readable. The handlers are mixed into :class:`StudioSession` so ``handle``
still dispatches ``_cmd_<name>`` uniformly.
"""

from __future__ import annotations

from typing import Any


class PluginCommandsMixin:
    """``_cmd_vars*`` and ``_cmd_plugin*`` commands, mixed into StudioSession."""

    # -- conversation variables (UI: settings → plugins → 会话变量) ------------
    def _cmd_vars(self, payload: dict) -> dict:
        """List persisted conversation variables for the manager panel."""
        from .dsl import load_vars, vars_path
        vars_now = load_vars()
        return {"ok": True, "vars": vars_now, "path": vars_path(),
                "spec": self.spec, "runs": self.runs}

    def _cmd_var_set(self, payload: dict) -> dict:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("var_set 需要 name 字段")
        from .dsl import load_vars, save_vars
        vars_now = load_vars()
        vars_now[name] = payload.get("value", "")
        save_vars(vars_now)
        self.say("user", f"var_set {name}")
        return self._ok(f"会话变量 **{name}** 已更新。")

    def _cmd_var_delete(self, payload: dict) -> dict:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("var_delete 需要 name 字段")
        from .dsl import load_vars, save_vars
        vars_now = load_vars()
        if name in vars_now:
            del vars_now[name]
            save_vars(vars_now)
        self.say("user", f"var_delete {name}")
        return self._ok(f"会话变量 **{name}** 已删除。")

    # -- DSH plugin lifecycle (list / inspect / toggle / install / uninstall / reload / doctor / config) --
    def _cmd_plugins(self, payload: dict) -> dict:
        """List installed plugins (DSH-style capability packs)."""
        from .plugins import registry
        reg = registry()
        return {
            "ok": True,
            "plugins": reg.listing(),
            "widgets": reg.widgets(),
            "commands": sorted(reg.commands().keys()),
            "errors": reg.load_errors(),
            "spec": self.spec,
            "runs": self.runs,
        }

    def _cmd_plugin_info(self, payload: dict) -> dict:
        """One plugin's full manifest + effect ledger (dsh plugin inspect)."""
        from .plugins import registry
        name = str(payload.get("name") or "")
        reg = registry()
        try:
            info = reg.inspect_plugin(name)
        except KeyError:
            raise ValueError(
                f"未知插件 {name!r}；可用：{[p['name'] for p in reg.listing()]}"
            ) from None
        out = self._ok(info["manifest"])
        out["plugin"] = info
        return out

    def _cmd_plugin_toggle(self, payload: dict) -> dict:
        name = str(payload.get("name") or "")
        enabled = bool(payload.get("enabled"))
        cascade = bool(payload.get("cascade"))
        from .plugins import registry
        reg = registry()
        try:
            changed = reg.set_enabled(name, enabled, cascade=cascade)
        except KeyError:
            raise ValueError(
                f"未知插件 {name!r}；可用：{[p['name'] for p in reg.listing()]}"
            ) from None
        self.say("user", f"plugin_toggle {name}={enabled}")
        plug = reg.plugins[name]
        extra_note = f"（级联变更：{', '.join(changed)}）" if len(changed) > 1 else ""
        note = (
            f"插件已启用：**{name}**{extra_note}\n{plug.desc}"
            if enabled
            else f"插件已停用：**{name}**{extra_note}（其工具、模板与命令已通过 Effect 回滚卸载）"
        )
        out = self._ok(note)
        out["changed"] = changed
        out["plugins"] = reg.listing()
        return out

    def _cmd_plugin_install(self, payload: dict) -> dict:
        """Install a ``.lenspkg``/``.zip`` (base64 upload or local path) or directory."""
        import base64
        from .plugins import registry
        reg = registry()
        b64 = payload.get("archive_b64")
        local_path = str(payload.get("path") or "").strip()
        filename = str(payload.get("filename") or "bundle.lenspkg")
        if b64:
            raw = base64.b64decode(str(b64))
            info = reg.install(raw, filename=filename)
        elif local_path:
            info = reg.install(local_path)
        else:
            raise ValueError("plugin_install 需要 archive_b64（.lenspkg/.zip）或本地 path")
        self.say("user", f"plugin_install {info['name']}@{info['version']}")
        prov = info.get("provides") or {}
        summary = (
            f"已安装并激活插件：**{info['name']}** v{info['version']}（{info['effects']} 个可逆 Effect："
            f"工具 {len(prov.get('tools', []))} / 节点 {len(prov.get('node_types', []))} / "
            f"模板 {len(prov.get('templates', []))} / 命令 {len(prov.get('commands', []))}）。"
        )
        out = self._ok(summary)
        out["plugin"] = info
        out["plugins"] = reg.listing()
        return out

    def _cmd_plugin_uninstall(self, payload: dict) -> dict:
        """Uninstall a user-installed plugin after reversing its Effect ledger."""
        from .plugins import registry
        name = str(payload.get("name") or "").strip()
        cascade = bool(payload.get("cascade"))
        if not name:
            raise ValueError("plugin_uninstall 需要 name 字段")
        reg = registry()
        try:
            res = reg.uninstall(name, cascade=cascade)
        except KeyError:
            raise ValueError(f"未知插件 {name!r}") from None
        self.say("user", f"plugin_uninstall {name}")
        out = self._ok(f"已卸载用户插件：**{name}**（所有注册项已逆序回滚）。")
        out["result"] = res
        out["plugins"] = reg.listing()
        return out

    def _cmd_plugin_reload(self, payload: dict) -> dict:
        """Rescan all plugin directories and reload active packs."""
        from .plugins import registry
        reg = registry()
        loaded = reg.reload()
        self.say("user", "plugin_reload")
        out = self._ok(f"已重新扫描并激活 {len(loaded)} 个插件：{', '.join(loaded) or '无'}。")
        out["plugins"] = reg.listing()
        out["errors"] = reg.load_errors()
        return out

    def _cmd_plugin_doctor(self, payload: dict) -> dict:
        """Audit installed plugins (manifest refs, injects, template compilation)."""
        from .plugins import registry
        report = registry().doctor()
        msg = (
            f"插件体检通过：共检查 {report['checked']} 个插件，0 项异常。"
            if report["ok"]
            else f"插件体检发现 {len(report['issues'])} 项问题："
            + "；".join(f"{x['plugin']}: {x['message']}" for x in report["issues"][:5])
        )
        out = self._ok(msg)
        out["doctor"] = report
        return out

    def _cmd_plugin_config(self, payload: dict) -> dict:
        """Update persisted per-plugin configuration."""
        from .plugins import registry
        name = str(payload.get("name") or "").strip()
        patch = payload.get("config")
        if not name or not isinstance(patch, dict):
            raise ValueError("plugin_config 需要 name 和 config 对象")
        cfg = registry().set_config(name, patch)
        self.say("user", f"plugin_config {name}")
        out = self._ok(f"已更新插件 **{name}** 的配置并热重激活。")
        out["config"] = cfg
        out["plugins"] = registry().listing()
        return out

