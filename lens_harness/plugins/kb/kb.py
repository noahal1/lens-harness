"""Local knowledge base capability for lens-harness.

Zero-dependency: storage is a plain JSON file (``~/.lens-kb/kb.json`` by
default, override with ``LENS_KB_PATH``). Thread-safe via a module lock and
atomic file replacement so parallel supersteps cannot corrupt the store.

Tools registered:

  kb_write   — ``kb_write <title> | <text>`` : store or update a document
  kb_read    — ``kb_read <title>``           : read full text, tags, links & backlinks
  kb_search  — ``kb_search <query>``         : CJK + BM25 chunked search with snippets
  kb_list    — ``kb_list``                   : every doc: title, size, tags, links
  kb_delete  — ``kb_delete <title>``         : remove one document
  kb_graph   — ``kb_graph [title]``          : derived [[wiki-link]] graph + backlinks

The graph is derived, not stored: every ``[[Target]]`` inside a document text
adds a directed edge ``title -> Target``. Inline ``#tags`` (and explicit
metadata tags) are also indexed for filtering (e.g. ``tag:rag`` in queries).
"""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
import threading
import time
from typing import Any

LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
INLINE_TAG_RE = re.compile(r"(?:^|(?<=\s))#([A-Za-z0-9_\-\u4e00-\u9fff]{1,32})")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")
LATIN_TOK_RE = re.compile(r"[a-z0-9_]+")
CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")

_LOCK = threading.RLock()

_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "what", "how", "why", "who", "when", "where", "which", "can", "does", "do",
    "is", "in", "of", "to", "a", "an", "on", "at", "by", "or", "as", "it",
    "什么", "怎么", "如何", "为什么", "请问", "一下", "可以", "关于", "是否", "哪些",
    "一个", "这个", "那个", "以及", "或者", "如果", "就是", "进行", "使用",
})


def _kb_path() -> str:
    env = os.environ.get("LENS_KB_PATH")
    if env:
        return env
    try:
        from lens_harness.plugins import _REG
        if _REG is not None:
            cfg_p = str(_REG.get_config("local-kb").get("kb_path") or "").strip()
            if cfg_p:
                return os.path.expanduser(cfg_p)
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), ".lens-kb", "kb.json")


def _load() -> dict[str, Any]:
    with _LOCK:
        try:
            with open(_kb_path(), encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict) and isinstance(raw.get("docs"), dict):
                return raw
        except (OSError, ValueError):
            pass
        return {"docs": {}}


def _save(db: dict[str, Any]) -> None:
    with _LOCK:
        p = os.path.abspath(_kb_path())
        parent = os.path.dirname(p)
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".kb-", suffix=".tmp", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(db, f, ensure_ascii=False, indent=1)
                f.flush()
            os.replace(tmp_path, p)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise


# ---------------------------------------------------------------------------
# Text analysis: links, tags, chunking, and bilingual tokenization
# ---------------------------------------------------------------------------
def extract_links(text: str) -> list[str]:
    seen: list[str] = []
    for m in LINK_RE.finditer(text or ""):
        tgt = m.group(1).strip()
        if tgt and tgt not in seen:
            seen.append(tgt)
    return seen


def extract_tags(text: str, explicit: list[str] | None = None) -> list[str]:
    out: list[str] = []
    for raw in (explicit or []):
        t = str(raw).strip().lstrip("#").lower()
        if t and t not in out:
            out.append(t)
    for m in INLINE_TAG_RE.finditer(text or ""):
        t = m.group(1).strip().lower()
        if t and t not in out:
            out.append(t)
    return out


def chunk_document(text: str, *, max_chars: int = 360, overlap: int = 60) -> list[dict[str, str]]:
    """Split a document into heading-aware chunks so long docs keep exact matches."""
    raw = (text or "").strip()
    if not raw:
        return []
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in raw.splitlines():
        hm = HEADING_RE.match(line.strip())
        if hm:
            sections.append((hm.group(2).strip(), []))
        else:
            sections[-1][1].append(line)

    chunks: list[dict[str, str]] = []
    for sec_title, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        paras = [p.strip() for p in re.split(r"\n\s*\n+", body) if p.strip()]
        buf = ""
        for para in paras:
            if not buf:
                buf = para
            elif len(buf) + 2 + len(para) <= max_chars:
                buf = buf + "\n\n" + para
            else:
                chunks.append({"section": sec_title, "text": buf})
                tail = buf[-overlap:].strip() if overlap and len(buf) > overlap else ""
                buf = (tail + "\n" + para).strip() if tail and len(tail) + len(para) <= max_chars else para
            while len(buf) > max_chars:
                chunks.append({"section": sec_title, "text": buf[:max_chars]})
                step = max(1, max_chars - overlap)
                buf = buf[step:].strip()
        if buf:
            chunks.append({"section": sec_title, "text": buf})
    return chunks or [{"section": "", "text": raw[:max_chars]}]


