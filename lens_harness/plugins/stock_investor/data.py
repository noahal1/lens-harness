"""Market data, technical indicators, valuation & multi-factor scoring engine.

Zero third-party dependencies (pure Python 3.12+ stdlib).
Supports A-shares (Tencent/EastMoney live HTTP) and US stocks (Yahoo Finance v8
chart HTTP), with automatic TTL caching and deterministic offline snapshot
fallback (set ``LENS_STOCK_OFFLINE=1`` to force offline mode in CI/tests).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

USD_CNY_RATE = 7.20
HKD_CNY_RATE = 0.92
_CACHE_TTL = 180.0
_CACHE_LOCK = threading.RLock()
_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_SEARCH_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}

# ---------------------------------------------------------------------------
# Curated offline universe (18 representative CN / US liquid stocks)
# Fundamentals are realistic educational research snapshots (clearly tagged
# ``offline_snapshot`` when live quotes are unavailable or offline mode is on).
# ---------------------------------------------------------------------------
_UNIVERSE_SEED: list[dict[str, Any]] = [
    {
        "ticker": "600519.SH", "code": "600519", "name": "贵州茅台",
        "aliases": ["茅台", "贵州茅台", "600519", "sh600519", "600519.sh", "moutai"],
        "market": "CN", "currency": "CNY", "sector": "食品饮料/白酒",
        "price": 1528.0, "prev_close": 1512.0, "pe": 21.8, "sector_pe": 26.5,
        "pb": 7.4, "roe": 31.2, "gross_margin": 91.8, "net_margin": 52.4,
        "revenue_yoy": 14.2, "profit_yoy": 15.1, "debt_ratio": 19.5,
        "dividend_yield": 3.45, "market_cap_b": 1919.0, "fcf_to_ni": 1.06,
        "main_flow_5d": 12.8, "analyst_buy_pct": 88.0, "beta": 0.78,
        "drift": 0.0014, "vol": 0.0155,
        "catalysts": ["高分红承诺提升现金回报确定性", "直销渠道占比稳步提升", "估值回到近五年中枢偏低分位"],
        "risks": ["高端消费复苏斜率偏缓", "批价短期波动影响渠道信心"],
    },
    {
        "ticker": "000858.SZ", "code": "000858", "name": "五粮液",
        "aliases": ["五粮液", "000858", "sz000858", "000858.sz"],
        "market": "CN", "currency": "CNY", "sector": "食品饮料/白酒",
        "price": 136.5, "prev_close": 135.2, "pe": 16.4, "sector_pe": 26.5,
        "pb": 3.9, "roe": 23.8, "gross_margin": 76.5, "net_margin": 36.2,
        "revenue_yoy": 10.6, "profit_yoy": 11.4, "debt_ratio": 24.1,
        "dividend_yield": 4.25, "market_cap_b": 529.0, "fcf_to_ni": 1.02,
        "main_flow_5d": 4.6, "analyst_buy_pct": 84.0, "beta": 0.85,
        "drift": 0.0011, "vol": 0.0175,
        "catalysts": ["股息率超 4% 具备红利防御属性", "核心单品控量挺价改善库存"],
        "risks": ["次高端价格带竞争加剧", "商务宴请需求修复仍需观察"],
    },
    {
        "ticker": "300750.SZ", "code": "300750", "name": "宁德时代",
        "aliases": ["宁德时代", "宁德", "300750", "sz300750", "300750.sz", "catl"],
        "market": "CN", "currency": "CNY", "sector": "电力设备/锂电",
        "price": 254.0, "prev_close": 249.6, "pe": 21.2, "sector_pe": 25.0,
        "pb": 4.6, "roe": 22.6, "gross_margin": 26.8, "net_margin": 13.6,
        "revenue_yoy": 12.8, "profit_yoy": 19.5, "debt_ratio": 61.8,
        "dividend_yield": 2.35, "market_cap_b": 1118.0, "fcf_to_ni": 1.35,
        "main_flow_5d": 18.4, "analyst_buy_pct": 91.0, "beta": 1.18,
        "drift": 0.0021, "vol": 0.0235,
        "catalysts": ["储能电芯出货高增与海外产能放量", "神行/麒麟高毛利产品占比提升", "经营现金流远超净利润"],
        "risks": ["海外贸易壁垒与关税扰动", "碳酸锂价格及整车厂降价压力"],
    },
    {
        "ticker": "002594.SZ", "code": "002594", "name": "比亚迪",
        "aliases": ["比亚迪", "byd", "002594", "sz002594", "002594.sz"],
        "market": "CN", "currency": "CNY", "sector": "汽车/新能源整车",
        "price": 292.0, "prev_close": 286.5, "pe": 22.5, "sector_pe": 24.0,
        "pb": 5.3, "roe": 24.1, "gross_margin": 21.4, "net_margin": 5.6,
        "revenue_yoy": 24.5, "profit_yoy": 26.8, "debt_ratio": 74.2,
        "dividend_yield": 1.25, "market_cap_b": 849.0, "fcf_to_ni": 1.18,
        "main_flow_5d": 15.2, "analyst_buy_pct": 89.0, "beta": 1.15,
        "drift": 0.0024, "vol": 0.024,
        "catalysts": ["DM5.0 混动周期带动单车盈利韧性", "出海销量与高阶智驾平权加速"],
        "risks": ["国内整车价格战持续压制净利率", "资产负债率偏高（应付账款周期拉长）"],
    },
    {
        "ticker": "600036.SH", "code": "600036", "name": "招商银行",
        "aliases": ["招商银行", "招行", "600036", "sh600036", "600036.sh", "cmb"],
        "market": "CN", "currency": "CNY", "sector": "银行/零售金融",
        "price": 39.8, "prev_close": 39.4, "pe": 6.8, "sector_pe": 6.5,
        "pb": 0.96, "roe": 15.4, "gross_margin": 64.0, "net_margin": 43.2,
        "revenue_yoy": 2.4, "profit_yoy": 4.2, "debt_ratio": 90.1,
        "dividend_yield": 5.15, "market_cap_b": 1004.0, "fcf_to_ni": 1.0,
        "main_flow_5d": 8.9, "analyst_buy_pct": 86.0, "beta": 0.72,
        "drift": 0.0012, "vol": 0.014,
        "catalysts": ["股息率超 5% 且不良率处于行业低位", "零售财富管理随权益市场回暖受益"],
        "risks": ["净息差仍处磨底阶段", "宏观信贷需求偏弱限制规模增速"],
    },
    {
        "ticker": "601318.SH", "code": "601318", "name": "中国平安",
        "aliases": ["中国平安", "平安", "601318", "sh601318", "601318.sh"],
        "market": "CN", "currency": "CNY", "sector": "非银金融/保险",
        "price": 52.6, "prev_close": 51.9, "pe": 8.6, "sector_pe": 10.2,
        "pb": 1.04, "roe": 13.8, "gross_margin": 48.0, "net_margin": 12.1,
        "revenue_yoy": 8.2, "profit_yoy": 18.4, "debt_ratio": 88.6,
        "dividend_yield": 4.68, "market_cap_b": 958.0, "fcf_to_ni": 0.98,
        "main_flow_5d": 6.4, "analyst_buy_pct": 83.0, "beta": 0.96,
        "drift": 0.0013, "vol": 0.0195,
        "catalysts": ["寿险 NBV 持续正增长叠加预定利率下调", "高分红 + 权益投资弹性共振"],
        "risks": ["长端利率下行带来的利差损担忧", "房地产敞口尾部减值扰动"],
    },
    {
        "ticker": "601088.SH", "code": "601088", "name": "中国神华",
        "aliases": ["中国神华", "神华", "601088", "sh601088", "601088.sh"],
        "market": "CN", "currency": "CNY", "sector": "煤炭/综合能源",
        "price": 41.2, "prev_close": 40.9, "pe": 13.1, "sector_pe": 11.8,
        "pb": 1.98, "roe": 15.2, "gross_margin": 35.8, "net_margin": 19.6,
        "revenue_yoy": 1.8, "profit_yoy": 2.9, "debt_ratio": 24.6,
        "dividend_yield": 5.65, "market_cap_b": 818.0, "fcf_to_ni": 1.24,
        "main_flow_5d": 5.1, "analyst_buy_pct": 81.0, "beta": 0.56,
        "drift": 0.0009, "vol": 0.013,
        "catalysts": ["煤电路港一体化锁定高现金流与低波动", "高分红率（>70%）提供强安全垫"],
        "risks": ["煤价中枢回落压缩盈利弹性", "双碳长期转型压制估值上限"],
    },
    {
        "ticker": "600900.SH", "code": "600900", "name": "长江电力",
        "aliases": ["长江电力", "长电", "600900", "sh600900", "600900.sh"],
        "market": "CN", "currency": "CNY", "sector": "公用事业/水电",
        "price": 29.4, "prev_close": 29.2, "pe": 21.5, "sector_pe": 19.5,
        "pb": 3.45, "roe": 16.4, "gross_margin": 59.4, "net_margin": 38.6,
        "revenue_yoy": 9.4, "profit_yoy": 14.2, "debt_ratio": 60.4,
        "dividend_yield": 3.35, "market_cap_b": 719.0, "fcf_to_ni": 1.48,
        "main_flow_5d": 4.2, "analyst_buy_pct": 85.0, "beta": 0.44,
        "drift": 0.0008, "vol": 0.011,
        "catalysts": ["六库联调增发效益与财务费用下行", "类债现金流资产受益无风险利率走低"],
        "risks": ["流域来水偏枯影响单季发电量", "防御风格切换时短期跑输成长股"],
    },
    {
        "ticker": "002475.SZ", "code": "002475", "name": "立讯精密",
        "aliases": ["立讯精密", "立讯", "002475", "sz002475", "002475.sz"],
        "market": "CN", "currency": "CNY", "sector": "电子/消费电子与AI互连",
        "price": 41.6, "prev_close": 40.8, "pe": 21.8, "sector_pe": 32.0,
        "pb": 4.4, "roe": 21.2, "gross_margin": 11.9, "net_margin": 5.2,
        "revenue_yoy": 16.8, "profit_yoy": 23.4, "debt_ratio": 60.2,
        "dividend_yield": 0.85, "market_cap_b": 300.0, "fcf_to_ni": 1.12,
        "main_flow_5d": 7.8, "analyst_buy_pct": 90.0, "beta": 1.24,
        "drift": 0.0019, "vol": 0.025,
        "catalysts": ["AI 服务器铜缆高速互连与通信业务放量", "端侧 AI 换机周期驱动盈利加速"],
        "risks": ["大客户营收集中度较高", "全球供应链关税政策不确定性"],
    },
    {
        "ticker": "688981.SH", "code": "688981", "name": "中芯国际",
        "aliases": ["中芯国际", "中芯", "688981", "sh688981", "688981.sh", "smic"],
        "market": "CN", "currency": "CNY", "sector": "半导体/晶圆代工",
        "price": 94.5, "prev_close": 91.2, "pe": 148.0, "sector_pe": 58.0,
        "pb": 4.9, "roe": 3.6, "gross_margin": 18.2, "net_margin": 7.4,
        "revenue_yoy": 26.2, "profit_yoy": -12.5, "debt_ratio": 34.5,
        "dividend_yield": 0.0, "market_cap_b": 754.0, "fcf_to_ni": 0.45,
        "main_flow_5d": 21.5, "analyst_buy_pct": 66.0, "beta": 1.52,
        "drift": 0.0038, "vol": 0.036,
        "catalysts": ["国产替代与成熟制程产能利用率回升", "政策与产业基金持续加持"],
        "risks": ["PE 超百倍且折旧高峰压制净利", "高波动特征明显，追高回撤风险大"],
    },
    {
        "ticker": "AAPL", "code": "AAPL", "name": "Apple",
        "aliases": ["aapl", "apple", "苹果"],
        "market": "US", "currency": "USD", "sector": "Technology/Consumer",
        "price": 228.5, "prev_close": 226.4, "pe": 31.4, "sector_pe": 30.5,
        "pb": 46.2, "roe": 145.0, "gross_margin": 46.2, "net_margin": 26.4,
        "revenue_yoy": 6.4, "profit_yoy": 9.8, "debt_ratio": 82.0,
        "dividend_yield": 0.45, "market_cap_b": 3460.0, "fcf_to_ni": 1.09,
        "main_flow_5d": 9.5, "analyst_buy_pct": 76.0, "beta": 1.12,
        "drift": 0.0013, "vol": 0.015,
        "catalysts": ["高毛利服务业务占比创新高", "巨额回购持续增厚 EPS 与现金回报"],
        "risks": ["硬件换机增速温和而估值高于历史均值", "大中华区竞争与反垄断监管压力"],
    },
    {
        "ticker": "MSFT", "code": "MSFT", "name": "Microsoft",
        "aliases": ["msft", "microsoft", "微软"],
        "market": "US", "currency": "USD", "sector": "Technology/Cloud AI",
        "price": 438.0, "prev_close": 434.2, "pe": 33.2, "sector_pe": 34.0,
        "pb": 11.4, "roe": 36.2, "gross_margin": 69.8, "net_margin": 35.6,
        "revenue_yoy": 15.8, "profit_yoy": 18.2, "debt_ratio": 46.5,
        "dividend_yield": 0.72, "market_cap_b": 3255.0, "fcf_to_ni": 0.94,
        "main_flow_5d": 14.1, "analyst_buy_pct": 94.0, "beta": 0.95,
        "drift": 0.0016, "vol": 0.016,
        "catalysts": ["Azure AI 工作负载持续加速商业化", "企业级 Copilot 订阅提升 ARPU"],
        "risks": ["AI 数据中心资本开支高企短期折旧承压", "云增速若低于预期易触发估值回撤"],
    },
    {
        "ticker": "NVDA", "code": "NVDA", "name": "NVIDIA",
        "aliases": ["nvda", "nvidia", "英伟达"],
        "market": "US", "currency": "USD", "sector": "Semiconductors/AI",
        "price": 134.8, "prev_close": 131.6, "pe": 44.5, "sector_pe": 38.0,
        "pb": 48.0, "roe": 96.4, "gross_margin": 74.6, "net_margin": 55.2,
        "revenue_yoy": 68.0, "profit_yoy": 74.0, "debt_ratio": 31.8,
        "dividend_yield": 0.03, "market_cap_b": 3310.0, "fcf_to_ni": 0.96,
        "main_flow_5d": 28.6, "analyst_buy_pct": 93.0, "beta": 1.68,
        "drift": 0.0028, "vol": 0.0295,
        "catalysts": ["Blackwell 架构产能爬坡与推理算力需求爆发", "CUDA 生态壁垒维持超 70% 毛利率"],
        "risks": ["大客户自研 ASIC 替代与 CapEx 周期见顶风险", "高 Beta 波动剧烈，需严格止损与分批建仓"],
    },
    {
        "ticker": "GOOGL", "code": "GOOGL", "name": "Alphabet",
        "aliases": ["googl", "goog", "google", "alphabet", "谷歌"],
        "market": "US", "currency": "USD", "sector": "Comm Services/AI Cloud",
        "price": 182.4, "prev_close": 180.1, "pe": 22.4, "sector_pe": 27.5,
        "pb": 6.9, "roe": 31.5, "gross_margin": 58.2, "net_margin": 27.8,
        "revenue_yoy": 14.5, "profit_yoy": 24.6, "debt_ratio": 28.4,
        "dividend_yield": 0.44, "market_cap_b": 2240.0, "fcf_to_ni": 0.91,
        "main_flow_5d": 11.2, "analyst_buy_pct": 89.0, "beta": 1.04,
        "drift": 0.0017, "vol": 0.0175,
        "catalysts": ["Cloud 营业利润率快速扩张 + TPU 成本优势", "在美股七巨头中 PEG 最具性价比"],
        "risks": ["生成式搜索竞争与美国反垄断诉讼不确定性", "AI CapEx 上行压制自由现金流转化"],
    },
    {
        "ticker": "META", "code": "META", "name": "Meta Platforms",
        "aliases": ["meta", "facebook", "脸书"],
        "market": "US", "currency": "USD", "sector": "Comm Services/Digital Ads",
        "price": 598.0, "prev_close": 590.5, "pe": 26.8, "sector_pe": 27.5,
        "pb": 9.2, "roe": 34.8, "gross_margin": 81.2, "net_margin": 35.9,
        "revenue_yoy": 20.4, "profit_yoy": 28.5, "debt_ratio": 34.0,
        "dividend_yield": 0.34, "market_cap_b": 1510.0, "fcf_to_ni": 0.92,
        "main_flow_5d": 13.4, "analyst_buy_pct": 90.0, "beta": 1.26,
        "drift": 0.0020, "vol": 0.021,
        "catalysts": ["AI 推荐算法显著提升广告转化率与单价", "高毛利社交矩阵提供强劲现金流"],
        "risks": ["Reality Labs 持续亏损与 AI 算力投入加码", "数字广告强周期属性受宏观扰动"],
    },
    {
        "ticker": "TSLA", "code": "TSLA", "name": "Tesla",
        "aliases": ["tsla", "tesla", "特斯拉"],
        "market": "US", "currency": "USD", "sector": "Auto/EV & Robotics",
        "price": 342.0, "prev_close": 330.0, "pe": 96.5, "sector_pe": 24.0,
        "pb": 15.8, "roe": 16.4, "gross_margin": 18.1, "net_margin": 11.2,
        "revenue_yoy": 5.2, "profit_yoy": -14.8, "debt_ratio": 42.5,
        "dividend_yield": 0.0, "market_cap_b": 1095.0, "fcf_to_ni": 0.58,
        "main_flow_5d": -6.2, "analyst_buy_pct": 48.0, "beta": 2.08,
        "drift": 0.0042, "vol": 0.042,
        "catalysts": ["FSD 自动驾驶、Robotaxi 与储能业务长期期权价值"],
        "risks": ["接近百倍 PE 严重透支远期预期", "汽车主业毛利率承压且波动极高（Beta > 2）"],
    },
    {
        "ticker": "BRK-B", "code": "BRK-B", "name": "Berkshire Hathaway",
        "aliases": ["brk-b", "brkb", "brk.b", "berkshire", "伯克希尔"],
        "market": "US", "currency": "USD", "sector": "Financials/Conglomerate",
        "price": 462.0, "prev_close": 460.2, "pe": 19.6, "sector_pe": 17.8,
        "pb": 1.56, "roe": 14.5, "gross_margin": 42.0, "net_margin": 21.8,
        "revenue_yoy": 8.4, "profit_yoy": 11.2, "debt_ratio": 45.2,
        "dividend_yield": 0.0, "market_cap_b": 996.0, "fcf_to_ni": 1.15,
        "main_flow_5d": 7.2, "analyst_buy_pct": 78.0, "beta": 0.68,
        "drift": 0.0010, "vol": 0.0115,
        "catalysts": ["巨额国债现金储备在震荡市具备极强防御与抄底能力", "保险浮存金与铁路能源资产稳健复利"],
        "risks": ["庞大体量限制超额增速", "股票组合波动影响账面净利"],
    },
    {
        "ticker": "JNJ", "code": "JNJ", "name": "Johnson & Johnson",
        "aliases": ["jnj", "johnson", "强生"],
        "market": "US", "currency": "USD", "sector": "Healthcare/Pharma",
        "price": 156.2, "prev_close": 155.4, "pe": 15.8, "sector_pe": 21.2,
        "pb": 5.2, "roe": 23.6, "gross_margin": 69.2, "net_margin": 20.5,
        "revenue_yoy": 5.4, "profit_yoy": 6.8, "debt_ratio": 58.6,
        "dividend_yield": 3.18, "market_cap_b": 376.0, "fcf_to_ni": 1.05,
        "main_flow_5d": 3.5, "analyst_buy_pct": 74.0, "beta": 0.54,
        "drift": 0.0006, "vol": 0.011,
        "catalysts": ["连续超 60 年股息增长 + AAA 级信用防御属性", "医疗器械与肿瘤管线稳步放量"],
        "risks": ["专利悬崖与诉讼和解支出扰动", "增长弹性弱于高景气科技板块"],
    },
]

_SEED_BY_TICKER: dict[str, dict[str, Any]] = {s["ticker"]: s for s in _UNIVERSE_SEED}
_ALIAS_MAP: dict[str, str] = {}
for _s in _UNIVERSE_SEED:
    _ALIAS_MAP[_s["ticker"].lower()] = _s["ticker"]
    _ALIAS_MAP[_s["code"].lower()] = _s["ticker"]
    _ALIAS_MAP[_s["name"].lower()] = _s["ticker"]
    for _a in _s.get("aliases", []):
        _ALIAS_MAP[_a.lower()] = _s["ticker"]

# Extended offline Chinese/HK stock directory so popular names resolve accurately
# even when LENS_STOCK_OFFLINE=1 (online mode additionally searches all 5,300+
# A-shares, HK, and US equities via Tencent Smartbox).
_EXTRA_STOCKS: list[tuple[str, str, str, list[str]]] = [
    ("688256.SH", "寒武纪", "CN", ["寒武纪", "寒武纪-u", "688256"]),
    ("688041.SH", "海光信息", "CN", ["海光信息", "海光", "688041"]),
    ("601899.SH", "紫金矿业", "CN", ["紫金矿业", "紫金", "601899"]),
    ("300760.SZ", "迈瑞医疗", "CN", ["迈瑞医疗", "迈瑞", "300760"]),
    ("000333.SZ", "美的集团", "CN", ["美的集团", "美的", "000333"]),
    ("000651.SZ", "格力电器", "CN", ["格力电器", "格力", "000651"]),
    ("601138.SH", "工业富联", "CN", ["工业富联", "富联", "601138"]),
    ("300059.SZ", "东方财富", "CN", ["东方财富", "东财", "300059"]),
    ("600030.SH", "中信证券", "CN", ["中信证券", "中信", "600030"]),
    ("603259.SH", "药明康德", "CN", ["药明康德", "药明", "603259"]),
    ("002415.SZ", "海康威视", "CN", ["海康威视", "海康", "002415"]),
    ("600276.SH", "恒瑞医药", "CN", ["恒瑞医药", "恒瑞", "600276"]),
    ("601012.SH", "隆基绿能", "CN", ["隆基绿能", "隆基", "601012"]),
    ("300274.SZ", "阳光电源", "CN", ["阳光电源", "阳光", "300274"]),
    ("601398.SH", "工商银行", "CN", ["工商银行", "工行", "601398"]),
    ("601939.SH", "建设银行", "CN", ["建设银行", "建行", "601939"]),
    ("600941.SH", "中国移动", "CN", ["中国移动", "中移动", "600941"]),
    ("600938.SH", "中国海油", "CN", ["中国海油", "中海油", "600938"]),
    ("601857.SH", "中国石油", "CN", ["中国石油", "中石油", "601857"]),
    ("300308.SZ", "中际旭创", "CN", ["中际旭创", "旭创", "300308"]),
    ("002371.SZ", "北方华创", "CN", ["北方华创", "华创", "002371"]),
    ("601127.SH", "赛力斯", "CN", ["赛力斯", "601127"]),
    ("600436.SH", "片仔癀", "CN", ["片仔癀", "600436"]),
    ("600887.SH", "伊利股份", "CN", ["伊利股份", "伊利", "600887"]),
    ("002714.SZ", "牧原股份", "CN", ["牧原股份", "牧原", "002714"]),
    ("002352.SZ", "顺丰控股", "CN", ["顺丰控股", "顺丰", "002352"]),
    ("000725.SZ", "京东方A", "CN", ["京东方", "京东方a", "000725"]),
    ("601919.SH", "中远海控", "CN", ["中远海控", "海控", "601919"]),
    ("00700.HK", "腾讯控股", "HK", ["腾讯", "腾讯控股", "00700", "00700.hk", "hk00700", "tencent"]),
    ("09988.HK", "阿里巴巴-W", "HK", ["阿里巴巴", "阿里", "09988", "09988.hk", "baba"]),
    ("03690.HK", "美团-W", "HK", ["美团", "美团-w", "03690", "03690.hk"]),
    ("01810.HK", "小米集团-W", "HK", ["小米", "小米集团", "01810", "01810.hk", "xiaomi"]),
    ("00941.HK", "中国移动(港)", "HK", ["00941", "00941.hk"]),
]
_EXTRA_BY_TICKER: dict[str, tuple[str, str]] = {t: (nm, mkt) for t, nm, mkt, _ in _EXTRA_STOCKS}
_EXTRA_ALIAS_MAP: dict[str, tuple[str, str, str]] = {}
for _t, _nm, _mkt, _als in _EXTRA_STOCKS:
    _EXTRA_ALIAS_MAP[_t.lower()] = (_t, _nm, _mkt)
    _EXTRA_ALIAS_MAP[_nm.lower()] = (_t, _nm, _mkt)
    for _al in _als:
        _EXTRA_ALIAS_MAP[_al.lower()] = (_t, _nm, _mkt)
_RESOLVED_NAMES: dict[str, str] = {}


def is_offline() -> bool:
    v = (os.environ.get("LENS_STOCK_OFFLINE") or "").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    try:
        from lens_harness.plugins import _REG
        if _REG is not None and bool(_REG.get_config("stock-investor").get("offline_mode")):
            return True
    except Exception:
        pass
    return False


def _det_rand(seed_key: str, idx: int) -> float:
    """Deterministic pseudo-random float in [-1, 1] without mutating global random."""
    h = hashlib.sha256(f"{seed_key}:{idx}".encode("utf-8")).digest()
    val = int.from_bytes(h[:4], "big") / 0xFFFFFFFF
    return val * 2.0 - 1.0


def _generate_bars(seed: dict[str, Any], count: int = 90) -> list[dict[str, Any]]:
    """Build deterministic realistic 90-day OHLCV bars anchored to ``seed['price']``."""
    target = float(seed["price"])
    drift = float(seed.get("drift", 0.001))
    vol = float(seed.get("vol", 0.018))
    ticker = seed["ticker"]

    # Build backward-anchored close path so last bar equals target price exactly.
    rets: list[float] = []
    for i in range(count):
        # Smooth cyclical wave + deterministic noise for realistic MACD/RSI structure
        wave = math.sin(i / 9.5 + (len(ticker) % 5)) * vol * 0.45
        noise = _det_rand(ticker, i) * vol * 0.85
        rets.append(drift + wave + noise)

    closes = [100.0]
    for r in rets[:-1]:
        closes.append(max(1.0, closes[-1] * (1.0 + r)))
    scale = target / closes[-1]
    closes = [round(c * scale, 2) for c in closes]
    closes[-1] = round(target, 2)
    if len(closes) >= 2 and seed.get("prev_close"):
        closes[-2] = round(float(seed["prev_close"]), 2)

    bars: list[dict[str, Any]] = []
    base_ts = int(time.time()) - count * 86400
    base_vol = max(500_000, int(seed.get("market_cap_b", 500) * 18_000))
    for i, c in enumerate(closes):
        prev_c = closes[i - 1] if i > 0 else c
        gap = _det_rand(ticker + ":gap", i) * vol * 0.25
        o = round(max(0.01, prev_c * (1.0 + gap)), 2)
        spread = abs(_det_rand(ticker + ":sp", i)) * vol * 0.9 + vol * 0.25
        hi = round(max(o, c) * (1.0 + spread * 0.55), 2)
        lo = round(max(0.01, min(o, c) * (1.0 - spread * 0.55)), 2)
        v_mult = 1.0 + 0.45 * abs((c - prev_c) / max(prev_c, 0.01)) / max(vol, 0.005)
        v_noise = 0.8 + 0.4 * ((_det_rand(ticker + ":v", i) + 1.0) / 2.0)
        volume = int(base_vol * v_mult * v_noise)
        day_str = time.strftime("%Y-%m-%d", time.gmtime(base_ts + i * 86400))
        bars.append({"date": day_str, "open": o, "high": hi, "low": lo, "close": c, "volume": volume})
    return bars


# ---------------------------------------------------------------------------
# Live Symbol Search (Tencent Smartbox) + Strict Symbol Resolution
# ---------------------------------------------------------------------------
def _smartbox_search(query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Query Tencent Smartbox for A-share / HK / US equities by name, pinyin, or code."""
    q = (query or "").strip()
    if not q:
        return []
    key = f"sb:{q.lower()}:{limit}"
    with _CACHE_LOCK:
        hit = _SEARCH_CACHE.get(key)
        if hit and (time.time() - hit[0]) < _CACHE_TTL:
            return list(hit[1])
    url = "https://smartbox.gtimg.cn/s3/?v=2&t=all&c=1&q=" + urllib.parse.quote(q)
    try:
        raw = _http_get(url, timeout=3.5, encoding="utf-8")
        m = re.search(r'v_hint="([^"]*)"', raw)
        if not m or not m.group(1) or m.group(1) == "N":
            return []
        body = m.group(1)
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in body.split("^"):
            parts = row.split("~")
            if len(parts) < 5:
                continue
            exch, code, raw_name, pinyin, kind = parts[0].lower(), parts[1], parts[2], parts[3], parts[4].upper()
            # Decode \uXXXX escapes safely
            try:
                name = json.loads(f'"{raw_name}"')
            except Exception:
                name = raw_name
            # Skip non-equity indices/bonds/futures unless nothing else matches
            if not kind.startswith("GP"):
                continue
            if exch in ("sh", "sz", "bj"):
                ticker = f"{code}.{exch.upper()}"
                market, currency = "CN", "CNY"
                prio = 0 if exch in ("sh", "sz") else 1
            elif exch == "hk":
                if not re.fullmatch(r"\d{5}", code):
                    continue
                ticker = f"{code}.HK"
                market, currency = "HK", "HKD"
                prio = 1
            elif exch == "us":
                sym = code.split(".")[0].upper()
                if code.lower().endswith(".ps") or not re.fullmatch(r"[A-Z]{1,5}(?:-[A-Z])?", sym):
                    continue
                ticker = sym
                market, currency = "US", "USD"
                prio = 2
            else:
                continue
            if ticker in seen:
                continue
            seen.add(ticker)
            _RESOLVED_NAMES[ticker] = name
            items.append({
                "ticker": ticker,
                "name": name,
                "market": market,
                "currency": currency,
                "pinyin": pinyin,
                "source": "live",
                "_prio": prio,
            })
        items.sort(key=lambda x: (0 if x["name"].lower() == q.lower() else 1, x["_prio"]))
        out = [{k: v for k, v in it.items() if k != "_prio"} for it in items[:limit]]
        with _CACHE_LOCK:
            _SEARCH_CACHE[key] = (time.time(), list(out))
        return out
    except Exception:
        return []


