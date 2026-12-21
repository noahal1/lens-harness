"""AI Hedge Fund × TradingAgents investment plugin for lens-harness.

Zero third-party dependencies. Provides:
1. Seven callable tools (``stock_quote``, ``stock_technicals``, ``stock_fundamentals``,
   ``stock_screen``, ``stock_plan``, ``portfolio_show``, ``portfolio_trade``).
2. Custom DSL node type ``stock_agent`` powering two end-to-end multi-agent
   orchestrations shipped in ``templates/``:
   - ``stock_invest_desk``: 4 parallel analysts -> parallel Bull/Bear debate ->
     Risk Manager sizing -> Portfolio Manager operation guide -> Human Approval
     gate -> Simulated Paper Execution.
   - ``stock_screener``: Universe fetch -> Multi-factor ranking -> Shortlist
     Bull/Bear review -> Actionable selection & allocation report.
"""
from __future__ import annotations

import importlib.util
import os
import re
import sys
from typing import Any, Callable

DISCLAIMER = (
    "⚠️ 免责声明：以上分析与操作指南仅用于研究与本地模拟演练，不构成任何真实投资建议。"
    "股市有风险，决策请结合最新公告与自身风险承受能力。"
)

_STOP_TICKERS = {
    "BUY", "SELL", "HOLD", "WATCH", "TRIM", "ADD", "USD", "CNY", "RMB", "HKD",
    "PE", "PB", "PEG", "ROE", "RSI", "MACD", "ATR", "MA", "EMA", "TOP", "ALL",
    "CN", "US", "HK", "GARP", "AI", "ETF", "EPS", "FCF", "NBV", "LLM", "OK",
}


def _load_sibling(mod_name: str):
    """Load sibling ``data.py`` / ``portfolio.py`` as a true singleton module."""
    pkg_name = f"lens_harness.plugins.stock_investor.{mod_name}"
    if pkg_name in sys.modules:
        return sys.modules[pkg_name]
    try:
        mod = __import__(pkg_name, fromlist=["*"])
        return mod
    except ImportError:
        here = os.path.dirname(os.path.abspath(__file__))
        fpath = os.path.join(here, f"{mod_name}.py")
        key = f"_lens_stock_investor_{mod_name}"
        if key in sys.modules:
            return sys.modules[key]
        spec = importlib.util.spec_from_file_location(key, fpath)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
        return mod


_data = _load_sibling("data")
_portfolio = _load_sibling("portfolio")
_kb = _load_sibling("kb_bridge")


def _cur_sym(currency: str) -> str:
    c = (currency or "CNY").upper()
    if c == "USD":
        return "$"
    if c == "HKD":
        return "HK$"
    return "¥"


def _fmt_price(val: float, currency: str) -> str:
    return f"{_cur_sym(currency)}{val:,.2f}"


def _stance_cn(stance: str) -> str:
    return {"bullish": "看多", "bearish": "看空", "neutral": "中性"}.get(stance, stance)


def _action_cn(action: str) -> str:
    return {
        "BUY": "分批买入",
        "ADD": "逢低加仓",
        "HOLD": "观望/持有",
        "TRIM": "逢高减仓",
        "SELL": "止盈/止损卖出",
    }.get(action, action)


# ---------------------------------------------------------------------------
# Natural language query parsing
# ---------------------------------------------------------------------------
_NL_NOISE_RE = re.compile(
    r"(?:请帮我|帮我|请问|请|分析一下|分析|看看|看下|查一下|查询|评估|研判|研究|诊断|给个|给我|生成|做一份|"
    r"操作指南|投资建议|投资分析|怎么看|怎么样|如何|走势|行情|现在|目前|是否|能不能|可以|值得买吗|能买吗|可以买吗|"
    r"买入|卖出|建仓|加仓|减仓|股票|标的|个股|一下|吗|呢|的|"
    r"高股息|低估值|成长|动量|质量|综合|均衡|稳健|保守|激进|防御|进取|A股|美股|港股|"
    r"预算\s*[:=：]?\s*\$?\s*\d+(?:\.\d+)?\s*(?:万|w|k|千)?|\d+(?:\.\d+)?\s*(?:万|w)|top\s*\d+|前\s*\d+)",
    re.IGNORECASE,
)


def _extract_nl_candidates(raw: str) -> list[str]:
    """Extract plausible stock name phrases from a natural Chinese/English question."""
    cleaned = _NL_NOISE_RE.sub(" ", raw or "")
    cleaned = re.sub(r"[，。！？、；：,.!?()（）【】\[\]\"'“”‘’]+", " ", cleaned)
    parts = [p.strip() for p in cleaned.split() if p.strip()]
    cands: list[str] = []
    seen: set[str] = set()
    for p in parts:
        if p not in seen and len(p) >= 2:
            seen.add(p)
            cands.append(p)
        # Also test contiguous Chinese chunks (2..6 chars) if phrase is still long
        zh_runs = re.findall(r"[\u4e00-\u9fff]{2,}", p)
        for run in zh_runs:
            if run not in seen:
                seen.add(run)
                cands.append(run)
            if len(run) > 4:
                for win in (4, 3, 2):
                    for i in range(0, len(run) - win + 1):
                        sub = run[i:i + win]
                        if sub not in seen:
                            seen.add(sub)
                            cands.append(sub)
    return cands


def parse_invest_request(
    text: str,
    *,
    default_budget: float | None = None,
    require_ticker: bool = False,
) -> dict[str, Any]:
    """Extract ticker, budget, risk_profile, screening style & market from free text."""
    raw = str(text or "").strip()
    low = raw.lower()

    # Risk profile
    if any(k in low for k in ("保守", "低风险", "防御", "稳妥", "conservative")):
        risk_profile = "conservative"
    elif any(k in low for k in ("激进", "进取", "高弹性", "高风险", "aggressive")):
        risk_profile = "aggressive"
    else:
        risk_profile = "balanced"

    # Screening factor style
    if any(k in low for k in ("高股息", "红利", "分红", "股息", "dividend")):
        style = "dividend"
    elif any(k in low for k in ("低估值", "价值", "安全边际", "便宜", "破净", "value")):
        style = "value"
    elif any(k in low for k in ("成长", "高景气", "业绩", "科技", "growth")):
        style = "growth"
    elif any(k in low for k in ("动量", "趋势", "突破", "强势", "momentum")):
        style = "momentum"
    elif any(k in low for k in ("质量", "护城河", "白马", "龙头", "quality")):
        style = "quality"
    else:
        style = "balanced"

    # Market filter
    has_cn = any(k in low for k in ("a股", "沪深", "科创", "创业板", "中国", "cn"))
    has_us = any(k in low for k in ("美股", "纳斯达克", "标普", "华尔街", "us"))
    if has_cn and not has_us:
        market = "CN"
    elif has_us and not has_cn:
        market = "US"
    else:
        market = "ALL"

    # Top K
    top_k = 5
    m_top = re.search(r"(?:top|前|选|精选)\s*(\d{1,2})", low)
    if m_top:
        top_k = max(2, min(10, int(m_top.group(1))))

    # Budget (in CNY)
    budget = default_budget
    m_bud = re.search(r"(?:预算|资金|本金|仓位|budget)\s*[:=：]?\s*(\$)?\s*(\d+(?:\.\d+)?)\s*(万|w|k|千)?", low)
    if not m_bud:
        m_bud = re.search(r"(\$)(\d+(?:\.\d+)?)\s*(万|w|k|千)?", low)
    if not m_bud:
        m_bud = re.search(r"(\d+(?:\.\d+)?)\s*(万|w)", low)
        if m_bud:
            val = float(m_bud.group(1)) * 10_000.0
            budget = round(val, 2)
            m_bud = None
    if m_bud:
        is_usd = bool(m_bud.group(1))
        val = float(m_bud.group(2))
        unit = m_bud.group(3) or ""
        if unit in ("万", "w"):
            val *= 10_000.0
        elif unit in ("k", "千"):
            val *= 1_000.0
        if is_usd:
            val *= _data.USD_CNY_RATE
        if val >= 1000:
            budget = round(val, 2)

    # Custom multi-ticker list (e.g. "600519, 000858, 600036")
    custom_tickers: list[str] = []
    if re.search(r"[,，、;/]", raw):
        parts = [p.strip() for p in re.split(r"[,，、;/]+", raw) if p.strip()]
        seen: set[str] = set()
        for p in parts:
            t, _ = _data.resolve_symbol(p)
            if t in _data._SEED_BY_TICKER or re.match(r"^\d{6}\.(SH|SZ|BJ)$", t):
                if t not in seen:
                    seen.add(t)
                    custom_tickers.append(t)
            elif re.fullmatch(r"[A-Z]{1,5}(?:-[A-Z])?", p.upper()) and p.upper() not in _STOP_TICKERS:
                if t not in seen:
                    seen.add(t)
                    custom_tickers.append(t)
        if len(custom_tickers) < 2:
            custom_tickers = []

    # Single ticker extraction
    ticker = ""
    # 1) Exact / substring match in curated + extended aliases
    best_alias = ""
    for alias, cand in _data._ALIAS_MAP.items():
        if len(alias) >= 2 and alias in low and len(alias) > len(best_alias):
            if alias.isascii() and alias.isalpha():
                if not re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
                    continue
            best_alias = alias
            ticker = cand
    for alias, (cand, nm, _mkt) in _data._EXTRA_ALIAS_MAP.items():
        if len(alias) >= 2 and alias in low and len(alias) > len(best_alias):
            if alias.isascii() and alias.isalpha():
                if not re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
                    continue
            best_alias = alias
            _data._RESOLVED_NAMES[cand] = nm
            ticker = cand
    # 2) Explicit 6-digit A-share or 5-digit HK code
    if not ticker:
        m6 = re.search(r"(?:sh|sz|bj)?(\d{6})(?:\.(?:sh|sz|bj))?", low)
        if m6:
            ticker, _ = _data.resolve_symbol(m6.group(0))
    if not ticker:
        mhk = re.search(r"(?:hk(\d{5})|(\d{5})\.hk)", low)
        if mhk:
            ticker, _ = _data.resolve_symbol(mhk.group(0))
    # 3) Explicit US ticker token (uppercase or standalone lowercase ASCII token)
    if not ticker:
        for tok in re.findall(r"\b([A-Z]{1,5}(?:-[A-Z])?)\b", raw):
            if tok not in _STOP_TICKERS:
                ticker, _ = _data.resolve_symbol(tok)
                break
    if not ticker:
        for tok in re.findall(r"\b([a-z]{2,5}(?:-[a-z])?)\b", raw):
            up = tok.upper()
            if up not in _STOP_TICKERS and up in _data._ALIAS_MAP:
                ticker = _data._ALIAS_MAP[tok]
                break
    # 4) Live Smartbox lookup across extracted Chinese/English entity phrases (when online)
    if not ticker and raw and not _data.is_offline():
        for cand_phrase in _extract_nl_candidates(raw):
            hits = _data.search_symbols(cand_phrase, limit=3)
            if hits:
                ticker = hits[0]["ticker"]
                break
    if not ticker:
        if require_ticker and raw:
            raise ValueError(
                f"未能从「{raw}」中识别到具体股票。"
                + ("当前为离线模式，" if _data.is_offline() else "")
                + "请包含准确股票名称或代码（如 688256 / 000063 / 中兴通讯 / 腾讯控股 / NVDA）。"
            )
        ticker = "300750.SZ"

    return {
        "raw": raw,
        "ticker": ticker,
        "risk_profile": risk_profile,
        "style": style,
        "market": market,
        "top_k": top_k,
        "budget": budget,
        "custom_tickers": custom_tickers,
    }


