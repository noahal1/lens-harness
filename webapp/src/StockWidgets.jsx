import React, { useEffect, useRef, useState } from 'react'
import { Button, TextField } from '@radix-ui/themes'
import { Ic } from './icons.jsx'

/* Dedicated financial visualization components for the stock-investor plugin.
   Zero external charting dependencies: pure SVG candlesticks, sparklines,
   radial score rings, allocation bars, risk/reward price gauges, and live
   stock-search order ticket. Uses the workbench warm-neutral palette; signs and labels carry meaning. */

const ALLOC_PALETTE = ['#f3ead9', '#c9c2b4', '#c9c2b4', '#c9c2b4', '#a49e90', '#c9c2b4', '#c9c2b4']

function curSym(currency) {
  const c = String(currency || 'CNY').toUpperCase()
  if (c === 'USD') return '$'
  if (c === 'HKD') return 'HK$'
  return '¥'
}

function fmtMoney(val, currency = 'CNY', digits = 2) {
  const n = Number(val)
  if (!Number.isFinite(n)) return '—'
  return curSym(currency) + n.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

function fmtSignedPct(val) {
  const n = Number(val)
  if (!Number.isFinite(n)) return '0.00%'
  return (n >= 0 ? '+' : '') + n.toFixed(2) + '%'
}

function stanceBadge(stance, zh) {
  if (stance === 'bullish') return { cls: 'up', label: zh ? '看多' : 'Bullish' }
  if (stance === 'bearish') return { cls: 'dn', label: zh ? '看空' : 'Bearish' }
  return { cls: 'flat', label: zh ? '中性' : 'Neutral' }
}

function actionStyle(action) {
  const a = String(action || 'HOLD').toUpperCase()
  if (a === 'BUY' || a === 'ADD') return 'up'
  if (a === 'SELL' || a === 'TRIM') return 'dn'
  return 'flat'
}

/* ---------------- Pure SVG 24D Sparkline ---------------- */
export function SparklineSvg({ values = [], width = 96, height = 30, positive }) {
  const pts = (values || []).map(Number).filter(Number.isFinite)
  if (pts.length < 2) {
    return <div className="stk-spark-empty" style={{ width, height }}>—</div>
  }
  const min = Math.min(...pts)
  const max = Math.max(...pts)
  const span = Math.max(max - min, 1e-6)
  const pad = 3
  const coords = pts.map((v, i) => {
    const x = pad + (i / (pts.length - 1)) * (width - pad * 2)
    const y = pad + (1 - (v - min) / span) * (height - pad * 2)
    return [x, y]
  })
  const up = positive !== undefined ? positive : (pts[pts.length - 1] >= pts[0])
  const stroke = up ? '#c9c2b4' : '#a49e90'
  const lineD = coords.map(([x, y], i) => (i === 0 ? 'M' : 'L') + x.toFixed(1) + ',' + y.toFixed(1)).join(' ')
  const areaD = lineD + ` L${coords[coords.length - 1][0].toFixed(1)},${height} L${coords[0][0].toFixed(1)},${height} Z`
  const [lx, ly] = coords[coords.length - 1]
  const gradId = 'spg-' + Math.round(pts[0] * 100) + '-' + pts.length + '-' + (up ? 'u' : 'd')
  return (
    <svg className="stk-spark" width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden="true">
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={stroke} stopOpacity="0.28" />
          <stop offset="100%" stopColor={stroke} stopOpacity="0.01" />
        </linearGradient>
      </defs>
      <path d={areaD} fill={`url(#${gradId})`} />
      <path d={lineD} fill="none" stroke={stroke} strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={lx} cy={ly} r="2.3" fill={stroke} />
    </svg>
  )
}

/* ---------------- Pure SVG Radial Score Ring ---------------- */
function ScoreRing({ score = 0, label, size = 62 }) {
  const s = Math.max(0, Math.min(100, Number(score) || 0))
  const r = (size - 8) / 2
  const c = 2 * Math.PI * r
  const dash = (s / 100) * c
  const col = s >= 65 ? '#c9c2b4' : (s <= 45 ? '#a49e90' : '#f3ead9')
  return (
    <div className="stk-ring" style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="rgba(243, 234, 217,0.1)" strokeWidth="4.5" />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={col}
          strokeWidth="4.5"
          strokeLinecap="round"
          strokeDasharray={`${dash.toFixed(1)} ${c.toFixed(1)}`}
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
      </svg>
      <div className="stk-ring-val">
        <b>{s.toFixed(0)}</b>
        {label && <span>{label}</span>}
      </div>
    </div>
  )
}

/* ---------------- Pure SVG Candlestick + Key Levels Chart ---------------- */
function PriceLevelsChart({ series = [], plan, tech, currency = 'CNY', zh }) {
  const bars = (series || []).filter((b) => b && Number.isFinite(Number(b.c)))
  if (bars.length < 4) return null

  const W = 540
  const H = 178
  const padL = 10
  const padR = 92
  const padT = 14
  const padB = 20
  const plotW = W - padL - padR
  const plotH = H - padT - padB

  const sl = Number(plan && plan.stop_loss)
  const t1 = Number(plan && plan.take_profit_1)
  const t2 = Number(plan && plan.take_profit_2)
  const ma20 = Number(tech && tech.ma20)
  const curP = Number(plan && plan.price) || bars[bars.length - 1].c

  const allVals = bars.flatMap((b) => [Number(b.h || b.c), Number(b.l || b.c)])
  ;[sl, t1, t2, ma20].forEach((v) => { if (Number.isFinite(v) && v > 0) allVals.push(v) })
  const rawMin = Math.min(...allVals)
  const rawMax = Math.max(...allVals)
  const padV = Math.max((rawMax - rawMin) * 0.08, rawMax * 0.01)
  const minV = rawMin - padV
  const maxV = rawMax + padV
  const yOf = (v) => padT + (1 - (v - minV) / Math.max(maxV - minV, 1e-6)) * plotH
  const xOf = (i) => padL + (i + 0.5) * (plotW / bars.length)
  const barW = Math.max(3, Math.min(9, (plotW / bars.length) * 0.62))

  const levels = [
    Number.isFinite(t2) && t2 > 0 ? { y: yOf(t2), val: t2, col: '#c9c2b4', tag: 'T2' } : null,
    Number.isFinite(t1) && t1 > 0 ? { y: yOf(t1), val: t1, col: '#f3ead9', tag: 'T1' } : null,
    Number.isFinite(ma20) && ma20 > 0 ? { y: yOf(ma20), val: ma20, col: '#c9c2b4', tag: 'MA20' } : null,
    Number.isFinite(sl) && sl > 0 ? { y: yOf(sl), val: sl, col: '#a49e90', tag: zh ? '止损' : 'SL' } : null,
  ].filter(Boolean)

  // De-overlap right-axis level labels
  levels.sort((a, b) => a.y - b.y)
  for (let i = 1; i < levels.length; i++) {
    if (levels[i].y - levels[i - 1].y < 14) levels[i].labelY = levels[i - 1].labelY + 14
    else levels[i].labelY = levels[i].y
  }
  if (levels.length) levels[0].labelY = levels[0].y

  const closeLine = bars.map((b, i) => (i === 0 ? 'M' : 'L') + xOf(i).toFixed(1) + ',' + yOf(Number(b.c)).toFixed(1)).join(' ')
  const areaD = closeLine + ` L${xOf(bars.length - 1).toFixed(1)},${padT + plotH} L${xOf(0).toFixed(1)},${padT + plotH} Z`

  return (
    <div className="stk-chart-box">
      <div className="stk-chart-cap">
        <span>{zh ? '近 36 日 K 线与关键价位（止损 / MA20 / T1 / T2）' : '36D Candlesticks & Key Levels (SL / MA20 / T1 / T2)'}</span>
        <span className="stk-mono">{bars[0].d} → {bars[bars.length - 1].d}</span>
      </div>
      <svg className="stk-chart-svg" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet">
        <defs>
          <linearGradient id="stkAreaGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#f3ead9" stopOpacity="0.16" />
            <stop offset="100%" stopColor="#f3ead9" stopOpacity="0.01" />
          </linearGradient>
        </defs>
        {[0.25, 0.5, 0.75].map((f) => (
          <line
            key={f}
            x1={padL}
            x2={padL + plotW}
            y1={padT + plotH * f}
            y2={padT + plotH * f}
            stroke="rgba(243, 234, 217,0.06)"
            strokeDasharray="2 3"
          />
        ))}
        <path d={areaD} fill="url(#stkAreaGrad)" />
        {levels.map((lv) => (
          <g key={lv.tag}>
            <line
              x1={padL}
              x2={padL + plotW}
              y1={lv.y}
              y2={lv.y}
              stroke={lv.col}
              strokeWidth="1"
              strokeDasharray="4 3"
              opacity="0.72"
            />
            <rect
              x={padL + plotW + 4}
              y={lv.labelY - 7.5}
              width={padR - 8}
              height={15}
              rx="3"
              fill="rgba(23, 24, 28,0.9)"
              stroke={lv.col}
              strokeOpacity="0.45"
            />
            <text
              x={padL + plotW + 8}
              y={lv.labelY + 3.5}
              fill={lv.col}
              fontSize="9.5"
              fontFamily="var(--mono)"
            >
              {lv.tag} {curSym(currency)}{lv.val.toFixed(lv.val >= 100 ? 0 : 1)}
            </text>
          </g>
        ))}
        {bars.map((b, i) => {
          const x = xOf(i)
          const o = Number(b.o ?? b.c)
          const c = Number(b.c)
          const h = Number(b.h ?? Math.max(o, c))
          const l = Number(b.l ?? Math.min(o, c))
          const up = c >= o
          const col = up ? '#c9c2b4' : '#a49e90'
          const top = yOf(Math.max(o, c))
          const bot = yOf(Math.min(o, c))
          return (
            <g key={i}>
              <line x1={x} x2={x} y1={yOf(h)} y2={yOf(l)} stroke={col} strokeWidth="1" opacity="0.82" />
              <rect
                x={x - barW / 2}
                y={top}
                width={barW}
                height={Math.max(1.5, bot - top)}
                fill={col}
                opacity={up ? '0.88' : '0.82'}
                rx="1"
              />
            </g>
          )
        })}
        <circle cx={xOf(bars.length - 1)} cy={yOf(curP)} r="3.2" fill="#f3ead9" stroke="#17181c" strokeWidth="1.2" />
      </svg>
    </div>
  )
}

/* ---------------- Stop-Loss <-> Current <-> Target Price Gauge ---------------- */
function PriceRangeGauge({ price, stopLoss, targetPrice, currency = 'CNY', zh }) {
  const p = Number(price)
  const sl = Number(stopLoss)
  const tp = Number(targetPrice)
  if (!Number.isFinite(p) || !Number.isFinite(sl) || !Number.isFinite(tp) || tp <= sl) return null
  const pct = Math.max(0, Math.min(100, ((p - sl) / (tp - sl)) * 100))
  return (
    <div className="stk-gauge">
      <div className="stk-gauge-labels">
        <span className="dn">{zh ? '止损' : 'SL'} {curSym(currency)}{sl.toFixed(2)}</span>
        <span className="up">{zh ? '目标' : 'TP'} {curSym(currency)}{tp.toFixed(2)}</span>
      </div>
      <div className="stk-gauge-track">
        <div className="stk-gauge-fill" style={{ width: pct + '%' }} />
        <div className="stk-gauge-dot" style={{ left: pct + '%' }} title={`${curSym(currency)}${p.toFixed(2)}`} />
      </div>
    </div>
  )
}

/* ==========================================================================
   1. StockPortfolioTerminal — Trading-Terminal Dashboard for Settings Sidebar
   ========================================================================== */
export function StockPortfolioTerminal({
  portfolio,
  portForm,
  setPortForm,
  portErr,
  setPortErr,
  portSubmitTrade,
  portSetCapital,
  portReset,
  api,
  zh,
}) {
  const [searchResults, setSearchResults] = useState([])
  const [searchOpen, setSearchOpen] = useState(false)
  const [searching, setSearching] = useState(false)
  const [capOpen, setCapOpen] = useState(false)
  const [capCash, setCapCash] = useState('')
  const [capResetMode, setCapResetMode] = useState(false)
  const timerRef = useRef(null)

  const positions = portfolio.positions || []
  const trades = portfolio.trades || []
  const equity = Number(portfolio.total_equity_cny || 0)
  const cash = Number(portfolio.cash || 0)
  const mv = Number(portfolio.market_value_cny || 0)
  const pnl = Number(portfolio.total_pnl_cny || 0)
  const pnlPct = Number(portfolio.total_pnl_pct || 0)
  const investedPct = Math.max(0, Math.min(100, 100 - Number(portfolio.cash_pct || 0)))

  const queryStocks = (q) => {
    if (timerRef.current) clearTimeout(timerRef.current)
    const trimmed = String(q || '').trim()
    timerRef.current = setTimeout(async () => {
      setSearching(true)
      try {
        const res = await api({ cmd: 'stock_search', query: trimmed, limit: 8 })
        if (res && Array.isArray(res.items)) setSearchResults(res.items)
      } catch (e) {
        setSearchResults([])
      } finally {
        setSearching(false)
      }
    }, trimmed ? 180 : 0)
  }

  useEffect(() => () => { if (timerRef.current) clearTimeout(timerRef.current) }, [])

  const openOrderForm = (preset = {}) => {
    setPortErr('')
    const next = {
      action: preset.action || 'BUY',
      ticker: preset.ticker || '',
      displayName: preset.displayName || '',
      shares: preset.shares != null ? String(preset.shares) : '100',
      price: preset.price != null ? String(preset.price) : '',
      stop_loss: preset.stop_loss != null ? String(preset.stop_loss) : '',
      target_price: preset.target_price != null ? String(preset.target_price) : '',
      record_existing: preset.record_existing !== undefined ? Boolean(preset.record_existing) : (cash <= 0),
      note: preset.note || '',
    }
    setPortForm(next)
    setCapOpen(false)
    setSearchOpen(!next.ticker)
    if (!next.ticker) queryStocks('')
  }

  const openCapitalEditor = (resetMode = false) => {
    setPortErr('')
    setPortForm(null)
    setCapResetMode(resetMode)
    setCapCash(String(Math.round(cash)))
    setCapOpen(true)
  }

  const submitCapital = async () => {
    const val = Number(capCash)
    if (!Number.isFinite(val) || val < 0) {
      setPortErr(zh ? '请输入 ≥ 0 的有效金额' : 'Enter a valid amount >= 0')
      return
    }
    if (capResetMode) {
      await portReset(val)
    } else if (portSetCapital) {
      await portSetCapital(val)
    }
    setCapOpen(false)
  }

  const pickCandidate = (item) => {
    setPortForm((prev) => ({
      ...(prev || {}),
      ticker: item.ticker,
      displayName: item.name,
      price: item.price ? String(item.price) : (prev && prev.price) || '',
      shares: item.market === 'CN' ? ((prev && Number(prev.shares) >= 100) ? prev.shares : '100') : ((prev && prev.shares) || '10'),
    }))
    setSearchOpen(false)
  }

  // Allocation segments (positions + cash)
  const allocSegs = positions.map((p, i) => ({
    key: p.ticker,
    label: `${p.name} ${p.weight_pct}%`,
    pct: Number(p.weight_pct || 0),
    color: ALLOC_PALETTE[i % ALLOC_PALETTE.length],
  }))
  if (Number(portfolio.cash_pct || 0) > 0) {
    allocSegs.push({
      key: '__cash__',
      label: `${zh ? '现金' : 'Cash'} ${portfolio.cash_pct}%`,
      pct: Number(portfolio.cash_pct || 0),
      color: 'rgba(164, 158, 144,0.34)',
    })
  }

  return (
    <div id="stockPortfolioManager" className="stk-term">
      <div className="stk-term-top">
        <div>
          <div className="stk-term-title">
            <Ic name="activity" size={14} />
            <span>{zh ? '模拟组合交易台' : 'Paper Portfolio Terminal'}</span>
            <span className="stk-pill muted">{zh ? '研究模拟 · 非投资建议' : 'SIMULATION ONLY'}</span>
          </div>
        </div>
        <div className="stk-term-acts">
          <Button variant="soft" onClick={() => openOrderForm({ action: 'BUY' })}>
            <Ic name="plus" size={13} /> {zh ? '下单 / 登记持仓' : 'New Order'}
          </Button>
          <Button variant="soft" color="gray" onClick={() => openCapitalEditor(false)}>
            <Ic name="sliders" size={12} /> {zh ? '调整资金' : 'Edit Cash'}
          </Button>
          <Button variant="soft" color="gray" onClick={() => openCapitalEditor(true)}>
            <Ic name="refresh-cw" size={12} /> {zh ? '清仓重置' : 'Reset'}
          </Button>
        </div>
      </div>

      {/* Flexible Capital / Cash Adjustment Bar */}
      {capOpen && (
        <div className="stk-order-box">
          <div className="stk-order-head">
            <span className="stk-term-title" style={{ fontSize: 12.5 }}>
              <Ic name={capResetMode ? 'refresh-cw' : 'sliders'} size={13} />
              {capResetMode
                ? (zh ? '清仓并自定义重置初始资金（CNY）' : 'Clear Positions & Reset Starting Cash')
                : (zh ? '调整可用现金（保留现有持仓，自动同步本金基线）' : 'Adjust Available Cash (keeps positions)')}
            </span>
            <button type="button" className="act" style={{ fontSize: 11, padding: '2px 8px' }} onClick={() => setCapOpen(false)}>
              {zh ? '取消' : 'Cancel'}
            </button>
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <TextField.Root
              style={{ flex: '1 1 180px' }}
              type="number"
              min="0"
              placeholder={zh ? '输入任意可用现金（如 100000、300000、0）' : 'Any cash amount (e.g. 100000, 0)'}
              value={capCash}
              onChange={(e) => setCapCash(e.target.value)}
            />
            {[
              [0, zh ? '¥0' : '0'],
              [100000, zh ? '10万' : '100k'],
              [300000, zh ? '30万' : '300k'],
              [500000, zh ? '50万' : '500k'],
              [1000000, zh ? '100万' : '1M'],
            ].map(([amt, lbl]) => (
              <button
                key={amt}
                type="button"
                className="act"
                style={{ fontSize: 11, padding: '4px 8px' }}
                onClick={() => setCapCash(String(amt))}
              >
                {lbl}
              </button>
            ))}
            <Button onClick={submitCapital}>
              <Ic name="check" size={13} /> {capResetMode ? (zh ? '确认清仓重置' : 'Confirm Reset') : (zh ? '保存资金' : 'Save Cash')}
            </Button>
          </div>
          {portErr && (
            <div className="plugerr" style={{ marginTop: 8 }}>
              <Ic name="triangle-alert" size={14} />
              <span>{portErr}</span>
            </div>
          )}
        </div>
      )}

      {/* 4 Terminal KPI Stat Tiles */}
      <div className="stk-kpi-grid">
        <div className="stk-kpi">
          <div className="stk-kpi-lbl">{cash > 0 ? (zh ? '总资产（股票 + 现金）' : 'Total Equity (Stocks + Cash)') : (zh ? '总资产（现全部股票总额）' : 'Total Equity (All Stocks)')}</div>
          <div className="stk-kpi-val">¥{equity.toLocaleString(undefined, { maximumFractionDigits: 0 })}</div>
          <div className="stk-kpi-sub">{zh ? '股票总成本' : 'Cost'} ¥{Number(portfolio.cost_basis_cny || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}</div>
        </div>
        <div className="stk-kpi">
          <div className="stk-kpi-lbl">{zh ? '累计盈亏' : 'Total P&L'}</div>
          <div className={'stk-kpi-val ' + (pnl >= 0 ? 'up' : 'dn')}>
            {pnl >= 0 ? '+' : ''}¥{pnl.toLocaleString(undefined, { maximumFractionDigits: 0 })}
          </div>
          <div className={'stk-kpi-sub ' + (pnlPct >= 0 ? 'up' : 'dn')}>{fmtSignedPct(pnlPct)}</div>
        </div>
        <div className="stk-kpi">
          <div className="stk-kpi-lbl">{zh ? '持仓市值 / 仓位' : 'Invested / Exposure'}</div>
          <div className="stk-kpi-val">¥{mv.toLocaleString(undefined, { maximumFractionDigits: 0 })}</div>
          <div className="stk-kpi-sub">{investedPct.toFixed(1)}% {zh ? '已配置' : 'invested'}</div>
        </div>
        <div className="stk-kpi stk-kpi-click" onClick={() => openCapitalEditor(false)} title={zh ? '点击自定义可用现金' : 'Click to adjust available cash'}>
          <div className="stk-kpi-lbl" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <span>{zh ? '可用现金' : 'Available Cash'}</span>
            <Ic name="pencil" size={11} />
          </div>
          <div className="stk-kpi-val">¥{cash.toLocaleString(undefined, { maximumFractionDigits: 0 })}</div>
          <div className="stk-kpi-sub">{portfolio.cash_pct}% · {positions.length} {zh ? '持仓' : 'pos'} / {portfolio.trade_count || 0} {zh ? '笔' : 'trades'}</div>
        </div>
      </div>

      {/* Segmented Asset Allocation Bar */}
      <div className="stk-alloc">
        <div className="stk-alloc-bar">
          {allocSegs.map((s) => (
            <div
              key={s.key}
              className="stk-alloc-seg"
              style={{ width: Math.max(1, s.pct) + '%', background: s.color }}
              title={s.label}
            />
          ))}
        </div>
        <div className="stk-alloc-leg">
          {allocSegs.map((s) => (
            <span key={s.key} className="stk-alloc-item">
              <i style={{ background: s.color }} />
              {s.label}
            </span>
          ))}
        </div>
      </div>

      {(portfolio.warnings || []).length > 0 && (
        <div className="plugerr" style={{ marginBottom: 10 }}>
          <Ic name="triangle-alert" size={14} />
          <span>{(portfolio.warnings || []).join('；')}</span>
        </div>
      )}

      {/* Smart Order Ticket with Live Stock Search Autocomplete */}
      {portForm && (
        <div className="stk-order-box">
          <div className="stk-order-head">
            <div className="stk-side-seg">
              {['BUY', 'SELL', 'WATCH'].map((side) => (
                <button
                  key={side}
                  type="button"
                  className={'stk-side-btn ' + side.toLowerCase() + (portForm.action === side ? ' on' : '')}
                  onClick={() => setPortForm({ ...portForm, action: side })}
                >
                  {side === 'BUY' ? (zh ? '买入 BUY' : 'BUY') : side === 'SELL' ? (zh ? '卖出 SELL' : 'SELL') : (zh ? '观察 WATCH' : 'WATCH')}
                </button>
              ))}
            </div>
            <button type="button" className="act" style={{ fontSize: 11, padding: '2px 8px' }} onClick={() => setPortForm(null)}>
              {zh ? '取消' : 'Cancel'}
            </button>
          </div>

          <div className="stk-search-wrap">
            <TextField.Root
              placeholder={zh ? '搜索股票代码 / 中文名 / 拼音（如 寒武纪、紫金矿业、腾讯、300750、NVDA）' : 'Search ticker / name (e.g. 300750, NVDA, 腾讯)'}
              value={portForm.ticker}
              onFocus={() => { setSearchOpen(true); queryStocks(portForm.ticker) }}
              onChange={(e) => {
                const v = e.target.value
                setPortForm({ ...portForm, ticker: v, displayName: '' })
                setSearchOpen(true)
                queryStocks(v)
              }}
            />
            {portForm.displayName && (
              <span className="stk-picked-tag">{portForm.displayName}</span>
            )}
            {searchOpen && (searchResults.length > 0 || searching) && (
              <div className="stk-suggest-menu">
                {searching && !searchResults.length && (
                  <div className="stk-suggest-empty">{zh ? '正在检索行情标的…' : 'Searching equities…'}</div>
                )}
                {searchResults.map((it) => (
                  <button
                    key={it.ticker}
                    type="button"
                    className="stk-suggest-row"
                    onMouseDown={(e) => { e.preventDefault(); pickCandidate(it) }}
                  >
                    <span className="stk-mkt-badge">{it.market}</span>
                    <b>{it.name}</b>
                    <span className="stk-mono muted">{it.ticker}</span>
                    {it.price != null && (
                      <span className="stk-mono" style={{ marginLeft: 'auto' }}>{fmtMoney(it.price, it.currency)}</span>
                    )}
                  </button>
                ))}
              </div>
            )}
          </div>

          {portForm.action !== 'WATCH' && (
            <div className="stk-order-grid">
              <div>
                <label className="stk-flbl">{zh ? '股数' : 'Shares'}</label>
                <div style={{ display: 'flex', gap: 5 }}>
                  <TextField.Root
                    style={{ flex: 1 }}
                    type="number"
                    placeholder="100"
                    value={portForm.shares}
                    onChange={(e) => setPortForm({ ...portForm, shares: e.target.value })}
                  />
                  {[100, 300].map((lot) => (
                    <button
                      key={lot}
                      type="button"
                      className="act"
                      style={{ fontSize: 10.5, padding: '2px 6px' }}
                      onClick={() => setPortForm({ ...portForm, shares: String(lot) })}
                    >
                      {lot}
                    </button>
                  ))}
                </div>
              </div>
              <div>
                <label className="stk-flbl">{zh ? '成交价（留空取实时价）' : 'Price (blank = market)'}</label>
                <TextField.Root
                  type="number"
                  placeholder={zh ? '自动取最新行情价' : 'Auto latest quote'}
                  value={portForm.price}
                  onChange={(e) => setPortForm({ ...portForm, price: e.target.value })}
                />
              </div>
              <div>
                <label className="stk-flbl">{zh ? '止损价 SL（可选）' : 'Stop Loss (opt)'}</label>
                <TextField.Root
                  type="number"
                  placeholder={zh ? '如 238.0' : 'e.g. 238.0'}
                  value={portForm.stop_loss || ''}
                  onChange={(e) => setPortForm({ ...portForm, stop_loss: e.target.value })}
                />
              </div>
              <div>
                <label className="stk-flbl">{zh ? '目标价 TP（可选）' : 'Target Price (opt)'}</label>
                <TextField.Root
                  type="number"
                  placeholder={zh ? '如 295.0' : 'e.g. 295.0'}
                  value={portForm.target_price || ''}
                  onChange={(e) => setPortForm({ ...portForm, target_price: e.target.value })}
                />
              </div>
            </div>
          )}

          <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 8, flexWrap: 'wrap' }}>
            <TextField.Root
              style={{ flex: '1 1 200px' }}
              placeholder={zh ? '交易理由 / 策略备注（可选）' : 'Trade thesis / note (optional)'}
              value={portForm.note}
              onChange={(e) => setPortForm({ ...portForm, note: e.target.value })}
            />
            {portForm.action === 'BUY' && (
              <label className="kb-split-opt" title={zh ? '用于登记你现实中已持有的股票，不扣减模拟可用现金' : 'Record an existing holding without deducting available cash'}>
                <input
                  type="checkbox"
                  checked={Boolean(portForm.record_existing)}
                  onChange={(e) => setPortForm({ ...portForm, record_existing: e.target.checked })}
                />
                <span>{zh ? '登记已有持仓（不扣现金）' : 'Existing holding (no cash deduction)'}</span>
              </label>
            )}
            <Button onClick={portSubmitTrade}>
              <Ic name="check" size={13} /> {zh ? '确认记入组合' : 'Submit Order'}
            </Button>
          </div>
          {portErr && (
            <div className="plugerr" style={{ marginTop: 8 }}>
              <Ic name="triangle-alert" size={14} />
              <span>{portErr}</span>
            </div>
          )}
        </div>
      )}

      {/* Visual Holding Cards (with Sparkline + SL/TP Range Gauge) */}
      <div className="stk-sec-head">
        <span>{zh ? '当前持仓' : 'Open Positions'} ({positions.length})</span>
      </div>
      {!positions.length ? (
        <div className="stk-empty-box">
          {zh
            ? '当前为空仓。可点击右上角「下单 / 记账」搜索任意 A 股 / 港股 / 美股，或在工作台运行 stock_invest_desk 审批建仓。'
            : 'No open positions yet. Click New Order to search any CN/HK/US stock or run stock_invest_desk.'}
        </div>
      ) : (
        <div className="stk-pos-list">
          {positions.map((p) => {
            const up = Number(p.pnl_pct || 0) >= 0
            return (
              <div className="stk-pos-card" key={p.ticker}>
                <div className="stk-pos-main">
                  <div className="stk-pos-id">
                    <span className="stk-mkt-badge">{p.market}</span>
                    <b className="stk-pos-nm">{p.name}</b>
                    <span className="stk-mono muted">{p.ticker}</span>
                    <span className="stk-pill">{p.shares}{zh ? '股' : 'sh'} · {p.weight_pct}%</span>
                  </div>
                  <div className="stk-pos-nums">
                    <div className="stk-price-now">{fmtMoney(p.price, p.currency)}</div>
                    <div className="stk-cost-sub">
                      {zh ? '成本' : 'Avg'} {fmtMoney(p.avg_cost, p.currency)} · {zh ? '市值' : 'MV'} ¥{Number(p.market_value_cny || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}
                    </div>
                  </div>
                </div>

                <div className="stk-pos-mid">
                  <SparklineSvg values={p.sparkline} width={104} height={32} positive={up} />
                  <PriceRangeGauge price={p.price} stopLoss={p.stop_loss} targetPrice={p.target_price} currency={p.currency} zh={zh} />
                </div>

                <div className="stk-pos-right">
                  <div className={'stk-pnl-badge ' + (up ? 'up' : 'dn')}>
                    <b>{up ? '+' : ''}¥{Number(p.unrealized_pnl_cny || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}</b>
                    <span>{fmtSignedPct(p.pnl_pct)}</span>
                  </div>
                  <div className="stk-pos-btns">
                    <button
                      type="button"
                      className="act"
                      style={{ fontSize: 10.5, padding: '2px 7px' }}
                      onClick={() => openOrderForm({ action: 'BUY', ticker: p.ticker, displayName: p.name, shares: p.market === 'CN' ? 100 : 10, price: p.price })}
                    >
                      + {zh ? '加仓' : 'Add'}
                    </button>
                    <button
                      type="button"
                      className="act"
                      style={{ fontSize: 10.5, padding: '2px 7px' }}
                      onClick={() => openOrderForm({ action: 'SELL', ticker: p.ticker, displayName: p.name, shares: p.shares, price: p.price })}
                    >
                      − {zh ? '卖出' : 'Sell'}
                    </button>
                  </div>
                </div>
              </div>
            )
          })}
        </div>
      )}

      {/* Watchlist Chips & Recent Trades Tape */}
      {(portfolio.watchlist || []).length > 0 && (
        <div className="stk-watch-row">
          <span className="stk-flbl" style={{ margin: 0 }}>{zh ? '观察池' : 'Watchlist'}:</span>
          {(portfolio.watchlist || []).map((tk) => (
            <button
              key={tk}
              type="button"
              className="stk-watch-chip"
              onClick={() => openOrderForm({ action: 'BUY', ticker: tk })}
            >
              {tk} +
            </button>
          ))}
        </div>
      )}

      {trades.length > 0 && (
        <div className="stk-tape">
          <div className="stk-sec-head">
            <span>{zh ? '最近成交流水' : 'Recent Executions'} ({trades.length})</span>
          </div>
          {trades.slice(0, 6).map((tr) => (
            <div className="stk-tape-row" key={tr.id || tr.ts}>
              <span className={'stk-act-tag ' + actionStyle(tr.action)}>{tr.action}</span>
              <b>{tr.name}</b>
              <span className="stk-mono muted">{tr.ticker}</span>
              {tr.shares > 0 && (
                <span className="stk-mono">{tr.shares}{zh ? '股' : 'sh'} @ {fmtMoney(tr.price, tr.currency)}</span>
              )}
              {tr.note && <span className="stk-tape-note">{tr.note}</span>}
              <span className="stk-mono muted" style={{ marginLeft: 'auto', fontSize: 10.5 }}>{(tr.time || '').slice(5, 16)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

/* ==========================================================================
   2. StockDeskCard — Visual AI Hedge Fund × TradingAgents Card in Studio Chat
   ========================================================================== */
export function StockDeskCard({ state, zh, api }) {
  const [showRaw, setShowRaw] = useState(false)
  const [kbSaved, setKbSaved] = useState(state.kb_archived && state.kb_archived.title ? state.kb_archived : null)
  const [kbBusy, setKbBusy] = useState(false)
  const plan = state.operation_plan || {}
  const snap = state.market_snapshot || {}
  const signals = state.analyst_signals || {}
  const kbCtx = Array.isArray(state.kb_context) ? state.kb_context : []
  const tech = snap.technicals || {}
  const cur = plan.currency || snap.currency || 'CNY'
  const chg = Number(snap.change_pct || 0)
  const actCls = actionStyle(plan.action)

  const archiveToKb = async () => {
    if (!api || kbBusy || !state.report) return
    setKbBusy(true)
    try {
      const tk = plan.ticker || snap.ticker || state.ticker || ''
      const nm = plan.name || snap.name || state.stock_name || tk
      const res = await api({
        cmd: 'stock_kb_save',
        title: `投研笔记：${nm}(${tk})`,
        text: state.report,
        tags: ['股票投研', plan.market || 'CN', tk.split('.')[0], nm].filter(Boolean),
      })
      if (res && res.kb_archived) setKbSaved(res.kb_archived)
    } finally {
      setKbBusy(false)
    }
  }

  const seats = [
    { key: 'fundamentals', icon: 'database', label: zh ? '基本面' : 'Fundamentals' },
    { key: 'technicals', icon: 'activity', label: zh ? '技术面' : 'Technicals' },
    { key: 'valuation', icon: 'scale', label: zh ? '估值面' : 'Valuation' },
    { key: 'sentiment', icon: 'zap', label: zh ? '情绪资金' : 'Sentiment' },
  ].filter((s) => signals[s.key])

  const entryZone = Array.isArray(plan.entry_zone) && plan.entry_zone.length >= 2
    ? `${fmtMoney(plan.entry_zone[0], cur)} – ${fmtMoney(plan.entry_zone[1], cur)}`
    : fmtMoney(plan.price, cur)

  return (
    <div className="stk-desk-card">
      {/* Quote & Action Header */}
      <div className="stk-desk-head">
        <div className="stk-desk-id">
          <div className="stk-desk-title">
            <span className="stk-mkt-badge">{plan.market || snap.market || 'CN'}</span>
            <b>{plan.name || snap.name || state.stock_name}</b>
            <span className="stk-mono muted">{plan.ticker || snap.ticker || state.ticker}</span>
            <span className="stk-pill muted">{plan.data_source || snap.data_source || 'snapshot'}</span>
          </div>
          <div className="stk-desk-quote">
            <span className="stk-big-price">{fmtMoney(plan.price || snap.price, cur)}</span>
            <span className={'stk-chg ' + (chg >= 0 ? 'up' : 'dn')}>{fmtSignedPct(chg)}</span>
            {snap.sector && <span className="stk-pill">{snap.sector}</span>}
          </div>
        </div>
        <div className="stk-desk-verdict">
          <span className={'stk-action-badge ' + actCls}>
            {zh ? (plan.action_cn || plan.action) : plan.action}
          </span>
          <ScoreRing score={plan.consensus_score} label={zh ? '综合分' : 'SCORE'} size={58} />
        </div>
      </div>

      {/* 36D Candlestick + SL/MA20/T1/T2 Levels SVG Chart */}
      <PriceLevelsChart series={snap.price_series} plan={plan} tech={tech} currency={cur} zh={zh} />

      {/* 4-Seat Parallel Analyst Matrix */}
      {seats.length > 0 && (
        <div className="stk-seats-grid">
          {seats.map((s) => {
            const sig = signals[s.key]
            const st = stanceBadge(sig.stance, zh)
            const sc = Number(sig.score || 50)
            return (
              <div className="stk-seat" key={s.key}>
                <div className="stk-seat-top">
                  <span className="stk-seat-nm"><Ic name={s.icon} size={12} /> {s.label}</span>
                  <span className={'stk-stance ' + st.cls}>{st.label} · {sc}</span>
                </div>
                <div className="stk-meter">
                  <div className={'stk-meter-fill ' + st.cls} style={{ width: Math.max(4, Math.min(100, sc)) + '%' }} />
                </div>
                <div className="stk-seat-thesis">{sig.thesis}</div>
              </div>
            )
          })}
        </div>
      )}

      {/* Bull vs Bear Debate Split */}
      {(state.bull_case || state.bear_case) && (
        <div className="stk-debate-grid">
          <div className="stk-debate-col bull">
            <div className="stk-debate-h">{zh ? '多头研究员 · BULL' : 'BULL RESEARCHER'}</div>
            <div className="stk-debate-body">{String(state.bull_case || '').replace(/^###[^\n]*\n?/, '')}</div>
          </div>
          <div className="stk-debate-col bear">
            <div className="stk-debate-h">{zh ? '空头研究员 · BEAR' : 'BEAR RESEARCHER'}</div>
            <div className="stk-debate-body">{String(state.bear_case || '').replace(/^###[^\n]*\n?/, '')}</div>
          </div>
        </div>
      )}

      {/* Risk-Gated Operation Ticket */}
      <div className="stk-ticket">
        <div className="stk-ticket-head">
          <span><Ic name="shield" size={12} /> {zh ? '风控仓位与交易操作指南' : 'Risk-Gated Execution Plan'}</span>
          <span className="stk-mono">R:R 1:{plan.rr_ratio || '—'} · {plan.risk_profile || 'balanced'}</span>
        </div>
        <div className="stk-ladder">
          <div className="stk-lvl dn">
            <span>{zh ? '硬止损 SL' : 'Stop Loss'}</span>
            <b>{fmtMoney(plan.stop_loss, cur)}</b>
            <small>-{plan.stop_loss_pct}%</small>
          </div>
          <div className="stk-lvl">
            <span>{zh ? '分批入场区' : 'Entry Zone'}</span>
            <b>{entryZone}</b>
            <small>{plan.suggested_shares || 0}{zh ? '股' : 'sh'} ({plan.target_weight_pct || 0}%)</small>
          </div>
          <div className="stk-lvl sky">
            <span>{zh ? '第一目标 T1' : 'Target 1'}</span>
            <b>{fmtMoney(plan.take_profit_1, cur)}</b>
            <small>{zh ? '兑现 1/3' : 'Trim 1/3'}</small>
          </div>
          <div className="stk-lvl up">
            <span>{zh ? '第二目标 T2' : 'Target 2'}</span>
            <b>{fmtMoney(plan.take_profit_2, cur)}</b>
            <small>{zh ? '移动止盈' : 'Trail MA20'}</small>
          </div>
        </div>
        {((plan.vetoes || []).length > 0 || (plan.warnings || []).length > 0) && (
          <div className="stk-risk-notes">
            {(plan.vetoes || []).map((v, i) => <div key={'v' + i} className="stk-risk-item veto">⛔ {v}</div>)}
            {(plan.warnings || []).map((w, i) => <div key={'w' + i} className="stk-risk-item warn">⚠ {w}</div>)}
          </div>
        )}
      </div>

      {state.execution_result && (
        <div className="stk-exec-banner">{state.execution_result}</div>
      )}

      {/* Bidirectional Knowledge Base Strip (Recalled Notes + Archive Status) */}
      {(kbCtx.length > 0 || kbSaved || (api && state.report)) && (
        <div className="stk-kb-strip">
          <div className="stk-kb-l">
            <Ic name="database" size={12} />
            {kbCtx.length > 0 ? (
              <span>
                {zh ? `已调取知识库 ${kbCtx.length} 篇：` : `KB recalled (${kbCtx.length}): `}
                <b>{kbCtx.map((h) => h.title).slice(0, 3).join(' · ')}</b>
              </span>
            ) : (
              <span className="muted">{zh ? '知识库联动已就绪（本地尚无该股历史笔记）' : 'KB ready (no prior notes yet)'}</span>
            )}
          </div>
          <div className="stk-kb-r">
            {kbSaved && kbSaved.title ? (
              <span className="stk-kb-ok">✓ {zh ? '已入库' : 'Archived'}: {kbSaved.title}</span>
            ) : api && state.report ? (
              <button type="button" className="act" style={{ fontSize: 10.5, padding: '2px 8px' }} disabled={kbBusy} onClick={archiveToKb}>
                <Ic name="save" size={11} /> {kbBusy ? '…' : (zh ? '存入知识库' : 'Save to KB')}
              </button>
            ) : null}
          </div>
        </div>
      )}

      <div className="stk-desk-foot">
        <span className="stk-disc">{zh ? '⚠ 仅供量化研究与模拟演练，不构成投资建议' : '⚠ Research & simulation only — not financial advice'}</span>
        {state.report && (
          <button type="button" className="act" style={{ fontSize: 11, padding: '2px 8px' }} onClick={() => setShowRaw(!showRaw)}>
            {showRaw ? (zh ? '收起文字研报' : 'Hide report') : (zh ? '展开完整文字研报' : 'Full Markdown report')}
          </button>
        )}
      </div>
      {showRaw && state.report && <pre className="stk-raw-md">{state.report}</pre>}
    </div>
  )
}

/* ==========================================================================
   3. StockScreenerCard — Interactive Multi-Factor Screener in Studio Chat
   ========================================================================== */
export function StockScreenerCard({ state, zh, onAnalyze, api }) {
  const [showDebate, setShowDebate] = useState(false)
  const [kbSaved, setKbSaved] = useState(state.kb_archived && state.kb_archived.title ? state.kb_archived : null)
  const [kbBusy, setKbBusy] = useState(false)
  const params = state.screen_params || {}
  const ranked = state.ranked_stocks || []
  const kbCtx = Array.isArray(state.kb_context) ? state.kb_context : []

  const archiveScreener = async () => {
    if (!api || kbBusy || !state.report) return
    setKbBusy(true)
    try {
      const styleLbl = params.style_label || params.style || 'balanced'
      const res = await api({
        cmd: 'stock_kb_save',
        title: `选股榜单：${styleLbl}(${params.market || 'ALL'})`,
        text: state.report,
        tags: ['股票投研', '选股榜单', params.style || 'balanced', params.market || 'ALL'],
      })
      if (res && res.kb_archived) setKbSaved(res.kb_archived)
    } finally {
      setKbBusy(false)
    }
  }

  return (
    <div className="stk-desk-card">
      <div className="stk-desk-head">
        <div>
          <div className="stk-desk-title">
            <Ic name="compass" size={14} />
            <b>{zh ? '多因子智能选股榜' : 'Multi-Factor Stock Screener'}</b>
            <span className="stk-pill">{params.style_label || params.style || 'balanced'}</span>
            <span className="stk-mkt-badge">{params.market || 'ALL'}</span>
          </div>
          <div className="stk-cost-sub" style={{ marginTop: 4 }}>
            {zh
              ? `已筛选 Top ${ranked.length} 标的 · 点击任意标的右侧「深度研判」可一键启动 4 分析师并行与多空辩论`
              : `Top ${ranked.length} ranked equities · click Deep Dive on any stock to launch stock_invest_desk`}
          </div>
        </div>
      </div>

      <div className="stk-scr-list">
        {ranked.map((r) => {
          const chg = Number(r.change_pct || 0)
          const factors = [
            { k: zh ? '估' : 'V', v: r.value_score },
            { k: zh ? '质' : 'Q', v: r.quality_score },
            { k: zh ? '长' : 'G', v: r.growth_score },
            { k: zh ? '技' : 'T', v: r.tech_score },
            { k: zh ? '安' : 'S', v: r.safety_score },
          ]
          return (
            <div className="stk-scr-row" key={r.ticker}>
              <div className="stk-scr-top">
                <div className={'stk-rank ' + (r.rank <= 3 ? 'top' : '')}>#{r.rank}</div>
                <div className="stk-pos-id" style={{ flex: 1, minWidth: 0 }}>
                  <span className="stk-mkt-badge">{r.market}</span>
                  <b>{r.name}</b>
                  <span className="stk-mono muted">{r.ticker}</span>
                  <span className="stk-pill muted">{r.sector}</span>
                </div>
                <div className="stk-scr-right">
                  <SparklineSvg values={r.sparkline} width={68} height={24} positive={chg >= 0} />
                  <div className="stk-scr-price">
                    <b>{fmtMoney(r.price, r.currency)}</b>
                    <span className={chg >= 0 ? 'up' : 'dn'}>{fmtSignedPct(chg)}</span>
                  </div>
                  <div className="stk-score-pill">{r.composite_score}</div>
                  {onAnalyze && (
                    <button
                      type="button"
                      className="act primary"
                      style={{ fontSize: 11, padding: '3px 8px', whiteSpace: 'nowrap' }}
                      onClick={() => onAnalyze(r.ticker, r.name)}
                    >
                      {zh ? '深度研判 →' : 'Deep Dive →'}
                    </button>
                  )}
                </div>
              </div>
              <div className="stk-scr-bot">
                <div className="stk-scr-meta">
                  <span>PE <b>{Number(r.pe || 0).toFixed(1)}x</b></span>
                  <span>{zh ? '股息' : 'Div'} <b>{Number(r.dividend_yield || 0).toFixed(2)}%</b></span>
                  <span>{zh ? '边际' : 'MoS'} <b className={Number(r.margin_of_safety_pct) >= 0 ? 'up' : 'dn'}>{Number(r.margin_of_safety_pct || 0) >= 0 ? '+' : ''}{Number(r.margin_of_safety_pct || 0).toFixed(1)}%</b></span>
                  <span>RSI <b>{r.rsi14}</b></span>
                </div>
                <div className="stk-factors">
                  {factors.map((f) => (
                    <span className="stk-fbar" key={f.k} title={`${f.k}: ${f.v}`}>
                      <em>{f.k}</em>
                      <i><b style={{ width: Math.max(6, Math.min(100, Number(f.v || 0))) + '%' }} /></i>
                    </span>
                  ))}
                </div>
              </div>
            </div>
          )
        })}
      </div>

      {(kbCtx.length > 0 || kbSaved || (api && state.report)) && (
        <div className="stk-kb-strip">
          <div className="stk-kb-l">
            <Ic name="database" size={12} />
            {kbCtx.length > 0 ? (
              <span>{zh ? `参考知识库 ${kbCtx.length} 篇：` : `KB notes (${kbCtx.length}): `}<b>{kbCtx.map((h) => h.title).slice(0, 3).join(' · ')}</b></span>
            ) : (
              <span className="muted">{zh ? '支持选股结论一键归档入库' : 'Archive screener picks to KB'}</span>
            )}
          </div>
          <div className="stk-kb-r">
            {kbSaved && kbSaved.title ? (
              <span className="stk-kb-ok">✓ {zh ? '已入库' : 'Archived'}: {kbSaved.title}</span>
            ) : api && state.report ? (
              <button type="button" className="act" style={{ fontSize: 10.5, padding: '2px 8px' }} disabled={kbBusy} onClick={archiveScreener}>
                <Ic name="save" size={11} /> {kbBusy ? '…' : (zh ? '存入知识库' : 'Save to KB')}
              </button>
            ) : null}
          </div>
        </div>
      )}

      <div className="stk-desk-foot">
        <span className="stk-disc">{zh ? '⚠ 仅供量化研究与模拟演练，不构成投资建议' : '⚠ Research & simulation only — not financial advice'}</span>
        {state.debate_notes && (
          <button type="button" className="act" style={{ fontSize: 11, padding: '2px 8px' }} onClick={() => setShowDebate(!showDebate)}>
            {showDebate ? (zh ? '收起 Top3 复核' : 'Hide Top 3 notes') : (zh ? '查看 Top3 多空复核' : 'Top 3 Bull/Bear notes')}
          </button>
        )}
      </div>
      {showDebate && state.debate_notes && <pre className="stk-raw-md">{state.debate_notes}</pre>}
    </div>
  )
}
