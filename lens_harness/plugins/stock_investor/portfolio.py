"""Thread-safe local paper portfolio for stock-investor plugin.

Zero dependencies (stdlib JSON + atomic temp-file replace + RLock).
Default store: ``~/.lens-stock/portfolio.json`` (override with
``LENS_STOCK_PORTFOLIO_PATH``).
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import uuid
from typing import Any, Callable

DEFAULT_INITIAL_CASH = 0.0
USD_CNY_RATE = 7.20
HKD_CNY_RATE = 0.92
_LOCK = threading.RLock()


def portfolio_path() -> str:
    env = os.environ.get("LENS_STOCK_PORTFOLIO_PATH")
    if env:
        return env
    try:
        from lens_harness.plugins import _REG
        if _REG is not None:
            cfg_p = str(_REG.get_config("stock-investor").get("portfolio_path") or "").strip()
            if cfg_p:
                return os.path.expanduser(cfg_p)
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), ".lens-stock", "portfolio.json")


def _default_db(initial_cash: float = DEFAULT_INITIAL_CASH) -> dict[str, Any]:
    return {
        "version": 1,
        "currency": "CNY",
        "initial_cash": round(float(initial_cash), 2),
        "cash": round(float(initial_cash), 2),
        "positions": {},
        "trades": [],
        "watchlist": [],
        "updated_at": time.time(),
    }


def load_portfolio() -> dict[str, Any]:
    with _LOCK:
        path = portfolio_path()
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                return _default_db()
            data.setdefault("version", 1)
            data.setdefault("currency", "CNY")
            data.setdefault("initial_cash", DEFAULT_INITIAL_CASH)
            data.setdefault("cash", DEFAULT_INITIAL_CASH)
            data.setdefault("positions", {})
            data.setdefault("trades", [])
            data.setdefault("watchlist", [])
            return data
        except (OSError, ValueError):
            return _default_db()


def save_portfolio(db: dict[str, Any]) -> None:
    with _LOCK:
        path = os.path.abspath(portfolio_path())
        parent = os.path.dirname(path)
        os.makedirs(parent, exist_ok=True)
        db["updated_at"] = time.time()
        fd, tmp = tempfile.mkstemp(prefix=".portfolio.", suffix=".tmp", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(db, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


def reset_portfolio(cash: float = DEFAULT_INITIAL_CASH) -> dict[str, Any]:
    if cash < 0:
        raise ValueError("initial cash must be >= 0")
    with _LOCK:
        db = _default_db(cash)
        save_portfolio(db)
        return db


def update_capital(
    *,
    cash: float | None = None,
    initial_cash: float | None = None,
    delta: float | None = None,
) -> dict[str, Any]:
    """Freely adjust available cash / initial capital without wiping open positions.

    Adjusting cash automatically shifts ``initial_cash`` by the net deposit/withdrawal
    unless ``initial_cash`` is explicitly supplied, so adding/removing cash never
    distorts cumulative P&L.
    """
    with _LOCK:
        db = load_portfolio()
        old_cash = float(db.get("cash", 0.0))
        old_init = float(db.get("initial_cash", DEFAULT_INITIAL_CASH))
        new_cash = old_cash
        if delta is not None:
            new_cash = round(old_cash + float(delta), 2)
        if cash is not None:
            new_cash = round(float(cash), 2)
        if new_cash < 0:
            raise ValueError("可用现金不能小于 0")
        net_flow = new_cash - old_cash
        db["cash"] = new_cash
        if initial_cash is not None:
            ic = round(float(initial_cash), 2)
            if ic < 0:
                raise ValueError("初始资金不能小于 0")
            db["initial_cash"] = ic
        else:
            db["initial_cash"] = round(max(0.0, old_init + net_flow), 2)
        save_portfolio(db)
        return db


def _to_cny(amount: float, currency: str) -> float:
    c = (currency or "CNY").upper()
    if c == "USD":
        return amount * USD_CNY_RATE
    if c == "HKD":
        return amount * HKD_CNY_RATE
    return amount


def portfolio_summary(
    price_lookup: Callable[[str], float | None] | None = None,
    quote_lookup: Callable[[str], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Compute mark-to-market equity, position weights, unrealized P&L, sparklines & warnings."""
    with _LOCK:
        db = load_portfolio()
        cash = round(float(db.get("cash", 0.0)), 2)
        initial_cash = float(db.get("initial_cash", DEFAULT_INITIAL_CASH))
        positions_out: list[dict[str, Any]] = []
        market_value_cny = 0.0
        cost_basis_cny = 0.0

        for ticker, pos in sorted((db.get("positions") or {}).items()):
            shares = int(pos.get("shares", 0))
            if shares <= 0:
                continue
            avg_cost = float(pos.get("avg_cost", 0.0))
            currency = str(pos.get("currency") or "CNY").upper()
            live_price = None
            change_pct = 0.0
            sparkline: list[float] = []
            data_source = ""
            if quote_lookup is not None:
                try:
                    qinfo = quote_lookup(ticker)
                    if isinstance(qinfo, dict):
                        live_price = qinfo.get("price")
                        change_pct = float(qinfo.get("change_pct") or 0.0)
                        sparkline = list(qinfo.get("sparkline") or [])
                        data_source = str(qinfo.get("data_source") or "")
                except Exception:
                    pass
            elif price_lookup is not None:
                try:
                    live_price = price_lookup(ticker)
                except Exception:
                    live_price = None
            cur_price = float(live_price) if (live_price and float(live_price) > 0) else avg_cost
            mv_native = cur_price * shares
            cost_native = avg_cost * shares
            pnl_native = mv_native - cost_native
            pnl_pct = (pnl_native / max(cost_native, 1e-6)) * 100.0
            mv_cny = _to_cny(mv_native, currency)
            cost_cny = _to_cny(cost_native, currency)
            market_value_cny += mv_cny
            cost_basis_cny += cost_cny
            positions_out.append({
                "ticker": ticker,
                "name": str(pos.get("name") or ticker),
                "market": str(pos.get("market") or ("US" if currency == "USD" else ("HK" if currency == "HKD" else "CN"))),
                "currency": currency,
                "shares": shares,
                "avg_cost": round(avg_cost, 2),
                "price": round(cur_price, 2),
                "change_pct": round(change_pct, 2),
                "sparkline": sparkline,
                "data_source": data_source,
                "market_value_native": round(mv_native, 2),
                "market_value_cny": round(mv_cny, 2),
                "unrealized_pnl_cny": round(_to_cny(pnl_native, currency), 2),
                "pnl_pct": round(pnl_pct, 2),
                "stop_loss": pos.get("stop_loss"),
                "target_price": pos.get("target_price"),
            })

        total_equity = round(cash + market_value_cny, 2)
        warnings: list[str] = []
        for p in positions_out:
            w = (p["market_value_cny"] / max(total_equity, 1.0)) * 100.0 if total_equity > 0 else 0.0
            p["weight_pct"] = round(w, 1)
            if p.get("stop_loss") and p["price"] <= float(p["stop_loss"]):
                warnings.append(f"{p['name']}({p['ticker']}) 现价 {p['price']} 已触及止损线 {p['stop_loss']}")

        # When cash == 0 (holdings-only tracking), P&L equals live stock value minus cost basis.
        if initial_cash > 0:
            total_pnl = round(total_equity - initial_cash, 2)
            total_pnl_pct = round(total_pnl / initial_cash * 100.0, 2)
        elif cost_basis_cny > 0:
            total_pnl = round(market_value_cny - cost_basis_cny, 2)
            total_pnl_pct = round(total_pnl / cost_basis_cny * 100.0, 2)
        else:
            total_pnl = 0.0
            total_pnl_pct = 0.0
        cash_pct = round(cash / total_equity * 100.0, 1) if total_equity > 0 else 0.0

        return {
            "path": portfolio_path(),
            "currency": "CNY",
            "initial_cash": round(initial_cash, 2),
            "cash": cash,
            "cash_pct": cash_pct,
            "cost_basis_cny": round(cost_basis_cny, 2),
            "market_value_cny": round(market_value_cny, 2),
            "total_equity_cny": total_equity,
            "total_pnl_cny": total_pnl,
            "total_pnl_pct": total_pnl_pct,
            "positions": positions_out,
            "trades": list(reversed((db.get("trades") or [])[-30:])),
            "trade_count": len(db.get("trades") or []),
            "watchlist": list(db.get("watchlist") or []),
            "warnings": warnings,
        }