# ---------------------------------------------------------------------------
# Core Analysis & Decision Helpers (reused by both Tools and Graph Nodes)
# ---------------------------------------------------------------------------
def _risk_limits(profile: str) -> dict[str, float]:
    if profile == "conservative":
        return {"max_pos_pct": 0.15, "risk_per_trade": 0.010, "buy_threshold": 63.0, "sell_threshold": 46.0}
    if profile == "aggressive":
        return {"max_pos_pct": 0.30, "risk_per_trade": 0.022, "buy_threshold": 54.0, "sell_threshold": 40.0}
    return {"max_pos_pct": 0.22, "risk_per_trade": 0.015, "buy_threshold": 58.0, "sell_threshold": 43.0}


def build_analyst_signals(ev: dict[str, Any]) -> dict[str, dict[str, Any]]:
    snap = ev["snapshot"]
    tech = ev["technicals"]
    fund = ev["fundamentals"]
    val = ev["valuation"]
    sent = ev["sentiment"]
    cur = ev["currency"]

    return {
        "fundamentals": {
            "analyst": "基本面分析师（Buffett/Quality）",
            "stance": fund["stance"],
            "score": fund["score"],
            "confidence": round(min(95.0, 55.0 + abs(fund["score"] - 50.0) * 0.9), 1),
            "thesis": (
                f"ROE {fund['roe']:.1f}%、毛利率 {fund['gross_margin']:.1f}%、净利率 {fund['net_margin']:.1f}%，"
                f"营收同比 {fund['revenue_yoy']:+.1f}%、净利同比 {fund['profit_yoy']:+.1f}%，"
                f"质量分 {fund['quality_score']} / 成长分 {fund['growth_score']} / 安全分 {fund['safety_score']}。"
            ),
            "metrics": {
                "roe": fund["roe"], "gross_margin": fund["gross_margin"],
                "revenue_yoy": fund["revenue_yoy"], "profit_yoy": fund["profit_yoy"],
                "debt_ratio": fund["debt_ratio"], "fcf_to_ni": fund["fcf_to_ni"],
            },
            "risks": (
                ["净利增速为负，基本面处于筑底期"] if fund["profit_yoy"] < 0
                else (["资产负债率偏高，需留意现金流周转"] if fund["debt_ratio"] > 70 and "银行" not in ev["sector"] and "保险" not in ev["sector"] else [])
            ),
        },
        "technicals": {
            "analyst": "技术面分析师（Trend/Momentum）",
            "stance": tech["stance"],
            "score": tech["score"],
            "confidence": round(min(92.0, 52.0 + abs(tech["score"] - 50.0) * 0.85), 1),
            "thesis": (
                f"趋势结构 {tech['trend']}（现价 {_fmt_price(tech['price'], cur)} vs MA20 {_fmt_price(tech['ma20'], cur)} / "
                f"MA60 {_fmt_price(tech['ma60'], cur)}）；RSI14={tech['rsi14']}、MACD={tech['macd_state']}、"
                f"ATR14={_fmt_price(tech['atr14'], cur)}({tech['atr_pct']:.2f}%)；"
                f"支撑 {_fmt_price(tech['support'], cur)} / 阻力 {_fmt_price(tech['resistance'], cur)}。"
            ),
            "metrics": {
                "trend": tech["trend"], "rsi14": tech["rsi14"], "macd_state": tech["macd_state"],
                "atr14": tech["atr14"], "atr_pct": tech["atr_pct"],
                "support": tech["support"], "resistance": tech["resistance"],
                "ret_20d": tech["ret_20d"],
            },
            "risks": (
                [f"RSI14={tech['rsi14']} 处于超买区，短线追高易遭回撤"] if tech["rsi14"] > 72
                else ([f"日均波动 ATR={tech['atr_pct']:.1f}% 偏高，需放宽止损并降仓位"] if tech["atr_pct"] > 3.5 else [])
            ),
        },
        "valuation": {
            "analyst": "估值分析师（Graham Margin of Safety）",
            "stance": val["stance"],
            "score": val["score"],
            "confidence": round(min(94.0, 54.0 + abs(val["score"] - 50.0) * 0.85), 1),
            "thesis": (
                f"PE(TTM) {val['pe']:.1f}x（行业中枢 {val['sector_pe']:.1f}x）、PB {val['pb']:.2f}x、PEG {val['peg']:.2f}、"
                f"股息率 {val['dividend_yield']:.2f}%；合理估值区间 {_fmt_price(val['fair_value_low'], cur)}–{_fmt_price(val['fair_value_high'], cur)}，"
                f"安全边际 {val['margin_of_safety_pct']:+.1f}%（{val['valuation_band']}）。"
            ),
            "metrics": {
                "pe": val["pe"], "sector_pe": val["sector_pe"], "pb": val["pb"], "peg": val["peg"],
                "dividend_yield": val["dividend_yield"],
                "fair_value_mid": val["fair_value_mid"], "margin_of_safety_pct": val["margin_of_safety_pct"],
            },
            "risks": (
                [f"PE {val['pe']:.1f}x 显著高于行业中枢，安全边际为负 ({val['margin_of_safety_pct']:+.1f}%)"]
                if val["margin_of_safety_pct"] < -15 or val["pe"] > 65 else []
            ),
        },
        "sentiment": {
            "analyst": "情绪与资金面分析师（Flow/Catalysts）",
            "stance": sent["stance"],
            "score": sent["score"],
            "confidence": round(min(90.0, 50.0 + abs(sent["score"] - 50.0) * 0.8), 1),
            "thesis": (
                f"近 5 日主力资金净流向 {sent['main_flow_5d']:+.1f} 亿、量比 {sent['vol_ratio']:.2f}、"
                f"卖方一致看多比例 {sent['analyst_buy_pct']:.0f}%；"
                f"核心催化：{'；'.join(sent['catalysts'][:2]) or '暂无显著事件催化'}。"
            ),
            "metrics": {
                "main_flow_5d": sent["main_flow_5d"],
                "analyst_buy_pct": sent["analyst_buy_pct"],
                "vol_ratio": sent["vol_ratio"],
                "overheat_warning": sent["overheat_warning"],
            },
            "risks": list(snap.get("risks") or [])[:2],
        },
    }


