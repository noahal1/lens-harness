"""Bidirectional Knowledge Base (local-kb) bridge for stock-investor plugin.

Zero third-party dependencies. Enables:
1. Agent retrieval: recall user research memos, industry notes, and previous
   stock analyses from ``local-kb`` before analysts & Bull/Bear researchers run.
2. Agent ingestion: archive structured stock analyses and screener picks back
   into ``local-kb`` with ``[[wiki-links]]`` (connecting stocks <-> sectors in
   the derived knowledge graph) and ``#股票投研`` tags.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import time
from typing import Any


def _plugin_cfg(key: str, default: Any) -> Any:
    try:
        from lens_harness.plugins import _REG
        if _REG is not None:
            val = _REG.get_config("stock-investor").get(key)
            if val is not None:
                return val
    except Exception:
        pass
    return default


def use_kb_enabled() -> bool:
    env = os.environ.get("LENS_STOCK_USE_KB")
    if env is not None:
        return env.strip().lower() in ("1", "true", "yes", "on")
    return bool(_plugin_cfg("use_kb", True))


def auto_save_kb_enabled() -> bool:
    env = os.environ.get("LENS_STOCK_AUTO_SAVE_KB")
    if env is not None:
        return env.strip().lower() in ("1", "true", "yes", "on")
    return bool(_plugin_cfg("auto_save_kb", True))


def _load_kb_mod():
    """Return the local-kb module if enabled and available, else None."""
    try:
        from lens_harness.plugins import _REG
        if _REG is not None:
            plug = _REG.plugins.get("local-kb")
            if plug is not None and not plug.enabled:
                return None
    except Exception:
        pass

    key = "_lens_stock_kb_bridge_mod"
    if key in sys.modules:
        return sys.modules[key]

    here = os.path.dirname(os.path.abspath(__file__))
    kb_path = os.path.normpath(os.path.join(here, "..", "kb", "kb.py"))
    if not os.path.isfile(kb_path):
        return None
    spec = importlib.util.spec_from_file_location(key, kb_path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[key] = mod
    spec.loader.exec_module(mod)
    return mod


def recall_stock_knowledge(
    ticker: str,
    name: str,
    sector: str = "",
    *,
    extra_query: str = "",
    top_k: int = 4,
    force: bool = False,
) -> list[dict[str, Any]]:
    """Query local-kb for notes matching the stock name, code, or sector."""
    if not force and not use_kb_enabled():
        return []
    mod = _load_kb_mod()
    if mod is None:
        return []

    code = (ticker or "").split(".")[0]
    sector_root = (sector or "").split("/")[0].strip()
    queries: list[str] = []
    if name and ticker:
        queries.append(f"{name} {code}")
    if name:
        queries.append(name)
    if code and len(code) >= 3:
        queries.append(code)
    if sector_root and len(sector_root) >= 2:
        queries.append(sector_root)
    if extra_query:
        queries.append(extra_query)

    merged: dict[str, dict[str, Any]] = {}
    for q in queries:
        try:
            hits = mod.search_docs(q, top_k=top_k)
        except Exception:
            continue
        for h in hits:
            title = str(h.get("title") or "")
            if not title:
                continue
            prev = merged.get(title)
            if prev is None or float(h.get("score", 0)) > float(prev.get("score", 0)):
                merged[title] = {
                    "title": title,
                    "section": str(h.get("section") or ""),
                    "score": round(float(h.get("score", 0)), 3),
                    "snippet": str(h.get("snippet") or "")[:360],
                    "tags": list(h.get("tags") or []),
                    "links": list(h.get("links") or []),
                }

    ranked = sorted(merged.values(), key=lambda x: (-x["score"], x["title"]))
    return ranked[: max(1, top_k)]


def archive_desk_analysis(
    ev: dict[str, Any],
    signals: dict[str, dict[str, Any]],
    bull_case: str,
    bear_case: str,
    plan: dict[str, Any],
    *,
    force: bool = False,
) -> dict[str, Any] | None:
    """Persist structured single-stock research & trade plan into local-kb."""
    if not force and not auto_save_kb_enabled():
        return None
    mod = _load_kb_mod()
    if mod is None:
        return None

    ticker = str(ev.get("ticker") or plan.get("ticker") or "")
    name = str(ev.get("name") or plan.get("name") or ticker)
    code = ticker.split(".")[0]
    market = str(ev.get("market") or plan.get("market") or "CN")
    sector = str(ev.get("sector") or "")
    sector_root = sector.split("/")[0].strip()
    today = time.strftime("%Y-%m-%d")

    title = f"投研笔记：{name}({ticker})"
    tags = [t for t in ("股票投研", market, code, name, sector_root) if t]
    links_line = " · ".join(
        f"[[{x}]]" for x in [sector_root, "股票投研总览"] if x
    )

    lines = [
        f"# {name}（{ticker}）AI 投研归档",
        f"关联图谱：{links_line}",
        f"更新时间：{today}｜数据源：`{ev.get('data_source', '')}`｜行业：{sector}",
        "",
        "## 核心决策与价位",
        f"- 建议操作：**{plan.get('action_cn', plan.get('action', 'HOLD'))}**（综合评分 {plan.get('consensus_score', '-')} / 100）",
        f"- 现价：{plan.get('price', ev.get('price', '-'))}｜建仓区间：{plan.get('entry_zone', '-')}｜硬止损：{plan.get('stop_loss', '-')}（-{plan.get('stop_loss_pct', '-')}%）",
        f"- 目标位：T1 {plan.get('take_profit_1', '-')} / T2 {plan.get('take_profit_2', '-')}（盈亏比 1:{plan.get('rr_ratio', '-')}）",
        "",
        "## 四维分析师摘要",
    ]
    for k in ("fundamentals", "technicals", "valuation", "sentiment"):
        sig = signals.get(k)
        if sig:
            lines.append(f"- **{sig.get('analyst', k)}**（{sig.get('score', '-')}分）：{sig.get('thesis', '')}")
    lines.extend([
        "",
        "## 多空核心论点",
        bull_case.strip(),
        "",
        bear_case.strip(),
    ])
    body = "\n".join(lines)
    info = mod.write_doc(title, body, tags=tags)
    return {
        "title": info["title"],
        "chunks": info["chunks"],
        "chars": info["chars"],
        "tags": info["tags"],
        "links": info["links"],
    }


def archive_screener_result(
    params: dict[str, Any],
    ranked: list[dict[str, Any]],
    debate_notes: str,
    *,
    force: bool = False,
) -> dict[str, Any] | None:
    """Persist multi-factor stock screener picks into local-kb with [[stock]] links."""
    if not force and not auto_save_kb_enabled():
        return None
    mod = _load_kb_mod()
    if mod is None:
        return None

    style = str(params.get("style") or "balanced")
    style_lbl = str(params.get("style_label") or style)
    market = str(params.get("market") or "ALL")
    today = time.strftime("%Y-%m-%d")
    title = f"选股榜单：{style_lbl}({market})"
    tags = [t for t in ("股票投研", "选股榜单", style, market) if t]

    lines = [
        f"# {style_lbl} 多因子选股归档（{market}）",
        f"更新日期：{today}｜关联索引：[[股票投研总览]]",
        "",
        "## 入选标的列表",
    ]
    for r in ranked:
        lines.append(
            f"- #{r['rank']} [[投研笔记：{r['name']}({r['ticker']})]]（{r['sector']}）："
            f"综合 {r['composite_score']} 分，现价 {r['price']}，PE {r['pe']}x，股息 {r['dividend_yield']}%，安全边际 {r['margin_of_safety_pct']:+.1f}%"
        )
    if debate_notes:
        lines.extend(["", "## Top 3 多空复核", debate_notes.strip()])

    info = mod.write_doc(title, "\n".join(lines), tags=tags)
    return {
        "title": info["title"],
        "chunks": info["chunks"],
        "chars": info["chars"],
        "tags": info["tags"],
        "links": info["links"],
    }


def save_custom_note(title: str, text: str, tags: list[str] | None = None) -> dict[str, Any]:
    """Save an explicit research report or note into local-kb."""
    mod = _load_kb_mod()
    if mod is None:
        raise ValueError("本地知识库插件（local-kb）未启用，无法写入知识库")
    info = mod.write_doc(title, text, tags=tags or ["股票投研"])
    return {
        "title": info["title"],
        "chunks": info["chunks"],
        "chars": info["chars"],
        "tags": info["tags"],
        "links": info["links"],
    }