def tokenize(text: str) -> list[str]:
    """Bilingual tokenizer: lowercase Latin words + CJK bigrams (with unigram fallback).

    Why bigrams for CJK: Chinese queries like ``什么是知识图谱？`` have no
    whitespace; splitting on spaces turns the whole sentence into one unmatchable
    token. Character bigrams (``知识``, ``识图``, ``图谱``) match naturally with
    zero external NLP dependencies.
    """
    low = (text or "").lower()
    toks: list[str] = []
    for w in LATIN_TOK_RE.findall(low):
        if len(w) >= 2 and w not in _STOPWORDS:
            toks.append(w)
    for run in CJK_RUN_RE.findall(low):
        if len(run) == 1:
            toks.append(run)
            continue
        added_bigram = False
        for i in range(len(run) - 1):
            bg = run[i : i + 2]
            if bg not in _STOPWORDS:
                toks.append(bg)
                added_bigram = True
        if not added_bigram:
            toks.append(run[:2])
    return toks


def _backlinks_map(docs: dict[str, Any]) -> dict[str, list[str]]:
    rev: dict[str, list[str]] = {}
    for src, doc in docs.items():
        for tgt in extract_links(doc.get("text", "")):
            lst = rev.setdefault(tgt, [])
            if src not in lst:
                lst.append(src)
    for lst in rev.values():
        lst.sort()
    return rev


# ---------------------------------------------------------------------------
# Structured API (consumed by Studio commands & tests)
# ---------------------------------------------------------------------------
def write_doc(
    title: str,
    text: str,
    *,
    tags: list[str] | None = None,
    old_title: str | None = None,
) -> dict[str, Any]:
    title = (title or "").strip()
    text = (text or "").strip()
    if not title or not text:
        raise ValueError("title and text must both be non-empty")
    with _LOCK:
        db = _load()
        docs = db["docs"]
        if old_title and old_title != title and old_title in docs:
            del docs[old_title]
        merged_tags = extract_tags(text, tags)
        entry = {
            "text": text,
            "tags": merged_tags,
            "ts": time.time(),
        }
        docs[title] = entry
        _save(db)
        return {
            "title": title,
            "chars": len(text),
            "chunks": len(chunk_document(text)),
            "tags": merged_tags,
            "links": extract_links(text),
            "total_docs": len(docs),
        }


def read_doc(title: str) -> dict[str, Any] | None:
    title = (title or "").strip()
    if not title:
        return None
    db = _load()
    docs = db["docs"]
    doc = docs.get(title)
    if doc is None:
        # Case-insensitive fallback lookup
        low = title.lower()
        for k, v in docs.items():
            if k.lower() == low:
                title, doc = k, v
                break
    if doc is None:
        return None
    backlinks = _backlinks_map(docs).get(title, [])
    text = doc.get("text", "")
    return {
        "title": title,
        "text": text,
        "tags": extract_tags(text, doc.get("tags")),
        "links": extract_links(text),
        "backlinks": backlinks,
        "chunks": len(chunk_document(text)),
        "ts": doc.get("ts"),
    }


def delete_doc(title: str) -> dict[str, Any]:
    title = (title or "").strip()
    if not title:
        raise ValueError("title must not be empty")
    with _LOCK:
        db = _load()
        if title not in db["docs"]:
            raise KeyError(f"no doc titled '{title}'")
        del db["docs"][title]
        _save(db)
        return {"title": title, "total_docs": len(db["docs"])}


def list_all_docs() -> dict[str, Any]:
    db = _load()
    docs_map = db["docs"]
    rev = _backlinks_map(docs_map)
    docs = []
    edges: list[list[str]] = []
    for title, doc in docs_map.items():
        text = doc.get("text", "")
        links = extract_links(text)
        tags = extract_tags(text, doc.get("tags"))
        for tgt in links:
            edges.append([title, tgt])
        docs.append({
            "title": title,
            "text": text,
            "tags": tags,
            "links": links,
            "backlinks": rev.get(title, []),
            "chunks": len(chunk_document(text)),
            "ts": doc.get("ts"),
        })
    dangling = sorted({e[1] for e in edges} - set(docs_map))
    return {"docs": docs, "edges": edges, "dangling": dangling}


