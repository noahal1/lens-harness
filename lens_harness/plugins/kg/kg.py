"""知识图谱插件（knowledge graph）for lens-harness.

零依赖：存储是纯 JSON 文件（默认 ~/.lens-kg/kg.json，可用 LENS_KG_PATH 覆盖）。
图谱模型是最简单的三元组：(主体, 关系, 客体)。

两条使用路径：

1. 作为工具（capability）—— LLM agent 在 tool_loop 里调用：
   kg_add    — ``kg_add 主体 | 关系 | 客体`` ：写入一条三元组
   kg_query  — ``kg_query <实体>``        ：查出与实体相关的所有三元组
   kg_list   — ``kg_list``                ：列出全部三元组
   kg_forget — ``kg_forget 主体 | 关系 | 客体`` ：删除一条三元组

2. 作为编排节点（node type "kg"）—— spec 里声明：
   {"type": "kg", "op": "add",   "subj": "...", "rel": "...", "obj": "..."}
   {"type": "kg", "op": "query", "entity": "...", "into": "results"}
   字段值可以是字面量，也可以是 "{channel}" 模板（引用状态通道）。
   op=add 返回 patch 带 kg_last（写入的三元组文本，overwrite reducer）；
   op=query 把匹配三元组格式化后写进 into 通道。
"""
from __future__ import annotations
import json
import os
import re
import time

REF_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def _kg_path() -> str:
    env = os.environ.get("LENS_KG_PATH")
    if env:
        return env
    try:
        from lens_harness.plugins import _REG
        if _REG is not None:
            cfg_p = str(_REG.get_config("knowledge-graph").get("kg_path") or "").strip()
            if cfg_p:
                return os.path.expanduser(cfg_p)
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), ".lens-kg", "kg.json")


def _load() -> dict:
    try:
        with open(_kg_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"triples": []}


def _save(db: dict) -> None:
    p = _kg_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=1)


def _parse_parts(arg: str):
    parts = [p.strip() for p in arg.split("|")]
    if len(parts) != 3 or not all(parts):
        return None
    return parts


def _fmt(t) -> str:
    return f"{t['s']} --[{t['r']}]--> {t['o']}"


# ---------------------------------------------------------------- tools ----
def tool_add(arg: str) -> str:
    """``kg_add 主体 | 关系 | 客体``"""
    parts = _parse_parts(arg)
    if parts is None:
        return "error: kg_add expects 'subject | relation | object'"
    s, r, o = parts
    db = _load()
    for t in db["triples"]:
        if (t["s"], t["r"], t["o"]) == (s, r, o):
            return f"already known: {_fmt(t)}"
    db["triples"].append({"s": s, "r": r, "o": o, "ts": time.time()})
    _save(db)
    return (f"learned: {_fmt(db['triples'][-1])} "
            f"(graph now has {len(db['triples'])} triples)")


def tool_query(arg: str) -> str:
    """``kg_query <实体>`` — 匹配主体或客体。"""
    q = arg.strip()
    if not q:
        return "error: kg_query needs an entity"
    db = _load()
    hits = [t for t in db["triples"] if t["s"] == q or t["o"] == q]
    if not hits:
        return f"nothing known about '{q}' ({len(db['triples'])} triples in graph)"
    return (f"{len(hits)} fact(s) about '{q}':\n"
            + "\n".join(_fmt(t) for t in hits))


def tool_list(arg: str) -> str:
    db = _load()
    if not db["triples"]:
        return "knowledge graph is empty — kg_add 主体 | 关系 | 客体 to add the first fact"
    return (f"{len(db['triples'])} triple(s):\n"
            + "\n".join(_fmt(t) for t in db["triples"]))


def tool_forget(arg: str) -> str:
    parts = _parse_parts(arg)
    if parts is None:
        return "error: kg_forget expects 'subject | relation | object'"
    s, r, o = parts
    db = _load()
    before = len(db["triples"])
    db["triples"] = [t for t in db["triples"]
                     if (t["s"], t["r"], t["o"]) != (s, r, o)]
    _save(db)
    removed = before - len(db["triples"])
    return f"forgot {removed} triple(s); graph now has {len(db['triples'])}"