def search_symbols(query: str, *, limit: int = 8, force_offline: bool | None = None) -> list[dict[str, Any]]:
    """Search stocks by Chinese name, pinyin, or ticker (local curated + live Smartbox)."""
    q = (query or "").strip()
    low = q.lower()
    offline = is_offline() if force_offline is None else force_offline
    results: list[dict[str, Any]] = []
    seen: set[str] = set()

    # 1) Local curated 18-stock core universe
    for s in _UNIVERSE_SEED:
        if not q or (
            low in s["ticker"].lower()
            or low in s["code"].lower()
            or low in s["name"].lower()
            or any(low in a.lower() for a in s.get("aliases", []))
        ):
            if s["ticker"] not in seen:
                seen.add(s["ticker"])
                results.append({
                    "ticker": s["ticker"],
                    "name": s["name"],
                    "market": s["market"],
                    "currency": s["currency"],
                    "sector": s["sector"],
                    "price": s["price"],
                    "source": "curated",
                })

    # 2) Extended offline CN/HK directory
    if q:
        for t, nm, mkt, aliases in _EXTRA_STOCKS:
            if t in seen:
                continue
            if low in t.lower() or low in nm.lower() or any(low in a.lower() for a in aliases):
                seen.add(t)
                results.append({
                    "ticker": t,
                    "name": nm,
                    "market": mkt,
                    "currency": "HKD" if mkt == "HK" else "CNY",
                    "source": "directory",
                })

    # 3) Live Smartbox lookup for any A-share / HK / US equity
    if q and not offline:
        for it in _smartbox_search(q, limit=limit):
            if it["ticker"] not in seen:
                seen.add(it["ticker"])
                results.append(it)

    # Exact name/code match ranks first
    if q:
        results.sort(
            key=lambda x: (
                0 if x["name"].lower() == low or x["ticker"].lower() == low or x["ticker"].split(".")[0].lower() == low else 1,
                0 if x.get("source") == "curated" else (1 if x.get("source") == "live" else 2),
            )
        )
    return results[:limit]