def search_docs(query: str, *, top_k: int = 5, tag: str | None = None) -> list[dict[str, Any]]:
    """BM25 + bilingual bigram search across document chunks, titles, and tags."""
    q = (query or "").strip()
    if not q:
        return []
    # Support inline ``tag:<name>`` filters inside the query string.
    filter_tags: set[str] = set()
    if tag:
        filter_tags.add(tag.strip().lstrip("#").lower())
    def _pull_tag(m: re.Match[str]) -> str:
        filter_tags.add(m.group(1).lower())
        return ""
    q_clean = re.sub(r"\btag:([A-Za-z0-9_\-\u4e00-\u9fff]+)", _pull_tag, q).strip()

    db = _load()
    docs_map = db["docs"]
    if not docs_map:
        return []

    q_toks = tokenize(q_clean)
    q_low = q_clean.lower()
    raw_terms = [t for t in re.split(r"[\s,、，。？！?!]+", q_low) if t and t not in _STOPWORDS]

    # Build chunk corpus for IDF calculation
    corpus: list[dict[str, Any]] = []
    df: dict[str, int] = {}
    for title, doc in docs_map.items():
        text = doc.get("text", "")
        doc_tags = extract_tags(text, doc.get("tags"))
        if filter_tags and not filter_tags.issubset(set(doc_tags)):
            continue
        title_toks = tokenize(title)
        tag_toks = tokenize(" ".join(doc_tags))
        for ci, ch in enumerate(chunk_document(text)):
            ch_toks = tokenize(ch["section"] + " " + ch["text"])
            all_toks = ch_toks + title_toks + tag_toks
            seen_u = set(all_toks)
            for tok in seen_u:
                df[tok] = df.get(tok, 0) + 1
            corpus.append({
                "title": title,
                "tags": doc_tags,
                "links": extract_links(text),
                "section": ch["section"],
                "snippet": ch["text"],
                "chunk_index": ci,
                "ch_toks": ch_toks,
                "title_toks": title_toks,
                "tag_toks": tag_toks,
            })

    if not corpus:
        return []

    n_chunks = len(corpus)
    avgdl = sum(max(1, len(c["ch_toks"])) for c in corpus) / max(1, n_chunks)
    k1, b = 1.2, 0.75

    # Score every chunk and keep best chunk per document
    best_by_doc: dict[str, dict[str, Any]] = {}
    for item in corpus:
        # Pure tag-only query returns matching documents directly
        if not q_clean and filter_tags:
            score = 1.0
        else:
            score = 0.0
            tf_body: dict[str, int] = {}
            for t in item["ch_toks"]:
                tf_body[t] = tf_body.get(t, 0) + 1
            tf_title = set(item["title_toks"])
            tf_tags = set(item["tag_toks"])
            dl = max(1, len(item["ch_toks"]))

            for qt in set(q_toks):
                idf = math.log((n_chunks - df.get(qt, 0) + 0.5) / (df.get(qt, 0) + 0.5) + 1.0)
                f = tf_body.get(qt, 0)
                if f:
                    score += idf * (f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * dl / avgdl))
                if qt in tf_title:
                    score += idf * 2.4
                if qt in tf_tags:
                    score += idf * 1.8

            hay_low = (item["title"] + "\n" + item["section"] + "\n" + item["snippet"]).lower()
            if q_low and len(q_low) >= 2 and q_low in hay_low:
                score += 3.0
            else:
                for rt in raw_terms:
                    if len(rt) >= 2 and rt in hay_low:
                        score += 0.8

        if score <= 0:
            continue
        title = item["title"]
        prev = best_by_doc.get(title)
        if prev is None or score > prev["score"]:
            best_by_doc[title] = {
                "title": title,
                "section": item["section"],
                "snippet": item["snippet"][:320],
                "score": round(score, 3),
                "tags": item["tags"],
                "links": item["links"],
            }

    hits = sorted(best_by_doc.values(), key=lambda x: (-x["score"], x["title"]))
    return hits[: max(1, top_k)]


