"""Studio: a conversational orchestration workbench on top of the ordinary kernel.

One session lives in process memory (single user, by design — see DESIGN §10,
"Studio 的写路径边界"). The chat stream carries *structured commands*, not free
text: every command mutates the JSON spec, the spec compiles through the same
:dfunc:`lens_harness.dsl.build_graph` the CLI uses, and every run writes the
same trace/checkpoint artifacts as `lens run --graph`. Studio has no executor
of its own — that is the whole point: the panel and the CLI cannot diverge.

Command envelope (POST /api/studio)::

    {"cmd": "init" | "add_node" | "set_node" | "remove_node" | "set_entry"
           | "set_edge" | "remove_edge" | "run" | "get_spec" | "reset",
     ...}

Every response is appended to the chat as an assistant message; failures carry
the real error text (SpecError, GraphError) verbatim — a mistake must be
visible where the user is typing, not swallowed.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
import urllib.request
from typing import Any

from . import dsl
from . import runs

#: Where studio runs write their traces. One dir per session, cleaned up with
#: the process (it is memory state anyway).
TRACE_DIR = "traces/studio"

#: Commands that may reference builtin node templates.
NODE_TYPES = ("llm", "tool_loop", "interrupt", "python",
              "transform", "map", "subgraph")

from .studio_plugins import PluginCommandsMixin
from .studio_templates import (
    LEARNING_PATH as _LEARNING_PATH,
    TEMPLATES as _TEMPLATES,
    template_card_meta as _template_card_meta,
)


class StudioSession(PluginCommandsMixin):
    """One user's orchestration state. Not thread-safe beyond a coarse lock."""

    def __init__(self, trace_dir: str = TRACE_DIR):
        self.lock = threading.Lock()
        self.trace_dir = trace_dir
        self.spec: dict[str, Any] | None = None
        self.messages: list[dict[str, str]] = []
        self.runs: list[dict[str, Any]] = []
        self.default_input: dict[str, Any] = {}
        # Front-end supplied model config (DESIGN §10: memory session, single
        # user, no auth). The key never leaves this process except into the
        # provider request; it is never echoed back into the chat stream.
        self.llm_provider: str | None = None
        self.llm_model: str | None = None
        self.llm_key: str | None = None
        self.real_llm: bool = False  # 「接入真实模型」开关：mock 节点(kind-llm)切真 LLM
        self._load_llm_config()  # survives page refresh AND service restarts

    # -- llm config persistence ------------------------------------------
    # The key lives on the server disk (0600), NOT in the browser — the page
    # refreshes must not cost a re-setup, and deploys restart the process.
    # It is never echoed into the chat stream or any API response.
    def _llm_config_path(self) -> str:
        os.makedirs(self.trace_dir, exist_ok=True)
        return os.path.join(self.trace_dir, ".llm-config.json")

    def _load_llm_config(self) -> None:
        path = self._llm_config_path()
        try:
            with open(path, encoding="utf-8") as fh:
                rec = json.load(fh)
            self.llm_provider = rec.get("provider") or None
            self.llm_model = rec.get("model") or None
            self.llm_key = rec.get("key") or None
            self.real_llm = bool(rec.get("real_llm"))
            # custom providers are registered in-process at set_llm time; the
            # config file outlives the process, so re-register at boot or the
            # persisted provider name resolves to nothing after a restart.
            base = rec.get("base_url")
            from .llm import PROVIDERS
            self._llm_orphan = bool(
                self.llm_provider and not base
                and self.llm_provider not in PROVIDERS)
            if self.llm_provider and base:
                from .llm import all_providers, register_provider
                if self.llm_provider not in all_providers():
                    register_provider(self.llm_provider, base)
        except (OSError, ValueError):
            pass  # no config yet / unreadable → mock

    def _save_llm_config(self) -> None:
        path = self._llm_config_path()
        rec = {"provider": self.llm_provider, "model": self.llm_model,
               "key": self.llm_key, "real_llm": self.real_llm,
               "ts": time.time()}
        if self.llm_provider:
            from .llm import PROVIDERS, all_providers
            p = all_providers().get(self.llm_provider)
            if p and self.llm_provider not in PROVIDERS:
                rec["base_url"] = p.get("base_url")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(rec, fh, ensure_ascii=False)
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    def _clear_llm_config(self) -> None:
        try:
            os.remove(self._llm_config_path())
        except OSError:
            pass

    # -- chat ------------------------------------------------------------
    def say(self, role: str, text: str, extra: dict | None = None) -> dict:
        msg = {"role": role, "text": text, "ts": time.time()}
        if extra:
            msg.update(extra)
        self.messages.append(msg)
        return msg

    def _ok(self, text: str, **extra) -> dict:
        self.say("assistant", text, extra)
        return {"ok": True, "messages": self.messages[-1:], "spec": self.spec,
                "runs": self.runs, "cur": getattr(self, "cur_template", None)}

    def _fail(self, err: Exception, context: str) -> dict:
        self.say("assistant", f"{context}失败：{err}",
                 {"error": True, "context": context})
        return {"ok": False, "messages": self.messages[-1:], "spec": self.spec,
                "execution": runs.execution_configuration(
                    self.spec, provider=self.llm_provider, model=self.llm_model,
                    real_llm=self.real_llm)}

    # -- commands ----------------------------------------------------------
    def handle(self, payload: dict[str, Any]) -> dict:
        cmd = payload.get("cmd")
        with self.lock:
            try:
                handler = getattr(self, "_cmd_" + str(cmd), None)
                if handler is not None:
                    reply = handler(payload)
                    reply["execution"] = runs.execution_configuration(
                        self.spec, provider=self.llm_provider, model=self.llm_model,
                        real_llm=self.real_llm)
                    return reply
                from .plugins import registry
                plug_cmd = registry().commands().get(str(cmd))
                if plug_cmd is not None:
                    reply = plug_cmd(payload, self)
                    reply["execution"] = runs.execution_configuration(
                        self.spec, provider=self.llm_provider, model=self.llm_model,
                        real_llm=self.real_llm)
                    return reply
                return self._fail(ValueError(
                    f"不认识这个指令 {cmd!r}。可在左侧选模板开始、"
                    "直接打字运行、或展开「高级」面板查看可用命令。"), cmd or "?")
            except Exception as exc:  # noqa: BLE001 - errors go to the chat
                return self._fail(exc, cmd or "?")

    def _require_spec(self) -> dict[str, Any]:
        if self.spec is None:
            raise ValueError(
                "还没有创建编排。先在左侧「模板」里选一个开始"
                "（或点输入框上方的编排芯片）。")
        return self.spec

    @staticmethod
    def _all_templates() -> dict[str, dict[str, Any]]:
        """Built-in templates merged with templates contributed by enabled plugins."""
        from .plugins import registry
        out = dict(_TEMPLATES)
        for name, spec in registry().templates().items():
            if name not in out:
                out[name] = spec
        return out

    def _cmd_init(self, payload: dict) -> dict:
        name = payload.get("template", "sequential")
        saved_path = os.path.join(self._saved_dir(), f"{self._safe_name(name)}.json") \
            if name else ""
        if name and os.path.isfile(saved_path):
            with open(saved_path, encoding="utf-8") as fh:
                rec = json.load(fh)
            spec = copy.deepcopy(rec["spec"])
            spec.pop("desc", None); spec.pop("input", {}); spec.pop("desc_en", None); spec.pop("cat", None); spec.pop("_plugin", None)
            self.default_input = rec.get("input") or {}
            self.spec = spec
            self.cur_template = name
            self.runs = []
            self.say("user", f"init template={name}")
            return self._ok(f"已载入保存的编排：**{name}**\n{rec.get('desc', '')}"
                            f"\n（{len(spec.get('nodes') or {})} 个节点，入口 {spec.get('entry')}）")
        all_tpls = self._all_templates()
        if name not in all_tpls:
            raise ValueError(f"没有叫 {name!r} 的模板。看看左侧模板列表，"
                             f"可用：{', '.join(sorted(all_tpls))}")
        self.cur_template = name
        spec = copy.deepcopy(all_tpls[name])
        # desc / input / cat / _plugin are studio metadata, not spec fields — keep
        # them out of the JSON the user exports, or build_graph would reject them.
        desc, default_input = spec.pop("desc", ""), spec.pop("input", {})
        spec.pop("desc_en", None)
        spec.pop("cat", None)
        spec.pop("_plugin", None)
        self.default_input = default_input
        self.spec = spec
        self.runs = []
        self.say("user", f"init template={name}")
        note = f"已创建编排：**{name}**\n{desc}\n（{len(spec['nodes'])} 个节点，入口 {spec['entry']}）"
        return self._ok(note)

    def _cmd_templates(self, payload: dict) -> dict:
        """List built-in + active plugin + saved templates with learning-path metadata."""
        ov = self._load_overrides()
        all_tpls = self._all_templates()
        listing = {}
        for name, t in all_tpls.items():
            meta = _template_card_meta(name, t)
            listing[name] = {
                "desc": t.get("desc", ""),
                "desc_en": t.get("desc_en", ""),
                "cat": t.get("cat", ""),
                "input": t.get("input", {}),
                "plugin": t.get("_plugin"),
                "saved": False,
                **meta,
            }
        for name, o in ov.items():
            if name in listing:
                disp = {k: v for k, v in o.items() if v}
                target = disp.get("name") or name
                entry = listing.pop(name)
                entry.update(disp)
                listing[target] = entry
        d = self._saved_dir()
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".json"):
                try:
                    with open(os.path.join(d, fn), encoding="utf-8") as fh:
                        r = json.load(fh)
                    sp = r.get("spec") or {}
                    meta = _template_card_meta(r["name"], sp)
                    listing[r["name"]] = {
                        "desc": r.get("desc", ""),
                        "desc_en": r.get("desc", ""),
                        "input": r.get("input", {}),
                        "saved": True,
                        **meta,
                    }
                except Exception:  # noqa: BLE001
                    continue
        return {
            "ok": True,
            "templates": listing,
            "learning_path": _LEARNING_PATH,
            "spec": self.spec,
            "runs": self.runs,
            "cur": getattr(self, "cur_template", None),
        }

    def _cmd_edit_template(self, payload: dict) -> dict:
        """Rename/relabel a BUILT-IN template's display fields: {name, set_name?,
        desc?, desc_en?, cat?}. Renames point `name` at a new key; the original
        stays runnable and the override lives in template_overrides.json."""
        name = payload.get("name")
        if name not in _TEMPLATES:
            raise ValueError(f"没有叫 {name!r} 的内置模板")
        ov = self._load_overrides()
        o = ov.get(name) or {}
        new_name = str(payload.get("set_name") or "").strip()
        if new_name and new_name != name:
            if new_name in _TEMPLATES or any(
                    (ov.get(k) or {}).get("name") == new_name for k in ov):
                raise ValueError(f"模板名 {new_name!r} 已被占用")
            o["name"] = new_name  # overrides stay keyed by the ORIGINAL id
        for k in ("desc", "desc_en", "cat"):
            v = payload.get(k)
            if isinstance(v, str) and v.strip():
                o[k] = v.strip()
        if o:
            ov[name] = o
        self._save_overrides(ov)
        self.say("user", f"已更新模板「{name}」的展示信息")
        return {"ok": True, "overrides": ov}

    def _cmd_reset(self, payload: dict) -> dict:
        self.spec = None
        self.runs = []
        self.say("user", "reset")
        return self._ok("会话已清空。")

    def _cmd_set_llm(self, payload: dict) -> dict:
        """Point the session at a real provider: {"cmd":"set_llm",
        "provider":"deepseek", "model":"deepseek-chat", "key":"sk-..."}.

        Also accepts {"cmd":"set_llm", "clear": true} to go back to the
        template's built-in mock. The key is held in memory only and never
        echoed back.
        """
        if payload.get("clear"):
            self.llm_provider = self.llm_model = self.llm_key = None
            self._clear_llm_config()
            self.say("user", "set_llm clear")
            return self._ok("已切回模板内置 mock 模型。")
        provider = str(payload.get("provider") or "").strip()
        model = str(payload.get("model") or "").strip()
        key = str(payload.get("key") or "").strip()
        from .llm import all_providers, register_provider
        custom_base = str(payload.get("base_url") or "").strip()
        if provider not in all_providers() and custom_base:
            register_provider(provider, custom_base)  # user-defined provider
            self._custom_base_url = custom_base
        if provider not in all_providers():
            raise ValueError(
                f"厂商 {provider!r} 不认识。在下拉里选一个，"
                "或选「自定义厂商」并填 base_url。")
        if not model:
            raise ValueError("缺 model，如 deepseek-chat / gpt-4o-mini / kimi-k2")
        if provider != "ollama" and not key:
            raise ValueError("缺 key。粘贴该厂商的 API key（ollama 本地无需）")
        self.llm_provider, self.llm_model, self.llm_key = provider, model, key
        self._save_llm_config()
        self.say("user", f"set_llm provider={provider} model={model} key=***")
        return self._ok(
            f"模型已切换：**{provider}:{model}**（key 已保存在服务器本地，"
            "不会回显；刷新页面、重启服务后仍然生效）")

    def _cmd_real_llm(self, payload: dict) -> dict:
        """Toggle the「接入真实模型」switch: {"cmd":"real_llm","on":true}.

        When on AND a provider is configured, template nodes that merely wear
        the llm label (type python, kind llm) run as real LLM calls using the
        template's real_llm system prompts. Off (or no provider) = mock.
        """
        on = bool(payload.get("on"))
        if on and not self.llm_provider:
            return {"ok": False, "messages": [{"role": "assistant", "text": "先在设置里配置模型（provider + key），再打开「接入真实模型」。", "error": True}]}
        self.real_llm = on
        self._save_llm_config()
        self.say("user", f"real_llm {'on' if on else 'off'}")
        if on:
            return self._ok("已接入真实模型：模板里标为 LLM 的节点现在会真的调用模型（其余确定性节点保持不变）。")
        return self._ok("已切回内置 mock：所有节点确定性运行，方便看结构。")

    def _cmd_providers(self, payload: dict) -> dict:
        """List built-in + user-defined providers (base URLs only, no keys)."""
        from .llm import all_providers, CUSTOM_PROVIDERS
        provs = [{"name": n, "base_url": v["base_url"],
                  "custom": n in CUSTOM_PROVIDERS}
                 for n, v in sorted(all_providers().items())]
        return {"ok": True, "providers": provs, "spec": self.spec, "runs": self.runs}

    def _cmd_llm_models(self, payload: dict) -> dict:
        """Fetch the provider's live model list via GET <base>/models.

        Uses the key already saved in this session (set_llm first). Optional
        payload overrides: {"provider": "...", "key": "..."} — a key passed
        here is used for this request only and never stored or echoed.
        """

        from .llm import all_providers, register_provider

        provider = str(payload.get("provider") or self.llm_provider or "").strip()
        base_url = str(payload.get("base_url") or "").strip()
        if provider not in all_providers() and base_url:
            register_provider(provider or "custom", base_url)
        if provider not in all_providers():
            raise ValueError(
                f"厂商 {provider!r} 不认识。在下拉里选一个，"
                "或选「自定义厂商」并填 base_url。")
        key = str(payload.get("key") or "").strip() or self.llm_key
        if provider != "ollama" and not key:
            raise ValueError(
                "先在设置里保存该厂商的 API key，才能拉取模型列表")
        base = all_providers()[provider]["base_url"].rstrip("/")
        req = urllib.request.Request(
            base + "/models",
            headers={"Authorization": "Bearer " + (key or "ollama")})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.load(resp)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(
                f"拉取 {provider} 模型列表失败：{exc}（检查 key/网络；"
                "也可以手动填模型名）") from exc
        data = body.get("data") if isinstance(body, dict) else body
        ids = []
        for m in data or []:
            mid = m.get("id") if isinstance(m, dict) else str(m)
            if mid:
                ids.append(str(mid))
        return {"ok": True, "messages": [], "provider": provider,
                "models": ids}

    def _cmd_llm_status(self, payload: dict) -> dict:
        """What model will the next run use? Key never returned."""
        from .llm import all_providers
        if self.llm_provider:
            return {"ok": True,
                    "real_llm": self.real_llm,
                    "llm": {"provider": self.llm_provider,
                            "model": self.llm_model, "key_set": True,
                            "persisted": True,
                            **({"stale": True,
                                "hint": "这个自定义厂商是在旧进程里注册的，重启后找不到它的接口地址了。请在设置里重新填一次接口地址（base_url），key 还在不用重填。"}
                               if getattr(self, "_llm_orphan", False) else {})},
                    "providers": sorted(all_providers())}
        return {"ok": True, "llm": None, "providers": sorted(all_providers())}

    def _cmd_get_spec(self, payload: dict) -> dict:
        spec = self._require_spec()
        self.say("user", "get_spec")
        result = self._ok("当前 spec：\n```json\n"
                        + json.dumps(spec, ensure_ascii=False, indent=2)
                        + "\n```")
        result["input"] = self.default_input or {}
        return result

    def _cmd_add_node(self, payload: dict) -> dict:
        base = self._require_spec()
        name, cfg = payload.get("name"), payload.get("node")
        if not name or not isinstance(cfg, dict) or "type" not in cfg:
            raise ValueError('需要 {"name": "...", "node": {"type": "llm"|...}}；'
                             f"节点类型：{NODE_TYPES}")
        if str(cfg["type"]) not in NODE_TYPES:
            raise ValueError(f"节点类型 {cfg['type']!r} 不认识；可用：{NODE_TYPES}")
        if name in base["nodes"]:
            raise ValueError(f"节点 {name!r} 已存在，用 set_node 覆盖")
        self.say("user", f"add_node {name} type={cfg['type']}")
        draft = copy.deepcopy(base)
        draft["nodes"][str(name)] = copy.deepcopy(cfg)
        # A compiling spec needs every node to have an outgoing edge, and the
        # gate only commits compiling drafts: a freshly added node starts out
        # terminal (to __end__) until the caller rewires it with set_edge.
        auto_edge = str(name) not in (draft.get("edges") or {})
        if auto_edge:
            draft.setdefault("edges", {})[str(name)] = "__end__"
        note = f"已添加节点 {name!r}（{cfg['type']}）"
        if auto_edge:
            note += "（默认接 __end__，可用 set_edge 改）"
        return self._commit_spec(draft, note)

    def _cmd_set_node(self, payload: dict) -> dict:
        base = self._require_spec()
        name, cfg = payload.get("name"), payload.get("node")
        if not name or not isinstance(cfg, dict):
            raise ValueError('需要 {"name": "...", "node": {...完整节点配置...}}')
        if name not in base["nodes"]:
            raise ValueError(f"节点 {name!r} 不存在，用 add_node 添加")
        self.say("user", f"set_node {name}")
        draft = copy.deepcopy(base)
        draft["nodes"][str(name)] = copy.deepcopy(cfg)
        return self._commit_spec(draft, f"已更新节点 {name!r}")

    def _cmd_remove_node(self, payload: dict) -> dict:
        base = self._require_spec()
        name = payload.get("name")
        if name not in base.get("nodes", {}):
            raise ValueError(f"节点 {name!r} 不存在")
        self.say("user", f"remove_node {name}")
        draft = copy.deepcopy(base)
        del draft["nodes"][name]
        draft["edges"].pop(name, None)
        for src, tgt in list(draft["edges"].items()):
            if tgt == name:
                del draft["edges"][src]
            elif isinstance(tgt, dict):
                then = tgt.get("then", {})
                for k, v in list(then.items()):
                    if v == name:
                        del then[k]
        return self._commit_spec(draft, f"已删除节点 {name!r} 及其关联边")

    def _cmd_set_entry(self, payload: dict) -> dict:
        base = self._require_spec()
        entry = payload.get("entry")
        if entry not in base.get("nodes", {}):
            raise ValueError(f"{entry!r} 不是已声明的节点")
        self.say("user", f"set_entry {entry}")
        draft = copy.deepcopy(base)
        draft["entry"] = entry
        return self._commit_spec(draft, f"入口改为 {entry!r}")

    def _cmd_set_edge(self, payload: dict) -> dict:
        base = self._require_spec()
        src, tgt = payload.get("from"), payload.get("to")
        if not src:
            raise ValueError('需要 {"from": "节点", "to": "节点" | "__end__"'
                             ' | {"condition": ..., "then": {...}}}')
        self.say("user", f"set_edge {src} → {json.dumps(tgt, ensure_ascii=False)}")
        draft = copy.deepcopy(base)
        if tgt is None:
            draft["edges"].pop(src, None)
        else:
            draft["edges"][str(src)] = copy.deepcopy(tgt)
        tgt_txt = "?" if tgt is None else (tgt if isinstance(tgt, str) else "条件分支")
        return self._commit_spec(draft, f"已设置边 {src!r} → {tgt_txt}")

    def _cmd_remove_edge(self, payload: dict) -> dict:
        base = self._require_spec()
        src = payload.get("from")
        if src not in base.get("edges", {}):
            raise ValueError(f"{src!r} 没有出边")
        self.say("user", f"remove_edge {src}")
        draft = copy.deepcopy(base)
        del draft["edges"][src]
        return self._commit_spec(draft, f"已删除 {src!r} 的出边")

    @staticmethod
    def _spec_diff(old: dict | None, new: dict) -> str:
        """Plain-language summary of what a spec-editing command changed."""
        if not old:
            return ""
        lines = []
        o_n, n_n = old.get("nodes") or {}, new.get("nodes") or {}
        for nm in sorted(set(n_n) - set(o_n)):
            lines.append(f"+ 节点 {nm}（{n_n[nm].get('type')}）")
        for nm in sorted(set(o_n) - set(n_n)):
            lines.append(f"- 节点 {nm}")
        for nm in sorted(set(o_n) & set(n_n)):
            if o_n[nm] != n_n[nm]:
                lines.append(f"~ 节点 {nm} 已更新")
        o_e, n_e = old.get("edges") or {}, new.get("edges") or {}
        for e in sorted(set(n_e) - set(o_e)):
            t = n_e[e]
            tgt = t if isinstance(t, str) else "条件分支"
            lines.append(f"+ 边 {e} → {tgt}")
        for e in sorted(set(o_e) - set(n_e)):
            lines.append(f"- 边 {e}")
        for e in sorted(set(o_e) & set(n_e)):
            if o_e[e] != n_e[e]:
                lines.append(f"~ 边 {e} 已改")
        if old.get("entry") != new.get("entry"):
            lines.append(f"~ 入口 → {new.get('entry')}")
        o_c, n_c = old.get("state") or {}, new.get("state") or {}
        for c in sorted(set(n_c) - set(o_c)):
            lines.append(f"+ 通道 {c}")
        if not lines:
            return ""
        return "\n".join(lines)

    def _validate_compiled(self, spec: dict) -> dict:
        """Compile-time check shared by validate_spec and the spec commit gate.

        The graph is built with the same parameters the canvas validator uses,
        so the gate accepts exactly the drafts validate_spec calls valid.
        Never raises; ``valid`` reports the outcome and ``error`` the message.
        """
        clean = copy.deepcopy(spec)
        for k in ("desc", "desc_en", "input"):
            clean.pop(k, None)
        try:
            g = dsl.build_graph(
                clean,
                llm_spec=f"{self.llm_provider}:{self.llm_model}" if self.llm_provider else None,
                spec_dir=runs.SPEC_DIR,
                trace_dir=self.trace_dir,
            )
            g.compile()
        except Exception as exc:  # noqa: BLE001
            err = str(exc)
            m = re.search(r"\b(?:nodes|edges)\.([A-Za-z0-9_-]+)", err)
            return {
                "ok": False,
                "valid": False,
                "error": err,
                "node": m.group(1) if m else None,
            }
        return {
            "ok": True,
            "valid": True,
            "nodes": len(clean.get("nodes") or {}),
            "channels": len(clean.get("state") or {}),
        }

    def _commit_spec(self, draft: dict, note: str,
                     default_input: dict | None = None) -> dict:
        """Adopt a spec draft only after it passes the validate_spec compile check.

        Write commands never edit the live spec in place: a rejected draft
        leaves the last committed spec (and its default inputs) untouched.
        On success the plain-language diff of the change is appended to *note*.
        """
        check = self._validate_compiled(draft)
        if not check["valid"]:
            raise dsl.SpecError(check["error"])
        diff = self._spec_diff(self.spec or {}, draft)
        self.spec = draft
        if default_input is not None:
            self.default_input = default_input
        return self._ok(note + ("\n" + diff if diff else ""))

    @staticmethod
    def _natural_input(spec: dict, inputs: dict) -> dict:
        """Map a bare user message onto the orchestration's input channel.

        The composer is plain chat — the user types text, not JSON. If the
        frontend sent {"question": ...} (or we fall back to the default input)
        and `question` is not a declared channel, rename it to the FIRST
        declared state channel so any template runs from the user's words.
        Explicit multi-field JSON input passes through untouched.
        """
        if not inputs:
            return inputs
        declared = spec.get("state") or {}
        if not declared:
            return inputs
        if set(inputs) == {"question"} and "question" not in declared:
            # an INPUT channel is one no node writes via a transform `set`
            written = set()
            for cfg in (spec.get("nodes") or {}).values():
                written |= set(cfg.get("set") or {})
            # An llm ``python`` mock (kind=llm) is replaced by a real llm node
            # in real_llm mode, which always writes `messages`/`steps`/`answer`.
            # A template whose only str input is a python mock (reflection's
            # `write -> draft`) therefore declares no usable input channel for
            # a bare chat string; map the text to the mock's own answer channel
            # (the real_llm entry's answer_channel) when one exists.
            mocks = {}
            for name, cfg in (spec.get("nodes") or {}).items():
                if isinstance(cfg, dict) and cfg.get("kind") == "llm":
                    mocks[name] = cfg
            real = spec.get("real_llm") or {}
            for name in mocks:
                ch = (real.get(name) or {}).get("answer_channel")
                if ch and ch in declared:
                    return {ch: inputs["question"]}
            for name, cfg in mocks.items():
                ch = cfg.get("answer_channel")
                if ch and ch in declared:
                    return {ch: inputs["question"]}
            def is_text_channel(c: str) -> bool:
                # a str channel accepts chat text; list/add reducers would try
                # to concatenate a string onto a list and crash the run
                decl = declared[c]
                base = decl[0] if isinstance(decl, list) else decl
                return base == "str"
            candidates = [c for c in sorted(declared)
                          if c not in written and is_text_channel(c)]
            if not candidates:
                candidates = [c for c in sorted(declared) if is_text_channel(c)]
            first = candidates[0] if candidates else sorted(declared)[0]
            return {first: inputs["question"]}
        return inputs

    def _cmd_run(self, payload: dict) -> dict:
        spec = self._require_spec()
        raw_input = payload.get("input")
        if isinstance(raw_input, str):
            raw_input = {"question": raw_input}
        inputs = self._natural_input(spec, raw_input or {})
        inputs = {**(self.default_input or {}), **inputs}
        self.say("user", f"run input={json.dumps(inputs, ensure_ascii=False)}")
        os.makedirs(self.trace_dir, exist_ok=True)
        result, trace_path, record = runs.run_spec(
            spec, inputs, trace_dir=self.trace_dir,
            provider=self.llm_provider, model=self.llm_model,
            key=self.llm_key, real_llm=self.real_llm)
        self.runs.append(record)
        line = runs.format_result_line(result, trace_path)
        self.say("assistant", line, {"run": record})
        reply = {"ok": result.status == "complete", "status": result.status,
                 "messages": self.messages[-1:],
                 "spec": self.spec, "runs": self.runs, "trace": trace_path,
                 "run_id": result.run_id}
        if result.status == "interrupted":
            # Human approval gate: surface the pending question as a dedicated
            # message so the UI can render approve/reject buttons.
            ckpt_id = result.checkpoints[-1].checkpoint_id if result.checkpoints else None
            intr = (result.state or {}).get("__interrupt__") or {}
            question = None
            if isinstance(intr, dict):
                pl = intr.get("payload") or intr.get("data") or {}
                question = pl.get("question") if isinstance(pl, dict) else None
            if not question:
                question = "该编排在此暂停，等待人工审批。"
            self.say("assistant", "⏸ **等待人工审批**\n" + str(question),
                     {"decision": True, "checkpoint_id": ckpt_id, "run": record})
            reply["messages"] = self.messages[-1:]
            reply["decision"] = True
            reply["checkpoint_id"] = ckpt_id
        return reply



    def _cmd_resume(self, payload: dict) -> dict:
        """Approve/reject a paused run: {"cmd":"resume","checkpoint_id":...,
        "decision":"approve"|"reject"}. Approve resumes with an empty payload;
        reject resumes with decision=rejected written into the run."""
        checkpoint_id = payload.get("checkpoint_id")
        decision = str(payload.get("decision") or "approve").strip().lower()
        if decision not in ("approve", "reject"):
            raise ValueError('decision 必须是 "approve" 或 "reject"')
        if not checkpoint_id:
            raise ValueError("缺 checkpoint_id ， 它在 interrupt 提示里给出")
        from .checkpoint import CheckpointStore
        store_probe = CheckpointStore(os.path.join(self.trace_dir, "checkpoints"))
        if store_probe.load(checkpoint_id) is None:
            raise FileNotFoundError(f"找不到检查点 {checkpoint_id}")
        spec = self.spec or {}
        state = spec.get("state") or {}
        pay: dict[str, Any] = {}
        for chan in state:
            if chan.endswith("decision"):  # approval template, possibly merged with a prefix
                pay[chan] = "approved" if decision == "approve" else "rejected"
        result, trace_path, record = runs.resume_spec(
            spec, checkpoint_id, pay or None, trace_dir=self.trace_dir,
            provider=self.llm_provider, model=self.llm_model,
            key=self.llm_key, real_llm=self.real_llm)
        self.runs.append(record)
        prefix = f"已{'批准' if decision == 'approve' else '拒绝'}并继续运行"
        line = runs.format_result_line(result, trace_path, prefix=prefix)
        self.say("assistant", line, {"run": record})
        reply = {"ok": result.status == "complete", "status": result.status,
                 "messages": self.messages[-1:],
                 "spec": self.spec, "runs": self.runs, "trace": trace_path,
                 "run_id": result.run_id}
        if result.status == "interrupted":
            reply["decision"] = True
        return reply

    def _cmd_fork(self, payload: dict) -> dict:
        """Time-travel fork from any historical checkpoint:
        {"cmd":"fork","checkpoint_id":...,"patch":{...},"next_nodes":[...],"provider":...,"model":...}.
        Creates a new branch trace without mutating the original run."""
        checkpoint_id = str(payload.get("checkpoint_id") or "").strip()
        if not checkpoint_id:
            raise ValueError("缺 checkpoint_id（可在 Lens 的检查点面板选择某一步分叉）")
        patch = payload.get("patch")
        if patch is not None and not isinstance(patch, dict):
            raise ValueError("patch 必须是 JSON 对象（{通道名: 新值}）")
        next_nodes = payload.get("next_nodes")
        if next_nodes is not None:
            if not isinstance(next_nodes, list) or not all(isinstance(n, str) for n in next_nodes):
                raise ValueError("next_nodes 必须是节点名字符串列表")
        spec = self._require_spec()
        provider = payload.get("provider") if "provider" in payload else self.llm_provider
        model = payload.get("model") if "model" in payload else self.llm_model
        key = payload.get("key") if "key" in payload else self.llm_key
        result, trace_path, record = runs.fork_spec(
            spec,
            checkpoint_id,
            patch,
            next_nodes=next_nodes,
            trace_dir=self.trace_dir,
            provider=provider,
            model=model,
            key=key,
            real_llm=self.real_llm,
        )
        parent_run = str(payload.get("from_run_id") or record.get("parent_run_id") or "")
        if parent_run:
            record["parent_run_id"] = parent_run
        self.runs.append(record)
        patch_note = f"（注入 {len(patch)} 个通道）" if patch else ""
        line = runs.format_result_line(
            result, trace_path, prefix=f"已从检查点 {checkpoint_id} 分叉运行{patch_note}"
        )
        self.say("assistant", line, {
            "run": record,
            "forked_from": checkpoint_id,
            "parent_run_id": parent_run,
        })
        reply = {
            "ok": result.status in ("complete", "interrupted"),
            "status": result.status,
            "messages": self.messages[-1:],
            "spec": self.spec,
            "runs": self.runs,
            "trace": trace_path,
            "run_id": result.run_id,
            "forked_from": checkpoint_id,
            "parent_run_id": parent_run,
        }
        if result.status == "interrupted":
            reply["decision"] = True
            reply["checkpoint_id"] = (
                result.checkpoints[-1].checkpoint_id if result.checkpoints else None
            )
        return reply

    def _cmd_validate_spec(self, payload: dict) -> dict:
        """Read-only compile-time check of a spec without running it.

        Used by the visual canvas builder to surface SpecError paths and
        highlight the offending node/edge before applying.
        """
        raw = payload.get("spec")
        spec = raw if isinstance(raw, dict) else (self.spec or {})
        return self._validate_compiled(spec)

    def _cmd_eval(self, payload: dict) -> dict:
        """Run a batch of regression test cases against the current spec:
        {"cmd":"eval","cases":[{"name":...,"input":{...},"expect":{...}}]}."""
        from .eval import run_eval

        spec = self._require_spec()
        cases = payload.get("cases")
        if not isinstance(cases, list) or not cases:
            raise ValueError("eval 需要非空的 cases 数组")
        report = run_eval(
            spec,
            cases,
            trace_dir=self.trace_dir,
            provider=self.llm_provider,
            model=self.llm_model,
            key=self.llm_key,
            real_llm=self.real_llm,
            base_dir=self.trace_dir,
        )
        for item in report.results:
            if item.record:
                self.runs.append(item.record)
        summary = f"批量回归完成：{report.passed}/{report.total} 通过" + (
            f"（{report.failed} 失败）" if report.failed else ""
        )
        self.say("assistant", summary, {"eval": report.to_dict()})
        return {
            "ok": True,
            "messages": self.messages[-1:],
            "spec": self.spec,
            "runs": self.runs,
            "eval": report.to_dict(),
            "trace": report.results[-1].trace if report.results else None,
            "run_id": report.results[-1].run_id if report.results else None,
        }



    # -- saved orchestrations -------------------------------------------
    def _saved_dir(self) -> str:
        d = os.path.join(self.trace_dir, "saved")
        os.makedirs(d, exist_ok=True)
        return d

    def _overrides_path(self) -> str:
        return os.path.join(self.trace_dir, "template_overrides.json")

    def _load_overrides(self) -> dict:
        try:
            with open(self._overrides_path(), encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return {}

    def _save_overrides(self, ov: dict) -> None:
        with open(self._overrides_path(), "w", encoding="utf-8") as fh:
            json.dump(ov, fh, ensure_ascii=False, indent=2)

    def _safe_name(self, name: str) -> str:
        n = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", str(name).strip()).strip("-")
        if not n:
            raise ValueError("编排名只能用中文/字母/数字/连字符")
        return n[:40]

    def _cmd_load_spec(self, payload: dict) -> dict:
        """Replace the whole current spec (used by the lens drag-drop builder)."""
        spec = copy.deepcopy(payload.get("spec") or {})
        for k in ("desc", "desc_en", "input"):
            spec.pop(k, None)  # studio metadata, not spec fields
        if not spec.get("nodes"):
            raise ValueError("spec 里没有 nodes")
        if not spec.get("entry"):
            spec["entry"] = sorted(spec["nodes"])[0]
        if not spec.get("state"):
            # derive channels from node writes + default input (all str)
            chans: dict[str, str] = {}
            for node in spec["nodes"].values():
                for k in (node.get("set") or {}):
                    if k.isidentifier():
                        chans[k] = "str"
            for k in (payload.get("input") or {}):
                if isinstance(k, str) and k.isidentifier():
                    chans[k] = "str"
            if chans:
                spec["state"] = chans
        self.default_input = payload.get("input") or {}
        self.spec = spec
        self.runs = []
        self.say("user", "load_spec builder")
        n, e = len(spec["nodes"]), len(spec.get("edges") or {})
        return self._ok(f"已从拖拽画布载入编排：{n} 个节点、{e} 条边，入口 {spec['entry']}。\n可直接 运行，或点「保存」存为模板。")

    def _cmd_merge_template(self, payload: dict) -> dict:
        """Merge a template (or saved orchestration) into the CURRENT spec as a
        reusable sub-block: every node/channel gets a `<prefix>_` namespace so
        names cannot collide, then an optional `wire` connects the two halves.
        The merged graph stays one ordinary spec — no new kernel concept."""
        base = self._require_spec()
        name = payload.get("template")
        prefix = self._safe_name(payload.get("prefix") or name or "part")
        all_tpls = self._all_templates()
        if name not in all_tpls:
            raise ValueError(f"没有叫 {name!r} 的模板，无法合并，"
                             f"可用：{', '.join(sorted(all_tpls))}")
        src = copy.deepcopy(all_tpls[name])
        src.pop("desc", None); src.pop("desc_en", None); src.pop("cat", None); src.pop("_plugin", None); src.pop("_layout", None)
        src_input = src.pop("input", {}) or {}
        if not base.get("nodes"):
            raise ValueError("当前还没有编排，先 init 一个模板再合并")
        # Every edit lands on a private draft: if a check or the compile gate
        # fails, the live spec and its default inputs are left untouched.
        spec = copy.deepcopy(base)
        spec.pop("_layout", None)
        # state channels: copy source channels under prefixed names
        chan_map: dict[str, str] = {}
        for ch in (src.get("state") or {}):
            chan_map[ch] = f"{prefix}_{ch}"
        for ch, typ in (src.get("state") or {}).items():
            new = f"{prefix}_{ch}"
            if new in (spec.get("state") or {}) and spec["state"][new] != typ:
                raise ValueError(f"合并冲突：通道 {new!r} 已存在且类型不同")
            spec.setdefault("state", {})[new] = typ
        # nodes: rename node ids AND their internal channel references
        node_map: dict[str, str] = {}
        for nm, cfg in (src.get("nodes") or {}).items():
            node_map[nm] = f"{prefix}_{nm}"
        for old_nm, cfg in (src.get("nodes") or {}).items():
            cfg = copy.deepcopy(cfg)
            # rename channel references inside the node config
            blob = json.dumps(cfg, ensure_ascii=False)
            for old, new in sorted(chan_map.items(), key=lambda kv: -len(kv[0])):
                blob = blob.replace(json.dumps(old, ensure_ascii=False),
                                    json.dumps(new, ensure_ascii=False))
                # declarative templates: {chan} references inside set strings
                blob = blob.replace("{" + old + "}", "{" + new + "}")
            cfg = json.loads(blob)
            spec["nodes"][node_map[old_nm]] = cfg
        # edges: rename sources/targets, keep conditional maps
        def _map_target(t):
            if isinstance(t, dict):
                then = {k: _map_target(v) for k, v in (t.get("then") or {}).items()}
                out = dict(t)
                out["then"] = then
                return out
            if t in node_map:
                return node_map[t]
            return t  # __end__ or a host-side node
        for src_nm, tgt in (src.get("edges") or {}).items():
            tgt2 = _map_target(tgt)
            # remap map/subgraph internal channel keys via chan_map on dicts
            if isinstance(tgt2, str) and tgt2 in chan_map:
                tgt2 = chan_map[tgt2]
            spec.setdefault("edges", {})[node_map[src_nm]] = tgt2
        # entry: host keeps its own; store the merged half's entry for wiring
        src_entry = node_map.get(src.get("entry") or "", "")
        # wire: optional {from: hostNode, to: "<prefix>_firstNode"} etc.
        wire = payload.get("wire") or {}
        if wire:
            frm, to = wire.get("from"), wire.get("to")
            if frm not in spec["nodes"]:
                raise ValueError(f"wire.from {frm!r} 不是当前编排的节点")
            to = node_map.get(to, to)
            if to != "__end__" and to not in spec["nodes"]:
                raise ValueError(f"wire.to {to!r} 不是任何已合并/现有节点")
            spec.setdefault("edges", {})[frm] = to
        # merged template's default inputs come along under prefixed names
        staged_input = (dict(self.default_input)
                        if isinstance(self.default_input, dict) else None)
        for ch, val in src_input.items():
            spec.setdefault("input", {})[chan_map.get(ch, ch)] = val
            if staged_input is not None:
                staged_input.setdefault(chan_map.get(ch, ch), val)
        self.say("user", f"merge_template {name} prefix={prefix}")
        n_added = len(node_map)
        note = (f"已合并模板 **{name}**（前缀 `{prefix}_`）：+{n_added} 节点、"
                f"+{len(chan_map)} 通道。子编排入口 `{src_entry}`。")
        if wire:
            note += f"\n接线：{wire.get('from')} → {wire.get('to')}。"
        note += "\n编译通过，可直接 运行。"
        return self._commit_spec(spec, note, default_input=staged_input)

    def _cmd_save_orchestration(self, payload: dict) -> dict:
        """Save the current spec (plus its default input) as a named,
        user-created orchestration. Shows up in the sidebar as a runnable
        template alongside the built-ins."""
        spec = self._require_spec()
        name = self._safe_name(payload.get("name") or "")
        desc = str(payload.get("desc") or "自定义编排").strip() or "自定义编排"
        record = {"name": name, "desc": desc, "desc_en": desc,
                  "template": "saved", "spec": spec,
                  "input": self.default_input or {}, "ts": time.time()}
        path = os.path.join(self._saved_dir(), f"{name}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(record, fh, ensure_ascii=False, indent=2)
        self.say("user", f"save_orchestration {name}")
        n_nodes = len(spec.get("nodes") or {})
        return self._ok(f"已保存编排 **{name}**（{n_nodes} 个节点）\n"
                        "侧栏「我的编排」里可以随时再次运行。")

    def _cmd_list_orchestrations(self, payload: dict) -> dict:
        d = self._saved_dir()
        out = []
        for fn in sorted(os.listdir(d)):
            if fn.endswith(".json"):
                try:
                    with open(os.path.join(d, fn), encoding="utf-8") as fh:
                        r = json.load(fh)
                    out.append({"name": r.get("name"), "desc": r.get("desc", ""),
                                "input": r.get("input", {}), "ts": r.get("ts")})
                except Exception:  # noqa: BLE001
                    continue
        return {"ok": True, "orchestrations": out, "spec": self.spec,
                "runs": self.runs}

    def _cmd_delete_orchestration(self, payload: dict) -> dict:
        name = self._safe_name(payload.get("name") or "")
        path = os.path.join(self._saved_dir(), f"{name}.json")
        if not os.path.isfile(path):
            raise FileNotFoundError(f"没有名为 {name} 的已保存编排")
        os.remove(path)
        self.say("user", f"delete_orchestration {name}")
        return self._ok(f"已删除编排 **{name}**。")

    def _cmd_add_tool(self, payload: dict) -> dict:
        """Register a custom tool into the current spec.

        {"name":"rev","desc":"把字符串倒过来","code":"return arg[::-1]"}
        without "code": the configured LLM writes the code from "desc"
        (needs a real provider; mock answers are not code).
        """
        base = self._require_spec()
        name = str(payload.get("name") or "").strip()
        desc = str(payload.get("desc") or "").strip()
        code = str(payload.get("code") or "").strip()
        if not name:
            raise ValueError("需要工具名：{\"name\": \"rev\", \"code\": \"return arg[::-1]\"}")
        if not code:
            if not desc:
                raise ValueError("给这个工具一句描述（desc）或直接贴代码（code）")
            code = self._generate_tool_code(name, desc)
        if not code.startswith("return ") and not code.startswith("raise "):
            code = "return " + code if "\n" not in code else code
        draft = copy.deepcopy(base)
        draft.setdefault("tools", {})[name] = {"code": code}
        # every tool_loop node can now call it; make sure one exists before
        # commit so a rejected add_tool leaves no stray tool in the spec
        if not any((n or {}).get("type") == "tool_loop"
                   for n in (draft.get("nodes") or {}).values()):
            raise ValueError("当前编排没有 tool_loop 节点，自定义工具要靠它被调用；"
                             "可以先 init llm_tool_loop 或合并一个工具循环进来")
        self.say("user", f"add_tool {name}")
        return self._commit_spec(
            draft,
            f"已添加工具 {name!r}（模型可以 TOOL: {name} | 参数 来调用）"
            + (f"\n代码：\n```python\n{code}\n```" if code else "")
            + (f"\n{desc}" if desc else ""))

    def _generate_tool_code(self, name: str, desc: str) -> str:
        """Ask the configured provider to write the tool body from a description."""
        if not self.llm_provider:
            raise ValueError(
                "自动生成代码需要真实模型，请先在设置里保存厂商和 API key；"
                "或者直接把代码贴给我（{\"code\": \"...python...\"}）")
        os.environ[f"{self.llm_provider.upper()}_API_KEY"] = self.llm_key or ""
        from .llm import Message, load_llm
        llm = load_llm(f"{self.llm_provider}:{self.llm_model}")
        prompt = (f"写一个 Python 函数体（只有一个参数 arg，字符串，返回字符串）。"
                  f"工具名 {name}，功能：{desc}。"
                  f"只输出函数体代码本身，不要解释、不要 def、不要 markdown。")
        resp = llm.complete([Message(role="user", content=prompt)])
        text = (resp.text or "").strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("python"): text = text[6:]
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith("def ")]
        return "\n".join(lines).strip()

    def _cmd_remove_tool(self, payload: dict) -> dict:
        base = self._require_spec()
        name = str(payload.get("name") or "")
        if name not in (base.get("tools") or {}):
            raise ValueError(f"工具 {name!r} 不存在；现有：{sorted(base.get('tools') or {})}")
        self.say("user", f"remove_tool {name}")
        draft = copy.deepcopy(base)
        del draft["tools"][name]
        return self._commit_spec(draft, f"已删除工具 {name!r}")

    def _cmd_list_tools(self, payload: dict) -> dict:
        spec = self._require_spec()
        tools = spec.get("tools") or {}
        rows = []
        for name, ref in tools.items():
            code = ref.get("code") if isinstance(ref, dict) else None
            rows.append({"name": name,
                         "kind": "code" if code else str(ref),
                         "code": code or ""})
        self.say("assistant", f"当前编排的工具：{', '.join(sorted(tools)) if tools else '（还没有工具）'}",
                 {"tools": rows})
        return {"ok": True, "messages": self.messages[-1:], "tools": rows,
                "spec": self.spec, "runs": self.runs,
                "cur": getattr(self, "cur_template", None)}

    def _cmd_generate_tool_code(self, payload: dict) -> dict:
        """Write a tool body from a description; returns the code for the editor."""
        name = str(payload.get("name") or "").strip()
        desc = str(payload.get("desc") or "").strip()
        if not name or not desc:
            raise ValueError("需要 name 和 desc")
        code = self._generate_tool_code(name, desc)
        self.say("assistant", f"已为 {name!r} 生成代码：\n```python\n{code}\n```")
        return {"ok": True, "code": code, "messages": self.messages[-1:],
                "spec": self.spec, "runs": self.runs,
                "cur": getattr(self, "cur_template", None)}

    # -- backwards-compat module loaders (commands now live in each plugin) --
    @staticmethod
    def _kb_db() -> tuple[dict, Any]:
        import importlib.util as _iu
        here = os.path.dirname(os.path.abspath(__file__))
        spec = _iu.spec_from_file_location(
            "lens_kb_mod", os.path.join(here, "plugins", "kb", "kb.py"))
        mod = _iu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod._load(), mod

    @staticmethod
    def _stock_mods():
        import importlib.util as _iu
        import sys as _sys
        here = os.path.dirname(os.path.abspath(__file__))
        base = os.path.join(here, "plugins", "stock_investor")
        mods = []
        for name in ("data", "portfolio"):
            key = f"_lens_stock_investor_{name}"
            mod = _sys.modules.get(key)
            if mod is None:
                spec = _iu.spec_from_file_location(key, os.path.join(base, f"{name}.py"))
                mod = _iu.module_from_spec(spec)
                _sys.modules[key] = mod
                spec.loader.exec_module(mod)
            mods.append(mod)
        return mods[0], mods[1]

def create_session(trace_dir: str | None = None) -> StudioSession:
    return StudioSession(trace_dir or os.environ.get("LENS_TRACE_DIR") or TRACE_DIR)


#: The process-wide session (single user by design — DESIGN §10).
_SESSION: StudioSession | None = None


def get_session() -> StudioSession:
    global _SESSION
    if _SESSION is None:
        _SESSION = create_session()
    return _SESSION