def resolve_symbol(
    query: str,
    *,
    strict: bool = False,
    force_offline: bool | None = None,
) -> tuple[str, str]:
    """Resolve user ticker or Chinese stock name -> ``(canonical_ticker, market)``.

    Never silently falls back to 600519.SH (贵州茅台) for an unrecognized name:
    if *strict* is True (or a non-empty Chinese/unknown string cannot be resolved
    locally or online), raises ``ValueError`` with an actionable message.
    """
    raw = (query or "").strip()
    if not raw:
        if strict:
            raise ValueError("请输入股票代码或中文名称（如 300750、宁德时代、NVDA）")
        return "600519.SH", "CN"

    low = raw.lower()
    # 1) Exact match in curated universe
    if low in _ALIAS_MAP:
        t = _ALIAS_MAP[low]
        return t, _SEED_BY_TICKER[t]["market"]

    # 2) Exact match in extended offline CN/HK directory
    if low in _EXTRA_ALIAS_MAP:
        t, nm, mkt = _EXTRA_ALIAS_MAP[low]
        _RESOLVED_NAMES[t] = nm
        return t, mkt

    # 3) Explicit 6-digit A-share code (with optional sh/sz/bj prefix or .SH/.SZ/.BJ suffix)
    m_cn = re.search(r"(?:sh|sz|bj)?(\d{6})(?:\.(?:sh|sz|bj))?", low)
    if m_cn:
        code = m_cn.group(1)
        if code.startswith(("6", "9")):
            return f"{code}.SH", "CN"
        if code.startswith(("4", "8")):
            return f"{code}.BJ", "CN"
        return f"{code}.SZ", "CN"

    # 4) Explicit 5-digit HK code (e.g. 00700.HK / hk00700)
    m_hk = re.search(r"(?:hk(\d{5})|(\d{5})\.hk)", low)
    if m_hk:
        code = m_hk.group(1) or m_hk.group(2)
        return f"{code}.HK", "HK"

    # 5) Substring match against known aliases/names (longest alias wins)
    best_alias = ""
    best_res: tuple[str, str] | None = None
    for alias, ticker in _ALIAS_MAP.items():
        if len(alias) >= 2 and alias in low and len(alias) > len(best_alias):
            if alias.isascii() and alias.isalpha():
                if not re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
                    continue
            best_alias = alias
            best_res = (ticker, _SEED_BY_TICKER[ticker]["market"])
    for alias, (ticker, nm, mkt) in _EXTRA_ALIAS_MAP.items():
        if len(alias) >= 2 and alias in low and len(alias) > len(best_alias):
            if alias.isascii() and alias.isalpha():
                if not re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
                    continue
            best_alias = alias
            _RESOLVED_NAMES[ticker] = nm
            best_res = (ticker, mkt)
    if best_res:
        return best_res

    # 6) Live Smartbox lookup for any A-share / HK / US Chinese or English name
    offline = is_offline() if force_offline is None else force_offline
    if not offline:
        sb_hits = _smartbox_search(raw, limit=5)
        if sb_hits:
            return sb_hits[0]["ticker"], sb_hits[0]["market"]

    # 7) Explicit US ASCII ticker (1-5 letters, optional -B class suffix)
    if re.fullmatch(r"[A-Za-z]{1,5}(?:-[A-Za-z])?", raw):
        sym = raw.upper()
        return sym, "US"
    m_us = re.search(r"\b([A-Z]{1,5}(?:-[A-Z])?)\b", raw)
    if m_us and not re.search(r"[\u4e00-\u9fff]", raw):
        sym = m_us.group(1)
        return sym, "US"

    # 8) Fail loudly — NEVER silently substitute 贵州茅台 (600519.SH)!
    raise ValueError(
        f"未能识别股票「{raw}」。"
        + ("当前为离线模式，" if offline else "")
        + "请直接输入 6 位 A 股代码（如 688256 / 300750）、港股代码（如 00700.HK）、美股代码（如 NVDA），或关闭离线模式后按中文名联网检索。"
    )