def import_markdown(filename: str, content: str, *, split_h2: bool = False) -> list[dict[str, Any]]:
    """Import a Markdown/text file into the KB (optionally splitting by ``## `` sections)."""
    raw = (content or "").strip()
    if not raw:
        raise ValueError("file content must not be empty")
    stem = os.path.splitext(os.path.basename(filename or "untitled"))[0].strip() or "untitled"
    # Prefer top-level `# Title` if present
    lines = raw.splitlines()
    base_title = stem
    for ln in lines[:5]:
        m = re.match(r"^#\s+(.+)$", ln.strip())
        if m:
            base_title = m.group(1).strip()
            break
    if not split_h2:
        return [write_doc(base_title, raw)]

    # Split into one doc per `## Section` (keeping intro if non-empty)
    parts: list[tuple[str, list[str]]] = [(base_title, [])]
    for ln in lines:
        m2 = re.match(r"^##\s+(.+)$", ln.strip())
        if m2:
            parts.append((f"{base_title} / {m2.group(1).strip()}", []))
        else:
            parts[-1][1].append(ln)
    created: list[dict[str, Any]] = []
    for title, buf in parts:
        body = "\n".join(buf).strip()
        if body:
            created.append(write_doc(title, body))
    if not created:
        created.append(write_doc(base_title, raw))
    return created


# ---------------------------------------------------------------------------
# String-wire tool entrypoints (invoked by tool_loop / native tool_calls)
# ---------------------------------------------------------------------------
def write(arg: str) -> str:
    """``kb_write <title> | <text>`` — store a document fragment (supports [[links]] and #tags)."""
    if "|" not in arg:
        return "error: kb_write expects 'title | text'"
    title, text = arg.split("|", 1)
    title, text = title.strip(), text.strip()
    if not title or not text:
        return "error: title and text must both be non-empty"
    info = write_doc(title, text)
    return f"stored '{info['title']}' ({info['chars']} chars, {info['chunks']} chunk(s)); kb now has {info['total_docs']} docs"


def read(arg: str) -> str:
    """``kb_read <title>`` — read the full text, tags, outgoing links, and backlinks of one doc."""
    title = arg.strip()
    if not title:
        return "error: kb_read needs a title (kb_list to see them)"
    doc = read_doc(title)
    if doc is None:
        return f"error: no doc titled '{title}' — kb_list to see what exists"
    meta: list[str] = []
    if doc["tags"]:
        meta.append("tags: " + ", ".join("#" + t for t in doc["tags"]))
    if doc["links"]:
        meta.append("links: " + ", ".join(f"[[{l}]]" for l in doc["links"]))
    if doc["backlinks"]:
        meta.append("backlinks: " + ", ".join(doc["backlinks"]))
    header = f"# {doc['title']}" + (f"\n({' | '.join(meta)})" if meta else "")
    return f"{header}\n\n{doc['text']}"


def search(arg: str) -> str:
    """``kb_search <query>`` — bilingual BM25 chunked search (supports optional ``tag:<name>``)."""
    q = arg.strip()
    if not q:
        return "error: kb_search needs a query"
    db = _load()
    hits = search_docs(q, top_k=5)
    if not hits:
        return f"no hits for '{q}' ({len(db['docs'])} docs in kb)"
    lines = []
    for h in hits:
        loc = f"{h['title']} §{h['section']}" if h["section"] else h["title"]
        snip = h["snippet"].replace("\n", " ")[:240]
        lines.append(f"[{loc}] (score {h['score']:.2f}) {snip}")
    return f"{len(hits)} hit(s):\n" + "\n".join(lines)


def list_docs(arg: str) -> str:
    """``kb_list`` — one line per doc: title, size, tags, outgoing links."""
    data = list_all_docs()
    docs = data["docs"]
    if not docs:
        return "kb is empty — kb_write <title> | <text> to add the first doc"
    lines = []
    for d in docs:
        links = ",".join(d["links"]) or "-"
        tags = (" tags:" + ",".join(d["tags"])) if d["tags"] else ""
        lines.append(f"{d['title']} ({len(d['text'])} chars, {d['chunks']} chunks{tags}, links: {links})")
    return f"{len(docs)} doc(s):\n" + "\n".join(lines)


def delete(arg: str) -> str:
    """``kb_delete <title>`` — remove one document."""
    title = arg.strip()
    if not title:
        return "error: kb_delete needs a title (kb_list to see them)"
    try:
        info = delete_doc(title)
    except KeyError:
        return f"error: no doc titled '{title}' — kb_list to see what exists"
    return f"deleted '{info['title']}'; kb now has {info['total_docs']} docs"


