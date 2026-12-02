"""Local knowledge base capability for lens-harness.

Zero-dependency: storage is a plain JSON file (``~/.lens-kb/kb.json`` by
default, override with ``LENS_KB_PATH``). Tools registered:

  kb_write   — ``kb_write <title> | <text>`` : store a document fragment
  kb_search  — ``kb_search <query>``         : keyword search, returns hits
  kb_list    — ``kb_list``                   : every doc: title, size, links
  kb_delete  — ``kb_delete <title>``         : remove one document
  kb_graph   — ``kb_graph [title]``          : dump the link graph (nodes/edges)
                 extracted from [[wiki-link]] markup across documents

The graph is derived, not stored: every ``[[Target]]`` inside a document text
adds a directed edge ``title -> Target``. ``kb_graph`` returns a compact
nodes+edges description an LLM (or a learner) can read directly.
"""
from __future__ import annotations

import json
import os
import re
import time

LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")


def _kb_path() -> str:
    return os.environ.get("LENS_KB_PATH") or os.path.join(
        os.path.expanduser("~"), ".lens-kb", "kb.json")


def _load() -> dict:
    try:
        with open(_kb_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"docs": {}}


def _save(db: dict) -> None:
    p = _kb_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=1)


def _tool_sig(name: str, arg: str) -> str:
    """Standard tool error prefix, keeps the wire protocol readable."""
    return f"{name}({arg})"


def write(arg: str) -> str:
    """``kb_write <title> | <text>`` — store a document fragment."""
    if "|" not in arg:
        return "error: kb_write expects 'title | text'"
    title, text = arg.split("|", 1)
    title, text = title.strip(), text.strip()
    if not title or not text:
        return "error: title and text must both be non-empty"
    db = _load()
    db["docs"][title] = {"text": text, "ts": time.time()}
    _save(db)
    return f"stored '{title}' ({len(text)} chars); kb now has {len(db['docs'])} docs"


def search(arg: str) -> str:
    """``kb_search <query>`` — keyword search over stored fragments."""
    q = arg.strip()
    if not q:
        return "error: kb_search needs a query"
    db = _load()
    terms = [t for t in re.split(r"[\s,、，]+", q.lower()) if t]
    scored = []
    for title, doc in db["docs"].items():
        hay = (title + "\n" + doc["text"]).lower()
        score = sum(1 for t in terms if t in hay)
        if score:
            scored.append((score, title, doc["text"]))
    if not scored:
        return f"no hits for '{q}' ({len(db['docs'])} docs in kb)"
    scored.sort(key=lambda x: (-x[0], x[1]))
    lines = [f"[{t}] {txt[:160]}" for _, t, txt in scored[:5]]
    return f"{len(scored)} hit(s):\n" + "\n".join(lines)


def list_docs(arg: str) -> str:
    """``kb_list`` — one line per doc: title, size, outgoing links."""
    db = _load()
    docs = db["docs"]
    if not docs:
        return "kb is empty — kb_write <title> | <text> to add the first doc"
    lines = []
    for title, doc in docs.items():
        links = ",".join(m.group(1).strip() for m in LINK_RE.finditer(doc["text"])) or "-"
        lines.append(f"{title} ({len(doc['text'])} chars, links: {links})")
    return f"{len(docs)} doc(s):\n" + "\n".join(lines)


def delete(arg: str) -> str:
    """``kb_delete <title>`` — remove one document."""
    title = arg.strip()
    if not title:
        return "error: kb_delete needs a title (kb_list to see them)"
    db = _load()
    if title not in db["docs"]:
        return f"error: no doc titled '{title}' — kb_list to see what exists"
    del db["docs"][title]
    _save(db)
    return f"deleted '{title}'; kb now has {len(db['docs'])} docs"


def graph(arg: str) -> str:
    """``kb_graph [title]`` — derived link graph from [[wiki-links]]."""
    db = _load()
    docs = db["docs"]
    if not docs:
        return "kb is empty — write something first with kb_write"
    only = arg.strip() or None
    edges = []
    for title, doc in docs.items():
        if only and title != only:
            continue
        for m in LINK_RE.finditer(doc["text"]):
            edges.append(f"{title} -> {m.group(1).strip()}")
    dangling = sorted({e.split(" -> ")[1] for e in edges} - set(docs))
    if not edges:
        return f"{len(docs)} docs, no [[links]] yet — add [[Target]] markup to connect them"
    out = f"nodes: {len(docs)} docs; edges: {len(edges)}\n" + "\n".join(edges)
    if dangling:
        out += "\nunresolved (write these next): " + ", ".join(dangling)
    return out