# ----------------------------------------------------------- node type ----
def _resolve(v, state):
    """字面量或 {channel} 模板。未声明的通道名 → KeyError（编排失败要响）。"""
    if not isinstance(v, str):
        return v

    def sub(m):
        name = m.group(1)
        if name not in state:
            raise KeyError(f"kg node references undeclared channel {name!r}")
        return str(state[name])

    return REF_RE.sub(sub, v)


def make_kg(op="query", subj=None, rel=None, obj=None,
            entity=None, into="kg_results"):
    """工厂：spec 节点除 type/desc 外的键都作为 kwargs 传入。

    op=add   — 把 subj/rel/obj（可含 {channel} 引用）写入图谱。
    op=query — 按 entity（可含 {channel} 引用）查相关三元组，
               格式化文本写进 into 通道。
    """
    if op not in ("add", "query"):
        raise ValueError(f"kg node op must be 'add' or 'query', got {op!r}")

    def kg_node(state, ctx=None):
        if op == "add":
            missing = [k for k, v in (("subj", subj), ("rel", rel), ("obj", obj))
                       if v is None]
            if missing:
                raise ValueError("kg add node needs subj/rel/obj, missing "
                                 + ",".join(missing))
            s = _resolve(subj, state)
            r = _resolve(rel, state)
            o = _resolve(obj, state)
            db = _load()
            for t in db["triples"]:
                if (t["s"], t["r"], t["o"]) == (s, r, o):
                    return {"kg_last": f"already known: {_fmt(t)}"}
            db["triples"].append({"s": s, "r": r, "o": o, "ts": time.time()})
            _save(db)
            return {"kg_last": f"learned: {s} --[{r}]--> {o}"}
        # query
        if entity is None:
            raise ValueError("kg query node needs entity")
        q = _resolve(entity, state)
        db = _load()
        hits = [t for t in db["triples"] if t["s"] == q or t["o"] == q]
        if hits:
            text = (f"{len(hits)} fact(s) about '{q}':\n"
                    + "\n".join(_fmt(t) for t in hits))
        else:
            text = f"nothing known about '{q}'"
        return {into: text}

    kg_node.__name__ = f"kg_{op}_node"
    return kg_node


# ---------------------------------------------------------------------------
# DSH Plugin Commands (Studio RPC extension point — decoupled from studio.py)
# ---------------------------------------------------------------------------
def cmd_kg_triples(payload: dict, session) -> dict:
    db = _load()
    ents: dict[str, int] = {}
    for t in db["triples"]:
        ents[t["s"]] = ents.get(t["s"], 0) + 1
        ents[t["o"]] = ents.get(t["o"], 0) + 1
    return {
        "ok": True,
        "triples": db["triples"],
        "entities": sorted(ents),
        "spec": session.spec,
        "runs": session.runs,
    }


def cmd_kg_add(payload: dict, session) -> dict:
    s = str(payload.get("subj") or "").strip()
    r = str(payload.get("rel") or "").strip()
    o = str(payload.get("obj") or "").strip()
    if not (s and r and o):
        raise ValueError("kg_add 需要 subj、rel、obj 三个字段（主体、关系、客体）")
    tool_add(f"{s} | {r} | {o}")
    session.say("user", f"kg_add {s} | {r} | {o}")
    return session._ok(f"已写入图谱：**{s} --[{r}]--> {o}**。")


def cmd_kg_delete(payload: dict, session) -> dict:
    s = str(payload.get("subj") or "")
    r = str(payload.get("rel") or "")
    o = str(payload.get("obj") or "")
    if not (s and r and o):
        raise ValueError("kg_delete 需要 subj、rel、obj 三个字段")
    tool_forget(f"{s} | {r} | {o}")
    session.say("user", f"kg_delete {s} | {r} | {o}")
    return session._ok(f"已从图谱删除：**{s} --[{r}]--> {o}**。")