def graph(arg: str) -> str:
    """``kb_graph [title]`` — derived link graph from [[wiki-links]] (outgoing + backlinks)."""
    db = _load()
    docs = db["docs"]
    if not docs:
        return "kb is empty — write something first with kb_write"
    only = arg.strip() or None
    edges: list[str] = []
    for title, doc in docs.items():
        if only and title != only:
            continue
        for tgt in extract_links(doc.get("text", "")):
            edges.append(f"{title} -> {tgt}")
    dangling = sorted({e.split(" -> ")[1] for e in edges} - set(docs))
    backlinks = _backlinks_map(docs).get(only, []) if only else []
    if not edges and not backlinks:
        return f"{len(docs)} docs, no [[links]] yet — add [[Target]] markup to connect them"
    out = f"nodes: {len(docs)} docs; edges: {len(edges)}"
    if edges:
        out += "\n" + "\n".join(edges)
    if backlinks:
        out += "\nbacklinks (pointing here): " + ", ".join(backlinks)
    if dangling:
        out += "\nunresolved (write these next): " + ", ".join(dangling)
    return out


# ---------------------------------------------------------------------------
# DSH Plugin Commands (Studio RPC extension point — decoupled from studio.py)
# ---------------------------------------------------------------------------
def cmd_kb_docs(payload: dict[str, Any], session: Any) -> dict[str, Any]:
    data = list_all_docs()
    return {
        "ok": True,
        "docs": data["docs"],
        "edges": data["edges"],
        "dangling": data["dangling"],
        "spec": session.spec,
        "runs": session.runs,
    }


def cmd_kb_write(payload: dict[str, Any], session: Any) -> dict[str, Any]:
    title = str(payload.get("title") or "").strip()
    text = str(payload.get("text") or "").strip()
    old_title = str(payload.get("old_title") or "").strip() or None
    raw_tags = payload.get("tags")
    tags: list[str] | None = None
    if isinstance(raw_tags, list):
        tags = [str(x).strip() for x in raw_tags if str(x).strip()]
    elif isinstance(raw_tags, str) and raw_tags.strip():
        tags = [x.strip() for x in raw_tags.replace("，", ",").split(",") if x.strip()]
    if not title or not text:
        raise ValueError("kb_write 需要 title 和 text 两个字段")
    info = write_doc(title, text, tags=tags, old_title=old_title)
    session.say("user", f"kb_write {title}")
    return session._ok(
        f"已存入知识库：**{info['title']}**（{info['chars']} 字，{info['chunks']} 块）。",
        kb_doc=info,
    )


def cmd_kb_search(payload: dict[str, Any], session: Any) -> dict[str, Any]:
    query = str(payload.get("query") or "").strip()
    tag = str(payload.get("tag") or "").strip() or None
    top_k = int(payload.get("top_k") or 6)
    if not query and not tag:
        raise ValueError("kb_search 需要 query 或 tag 字段")
    hits = search_docs(query or f"tag:{tag}", top_k=top_k, tag=tag)
    return {"ok": True, "query": query, "tag": tag, "hits": hits}


def cmd_kb_import(payload: dict[str, Any], session: Any) -> dict[str, Any]:
    files = payload.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("kb_import 需要非空的 files 列表（每项含 name 与 content）")
    split_h2 = bool(payload.get("split_h2"))
    imported = []
    for item in files:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "untitled.md")
        content = str(item.get("content") or "")
        if not content.strip():
            continue
        imported.extend(import_markdown(name, content, split_h2=split_h2))
    if not imported:
        raise ValueError("没有可导入的非空文件内容")
    session.say("user", f"kb_import ({len(imported)} docs)")
    titles = "、".join(d["title"] for d in imported[:5]) + ("…" if len(imported) > 5 else "")
    res = session._ok(f"已导入 {len(imported)} 篇知识库文档：{titles}。", imported=imported)
    res["imported"] = imported
    return res


def cmd_kb_delete(payload: dict[str, Any], session: Any) -> dict[str, Any]:
    title = str(payload.get("title") or "").strip()
    if not title:
        raise ValueError("kb_delete 需要 title 字段")
    delete_doc(title)
    session.say("user", f"kb_delete {title}")
    return session._ok(f"已删除知识库文档：**{title}**。")