def synthesize_bull_case(
    ev: dict[str, Any],
    signals: dict[str, dict[str, Any]],
    kb_context: list[dict[str, Any]] | None = None,
) -> str:
    cur = ev["currency"]
    f = signals.get("fundamentals", {})
    v = signals.get("valuation", {})
    t = signals.get("technicals", {})
    cats = ev["snapshot"].get("catalysts") or []
    pts = [
        f"1. **护城河与盈利质量**：{f.get('thesis', '盈利结构稳健')}",
        f"2. **估值与回报锚点**：{v.get('thesis', '估值具备吸引力')}",
        f"3. **趋势与资金验证**：{t.get('thesis', '')}；主力 5 日净流向 {ev['sentiment']['main_flow_5d']:+.1f} 亿，一致看多度 {ev['sentiment']['analyst_buy_pct']:.0f}%。",
    ]
    if cats:
        pts.append("4. **核心上涨催化**：" + "；".join(cats))
    if kb_context:
        kb_ref = "；".join(f"《{h['title']}》：{h['snippet'][:90]}" for h in kb_context[:2])
        pts.append(f"{len(pts) + 1}. **知识库研报佐证**：{kb_ref}")
    bull_votes = sum(1 for sig in signals.values() if sig.get("stance") == "bullish")
    return (
        f"### 多头研究员观点（Bull Researcher — {ev['name']} {ev['ticker']}）\n"
        f"- 多头信号票数：{bull_votes}/{len(signals)}，现价 {_fmt_price(ev['price'], cur)}\n"
        + "\n".join(pts)
    )


def synthesize_bear_case(
    ev: dict[str, Any],
    signals: dict[str, dict[str, Any]],
    kb_context: list[dict[str, Any]] | None = None,
) -> str:
    cur = ev["currency"]
    risks: list[str] = []
    for sig in signals.values():
        risks.extend(sig.get("risks") or [])
    for r in ev["snapshot"].get("risks") or []:
        if r not in risks:
            risks.append(r)
    tech = ev["technicals"]
    val = ev["valuation"]
    pts = [
        f"1. **下行压力与估值约束**：当前安全边际 {val['margin_of_safety_pct']:+.1f}%（PE {val['pe']:.1f}x vs 行业 {val['sector_pe']:.1f}x），若业绩不及预期将面临杀估值。",
        f"2. **波动与回撤测试**：近 60 日最大回撤 {tech['max_dd_60d']:.1f}%，日均 ATR {tech['atr_pct']:.2f}%；跌破支撑位 {_fmt_price(tech['support'], cur)} 将破坏上升结构。",
    ]
    if risks:
        pts.append("3. **具体风险清单**：" + "；".join(risks[:4]))
    else:
        pts.append("3. **宏观与风格风险**：需防范大盘系统性回撤及板块风格切换引发的流动性折价。")
    if kb_context:
        pts.append(f"4. **知识库历史复盘提醒**：已对照本地知识库中 {len(kb_context)} 篇笔记（如《{kb_context[0]['title']}》），需验证历史逻辑是否出现边际变化。")
    bear_votes = sum(1 for sig in signals.values() if sig.get("stance") == "bearish")
    return (
        f"### 空头研究员反驳（Bear Researcher — {ev['name']} {ev['ticker']}）\n"
        f"- 空头/警惕票数：{bear_votes}/{len(signals)}，现价 {_fmt_price(ev['price'], cur)}\n"
        + "\n".join(pts)
    )