# ---------------------------------------------------------------------------
# Optional Live HTTP Fetchers (Tencent A-share / Yahoo Finance US)
# ---------------------------------------------------------------------------
def _http_get(url: str, *, timeout: float = 4.0, encoding: str = "utf-8") -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; LensStockInvestor/1.0)",
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode(encoding, errors="replace")


def _tencent_prefix(ticker: str) -> str:
    code, _, exch = ticker.partition(".")
    exch = exch.upper()
    if exch == "HK":
        return f"hk{code}"
    if exch == "SH" or code.startswith("6"):
        return f"sh{code}"
    if exch == "BJ" or code.startswith(("4", "8")):
        return f"bj{code}"
    return f"sz{code}"


def _fetch_live_cn(ticker: str, seed: dict[str, Any] | None) -> dict[str, Any] | None:
    """Fetch live A-share quote + daily K-lines via Tencent Finance public endpoints."""
    sym = _tencent_prefix(ticker)
    try:
        raw_q = _http_get(f"https://qt.gtimg.cn/q={sym}", timeout=4.0, encoding="gbk")
        m = re.search(r'="([^"]+)"', raw_q)
        if not m:
            return None
        parts = m.group(1).split("~")
        if len(parts) < 46:
            return None
        name = parts[1].strip() or (seed["name"] if seed else ticker)
        price = float(parts[3] or 0)
        prev_close = float(parts[4] or price)
        if price <= 0:
            return None
        pe = float(parts[39]) if parts[39] and float(parts[39]) > 0 else (seed["pe"] if seed else 20.0)
        pb = float(parts[46]) if len(parts) > 46 and parts[46] and float(parts[46]) > 0 else (seed["pb"] if seed else 2.5)
        mcap = float(parts[45]) if len(parts) > 45 and parts[45] else (seed["market_cap_b"] if seed else 100.0)

        bars: list[dict[str, Any]] = []
        is_hk = ticker.endswith(".HK")
        k_endpoint = (
            f"https://web.ifzq.gtimg.cn/appstock/app/hkfqkline/get?param={sym},day,,,90,qfq"
            if is_hk
            else f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,,,90,qfq"
        )
        try:
            kraw = _http_get(k_endpoint, timeout=4.0)
            kobj = json.loads(kraw)
            node = (kobj.get("data") or {}).get(sym) or {}
            rows = node.get("qfqday") or node.get("day") or []
            for row in rows:
                if len(row) >= 6:
                    bars.append({
                        "date": str(row[0]),
                        "open": float(row[1]),
                        "close": float(row[2]),
                        "high": float(row[3]),
                        "low": float(row[4]),
                        "volume": int(float(row[5])),
                    })
        except Exception:
            bars = []

        base = dict(seed) if seed else {
            "ticker": ticker, "code": ticker.split(".")[0], "name": name,
            "market": "HK" if is_hk else "CN", "currency": "HKD" if is_hk else "CNY",
            "sector": "港股/综合" if is_hk else "A股/综合",
            "sector_pe": 22.0, "roe": 12.0, "gross_margin": 28.0, "net_margin": 11.0,
            "revenue_yoy": 8.0, "profit_yoy": 8.0, "debt_ratio": 52.0,
            "dividend_yield": 2.0, "fcf_to_ni": 0.95, "main_flow_5d": 0.0,
            "analyst_buy_pct": 70.0, "beta": 1.0,
            "catalysts": ["实时行情已接入，建议结合最新季报与行业景气度验证"],
            "risks": ["非内置核心池标的：财务因子采用中性基线，请复核最新财报"],
        }
        base.update({
            "ticker": ticker,
            "name": name,
            "price": round(price, 2),
            "prev_close": round(prev_close, 2),
            "change_pct": round((price - prev_close) / max(prev_close, 0.01) * 100.0, 2),
            "pe": round(pe, 2),
            "pb": round(pb, 2),
            "market_cap_b": round(mcap, 1),
            "bars": bars if len(bars) >= 25 else _generate_bars({**base, "price": price, "prev_close": prev_close}),
            "data_source": "live" if (len(bars) >= 25 and not seed) else "live_price+curated_fundamentals",
            "as_of": time.strftime("%Y-%m-%d %H:%M"),
        })
        return base
    except Exception:
        return None