def execute_trade(
    action: str,
    ticker: str,
    shares: int,
    price: float,
    *,
    name: str = "",
    market: str = "CN",
    currency: str = "CNY",
    stop_loss: float | None = None,
    target_price: float | None = None,
    note: str = "",
    record_existing: bool = False,
) -> dict[str, Any]:
    """Record a simulated BUY / SELL / WATCH action into the paper portfolio."""
    act = str(action or "").strip().upper()
    if act not in ("BUY", "SELL", "WATCH"):
        raise ValueError(f"action must be BUY, SELL or WATCH, got {action!r}")
    if act in ("BUY", "SELL"):
        if shares <= 0:
            raise ValueError("shares must be a positive integer")
        if price <= 0:
            raise ValueError("price must be > 0")

    with _LOCK:
        db = load_portfolio()
        positions = db.setdefault("positions", {})
        trades = db.setdefault("trades", [])
        watchlist = db.setdefault("watchlist", [])
        cur = (currency or ("USD" if market == "US" else "CNY")).upper()
        cost_cny = round(_to_cny(shares * price, cur), 2)
        realized_pnl_cny: float | None = None

        if act == "WATCH":
            if ticker not in watchlist:
                watchlist.append(ticker)
            rec = {
                "id": f"t_{uuid.uuid4().hex[:8]}",
                "ts": time.time(),
                "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                "action": "WATCH",
                "ticker": ticker,
                "name": name or ticker,
                "market": market,
                "currency": cur,
                "shares": 0,
                "price": round(float(price), 2),
                "amount_cny": 0.0,
                "note": note or "加入观察列表",
            }
            trades.append(rec)
            save_portfolio(db)
            return {"trade": rec, "cash": db["cash"], "position": positions.get(ticker)}

        if act == "BUY":
            # In holdings-only mode (cash == 0) or explicit record_existing, record the
            # stock directly so Total Equity naturally tracks the sum of all held stocks.
            if record_existing or float(db.get("cash", 0.0)) <= 1e-6:
                db["initial_cash"] = round(float(db.get("initial_cash", 0.0)) + cost_cny, 2)
            else:
                if cost_cny > db["cash"] + 1e-6:
                    raise ValueError(
                        f"模拟账户现金不足：需要 ¥{cost_cny:,.2f}，当前可用现金 ¥{db['cash']:,.2f}"
                        "（可先点「调整资金」修改可用现金，或勾选「登记已有持仓」）"
                    )
                db["cash"] = round(db["cash"] - cost_cny, 2)
            old = positions.get(ticker)
            if old and int(old.get("shares", 0)) > 0:
                old_sh = int(old["shares"])
                new_sh = old_sh + shares
                new_avg = (old_sh * float(old["avg_cost"]) + shares * price) / new_sh
                positions[ticker] = {
                    "ticker": ticker,
                    "name": name or old.get("name") or ticker,
                    "market": market,
                    "currency": cur,
                    "shares": new_sh,
                    "avg_cost": round(new_avg, 2),
                    "stop_loss": stop_loss if stop_loss is not None else old.get("stop_loss"),
                    "target_price": target_price if target_price is not None else old.get("target_price"),
                    "updated_at": time.time(),
                }
            else:
                positions[ticker] = {
                    "ticker": ticker,
                    "name": name or ticker,
                    "market": market,
                    "currency": cur,
                    "shares": shares,
                    "avg_cost": round(price, 2),
                    "stop_loss": stop_loss,
                    "target_price": target_price,
                    "updated_at": time.time(),
                }
        else:  # SELL
            old = positions.get(ticker)
            if not old or int(old.get("shares", 0)) < shares:
                held = int(old.get("shares", 0)) if old else 0
                raise ValueError(f"持仓不足：准备卖出 {shares} 股 {ticker}，当前仅持有 {held} 股")
            avg_cost = float(old["avg_cost"])
            realized_pnl_cny = round(_to_cny((price - avg_cost) * shares, cur), 2)
            db["cash"] = round(db["cash"] + cost_cny, 2)
            rem = int(old["shares"]) - shares
            if rem <= 0:
                del positions[ticker]
            else:
                old["shares"] = rem
                old["updated_at"] = time.time()

        rec = {
            "id": f"t_{uuid.uuid4().hex[:8]}",
            "ts": time.time(),
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "action": act,
            "ticker": ticker,
            "name": name or ticker,
            "market": market,
            "currency": cur,
            "shares": int(shares),
            "price": round(float(price), 2),
            "amount_cny": cost_cny,
            "stop_loss": stop_loss,
            "target_price": target_price,
            "realized_pnl_cny": realized_pnl_cny,
            "note": note,
        }
        trades.append(rec)
        save_portfolio(db)
        return {"trade": rec, "cash": db["cash"], "position": positions.get(ticker)}