def compute_risk_and_plan(
    ev: dict[str, Any],
    signals: dict[str, dict[str, Any]],
    *,
    risk_profile: str = "balanced",
    budget: float | None = None,
    port_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """AI Hedge Fund Risk Manager: sizing, ATR stop-loss, R:R ladder & hard vetoes."""
    port = port_summary or _portfolio.portfolio_summary()
    limits = _risk_limits(risk_profile)
    price = float(ev["price"])
    cur = ev["currency"]
    market = ev["market"]
    tech = ev["technicals"]
    val = ev["valuation"]
    atr = float(tech["atr14"]) or price * 0.02
    atr_pct = float(tech["atr_pct"]) or 2.0

    # Weighted consensus score
    w_map = {"fundamentals": 0.30, "valuation": 0.25, "technicals": 0.25, "sentiment": 0.20}
    consensus = 0.0
    w_sum = 0.0
    for k, w in w_map.items():
        if k in signals:
            consensus += float(signals[k].get("score", 50.0)) * w
            w_sum += w
    consensus = round(consensus / max(w_sum, 1e-6), 1)

    # Volatility-adjusted position cap
    vol_scale = min(1.0, 2.8 / max(atr_pct, 1.0)) if atr_pct > 2.8 else 1.0
    eff_cap_pct = round(limits["max_pos_pct"] * vol_scale, 4)

    # Portfolio context (if empty unfunded portfolio, use 100k planning baseline)
    port_equity = float(port.get("total_equity_cny") or 0.0)
    equity = float(budget) if (budget and budget > 0) else (port_equity if port_equity > 0 else 100_000.0)
    cash_cny = float(port.get("cash") or 0.0)
    holdings_only = cash_cny <= 1e-6
    existing_pos = next((p for p in port.get("positions", []) if p["ticker"] == ev["ticker"]), None)
    existing_shares = int(existing_pos["shares"]) if existing_pos else 0
    existing_mv_cny = float(existing_pos["market_value_cny"]) if existing_pos else 0.0
    existing_weight = (existing_mv_cny / max(equity, 1.0))

    # Hard risk vetoes & warnings
    vetoes: list[str] = []
    warnings: list[str] = []
    if val["pe"] > 70.0 and val["margin_of_safety_pct"] < -20.0:
        vetoes.append(f"估值过高风控否决：PE={val['pe']:.1f}x 且安全边际 {val['margin_of_safety_pct']:+.1f}%，禁止主动开仓")
    if tech["rsi14"] > 74.0:
        warnings.append(f"RSI14={tech['rsi14']} 超买警戒：切忌市价追高，只接受回踩均线低吸")
    if ev["fundamentals"]["profit_yoy"] < -10.0:
        warnings.append(f"净利润同比 {ev['fundamentals']['profit_yoy']:+.1f}%，盈利拐点尚未确认")

    # ATR-anchored stop-loss & tiered targets
    stop_dist = max(price * 0.045, min(price * 0.11, atr * 2.0))
    stop_loss = round(max(0.01, price - stop_dist), 2)
    stop_loss_pct = round((price - stop_loss) / max(price, 0.01) * 100.0, 1)
    t1 = round(price + stop_dist * 1.5, 2)
    t2 = round(price + stop_dist * 2.8, 2)
    rr_ratio = round((t2 - price) / max(price - stop_loss, 0.01), 2)
    entry_low = round(min(price * 0.985, max(stop_loss * 1.02, tech["ma20"] * 0.995)), 2)
    if entry_low >= price:
        entry_low = round(price * 0.975, 2)
    entry_high = round(price * 1.005, 2)

    # Action determination (no single-stock concentration cap veto)
    if vetoes:
        action = "SELL" if existing_shares > 0 and consensus < 50 else "HOLD"
    elif consensus >= limits["buy_threshold"]:
        action = "ADD" if existing_shares > 0 else "BUY"
    elif consensus <= limits["sell_threshold"]:
        action = "SELL" if existing_shares > 0 else "HOLD"
    else:
        action = "HOLD"

    # Position sizing
    price_cny = _portfolio._to_cny(price, cur)
    stop_per_share_cny = _portfolio._to_cny(price - stop_loss, cur)
    suggested_shares = 0
    order_action = "WATCH"

    if action in ("BUY", "ADD"):
        order_action = "BUY"
        cap_room_cny = equity * eff_cap_pct
        deployable_cny = cap_room_cny if holdings_only else min(cash_cny, cap_room_cny)
        risk_budget_cny = equity * limits["risk_per_trade"]
        shares_by_risk = int(risk_budget_cny // max(stop_per_share_cny, 0.01))
        shares_by_cap = int(deployable_cny // max(price_cny, 0.01))
        raw_shares = min(shares_by_risk, shares_by_cap)
        if market == "CN":
            suggested_shares = (raw_shares // 100) * 100
            if suggested_shares == 0 and shares_by_cap >= 100 and consensus >= limits["buy_threshold"] + 3:
                suggested_shares = 100
                warnings.append("按 1 手（100 股）最小交易单位建仓，单笔风险略高于常规预算")
            elif suggested_shares == 0 and (holdings_only or cash_cny >= price_cny * 100) and consensus >= limits["buy_threshold"] + 4:
                warnings.append(
                    f"最小 1 手（100 股）需 ¥{price_cny * 100:,.0f}，超出当前单票风控上限 ¥{cap_room_cny:,.0f}，风控建议观望或提高总资金预算"
                )
                action = "HOLD"
                order_action = "WATCH"
            elif suggested_shares == 0:
                warnings.append(f"可用现金 ¥{cash_cny:,.0f} 不足以购买最小 1 手（¥{price_cny * 100:,.0f}）")
                action = "HOLD"
                order_action = "WATCH"
        else:
            suggested_shares = max(0, raw_shares)
            if suggested_shares == 0:
                warnings.append("可用资金或风控额度不足以建仓，建议观望")
                action = "HOLD"
                order_action = "WATCH"
    elif action == "SELL" and existing_shares > 0:
        order_action = "SELL"
        suggested_shares = existing_shares

    est_amount_cny = round(suggested_shares * price_cny, 2)
    target_weight_pct = round(((existing_mv_cny + (est_amount_cny if order_action == "BUY" else 0.0)) / max(equity, 1.0)) * 100.0, 1)
    max_loss_cny = round(suggested_shares * stop_per_share_cny, 2)

    plan = {
        "ticker": ev["ticker"],
        "name": ev["name"],
        "market": market,
        "currency": cur,
        "data_source": ev["data_source"],
        "as_of": ev["as_of"],
        "risk_profile": risk_profile,
        "consensus_score": consensus,
        "action": action,
        "action_cn": _action_cn(action),
        "order_action": order_action,
        "price": price,
        "entry_zone": [entry_low, entry_high],
        "stop_loss": stop_loss,
        "stop_loss_pct": stop_loss_pct,
        "take_profit_1": t1,
        "take_profit_2": t2,
        "rr_ratio": rr_ratio,
        "suggested_shares": suggested_shares,
        "est_amount_cny": est_amount_cny,
        "target_weight_pct": target_weight_pct,
        "max_position_cap_pct": round(eff_cap_pct * 100.0, 1),
        "max_loss_cny": max_loss_cny,
        "existing_shares": existing_shares,
        "vetoes": vetoes,
        "warnings": warnings,
    }

    if order_action == "BUY" and suggested_shares > 0:
        approval_prompt = (
            f"是否批准执行模拟建仓计划？\n"
            f"- 标的：{ev['name']}（{ev['ticker']}）｜综合评分 {consensus}/100（{ev['data_source']}）\n"
            f"- 建议操作：**{_action_cn(action)} {suggested_shares} 股** @ {_fmt_price(price, cur)}"
            f"（约 ¥{est_amount_cny:,.0f}，目标仓位 {target_weight_pct:.1f}%）\n"
            f"- 建仓区间：{_fmt_price(entry_low, cur)} ~ {_fmt_price(entry_high, cur)}｜"
            f"硬止损：{_fmt_price(stop_loss, cur)}（-{stop_loss_pct:.1f}%）｜"
            f"目标位 T1 {_fmt_price(t1, cur)} / T2 {_fmt_price(t2, cur)}（盈亏比 1:{rr_ratio}）\n"
            f"点「批准」将记录至本地模拟持仓，点「拒绝」则仅保留研报不下单。\n{DISCLAIMER}"
        )
    elif order_action == "SELL" and suggested_shares > 0:
        approval_prompt = (
            f"是否批准执行模拟卖出计划？\n"
            f"- 标的：{ev['name']}（{ev['ticker']}）｜卖出 {suggested_shares} 股 @ {_fmt_price(price, cur)}\n"
            f"点「批准」将更新模拟持仓现金，点「拒绝」则维持现有持仓。\n{DISCLAIMER}"
        )
    else:
        reason = "；".join(vetoes or warnings) or "综合信号尚未达到开仓阈值"
        approval_prompt = (
            f"当前风控与投委会结论：**观望/持有（不主动买卖）**（{ev['name']} {ev['ticker']}，评分 {consensus}/100）\n"
            f"- 原因：{reason}\n"
            f"点「批准」将该标的加入本地模拟观察列表，点「拒绝」直接结束本次投研。\n{DISCLAIMER}"
        )

    return {"plan": plan, "approval_prompt": approval_prompt}


def format_operation_report(
    ev: dict[str, Any],
    signals: dict[str, dict[str, Any]],
    bull_case: str,
    bear_case: str,
    plan: dict[str, Any],
    kb_context: list[dict[str, Any]] | None = None,
) -> str:
    cur = ev["currency"]
    lines = [
        f"# 投研决策与操作指南：{ev['name']}（{ev['ticker']}）",
        f"> 数据源：`{ev['data_source']}`（{ev['as_of']}）｜市场：{ev['market']}｜行业：{ev['sector']}｜风险偏好：`{plan['risk_profile']}`",
        "",
        "## 1. 投资委员会核心结论",
        f"- **最终建议**：**{plan['action_cn']}（{plan['action']}）**｜综合评分：**{plan['consensus_score']} / 100**",
        f"- **现价 / 涨跌**：{_fmt_price(ev['price'], cur)}（{ev['change_pct']:+.2f}%）",
        f"- **建议股数与资金**：{plan['suggested_shares']} 股（约 ¥{plan['est_amount_cny']:,.0f}，目标仓位 {plan['target_weight_pct']:.1f}% / 风控上限 {plan['max_position_cap_pct']:.1f}%）",
        "",
        "## 2. 四维分析师信号矩阵（AI Hedge Fund 并行席位）",
        "| 分析师席位 | 立场 | 评分 | 置信度 | 核心依据 |",
        "|---|---|---|---|---|",
    ]
    for k in ("fundamentals", "technicals", "valuation", "sentiment"):
        sig = signals.get(k)
        if sig:
            lines.append(
                f"| {sig['analyst']} | {_stance_cn(sig['stance'])} | {sig['score']} | {sig['confidence']}% | {sig['thesis']} |"
            )

    lines.extend([
        "",
        "## 3. 多空研究员辩论摘要（TradingAgents）",
        bull_case,
        "",
        bear_case,
        "",
        "## 4. 量化交易操作指南（入场 / 仓位 / 止损 / 止盈）",
        f"- **分批入场区间**：{_fmt_price(plan['entry_zone'][0], cur)} – {_fmt_price(plan['entry_zone'][1], cur)}（建议分 2 批：首仓 50%，回踩均线或放量突破后补齐 50%）",
        f"- **硬性止损位**：{_fmt_price(plan['stop_loss'], cur)}（距现价 -{plan['stop_loss_pct']:.1f}%，基于 2×ATR 波动率，最大模拟回撤约 ¥{plan['max_loss_cny']:,.0f}）",
        f"- **阶梯止盈位**：T1 {_fmt_price(plan['take_profit_1'], cur)}（兑现 1/3 并将止损上移至成本价）；T2 {_fmt_price(plan['take_profit_2'], cur)}（盈亏比 1:{plan['rr_ratio']}，余仓沿 MA20 移动止盈）",
        f"- **逻辑失效条件**：收盘连续 2 日有效跌破硬止损位，或最新季报净利增速转负 / 出现重大监管利空，立即无条件降仓。",
    ])
    if plan.get("vetoes"):
        lines.append("- **风控硬否决**：" + "；".join(plan["vetoes"]))
    if plan.get("warnings"):
        lines.append("- **风控提示**：" + "；".join(plan["warnings"]))

    if kb_context:
        lines.extend(["", "## 5. 本地知识库参考依据"])
        for h in kb_context:
            sec = f" §{h['section']}" if h.get("section") else ""
            lines.append(f"- **《{h['title']}{sec}》**（相关度 {h['score']}）：{h['snippet']}")

    lines.extend(["", f"> {DISCLAIMER}"])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Seven Callable Tools (string wire format for llm_tool_loop / Studio agents)
# ---------------------------------------------------------------------------
def tool_quote(arg: str) -> str:
    """查询单只股票行情与基础估值（如 600519、贵州茅台、NVDA）。"""
    ev = _data.evaluate_stock(arg)
    cur = ev["currency"]
    v = ev["valuation"]
    f = ev["fundamentals"]
    return (
        f"{ev['name']} ({ev['ticker']}, {ev['market']}/{ev['sector']})\n"
        f"现价: {_fmt_price(ev['price'], cur)} ({ev['change_pct']:+.2f}%) | 数据源: {ev['data_source']}\n"
        f"PE: {v['pe']:.1f}x (行业 {v['sector_pe']:.1f}x) | PB: {v['pb']:.2f}x | 股息率: {v['dividend_yield']:.2f}%\n"
        f"ROE: {f['roe']:.1f}% | 营收同比: {f['revenue_yoy']:+.1f}% | 净利同比: {f['profit_yoy']:+.1f}%\n"
        f"综合评分: {ev['composite_score']}/100\n{DISCLAIMER}"
    )


def tool_technicals(arg: str) -> str:
    """计算股票技术指标（MA5/20/60、RSI14、MACD、布林带、ATR14 与支撑阻力）。"""
    ev = _data.evaluate_stock(arg)
    t = ev["technicals"]
    cur = ev["currency"]
    return (
        f"{ev['name']} ({ev['ticker']}) 技术面分析 [{_stance_cn(t['stance'])} {t['score']}/100]\n"
        f"趋势: {t['trend']} | 现价 {_fmt_price(t['price'], cur)} | MA5 {_fmt_price(t['ma5'], cur)} | MA20 {_fmt_price(t['ma20'], cur)} | MA60 {_fmt_price(t['ma60'], cur)}\n"
        f"RSI14: {t['rsi14']} | MACD: {t['macd']} (信号 {t['macd_signal']}, 状态 {t['macd_state']})\n"
        f"布林带: 上轨 {_fmt_price(t['bb_upper'], cur)} / 中轨 {_fmt_price(t['bb_mid'], cur)} / 下轨 {_fmt_price(t['bb_lower'], cur)} (%B={t['bb_pct_b']})\n"
        f"ATR14: {_fmt_price(t['atr14'], cur)} ({t['atr_pct']:.2f}%) | 20日收益 {t['ret_20d']:+.1f}% | 60日最大回撤 {t['max_dd_60d']:.1f}%\n"
        f"支撑位 {_fmt_price(t['support'], cur)} | 阻力位 {_fmt_price(t['resistance'], cur)}\n{DISCLAIMER}"
    )


def tool_fundamentals(arg: str) -> str:
    """评估股票基本面质量、成长性与估值安全边际。"""
    ev = _data.evaluate_stock(arg)
    f = ev["fundamentals"]
    v = ev["valuation"]
    cur = ev["currency"]
    return (
        f"{ev['name']} ({ev['ticker']}) 基本面与估值报告 [{ev['data_source']}]\n"
        f"质量分 {f['quality_score']} | 成长分 {f['growth_score']} | 安全分 {f['safety_score']} | 估值分 {v['score']}\n"
        f"ROE {f['roe']:.1f}% | 毛利率 {f['gross_margin']:.1f}% | 净利率 {f['net_margin']:.1f}% | 负债率 {f['debt_ratio']:.1f}% | FCF/净利 {f['fcf_to_ni']:.2f}\n"
        f"合理估值带: {_fmt_price(v['fair_value_low'], cur)} – {_fmt_price(v['fair_value_high'], cur)} (中枢 {_fmt_price(v['fair_value_mid'], cur)}, 安全边际 {v['margin_of_safety_pct']:+.1f}%)\n"
        f"结论: {v['valuation_band']}\n{DISCLAIMER}"
    )


def tool_screen(arg: str) -> str:
    """多因子选股筛选（支持：均衡/高股息/低估值/成长/动量/质量 + A股/美股 + 数量）。"""
    req = parse_invest_request(arg)
    rows = _data.screen_universe(
        style=req["style"],
        market=req["market"],
        top_k=req["top_k"],
        custom_tickers=req["custom_tickers"] or None,
    )
    style_lbl = _data.STYLE_LABELS.get(req["style"], req["style"])
    lines = [f"多因子选股结果（风格：{style_lbl}｜市场：{req['market']}｜前 {len(rows)} 名）"]
    for i, r in enumerate(rows, 1):
        v = r["valuation"]
        t = r["technicals"]
        cur = r["currency"]
        lines.append(
            f"{i}. {r['name']} ({r['ticker']}) 综合 {r['composite_score']}分 | 现价 {_fmt_price(r['price'], cur)} | "
            f"PE {v['pe']:.1f}x | 股息 {v['dividend_yield']:.2f}% | 安全边际 {v['margin_of_safety_pct']:+.1f}% | "
            f"趋势 {t['trend']} (RSI {t['rsi14']})"
        )
    lines.append(DISCLAIMER)
    return "\n".join(lines)


def tool_plan(arg: str) -> str:
    """为单只股票一键生成完整投研与风控操作指南（如 '中兴通讯 稳健'）。"""
    req = parse_invest_request(arg, require_ticker=True)
    ev = _data.evaluate_stock(req["ticker"])
    signals = build_analyst_signals(ev)
    bull = synthesize_bull_case(ev, signals)
    bear = synthesize_bear_case(ev, signals)
    rp = compute_risk_and_plan(ev, signals, risk_profile=req["risk_profile"], budget=req["budget"])
    return format_operation_report(ev, signals, bull, bear, rp["plan"])


def tool_portfolio_show(arg: str = "") -> str:
    """查看本地模拟组合持仓、现金、总浮盈亏与风控预警。"""
    summary = _portfolio.portfolio_summary(
        price_lookup=lambda tk: _data.get_stock_snapshot(tk)["price"]
    )
    lines = [
        f"模拟组合总览（账户文件：{summary['path']}）",
        f"总权益: ¥{summary['total_equity_cny']:,.2f} | 可用现金: ¥{summary['cash']:,.2f} ({summary['cash_pct']:.1f}%) | "
        f"持仓市值: ¥{summary['market_value_cny']:,.2f} | 累计盈亏: ¥{summary['total_pnl_cny']:+,.2f} ({summary['total_pnl_pct']:+.2f}%)",
    ]
    if summary["positions"]:
        lines.append("当前持仓:")
        for p in summary["positions"]:
            cur = p["currency"]
            lines.append(
                f"  - {p['name']} ({p['ticker']}): {p['shares']}股 | 成本 {_fmt_price(p['avg_cost'], cur)} | "
                f"现价 {_fmt_price(p['price'], cur)} | 占比 {p['weight_pct']:.1f}% | 盈亏 {p['pnl_pct']:+.2f}%"
            )
    else:
        lines.append("当前为空仓（可用 portfolio_trade BUY | 300750 | 100 或运行 stock_invest_desk 模拟建仓）。")
    if summary["watchlist"]:
        lines.append("观察列表: " + ", ".join(summary["watchlist"]))
    if summary["warnings"]:
        lines.append("风控预警: " + "；".join(summary["warnings"]))
    return "\n".join(lines)


def tool_portfolio_trade(arg: str) -> str:
    """记录模拟交易：'BUY | 300750 | 100 | 254 | 建仓备注'（价格可省，自动取最新价）。"""
    parts = [p.strip() for p in str(arg or "").split("|")]
    if len(parts) < 2:
        return "error: portfolio_trade expects 'BUY|SELL|WATCH | ticker | shares | [price] | [note]'"
    action = parts[0].upper()
    snap = _data.get_stock_snapshot(parts[1])
    shares = int(parts[2]) if len(parts) >= 3 and parts[2] else (0 if action == "WATCH" else 100)
    price = float(parts[3]) if len(parts) >= 4 and parts[3] else float(snap["price"])
    note = parts[4] if len(parts) >= 5 else ""
    try:
        res = _portfolio.execute_trade(
            action, snap["ticker"], shares, price,
            name=snap["name"], market=snap["market"], currency=snap["currency"], note=note,
        )
    except ValueError as exc:
        return f"error: {exc}"
    tr = res["trade"]
    return (
        f"模拟成交已记录：{tr['action']} {tr['name']}({tr['ticker']}) {tr['shares']}股 @ "
        f"{_fmt_price(tr['price'], tr['currency'])}（折合 ¥{tr['amount_cny']:,.2f}），剩余现金 ¥{res['cash']:,.2f}。"
    )


def tool_stock_kb_recall(arg: str) -> str:
    """检索本地知识库中与某只股票或行业相关的历史研报与自定义调研笔记。"""
    raw = str(arg or "").strip()
    if not raw:
        return "error: stock_kb_recall 需要股票名称、代码或行业关键词"
    try:
        ev = _data.evaluate_stock(raw)
        hits = _kb.recall_stock_knowledge(ev["ticker"], ev["name"], ev["sector"], force=True)
    except ValueError:
        hits = _kb.recall_stock_knowledge("", raw, "", extra_query=raw, force=True)
    if not hits:
        return f"知识库中暂无与「{raw}」相关的研报或笔记（可用 kb_write 或运行 stock_invest_desk 自动入库）。"
    lines = [f"知识库命中 {len(hits)} 篇与「{raw}」相关的笔记："]
    for h in hits:
        sec = f" §{h['section']}" if h.get("section") else ""
        lines.append(f"- [{h['title']}{sec}] (score={h['score']}): {h['snippet']}")
    return "\n".join(lines)


def tool_stock_kb_archive(arg: str) -> str:
    """对单只股票生成分析结论并一键归档写入本地知识库（带 [[双链]] 与 #股票投研 标签）。"""
    req = parse_invest_request(arg, require_ticker=True)
    ev = _data.evaluate_stock(req["ticker"])
    signals = build_analyst_signals(ev)
    kb_ctx = _kb.recall_stock_knowledge(ev["ticker"], ev["name"], ev["sector"])
    bull = synthesize_bull_case(ev, signals, kb_ctx)
    bear = synthesize_bear_case(ev, signals, kb_ctx)
    rp = compute_risk_and_plan(ev, signals, risk_profile=req["risk_profile"], budget=req["budget"])
    info = _kb.archive_desk_analysis(ev, signals, bull, bear, rp["plan"], force=True)
    if not info:
        return "error: 本地知识库插件（local-kb）未启用，无法归档"
    return f"已归档至本地知识库：《{info['title']}》（{info['chars']} 字，{info['chunks']} 块，双链：{', '.join(info['links'])}）。"


# ---------------------------------------------------------------------------
# Custom DSL Node Factory: type = "stock_agent"
# ---------------------------------------------------------------------------
VALID_ROLES = (
    "market_data",
    "fundamentals",
    "technicals",
    "valuation",
    "sentiment",
    "bull_researcher",
    "bear_researcher",
    "risk_manager",
    "portfolio_manager",
    "execution_gate",
    "paper_execute",
    "skip_trade",
    "universe_fetch",
    "factor_screen",
    "shortlist_debate",
    "pick_report",
)


def make_stock_agent(role: str = "market_data", **kwargs: Any) -> Callable:
    """Factory registered under plugin node type ``stock_agent``."""
    if role not in VALID_ROLES:
        raise ValueError(f"stock_agent unknown role {role!r}; have {VALID_ROLES}")

    def stock_node(state: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
        # ---------------- Desk roles (AI Hedge Fund × TradingAgents) --------
        if role == "market_data":
            q = state.get("question") or state.get("ticker") or ""
            port = _portfolio.portfolio_summary(quote_lookup=_quote_info)
            default_bud = port["total_equity_cny"] if port["total_equity_cny"] > 0 else 100_000.0
            req = parse_invest_request(str(q), default_budget=default_bud, require_ticker=bool(str(q).strip()))
            ev = _data.evaluate_stock(req["ticker"])
            kb_ctx = _kb.recall_stock_knowledge(ev["ticker"], ev["name"], ev["sector"])
            cur = ev["currency"]
            brief = (
                f"[行情与组合初始化] 标的：{ev['name']}({ev['ticker']})｜市场：{ev['market']}｜行业：{ev['sector']}｜"
                f"现价：{_fmt_price(ev['price'], cur)}({ev['change_pct']:+.2f}%)｜数据源：{ev['data_source']}｜"
                f"风险偏好：{req['risk_profile']}｜参考总资产：¥{req['budget']:,.0f}（股票总市值 ¥{port['market_value_cny']:,.0f} / 可用现金 ¥{port['cash']:,.0f}）。"
            )
            msgs = [{"role": "user", "content": brief}]
            logs = [brief]
            if kb_ctx:
                kb_lines = "\n".join(
                    f"- 《{h['title']}》：{h['snippet'][:140]}" for h in kb_ctx
                )
                kb_msg = f"[知识库调取] 命中 {len(kb_ctx)} 篇与 {ev['name']} 相关的本地研报/笔记：\n{kb_lines}"
                msgs.append({"role": "user", "content": kb_msg})
                logs.append(f"[知识库调取] 命中 {len(kb_ctx)} 篇笔记：{'、'.join(h['title'] for h in kb_ctx)}")
            return {
                "ticker": ev["ticker"],
                "stock_name": ev["name"],
                "risk_profile": req["risk_profile"],
                "budget": float(req["budget"] or default_bud),
                "market_snapshot": ev,
                "kb_context": kb_ctx,
                "portfolio_context": {
                    "cash": port["cash"],
                    "market_value_cny": port["market_value_cny"],
                    "total_equity_cny": port["total_equity_cny"],
                    "positions": port["positions"],
                    "warnings": port["warnings"],
                },
                "messages": msgs,
                "log": logs,
            }

        if role in ("fundamentals", "technicals", "valuation", "sentiment"):
            ev = state.get("market_snapshot") or _data.evaluate_stock(state.get("ticker") or "300750")
            sig = dict(build_analyst_signals(ev)[role])
            kb_ctx = list(state.get("kb_context") or [])
            if kb_ctx and role in ("fundamentals", "sentiment"):
                sig["thesis"] = sig["thesis"] + f"（已结合知识库《{kb_ctx[0]['title']}》等 {len(kb_ctx)} 篇笔记）"
            line = f"[{sig['analyst']}] 立场={_stance_cn(sig['stance'])} 评分={sig['score']} | {sig['thesis']}"
            return {
                "analyst_signals": {role: sig},
                "messages": [{"role": "user", "content": line}],
                "log": [line],
            }

        if role == "bull_researcher":
            ev = state.get("market_snapshot") or _data.evaluate_stock(state.get("ticker") or "300750")
            signals = state.get("analyst_signals") or build_analyst_signals(ev)
            kb_ctx = list(state.get("kb_context") or [])
            bull = synthesize_bull_case(ev, signals, kb_ctx)
            return {
                "bull_case": bull,
                "messages": [{"role": "assistant", "content": bull}],
                "log": [f"[多头研究员] 完成 {ev['name']} 看多论证" + (f"（参考 {len(kb_ctx)} 篇知识库）" if kb_ctx else "")],
            }

        if role == "bear_researcher":
            ev = state.get("market_snapshot") or _data.evaluate_stock(state.get("ticker") or "300750")
            signals = state.get("analyst_signals") or build_analyst_signals(ev)
            kb_ctx = list(state.get("kb_context") or [])
            bear = synthesize_bear_case(ev, signals, kb_ctx)
            return {
                "bear_case": bear,
                "messages": [{"role": "assistant", "content": bear}],
                "log": [f"[空头研究员] 完成 {ev['name']} 风险反驳" + (f"（参考 {len(kb_ctx)} 篇知识库）" if kb_ctx else "")],
            }

        if role == "risk_manager":
            ev = state.get("market_snapshot") or _data.evaluate_stock(state.get("ticker") or "300750")
            signals = state.get("analyst_signals") or build_analyst_signals(ev)
            rp = compute_risk_and_plan(
                ev,
                signals,
                risk_profile=str(state.get("risk_profile") or "balanced"),
                budget=state.get("budget"),
                port_summary=state.get("portfolio_context"),
            )
            plan = rp["plan"]
            line = (
                f"[风控官] 综合评分 {plan['consensus_score']}｜建议 {plan['action_cn']} {plan['suggested_shares']} 股｜"
                f"止损 {_fmt_price(plan['stop_loss'], plan['currency'])} (-{plan['stop_loss_pct']}%)｜"
                f"目标 T1/T2 {_fmt_price(plan['take_profit_1'], plan['currency'])}/{_fmt_price(plan['take_profit_2'], plan['currency'])} (1:{plan['rr_ratio']})"
            )
            return {
                "risk_assessment": plan,
                "operation_plan": plan,
                "approval_prompt": rp["approval_prompt"],
                "messages": [{"role": "user", "content": line}],
                "log": [line],
            }

        if role == "portfolio_manager":
            ev = state.get("market_snapshot") or _data.evaluate_stock(state.get("ticker") or "300750")
            signals = state.get("analyst_signals") or build_analyst_signals(ev)
            kb_ctx = list(state.get("kb_context") or [])
            bull = str(state.get("bull_case") or synthesize_bull_case(ev, signals, kb_ctx))
            bear = str(state.get("bear_case") or synthesize_bear_case(ev, signals, kb_ctx))
            plan = dict(state.get("operation_plan") or compute_risk_and_plan(ev, signals)["plan"])
            report = format_operation_report(ev, signals, bull, bear, plan, kb_ctx)
            archived = _kb.archive_desk_analysis(ev, signals, bull, bear, plan)
            logs = [f"[组合经理] 已签发 {ev['name']} 操作指南：{plan['action_cn']} {plan['suggested_shares']} 股"]
            if archived:
                logs.append(f"[知识入库] 已归档至本地知识库：《{archived['title']}》（{archived['chunks']} 块）")
            return {
                "report": report,
                "answer": report,
                "kb_archived": archived or {},
                "messages": [{"role": "assistant", "content": report}],
                "log": logs,
            }

        if role == "execution_gate":
            dec = str(state.get("decision") or "rejected")
            return {"log": [f"[人工交易闸门] 收到审批结果：{dec}"]}

        if role == "paper_execute":
            plan = dict(state.get("operation_plan") or {})
            ticker = str(plan.get("ticker") or state.get("ticker") or "300750.SZ")
            name = str(plan.get("name") or state.get("stock_name") or ticker)
            order_action = str(plan.get("order_action") or "WATCH")
            shares = int(plan.get("suggested_shares") or 0)
            price = float(plan.get("price") or 0.0)
            cur = str(plan.get("currency") or "CNY")
            mkt = str(plan.get("market") or "CN")
            note = f"stock_invest_desk 审批执行（评分 {plan.get('consensus_score', '-')}）"
            try:
                res = _portfolio.execute_trade(
                    order_action if (order_action in ("BUY", "SELL") and shares > 0) else "WATCH",
                    ticker,
                    shares,
                    price,
                    name=name,
                    market=mkt,
                    currency=cur,
                    stop_loss=plan.get("stop_loss"),
                    target_price=plan.get("take_profit_2"),
                    note=note,
                )
                tr = res["trade"]
                if tr["action"] == "WATCH":
                    msg = f"✅ 已将 {name}({ticker}) 加入本地模拟观察列表（无仓位变动，可用现金 ¥{res['cash']:,.2f}）。"
                else:
                    msg = (
                        f"✅ 模拟成交已完成：{tr['action']} {name}({ticker}) {tr['shares']} 股 @ "
                        f"{_fmt_price(tr['price'], cur)}（折合 ¥{tr['amount_cny']:,.2f}），"
                        f"止损 {_fmt_price(plan.get('stop_loss', price), cur)}，剩余现金 ¥{res['cash']:,.2f}。"
                    )
            except ValueError as exc:
                msg = f"⚠️ 模拟下单未执行：{exc}"
            report = str(state.get("report") or "")
            return {
                "execution_result": msg,
                "answer": (report + "\n\n---\n" + msg) if report else msg,
                "log": [f"[模拟执行] {msg}"],
            }

        if role == "skip_trade":
            plan = dict(state.get("operation_plan") or {})
            msg = (
                f"🛑 人工审批已拒绝执行：{plan.get('name', state.get('stock_name', ''))}({plan.get('ticker', state.get('ticker', ''))}) "
                f"未发生任何模拟仓位变动，研报已保留供复盘参考。"
            )
            report = str(state.get("report") or "")
            return {
                "execution_result": msg,
                "answer": (report + "\n\n---\n" + msg) if report else msg,
                "log": [f"[模拟执行] {msg}"],
            }

        # ---------------- Screener roles (Multi-Factor Stock Screener) ------
        if role == "universe_fetch":
            q = str(state.get("question") or "综合均衡 A股 前5")
            req = parse_invest_request(q)
            tickers = req["custom_tickers"] or _data.list_universe_tickers(req["market"])
            style_lbl = _data.STYLE_LABELS.get(req["style"], req["style"])
            kb_ctx = _kb.recall_stock_knowledge("", style_lbl, "", extra_query="股票投研")
            line = (
                f"[候选池构建] 风格：{style_lbl}｜市场：{req['market']}｜候选标的 {len(tickers)} 只｜"
                f"目标精选 Top {req['top_k']}（风险偏好：{req['risk_profile']}）"
            )
            msgs = [{"role": "user", "content": line}]
            logs = [line]
            if kb_ctx:
                kb_msg = "[知识库调取] 选股参考笔记：" + "；".join(f"《{h['title']}》" for h in kb_ctx[:3])
                msgs.append({"role": "user", "content": kb_msg})
                logs.append(kb_msg)
            return {
                "screen_params": {
                    "style": req["style"],
                    "style_label": style_lbl,
                    "market": req["market"],
                    "top_k": req["top_k"],
                    "risk_profile": req["risk_profile"],
                    "budget": req["budget"],
                },
                "candidates": tickers,
                "kb_context": kb_ctx,
                "messages": msgs,
                "log": logs,
            }

        if role == "factor_screen":
            params = dict(state.get("screen_params") or {})
            style = str(params.get("style") or "balanced")
            market = str(params.get("market") or "ALL")
            top_k = int(params.get("top_k") or 5)
            candidates = list(state.get("candidates") or []) or None
            ranked = _data.screen_universe(
                style=style, market=market, top_k=top_k, custom_tickers=candidates
            )
            compact = []
            for idx, r in enumerate(ranked, 1):
                compact.append({
                    "rank": idx,
                    "ticker": r["ticker"],
                    "name": r["name"],
                    "market": r["market"],
                    "currency": r["currency"],
                    "sector": r["sector"],
                    "price": r["price"],
                    "change_pct": r["change_pct"],
                    "data_source": r["data_source"],
                    "composite_score": r["composite_score"],
                    "value_score": r["valuation"]["score"],
                    "quality_score": r["fundamentals"]["quality_score"],
                    "growth_score": r["fundamentals"]["growth_score"],
                    "tech_score": r["technicals"]["score"],
                    "safety_score": r["fundamentals"]["safety_score"],
                    "pe": r["valuation"]["pe"],
                    "pb": r["valuation"]["pb"],
                    "dividend_yield": r["valuation"]["dividend_yield"],
                    "margin_of_safety_pct": r["valuation"]["margin_of_safety_pct"],
                    "trend": r["technicals"]["trend"],
                    "rsi14": r["technicals"]["rsi14"],
                    "atr14": r["technicals"]["atr14"],
                    "support": r["technicals"]["support"],
                    "resistance": r["technicals"]["resistance"],
                    "sparkline": r.get("sparkline") or [],
                    "catalysts": r["snapshot"].get("catalysts", []),
                    "risks": r["snapshot"].get("risks", []),
                })
            top_names = "、".join(f"{x['name']}({x['composite_score']})" for x in compact[:3])
            line = f"[多因子打分] 完成 {len(candidates or [])} 只标的打分排序，前三名：{top_names}"
            return {
                "ranked_stocks": compact,
                "messages": [{"role": "user", "content": line}],
                "log": [line],
            }

        if role == "shortlist_debate":
            ranked = list(state.get("ranked_stocks") or [])
            top3 = ranked[:3]
            sectors = {r["sector"] for r in top3}
            notes: list[str] = []
            for r in top3:
                cur = r["currency"]
                bull_pt = (r["catalysts"][0] if r.get("catalysts") else "因子得分领先")
                bear_pt = (r["risks"][0] if r.get("risks") else "关注大盘与业绩节奏")
                timing = (
                    "RSI 偏高，等待回踩均线低吸" if r["rsi14"] > 68
                    else ("趋势健康，可分批建仓" if r["trend"] in ("strong_uptrend", "uptrend") else "处于震荡筑底，适合左侧分批低吸")
                )
                notes.append(
                    f"- **{r['name']}（{r['ticker']}，{r['composite_score']}分）**\n"
                    f"  - 多头亮点：{bull_pt}（安全边际 {r['margin_of_safety_pct']:+.1f}%，股息 {r['dividend_yield']:.2f}%）\n"
                    f"  - 空头警示：{bear_pt}\n"
                    f"  - 择时建议：{timing}（参考支撑 {_fmt_price(r['support'], cur)} / 阻力 {_fmt_price(r['resistance'], cur)}）"
                )
            div_note = (
                "行业分散度良好（覆盖多个板块）" if len(sectors) >= min(2, len(top3))
                else "注意：前三名行业集中度较高，建仓时需合并控制单一行业总敞口 ≤ 35%"
            )
            debate_text = "\n".join(notes) + f"\n- **组合分散度检查**：{div_note}"
            return {
                "debate_notes": debate_text,
                "messages": [{"role": "assistant", "content": debate_text}],
                "log": [f"[精选多空复核] 完成 Top {len(top3)} 标的逻辑交叉验证"],
            }

        if role == "pick_report":
            params = dict(state.get("screen_params") or {})
            ranked = list(state.get("ranked_stocks") or [])
            debate = str(state.get("debate_notes") or "")
            style_lbl = params.get("style_label") or "综合均衡"
            lines = [
                f"# 多因子智能选股与配置指南（{style_lbl}｜市场：{params.get('market', 'ALL')}）",
                "",
                "## 1. 候选标的综合评分榜",
                "| 排名 | 标的 | 行业 | 现价 | 综合分 | 估值/质量/成长/技术 | PE | 股息率 | 安全边际 | 趋势/RSI |",
                "|---:|---|---|---:|---:|---|---:|---:|---:|---|",
            ]
            for r in ranked:
                cur = r["currency"]
                lines.append(
                    f"| {r['rank']} | {r['name']} ({r['ticker']}) | {r['sector']} | {_fmt_price(r['price'], cur)} | "
                    f"**{r['composite_score']}** | {r['value_score']}/{r['quality_score']}/{r['growth_score']}/{r['tech_score']} | "
                    f"{r['pe']:.1f}x | {r['dividend_yield']:.2f}% | {r['margin_of_safety_pct']:+.1f}% | "
                    f"{r['trend']} ({r['rsi14']}) |"
                )
            lines.extend([
                "",
                "## 2. 精选 Top 3 多空辩论与择时建议",
                debate,
                "",
                "## 3. 组合配置与纪律建议",
                "- **建议单票仓位**：Top 1–3 可按等权或波动率倒数分批配置，单票上限 15%–20%，保留 ≥ 20% 现金作为回撤加仓缓冲。",
                "- **风控纪律**：每笔建仓前设定 2×ATR 硬止损，单笔最大预期亏损控制在总资金 1.5% 以内。",
                f"- **下一步深度研判**：点击左侧模板 **`stock_invest_desk`**，输入榜单首位标的（如 `{ranked[0]['name'] if ranked else '宁德时代'}`），即可启动 4 分析师并行 + 多空辩论 + 风控仓位测算 + 人工审批模拟下单。",
                "",
                f"> {DISCLAIMER}",
            ])
            report = "\n".join(lines)
            archived = _kb.archive_screener_result(params, ranked, debate)
            logs = [f"[选股报告] 已生成 Top {len(ranked)} 选股与配置指南"]
            if archived:
                logs.append(f"[知识入库] 已归档至本地知识库：《{archived['title']}》")
            return {
                "report": report,
                "answer": report,
                "kb_archived": archived or {},
                "messages": [{"role": "assistant", "content": report}],
                "log": logs,
            }

        return {}

    stock_node.__name__ = f"stock_{role}_node"
    return stock_node


# ---------------------------------------------------------------------------
# DSH Plugin Commands (Studio RPC extension point — decoupled from studio.py)
# ---------------------------------------------------------------------------
def _quote_info(ticker: str) -> dict[str, Any]:
    snap = _data.get_stock_snapshot(ticker)
    bars = snap.get("bars") or []
    return {
        "price": snap["price"],
        "change_pct": snap.get("change_pct", 0.0),
        "sparkline": [round(float(b["close"]), 2) for b in bars[-24:]],
        "data_source": snap.get("data_source", ""),
    }


def cmd_stock_search(payload: dict[str, Any], session: Any) -> dict[str, Any]:
    """Autocomplete stock lookup by Chinese name, pinyin, or code (CN/HK/US)."""
    q = str(payload.get("query") or "").strip()
    limit = max(1, min(12, int(payload.get("limit") or 8)))
    items = _data.search_symbols(q, limit=limit)
    return {"ok": True, "query": q, "items": items}


def cmd_portfolio_status(payload: dict[str, Any], session: Any) -> dict[str, Any]:
    summary = _portfolio.portfolio_summary(quote_lookup=_quote_info)
    return {"ok": True, "portfolio": summary, "spec": session.spec, "runs": session.runs}


def cmd_portfolio_trade(payload: dict[str, Any], session: Any) -> dict[str, Any]:
    action = str(payload.get("action") or "BUY").strip().upper()
    ticker_raw = str(payload.get("ticker") or "").strip()
    if not ticker_raw:
        raise ValueError("portfolio_trade 需要 ticker（股票代码或中文名）")
    snap = _data.get_stock_snapshot(ticker_raw)
    shares = int(payload.get("shares") or (0 if action == "WATCH" else 100))
    price_raw = payload.get("price")
    price = float(price_raw) if (price_raw not in (None, "")) else float(snap["price"])
    sl_raw = payload.get("stop_loss")
    tp_raw = payload.get("target_price")
    stop_loss = float(sl_raw) if (sl_raw not in (None, "")) else None
    target_price = float(tp_raw) if (tp_raw not in (None, "")) else None
    note = str(payload.get("note") or "").strip()
    record_existing = bool(payload.get("record_existing"))
    res = _portfolio.execute_trade(
        action, snap["ticker"], shares, price,
        name=snap["name"], market=snap["market"], currency=snap["currency"],
        stop_loss=stop_loss, target_price=target_price, note=note,
        record_existing=record_existing,
    )
    tr = res["trade"]
    session.say("user", f"portfolio_trade {tr['action']} {tr['ticker']} {tr['shares']}")
    summary = _portfolio.portfolio_summary(quote_lookup=_quote_info)
    out = session._ok(
        f"模拟组合已记录：{tr['action']} **{tr['name']}({tr['ticker']})** {tr['shares']} 股 @ {tr['price']}，"
        f"剩余现金 ¥{res['cash']:,.2f}。",
    )
    out["portfolio"] = summary
    out["trade"] = tr
    return out


def cmd_portfolio_set_capital(payload: dict[str, Any], session: Any) -> dict[str, Any]:
    """Adjust available cash / initial capital freely without clearing holdings."""
    cash = float(payload["cash"]) if payload.get("cash") not in (None, "") else None
    init_c = float(payload["initial_cash"]) if payload.get("initial_cash") not in (None, "") else None
    delta = float(payload["delta"]) if payload.get("delta") not in (None, "") else None
    if cash is None and init_c is None and delta is None:
        raise ValueError("portfolio_set_capital 需要 cash、initial_cash 或 delta 至少一个字段")
    db = _portfolio.update_capital(cash=cash, initial_cash=init_c, delta=delta)
    session.say("user", f"portfolio_set_capital cash={db['cash']}")
    summary = _portfolio.portfolio_summary(quote_lookup=_quote_info)
    out = session._ok(
        f"已调整组合资金：可用现金 ¥{db['cash']:,.2f}，总资产 ¥{summary['total_equity_cny']:,.2f}。"
    )
    out["portfolio"] = summary
    return out


def cmd_stock_kb_save(payload: dict[str, Any], session: Any) -> dict[str, Any]:
    """Explicitly save a stock analysis or custom note into local-kb."""
    title = str(payload.get("title") or "").strip()
    text = str(payload.get("text") or "").strip()
    raw_tags = payload.get("tags")
    tags = [str(x).strip() for x in raw_tags if str(x).strip()] if isinstance(raw_tags, list) else None
    if not title or not text:
        raise ValueError("stock_kb_save 需要 title 和 text 字段")
    info = _kb.save_custom_note(title, text, tags=tags)
    session.say("user", f"stock_kb_save {info['title']}")
    out = session._ok(f"已归档至本地知识库：**{info['title']}**（{info['chars']} 字，{info['chunks']} 块）。")
    out["kb_archived"] = info
    return out


def cmd_portfolio_reset(payload: dict[str, Any], session: Any) -> dict[str, Any]:
    default_cash = _portfolio.DEFAULT_INITIAL_CASH
    try:
        from lens_harness.plugins import _REG
        if _REG is not None:
            cfg_cash = _REG.get_config("stock-investor").get("initial_cash")
            if cfg_cash is not None and float(cfg_cash) >= 0:
                default_cash = float(cfg_cash)
    except Exception:
        pass
    cash = float(payload["cash"]) if payload.get("cash") not in (None, "") else default_cash
    _portfolio.reset_portfolio(cash)
    session.say("user", f"portfolio_reset cash={cash}")
    summary = _portfolio.portfolio_summary(quote_lookup=_quote_info)
    out = session._ok(f"模拟投资组合已重置，初始现金：¥{cash:,.2f}。")
    out["portfolio"] = summary
    return out