def _fetch_live_us(ticker: str, seed: dict[str, Any] | None) -> dict[str, Any] | None:
    """Fetch live US quote + daily OHLCV via Yahoo Finance v8 chart API."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}?range=6mo&interval=1d"
    try:
        raw = _http_get(url, timeout=4.0)
        obj = json.loads(raw)
        res = ((obj.get("chart") or {}).get("result") or [None])[0]
        if not res:
            return None
        meta = res.get("meta") or {}
        ts_list = res.get("timestamp") or []
        quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
        opens = quote.get("open") or []
        highs = quote.get("high") or []
        lows = quote.get("low") or []
        closes = quote.get("close") or []
        vols = quote.get("volume") or []
        bars: list[dict[str, Any]] = []
        for i, ts in enumerate(ts_list):
            if i < len(closes) and closes[i] is not None and opens[i] is not None:
                bars.append({
                    "date": time.strftime("%Y-%m-%d", time.gmtime(ts)),
                    "open": round(float(opens[i]), 2),
                    "high": round(float(highs[i] or closes[i]), 2),
                    "low": round(float(lows[i] or closes[i]), 2),
                    "close": round(float(closes[i]), 2),
                    "volume": int(vols[i] or 0),
                })
        price = float(meta.get("regularMarketPrice") or (bars[-1]["close"] if bars else 0))
        prev_close = float(meta.get("chartPreviousClose") or meta.get("previousClose") or (bars[-2]["close"] if len(bars) >= 2 else price))
        if price <= 0:
            return None

        base = dict(seed) if seed else {
            "ticker": ticker, "code": ticker, "name": meta.get("shortName") or ticker,
            "market": "US", "currency": str(meta.get("currency") or "USD"), "sector": "US Equity",
            "pe": 24.0, "sector_pe": 25.0, "pb": 4.5, "roe": 16.0, "gross_margin": 42.0,
            "net_margin": 15.0, "revenue_yoy": 10.0, "profit_yoy": 11.0, "debt_ratio": 48.0,
            "dividend_yield": 1.0, "market_cap_b": 80.0, "fcf_to_ni": 0.95,
            "main_flow_5d": 0.0, "analyst_buy_pct": 72.0, "beta": 1.1,
            "catalysts": ["实时行情与近 6 月日线已拉取，请结合最新 10-Q/10-K 财报复核"],
            "risks": ["非内置核心池标的：财务因子采用中性基线，请复核最新财报"],
        }
        base.update({
            "ticker": ticker,
            "name": seed["name"] if seed else str(meta.get("shortName") or ticker),
            "price": round(price, 2),
            "prev_close": round(prev_close, 2),
            "change_pct": round((price - prev_close) / max(prev_close, 0.01) * 100.0, 2),
            "bars": bars[-90:] if len(bars) >= 25 else _generate_bars({**base, "price": price, "prev_close": prev_close}),
            "data_source": "live_price+curated_fundamentals" if seed else "live",
            "as_of": time.strftime("%Y-%m-%d %H:%M"),
        })
        return base
    except Exception:
        return None


def get_stock_snapshot(query: str, *, force_offline: bool | None = None) -> dict[str, Any]:
    """Fetch complete stock snapshot (quote + fundamentals + 90D OHLCV bars)."""
    offline = is_offline() if force_offline is None else force_offline
    ticker, market = resolve_symbol(query, strict=True, force_offline=offline)
    cache_key = f"{ticker}:{'off' if offline else 'live'}"

    with _CACHE_LOCK:
        hit = _CACHE.get(cache_key)
        if hit and (time.time() - hit[0]) < _CACHE_TTL:
            return dict(hit[1])

    seed = _SEED_BY_TICKER.get(ticker)
    snap: dict[str, Any] | None = None
    if not offline:
        snap = _fetch_live_cn(ticker, seed) if market in ("CN", "HK") else _fetch_live_us(ticker, seed)

    if snap is None:
        if seed is None:
            # Synthesize deterministic placeholder snapshot for a valid ticker in offline mode
            h_price = 45.0 + (int(hashlib.sha256(ticker.encode()).hexdigest()[:4], 16) % 180)
            known_nm = _RESOLVED_NAMES.get(ticker) or (_EXTRA_BY_TICKER.get(ticker, (ticker, market))[0])
            cur = "CNY" if market == "CN" else ("HKD" if market == "HK" else "USD")
            seed = {
                "ticker": ticker, "code": ticker.split(".")[0], "name": known_nm,
                "market": market, "currency": cur,
                "sector": "港股/综合" if market == "HK" else ("A股/综合" if market == "CN" else "US Equity"),
                "price": round(h_price, 2), "prev_close": round(h_price * 0.992, 2),
                "pe": 22.0, "sector_pe": 24.0, "pb": 2.8, "roe": 12.5, "gross_margin": 30.0,
                "net_margin": 11.0, "revenue_yoy": 9.0, "profit_yoy": 9.5, "debt_ratio": 48.0,
                "dividend_yield": 1.8, "market_cap_b": 60.0, "fcf_to_ni": 0.95,
                "main_flow_5d": 1.2, "analyst_buy_pct": 68.0, "beta": 1.05,
                "drift": 0.0008, "vol": 0.02,
                "catalysts": ["离线模式中性基线标的（联网后自动切换实时行情）"],
                "risks": ["当前使用离线合成快照，决策前请联网核实最新行情与公告"],
            }
        snap = dict(seed)
        snap["change_pct"] = round(
            (snap["price"] - snap["prev_close"]) / max(snap["prev_close"], 0.01) * 100.0, 2
        )
        snap["bars"] = _generate_bars(snap)
        snap["data_source"] = "offline_snapshot"
        snap["as_of"] = "offline-curated"

    with _CACHE_LOCK:
        _CACHE[cache_key] = (time.time(), dict(snap))
    return snap


def list_universe_tickers(market: str = "ALL") -> list[str]:
    m = (market or "ALL").upper()
    if m in ("CN", "US"):
        return [s["ticker"] for s in _UNIVERSE_SEED if s["market"] == m]
    return [s["ticker"] for s in _UNIVERSE_SEED]


# ---------------------------------------------------------------------------
# Pure-Python Technical Indicators
# ---------------------------------------------------------------------------
def _sma(values: list[float], period: int) -> float:
    if not values:
        return 0.0
    window = values[-period:] if len(values) >= period else values
    return sum(window) / len(window)


def _ema_series(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    k = 2.0 / (period + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


def compute_technicals(bars: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute MA5/20/60, RSI14, MACD(12,26,9), Bollinger(20,2σ), ATR14, support/resistance."""
    if not bars or len(bars) < 5:
        return {
            "price": 0.0, "ma5": 0.0, "ma20": 0.0, "ma60": 0.0, "rsi14": 50.0,
            "macd": 0.0, "macd_signal": 0.0, "macd_hist": 0.0, "macd_state": "neutral",
            "bb_upper": 0.0, "bb_mid": 0.0, "bb_lower": 0.0, "bb_pct_b": 0.5,
            "atr14": 0.0, "atr_pct": 2.0, "vol_ratio": 1.0,
            "ret_20d": 0.0, "ret_60d": 0.0, "max_dd_60d": 0.0,
            "support": 0.0, "resistance": 0.0, "range_pos_pct": 50.0,
            "trend": "consolidation", "score": 50.0, "stance": "neutral",
        }

    closes = [float(b["close"]) for b in bars]
    highs = [float(b["high"]) for b in bars]
    lows = [float(b["low"]) for b in bars]
    vols = [float(b["volume"]) for b in bars]
    price = closes[-1]

    ma5 = _sma(closes, 5)
    ma20 = _sma(closes, 20)
    ma60 = _sma(closes, 60)

    # Wilder RSI(14)
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    period = min(14, len(deltas))
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for g, l in zip(gains[period:], losses[period:]):
        avg_gain = (avg_gain * (period - 1) + g) / period
        avg_loss = (avg_loss * (period - 1) + l) / period
    if avg_loss <= 1e-12:
        rsi14 = 100.0 if avg_gain > 0 else 50.0
    else:
        rs = avg_gain / avg_loss
        rsi14 = 100.0 - (100.0 / (1.0 + rs))

    # MACD (12, 26, 9)
    ema12 = _ema_series(closes, 12)
    ema26 = _ema_series(closes, 26)
    macd_line = [a - b for a, b in zip(ema12, ema26)]
    sig_line = _ema_series(macd_line, 9)
    hist_line = [m - s for m, s in zip(macd_line, sig_line)]
    macd_now, sig_now, hist_now = macd_line[-1], sig_line[-1], hist_line[-1]
    prev_hist = hist_line[-2] if len(hist_line) >= 2 else hist_now
    if prev_hist <= 0 < hist_now:
        macd_state = "golden_cross"
    elif prev_hist >= 0 > hist_now:
        macd_state = "death_cross"
    elif hist_now > 0:
        macd_state = "bullish"
    else:
        macd_state = "bearish"

    # Bollinger Bands (20, 2σ)
    w20 = closes[-20:] if len(closes) >= 20 else closes
    bb_mid = sum(w20) / len(w20)
    variance = sum((x - bb_mid) ** 2 for x in w20) / max(len(w20), 1)
    std20 = math.sqrt(variance)
    bb_upper = bb_mid + 2.0 * std20
    bb_lower = max(0.01, bb_mid - 2.0 * std20)
    bb_pct_b = (price - bb_lower) / max(bb_upper - bb_lower, 1e-6)

    # ATR(14)
    trs: list[float] = []
    for i in range(1, len(bars)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    atr14 = sum(trs[-14:]) / max(len(trs[-14:]), 1) if trs else price * 0.02
    atr_pct = (atr14 / max(price, 0.01)) * 100.0

    # Momentum, Drawdown, Volume Ratio, Support/Resistance
    vol5 = _sma(vols, 5)
    vol20 = _sma(vols, 20)
    vol_ratio = vol5 / max(vol20, 1.0)
    c20 = closes[-21] if len(closes) >= 21 else closes[0]
    c60 = closes[-61] if len(closes) >= 61 else closes[0]
    ret_20d = (price - c20) / max(c20, 0.01) * 100.0
    ret_60d = (price - c60) / max(c60, 0.01) * 100.0

    recent60 = closes[-60:]
    peak = recent60[0]
    max_dd = 0.0
    for c in recent60:
        if c > peak:
            peak = c
        dd = (peak - c) / max(peak, 0.01) * 100.0
        if dd > max_dd:
            max_dd = dd

    support = min(lows[-20:])
    resistance = max(highs[-20:])
    hi_all, lo_all = max(highs), min(lows)
    range_pos = (price - lo_all) / max(hi_all - lo_all, 1e-6) * 100.0

    # Trend regime
    if price > ma5 > ma20 > ma60:
        trend = "strong_uptrend"
    elif price > ma20 and ma20 >= ma60 * 0.99:
        trend = "uptrend"
    elif price < ma20 and ma20 < ma60:
        trend = "downtrend"
    else:
        trend = "consolidation"

    # Composite technical score (0..100)
    score = 50.0
    if price > ma20:
        score += 10.0
    else:
        score -= 10.0
    if ma20 > ma60:
        score += 10.0
    else:
        score -= 8.0
    if price > ma5:
        score += 5.0
    if macd_state in ("golden_cross", "bullish"):
        score += 10.0 if macd_state == "golden_cross" else 6.0
    else:
        score -= 8.0 if macd_state == "death_cross" else 5.0
    if 42.0 <= rsi14 <= 66.0:
        score += 8.0  # healthy bullish momentum without overheat
    elif rsi14 < 32.0:
        score += 4.0  # oversold mean-reversion zone
    elif rsi14 > 74.0:
        score -= 10.0  # overbought chase risk
    if ret_20d > 2.0 and vol_ratio >= 1.0:
        score += 5.0
    if atr_pct > 4.2:
        score -= 6.0  # excessive daily turbulence

    score = round(max(5.0, min(98.0, score)), 1)
    stance = "bullish" if score >= 62.0 else ("bearish" if score <= 42.0 else "neutral")

    return {
        "price": round(price, 2),
        "ma5": round(ma5, 2),
        "ma20": round(ma20, 2),
        "ma60": round(ma60, 2),
        "rsi14": round(rsi14, 1),
        "macd": round(macd_now, 3),
        "macd_signal": round(sig_now, 3),
        "macd_hist": round(hist_now, 3),
        "macd_state": macd_state,
        "bb_upper": round(bb_upper, 2),
        "bb_mid": round(bb_mid, 2),
        "bb_lower": round(bb_lower, 2),
        "bb_pct_b": round(bb_pct_b, 2),
        "atr14": round(atr14, 2),
        "atr_pct": round(atr_pct, 2),
        "vol_ratio": round(vol_ratio, 2),
        "ret_20d": round(ret_20d, 2),
        "ret_60d": round(ret_60d, 2),
        "max_dd_60d": round(max_dd, 2),
        "support": round(support, 2),
        "resistance": round(resistance, 2),
        "range_pos_pct": round(range_pos, 1),
        "trend": trend,
        "score": score,
        "stance": stance,
    }


# ---------------------------------------------------------------------------
# Fundamental, Valuation, Sentiment & Multi-Factor Scoring
# ---------------------------------------------------------------------------
def compute_fundamentals(snap: dict[str, Any]) -> dict[str, Any]:
    roe = float(snap.get("roe", 12.0))
    gm = float(snap.get("gross_margin", 30.0))
    nm = float(snap.get("net_margin", 12.0))
    rev_yoy = float(snap.get("revenue_yoy", 8.0))
    prof_yoy = float(snap.get("profit_yoy", 8.0))
    debt = float(snap.get("debt_ratio", 50.0))
    fcf = float(snap.get("fcf_to_ni", 0.95))
    sector = str(snap.get("sector", ""))
    is_fin = any(k in sector for k in ("银行", "保险", "Financials"))

    # Quality (0..100)
    q = 45.0
    q += min(24.0, max(-15.0, (roe - 10.0) * 1.1))
    q += min(14.0, max(-8.0, (gm - 25.0) * 0.25))
    q += min(12.0, max(-10.0, (fcf - 0.85) * 28.0))
    if not is_fin:
        if debt < 40.0:
            q += 8.0
        elif debt > 72.0:
            q -= 10.0
    q = round(max(10.0, min(98.0, q)), 1)

    # Growth (0..100)
    g = 48.0
    g += min(26.0, max(-20.0, rev_yoy * 0.95))
    g += min(26.0, max(-24.0, prof_yoy * 0.9))
    g = round(max(10.0, min(98.0, g)), 1)

    # Safety / Balance sheet + dividend cushion (0..100)
    div_y = float(snap.get("dividend_yield", 0.0))
    beta = float(snap.get("beta", 1.0))
    safety = 55.0 + min(24.0, div_y * 4.5) - max(0.0, (beta - 1.0) * 22.0)
    if not is_fin and debt > 70.0:
        safety -= 12.0
    elif not is_fin and debt < 35.0:
        safety += 8.0
    if fcf >= 1.0:
        safety += 6.0
    safety = round(max(12.0, min(98.0, safety)), 1)

    composite = round(q * 0.50 + g * 0.30 + safety * 0.20, 1)
    stance = "bullish" if composite >= 64.0 else ("bearish" if composite <= 44.0 else "neutral")

    return {
        "roe": roe, "gross_margin": gm, "net_margin": nm,
        "revenue_yoy": rev_yoy, "profit_yoy": prof_yoy,
        "debt_ratio": debt, "fcf_to_ni": fcf, "dividend_yield": div_y,
        "quality_score": q, "growth_score": g, "safety_score": safety,
        "score": composite, "stance": stance,
    }


def compute_valuation(snap: dict[str, Any]) -> dict[str, Any]:
    price = float(snap.get("price", 100.0))
    pe = float(snap.get("pe", 20.0))
    sector_pe = float(snap.get("sector_pe", 24.0))
    pb = float(snap.get("pb", 3.0))
    prof_yoy = float(snap.get("profit_yoy", 10.0))
    roe = float(snap.get("roe", 15.0))
    div_y = float(snap.get("dividend_yield", 1.5))

    peg = round(pe / max(prof_yoy, 3.0), 2) if pe > 0 else 9.9
    rel_pe = pe / max(sector_pe, 1.0)

    # Anchor fair PE by quality-adjusted sector benchmark + growth premium
    fair_pe = sector_pe * (0.95 + min(0.35, max(-0.25, (roe - 15.0) * 0.01)))
    if prof_yoy >= 20.0:
        fair_pe *= 1.15
    elif prof_yoy < 0:
        fair_pe *= 0.80
    fair_pe = max(7.0, min(42.0, fair_pe))

    eps = price / max(pe, 0.1)
    fair_mid = round(eps * fair_pe, 2)
    fair_low = round(fair_mid * 0.86, 2)
    fair_high = round(fair_mid * 1.14, 2)
    mos_pct = round((fair_mid - price) / max(fair_mid, 0.01) * 100.0, 1)

    score = 52.0
    score += min(26.0, max(-32.0, (1.0 - rel_pe) * 42.0))
    if peg <= 1.1:
        score += 14.0
    elif peg <= 1.8:
        score += 6.0
    elif peg > 3.2:
        score -= 14.0
    score += min(12.0, div_y * 2.4)
    if pe > 65.0:
        score -= 18.0
    score = round(max(8.0, min(96.0, score)), 1)

    if mos_pct >= 10.0 and score >= 62.0:
        stance = "bullish"
        band = "低估/具安全边际"
    elif mos_pct <= -15.0 or pe > 65.0 or score <= 42.0:
        stance = "bearish"
        band = "估值偏贵/安全边际不足"
    else:
        stance = "neutral"
        band = "估值合理区间"

    return {
        "pe": pe, "sector_pe": sector_pe, "pb": pb, "peg": peg,
        "dividend_yield": div_y,
        "fair_value_low": fair_low, "fair_value_mid": fair_mid, "fair_value_high": fair_high,
        "margin_of_safety_pct": mos_pct, "valuation_band": band,
        "score": score, "stance": stance,
    }


def compute_sentiment(snap: dict[str, Any], tech: dict[str, Any]) -> dict[str, Any]:
    flow = float(snap.get("main_flow_5d", 0.0))
    buy_pct = float(snap.get("analyst_buy_pct", 70.0))
    vol_ratio = float(tech.get("vol_ratio", 1.0))
    rsi = float(tech.get("rsi14", 50.0))
    ret20 = float(tech.get("ret_20d", 0.0))

    score = 50.0
    score += min(18.0, max(-18.0, flow * 0.9))
    score += min(16.0, max(-16.0, (buy_pct - 65.0) * 0.55))
    if vol_ratio > 1.15 and ret20 > 0:
        score += 7.0
    elif vol_ratio > 1.3 and ret20 < -3.0:
        score -= 8.0
    # Contrarian overheat penalty
    overheat = rsi > 74.0
    if overheat:
        score -= 10.0
    score = round(max(10.0, min(95.0, score)), 1)
    stance = "bullish" if score >= 62.0 else ("bearish" if score <= 42.0 else "neutral")

    return {
        "main_flow_5d": flow,
        "analyst_buy_pct": buy_pct,
        "vol_ratio": vol_ratio,
        "overheat_warning": overheat,
        "catalysts": list(snap.get("catalysts") or []),
        "risks": list(snap.get("risks") or []),
        "score": score,
        "stance": stance,
    }


STYLE_WEIGHTS: dict[str, dict[str, float]] = {
    "balanced": {"value": 0.25, "quality": 0.25, "growth": 0.20, "tech": 0.15, "safety": 0.15},
    "value":    {"value": 0.45, "quality": 0.25, "growth": 0.05, "tech": 0.05, "safety": 0.20},
    "dividend": {"value": 0.30, "quality": 0.20, "growth": 0.05, "tech": 0.05, "safety": 0.40},
    "growth":   {"value": 0.10, "quality": 0.25, "growth": 0.40, "tech": 0.20, "safety": 0.05},
    "momentum": {"value": 0.05, "quality": 0.15, "growth": 0.20, "tech": 0.45, "safety": 0.15},
    "quality":  {"value": 0.20, "quality": 0.45, "growth": 0.15, "tech": 0.05, "safety": 0.15},
}

STYLE_LABELS: dict[str, str] = {
    "balanced": "综合均衡（GARP）",
    "value": "价值低估（安全边际）",
    "dividend": "高股息红利（稳健现金流）",
    "growth": "高景气成长",
    "momentum": "趋势动量",
    "quality": "护城河高质量",
}


def evaluate_stock(query: str, *, style: str = "balanced", force_offline: bool | None = None) -> dict[str, Any]:
    """Run full quantitative factor bundle for one stock."""
    snap = get_stock_snapshot(query, force_offline=force_offline)
    tech = compute_technicals(snap["bars"])
    fund = compute_fundamentals(snap)
    val = compute_valuation(snap)
    sent = compute_sentiment(snap, tech)

    st = style if style in STYLE_WEIGHTS else "balanced"
    w = STYLE_WEIGHTS[st]
    # For dividend style, boost actual dividend yield directly into safety component
    safety_eff = fund["safety_score"]
    if st == "dividend":
        safety_eff = min(99.0, safety_eff * 0.5 + min(100.0, snap.get("dividend_yield", 0.0) * 18.0) * 0.5)

    composite = round(
        val["score"] * w["value"]
        + fund["quality_score"] * w["quality"]
        + fund["growth_score"] * w["growth"]
        + tech["score"] * w["tech"]
        + safety_eff * w["safety"],
        1,
    )

    bars = snap.get("bars") or []
    price_series = [
        {"d": str(b["date"])[5:], "o": b["open"], "h": b["high"], "l": b["low"], "c": b["close"]}
        for b in bars[-36:]
    ]
    sparkline = [round(float(b["close"]), 2) for b in bars[-24:]]

    return {
        "ticker": snap["ticker"],
        "name": snap["name"],
        "market": snap["market"],
        "currency": snap["currency"],
        "sector": snap["sector"],
        "price": snap["price"],
        "change_pct": snap["change_pct"],
        "data_source": snap["data_source"],
        "as_of": snap["as_of"],
        "snapshot": {k: v for k, v in snap.items() if k != "bars"},
        "price_series": price_series,
        "sparkline": sparkline,
        "technicals": tech,
        "fundamentals": fund,
        "valuation": val,
        "sentiment": sent,
        "style": st,
        "composite_score": composite,
    }


def screen_universe(
    *,
    style: str = "balanced",
    market: str = "ALL",
    top_k: int = 5,
    custom_tickers: list[str] | None = None,
    force_offline: bool | None = None,
) -> list[dict[str, Any]]:
    """Score and rank stocks under the chosen factor style."""
    tickers = custom_tickers if custom_tickers else list_universe_tickers(market)
    rows = [evaluate_stock(t, style=style, force_offline=force_offline) for t in tickers]
    rows.sort(key=lambda r: r["composite_score"], reverse=True)
    return rows[: max(1, min(top_k, len(rows)))]
